import threading
from types import SimpleNamespace

from field_replacement.jig.app_simple import create_app
from field_replacement.jig.simple import keep_awake
from field_replacement.jig.simple.live import Live
from field_replacement.jig.simple.outputs import Outputs


def test_live_request_and_release_use_caller_thread_and_publish_status(tmp_path, monkeypatch, caplog):
    calls = []
    monkeypatch.setattr(keep_awake, 'os', SimpleNamespace(name='nt'))
    def request(flags):
        calls.append((flags, threading.get_ident()))
        return 0x80000000
    monkeypatch.setattr(keep_awake, '_request', request)
    live = Live(Outputs(tmp_path))
    client = create_app(live, tmp_path/'stations/live').test_client()
    with caplog.at_level('INFO'), keep_awake.keep_display_on(enabled=True) as requested:
        live.keep_display_on = requested
        assert client.get('/api/state').json['keep_display_on'] is True
        assert calls == [(0x80000003, threading.get_ident())]
    assert calls == [(0x80000003, threading.get_ident()), (0x80000000, threading.get_ident())]
    assert 'Keep display on: requested' in caplog.text
    calls.clear()
    try:
        with keep_awake.keep_display_on(enabled=True):
            raise RuntimeError('server stopped')
    except RuntimeError:
        pass
    assert [flags for flags, _ in calls] == [0x80000003, 0x80000000]


def test_replay_skips_api_and_failed_or_unavailable_requests_stay_false(tmp_path, monkeypatch, caplog):
    calls = []
    monkeypatch.setattr(keep_awake, 'os', SimpleNamespace(name='nt'))
    def request(flags):
        calls.append(flags)
        return 0
    monkeypatch.setattr(keep_awake, '_request', request)
    with keep_awake.keep_display_on(enabled=False) as requested:
        assert requested is False
    assert calls == []
    live = Live(Outputs(tmp_path))
    with keep_awake.keep_display_on(enabled=True) as requested:
        live.keep_display_on = requested
        assert create_app(live, tmp_path/'stations/live').test_client().get('/api/state').json['keep_display_on'] is False
    assert calls == [0x80000003]
    assert 'request returned zero' in caplog.text
    def failing_request(flags):
        raise OSError('API failure')
    monkeypatch.setattr(keep_awake, '_request', failing_request)
    with keep_awake.keep_display_on(enabled=True) as requested:
        assert requested is False
    assert 'request failed' in caplog.text
    monkeypatch.setattr(keep_awake, 'os', SimpleNamespace(name='posix'))
    with keep_awake.keep_display_on(enabled=True) as requested:
        assert requested is False
    assert 'Windows API unavailable' in caplog.text
