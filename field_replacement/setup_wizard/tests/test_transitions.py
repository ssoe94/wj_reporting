from csv import DictWriter
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from field_agent.weigh.serials import get_date_code
from field_replacement.setup_wizard import transitions as wizard


class TransitionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.cfg = {key: self.root / key for key in
                    ("native_root", "station_root", "legacy_root", "handoff_root")}
        self.cfg["devices"] = {"scanner": ["COM9", "COM10"]}
        for directory in ("native_root", "station_root", "legacy_root", "handoff_root"):
            self.cfg[directory].mkdir()
        (self.cfg["native_root"] / "data").mkdir()
        self.idle = {"running": [], "com": ["COM9", "COM10"], "printers": [], "imaging": []}

    def adapter(self, name="imm10", **extra):
        return wizard.WindowsTransition({"profile": name, "station_id": name, "transition": self.cfg, **extra})

    def mock_activate_dependencies(self, adapter):
        adapter._verify_native = Mock(return_value={"activated": False})
        adapter._verify_shell = Mock()
        adapter._inventory = Mock(return_value=self.idle)
        adapter._native = Mock(return_value={"action": "activate", "activated": True, "started": False})

    def test_imm10_routes_to_existing_guard_after_final_idle_check(self):
        adapter = self.adapter()
        self.mock_activate_dependencies(adapter)

        adapter.activate()

        self.assertEqual(adapter._inventory.call_count, 2)
        adapter._native.assert_called_once_with("activate", "activation_failed")

    def test_imm10_prevents_activation_during_existing_process_or_missing_scanner(self):
        adapter = self.adapter()
        self.mock_activate_dependencies(adapter)
        for update, code in (
            ({"running": [{"Name": "BarcodeManager.exe"}]}, "legacy_stopped"),
            ({"running": [{"Name": "python.exe", "ExecutablePath": str(adapter.station / "release/python.exe")}]},
             "replacement_stopped"),
            ({"com": ["COM9"]}, "device_scanner"),
        ):
            with self.subTest(code=code):
                adapter._inventory.return_value = {**self.idle, **update}
                with self.assertRaisesRegex(wizard.TransitionBlocked, code):
                    adapter.activate()
        adapter._native.assert_not_called()

    def test_adapter_never_executes_tampered_dependency(self):
        adapter = self.adapter()
        path = self.root / "scripts" / "imm10"
        path.mkdir(parents=True)
        (path / "replacement-deploy.ps1").write_text("changed", encoding="utf-8")
        with patch.object(wizard, "BUNDLE", self.root), patch.object(wizard, "_powershell") as call:
            with self.assertRaisesRegex(wizard.TransitionBlocked, "native_payload"):
                adapter._native("verify", "native_payload")
        call.assert_not_called()

    def test_native_manifest_pin_precedes_execution(self):
        adapter = self.adapter()
        (adapter.root / ".wj-field-replacement.json").write_text(json.dumps({
            "packageSha256": wizard.NATIVE_RELEASES["0.3.4"][0],
        }), encoding="utf-8")
        (adapter.root / "SHA256SUMS").write_text("replaced manifest", encoding="utf-8")
        adapter._native = Mock()
        with patch.object(wizard, "_protected_root"):
            with self.assertRaisesRegex(wizard.TransitionBlocked, "native_payload"):
                adapter._verify_native()
        adapter._native.assert_not_called()

    def test_imm10_never_archives_before_native_outbox_check(self):
        adapter = self.adapter()
        adapter._verify_native = Mock(return_value={"activated": True})
        adapter._inventory = Mock(return_value=self.idle)
        adapter._barcode_handoff = Mock(side_effect=wizard.TransitionBlocked("rollback_review"))
        adapter._native = Mock()
        with self.assertRaisesRegex(wizard.TransitionBlocked, "rollback_review"):
            adapter.rollback()
        adapter._native.assert_not_called()

    def test_imm10_040_verify_does_not_require_browser_info_tool_did_not_return(self):
        adapter = self.adapter()
        roles = ["barcode", "companion", "vision"]
        adapter._verified_shell_map = Mock(return_value={
            "barcode": {"data": str(adapter.data)}, "companion": {"data": str(adapter.data / "vision")},
        })
        adapter._run_ps = Mock(return_value={"action": "verify", "shell_version": "0.4.0",
                                             "roles": roles, "launch_enabled": True})
        self.assertEqual(adapter._verify_shell()["shell_version"], "0.4.0")

    def test_imm11_preserves_source_and_blocks_unapproved_plan(self):
        adapter = self.adapter("imm11", current_parts=[{"part_no": "NO-LABEL"}])
        self.mock_activate_dependencies(adapter)
        adapter._issuer = Mock(return_value={"active_label_parts": ["APPROVED-CONFIGURED"]})
        adapter._python = Mock()

        with self.assertRaisesRegex(wizard.TransitionBlocked, "current_plan"):
            adapter.activate()

        adapter._python.assert_not_called()
        adapter._native.assert_not_called()

    def test_imm11_prepare_checks_import_and_carry_before_activate(self):
        adapter = self.adapter("imm11", current_parts=[{"part_no": "LABEL"}])
        self.mock_activate_dependencies(adapter)
        adapter._issuer = Mock(return_value={"active_label_parts": ["LABEL"], "parts": [], "import_verified": True})
        adapter._official_policy = Mock(return_value=self.root / "policy.json")

        def prepare_or_import(code, module_switch, module, command, *args):
            if command == "prepare-config":
                (adapter.data / "weigh.json").write_text("{}", encoding="utf-8")
                return {"config_prepared": True, "products": 1, "production_devices_opened": False}
            (adapter.data / "weigh-cutover.json").write_text("{}", encoding="utf-8")
            return {"cutover_ready": True}

        adapter._python = Mock(side_effect=prepare_or_import)
        adapter._native.side_effect = [
            {"original_unchanged": True, "carry_pending": False, "reread_reconciliation_required": False},
            {"action": "activate", "activated": True, "started": False},
        ]

        adapter.activate()

        self.assertEqual([call.args[3] for call in adapter._python.call_args_list], ["prepare-config", "import-floor"])
        self.assertEqual([call.args[0] for call in adapter._native.call_args_list], ["carry-serial", "activate"])
        self.assertEqual([call.args[1] for call in adapter._issuer.call_args_list], ["source", "policy", "policy"])
        self.assertTrue(adapter._issuer.call_args_list[-1].kwargs["imported"])

    def test_imm11_same_day_inherited_floor_needs_existing_receipt(self):
        adapter = self.adapter("imm11")
        row = {"part_no": "LABEL", "print_date": "2026-11-23", "old_floor_datecode": 103}
        day = wizard.date.fromisoformat(row["print_date"])
        code = get_date_code(day)
        db = adapter.data / "field-events.sqlite3"
        with sqlite3.connect(db) as conn:
            conn.executescript("""
                CREATE TABLE weigh_issuer_grants (part_no TEXT, assignment_id INTEGER);
                CREATE TABLE weigh_issuer_inherited (assignment_id INTEGER, date_code TEXT, floor INTEGER);
                CREATE TABLE weigh_issuer_confirmations (assignment_id INTEGER, print_date TEXT, floor INTEGER);
                INSERT INTO weigh_issuer_grants VALUES ('LABEL', 42);
            """)
            conn.execute("INSERT INTO weigh_issuer_inherited VALUES (42, ?, 103)", [code])
        with self.assertRaisesRegex(wizard.TransitionBlocked, "issuer_transfer"):
            adapter._verify_transfer(row)
        with sqlite3.connect(db) as conn:
            conn.execute("INSERT INTO weigh_issuer_confirmations VALUES (42, ?, 103)", [row["print_date"]])

        adapter._verify_transfer(row)

    def test_imm11_deactivates_but_never_releases_original_if_preview_requires_carry(self):
        adapter = self.adapter("imm11")
        adapter._verify_native = Mock(return_value={"activated": False})
        adapter._inventory = Mock(return_value=self.idle)
        adapter._native = Mock(side_effect=[
            {"activated": False, "stopped": True},
            {"original_unchanged": True, "carry_pending": False,
             "reread_reconciliation_required": False, "serial_keys_to_raise": 1},
        ])

        with self.assertRaisesRegex(wizard.TransitionBlocked, "rollback_review"):
            adapter.rollback()

        self.assertEqual([call.args[0] for call in adapter._native.call_args_list], ["deactivate", "carry-serial"])
        self.assertNotIn("Apply", adapter._native.call_args.kwargs)

    def _make_55_snapshot(self):
        src = self.cfg["legacy_root"]
        (src / "data").mkdir()
        fields = ["Source", "Name", "Bytes", "ModifiedUtcTicks", "SHA256"]
        rows = []
        for path in (src / "config.json", src / "data" / "barcodes.db"):
            payload = b"fixture"
            path.write_bytes(payload)
            rows.append(dict(zip(fields, [str(path), path.name, len(payload),
                                          path.stat().st_mtime_ns // 100 + 621355968000000000,
                                          sha256(payload).hexdigest().upper()])))
        with (self.cfg["handoff_root"] / "origin-at-close.csv").open("w", newline="",
                                                                 encoding="utf-8-sig") as out:
            writer = DictWriter(out, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        return src / "data" / "barcodes.db"

    def test_55_inclusive_snapshot_blocks_changed_source_and_new_sidecar(self):
        db = self._make_55_snapshot()
        adapter = self.adapter("55")
        adapter._fresh_55()
        sidecar = db.with_name(db.name + "-wal")
        sidecar.write_bytes(b"test")
        with self.assertRaisesRegex(wizard.TransitionBlocked, "handoff_snapshot"):
            adapter._fresh_55()
        sidecar.unlink()
        db.write_bytes(b"other fixture")
        with self.assertRaisesRegex(wizard.TransitionBlocked, "handoff_snapshot"):
            adapter._fresh_55()

    def test_55_empty_plan_is_red_and_prevents_activation(self):
        self._make_55_snapshot()
        self.cfg["approved_parts"] = ["A", "B"]
        adapter = self.adapter("55", current_parts=[])
        self.mock_activate_dependencies(adapter)

        failures = {row["code"] for row in adapter.inspect() if row["level"] == "red"}
        self.assertEqual(failures, {"current_plan"})
        with self.assertRaisesRegex(wizard.TransitionBlocked, "current_plan"):
            adapter.activate()
        adapter._native.assert_not_called()

    def test_55_requires_protected_approval_and_exact_live_parts(self):
        self._make_55_snapshot()
        adapter = self.adapter("55")
        self.mock_activate_dependencies(adapter)
        self.assertEqual([v["level"] for v in adapter.inspect() if v["code"] == "current_plan"], ["red"])
        self.cfg["approved_parts"] = ["A", "B"]
        self.assertEqual([v["level"] for v in adapter.inspect() if v["code"] == "current_plan"], ["amber"])
        adapter.profile["current_parts"] = [{"part_no": "A"}, {"part_no": "C"}]
        self.assertEqual([v["level"] for v in adapter.inspect() if v["code"] == "current_plan"], ["red"])
        adapter.profile["current_parts"] = [{"part_no": "B"}, {"part_no": "A"}]
        self.assertEqual([v["level"] for v in adapter.inspect() if v["code"] == "current_plan"], ["green"])

    def test_55_can_deactivate_with_missing_backup_but_holds_original(self):
        adapter = self.adapter("55")
        adapter._verify_native = Mock(return_value={"activated": True})
        adapter._inventory = Mock(return_value=self.idle)
        adapter._native = Mock(return_value={"activated": False, "stopped": True})

        with self.assertRaisesRegex(wizard.TransitionBlocked, "rollback_review"):
            adapter.rollback()

        adapter._native.assert_called_once_with("deactivate", "rollback_review", RequestStop=True)

    def test_55_baseline_refuses_any_difference_in_working_scan_database(self):
        adapter = self.adapter("55")
        before = self.root / "FieldReplacement-backups-55Assembly" / "verified"
        before.mkdir(parents=True)
        work = adapter._handoff() / "working" / "data"
        work.mkdir(parents=True)
        for path in (before / "barcodes.db", work / "barcodes.db"):
            path.write_bytes(b"closed fixture")
        (before / "sha256.json").write_text(json.dumps({
            "barcodes.db": sha256(b"closed fixture").hexdigest(),
        }), encoding="utf-8")

        adapter._barcode_baseline(before)

        (work / "barcodes.db").write_bytes(b"changed after one scan")
        with self.assertRaisesRegex(wizard.TransitionBlocked, "rollback_review"):
            adapter._barcode_baseline(before)

    def test_new_launch_path_must_exactly_match_the_approved_batch(self):
        adapter = self.adapter()
        self.mock_activate_dependencies(adapter)
        adapter._verify_native.return_value["activated"] = True
        launch = adapter.station / "start-station.cmd"
        launch.write_text(
            '@echo off\n"%~dp0releases\\shell\\0.4.0\\python\\python.exe" -I -B -m '
            'field_replacement.station serve --data-dir "%~dp0station-data" --module-map "%~dp0module-map.json"',
            encoding="ascii",
        )
        with patch.object(wizard, "WindowsTransition", return_value=adapter):
            self.assertEqual(wizard.check_launch({}, "new"), launch)
            with launch.open("a", encoding="ascii") as stream:
                stream.write("\necho extra")
            with self.assertRaisesRegex(wizard.TransitionBlocked, "launch_unavailable"):
                wizard.check_launch({}, "new")


if __name__ == "__main__":
    unittest.main()
