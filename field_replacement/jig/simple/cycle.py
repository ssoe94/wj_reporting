"""Product cycle state machine.  Pure: feed Observations at any rate, read state/events.

States
  EMPTY      no product in place                         -> signal yellow
  WAIT_WORK  product in place, jig cover not yet seen     -> signal yellow
  OK         cover seen for THIS product                  -> signal green
  ALARM      left without cover (NG) or unverifiable (INCOMPLETE) -> red + buzzer until ack()

Rules (durations are observation time):
  enter  present=='yes' and still for enter_s             -> new cycle, record 0
  arm    recess=='open' for open_s with at least two 'open' frames (product must be seen
         uncovered first).  'unknown' frames (hand, a dim frame on the class boundary) neither
         start nor reset it; 'covered' or an empty bench does (REVIEW_011: in dim light the open
         recess flickers open/unknown every 0.1-0.2 s and a strict 0.3 s run never armed).
  prompt needs_reopen turns on when the recess is seen covered before the cycle is armed and
         stays on until it is armed (it does not blink with hand / unknown frames).
  work   armed, >= cover_s since the first covered frame with at least two covered frames and no
         'open' frame in between -> OK.  Hand frames ('unknown') neither start nor reset it, and
         once the jig was seen they also complete it: a hand left resting on the jig gets OK
         without lifting (user 2026-11-09).  The product must stay located and settled.
  exit   present=='no' for exit_s                          -> OK if worked, else NG
  swap   product lost >= lost_s, then found still > swap_px away for enter_s -> close old, start new
         (slow sliding / nudging while tracked never counts as a swap)
  blind  no frame for > blind_s during a cycle: exit then gives INCOMPLETE unless work was seen

A slow frame never faults a cycle.  A frame gap > max_gap only restarts the running dwell
timers, so a gap can delay a decision but can never create one.
"""
from dataclasses import dataclass
import math


@dataclass
class Config:
    enter_s: float = 0.5
    open_s: float = 0.3
    cover_s: float = 0.4
    exit_s: float = 0.8
    still_px: float = 3.0     # max anchor move between processed frames to count as still
    work_px: float = 10.0     # product may shift a little while the jig is pressed on
    swap_px: float = 40.0
    lost_s: float = 0.3
    max_gap: float = 1.5
    blind_s: float = 3.0


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


class Cycle:
    def __init__(self, cfg=None):
        self.cfg = cfg or Config()
        self.state = 'EMPTY'
        self.cycle_id = 0
        self.worked = False
        self.armed = False
        self.blind = False
        self.needs_reopen = False
        self.cycle_pose = None
        self.last_result = None
        self.counts = {'OK': 0, 'NG': 0, 'INCOMPLETE': 0}
        self.events = []
        self._last_t = None
        self._prev_pose = None
        self._lost_at = None
        self._jumped = False
        self._pre_open = False
        self._since = {}

    # ---- helpers -------------------------------------------------------------------------
    def _dwell(self, name, cond, t, need):
        if not cond:
            self._since.pop(name, None)
            return False
        return t - self._since.setdefault(name, t) >= need - 1e-9

    def _open_seen(self, obs, t):
        """Recess seen open for >= open_s over at least two 'open' frames.  'unknown' frames
        neither start nor reset it; 'covered' or present=='no' resets it."""
        if obs.recess == 'covered' or obs.present == 'no':
            self._since.pop('open', None)
            self._since.pop('open2', None)
            return False
        if obs.recess == 'open':
            if 'open' in self._since:
                self._since.setdefault('open2', t)
            else:
                self._since['open'] = t
        return 'open2' in self._since and t - self._since['open'] >= self.cfg.open_s - 1e-9

    def _emit(self, **ev):
        ev['cycle'] = self.cycle_id
        self.events.append(ev)
        return ev

    def _start(self, t, obs, armed):
        self.cycle_id += 1
        self.state, self.worked, self.armed, self.blind = 'WAIT_WORK', False, armed, False
        self.cycle_pose, self._lost_at, self._jumped = obs.pose, None, False
        self._since.pop('enter', None)
        return self._emit(type='enter', t=round(t, 3), pose=obs.pose)

    def _finish(self, t, reason):
        if self.worked:
            result = 'OK'
        elif self.blind:
            result, reason = 'INCOMPLETE', reason + '+camera_gap'
        elif not self.armed:
            result, reason = 'INCOMPLETE', reason + '+never_seen_open'
        else:
            result = 'NG'
        self.counts[result] += 1
        self.last_result = result
        ev = self._emit(type='result', t=round(t, 3), result=result, reason=reason)
        self.state = 'EMPTY' if result == 'OK' else 'ALARM'
        self.worked = self.armed = self.blind = self.needs_reopen = False
        self.cycle_pose = None
        self._since.clear()
        return ev

    # ---- API -----------------------------------------------------------------------------
    def ack(self):
        """Operator confirmed the alarm: resume inspection in one step."""
        if self.state == 'ALARM':
            self.state = 'EMPTY'
            self._pre_open = False
            self._since.clear()

    def signal(self):
        return {'EMPTY': 'yellow', 'WAIT_WORK': 'yellow', 'OK': 'green', 'ALARM': 'red'}[self.state]

    def update(self, obs):
        c, t = self.cfg, obs.t
        gap = None if self._last_t is None else t - self._last_t
        if gap is not None and gap < 0:
            return None
        if gap is not None and gap > c.max_gap:
            self._since.clear()
            if gap > c.blind_s and self.state in ('WAIT_WORK', 'OK') and not self.blind:
                self.blind = True
                self._emit(type='blind_gap', t=round(t, 3), gap=round(gap, 2))
        self._last_t = t
        step = None
        if obs.pose is not None and self._prev_pose is not None and gap is not None and gap <= c.max_gap:
            step = _dist(obs.pose, self._prev_pose)
        self._prev_pose = obs.pose
        still = step is not None and step <= c.still_px
        settled = step is not None and step <= c.work_px
        present = obs.present == 'yes' and still
        # 'open' already implies the product was located and the recess matched; it need not be
        # still (the jig may follow within ~1 s of placing the product).
        seen_open = self._open_seen(obs, t)

        if self.state == 'ALARM':
            return None
        if self.state == 'EMPTY':
            if obs.present == 'no':
                self._pre_open = False
            elif seen_open:
                self._pre_open = True       # recess seen uncovered while this product was placed
            if self._dwell('enter', present, t, c.enter_s):
                armed, self._pre_open = self._pre_open, False
                return self._start(t, obs, armed=armed)
            return None

        # a product cycle is active (WAIT_WORK or OK)
        if self._dwell('exit', obs.present == 'no', t, c.exit_s):
            return self._finish(t, 'exit')
        if obs.pose is None:
            self._lost_at = self._lost_at if self._lost_at is not None else t
        elif self._lost_at is not None:
            gone = t - self._lost_at >= c.lost_s
            self._jumped = gone and self.cycle_pose is not None and _dist(obs.pose, self.cycle_pose) > c.swap_px
            self._lost_at = None
        far = present and self._jumped and _dist(obs.pose, self.cycle_pose) > c.swap_px
        if self._dwell('swap', far, t, c.enter_s):
            ev = self._finish(t, 'replaced_without_exit')
            if self.state == 'EMPTY':
                self._start(t, obs, armed=False)
            return ev
        if present and not far:
            self.cycle_pose, self._jumped = obs.pose, False
            self.blind = False          # same product seen in place again after a camera gap
        if self.state == 'WAIT_WORK':
            if seen_open:
                self.armed = True
            if not self.armed or obs.recess == 'open' or obs.present == 'no':
                self._since.pop('cover', None)
                self._since.pop('cover2', None)
            elif settled and not obs.settling:
                # Once the jig was seen covering (>= 2 frames), a hand resting on it (recess
                # 'unknown', product still located in place) completes the cover time: OK without
                # lifting the hand (user 2026-11-09).  A hand alone never shows 'covered'.
                if obs.recess == 'covered':
                    if 'cover' in self._since:
                        self._since.setdefault('cover2', t)
                    else:
                        self._since['cover'] = t
                if 'cover2' in self._since and t - self._since['cover'] >= c.cover_s - 1e-9:
                    self.worked, self.state = True, 'OK'
                    self._since.pop('cover', None)
                    self._since.pop('cover2', None)
                    return self._emit(type='work', t=round(t, 3))
            if self.armed:
                self.needs_reopen = False
            elif obs.recess == 'covered':
                self.needs_reopen = True
        return None
