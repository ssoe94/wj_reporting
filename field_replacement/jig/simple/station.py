"""Registered references for one work station (camera position + product model).

Layout of a station directory:
    station.json      boxes (work-image px of the registration frame), thresholds
    anchor_<i>.png    fixed product features never covered by the jig (>= 2 recommended)
    open_<i>.png      recess crops while uncovered   (canonical size = registration recess box)
    cover_<i>.png     recess crops while jig covers it
"""
from dataclasses import dataclass, field
import json
from dataclasses import asdict
import pathlib

import cv2
import numpy as np

from .exposure import FixedExposure

DEFAULT_THRESHOLDS = {
    'anchor_min': 0.72,      # NCC for the fixed product feature (I/O panel + margin) to count as found.
                             # The anchor box must stay clear of the recess AND of the jig plate.
    'recess_min': 0.50,      # NCC for a whole-recess class match
    'recess_margin': 0.15,   # winning class must beat the other by this much
    'tile_min': 0.45,        # per-tile NCC for a vote
    'tile_margin': 0.20,
    'tile_cover_votes': 3,   # partially hidden jig (hand on top) still reads covered
    'tile_open_votes': 4,
}


@dataclass
class Anchor:
    name: str
    box: tuple            # (x, y, w, h) in the registration work image
    tpl: np.ndarray       # uint8 template


@dataclass
class Station:
    anchors: list
    recess_box: tuple                     # (x, y, w, h) in the registration work image
    open_refs: list = field(default_factory=list)
    cover_refs: list = field(default_factory=list)
    thresholds: dict = field(default_factory=lambda: dict(DEFAULT_THRESHOLDS))
    exposure: FixedExposure | None = None

    @property
    def recess_size(self):
        return int(self.recess_box[2]), int(self.recess_box[3])

    def recess_offset(self, anchor):
        """Recess top-left relative to the anchor top-left, at registration scale."""
        return self.recess_box[0] - anchor.box[0], self.recess_box[1] - anchor.box[1]


def _crop(gray, box):
    x, y, w, h = (int(round(v)) for v in box)
    return gray[y:y + h, x:x + w].copy()


def register(gray, anchor_boxes, recess_box, names=None):
    """Create a station from one work image with the product present and the recess OPEN."""
    names = names or [f'anchor{i}' for i in range(len(anchor_boxes))]
    anchors = [Anchor(n, tuple(int(v) for v in b), _crop(gray, b)) for n, b in zip(names, anchor_boxes)]
    st = Station(anchors=anchors, recess_box=tuple(int(v) for v in recess_box))
    st.open_refs.append(_crop(gray, recess_box))
    return st


def save(st, directory):
    d = pathlib.Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    meta = {
        'version': 1,
        'anchors': [{'name': a.name, 'box': list(a.box), 'file': f'anchor_{i}.png'} for i, a in enumerate(st.anchors)],
        'recess_box': list(st.recess_box),
        'open_refs': [f'open_{i}.png' for i in range(len(st.open_refs))],
        'cover_refs': [f'cover_{i}.png' for i in range(len(st.cover_refs))],
        'thresholds': st.thresholds,
    }
    if st.exposure is not None:
        meta['exposure'] = asdict(st.exposure)
    for i, a in enumerate(st.anchors):
        cv2.imwrite(str(d / f'anchor_{i}.png'), a.tpl)
    for kind, refs in (('open', st.open_refs), ('cover', st.cover_refs)):
        for old in d.glob(f'{kind}_*.png'):
            old.unlink()
        for i, r in enumerate(refs):
            cv2.imwrite(str(d / f'{kind}_{i}.png'), r)
    (d / 'station.json').write_text(json.dumps(meta, indent=2), encoding='utf-8')


def load(directory):
    d = pathlib.Path(directory)
    meta = json.loads((d / 'station.json').read_text(encoding='utf-8'))
    read = lambda name: cv2.imread(str(d / name), cv2.IMREAD_GRAYSCALE)
    anchors = [Anchor(a['name'], tuple(a['box']), read(a['file'])) for a in meta['anchors']]
    th = dict(DEFAULT_THRESHOLDS)
    th.update(meta.get('thresholds') or {})
    return Station(anchors=anchors, recess_box=tuple(meta['recess_box']),
                   open_refs=[read(n) for n in meta['open_refs']],
                   cover_refs=[read(n) for n in meta['cover_refs']], thresholds=th,
                   exposure=FixedExposure.read(meta['exposure']) if 'exposure' in meta else None)
