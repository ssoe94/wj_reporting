"""One-shot discovery/test of the station's known USB devices, without a GUI.

The caller must pause production and release its scale/signal handles first.
No label payload, feed, reset, language switch, tare or calibration is sent.
Only the K50L test deliberately changes physical outputs; close always attempts
all-off and releases its serial handle using the existing checked protocol.
"""
from datetime import datetime
from pathlib import Path
import re
import time

from serial.tools import list_ports

from field_agent.weigh.hardware_io import HardwareError, IdprtUsbTransport, list_idprt_usb_printers
from field_agent.weigh.k50l_signal import K50LSignal
from field_agent.weigh.devices import SerialScale
from field_agent.weigh.scale_protocol import FrameDecoder
from field_agent.weigh.scale_stability import RangeStability


SCALE_USB_ID = (0x067B, 0x2303)
SIGNAL_USB_ID = (0x1A86, 0x7523)


def _serial_inventory(ports):
    """JSON-safe enumeration evidence; this never opens or probes a port."""
    return [{"port": str(getattr(port, "device", "") or ""),
             "description": str(getattr(port, "description", "") or ""),
             "vid": getattr(port, "vid", None), "pid": getattr(port, "pid", None),
             "hwid": str(getattr(port, "hwid", "") or "")}
            for port in ports]


def _serial_candidates(ports, identity):
    candidates = {}
    for port in ports:
        if (getattr(port, "vid", None), getattr(port, "pid", None)) != identity:
            continue
        name = str(getattr(port, "device", "")).upper()
        if not re.fullmatch(r"COM[1-9][0-9]*", name):
            continue
        candidates[name] = {"port": name, "description": str(getattr(port, "description", "") or ""),
                            "serial_number": str(getattr(port, "serial_number", "") or "")}
    return sorted(candidates.values(), key=lambda item: item["port"])


def _one(candidates, device):
    if not candidates:
        if device == "signal":
            raise HardwareError("AUTO_SIGNAL_USB_NOT_FOUND", "No K50L USB serial interface with VID 1A86 / PID 7523 was found")
        raise HardwareError("AUTO_DEVICE_NOT_FOUND", f"No known {device} USB device was found")
    if len(candidates) != 1:
        raise HardwareError("AUTO_DEVICE_AMBIGUOUS", f"Found {len(candidates)} possible {device} devices; no device was selected")
    return candidates[0]


def _test_scale(port, _log_dir, sample_seconds):
    reader = SerialScale(port, 9600)
    decoder, stability = FrameDecoder(), RangeStability()
    deadline = time.monotonic() + sample_seconds
    frames, sample, last = 0, None, None
    try:
        while time.monotonic() < deadline:
            for reading in decoder.feed(reader.read()):
                if reading is None:
                    stability.reset()
                    continue
                sample, last = reading, time.monotonic()
                stable = stability.update(reading.grams, reading.mode, last)["stable"]
                frames += 1
        if frames < 2 or (time.monotonic() - last) > .5:
            raise HardwareError("AUTO_SCALE_NO_DATA", "No fresh valid weight stream was received")
        return {"reading": {"grams": str(sample.grams)}, "frames": frames,
                "stability": {"stable": stable}}
    finally:
        reader.close()


def _test_signal(port, duration, emit):
    signal = K50LSignal(port)
    try:
        for color in ("red", "yellow", "green"):
            emit({"device": "signal", "status": "running", "code": "AUTO_SIGNAL_COLOR", "color": color,
                  "message": f"K50L {color} test", "details": {"port": port}})
            signal.set_state(color, "ok" if color == "green" else "off")
            time.sleep(duration)
    finally:
        # close() sends the documented all-off frame, validates its exact ACK,
        # and releases the handle even when that final ACK fails.
        signal.close()


def connect_and_test(log_dir, *, progress=None, sample_seconds=2.0, light_seconds=.5, command_language='tspl', stop=None):
    """Discover unique devices and test them, returning suggested route updates.

    Runs synchronously on the caller's worker. `progress` receives dictionaries
    and must marshal UI updates to its UI thread. A display callback failure
    cannot interrupt the K50L cleanup. No settings/data files are modified;
    only the temporary scale stream log is written below `log_dir`.

    `ready` requires a fresh scale stream, a ready printer extended status, and
    successful signal command ACKs. Lamp visibility/sound are operator checks.
    Busy printers can have valid route updates even while `ready` is false.
    """
    if progress is not None and not callable(progress):
        raise ValueError("progress must be callable")
    if command_language not in ('zpl','tspl'):
        raise ValueError('Unsupported printer language')
    if (isinstance(sample_seconds, bool) or not isinstance(sample_seconds, (int, float))
            or not .01 <= sample_seconds <= 3):
        raise ValueError("sample_seconds must be between .01 and 3")
    if (isinstance(light_seconds, bool) or not isinstance(light_seconds, (int, float))
            or not 0 <= light_seconds <= 1):
        raise ValueError("light_seconds must be between 0 and 1")
    directory = Path(log_dir)
    directory.mkdir(parents=True, exist_ok=True)
    result = {"ready": False, "settings_updates": {}, "scale_port": None, "steps": [],
              "printer_active_command": None, "printer_status": None, "scale_state": None,
              "handles_released": True, "tested_at": datetime.now().astimezone().isoformat()}

    def emit(value):
        if progress is not None:
            try:
                progress(dict(value))
            except Exception:
                pass

    for device in ("scale", "printer", "signal"):
        if stop is not None and stop.is_set():
            return result
        emit({"device": device, "status": "running", "code": "AUTO_DEVICE_TESTING",
              "message": f"Testing {device}", "details": {}})
        details = {}
        try:
            if device in ("scale", "signal"):
                # Windows may finish USB enumeration while earlier tests run.
                # Re-read at this step, rather than reusing the scale snapshot
                # to select a signal that arrived or disappeared meanwhile.
                identity = SCALE_USB_ID if device == "scale" else SIGNAL_USB_ID
                details["expected_usb_id"] = {"vid": identity[0], "pid": identity[1]}
                details["serial_ports"] = []
                try:
                    ports = list(list_ports.comports())
                except Exception as exc:
                    raise HardwareError("AUTO_SERIAL_ENUMERATION_FAILED", str(exc) or type(exc).__name__) from exc
                details["serial_ports"] = _serial_inventory(ports)
            if device == "scale":
                candidates = _serial_candidates(ports, SCALE_USB_ID)
                details["candidates"] = candidates
                selected = _one(candidates, device)
                details["port"] = selected["port"]
                state = _test_scale(selected["port"], directory, sample_seconds)
                result["scale_port"], result["scale_state"] = selected["port"], state
                details.update(grams=state["reading"]["grams"], frames=state["frames"],
                               stable=bool(state.get("stability", {}).get("stable")))
                code, message = "AUTO_SCALE_READY", "Fresh weight data received; weight and zero were not changed"
            elif device == "printer":
                candidates = list_idprt_usb_printers(deadline=time.monotonic() + 2)
                details["candidates"] = candidates
                selected = _one(candidates, device)
                details["path"] = selected["path"]
                details["required_command"] = command_language
                details["reported_command"] = selected.get("command")
                # Always verify the language used by new jobs. Probing whatever
                # language was previously active can falsely mark a ZPL-only
                # route ready for the station's TSPL payloads.
                transport = IdprtUsbTransport(selected["path"], timeout=2.0, command_language=command_language, preflight_timeout=2.0)
                try:
                    status = transport.queue_status()
                except HardwareError as exc:
                    if exc.code == "LANGUAGE_MISMATCH":
                        code = 'AUTO_PRINTER_ZPL_REQUIRED' if command_language == 'zpl' else 'AUTO_PRINTER_TSPL_REQUIRED'
                        raise HardwareError(code, 'Printer must use ' + command_language.upper() + '; no print data was sent') from exc
                    raise
                if not isinstance(status, dict) or type(status.get("ready")) is not bool:
                    raise HardwareError("INVALID_STATUS", "Printer did not return a validated readiness status")
                command = status.get("command_language")
                if command not in ("tspl", "zpl"):
                    raise HardwareError("INVALID_STATUS", "Printer active command language is unknown")
                result["printer_active_command"], result["printer_status"] = command, status
                details["status"] = status
                if command != command_language:
                    raise HardwareError('AUTO_PRINTER_ZPL_REQUIRED' if command_language == 'zpl' else 'AUTO_PRINTER_TSPL_REQUIRED',
                                        'Printer status did not verify the configured language')
                result["settings_updates"].update(printer_mode="idprt_usb", idprt_device_path=selected["path"])
                if (not status["ready"] or status.get("label_waiting") or status.get("activity")
                        or status.get("busy") or status.get("paused") or status.get("errors")):
                    raise HardwareError("PRINTER_NOT_READY", "Printer is connected but has waiting labels or an error")
                code, message = "AUTO_PRINTER_READY", "Printer ready status received; no label was printed"
            else:
                candidates = _serial_candidates(ports, SIGNAL_USB_ID)
                details["candidates"] = candidates
                selected = _one(candidates, device)
                details["port"] = selected["port"]
                _test_signal(selected["port"], light_seconds, emit)
                result["settings_updates"].update(light_mode="k50l_serial", light_serial_port=selected["port"])
                details.update(command_acknowledged=True, physical_feedback=False, final_all_off=True)
                code, message = "AUTO_SIGNAL_READY", "Red/yellow/green and short buzzer commands acknowledged; all-off acknowledged"
            step = {"device": device, "status": "ok", "code": code, "message": message, "details": details}
        except Exception as exc:
            details.update(getattr(exc, "details", {}))
            result["handles_released"] = result["handles_released"] and getattr(exc, "handles_released", True)
            step = {"device": device, "status": "error", "code": getattr(exc, "code", "AUTO_DEVICE_ERROR"),
                    "message": str(exc) or type(exc).__name__, "details": details}
        result["steps"].append(step)
        emit(step)
    result["ready"] = all(step["status"] == "ok" for step in result["steps"])
    return result
