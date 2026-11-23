"""Per-frame vision: frame -> Observation.  No threads, no I/O, no camera control.

Work image: grayscale 480x300.  All coordinates are work-image pixels.
1. Anchors = fixed product features the jig never covers.  Normalised cross-correlation
   (TM_CCOEFF_NORMED) cancels brightness/contrast changes from site lighting or exposure.
   Each anchor is tracked in a small window around its last hit; full search only when lost.
2. Recess = predicted from the best anchor.  Open / covered reference patches are matched in a
   small window around the prediction (absorbs anchor and scale error).  Per-tile votes let a
   jig that is partly hidden by the operator's hand still read 'covered', while a hand alone
   never reads 'covered' or 'open'.
"""
from dataclasses import dataclass
import time

import cv2
import numpy as np

WORK_W, WORK_H = 480, 300
SCALES = (0.90, 0.95, 1.00, 1.05, 1.10)
TRACK_PX = 24          # local anchor search radius
RECESS_MARGIN = 14     # local recess search radius (registration scale)
GRID = 3               # recess tiles per side for occlusion voting
LIGHT_JUMP = 1.35      # frame median ratio between processed frames treated as a light change
DARK_MIN = 8.0         # work-image median below this: too dark to tell anything
TPL_RANGE = (35.0, 110.0)  # usable anchor-template median at setup (exposure holds the product
                           # at the registered brightness; a too-dark registration stays fragile)
SAT_BAD = 0.20         # saturated-pixel fraction above this: blown out (light just came on)
SETTLE_S = 1.0         # after such a frame, a missing product is not trusted for this long
METER = (0.2, 0.2, 0.8, 0.8)   # centre region (x0, y0, x1, y1 as fractions) for brightness and
                               # saturation, here and in exposure control.  A clipped wall / window
                               # / lamp at the edge of the view does not matter (site 2026-11-07),
                               # and the region does not depend on setup, so it holds at any site.


def meter_sample(img, step):
    """Centre-region sample of any frame size (work image or full camera frame)."""
    h, w = img.shape[:2]
    return img[int(h * METER[1]):int(h * METER[3]):step, int(w * METER[0]):int(w * METER[2]):step]


def prep(frame):
    g = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    if g.shape[:2] != (WORK_H, WORK_W):
        g = cv2.resize(g, (WORK_W, WORK_H), interpolation=cv2.INTER_AREA)
    return g


@dataclass
class Hit:
    score: float
    x: int
    y: int
    s: float


@dataclass
class Observation:
    t: float
    present: str            # 'yes' | 'no' | 'unsure'
    recess: str             # 'open' | 'covered' | 'unknown'
    pose: tuple = None      # (x, y) of the best anchor, work px
    anchors: tuple = ()     # NCC score per anchor
    open_score: float = 0.0
    cover_score: float = 0.0
    open_votes: int = 0
    cover_votes: int = 0
    recess_box: tuple = None
    median: float = 0.0
    saturated: float = 0.0
    light_jump: bool = False
    settling: bool = False  # light change / blown out / too dark: frame drives no transition
    product_level: float = None   # anchor patch median / its setup template median (1.0 = as at
                                  # setup); None when the product is not located.  Exposure input.
    product_clip: float = 0.0     # fraction of the anchor patch at >= 250
    ms: float = 0.0


def _match(img, tpl):
    if img.shape[0] < tpl.shape[0] or img.shape[1] < tpl.shape[1]:
        return -1.0, (0, 0)
    r = cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED)
    _, mv, _, ml = cv2.minMaxLoc(r)
    return float(mv), ml


def _tiles(img):
    h, w = img.shape
    ys = np.linspace(0, h, GRID + 1).astype(int)
    xs = np.linspace(0, w, GRID + 1).astype(int)
    return [img[ys[i]:ys[i + 1], xs[j]:xs[j + 1]].astype(np.float32) for i in range(GRID) for j in range(GRID)]


def _tile_ncc(a, b, eps=25.0):
    """NCC with a variance floor: two flat tiles score ~0 (no vote) instead of noise."""
    a = a - a.mean()
    b = b - b.mean()
    return float((a * b).mean() / np.sqrt((a.var() + eps) * (b.var() + eps)))


class Vision:
    def __init__(self, station):
        self.st = station
        self.th = station.thresholds
        self.pyramids = [{s: cv2.resize(a.tpl, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) for s in SCALES}
                         for a in station.anchors]
        self.open_tiles = [_tiles(r) for r in station.open_refs]
        self.cover_tiles = [_tiles(r) for r in station.cover_refs]
        self.hints = [None] * len(station.anchors)
        # exposure reference: the anchor brightness at setup (the open/cover references were
        # registered at that brightness too; setup refuses a template outside TPL_RANGE)
        self.tpl_level = [max(float(np.median(a.tpl)), 1.0) for a in station.anchors]
        self.last = None          # (Hit, anchor index) of the last frame where the product was located
        self.prev_median = None
        self.settle_until = float('-inf')

    # ---- anchors -------------------------------------------------------------------------
    def _find(self, gray, i):
        pyr, hint = self.pyramids[i], self.hints[i]
        if hint is not None:
            k = SCALES.index(hint.s)
            best = None
            for s in SCALES[max(0, k - 1):k + 2]:
                tpl = pyr[s]
                h, w = tpl.shape
                x0, y0 = max(0, hint.x - TRACK_PX), max(0, hint.y - TRACK_PX)
                x1, y1 = min(WORK_W, hint.x + w + TRACK_PX), min(WORK_H, hint.y + h + TRACK_PX)
                sc, (dx, dy) = _match(gray[y0:y1, x0:x1], tpl)
                if best is None or sc > best.score:
                    best = Hit(sc, x0 + dx, y0 + dy, s)
            if best.score >= self.th['anchor_min']:
                return best
        best = Hit(-1.0, 0, 0, 1.0)
        for s, tpl in pyr.items():
            sc, (x, y) = _match(gray, tpl)
            if sc > best.score:
                best = Hit(sc, x, y, s)
        return best

    # ---- recess --------------------------------------------------------------------------
    def _recess(self, gray, hit, anchor):
        st, th = self.st, self.th
        rw, rh = st.recess_size
        ox, oy = st.recess_offset(anchor)
        s = hit.s
        x, y = hit.x + ox * s, hit.y + oy * s
        box = (int(x), int(y), int(rw * s), int(rh * s))
        m = RECESS_MARGIN * s
        x0, y0 = int(max(0, x - m)), int(max(0, y - m))
        x1, y1 = int(min(WORK_W, x + rw * s + m)), int(min(WORK_H, y + rh * s + m))
        if x1 - x0 < rw * s * 0.9 or y1 - y0 < rh * s * 0.9:
            return 'unknown', 0.0, 0.0, 0, 0, box
        win = gray[y0:y1, x0:x1]
        if abs(s - 1.0) > 1e-6:
            win = cv2.resize(win, None, fx=1 / s, fy=1 / s, interpolation=cv2.INTER_AREA)
        best_o, best_c = (-1.0, (0, 0)), (-1.0, (0, 0))
        for r in st.open_refs:
            m_ = _match(win, r)
            best_o = max(best_o, m_, key=lambda v: v[0])
        for r in st.cover_refs:
            m_ = _match(win, r)
            best_c = max(best_c, m_, key=lambda v: v[0])
        go, gc = best_o[0], best_c[0]
        lx, ly = (best_o if go >= gc else best_c)[1]
        patch = win[ly:ly + rh, lx:lx + rw]
        n_open = n_cover = 0
        if patch.shape == (rh, rw):
            for k, pt in enumerate(_tiles(patch)):
                u = max((_tile_ncc(pt, rt[k]) for rt in self.open_tiles), default=-1.0)
                c = max((_tile_ncc(pt, rt[k]) for rt in self.cover_tiles), default=-1.0)
                if c >= th['tile_min'] and c - u >= th['tile_margin']:
                    n_cover += 1
                elif u >= th['tile_min'] and u - c >= th['tile_margin']:
                    n_open += 1
        if gc >= th['recess_min'] and gc - go >= th['recess_margin']:
            state = 'covered'
        elif go >= th['recess_min'] and go - gc >= th['recess_margin'] and n_cover == 0:
            state = 'open'
        elif n_cover >= th['tile_cover_votes'] and n_open == 0:
            state = 'covered'
        elif n_open >= th['tile_open_votes'] and n_cover == 0:
            state = 'open'
        else:
            state = 'unknown'
        return state, go, gc, n_open, n_cover, box

    # ---- one frame -----------------------------------------------------------------------
    def observe(self, frame, t):
        t0 = time.perf_counter()
        gray = prep(frame)
        probe = meter_sample(gray, 2)
        med = float(np.median(probe))
        sat = float((probe >= 250).mean())
        jump = False
        if self.prev_median is not None and min(med, self.prev_median) > 3:
            ratio = med / self.prev_median
            jump = ratio > LIGHT_JUMP or ratio < 1 / LIGHT_JUMP
        self.prev_median = med

        hits = [self._find(gray, i) for i in range(len(self.st.anchors))]
        ok = [h.score >= self.th['anchor_min'] for h in hits]
        obs = Observation(t=t, present='no', recess='unknown', anchors=tuple(round(h.score, 3) for h in hits),
                          median=med, saturated=sat, light_jump=jump)
        if any(ok):
            i = max((j for j in range(len(hits)) if ok[j]), key=lambda j: hits[j].score)
            self.last = (hits[i], i)
            obs.pose = (hits[i].x, hits[i].y)
            state, go, gc, no, nc, box = self._recess(gray, hits[i], self.st.anchors[i])
            obs.recess, obs.open_score, obs.cover_score = state, round(go, 3), round(gc, 3)
            obs.open_votes, obs.cover_votes, obs.recess_box = no, nc, box
            obs.present = 'yes' if state != 'unknown' else 'unsure'
            _, _, aw, ah = self.st.anchors[i].box
            h = hits[i]
            patch = gray[h.y:h.y + int(ah * h.s), h.x:h.x + int(aw * h.s)]
            if patch.size:
                obs.product_level = float(np.median(patch)) / self.tpl_level[i]
                obs.product_clip = float((patch >= 250).mean())
        elif self.last is not None:
            # Anchor hidden (e.g. hand over it).  If the recess still matches at the last known
            # place the product has not left: 'unsure', never 'no'.  Pose unknown -> no transitions.
            hit, i = self.last
            state, go, gc, no, nc, box = self._recess(gray, hit, self.st.anchors[i])
            obs.open_score, obs.cover_score, obs.recess_box = round(go, 3), round(gc, 3), box
            if state != 'unknown':
                obs.present = 'unsure'
            else:
                self.last = None
        self.hints = [h if k else None for h, k in zip(hits, ok)]
        # Light switched / blown out / too dark: the frame can confirm neither the product nor its
        # absence (a saturated or black frame loses the anchor even with the product in place).
        # A plain jump also happens when the product itself leaves (the bench is brighter), so it
        # holds only that frame; blown-out / black frames also open the settle window.
        blind = sat > SAT_BAD or med < DARK_MIN
        bad = jump or blind
        if blind:
            self.settle_until = t + SETTLE_S
        if bad:
            obs.present, obs.recess, obs.product_level = 'unsure', 'unknown', None
        elif t < self.settle_until and obs.present == 'no':
            obs.present = 'unsure'      # exposure still converging: a missing anchor is not an exit
        obs.settling = bad or t < self.settle_until
        obs.ms = (time.perf_counter() - t0) * 1000
        return obs
