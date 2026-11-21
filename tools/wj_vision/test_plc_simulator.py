import socket
import unittest

from plc_simulator import CameraBench, automatic_plan, coil_request, expect_ack, serve_once


class CameraIoTests(unittest.TestCase):
    def test_startup_high_is_ignored_and_ok_does_not_write(self):
        camera = CameraBench()
        for high in (True, False, True, True):
            camera.cycle(high, "OK", 1, 137)
        self.assertEqual(camera.trace, [])

    def test_both_cameras_and_diagnostic_types_share_only_generic_ng(self):
        for channel in (1, 2):
            generic = automatic_plan(channel, "NG", 137)
            self.assertEqual(generic, (("select", channel, 1), ("invert", channel, True),
                                       ("hold", channel, 137), ("invert", channel, False)))
            for diagnostic in ("diameter", "offset"):
                with self.subTest(channel=channel, diagnostic=diagnostic):
                    camera = CameraBench()
                    camera.cycle(False, "NG", channel, 137, diagnostic=diagnostic)
                    camera.cycle(True, "NG", channel, 137, diagnostic=diagnostic)
                    camera.cycle(True, "NG", channel, 137, diagnostic=diagnostic)
                    self.assertEqual(camera.trace, list(generic))
        with self.assertRaises(ValueError):
            automatic_plan(1, "NG", 137, "invented_code")

    def test_no_input_response_aborts_before_output(self):
        camera = CameraBench()
        camera.cycle(False, "NG", 1, 137)
        with self.assertRaises(TimeoutError):
            camera.cycle(True, "NG", 1, 137, failure="read_timeout")
        self.assertFalse(camera.trace)
        with self.assertRaises(RuntimeError):
            camera.cycle(True, "NG", 1, 137)

    def test_disconnect_during_ng_and_reconnect_with_new_edge_only(self):
        camera = CameraBench()
        camera.cycle(False, "NG", 2, 137)
        with self.assertRaises(ConnectionError):
            camera.cycle(True, "NG", 2, 137, failure="disconnect")
        self.assertEqual(camera.trace, [("select", 2, 1), ("invert", 2, True),
                                        ("restore_attempt", 2, False)])
        camera = CameraBench()
        camera.cycle(True, "NG", 2, 137)
        self.assertFalse(camera.trace)
        camera.cycle(False, "NG", 2, 137)
        camera.cycle(True, "NG", 2, 137)
        self.assertEqual(camera.trace[-1], ("invert", 2, False))


class ModbusManualFixtureTests(unittest.TestCase):
    # Synthetic station, unit and coil. No fixture socket reaches the plant.
    transaction, unit, coil = 0x1234, 0x22, 0x0145

    def round_trip(self, enabled, fault=None):
        seen = []
        sender, plc = socket.socketpair()
        with sender, plc:
            sender.settimeout(0.05)
            plc.settimeout(0.05)
            sender.sendall(coil_request(self.transaction, self.unit, self.coil, enabled))
            serve_once(plc, seen, fault=fault)
            expected = {"no_response": TimeoutError, "disconnect": ConnectionError}
            if fault is None:
                expect_ack(sender, self.transaction, self.unit, self.coil)
            else:
                with self.assertRaises(expected[fault]):
                    expect_ack(sender, self.transaction, self.unit, self.coil)
        self.assertEqual(seen, [(self.transaction, self.unit, self.coil, enabled)])

    def test_fixed_write_multiple_coils_on_off_vectors(self):
        for enabled, final in ((True, "01"), (False, "00")):
            data = coil_request(self.transaction, self.unit, self.coil, enabled)
            self.assertEqual(data.hex(), "123400000008220f0145000101" + final)
            self.round_trip(enabled)

    def test_missing_ack(self):
        self.round_trip(True, fault="no_response")

    def test_socket_lost_and_new_session(self):
        self.round_trip(True, fault="disconnect")
        self.round_trip(False)
