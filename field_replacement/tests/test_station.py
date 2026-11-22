from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from field_agent.production_context import CONFIG_PATH, LocalPlanSource, WJClient
from field_agent.protocol import business_day, timestamp
from field_replacement.station.central import CentralPoller
from field_replacement.station.core import Station, plan_comparison
from field_replacement.station.processes import Supervisor
from field_replacement.station.setup import SetupError, SetupStore
from field_replacement.station.units import link_units


THEN = datetime(2026, 11, 22, 1, tzinfo=timezone.utc)


def event(kind, module, seq, second, **fields):
    return {"type": kind, "module": module, "database_id": module, "seq": seq, "mode": "production",
            "result": "ok", "reason": "fixture", "part_no": "TOY-A",
            "occurred_at": timestamp(THEN + timedelta(seconds=second)), **fields}


class UnitLinkTests(TestCase):
    def test_shell_compares_only_recent_accepted_barcodes_against_all_parts(self):
        plan = {"status": "current", "parts": ["TOY-A", "TOY-B"]}
        a = event("scan.recorded", "barcode", 1, 0)
        b = event("scan.recorded", "barcode", 2, 2)
        b["part_no"] = "toy-b"
        latest = {"barcode": {"lanes": {"A": a, "B": b}}}
        now = THEN + timedelta(seconds=3)
        self.assertEqual(plan_comparison(plan, latest, now)["status"], "match")
        a["part_no"] = "OUT"
        self.assertEqual(plan_comparison(plan, latest, now),
                         {"status": "mismatch", "lane": "A", "part_no": "OUT"})
        self.assertIsNone(plan_comparison({**plan, "status": "cached"}, latest, now))
        self.assertIsNone(plan_comparison(plan, latest, now + timedelta(minutes=3)))

    def test_assembly_plan_client_keeps_each_model_and_its_process_binding(self):
        client = WJClient(SimpleNamespace(station_id="fixture", server="http://127.0.0.1", token="synthetic"))
        response = {"business_date": business_day(THEN), "status": "planned", "source": "assembly_line_plan",
                    "production_process": "assembly", "assembly_line": "C",
                    "parts": [{"part_no": "LEFT", "model_name": "Model One"},
                              {"part_no": "RIGHT", "model_name": "Model Two"}]}
        with patch.object(client, "get", return_value=response):
            plan = client.current(THEN)
            self.assertEqual((plan["machine_number"], plan["assembly_line"], plan["parts"]),
                             (None, "C", ("LEFT", "RIGHT")))
            self.assertEqual([row["model_name"] for row in plan["part_details"]], ["Model One", "Model Two"])
            a = event("scan.recorded", "barcode", 1, 0)
            a["part_no"] = "RIGHT"
            self.assertEqual(plan_comparison(plan, {"barcode": {"lanes": {"A": a}}}, THEN)["status"], "match")
            response["source"] = "injection_plan_mes_shots"
            self.assertIsNone(client.current(THEN))

    def test_only_a_unique_slot_and_time_match_links(self):
        scan = event("scan.recorded", "barcode", 1, 0, device="A")
        vision = event("vision.cycle", "vision", 1, 5, detail={"slot": "Cam1", "capture_source": "live"})
        moment = THEN + timedelta(seconds=25)
        rows, links = link_units([scan, vision], {"A": "Cam1"}, moment)
        self.assertEqual(len(links), 1)
        self.assertEqual([stage["stage"] for stage in rows[0]["stages"]], ["scan.recorded", "vision.cycle"])
        second = event("scan.recorded", "barcode", 2, 1, device="A")
        for records, mapping in (([vision], {"A": "Cam1"}), ([scan, vision], {"A": "Cam2"}),
                                 ([scan, second, vision], {"A": "Cam1"})):
            held, links = link_units(records, mapping, moment)
            self.assertFalse(links)
            self.assertIn("held", {row["status"] for row in held})
        future = event("scan.recorded", "barcode", 2, 10, device="A")
        self.assertFalse(link_units([vision, future], {"A": "Cam1"}, moment)[1])
        vision["detail"]["capture_source"] = "imported"
        self.assertFalse(link_units([scan, vision], {"A": "Cam1"}, moment)[1])

    def test_weight_cycle_with_two_labels_keeps_each_serial_separate(self):
        batch = event("weigh.result", "weigh", 1, 0, ref={"cycle_id": "C"})
        labels = [event("label.reserved", "weigh", n, n, ref={"cycle_id": "C", "job_id": f"J{n}"},
                        serial=f"S{n}") for n in (2, 3)]
        printed = event("label.dispatched", "weigh", 4, 4, detail={"job_ids": ["J2", "J3"]})
        reread = event("label.reread", "weigh", 5, 5, ref={"job_id": "J3"})
        units, _ = link_units([batch, *labels, printed, reread], {}, THEN)
        self.assertEqual({row["serial"] for row in units}, {"S2", "S3"})
        self.assertEqual([len(row["stages"]) for row in units], [4, 3])


class ConfigTests(TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory())).resolve()

    def test_version_restore_compares_expected_revision(self):
        store = SetupStore(self.directory, {"barcode", "vision"})
        first = store.put({"station_id": "fixture", "preset": "barcode", "language": "ko"}, 0, "initial")
        second = store.put({**first, "preset": "vision", "modules": ["vision"]}, 1, "change")
        with self.assertRaisesRegex(SetupError, "stale_setup"):
            store.restore(1, 1, "undo stale")
        self.assertEqual(store.restore(1, second["revision"], "undo")["modules"], ["barcode"])
        self.assertEqual(store.history()[0]["restored_from"], 1)
        store.backup(self.directory / "setup-backup.sqlite3")
        self.assertTrue((self.directory / "setup-backup.sqlite3").is_file())

    def test_central_cache_keeps_offline_profile_and_stops_comparing_stale_plan(self):
        machine = 4
        token = SimpleNamespace(station_id="fixture", server="http://127.0.0.1", token="synthetic-only")
        day = business_day(THEN)
        catalog = {"business_date": day, "parts": [{"part_no": "TOY-A", "model_name": "TOY"}]}
        central = {"config": {"display_name": "Test station", "injection_machine_number": machine,
                              "preset": "vision_barcode", "modules": ["vision", "barcode"], "language": "zh"},
                   "catalog": catalog}
        plan = {"status": "current", "parts": ("TOY-A", "TOY-B"), "machine_number": machine,
                "model_name": "TOY", "business_date": day, "source": "injection_plan_mes_shots"}
        service = SimpleNamespace(get=lambda path: central if path == CONFIG_PATH else None, current=lambda now: plan)
        with patch("field_replacement.station.central.load_connection", return_value=token):
            poller = CentralPoller(self.directory, now=lambda: THEN, client_factory=lambda _: service)
            poller.refresh()
            self.assertNotIn(token.token, poller.path.read_text())
            self.assertEqual(LocalPlanSource(poller.path, "fixture").current(THEN)["parts"], ["TOY-A", "TOY-B"])
            shell = Station(self.directory, {}, central=poller)
            self.assertEqual(shell.state()["config"]["machine_number"], machine)
            with self.assertRaises(PermissionError):
                shell.action("save_config", {"station_id": "different"})
            self.assertEqual(shell.action("save_config", {"devices": {}, "mapping": {},
                             "expected_revision": 0, "reason": "local fixture"}), {"saved": True})
            service.get = lambda _: None
            service.current = lambda _: None
            poller.refresh(force_config=True)
            reopened = CentralPoller(self.directory, now=lambda: THEN, client_factory=lambda _: service)
            _, profile, last = reopened.snapshot()
            self.assertEqual(profile["modules"], ["barcode", "vision"])
            self.assertEqual(last["status"], "cached")
            self.assertIsNone(LocalPlanSource(reopened.path, "fixture").current(THEN))


class ProcessTests(TestCase):
    def test_vision_failure_and_shell_reopen_leave_other_work_running(self):
        work = Path(self.enterContext(TemporaryDirectory())).resolve()
        module_map = {}
        for name in ("barcode", "weigh", "vision"):
            directory = work / name
            directory.mkdir()
            module_map[name] = {"root": directory, "data": directory}
        fixture = """
from pathlib import Path
import sys,time
p=Path(sys.argv[1])
with (p/'counter').open('a') as f:
    while not (p/'stop.request').exists():
        if (p/'crash').exists(): raise SystemExit(23)
        if (p/'stall').exists(): time.sleep(.03); continue
        f.write('work\\n'); f.flush(); time.sleep(.03)
"""
        make_command = lambda name, entry: [sys.executable, "-c", fixture, str(entry["data"])]
        sw = Supervisor(work, module_map, command=make_command)
        for name in module_map:
            sw.start(name)
            self.addCleanup(sw.children[name].wait, timeout=3)
            self.addCleanup(sw.stop, name)
        self._until(lambda: all((entry["data"] / "counter").is_file() for entry in module_map.values()))
        (module_map["vision"]["data"] / "stall").touch()
        sleep(.08)
        frozen = (module_map["vision"]["data"] / "counter").stat().st_size
        for name in ("barcode", "weigh"):
            count = (module_map[name]["data"] / "counter").stat().st_size
            self._until(lambda: (module_map[name]["data"] / "counter").stat().st_size > count)
        self.assertTrue(sw.alive("vision"))
        self.assertEqual((module_map["vision"]["data"] / "counter").stat().st_size, frozen)
        (module_map["vision"]["data"] / "crash").touch()
        self._until(lambda: not sw.alive("vision"))
        states = {row["id"]: row for row in sw.tick(module_map)}
        self.assertEqual(states["vision"]["state"], "fault")
        reopened = Supervisor(work, module_map, command=make_command)
        for name in ("weigh", "barcode"):
            path = module_map[name]["data"] / "counter"
            count = path.stat().st_size
            self.assertTrue(reopened.alive(name))
            self.assertEqual(reopened.records[name]["pid"], states[name]["pid"])
            self._until(lambda: path.stat().st_size > count)

    def _until(self, condition):
        deadline = monotonic() + 3
        while not condition() and monotonic() < deadline:
            sleep(.04)
        self.assertTrue(condition())
