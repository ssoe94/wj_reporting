"""Recover moved or unresponsive signal lights outside the inspection loop."""
from collections import deque
import logging
import time

from ..checker.signal_light import SignalLightController, ports

LOG = logging.getLogger(__name__)
CH340 = (0x1A86, 0x7523)


class SignalPortRecovery:
    def __init__(self):
        self.next_check = 0.
        self.last_scan = float('-inf')
        self.missing_port = None
        self.rebound_port = None
        self.reopened_port = None
        self.unanswered_since = None
        self.last_reopen = float('-inf')
        self.reopen_attempts = deque()
        self.reopen_stopped = False

    def check(self, signal, desired='off'):
        now = time.monotonic()
        if now < self.next_check:
            return
        self.next_check = now + .25
        state = signal.snapshot()
        if state['connected'] or not state['enabled'] or not state['error']:
            self.missing_port = None
            self.unanswered_since = None
            self.last_scan = float('-inf')
            if state['connected'] and state['confirmed'] == state['desired']:
                self.reopen_attempts.clear()
                self.reopen_stopped = False
            return

        retry_at = float('inf')
        if state['error'] == 'port_missing':
            self.unanswered_since = None
        else:
            if self.unanswered_since is None:
                self.unanswered_since = now
            while self.reopen_attempts and now - self.reopen_attempts[0] >= 600:
                self.reopen_attempts.popleft()
            self.reopen_stopped |= len(self.reopen_attempts) >= 5
            if not self.reopen_stopped:
                retry_at = max(self.unanswered_since + 10.001, self.last_reopen + 30)

        if now < self.last_scan + 5 and not self.last_scan < retry_at <= now:
            return
        self.last_scan = now
        old = state['port']
        try:
            available = ports(refresh=True)
            self.missing_port = None if any(row['device'] == old for row in available) else old
            if self.missing_port:
                candidates = [row['device'] for row in available if (row['vid'], row['pid']) == CH340]
                if len(candidates) == 1:
                    new, = candidates
                    signal.configure({'port': new})
                    self.rebound_port = new
                    self.reopened_port = None
                    self.missing_port = None
                    LOG.warning('Signal USB port automatically reconfigured: %s -> %s', old, new)
            elif now >= retry_at:
                return self.reopen(signal, old, desired, now)
        except (OSError, ValueError):
            LOG.debug('Signal USB port recovery could not complete', exc_info=True)

    def reopen(self, signal, port, desired, now):
        self.last_reopen = now
        self.reopen_attempts.append(now)
        try:
            if signal.close()['status'] != 'closed':
                raise RuntimeError('Previous signal controller did not close')
            replacement = SignalLightController(signal.path)
            replacement.set_state(desired)
        except (OSError, RuntimeError, ValueError) as exc:
            LOG.warning('Signal light reconnect failed on %s: %s', port, exc)
            return None
        self.reopened_port = port
        self.rebound_port = None
        LOG.warning('Signal light controller reopened on %s', port)
        return replacement

    def decorate(self, state):
        if not state['connected'] and state['port'] == self.missing_port and self.missing_port:
            state['error'] = 'port_missing'
        if state['connected'] and state['port'] == self.rebound_port:
            state['auto_reconnected_port'] = self.rebound_port
        if state['connected'] and state['port'] == self.reopened_port and state['confirmed'] == state['desired']:
            state['reopened'] = True
        return state
