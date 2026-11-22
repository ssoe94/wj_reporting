"""Synthetic production plans never use real plant identifiers."""

from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from field_agent.ledger import Ledger
from field_agent.protocol import SHANGHAI, business_day
from field_replacement.vision_universal.onboarding import Registry
from field_replacement.vision_universal.recipe import RecipeError, digest
from field_replacement.vision_universal.station_context import ComparisonJournal, StationContext
from field_replacement.vision_universal.web import Identity
from field_replacement.vision_universal.web_app_adapter import Workbench


EXAMPLE = Path(__file__).parents[1] / "examples/synthetic-two-label-panel.json"
FIELD = Identity("local-pc", "field", pc_name="DEMO-STATION")
WJ_A, WJ_B, WJ_UNKNOWN = "Demo WJ ALPHA", "Demo WJ BETA", "Demo WJ OUTSIDE"
OLD_A, OLD_B = "SYN-OLD-A", "SYN-OLD-B"
NEW_A, NEW_B = "SYN-NEW.A", "SYN-NEW-B"


class PlanBindingTests(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.now = datetime(2026, 11, 22, 10, tzinfo=SHANGHAI)
        self.ledger = Ledger(self.folder / "events.sqlite3", "demo-station")
        self.addCleanup(self.ledger.close)
        self.scan = {"model": "Alpha", "part": OLD_A, "lane": "B"}
        self.source = SimpleNamespace(current=lambda _: self.scan)
        self.store = Registry(self.folder, field_mode=True)
        self.station = self.context(self.source)
        self.ui = Workbench(self.folder, field_mode=True, station_context=self.station)
        self.key = self.recipe("Alpha", "fixture", OLD_A, OLD_B)
        self.seal = digest(self.store.get_revision(*self.key)["recipe"])

    def context(self, source):
        return StationContext(source, self.store, ComparisonJournal(self.ledger), now=lambda: self.now, manual_selection=True)

    def recipe(self, model, part, a, b, version=None):
        recipe = json.loads(EXAMPLE.read_bytes())
        recipe.update(model_id=model, part_id=part)
        camera = recipe["slots"]["Top"]
        recipe["slots"] = {"Cam1": {**deepcopy(camera), "side": "A"}, "Cam2": {**deepcopy(camera), "side": "B"}}
        recipe["parts"] = [{"number": a, "side": "A"}, {"number": b, "side": "B"}]
        if version is not None:
            recipe["version"] = version
        key = self.store.register(recipe, FIELD)
        # Fixture inserts the already-approved prerequisite seal. Actual approval paths have separate tests.
        with self.store.transaction(write=True) as db:
            rev = self.store._load(db, key)
            rev.update(status="approved", approval={"recipe_sha256": digest(rev["recipe"])})
            self.store._put(db, rev)
            db.execute("INSERT OR REPLACE INTO active VALUES(?,?,?)", key)
        return key

    def plan(self, context, *details, assembly=False, age=0):
        names = {name for _, name in details}
        payload = {"parts": tuple(number for number, _ in details), "part_details": tuple(
            {"part_no": number, "model_name": name} for number, name in details),
            "status": "planned" if assembly else "current", "production_process": "assembly" if assembly else "injection",
            "assembly_line": "C" if assembly else None, "machine_number": None if assembly else 3,
            "source": "assembly_line_plan" if assembly else "injection_plan_mes_shots",
            "model_name": next(iter(names)) if len(names) == 1 else None}
        context._wj = payload, business_day(self.now), monotonic() - age

    def candidate(self, number):
        return next(row for row in self.station.state()["binding_suggestions"] if row["part_no"] == number)

    def confirm(self, number, side, name="테스트 작업자", **changes):
        candidate = self.candidate(number)
        request = {field: candidate[field] for field in ("model_name", "part_no", "model_id", "part_id", "version")}
        return self.ui.action(FIELD, {**request, "action": "confirm_plan_binding", "side": side,
                                     "confirmed_name": name, **changes})

    def register_wj(self):
        self.plan(self.station, (OLD_A, WJ_A), (OLD_B, WJ_A))
        self.confirm(OLD_A, "A")

    def test_replaced_pair_requires_each_manual_side_and_records_who_when(self):
        self.plan(self.station, (OLD_A, WJ_A), (OLD_B, WJ_A))
        first = self.station.state()
        self.assertEqual(first["inspection_status"], "pending")
        self.assertEqual(first["wj_parts"], [OLD_A, OLD_B])
        self.assertEqual(self.candidate(OLD_A)["side_options"], [{"slot": "Cam1", "side": "A"}])
        with self.assertRaisesRegex(RecipeError, "side was not selected"):
            self.confirm(OLD_A, "B")
        with self.assertRaisesRegex(RecipeError, "operator name"):
            self.confirm(OLD_A, "A", "   ")
        self.assertEqual(self.confirm(OLD_A, "A")["side"], "A")
        self.scan["part"] = NEW_A
        self.plan(self.station, (NEW_B, WJ_A), (NEW_A, WJ_A))
        pending = self.station.state()
        self.assertEqual((pending["inspection_status"], pending["status"], pending["recipe_version"]), ("pending", "match", None))
        for code in (NEW_A, NEW_B):
            row = self.candidate(code)
            self.assertEqual([entry["side"] for entry in row["side_options"]], ["A", "B"])
            self.assertIsNone(row["side"])
        self.assertEqual(self.confirm(NEW_A, "A")["side"], "A")
        self.confirm(NEW_B, "B", "试验员")
        self.scan["part"] = NEW_B
        ready = self.station.state()
        self.assertEqual((ready["side"], ready["recipe_version"], ready["selected_wj_model"]), ("B", 1, WJ_A))
        self.assertFalse(ready["binding_suggestions"])
        self.assertEqual(digest(self.store.get_revision(*self.key)["recipe"]), self.seal)
        fresh = Registry(self.folder, field_mode=True)
        rows = fresh.plan_bindings([WJ_A.lower()])
        self.assertEqual({(r["part_no"], r["side"], r["confirmed_name"]) for r in rows},
                         {(OLD_A, "A", "테스트 작업자"), (NEW_A, "A", "테스트 작업자"), (NEW_B, "B", "试验员")})
        for row in rows:
            self.assertIsNotNone(datetime.fromisoformat(row["confirmed_at"]).tzinfo)
        history = [row for row in fresh.history(*self.key[:2]) if row["action"] == "plan_part_link"]
        self.assertEqual(len(history), 3)
        self.assertEqual({row["pc_name"] for row in history}, {"DEMO-STATION"})
        self.assertEqual({row["wj_model_name"] for row in history}, {WJ_A})
        self.assertEqual({row["version"] for row in history}, {1})

    def test_unregistered_stops_before_input_or_engine_and_has_no_ng(self):
        self.scan = None
        mode = self.context(None)
        self.ui.station_context = mode
        self.plan(mode, ("SYN-UNKNOWN", WJ_UNKNOWN))
        state = self.ui.state(FIELD, {"view": "operator"})
        self.assertEqual(state["station_context"]["inspection_status"], "unregistered")
        self.assertIsNone(state["revision"])
        self.assertEqual(state["station_context"]["wj_model_name"], WJ_UNKNOWN)
        with patch.object(self.ui, "_image_input") as image, patch("field_replacement.vision_universal.onboarding.Engine") as engine:
            with self.assertRaisesRegex(RecipeError, "No registered inspection"):
                self.ui.action(FIELD, {"action": "inspect", "model_id": "Alpha", "part_id": "fixture", "version": 1,
                                       "slot": "Cam1", "part_number": OLD_A})
            image.assert_not_called()
            engine.assert_not_called()
        with self.store.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM inspection").fetchone(), (0,))

    def test_registered_multi_model_assembly_uses_exact_barcode_and_no_guess_without_it(self):
        self.register_wj()
        self.recipe("Beta", "counter", "SYN-BETA-A", "SYN-BETA-B")
        self.scan.update(model="Beta", part="SYN-BETA-A")
        self.plan(self.station, (OLD_B, WJ_A), ("SYN-BETA-A", WJ_B), ("SYN-UNREGISTERED", WJ_UNKNOWN), assembly=True)
        self.assertIsNone(self.station.state()["wj_model_name"])
        self.confirm("SYN-BETA-A", "A")
        state = self.station.state()
        self.assertEqual((state["model_id"], state["selected_wj_model"], state["assembly_line"]), ("Beta", WJ_B, "C"))
        self.scan.update(model="Beta", part="SYN-UNREGISTERED")
        self.assertEqual(self.station.state()["inspection_status"], "unregistered")
        mode = self.context(None)
        mode._wj = self.station._wj
        self.assertEqual(mode.state()["inspection_status"], "waiting")
        self.assertFalse(mode.state()["manual_selection"])

    def test_same_wj_model_separate_components_prefer_exact_evidence_and_hold_ambiguous_part(self):
        self.register_wj()
        self.recipe("Alpha", "second-component", "SYN-OTHER-A", "SYN-OTHER-B")
        self.scan["part"] = OLD_A
        self.plan(self.station, (OLD_A, WJ_A), ("SYN-OTHER-B", WJ_A), (NEW_A, WJ_A))
        state = self.station.state()
        self.assertEqual((state["inspection_status"], state["part_id"]), ("ready", "fixture"))
        self.assertEqual([row["status"] for row in state["wj_components"]], ["ready", "pending", "ambiguous"])
        self.assertEqual([row["part_no"] for row in state["binding_suggestions"]], ["SYN-OTHER-B"])
        self.scan["part"] = "SYN-OTHER-B"
        self.assertEqual(self.confirm("SYN-OTHER-B", "B")["part_id"], "second-component")
        self.scan["part"] = NEW_A
        self.plan(self.station, (NEW_A, WJ_A))
        state = self.station.state()
        self.assertEqual(state["inspection_status"], "ambiguous")
        self.assertFalse(state["binding_suggestions"])
        self.assertIsNone(state["recipe_version"])
        self.plan(self.station, (OLD_A, WJ_A), (NEW_A, WJ_A))
        self.assertEqual(self.candidate(NEW_A)["part_id"], "fixture")
        self.assertEqual(self.confirm(NEW_A, "B")["part_id"], "fixture")

    def test_configured_equipment_stays_visible_when_plan_expires_without_manual_bypass(self):
        context = self.context(None)
        context.client = SimpleNamespace(binding=lambda: {"production_process": "assembly", "assembly_line": "C"})
        self.plan(context, (OLD_A, WJ_A), assembly=True, age=100)
        view = context.state()
        self.assertEqual((view["production_process"], view["assembly_line"]), ("assembly", "C"))
        self.assertEqual(view["inspection_status"], "plan_unavailable")
        self.assertFalse(view["manual_selection"])
        self.assertFalse(view["binding_suggestions"])
        self.assertEqual(view["wj_parts"], [])

    def test_slot_routing_and_confirmation_staleness(self):
        self.register_wj()
        self.plan(self.station, (NEW_A, WJ_A), (NEW_B, WJ_A))
        self.confirm(NEW_A, "A")
        before = self.candidate(NEW_B)
        self.plan(self.station, (NEW_A, WJ_A), (NEW_B, WJ_A), age=100)
        with self.assertRaisesRegex(RecipeError, "current WJ plan changed"):
            self.station.confirm_binding({**before, "side": "B"}, FIELD)
        self.assertFalse(self.station.state()["binding_suggestions"])
        self.plan(self.station, (NEW_A, WJ_A), (NEW_B, WJ_A))
        self.confirm(NEW_B, "B")
        mode = self.context(None)
        mode._wj = self.station._wj
        self.ui.station_context = mode
        self.assertEqual(mode.state()["slot_parts"], {"Cam1": NEW_A, "Cam2": NEW_B})
        data = self.ui.state(FIELD, {"view": "operator"})
        self.assertEqual(data["selected"]["model_id"], "Alpha")
        request = {"action": "inspect", "model_id": "Alpha", "part_id": "fixture", "version": 1,
                   "slot": "Cam2", "part_number": NEW_A}
        with patch.object(self.ui, "_image_input", return_value=b"fixture"), \
                patch("field_replacement.vision_universal.onboarding.checked_image", return_value=object()), \
                patch("field_replacement.vision_universal.onboarding.Engine") as engine:
            engine.return_value.evaluate.return_value = {"capture": {"status": "NG"}, "overall": "retake", "slot": "Cam2"}
            self.assertEqual(self.ui.action(FIELD, request)["result"]["overall"], "retake")
            self.assertEqual(engine.return_value.evaluate.call_args.args[0], "Cam2")
        self.ui.station_context = self.station
        self.scan["part"] = NEW_A
        with patch.object(self.ui, "_image_input", return_value=b"fixture"), \
                patch("field_replacement.vision_universal.onboarding.Engine") as engine:
            self.assertEqual(self.ui.action(FIELD, request)["result"]["overall"], "model_mismatch")
            engine.assert_not_called()

    def test_existing_alias_requires_reconfirmation_after_version_switch(self):
        self.register_wj()
        self.plan(self.station, (NEW_A, WJ_A))
        self.confirm(NEW_A, "A")
        self.scan["part"] = NEW_A
        self.assertEqual(self.station.state()["recipe_version"], 1)
        # Use a valid clone, then change only the test fixture seal/active pointer.
        actor = Identity("local-pc", "field", confirmed_name="테스트", pc_name="DEMO-STATION")
        v2 = self.store.clone(self.key, "Synthetic next version", actor)
        with self.store.transaction(write=True) as db:
            rev = self.store._load(db, v2)
            rev.update(status="approved", approval={"recipe_sha256": digest(rev["recipe"])})
            self.store._put(db, rev)
            db.execute("INSERT OR REPLACE INTO active VALUES(?,?,?)", v2)
        self.assertEqual(self.station.state()["inspection_status"], "pending")
        self.assertEqual(self.candidate(NEW_A)["version"], 2)
        self.assertEqual(self.confirm(NEW_A, "A")["recipe_version"], 2)
