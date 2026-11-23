"""A single latest-frame slot between camera acquisition and judgment."""
from collections import deque
from dataclasses import dataclass
import json
import logging
import threading
import time

import numpy as np

from . import REVISION
from .cycle import Cycle
from .exposure import BenchMeter, FixedExposure
from .outputs import signal_for, wall_time
from .telemetry import Telemetry
from .vision import Vision

LOG = logging.getLogger(__name__)


def set_camera_fps(camera, target=10.):
    from ..checker.aravis_camera import Node
    rate = Node(camera, 'AcquisitionFrameRate', 'float')
    camera.undo.append((rate, rate.get()))
    try:
        rate.set(target)
    except Exception:
        camera.stream_off()
        try:
            rate.set(target)
        finally:
            camera.stream_on()
    actual = float(rate.get())
    if not np.isfinite(actual) or abs(actual-target) > .1:
        raise ValueError(f'Camera frame rate readback mismatch: {actual}')
    LOG.info('Camera AcquisitionFrameRate %.3f Hz', actual)
    return actual


@dataclass(frozen=True)
class Frame:
    seq: int
    t: float
    frame: np.ndarray
    wall: str
    exposure: float | None = None
    gain: float | None = None
    epoch: int = 0


class Latest:
    def __init__(self):
        self.condition = threading.Condition()
        self.packet = None

    def publish(self, packet):
        with self.condition:
            self.packet = packet
            self.condition.notify()

    def latest(self):
        with self.condition:
            return self.packet

    def after(self, seq):
        with self.condition:
            ready = lambda: self.packet is not None and self.packet.seq > seq
            return self.packet if self.condition.wait_for(ready, timeout=.1) else None


def percentiles(values):
    if not values:
        return {'p50': None, 'p95': None}
    p50, p95 = np.percentile(values, (50, 95))
    return {'p50': round(float(p50), 2), 'p95': round(float(p95), 2)}


class Live:
    def __init__(self, outputs, station=None, recording_source=None, shadow_station=None):
        self.outputs = outputs
        self.recording_source = recording_source
        self.recording = False
        self.keep_display_on = False
        self.source_done = False
        self.source_error = None
        self.camera_fault = None
        self.camera_fps = None
        self.judgment_error = None
        self.stop = threading.Event()
        self.telemetry_stop = threading.Event()
        self.slot = Latest()
        self.lock = threading.Lock()
        self.started = time.perf_counter()
        self.origin = None
        self.seq = 0
        self.vision = Vision(station) if station else None
        self.shadow_vision = Vision(shadow_station) if shadow_station else None
        self.paused = False
        self.cycle = Cycle()
        self.cycle.cycle_id = outputs.last_cycle
        self.events = deque(maxlen=100)
        self.event_count = 0
        self.processed = 0
        self.processed_sequence = 0
        self.times = deque(maxlen=100)
        self.ms = deque(maxlen=100)
        self.age_ms = deque(maxlen=100)
        self.replay_ms = deque(maxlen=20000) if recording_source else None
        self.obs = None
        self.boxes = []
        self.preview_packet = None
        self.evidence = {}
        self.exposure_change = None
        self.exposure_profile = station.exposure if station else None
        self.bench_meter = BenchMeter(self.exposure_profile) if self.exposure_profile else None
        self.exposure_request = None
        self.resume_after_exposure = False
        self.adjusting = False
        self.light_warning = False
        self.light_bad_since = None
        self.light_good_since = None
        self.day = outputs.day
        self.counts = outputs.counts.copy()
        self.telemetry = Telemetry(outputs.root, self.day, persistent=recording_source is None)
        self.threads = []

    def start(self):
        jobs = [('acquisition', self.acquire), ('judgment', self.judge),
                ('output-io', lambda: self.outputs.run(self))]
        if self.telemetry.persistent:
            jobs.append(('monitor-io', lambda: self.telemetry.persist(self.telemetry_stop)))
        self.threads = [threading.Thread(name=name, target=job, daemon=True) for name, job in jobs]
        for thread in self.threads:
            thread.start()

    def close(self):
        self.stop.set()
        for thread in self.threads[:2]:
            thread.join(4)
        self.outputs.stop.set()
        self.telemetry_stop.set()
        for thread in self.threads[2:]:
            thread.join(4)

    def publish(self, frame, t, exposure=None, gain=None, epoch=0):
        self.seq += 1
        if self.origin is None:
            self.origin = t
        self.slot.publish(Frame(self.seq, t, frame, wall_time(), exposure, gain, epoch))

    def update_exposure_profile(self, profile):
        self.exposure_profile = profile
        self.bench_meter = BenchMeter(profile) if profile else None

    def set_setup_exposure(self, value):
        exposure = FixedExposure.read(value)
        with self.lock:
            if self.recording_source or not self.paused or self.adjusting or self.exposure_request:
                raise ValueError('빈 작업대 설정에서 다시 시도하세요. / 请在空工作台设置中重试。')
            self.exposure_request = exposure

    def next_exposure(self, now, controls, epoch):
        with self.lock:
            if self.source_error or self.cycle.state != 'EMPTY':
                return None
            if self.paused:
                request = self.exposure_request
                if request is not None:
                    self.adjusting = True
                    return request.exposure_us, request.gain_db
                return None
            packet = self.preview_packet
            # The acquisition thread owns publication. With the newest published
            # frame already judged, no new cycle can begin during the camera write.
            if not self.bench_meter:
                return None
            if not packet or packet.epoch != epoch or now - packet.t > .5:
                self.bench_meter.reset_empty()
                return None
            if packet.seq != self.seq:
                return None
            empty = self.obs.present == 'no' and self.obs.pose is None and not self.obs.settling
            setting = self.bench_meter.update(now, empty, packet.frame, controls['gain_db'])
            self.adjusting = setting is not None
            return setting

    def exposure_warning(self):
        return self.light_warning or bool(self.bench_meter and self.bench_meter.warning)

    def apply_exposure(self, camera, exposure, gain):
        started = time.perf_counter()
        try:
            controls = camera.apply_auto_exposure(exposure, gain)
            return controls, camera.last_id, time.perf_counter()
        finally:
            elapsed = time.perf_counter() - started
            if elapsed > .2:
                LOG.warning('Slow acquisition apply_auto_exposure duration_s=%.3f', elapsed)

    def acquire(self):
        if self.recording_source:
            try:
                from ..tools.replay_simple import frames
                origin = time.perf_counter()
                for elapsed, frame in frames(self.recording_source):
                    target = origin + elapsed
                    if self.stop.wait(max(0., target - time.perf_counter())):
                        break
                    self.publish(frame, target)
            except Exception as exc:
                self.source_error = str(exc)
                LOG.exception('Recording source failed')
            finally:
                self.source_done = True
            return
        from ..checker.aravis_camera import AravisCamera, CameraTimeoutError
        epoch = 0
        while not self.stop.is_set():
            camera = AravisCamera()
            retry = time.perf_counter()
            opened = False
            try:
                camera.open()
                opened = True
                self.camera_fps = set_camera_fps(camera)
                controls = camera.get_controls()
                applied_at, discard_frames = None, 0
                try:
                    profile = self.exposure_profile
                    exposure_file = self.outputs.root / 'exposure.json'
                    if profile is None and exposure_file.is_file():
                        profile = FixedExposure.read(json.loads(exposure_file.read_text(encoding='utf-8')))
                    if profile is not None:
                        controls, _, applied_at = self.apply_exposure(camera, profile.exposure_us, profile.gain_db)
                        discard_frames = 2
                except (KeyError, ValueError, OSError):
                    LOG.warning('Saved fixed exposure could not be applied', exc_info=True)
                    raise
                epoch += 1
                last = time.perf_counter()
                while not self.stop.is_set():
                    read_started = time.perf_counter()
                    try:
                        frame = camera.read_mono()
                    except CameraTimeoutError:
                        if time.perf_counter() - last >= 2:
                            raise
                        continue
                    finally:
                        read_finished = time.perf_counter()
                        if read_finished - read_started > .5:
                            LOG.warning('Slow acquisition read_mono duration_s=%.3f read_metrics=%s since_apply_s=%s',
                                        read_finished - read_started, camera.read_metrics,
                                        round(read_finished - applied_at, 3) if applied_at is not None else None)
                    last = time.perf_counter()
                    self.source_error = None
                    self.camera_fault = None
                    if discard_frames:
                        discard_frames -= 1
                        continue
                    setting = self.next_exposure(last, controls, epoch)
                    if setting is not None:
                        try:
                            controls, _, applied_at = self.apply_exposure(camera, *setting)
                            epoch += 1
                            discard_frames = 2
                            self.exposure_change = (time.perf_counter(), controls['exposure_us'], controls['gain_db'])
                            self.telemetry.add('exposure_adjustments', wall_time()[:10])
                            LOG.info('Exposure %.1f us, gain %.2f dB', *self.exposure_change[1:])
                            with self.lock:
                                self.exposure_request = None
                                if self.resume_after_exposure:
                                    self.resume_after_exposure = self.paused = False
                        finally:
                            with self.lock:
                                if not self.resume_after_exposure:
                                    self.exposure_request = None
                                self.adjusting = False
                        continue  # the frame read before the write has the previous setting
                    self.publish(frame, last, controls['exposure_us'], controls['gain_db'], epoch)
            except Exception as exc:
                retry = time.perf_counter()
                if self.camera_fault is None:
                    self.telemetry.add('camera_faults', wall_time()[:10])
                self.camera_fault = ('timeout' if isinstance(exc, CameraTimeoutError) else
                                     'acquisition' if opened else 'open')
                self.source_error = str(exc)
                LOG.warning('Camera retry in 3 seconds: %s', exc)
            finally:
                self.camera_fps = None
                try:
                    camera.close()
                except Exception as exc:
                    LOG.warning('Camera cleanup failed: %s', exc)
            self.stop.wait(max(0., retry + 3 - time.perf_counter()))

    def judge(self):
        seq = 0
        while not self.stop.is_set():
            packet = self.slot.after(seq)
            if packet is None:
                continue
            seq = packet.seq
            with self.lock:
                shadow = self.shadow_active()
                vision = None if self.paused else self.shadow_vision if shadow else self.vision
            if vision is None:
                continue
            try:
                started = time.perf_counter()
                obs = vision.observe(packet.frame, packet.t)
                with self.lock:
                    current = self.shadow_vision if self.shadow_active() else self.vision
                    if current is not vision or self.paused:
                        continue
                    if shadow:
                        self.record_metrics(packet, started)
                    else:
                        self.accept(packet, obs, started)
            except Exception as exc:
                self.judgment_error = str(exc)
                LOG.exception('Judgment failed')

    def accept(self, packet, obs, started):
        cycle = self.cycle
        if self.bench_meter and (cycle.state != 'EMPTY' or obs.present != 'no' or obs.pose is not None or obs.settling):
            self.bench_meter.reset_empty()
        poor = (obs.saturated > .20 or obs.median < 8 or
                (obs.product_level is not None and not .55 <= obs.product_level <= 1.65))
        if poor:
            self.light_good_since = None
            if self.light_bad_since is None:
                self.light_bad_since = packet.t
            if packet.t - self.light_bad_since >= 2:
                self.light_warning = True
        else:
            self.light_bad_since = None
            if self.light_good_since is None:
                self.light_good_since = packet.t
            if packet.t - self.light_good_since >= 2:
                self.light_warning = False
        self.cycle.update(obs)
        for event in cycle.events:
            self.events.append(event | {'elapsed': round(event['t'] - self.origin, 3)})
            self.event_count += 1
            LOG.info('Cycle event %s', self.events[-1])
            number = event['cycle']
            if event['type'] == 'enter':
                self.evidence[number] = {'enter': packet, 'last': packet}
            elif event['type'] == 'work':
                self.evidence[number]['work'] = packet
            elif event['type'] == 'result':
                evidence = self.evidence.pop(number)
                work = evidence.get('work')
                photo = work if event['result'] == 'OK' else evidence['last']
                record = dict(cycle=number, result=event['result'], reason=event['reason'],
                              t_enter=evidence['enter'].t, t_work=work.t if work else None,
                              t_exit=packet.t, wall_time=packet.wall, revision=REVISION,
                              exposure=photo.exposure, gain=photo.gain)
                self.outputs.submit(record, photo.frame)
                self.roll_day(packet.wall[:10])
                self.counts[event['result']] += 1
                self.telemetry.add('observed_judgments', packet.wall[:10],
                                   duration=packet.t - evidence['enter'].t)
        cycle.events.clear()
        if obs.present == 'yes' and cycle.cycle_id in self.evidence:
            self.evidence[cycle.cycle_id]['last'] = packet
        self.preview_packet = packet
        self.obs = obs
        self.boxes = []
        if obs.pose is not None and self.vision.last:
            hit, index = self.vision.last
            _, _, width, height = self.vision.st.anchors[index].box
            self.boxes.append((hit.x, hit.y, round(width * hit.s), round(height * hit.s)))
        if obs.recess_box:
            self.boxes.append(obs.recess_box)
        self.record_metrics(packet, started)

    def record_metrics(self, packet, started):
        elapsed = (time.perf_counter() - started) * 1000
        if elapsed > 60:
            LOG.info('Slow judgment seq=%d ms=%.1f', packet.seq, elapsed)
        self.processed += 1
        self.processed_sequence = packet.seq
        self.times.append(started)
        self.ms.append(elapsed)
        if self.replay_ms is not None:
            self.replay_ms.append(elapsed)
        self.age_ms.append(max(0., (started - packet.t) * 1000))

    def roll_day(self, day):
        if day != self.day:
            self.day = day
            self.counts = dict.fromkeys(self.counts, 0)

    def shadow_active(self):
        return self.shadow_vision is not None and self.vision is None and not self.paused

    def state(self, packet, now):
        if now - (packet.t if packet else self.started) >= 2:
            return 'CAMERA_LOST'
        if self.vision is None or self.paused or packet is None:
            return 'SETUP'
        return self.cycle.state

    def signal_state(self):
        with self.lock:
            state = self.state(self.slot.latest(), time.perf_counter())
            if state == 'EMPTY' and self.exposure_warning():
                return 'red_blink'
            return signal_for(state, self.cycle.needs_reopen)

    def monitor_snapshot(self):
        now = time.perf_counter()
        packet = self.slot.latest()
        today = wall_time()[:10]
        with self.lock:
            counts = self.counts.copy() if self.day == today else dict.fromkeys(self.counts, 0)
            fault = self.camera_fault
        signal = self.outputs.snapshot()
        if self.recording_source is not None:
            camera_state, signal_state, fault = 'simulated', 'simulated', None
        else:
            if fault or now - (packet.t if packet else self.started) >= 2:
                camera_state, fault = 'fault', fault or 'no_frames'
            else:
                camera_state = 'ready' if packet else 'waiting'
            if signal.get('enabled') is not True:
                signal_state = 'disabled'
            elif signal.get('connected') is True:
                signal_state = 'connected'
            else:
                signal_state = 'fault' if signal.get('error') else 'waiting'
        return {'schema': 1, 'running': not self.stop.is_set(),
                'mode': 'replay' if self.recording_source is not None else 'live',
                'camera': camera_state, 'camera_fault': fault, 'signal': signal_state,
                'counts': counts, **self.telemetry.snapshot(today)}

    def snapshot(self):
        now = time.perf_counter()
        packet = self.slot.latest()
        with self.lock:
            self.roll_day(wall_time()[:10])
            fps = ((len(self.times) - 1) / (self.times[-1] - self.times[0])
                   if len(self.times) > 1 and self.times[-1] > self.times[0] else 0.)
            replay = None
            if self.source_done and self.replay_ms and packet and self.processed_sequence == packet.seq:
                replay = percentiles(self.replay_ms) | {'frames': len(self.replay_ms)}
            return dict(revision=REVISION, keep_display_on=self.keep_display_on, shadow=self.shadow_active(), state=self.state(packet, now), cycle_state=self.cycle.state,
                        cycle=self.cycle.cycle_id, needs_reopen=self.cycle.needs_reopen,
                        counts=self.counts.copy(), fps=round(fps, 2), processing_ms=percentiles(self.ms),
                        frame_age_ms=percentiles(self.age_ms), latest_age_ms=round((now - packet.t)*1000, 1) if packet else None,
                        camera_fps=self.camera_fps, light_warning=self.exposure_warning(),
                        exposure_pending=bool(self.exposure_request or self.adjusting),
                        exposure=packet.exposure if packet else None, gain=packet.gain if packet else None,
                        settling=self.obs.settling if self.obs else False,
                        saturated=self.obs.saturated if self.obs else None,
                        median=self.obs.median if self.obs else None, acquired=packet.seq if packet else 0,
                        processed=self.processed, processed_sequence=self.processed_sequence,
                        replay_processing_ms=replay,
                        events=list(self.events), event_count=self.event_count, source_done=self.source_done,
                        source_error=self.source_error, judgment_error=self.judgment_error,
                        setup_active=self.paused, recording=self.recording, signal=self.outputs.snapshot())
