"""Replay a test recording through the simple (V60) engine.

  register:  build a station from frames of a recording
    python -m field_replacement.jig.tools.replay_simple register REC --out DIR --open-t SECONDS --cover-t SECONDS \
        --anchors "X,Y,W,H;X,Y,W,H" --recess "X,Y,W,H"
    (boxes are x,y,w,h in the 480x300 work image of the --open-t frame)

  run:       run vision + cycle over a recording and print the timeline
    python -m field_replacement.jig.tools.replay_simple run REC --station DIR [--every N] [--light-sim SEED] [--json OUT]
"""
import argparse
import json
import pathlib
import random

import cv2
import numpy as np

from ..simple import station as stmod
from ..simple.vision import Vision, prep
from ..simple.cycle import Cycle


def frames(rec):
    rec = pathlib.Path(rec)
    rows = [json.loads(l) for l in (rec / 'frames.jsonl').read_text(encoding='utf-8').splitlines() if l.strip()]
    t0 = rows[0]['source_time']
    caps = {}
    for r in rows:
        seg = r['segment']
        if seg not in caps:
            caps[seg] = cv2.VideoCapture(str(rec / seg))
        ok, f = caps[seg].read()
        if ok:
            yield r['source_time'] - t0, f


def frame_at(rec, t):
    for tt, f in frames(rec):
        if tt >= t:
            return tt, f
    raise SystemExit(f'no frame at t={t}')


def boxes(text):
    return [tuple(int(v) for v in b.split(',')) for b in text.split(';') if b.strip()]


def cmd_register(a):
    _, f = frame_at(a.recording, a.open_t)
    st = stmod.register(prep(f), boxes(a.anchors), boxes(a.recess)[0])
    for kind, times in (('cover', a.cover_t), ('open', a.extra_open_t)):
        for t in [float(v) for v in (times or '').split(',') if v.strip()]:
            vis = Vision(st)
            tt, f = frame_at(a.recording, t)
            g = prep(f)
            hits = [vis._find(g, i) for i in range(len(st.anchors))]
            i = max(range(len(hits)), key=lambda j: hits[j].score)
            h, an = hits[i], st.anchors[i]
            ox, oy = st.recess_offset(an)
            rw, rh = st.recess_size
            x, y = h.x + ox * h.s, h.y + oy * h.s
            crop = g[int(y):int(y + rh * h.s), int(x):int(x + rw * h.s)]
            patch = cv2.resize(crop, (rw, rh), interpolation=cv2.INTER_AREA)
            (st.cover_refs if kind == 'cover' else st.open_refs).append(patch)
            print(f'{kind} ref from t={tt:.2f}: anchor {an.name} score={h.score:.3f} at ({h.x},{h.y}) s={h.s}')
    stmod.save(st, a.out)
    print('saved', a.out, 'open', len(st.open_refs), 'cover', len(st.cover_refs))


def cmd_run(a):
    st = stmod.load(a.station)
    vis, cyc = Vision(st), Cycle()
    rnd = random.Random(a.light_sim) if a.light_sim is not None else None
    gain, next_change = 1.0, 0.0
    ms, timeline, last_key, last_print = [], [], None, -9
    for n, (t, f) in enumerate(frames(a.recording)):
        if n % a.every:
            continue
        if rnd is not None:
            if t >= next_change:
                gain, next_change = rnd.choice([0.45, 0.6, 0.8, 1.0, 1.3, 1.7]), t + rnd.uniform(1.5, 5.0)
            f = np.clip(f.astype(np.float32) * gain, 0, 255).astype(np.uint8)
        if cyc.state == 'ALARM' and a.auto_ack is not None:
            alarm_t = next(e['t'] for e in reversed(cyc.events) if e['type'] == 'result')
            if t - alarm_t >= a.auto_ack:
                cyc.ack()          # simulated operator acknowledge (replay only)
        obs = vis.observe(f, t)
        ev = cyc.update(obs)
        ms.append(obs.ms)
        row = dict(t=round(t, 2), state=cyc.state, present=obs.present, recess=obs.recess, anchors=obs.anchors,
                   open=obs.open_score, cover=obs.cover_score, votes=(obs.open_votes, obs.cover_votes),
                   pose=obs.pose, median=round(obs.median, 1), jump=obs.light_jump, ms=round(obs.ms, 1))
        timeline.append(row)
        key = (cyc.state, obs.present, obs.recess)
        if ev or key != last_key or (a.verbose and t - last_print >= 1.0):
            print(f"t={t:6.2f} {cyc.state:<9} present={obs.present:<6} recess={obs.recess:<7} "
                  f"anc={obs.anchors} open={obs.open_score:5.2f} cov={obs.cover_score:5.2f} "
                  f"votes(o,c)={obs.open_votes},{obs.cover_votes} med={obs.median:5.1f} {obs.ms:5.1f}ms"
                  + (f'   <== {ev}' if ev else ''))
            last_key, last_print = key, t
    arr = np.array(ms)
    print('\nEVENTS')
    for e in cyc.events:
        print('  ', e)
    print(f"\nresults {cyc.counts}  final state {cyc.state}")
    print(f"frames {len(arr)}  per-frame ms median {np.median(arr):.1f}  p95 {np.percentile(arr, 95):.1f}  max {arr.max():.1f}")
    if a.json:
        pathlib.Path(a.json).write_text(json.dumps({'events': cyc.events, 'counts': cyc.counts,
                                                    'ms': {'median': float(np.median(arr)), 'p95': float(np.percentile(arr, 95)),
                                                           'max': float(arr.max())}, 'timeline': timeline}, indent=1),
                                        encoding='utf-8')


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest='cmd', required=True)
    r = sub.add_parser('register')
    r.add_argument('recording'); r.add_argument('--out', required=True); r.add_argument('--open-t', type=float, required=True)
    r.add_argument('--anchors', required=True); r.add_argument('--recess', required=True)
    r.add_argument('--cover-t'); r.add_argument('--extra-open-t')
    r.set_defaults(fn=cmd_register)
    q = sub.add_parser('run')
    q.add_argument('recording'); q.add_argument('--station', required=True)
    q.add_argument('--every', type=int, default=1); q.add_argument('--light-sim', type=int)
    q.add_argument('--json'); q.add_argument('--verbose', action='store_true')
    q.add_argument('--auto-ack', type=float, default=2.0, help='seconds in ALARM before a simulated ack')
    q.set_defaults(fn=cmd_run)
    a = p.parse_args()
    a.fn(a)


if __name__ == '__main__':
    main()
