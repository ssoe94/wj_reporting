"""Persistent display and PC audio preferences for V60."""
import logging
import threading

from flask import json, jsonify, request

from .outputs import write_json

LOG = logging.getLogger(__name__)


class OperatorSettings:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        try:
            values = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
            self.values = values if isinstance(values, dict) else {}
        except (OSError, ValueError):
            LOG.warning('Display settings unreadable', exc_info=True)
            self.values = {}

    @property
    def rotate_180(self):
        return self.values.get('rotate_180') is True

    def snapshot(self):
        volume = self.values.get('sound_volume')
        return dict(language='zh' if self.values.get('language') == 'zh' else 'ko',
                    display_rotate_180=self.rotate_180,
                    sound_enabled=self.values.get('sound_enabled') is not False,
                    sound_volume=volume if type(volume) is int and 0 <= volume <= 100 else 70)

    def update(self, **fields):
        with self.lock:
            updated = self.values | fields
            write_json(self.path, updated)
            self.values = updated


def register_operator_controls(app, settings, edge_profile):
    window_lock = threading.Lock()

    @app.post('/api/sound')
    def sound():
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or type(body.get('enabled')) is not bool
                or type(body.get('volume')) is not int or not 0 <= body['volume'] <= 100):
            return jsonify(error='소리 설정이 올바르지 않습니다. / 声音设置无效。'), 400
        settings.update(sound_enabled=body['enabled'], sound_volume=body['volume'])
        return jsonify(enabled=body['enabled'], volume=body['volume'])

    @app.post('/api/window')
    def window():
        if edge_profile is None:
            return jsonify(error='V60 실행기로 작업 화면을 열어 주세요. / 请通过 V60 启动器打开。'), 409
        if request.headers.get('Origin') != 'http://127.0.0.1:8725' or not request.is_json:
            return jsonify(error='작업자 화면에서 전환해 주세요. / 请从工作页面切换。'), 403
        from ..tools.v60_window import toggle_fullscreen
        with window_lock:
            try:
                return jsonify(fullscreen=toggle_fullscreen(edge_profile))
            except (OSError, RuntimeError, ValueError):
                LOG.warning('V60 Edge window could not switch fullscreen', exc_info=True)
                return jsonify(error='V60 창을 전환하지 못했습니다. / 无法切换 V60 窗口。'), 409
