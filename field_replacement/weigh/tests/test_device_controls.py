"""Validate equipment changes and exercise the original three-step probe on fakes."""

from contextlib import ExitStack
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from field_replacement.weigh.station import automatic_devices, device_controls


class DeviceControlsTests(TestCase):
    def test_new_device_routes_keep_frozen_native_settings(self):
        raw = {"devices": {"printer": {"printer_mode": "idprt_usb"}, "signal": {},
                           "scale": {"port": "COM5"}, "scanner": {"ports": {"A": "COM7"}}},
               "products": [{"part_no": "TST-1", "label_mode": "device"}],
               "render": {"language": "zpl", "config": {}}}
        values = device_controls.legacy_values(raw, "ko")
        values.update(zpl_darkness=8, light_mode="k50l_serial", light_serial_port="COM6",
                      scale_port="COM9", printer_port=9100, label_mode="peel")
        device_controls.change_devices(raw, device_controls.validate_legacy_devices(values))
        self.assertEqual(raw["devices"]["signal"], {"light_mode": "k50l_serial", "light_serial_port": "COM6",
                                                    "light_device_path": ""})
        self.assertEqual(raw["devices"]["scale"]["port"], "COM9")
        self.assertEqual(raw["devices"]["scanner"]["ports"]["A"], "COM7")
        self.assertEqual(raw["render"], {"language": "zpl", "config": {"zpl_darkness": 8}})
        self.assertEqual(raw["products"][0]["label_mode"], "peel")
        with self.assertRaises(ValueError):
            device_controls.validate_legacy_devices({**values, "completion_mode": "manual"})

    def test_legacy_autoconnect_uses_status_only_then_reports_safe_routes(self):
        ports = [Mock(vid=0x067B, pid=0x2303, device="COM2"),
                 Mock(vid=0x1A86, pid=0x7523, device="COM3")]
        printer = Mock()
        printer.queue_status.return_value = {"ready": True, "command_language": "zpl"}
        with ExitStack() as stack:
            log = stack.enter_context(TemporaryDirectory())
            stack.enter_context(patch.object(automatic_devices.list_ports, "comports", return_value=ports))
            stack.enter_context(patch.object(automatic_devices, "_test_scale", return_value={
                "reading": {"grams": "0"}, "frames": 3, "stability": {"stable": True}}))
            stack.enter_context(patch.object(automatic_devices, "list_idprt_usb_printers", return_value=[
                {"path": "synthetic-device", "command": "zpl"}]))
            stack.enter_context(patch.object(automatic_devices, "IdprtUsbTransport", return_value=printer))
            signal = stack.enter_context(patch.object(automatic_devices, "_test_signal"))
            report = automatic_devices.connect_and_test(log, command_language="zpl")
        self.assertTrue(report["ready"])
        self.assertEqual([row["device"] for row in report["steps"]], ["scale", "printer", "signal"])
        self.assertEqual(report["scale_port"], "COM2")
        self.assertEqual(report["settings_updates"]["light_serial_port"], "COM3")
        printer.queue_status.assert_called_once()
        printer.assert_not_called()
        signal.assert_called_once()
