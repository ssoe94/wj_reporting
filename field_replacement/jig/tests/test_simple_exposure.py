"""Tests for simple/exposure.py (Controller) with a toy linear camera.

Scene model: brightness = light * exposure * gain.  The product's anchor patch is seen at
product_level = light * E / E_setup; the centre median is ~2x brighter on the empty bench.
"""
import math

from field_replacement.jig.simple.exposure import Controller, ExposureConfig, _split

CFG = ExposureConfig()
E0 = (10000.0, 6.0)                       # setting at setup


def lin(exp, gain_db):
    return exp * 10 ** (gain_db / 20)


def sample(light, setting, product=True, sleeve=False):
    """(median, saturated, near, product) of one metering sample."""
    k = light * lin(*setting) / lin(*E0)
    level = k * 1.0
    median = min(255.0, (45.0 if product else 90.0) * k)
    sat = 0.0 if median < 200 else min(1.0, (median - 200) / 55)
    if sleeve:
        sat = max(sat, 0.25)
    near = 0.0 if median < 150 else 0.05
    return median, sat, near, ((level, 0.0) if product and sat < 0.2 and not sleeve else None)


def drive(ctl, setting, frames):
    """frames: list of (light, product, sleeve).  Returns (setting, n_changes, levels)."""
    changes, levels = 0, []
    for light, product, sleeve in frames:
        m, s, n, p = sample(light, setting, product, sleeve)
        new = ctl.update(*setting, m, s, near=n, product=p)
        if new:
            setting, changes = new, changes + 1
        levels.append(light * lin(*setting) / lin(*E0))
    return setting, changes, levels


def work_shift(minutes=5):
    """Steady light; products come and go, hands and white sleeves pass."""
    frames = []
    for k in range(int(minutes * 60 / CFG.period_s)):
        phase = k % 30                                   # 15 s cycle: 9 s product, 6 s empty
        product = phase < 18
        sleeve = phase in (0, 17, 18)                    # placing / removing the product
        frames.append((1.0, product, sleeve))
    return frames


def test_real_work_at_steady_light_never_changes_exposure():
    """Gate B 2026-11-09: the old controller changed 168 times in 4.7 min of this."""
    _, changes, _ = drive(Controller(), E0, work_shift(5))
    assert changes == 0


def test_brief_partial_clipping_is_a_sleeve_not_a_light():
    ctl = Controller()
    for _ in range(3):
        assert ctl.update(*E0, 120.0, 0.30, near=0.1, product=None) is None
    new = ctl.update(*E0, 120.0, 0.30, near=0.1, product=None)        # 2 s of clipping
    assert new is not None and lin(*new) / lin(*E0) < 0.3


def test_lights_switched_on_blown_out_steps_down_at_once():
    new = Controller().update(*E0, 255.0, 0.8, near=1.0, product=None)
    assert new is not None and abs(lin(*new) / lin(*E0) - 0.25) < 0.02


def test_lights_off_steps_up_fast():
    """Black frame (lights out): fast step on the first sample.  Merely dark: two samples."""
    new = Controller().update(*E0, 4.0, 0.0, near=0.0, product=None)
    assert new is not None and lin(*new) / lin(*E0) > 3.5
    ctl = Controller()
    assert ctl.update(*E0, 8.0, 0.0, near=0.0, product=None) is None
    new = ctl.update(*E0, 8.0, 0.0, near=0.0, product=None)
    assert new is not None and lin(*new) / lin(*E0) > 3.5


def test_product_slightly_off_is_left_alone():
    ctl = Controller()
    for level in (0.6, 0.7, 1.3, 1.2, 0.58, 1.33) * 3:
        assert ctl.update(*E0, 45.0 * level, 0.0, near=0.0, product=(level, 0.0)) is None


def test_product_too_dark_or_bright_takes_small_steps():
    ctl = Controller()
    new = None
    for _ in range(CFG.p_hold):
        new = ctl.update(*E0, 20.0, 0.0, near=0.0, product=(0.45, 0.0))
    assert new is not None and 1.09 <= lin(*new) / lin(*E0) <= 1.31
    ctl = Controller()
    for _ in range(CFG.p_hold):
        new = ctl.update(*E0, 70.0, 0.0, near=0.0, product=(1.6, 0.0))
    assert new is not None and 1 / 1.31 <= lin(*new) / lin(*E0) <= 1 / 1.09


def test_product_far_off_takes_a_fast_step():
    ctl = Controller()
    ctl.update(*E0, 120.0, 0.05, near=0.5, product=(2.6, 0.2))
    new = ctl.update(*E0, 120.0, 0.05, near=0.5, product=(2.6, 0.2))
    assert new is not None and lin(*new) / lin(*E0) < 0.45


def test_lamp_glint_on_a_dark_anchor_does_not_step_down():
    """Gate B 08:40 dim test: I/O metal clipped 10 % while the patch was dark."""
    ctl = Controller()
    for _ in range(10):
        assert ctl.update(*E0, 45.0, 0.01, near=0.0, product=(0.8, 0.10)) is None
    for _ in range(CFG.p_hold - 1):
        ctl.update(*E0, 60.0, 0.01, near=0.0, product=(1.1, 0.10))
    assert ctl.update(*E0, 60.0, 0.01, near=0.0, product=(1.1, 0.10)) is not None


def test_step_up_that_would_clip_is_skipped():
    ctl = Controller()
    for _ in range(6):
        assert ctl.update(*E0, 20.0, 0.0, near=0.05, product=(0.45, 0.0)) is None


def test_light_switch_closed_loop_recovers_and_stays():
    """Lights to x0.1 and back to x1 during work: product back inside the band within 4 s
    (8 samples) after each switch, then no further changes."""
    frames = [(1.0, True, False)] * 10 + [(0.1, True, False)] * 30 + [(1.0, True, False)] * 30
    setting, changes, levels = drive(Controller(), E0, frames)
    dark, bright = levels[10:40], levels[40:]
    assert CFG.p_lo <= dark[8] <= CFG.p_hi and all(CFG.p_lo <= v <= CFG.p_hi for v in dark[8:])
    assert CFG.p_lo <= bright[8] <= CFG.p_hi and all(CFG.p_lo <= v <= CFG.p_hi for v in bright[8:])
    assert changes <= 6


def test_setup_mode_brings_the_centre_to_the_setup_target():
    """No station yet: references must be registered at a usable brightness (vision.TPL_RANGE)."""
    ctl, setting = Controller(), E0
    for _ in range(20):
        m = min(255.0, 25.0 * lin(*setting) / lin(*E0))
        new = ctl.update(*setting, m, 0.0, near=0.0, product=None, low=m / 3, setup=True)
        if new:
            setting = new
    m = 25.0 * lin(*setting) / lin(*E0)
    assert CFG.setup_target / CFG.setup_band <= m <= CFG.setup_target * CFG.setup_band


def test_sleeve_clipping_waits_but_lights_on_acts_at_once():
    """Same 40 % clipping: a sleeve leaves the dark end as it was, a light switch lifts it."""
    ctl = Controller()
    ctl.update(*E0, 50.0, 0.0, near=0.0, product=(0.9, 0.0), low=20.0)
    assert ctl.update(*E0, 140.0, 0.40, near=0.5, product=None, low=21.0) is None       # sleeve
    ctl = Controller()
    ctl.update(*E0, 50.0, 0.0, near=0.0, product=(0.9, 0.0), low=20.0)
    assert ctl.update(*E0, 200.0, 0.40, near=0.8, product=None, low=90.0) is not None  # lights


def test_lamp_spot_beside_a_dark_scene_does_not_ping_pong():
    """Retest 17:38-17:44: a lamp spot clipped > 20 % while the rest of the centre was dark; /4
    and x4 alternated every 0.5 s.  Now: at most the initial fast step and one correction."""
    def bimodal(setting):
        k = lin(*setting) / lin(*E0)
        spot, rest = min(255.0, 300 * k), min(255.0, 30 * k)
        sat = 0.25 if spot >= 250 else 0.0
        return rest, sat, (0.25 if spot >= 196 else 0.0), None, 0.9 * rest
    ctl, setting, changes = Controller(), E0, 0
    new = ctl.update(*setting, 255.0, 0.8, near=1.0, product=None, low=200.0)   # flash -> /4
    setting, changes = new, 1
    for _ in range(20):
        m, s, n, p, low = bimodal(setting)
        new = ctl.update(*setting, m, s, near=n, product=p, low=low)
        if new:
            setting, changes = new, changes + 1
    assert changes <= 3


def test_conflicting_fast_steps_are_bisected_and_stop():
    """Two fast rules that undo each other at a fixed light (too bright at >= E0, too dark
    below) converge: the steps shrink and the controller stops changing."""
    def scene(setting):
        k = lin(*setting) / lin(*E0)
        if k >= 1.0:
            return 70.0, 0.3, 0.5, None, 3.0 * k          # clipped, centre bright
        return 5.0, 0.0, 0.0, None, 3.0 * k               # nearly black; dark end scales with k
    ctl, setting, ratios = Controller(), E0, []
    new = ctl.update(*setting, 255.0, 0.8, near=1.0, product=None, low=200.0)  # light flash
    ratios.append(lin(*new) / lin(*setting)); setting = new
    for _ in range(16):
        new = ctl.update(*setting, *scene(setting)[:3], product=None, low=scene(setting)[4])
        if new:
            ratios.append(lin(*new) / lin(*setting)); setting = new
    # no neutral zone between the two rules here (worst case): the steps must still decay
    sizes = [abs(math.log(r)) for r in ratios[2:]]
    assert sizes[-1] < math.log(1.2) and max(sizes[-3:]) < max(sizes[:3])
    assert ctl.update(*setting, *scene(setting)[:3], product=None, low=scene(setting)[4]) is None


def test_long_exposures_are_whole_flicker_periods():
    for total in (9000.0, 15000.0, 25000.0, 60000.0):
        exp, _ = _split(CFG, total)
        assert exp < CFG.flicker_us or exp % CFG.flicker_us == 0
