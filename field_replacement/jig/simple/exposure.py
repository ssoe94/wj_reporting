"""Camera exposure/gain controller for changing site lighting.  No camera access.

Create one Controller per camera session and call update() about every cfg.period_s with the
current exposure/gain, the centre-region statistics of a frame taken WITH that setting (live.py
waits for applied_frame_id + 2) and, when the latest Observation of such a frame located the
product, its product_level / product_clip.  Apply a returned (exposure_us, gain_db) with
AravisCamera.apply_auto_exposure(); None means keep the current setting.

Keep the PRODUCT as bright as at setup; follow the lighting, not the scene (REVIEW_011):
  At one fixed setting the centre median is 2-3x darker with the black product in place than on
  the empty bench, and hands / white sleeves / jig labels move it up to 2.6x within 2 s.  The
  old +-15 % centre-median controller chased that content: 168 changes in 4.7 min of real work.
  The anchor patch (I/O panel, never under the jig) varies only ~1.7x over a whole session and
  is what the checker matches against its setup template, so it is the control signal:
* Product located: product_level (anchor median / setup template median) is held inside
  [p_lo, p_hi] with persistence (p_hold samples); a clipping anchor patch steps down.  Far off
  (x p_far) it acts after p_fast_n samples with a fast step.
* No product: only a wide centre-median band [lo, hi] with hold_n samples (2 s) - the empty bench
  needs no particular brightness, only to stay visible.
* Blind image (lights switched): mostly blown out -> fast step at once; blown out / nearly black
  for blind_n samples -> fast step.  Vision holds those frames as 'settling'.
* Steps <= max_step (< vision.LIGHT_JUMP) unless far off; a step up that would clip (`near`) is
  skipped.  Exposure first (low noise) up to exp_max_us, then gain.  Anti-flicker: exposure >=
  one mains flicker period (10 ms at 50 Hz) is a whole multiple of it.
"""
from collections import deque
from dataclasses import dataclass
import math


@dataclass
class ExposureConfig:
    # product (anchor patch) brightness relative to setup
    p_aim: float = 0.85           # a correction aims here
    p_lo: float = 0.55            # no correction inside [p_lo, p_hi] (session spread ~1.7x)
    p_hi: float = 1.35
    p_inner: tuple = (0.7, 1.1)   # a started correction continues until inside this
    p_clip: float = 0.05          # anchor patch clipping above this steps down, but only while the
                                  #  patch is not dark (a lamp glint on the I/O metal clips at any
                                  #  setting: Gate B 08:40 dim test alternated clip-down / dark-up)
    p_far_hi: float = 2.0         # this bright -> fast path down
    p_far_lo: float = 0.3         # this dark -> fast path up
    p_far: float = 2.0            # step ratios beyond this may use fast_step
    p_hold: int = 3               # samples for a normal product step (1.5 s)
    p_fast_n: int = 1             # samples for a far-off product step: the anchor patch cannot get
                                  #  2x brighter/darker from content (a hand only hides it), so a
                                  #  far-off level is the light (17:25 sim: lights back on, level 4.3,
                                  #  a 2nd sample missed a cover 0.4 s later)
    # empty bench (centre median)
    target: float = 60.0
    lo: float = 15.0
    hi: float = 225.0
    hold_n: int = 4               # samples for a normal empty-bench step (2 s)
    # setup (no station yet): hold the centre near setup_target so the references are registered
    # at a usable brightness (vision.TPL_RANGE)
    setup_target: float = 80.0
    setup_band: float = 1.25
    # blind image
    sat_blown: float = 0.70       # this much clipped: blown out whatever the cause -> fast at once
    sat_heavy: float = 0.20       # vision treats > 20 % clipped frames as blind; acts at once only
    light_up: float = 2.0         #  when the scene's dark end (10th percentile per exposure)
                                  #  brightened this much since the last sample = the light
                                  #  changed.  A white sleeve over the centre clips 25-48 % (Gate
                                  #  B) but leaves the uncovered dark end as it was -> 2 s hold.
    dark_fast: float = 10.0       # vision DARK_MIN is 8
    dark_now: float = 6.0         # below this the frame is black: fast step on the first sample
                                  #  (17:25 sim x8 lamp off: a 2nd sample cost 0.5 s and a cover)
    blind_n: int = 2
    max_step: float = 1.3         # < vision.LIGHT_JUMP (1.35)
    fast_step: float = 4.0
    near_level: float = 196.0     # pixel level that clips after one max_step up (255 / 1.3)
    sat_limit: float = 0.02       # `near` above this blocks a step up
    exp_min_us: float = 200.0
    exp_max_us: float = 20000.0
    gain_max_db: float = 18.0
    flicker_us: float = 10000.0   # 50 Hz mains -> 100 Hz flicker; 8333 for 60 Hz; 0 disables
    period_s: float = 0.5


def _split(cfg, total):
    """total = exposure_us * gain_linear  ->  (exposure_us, gain_db), exposure first."""
    exp = min(cfg.exp_max_us, max(cfg.exp_min_us, total))
    if cfg.flicker_us and exp >= cfg.flicker_us:
        exp = math.floor(exp / cfg.flicker_us) * cfg.flicker_us
    gain_db = 20 * math.log10(max(total / exp, 1.0))
    return exp, min(cfg.gain_max_db, max(0.0, gain_db))


def _clamp(r, c):
    """Small corrections stay below the vision light-jump threshold; far ones may be fast."""
    if abs(math.log(r)) <= math.log(c.p_far):
        return min(c.max_step, max(1 / c.max_step, r))
    return min(c.fast_step, max(1 / c.fast_step, r))


_compat = {}


def next_setting(cfg, exposure_us, gain_db, median, saturated=0.0, near=None):
    """DEPRECATED (TASK_005 R11-1 replaces it with Controller in live.py).  Kept only so a live.py
    that still calls it keeps running; one shared Controller per cfg, no product input."""
    ctl = _compat.setdefault(id(cfg), Controller(cfg))
    return ctl.update(exposure_us, gain_db, median, saturated, near)


class Controller:
    def __init__(self, cfg=None):
        self.cfg = cfg or ExposureConfig()
        self.samples = deque(maxlen=8)
        self.direction = 0            # +1 / -1 while a started correction continues
        self.recovering = 0           # samples left in which a far-off image is corrected at once
                                      # (after a fast step: finish a light switch in ~1 s)
        self.prev_dark = None         # 10th percentile / (exposure * gain) of the previous sample
        self.lit_up = False
        self.light_changed = False
        self.last_fast = None         # ratio of the last fast step (for reversal damping)
        self.shrink = 1.0             # exponent applied to a fast step that reverses the last one
        self._rec = False

    def update(self, exposure_us, gain_db, median, saturated=0.0, near=None, product=None, low=None,
               setup=False):
        """median / saturated (>= 250) / near (>= cfg.near_level) / low (10th percentile): centre
        sample of a frame taken with the current setting.  product: (product_level, product_clip)
        of an Observation of such a frame that located the product, else None.
        setup=True while no station is registered (setup in progress or never done)."""
        c = self.cfg
        self.setup = setup
        self.samples.append((median, saturated, near, product))
        dark = None if low is None else max(low, 1.0) / (exposure_us * 10 ** (gain_db / 20))
        self.lit_up = (dark is not None and self.prev_dark is not None
                       and dark > c.light_up * self.prev_dark)
        # the scene's own light changed (either way): a new event, never damped as a ping-pong
        self.light_changed = (dark is not None and self.prev_dark is not None
                              and (dark > c.light_up * self.prev_dark
                                   or dark * c.light_up < self.prev_dark))
        self.prev_dark = dark
        ratio = self._ratio()
        if ratio is None:
            return None
        total = exposure_us * 10 ** (gain_db / 20) * ratio
        exp, gain = _split(c, total)
        if abs(exp - exposure_us) / max(exposure_us, 1) < 0.03 and abs(gain - gain_db) < 0.3:
            self.direction = 0
            return None                   # at a limit or change too small to matter
        self.samples.clear()              # judge the new setting on new frames only
        return round(exp, 1), round(gain, 2)

    def _last(self, n):
        s = list(self.samples)
        return s[-n:] if len(s) >= n else None

    def _fast(self, ratio, damp=True):
        """A fast step.  One that reverses the previous fast step while still recovering is
        bisected (x4, /2, x1.4, ...) so two conflicting rules converge instead of ping-ponging
        (retest 17:38-17:44: a lamp spot clipped > 20 % at 20 ms while the rest was black at
        6.8 ms; /4 and x4 alternated every 0.5 s and each apply stalled the camera 0.5-3.9 s)."""
        self.direction = 0
        if self.light_changed:
            self.shrink = 1.0             # a real light switch, not our own steps undoing each other
        elif damp and self._rec and self.last_fast is not None:
            if (ratio > 1) != (self.last_fast > 1):
                self.shrink *= 0.5        # reversal: halve the step (in log terms)
            ratio = ratio ** self.shrink  # once bisecting, every fast step stays bisected
            if abs(math.log(ratio)) < math.log(1.1):
                return None               # settled between the two states
        elif not self._rec:
            self.shrink = 1.0
        self.last_fast = ratio
        self.recovering = 4
        return ratio

    def _ratio(self):
        c = self.cfg
        m, sat, _, prod = self.samples[-1]
        rec = self._rec = self.recovering > 0
        self.recovering = max(0, self.recovering - 1)
        # 1. blind: lights switched.  Partly clipped while the centre is still dark is a bright
        # spot (lamp, white sheet) beside a dark scene, not a light change: no fast step down.
        if sat > c.sat_blown:
            return self._fast(1 / c.fast_step, damp=False)
        if sat > c.sat_heavy and ((rec and m >= c.target) or self.lit_up):
            return self._fast(1 / c.fast_step)
        # A white sleeve over the centre (placing a product) also clips 20-30 %: partial clipping
        # must last hold_n samples (2 s) to count as a light change.  Lights switched on after
        # the dark clip > sat_blown and act at once (above).
        heavy = self._last(c.hold_n)
        if heavy and all(s > c.sat_heavy and x >= c.target for x, s, _, _ in heavy):
            return self._fast(1 / c.fast_step)
        # nearly black: lights went out (or came back after a bright spell) - act on one sample
        dark = self._last(1 if (rec or m < c.dark_now) else c.blind_n)
        if dark and all(x < c.dark_fast for x, _, _, _ in dark):
            return self._fast(min(c.fast_step, c.target / max(min(x for x, _, _, _ in dark), 1.0)))
        # 2. product located: keep it as bright as at setup
        far = self._last(1 if rec else c.p_fast_n)
        if far and all(q[3] is not None for q in far):
            prods = [q[3] for q in far]
            if all(lv > c.p_far_hi for lv, _ in prods):
                return self._fast(min(1 / 1.1, _clamp(c.p_aim / max(lv for lv, _ in prods), c)))
            if all(lv < c.p_far_lo for lv, _ in prods):
                return self._fast(max(1.1, _clamp(c.p_aim / max(min(lv for lv, _ in prods), 1e-3), c)))
        if rec and prod is None:
            # still finishing a light switch with the product hidden: use the centre median
            if m > c.hi:
                return self._fast(max(1 / c.fast_step, c.target / m))
            if m < c.lo:
                return self._fast(min(c.fast_step, c.target / max(m, 1.0)))
        hold = self._last(c.p_hold)
        if hold and all(p is not None for *_, p in hold):
            lo = c.p_inner[0] if self.direction > 0 else c.p_lo
            hi = c.p_inner[1] if self.direction < 0 else c.p_hi
            levels = [p[0] for *_, p in hold]
            clips = [p[1] for *_, p in hold]
            if all(v > hi or (k > c.p_clip and v >= 1.0) for v, k in zip(levels, clips)):
                self.direction = -1
                return min(1 / 1.1, _clamp(c.p_aim / max(levels), c))
            if all(v < lo for v in levels):
                if any(n is not None and n > c.sat_limit for _, _, n, _ in hold):
                    self.direction = 0
                    return None           # stepping up would clip a bright object -> hold
                self.direction = 1
                return max(1.1, _clamp(c.p_aim / max(min(levels), 1e-3), c))
            self.direction = 0
            return None
        # 3. setup: no reference yet -> keep the centre near setup_target
        if self.setup:
            hold = self._last(c.blind_n)
            if not hold:
                return None
            ms = [x for x, _, _, _ in hold]
            if all(x < c.setup_target / c.setup_band for x in ms):
                if any(n is not None and n > c.sat_limit for _, _, n, _ in hold):
                    return None
                return max(1.1, _clamp(c.setup_target / max(max(ms), 1.0), c))
            if all(x > c.setup_target * c.setup_band for x in ms):
                return min(1 / 1.1, _clamp(c.setup_target / min(ms), c))
            return None
        # 4. no product: the empty bench only has to stay visible
        hold = self._last(c.hold_n)
        if not hold or any(p is not None for *_, p in hold):
            return None
        if all(x < c.lo for x, _, _, _ in hold):
            if any(n is not None and n > c.sat_limit for _, _, n, _ in hold):
                return None
            return min(c.max_step, c.target / max(max(x for x, _, _, _ in hold), 1.0))
        if all(x > c.hi for x, _, _, _ in hold):
            return max(1 / c.max_step, c.target / min(x for x, _, _, _ in hold))
        return None


@dataclass(frozen=True)
class FixedExposure:
    """The settings verified in the setup capture and the optional fixture meter."""

    exposure_us: float
    gain_db: float
    meter_box: tuple | None = None
    meter_level: float | None = None

    @classmethod
    def read(cls, value):
        if not isinstance(value, dict):
            raise ValueError('invalid_exposure_profile')
        exposure = value.get('exposure_us')
        gain = value.get('gain_db')
        if (type(exposure) not in (int, float) or not 200 <= exposure <= 20010
                or type(gain) not in (int, float) or not -.05 <= gain <= 18.05):
            raise ValueError('invalid_exposure_profile')
        box, level = value.get('meter_box'), value.get('meter_level')
        if box is None and level is None:
            return cls(exposure, gain)
        if (not isinstance(box, (list, tuple)) or len(box) != 4 or any(type(x) is not int for x in box)
                or min(box[:2]) < 0 or min(box[2:]) < 12
                or box[0] + box[2] > 480 or box[1] + box[3] > 300
                or type(level) not in (int, float) or not 20 <= level <= 180):
            raise ValueError('invalid_fixture_meter')
        return cls(exposure, gain, tuple(box), level)

    def sample(self, frame):
        """Sample a fixed patch in registration coordinates, with no full-image resize."""
        x, y, width, height = self.meter_box
        rows, columns = frame.shape[:2]
        x0, x1 = x * columns // 480, (x + width) * columns // 480
        y0, y1 = y * rows // 300, (y + height) * rows // 300
        return frame[y0:y1:3, x0:x1:3]


class BenchMeter:
    """Bounded idle gain adjustment. Never computes a shutter change."""

    def __init__(self, profile):
        self.profile = profile
        self.empty_since = None
        self.next_sample = self.next_write = 0
        self.votes = deque(maxlen=3)
        self.warning = False

    def reset_empty(self):
        self.empty_since = None
        self.votes.clear()

    def update(self, now, empty, frame, gain):
        if not empty or self.profile.meter_box is None:
            self.reset_empty()
            return None
        if self.empty_since is None:
            self.empty_since = now
        if now - self.empty_since < 2 or now < self.next_sample:
            return None
        self.next_sample = now + .5
        import numpy as np

        pixels = self.profile.sample(frame)
        if not pixels.size:
            return None
        ratio = float(np.median(pixels)) / self.profile.meter_level
        clipped = float((pixels >= 250).mean()) >= .05
        direction = ('poor' if clipped or not .60 <= ratio <= 1.50
                     else 'up' if ratio < .85 else 'down' if ratio > 1.18
                     else 'clear' if .92 <= ratio <= 1.08 else 'hold')
        self.votes.append(direction)
        if len(self.votes) < 3 or any(vote != direction for vote in self.votes):
            return None
        if direction == 'poor':
            self.warning = True
            return None
        if direction in ('clear', 'hold'):
            if direction == 'clear':
                self.warning = False
            return None
        if self.warning:
            return None
        delta = max(-.6, min(.6, -20 * math.log10(ratio)))
        lower = max(0, self.profile.gain_db - 1.5)
        upper = min(18, self.profile.gain_db + 1.5)
        setting = max(lower, min(upper, gain + delta))
        if abs(setting - gain) < .25:
            self.warning = True
            return None
        if now < self.next_write:
            return None
        self.next_write = now + 5
        self.votes.clear()
        return self.profile.exposure_us, round(setting, 2)
