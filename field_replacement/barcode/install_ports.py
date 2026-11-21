"""Apply a fresh installation's paired COM selection once after explicit activation."""

import re

from field_pilot.diagnostics import bounded_json


PENDING_PORTS = "barcode-install-ports.json"
_PORT = re.compile(r"COM[1-9][0-9]{0,3}", re.ASCII)


def apply_pending_ports(data, barcode_app):
    path = data / PENDING_PORTS
    if path.is_symlink():
        raise ValueError("Invalid local scanner setup path")
    try:
        ports = bounded_json(path, maximum=512)
    except FileNotFoundError:
        return None
    if (set(ports) != {"A", "B"}
            or any(not isinstance(port, str) or not _PORT.fullmatch(port) for port in ports.values())
            or ports["A"] == ports["B"]):
        raise ValueError("Expected two distinct local COM ports for lanes A and B")
    # When a supplied device is not present, save_ports clears the old USB
    # identity. Existing hardware matching can then reconnect it on appearance.
    identities = {lane: barcode_app.capture_port_identity(port) for lane, port in ports.items()}
    if not barcode_app.save_ports(ports, identities):
        raise RuntimeError("Could not apply the chosen scanner ports")
    # A crash before removal permits an idempotent retry. This happens before
    # the operator can use the port-swap control or acquire the scanner handles.
    path.unlink()
    return ports
