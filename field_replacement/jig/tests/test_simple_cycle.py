"""Pure state-machine tests for simple/cycle.py (V60).  No camera, no files."""

from field_replacement.jig.simple.cycle import Cycle
from field_replacement.jig.simple.vision import Observation

P = (50, 60)


def feed(cyc, t0, t1, present, recess, pose=P, dt=0.1):
    """Feed constant observations from t0 (inclusive) to t1 (exclusive). Returns the next t."""
    t = t0
    while t < t1 - 1e-9:
        cyc.update(Observation(t=round(t, 3), present=present, recess=recess, pose=pose))
        t += dt
    return t


def results(cyc):
    return [e['result'] for e in cyc.events if e['type'] == 'result']


def placed_open(cyc, t=0.0):
    t = feed(cyc, t, t + 1.0, 'no', 'unknown', None)
    t = feed(cyc, t, t + 1.5, 'yes', 'open')
    assert cyc.state == 'WAIT_WORK' and cyc.armed
    return t


def test_normal_cover_gives_ok_immediately_and_on_exit():
    c = Cycle()
    t = placed_open(c)
    t = feed(c, t, t + 0.6, 'yes', 'covered')
    assert c.state == 'OK'
    t = feed(c, t, t + 2.0, 'yes', 'open')            # jig removed again: still OK
    t = feed(c, t, t + 1.2, 'no', 'unknown', None)
    assert results(c) == ['OK'] and c.state == 'EMPTY'


def test_exit_without_cover_is_ng_and_ack_resumes():
    c = Cycle()
    t = placed_open(c)
    t = feed(c, t, t + 1.2, 'no', 'unknown', None)
    assert results(c) == ['NG'] and c.state == 'ALARM' and c.signal() == 'red'
    c.ack()
    assert c.state == 'EMPTY'
    placed_open(c, t)
    assert c.cycle_id == 2 and not c.worked


def test_hand_only_never_counts_as_cover():
    c = Cycle()
    t = placed_open(c)
    t = feed(c, t, t + 5.0, 'unsure', 'unknown')
    assert c.state == 'WAIT_WORK' and not c.worked


def test_jig_beside_product_keeps_recess_open_so_ng():
    c = Cycle()
    t = placed_open(c)
    t = feed(c, t, t + 4.0, 'yes', 'open')
    t = feed(c, t, t + 1.2, 'no', 'unknown', None)
    assert results(c) == ['NG']


def test_entered_already_covered_needs_reopen_and_is_incomplete():
    c = Cycle()
    t = feed(c, 0, 1.0, 'no', 'unknown', None)
    t = feed(c, t, t + 2.0, 'yes', 'covered')
    assert c.state == 'WAIT_WORK' and not c.armed and c.needs_reopen
    t = feed(c, t, t + 1.2, 'no', 'unknown', None)
    assert results(c) == ['INCOMPLETE']


def test_open_then_quick_jig_while_placing_is_armed():
    c = Cycle()
    t = feed(c, 0, 1.0, 'no', 'unknown', None)
    t = feed(c, t, t + 0.4, 'yes', 'open', pose=(40, 60), dt=0.1)   # still sliding into place
    t = feed(c, t, t + 2.0, 'yes', 'covered')
    assert c.state == 'OK'


def test_hand_frames_between_covered_frames_do_not_reset_cover():
    """Hand frames never reset the cover time; since 2026-11-09 they also complete it (OK while
    the hand is still on the jig) instead of waiting for the next covered frame."""
    c = Cycle()
    t = placed_open(c)
    t = feed(c, t, t + 0.2, 'yes', 'covered')
    t = feed(c, t, t + 0.1, 'unsure', 'unknown')
    assert c.state == 'WAIT_WORK'                       # 0.3 s < cover_s
    t = feed(c, t, t + 0.2, 'unsure', 'unknown')
    assert c.state == 'OK'


def test_open_frame_resets_cover_timer():
    c = Cycle()
    t = placed_open(c)
    t = feed(c, t, t + 0.2, 'yes', 'covered')
    t = feed(c, t, t + 0.2, 'yes', 'open')
    t = feed(c, t, t + 0.2, 'yes', 'covered')
    assert c.state == 'WAIT_WORK'


def test_slow_processing_never_faults_a_cycle():
    c = Cycle()
    t = feed(c, 0, 2.0, 'no', 'unknown', None, dt=1.0)
    t = feed(c, t, t + 3.0, 'yes', 'open', dt=1.0)
    t = feed(c, t, t + 3.0, 'yes', 'covered', dt=1.0)
    assert c.state == 'OK'
    t = feed(c, t, t + 3.0, 'no', 'unknown', None, dt=1.0)
    assert results(c) == ['OK']


def test_camera_gap_then_product_gone_is_incomplete_not_ng_or_ok():
    c = Cycle()
    t = placed_open(c)
    t += 5.0                                             # no frames for 5 s
    t = feed(c, t, t + 1.2, 'no', 'unknown', None)
    assert results(c) == ['INCOMPLETE']


def test_camera_gap_with_same_product_in_place_continues():
    c = Cycle()
    t = placed_open(c)
    t += 5.0
    t = feed(c, t, t + 1.0, 'yes', 'open')
    t = feed(c, t, t + 0.6, 'yes', 'covered')
    t = feed(c, t, t + 1.2, 'no', 'unknown', None)
    assert results(c) == ['OK']


def test_slow_slide_is_not_a_swap():
    c = Cycle()
    t = placed_open(c)
    for k in range(40):                                  # 2 px per frame, 80 px total
        c.update(Observation(t=round(t, 3), present='yes', recess='open', pose=(P[0] + 2 * k, P[1])))
        t += 0.1
    assert results(c) == [] and c.cycle_id == 1


def alternate(cyc, t, n, first, second, dt=0.1):
    """n frames alternating (present, recess) pairs first/second; returns next t."""
    for k in range(n):
        present, recess = first if k % 2 == 0 else second
        cyc.update(Observation(t=round(t, 3), present=present, recess=recess, pose=P))
        t += dt
    return t


def test_dim_light_reopen_with_open_unknown_flicker_arms_and_ok():
    """REVIEW_011 (Gate B 08:40, dim light, cycle 23): product arrived covered -> prompt; the
    lifted jig showed an open recess that flickered open/unknown every frame, so the strict
    0.3 s run never armed and the prompt repeated on every re-cover."""
    c = Cycle()
    t = feed(c, 0, 1.0, 'no', 'unknown', None)
    t = feed(c, t, t + 1.0, 'yes', 'covered')
    assert c.state == 'WAIT_WORK' and c.needs_reopen
    t = alternate(c, t, 8, ('yes', 'open'), ('unsure', 'unknown'))
    assert c.armed and not c.needs_reopen
    t = alternate(c, t, 10, ('yes', 'covered'), ('unsure', 'unknown'))
    assert c.state == 'OK' and not c.needs_reopen
    t = feed(c, t, t + 1.2, 'no', 'unknown', None)
    assert results(c) == ['OK']


def test_dim_light_flicker_while_placing_arms_before_enter():
    """Open/unknown flicker on the bench before the product settles still arms it."""
    c = Cycle()
    t = feed(c, 0, 1.0, 'no', 'unknown', None)
    t = alternate(c, t, 6, ('unsure', 'open'), ('unsure', 'unknown'))   # being placed, not still
    t = feed(c, t, t + 0.7, 'yes', 'covered')                          # jig on at once
    assert c.state in ('WAIT_WORK', 'OK') and c.armed and not c.needs_reopen


def test_one_open_frame_among_unknown_frames_does_not_arm():
    c = Cycle()
    t = feed(c, 0, 1.0, 'no', 'unknown', None)
    t = feed(c, t, t + 0.1, 'yes', 'open')
    t = feed(c, t, t + 1.0, 'yes', 'unknown')
    assert c.state == 'WAIT_WORK' and not c.armed


def test_reopen_prompt_stays_on_through_hand_frames_until_open_is_seen():
    c = Cycle()
    t = feed(c, 0, 1.0, 'no', 'unknown', None)
    t = feed(c, t, t + 1.0, 'yes', 'covered')
    assert c.needs_reopen
    t = alternate(c, t, 11, ('unsure', 'unknown'), ('yes', 'covered'))   # ends on a hand frame
    assert c.needs_reopen and not c.worked                # no blinking, still no OK
    t = feed(c, t, t + 0.5, 'yes', 'open')
    assert c.armed and not c.needs_reopen


# ---- user-confirmed policies (2026-11-06). Changing these needs the user's approval. ---------

def test_policy_brief_hand_held_cover_is_ok():
    """17:00 recording 113 s: jig held in the hand, pressed on ~1 s, lifted away -> OK."""
    c = Cycle()
    t = placed_open(c)
    for k in range(10):                                  # hand + jig: covered / hand frames alternate
        if k % 2 == 0:
            c.update(Observation(t=round(t, 3), present='yes', recess='covered', pose=P))
        else:
            c.update(Observation(t=round(t, 3), present='unsure', recess='unknown', pose=P))
        t += 0.1
    t = feed(c, t, t + 2.0, 'yes', 'open')               # jig taken away again
    t = feed(c, t, t + 1.2, 'no', 'unknown', None)
    assert results(c) == ['OK']


def test_policy_entered_covered_then_recovered_is_ok():
    """Product arrives with the jig already on: prompt re-cover; lift + cover again -> OK."""
    c = Cycle()
    t = feed(c, 0, 1.0, 'no', 'unknown', None)
    t = feed(c, t, t + 2.0, 'yes', 'covered')
    assert c.state == 'WAIT_WORK' and c.needs_reopen
    t = feed(c, t, t + 0.5, 'yes', 'open')               # jig lifted
    assert c.armed and not c.needs_reopen
    t = feed(c, t, t + 0.6, 'yes', 'covered')            # covered again
    assert c.state == 'OK'
    t = feed(c, t, t + 1.2, 'no', 'unknown', None)
    assert results(c) == ['OK']


def test_policy_entered_covered_and_removed_is_incomplete():
    """Product arrives covered and leaves without re-cover -> INCOMPLETE (red), never OK."""
    c = Cycle()
    t = feed(c, 0, 1.0, 'no', 'unknown', None)
    t = feed(c, t, t + 3.0, 'yes', 'covered')
    assert c.state == 'WAIT_WORK' and not c.worked
    t = feed(c, t, t + 1.2, 'no', 'unknown', None)
    assert results(c) == ['INCOMPLETE'] and c.state == 'ALARM'


def test_policy_hand_left_on_jig_is_ok_without_lifting():
    """User 2026-11-09: the jig is seen, then the hand stays on it (recess hidden) -> OK at once,
    not only after the hand is lifted."""
    c = Cycle()
    t = placed_open(c)
    t = feed(c, t, t + 0.2, 'yes', 'covered')            # jig put on: seen for 2 frames
    t = feed(c, t, t + 0.4, 'unsure', 'unknown')         # hand resting on the jig
    assert c.state == 'OK' and c.worked
    t = feed(c, t, t + 2.0, 'unsure', 'unknown')
    t = feed(c, t, t + 1.2, 'no', 'unknown', None)
    assert results(c) == ['OK']


def test_one_covered_frame_then_hand_is_not_ok():
    c = Cycle()
    t = placed_open(c)
    t = feed(c, t, t + 0.1, 'yes', 'covered')            # a single frame could be a passing jig
    t = feed(c, t, t + 2.0, 'unsure', 'unknown')
    assert c.state == 'WAIT_WORK' and not c.worked


def test_hand_frames_do_not_count_when_the_product_moves():
    c = Cycle()
    t = placed_open(c)
    t = feed(c, t, t + 0.2, 'yes', 'covered')
    for k in range(10):                                   # product dragged while the hand is on it
        c.update(Observation(t=round(t, 3), present='unsure', recess='unknown', pose=(50 + 15 * (k + 1), 60)))
        t += 0.1
    assert c.state == 'WAIT_WORK' and not c.worked


def test_lost_then_far_away_is_a_new_product():
    c = Cycle()
    t = placed_open(c)
    t = feed(c, t, t + 0.6, 'yes', 'covered')
    t = feed(c, t, t + 0.5, 'unsure', 'unknown', None)   # lifted: anchor lost < exit_s
    t = feed(c, t, t + 1.0, 'yes', 'open', pose=(150, 60))
    assert results(c) == ['OK'] and c.cycle_id == 2 and c.state == 'WAIT_WORK' and not c.worked
