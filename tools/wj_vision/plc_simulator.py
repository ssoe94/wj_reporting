"""Offline camera-I/O bench and Modbus/TCP manual-branch fixture.

The bench receives camera SDK operations rather than industrial Ethernet
packets. Modbus uses a local socket pair and never accepts an endpoint.
"""

from dataclasses import dataclass, field
import socket
import struct


def automatic_plan(camera, verdict, pulse_ms, diagnostic=None):
    if camera not in (1, 2) or not 1 <= pulse_ms <= 5000 or verdict not in {"OK", "NG"}:
        raise ValueError("unmapped automatic result")
    if diagnostic is not None and (verdict != "NG" or diagnostic not in {"diameter", "offset"}):
        raise ValueError("unmapped local diagnostic")
    if verdict == "OK":
        return ()
    return (("select", camera, 1), ("invert", camera, True),
            ("hold", camera, pulse_ms), ("invert", camera, False))


@dataclass
class CameraBench:
    """One session. A failed owner or result write requires a fresh session."""
    connected: bool = True
    halted: bool = False
    armed: bool = False
    trace: list = field(default_factory=list)

    def cycle(self, high, verdict, camera, duration, *, diagnostic=None, failure=None):
        if self.halted:
            raise RuntimeError("session requires operator re-arm")
        if not self.connected or failure == "read_timeout":
            self.halted = True
            raise TimeoutError("input state not confirmed")
        if not high:
            self.armed = True
            return
        if not self.armed:
            return
        self.armed = False
        for command in automatic_plan(camera, verdict, duration, diagnostic):
            self.trace.append(command)
            if failure == "disconnect" and command[0] == "invert" and command[2]:
                self.trace.append(("restore_attempt", camera, False))
                self.halted = True
                self.connected = False
                raise ConnectionError("output state uncertain")


FUNCTION = 0x0F


def coil_request(transaction, unit, address, enabled):
    return struct.pack(">HHHBBHHBB", transaction, 0, 8, unit, FUNCTION, address, 1, 1, int(enabled))


def _exact(stream, size):
    chunks = bytearray()
    while len(chunks) < size:
        part = stream.recv(size - len(chunks))
        if not part:
            raise ConnectionError("peer closed mid-message")
        chunks.extend(part)
    return bytes(chunks)


def _read_message(stream, length):
    header = _exact(stream, 6)
    transaction, protocol, count = struct.unpack(">HHH", header)
    if protocol != 0 or count != length:
        raise ValueError("unexpected MBAP")
    return transaction, _exact(stream, count)


def serve_once(stream, seen, *, fault=None):
    transaction, body = _read_message(stream, 8)
    unit, function, address, quantity, byte_count, enabled = struct.unpack(">BBHHBB", body)
    if (function, quantity, byte_count) != (FUNCTION, 1, 1) or enabled not in (0, 1):
        raise ValueError("unexpected fixture request")
    seen.append((transaction, unit, address, bool(enabled)))
    if fault == "no_response":
        return
    if fault == "disconnect":
        stream.shutdown(socket.SHUT_RDWR)
        return
    response = struct.pack(">HHHBBHH", transaction, 0, 6, unit, function, address, quantity)
    stream.sendall(response)


def expect_ack(stream, transaction, unit, address):
    response_id, body = _read_message(stream, 6)
    if response_id != transaction or struct.unpack(">BBHH", body) != (unit, FUNCTION, address, 1):
        raise ValueError("unmatched fixture acknowledgment")
