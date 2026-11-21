import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from field_replacement.barcode.install_ports import PENDING_PORTS, apply_pending_ports


class InstallPortsTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.data = Path(scratch.name)
        self.plan = self.data / PENDING_PORTS
        self.app = Mock()
        self.app.capture_port_identity.side_effect = ({"device": "COM7"}, {})
        self.app.save_ports.return_value = True

    def test_uses_live_identity_and_does_not_reapply_after_restart(self):
        ports = {"A": "COM7", "B": "COM8"}
        self.plan.write_text(json.dumps(ports), encoding="utf-8")
        self.assertEqual(apply_pending_ports(self.data, self.app), ports)
        self.app.save_ports.assert_called_once_with(ports, {"A": {"device": "COM7"}, "B": {}})
        self.assertFalse(self.plan.exists())
        self.assertIsNone(apply_pending_ports(self.data, self.app))
        self.app.save_ports.assert_called_once()

    def test_rejects_blank_bad_and_duplicate_ports_without_saving(self):
        for ports in ({"A": "COM7"}, {"A": "COM0", "B": "COM7"}, {"A": "COM7", "B": "COM7"}):
            with self.subTest(ports=ports):
                self.plan.write_text(json.dumps(ports), encoding="utf-8")
                with self.assertRaises(ValueError):
                    apply_pending_ports(self.data, self.app)
        self.app.save_ports.assert_not_called()

    def test_keeps_plan_after_failed_config_commit(self):
        self.plan.write_text('{"A":"COM7","B":"COM8"}', encoding="utf-8")
        self.app.save_ports.return_value = False
        with self.assertRaises(RuntimeError):
            apply_pending_ports(self.data, self.app)
        self.assertTrue(self.plan.exists())
