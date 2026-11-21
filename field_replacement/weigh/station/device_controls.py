"""Equipment settings and a single owner for each set of live devices."""

import re
from threading import Event, Thread
from time import monotonic

from field_agent.weigh.scale_protocol import FrameDecoder


_PRINTER_FIELDS = ("printer_mode", "printer_host", "printer_port", "windows_printer", "idprt_device_path",
                   "idprt_command_language")
_SIGNAL_FIELDS = ("light_mode", "light_device_path", "light_serial_port")


def legacy_values(raw, language):
    devices = raw.get("devices", {})
    return {"language": language, "completion_mode": "automatic", "peel_test": False,
            "label_mode": raw["products"][0].get("label_mode", "device"),
            **raw["render"]["config"], **devices.get("printer", {}), **devices.get("signal", {}),
            "scale_port": devices.get("scale", {}).get("port", "")}


def validate_legacy_devices(values):
    if values["printer_mode"] not in ("idprt_usb", "tcp", "windows_raw"):
        raise ValueError("invalid_printer_mode")
    if values.get("completion_mode") != "automatic" or values.get("peel_test"):
        raise ValueError("invalid_settings")
    if values.get("idprt_command_language", "zpl") != "zpl":
        raise ValueError("invalid_settings")
    if type(values["printer_port"]) is not int or not 1 <= values["printer_port"] <= 65535:
        raise ValueError("invalid_port")
    if type(values["zpl_darkness"]) is not int or not 0 <= values["zpl_darkness"] <= 30:
        raise ValueError("invalid_settings")
    if values.get("label_mode") not in ("device", "peel"):
        raise ValueError("invalid_settings")
    if values["light_mode"] not in ("virtual", "patlite_usb", "k50l_serial"):
        raise ValueError("invalid_light_mode")
    for name in ("printer_host", "windows_printer", "light_device_path", "light_serial_port"):
        value = values.get(name, "").strip()
        if any(ord(char) < 32 for char in value):
            raise ValueError("invalid_settings")
        values[name] = value
    if values["light_mode"] == "k50l_serial" and not re.fullmatch(r"COM[1-9]\d{0,3}", values["light_serial_port"]):
        raise ValueError("invalid_light_serial_port")
    if values["printer_mode"] == "tcp" and not values["printer_host"]:
        raise ValueError("printer_host_required")
    if values["printer_mode"] == "windows_raw" and not values["windows_printer"]:
        raise ValueError("windows_printer_required")
    return values


def change_devices(raw, values):
    devices = raw.setdefault("devices", {})
    for key, fields in (("printer", _PRINTER_FIELDS), ("signal", _SIGNAL_FIELDS)):
        current = devices.setdefault(key, {})
        current.update((field, values[field]) for field in fields if field in values)
    if "scale_port" in values:
        devices.setdefault("scale", {})["port"] = values["scale_port"]
    if "label_mode" in values:
        for item in raw["products"]:
            item["label_mode"] = values["label_mode"]
    if "zpl_darkness" in values:
        raw["render"]["config"]["zpl_darkness"] = values["zpl_darkness"]


class DeviceOwners:
    def __init__(self, app, runtime_stop, fault, factory):
        self.app, self.runtime_stop, self.fault, self.factory = app, runtime_stop, fault, factory
        self._stop = Event()
        self._threads = []

    def start(self):
        if self.runtime_stop.is_set() or self._threads:
            return
        self._stop = Event()

        def run(target):
            try:
                target(self._stop)
            except Exception as exc:
                self.fault(exc)
                self.runtime_stop.set()

        for target in (self.app.run_scale, self.app.run_printer, self.app.run_scanner):
            thread = Thread(target=run, args=(target,), name=target.__name__, daemon=True)
            self._threads.append(thread)
            thread.start()

    def stop(self):
        self._stop.set()
        self.app.print_wake.set()
        deadline = monotonic() + 4
        for thread in self._threads:
            thread.join(max(0, deadline - monotonic()))
        scanner_released = self.app.scanner.stop(timeout=1)
        signal_released = self.app.signal is None or self.app.signal.close(timeout=1)
        if any(thread.is_alive() for thread in self._threads) or not scanner_released or not signal_released:
            self.runtime_stop.set()
            raise RuntimeError("A device owner did not release its handle")
        self._threads.clear()

    def install(self, devices):
        with self.app.lock:
            self.app.scale, self.app.printer, self.app.scanner, self.app.signal = devices
            self.app.decoder = FrameDecoder()
            self.app._disconnect()
            self.app._scanner_state = {}
            self.app._printer_state = "unknown"
            self.app._printer_input = None
        self.start()

    def resume_if_needed(self):
        if not self._threads and not self.runtime_stop.is_set():
            self.install(self.factory(self.app.settings))

    def change(self, manager, change):
        previous = self.app.settings
        candidate = manager.preview(change, reason="device", hardware=True)
        self.stop()
        devices = None
        try:
            devices = self.factory(candidate)
            manager.apply(change, reason="device", hardware=True)
        except Exception:
            if devices and devices[3] is not None:
                devices[3].close()
            if not self.runtime_stop.is_set():
                self.install(self.factory(previous))
            raise
        self.install(devices)
