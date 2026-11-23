"""Claim the Windows app before opening journals or starting worker threads."""
import os
import socket
import ctypes
from ctypes import wintypes


class AppInstance:
    def __init__(self,port):
        self.handle=None;self.api=None;self.available=True
        if os.name=='nt':
            self.api=ctypes.WinDLL('kernel32',use_last_error=True)
            self.api.CreateMutexW.argtypes=[ctypes.c_void_p,wintypes.BOOL,wintypes.LPCWSTR]
            self.api.CreateMutexW.restype=wintypes.HANDLE
            self.handle=self.api.CreateMutexW(None,False,f'Local\\BackcoverInspection_{port}')
            if not self.handle:raise OSError('app_instance_mutex_failed')
            self.available=ctypes.get_last_error()!=183
        if self.available:
            try:
                with socket.create_connection(('127.0.0.1',port),timeout=.3):self.available=False
            except OSError:pass

    def close(self):
        if self.handle:
            self.api.CloseHandle.argtypes=[wintypes.HANDLE]
            self.api.CloseHandle(self.handle);self.handle=None
