"""V60 local operator server. The V53 application is independent."""
import argparse
import logging
import os
import re
from pathlib import Path
import sys
import threading
import time

import cv2
from flask import Flask, Response, jsonify, request
from werkzeug.serving import make_server

from .checker.single_instance import AppInstance
from .simple.live import Live
from .simple.keep_awake import keep_display_on
from .simple.operator_settings import OperatorSettings, register_operator_controls
from .simple.outputs import Outputs, signal_for
from .simple.setup import Setup, box, load_ready
from .simple.vision import WORK_W, WORK_H

ROOT = Path(__file__).resolve().parent
PORT = 8725
LOG = logging.getLogger(__name__)


def create_app(live, path, *, edge_profile=None):
    app = Flask(__name__, static_folder='static_simple', static_url_path='/ui')
    setup = Setup(live, path)
    setup_lock = threading.Lock()
    jpeg_lock = threading.Lock()
    cache = {}
    settings = OperatorSettings(live.outputs.root / 'display.json')
    monitor_instance = os.environ.get('WJ_JIG_INSTANCE', '')
    register_operator_controls(app, settings, edge_profile)

    @app.get('/')
    def operator():
        return app.send_static_file('index.html')

    @app.get('/setup')
    def setup_page():
        return app.send_static_file('setup.html')

    @app.get('/api/state')
    def state():
        return jsonify(live.snapshot() | settings.snapshot() | {'monitor': live.monitor_snapshot()})

    @app.get('/api/jig-monitor')
    def monitor():
        response = jsonify(live.monitor_snapshot())
        response.headers['Cache-Control'] = 'no-store'
        if re.fullmatch(r'[A-Za-z0-9_-]{1,80}', monitor_instance):
            response.headers['X-WJ-Jig-Instance'] = monitor_instance
        return response

    @app.post('/api/language')
    def language():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or body.get('language') not in ('ko', 'zh'):
            return jsonify(error='언어를 선택하세요. / 请选择语言。'), 400
        settings.update(language=body['language'])
        return jsonify(language=body['language'])

    @app.post('/api/display')
    def display():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or type(body.get('rotate_180')) is not bool:
            return jsonify(error='rotate_180 must be a boolean'), 400
        with setup_lock:
            if setup.step >= 2:
                return jsonify(error='영역 지정 이후에는 설정을 끝낸 뒤 회전을 바꿔 주세요. / 请完成设置后再更改旋转。'), 409
            settings.update(rotate_180=body['rotate_180'])
            return jsonify(rotate_180=body['rotate_180'])

    @app.get('/api/frame')
    def frame():
        mode = request.args.get('mode', 'operator')
        with setup_lock:
            frozen = setup.frozen if live.paused else None
            rotated = settings.rotate_180
        latest = live.slot.latest()
        with live.lock:
            if mode == 'frozen':
                packet, boxes = frozen, ()
            elif mode == 'setup' or live.paused or live.vision is None:
                packet, boxes = latest, ()
            else:
                packet, boxes = live.preview_packet or latest, live.boxes
            state = signal_for(live.state(latest, time.perf_counter()), live.cycle.needs_reopen)
        if packet is None:
            return '', 204
        key = mode if mode in ('setup', 'frozen') else 'operator'
        with jpeg_lock:
            cached = cache.get(key)
            if cached is None or (cached[0] != (packet.seq, state, rotated) and
                                  (mode == 'frozen' or cached[0][2] != rotated or time.monotonic() - cached[1] >= .2)):
                image = cv2.resize(packet.frame, (640, 400), interpolation=cv2.INTER_AREA)
                if image.ndim == 2:
                    image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
                color = {'green': (55, 210, 54), 'red_blink': (60, 60, 255),
                         'red': (60, 60, 255)}.get(state, (35, 224, 255))
                for x, y, w, h in boxes:
                    cv2.rectangle(image, (round(x*4/3), round(y*4/3)),
                                  (round((x+w)*4/3), round((y+h)*4/3)), color, 2)
                if rotated:
                    image = cv2.rotate(image, cv2.ROTATE_180)
                ok, encoded = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 78])
                if not ok:
                    return '', 503
                cached = ((packet.seq, state, rotated), time.monotonic(), encoded.tobytes())
                cache[key] = cached
            return Response(cached[2], mimetype='image/jpeg', headers={
                'Cache-Control': 'no-store', 'X-Frame-Sequence': str(cached[0][0]),
                'X-Frame-State': cached[0][1], 'X-Display-Rotate-180': str(int(cached[0][2]))})

    @app.post('/api/ack')
    def ack():
        with live.lock:
            live.cycle.ack()
        return jsonify(ok=True)

    @app.post('/api/recording')
    def record():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or type(body.get('enabled')) is not bool:
            return jsonify(error='enabled must be a boolean'), 400
        with live.lock:
            if body['enabled'] and (live.paused or live.vision is None):
                return jsonify(error='설정을 완료한 후 녹화하세요.'), 409
            live.recording = body['enabled']
        return jsonify(recording=live.recording)

    @app.post('/api/setup/<action>')
    def setup_action(action):
        with setup_lock:
            packet = live.slot.latest()
            if action in ('empty', 'capture', 'open', 'cover') and (not packet or time.perf_counter() - packet.t >= 2):
                return jsonify(error='새 카메라 영상이 없습니다.'), 409
            try:
                body = request.get_json(silent=True) or {}
                if not isinstance(body, dict):
                    raise ValueError('Invalid setup request')
                if action == 'boxes' and settings.rotate_180:
                    for name in ('anchor', 'recess', 'meter'):
                        if name == 'meter' and body.get(name) is None:
                            continue
                        x, y, w, h = box(body.get(name))
                        body[name] = [WORK_W - x - w, WORK_H - y - h, w, h]
                return jsonify(setup.run(action, body, packet))
            except ValueError as exc:
                return jsonify(error=str(exc)), 400
            except OSError:
                LOG.exception('Station save failed')
                return jsonify(error='기준 저장 실패. 로그를 확인하세요.'), 500

    return app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--selftest', action='store_true')
    parser.add_argument('--source', nargs=2, metavar=('recording', 'DIR'))
    parser.add_argument('--station', type=Path)
    parser.add_argument('--shadow-station', type=Path)
    parser.add_argument('--data-dir', type=Path)
    parser.add_argument('--managed', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.selftest:
        import numpy as np
        import wave

        with wave.open(str(ROOT / 'static_simple/audio/notify_ready_tone.wav')) as prompt:
            if prompt.getnframes() == 0:
                raise RuntimeError('Jig prompt is empty')
        ok, _ = cv2.imencode('.jpg', np.full((30, 48), 80, dtype=np.uint8))
        if not ok or not (ROOT / 'static_simple/index.html').is_file():
            raise RuntimeError('Jig runtime preflight failed')
        print('JIG SELFTEST OK')
        return 0
    if args.managed and sys.stdin is None:
        parser.error('Managed mode requires a launcher control pipe.')
    if args.source and args.source[0] != 'recording':
        parser.error('--source recording DIR expected')
    simulated = args.source is not None
    root = args.data_dir or ROOT / ('data_simple_replay' if simulated else 'data_simple')
    path = root / 'stations' / 'live'
    reference = args.station or path
    instance = AppInstance(PORT)
    existing = None
    live = None
    try:
        if not instance.available:
            print('V60 is already running on port 8725.')
            return 1
        if not simulated:
            existing = AppInstance(8724)
            if not existing.available:
                print('기존 앱을 먼저 종료하세요. / Close the V53 app before starting V60.')
                return 1
        root.mkdir(parents=True, exist_ok=True)
        handlers = [logging.FileHandler(root/'app.log', encoding='utf-8')]
        if not args.managed:
            handlers.append(logging.StreamHandler())
        logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s',
                            handlers=handlers)
        logging.getLogger('werkzeug').setLevel(logging.WARNING)
        cv2.setNumThreads(1)
        registered = load_ready(reference)
        shadow_station = load_ready(args.shadow_station) if args.shadow_station else None
        signal = None
        if not simulated:
            from .checker.signal_light import SignalLightController
            signal = SignalLightController(root/'signal_light.json')
        live = Live(Outputs(root, signal), registered, Path(args.source[1]) if simulated else None, shadow_station)
        live.start()
        LOG.info('V60 serving 127.0.0.1:%d (recording source: %s)', PORT, simulated)
        with keep_display_on(enabled=not simulated) as requested:
            live.keep_display_on = requested
            edge_profile = root/'edge_profile' if args.managed and not simulated else None
            app = create_app(live, path, edge_profile=edge_profile)
            if args.managed:
                with make_server('127.0.0.1', PORT, app, threaded=True) as server:
                    def wait_for_launcher():
                        try:
                            sys.stdin.buffer.read(1)
                        finally:
                            server.shutdown()
                    threading.Thread(target=wait_for_launcher, daemon=True).start()
                    server.serve_forever()
            else:
                app.run(host='127.0.0.1', port=PORT, use_reloader=False)
        return 0
    finally:
        if live:
            live.close()
            LOG.info('V60 shutdown complete')
        if existing:
            existing.close()
        instance.close()


if __name__ == '__main__':
    raise SystemExit(main())
