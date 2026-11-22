"""Own only the station's child processes and recover their identity on restart."""

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic
from uuid import uuid4

from .setup import MODULES, SetupError


ENTRY_POINTS = {
    "barcode": "field_replacement.barcode", "weigh": "field_replacement.weigh",
    "vision": "field_replacement.vision_universal.field_launcher", "companion": "field_replacement.vision",
}


def load_module_map(path):
    path = Path(path)
    with path.open("rb") as stream:
        config = json.loads(stream.read(16385))
    if not isinstance(config, dict) or not config or set(config) - set(MODULES):
        raise SetupError("invalid_module_map")
    result = {}
    for name, entry in config.items():
        if not isinstance(entry, dict) or set(entry) != {"root", "data"}:
            raise SetupError("invalid_module_map")
        result[name] = {}
        for key, raw in entry.items():
            if not isinstance(raw, str) or not Path(raw).is_absolute() or raw.startswith(("//", "\\\\")):
                raise SetupError("invalid_module_path")
            result[name][key] = Path(raw).resolve(strict=True)
        if not all(directory.is_dir() for directory in result[name].values()):
            raise SetupError("invalid_module_path")
    return result


def atomic_json(path, value):
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def process_identity(pid):
    if type(pid) is not int or pid <= 0:
        return None
    if os.name == "nt":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = wintypes.HANDLE
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = handle
        kernel.CloseHandle.argtypes = (handle,)
        kernel.GetProcessTimes.argtypes = (handle,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
        kernel.GetExitCodeProcess.argtypes = (handle, ctypes.POINTER(wintypes.DWORD))
        child = kernel.OpenProcess(0x1000, False, pid)
        if child:
            try:
                times = [wintypes.FILETIME() for _ in range(4)]
                code = wintypes.DWORD()
                if (kernel.GetExitCodeProcess(child, ctypes.byref(code)) and code.value == 259
                        and kernel.GetProcessTimes(child, *(ctypes.byref(value) for value in times))):
                    return f"{times[0].dwHighDateTime}:{times[0].dwLowDateTime}"
            finally:
                kernel.CloseHandle(child)
        return None
    result = subprocess.run(["ps", "-o", "lstart=", "-o", "state=", "-p", str(pid)],
                            text=True, capture_output=True, timeout=1, check=False)
    value = result.stdout.strip()
    fields = value.rsplit(maxsplit=1)
    return fields[0] if result.returncode == 0 and len(fields) == 2 and not fields[-1].startswith("Z") else None


def stop_file(entry):
    return entry["data"] / "stop.request"


class Supervisor:
    def __init__(self, directory, module_map, *, command=None):
        self.root = Path(directory)
        self.map = module_map
        self.command = command or self._command
        self.children = {}
        self.next_starts = {}
        self.restart_count = {}
        self.records = {}
        for name in self.map:
            path = self._record_path(name)
            try:
                with path.open("rb") as stream:
                    record = json.loads(stream.read(4096))
                if (record["data"] == str(self.map[name]["data"]) and record.get("identity")
                        and (record.get("stopped") or process_identity(record["pid"]) == record["identity"])):
                    self.records[name] = record
            except (OSError, KeyError, ValueError, TypeError):
                pass

    def _record_path(self, name):
        return self.root / f"module-{name}.json"

    def _command(self, name, entry):
        python = entry["root"] / "python" / "python.exe" if os.name == "nt" else Path(sys.executable)
        isolation = ["-I"] if os.name == "nt" else []
        args = [str(python), *isolation, "-B", "-m", ENTRY_POINTS[name], "--data-dir", str(entry["data"])]
        if name == "vision":
            args.extend(["--managed-setup", str(self.root / "wj-managed-vision.json"), "--no-browser"])
        return args

    def alive(self, name):
        if name in self.children:
            return self.children[name].poll() is None
        record = self.records.get(name)
        return bool(record and process_identity(record["pid"]) == record["identity"])

    def start(self, name, *, automatic=False):
        if name not in self.map:
            raise SetupError("modules_unavailable")
        if self.alive(name):
            return
        entry = self.map[name]
        marker = stop_file(entry)
        if marker.exists():
            # Native cutover guards own this marker. Do not defeat rollback.
            record = self.records.get(name, {})
            with marker.open("rb") as stream:
                own = stream.read(100) == str(record.get("stop_key") or "").encode("ascii")
            if not record.get("stop_key") or not own:
                raise SetupError("module_stopped_by_native_guard")
            marker.unlink()
        if not automatic:
            self.restart_count[name] = 0
        flags = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
        with (self.root / f"{name}.log").open("ab") as log:
            child = subprocess.Popen(self.command(name, entry), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                     env={**os.environ, "WJ_STATION_CONFIG_CACHE": str(self.root / "wj-station-context.json")},
                                     **flags)
        identity = process_identity(child.pid)
        self.children[name] = child
        self.records[name] = {"pid": child.pid, "identity": identity, "data": str(entry["data"]), "stopped": False}
        atomic_json(self._record_path(name), self.records[name])
        self.next_starts.pop(name, None)

    def stop(self, name):
        if name not in self.map:
            raise SetupError("modules_unavailable")
        record = self.records.get(name)
        if record:
            record["stopped"] = True
            if self.alive(name):
                marker = stop_file(self.map[name])
                try:
                    with marker.open("x", encoding="ascii") as stream:
                        record["stop_key"] = f"wj-station-{uuid4().hex}"
                        stream.write(record["stop_key"])
                except FileExistsError:
                    pass
            atomic_json(self._record_path(name), record)
        self.next_starts.pop(name, None)

    def tick(self, selected):
        states = []
        now = monotonic()
        for name in dict.fromkeys([*selected, *self.records]):
            record = self.records.get(name, {})
            alive = self.alive(name)
            if not alive and name in ("vision", "companion") and record and not record["stopped"] and name in selected:
                attempts = self.restart_count.get(name, 0)
                if attempts < 2:
                    retry = self.next_starts.setdefault(name, now + 5 * (attempts + 1))
                    if now >= retry:
                        self.restart_count[name] = attempts + 1
                        self.next_starts.pop(name, None)
                        try:
                            self.start(name, automatic=True)
                            alive = self.alive(name)
                            record = self.records[name]
                        except (OSError, ValueError):
                            pass
            state = ("not_installed" if name not in self.map else "stopping" if alive and record.get("stopped")
                     else "running" if alive else "stopped" if record.get("stopped") or not record else "fault")
            states.append({"id": name, "state": state, "pid": record.get("pid") if alive else None})
        return states
