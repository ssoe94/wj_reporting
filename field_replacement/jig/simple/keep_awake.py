"""A main-thread display request scoped to the lifetime of the live server."""
from contextlib import contextmanager
import ctypes
import logging
import os

LOG = logging.getLogger(__name__)
CONTINUOUS = 0x80000000
REQUIRED = CONTINUOUS | 0x00000001 | 0x00000002


def _request(flags):
    call = ctypes.WinDLL('kernel32').SetThreadExecutionState
    call.argtypes = [ctypes.c_uint32]
    call.restype = ctypes.c_uint32
    return call(flags)


@contextmanager
def keep_display_on(enabled):
    requested = False
    if enabled:
        try:
            if os.name != 'nt':
                LOG.warning('Keep display on: Windows API unavailable')
            else:
                requested = bool(_request(REQUIRED))
                if requested:
                    LOG.info('Keep display on: requested')
                else:
                    LOG.warning('Keep display on: request returned zero')
        except Exception:
            LOG.warning('Keep display on: request failed', exc_info=True)
    try:
        yield requested
    finally:
        if requested:
            try:
                if not _request(CONTINUOUS):
                    LOG.warning('Keep display on: release returned zero')
            except Exception:
                LOG.warning('Keep display on: release failed', exc_info=True)
