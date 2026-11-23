"""Run evidence, optional recording and light commands away from judgment."""
import csv
from datetime import datetime
import json
import logging
from pathlib import Path
from queue import Empty, SimpleQueue
import threading

import cv2

from .signal_port import SignalPortRecovery

RESULTS = ('OK', 'NG', 'INCOMPLETE')
LOG = logging.getLogger(__name__)


def wall_time():
    return datetime.now().astimezone().isoformat(timespec='milliseconds')


def write_json(path, value):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


def signal_for(state, reopen=False):
    if state == 'WAIT_WORK':
        return 'yellow_blink' if reopen else 'yellow'
    return {'EMPTY': 'yellow_blink', 'OK': 'green', 'ALARM': 'red',
            'CAMERA_LOST': 'red_blink', 'SETUP': 'off'}[state]


class Recording:
    def __init__(self, root):
        self.directory = root / 'recordings' / datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        self.directory.mkdir(parents=True)
        self.index = (self.directory / 'frames.jsonl').open('w', encoding='utf-8')
        self.writer = None
        self.segment = 0
        self.frame_index = 0
        self.last_t = float('-inf')

    def append(self, packet):
        if packet.t - self.last_t < .1 - 1e-9:
            return
        if not self.writer or self.frame_index == 600:
            if self.writer:
                self.writer.release()
            self.segment += 1
            self.frame_index = 0
            self.name = f'capture_{self.segment:04d}.avi'
            self.writer = cv2.VideoWriter(str(self.directory / self.name),
                                         cv2.VideoWriter_fourcc(*'MJPG'), 10, (960, 600))
            if not self.writer.isOpened():
                raise OSError('AVI writer unavailable')
        frame = cv2.resize(packet.frame, (960, 600), interpolation=cv2.INTER_AREA)
        if frame.ndim == 2:
            frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
        self.writer.write(frame)
        row = dict(source_time=packet.t, wall_time=packet.wall, source_sequence=packet.seq,
                   epoch=packet.epoch, segment=self.name, frame_index=self.frame_index)
        self.index.write(json.dumps(row) + '\n')
        self.index.flush()
        self.frame_index += 1
        self.last_t = packet.t

    def close(self):
        if self.writer:
            self.writer.release()
        self.index.close()


class Outputs:
    def __init__(self, root, signal=None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.signal = signal
        self.signal_port = SignalPortRecovery()
        self.desired = 'off'
        self.error = None
        self.directory = None
        self.jobs = SimpleQueue()
        self.counts = {key: 0 for key in RESULTS}
        self.day = wall_time()[:10]
        self.last_cycle = 0
        for path in (self.root / 'history').glob('*/*.json'):
            number, _, result = path.stem.partition('_')
            if number.isdecimal() and result in RESULTS:
                self.last_cycle = max(self.last_cycle, int(number))
                if path.parent.name == self.day:
                    self.counts[result] += 1
        self.stop = threading.Event()

    def submit(self, result, frame):
        self.jobs.put((result, frame))

    def save(self, result, frame):
        directory = self.root / 'history' / result['wall_time'][:10]
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{result['cycle']}_{result['result']}"
        if frame is not None:
            ok, jpeg = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if not ok:
                raise OSError('history JPEG encoding failed')
            image = path.with_suffix('.jpg')
            temporary = image.with_suffix('.tmp')
            temporary.write_bytes(jpeg.tobytes())
            temporary.replace(image)
        write_json(path.with_suffix('.json'), result)
        with (self.root / 'history.csv').open('a', newline='', encoding='utf-8') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(result))
            if stream.tell() == 0:
                writer.writeheader()
            writer.writerow(result)

    def snapshot(self):
        signal = self.signal
        return (self.signal_port.decorate(signal.snapshot()) if signal else {'mode': 'simulated'}) | {
            'requested': self.desired, 'io_error': self.error, 'recording_dir': self.directory}

    def run(self, live):
        recording = None
        last_signal = None
        try:
            while not self.stop.is_set() or not self.jobs.empty():
                try:
                    self.desired = live.signal_state()
                    if self.signal and self.desired != last_signal:
                        self.signal.set_state(self.desired)
                        last_signal = self.desired
                    if self.signal and not self.stop.is_set():
                        replacement = self.signal_port.check(self.signal, self.desired)
                        if replacement is not None:
                            self.signal = replacement
                    try:
                        job = self.jobs.get_nowait()
                    except Empty:
                        job = None
                    if job:
                        self.save(*job)
                    if live.recording and not self.stop.is_set():
                        if recording is None:
                            recording = Recording(self.root)
                            self.directory = str(recording.directory)
                        packet = live.slot.latest()
                        if packet:
                            recording.append(packet)
                    elif recording:
                        recording.close()
                        recording = None
                except Exception as exc:
                    self.error = str(exc)
                    LOG.exception('Output I/O failed')
                    if recording:
                        recording.close()
                        recording = None
                        live.recording = False
                if self.jobs.empty():
                    self.stop.wait(.04)
        finally:
            if recording:
                recording.close()
            if self.signal:
                self.signal.close()
