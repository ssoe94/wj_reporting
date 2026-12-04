"""Offline integration with actual 049 render/approval helpers; no hardware or WJ server."""
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import Mock, patch
import sys

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / 'field-sync'))
import field_sync054 as fs
from field_agent.config import station_lock
from field_replacement.weigh.label_revisions import LabelRevisions, SAMPLE
from field_replacement.weigh.station.label_revision_admin import _default, recipe_for
from field_replacement.weigh.protected_file import require_protected_file


class NativeField054(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.vault = self.root / 'label-revisions'
        self.vault.mkdir(mode=0o700)
        self.data = self.root / 'data'
        self.data.mkdir()
        self.site = fs.Site("imm11",self.root,self.data,self.vault,True)
        self.native = LabelRevisions(self.vault)
        self.a = {**_default("70/75","fields"),"parts":["SYNTH75"]}
        self.b = {**_default("85","zpl"),"parts":["SYNTH85"]}
        self.doc = {"parts":[{"part_no":p,"enabled":True,"model_group":g,"side":"A"}
                     for p,g in (("SYNTH75","70/75"),("SYNTH85","85"))],
                    "reading_rules":[{"part_no":"SYNTH75","prefix":"SYNTH75N","min_length":9,"max_length":30}],
                    "settings":{"ports":{"reader":"COM8"},"printer":"idprt_usb","model_groups":["70/75","85"]},
                    "labels":[self.a,self.b]}
        self.nonce = "CD00000054"
        self.fp = fs.digest({"local":"printer-049"})
        self.idle = lambda site: station_lock(site.data)
        self.proof = lambda site,lab,printer: (None,self.fp,{"printer_mode":"idprt_usb"})
        self.acks = []
        self.calls = []
        self.version = 1

    def envelope(self, *, version=2, document=None):
        doc = self.doc if document is None else document
        return {"contract":"wj.field.v1","station_id":"imm11","label_config":{
               "version":version,"state":"approved","digest":fs.digest(doc),"document":doc}}

    def wire(self, body=None):
        if body is None:
            return {"station_id":"imm11","version":self.version,"reader":fs.route(self.doc)[1],
                    "printer":fs.route(self.doc)[0], "labels":[
                {"document":doc,"digest":fs.digest(doc),"challenge":self.nonce,"context_digest":fs.proof_context(self.doc,doc)} for doc in self.doc["labels"]]}
        self.acks.append(body)
        return {"station_id":"imm11","version":body["version"],"recorded":True,"digest":body["digest"]}

    def print_scan(self,site,row,port):
        self.calls.append((site,port,row["digest"]))
        return self.fp, fs.digest("rendered-bytes"), "TEST:"+row["challenge"]

    def attest(self, label, **kw):
        return fs.attest(self.site,self.version,fs.digest(label),"COM8","local-owner",
                         kw.get("wire",self.wire), safe=self.idle, print_scan=kw.get("printer",self.print_scan))

    def apply(self, version=2, retire=False):
        return fs.apply_snapshot(self.site,self.envelope(version=version),"local-owner",retire=retire,
                                 safe=self.idle,check_recipe=self.proof)

    def test_read_only_unconfigured_and_mismatch_get(self):
        self.assertIsNone(fs.read_active("imm11",site=self.site))
        self.assertFalse(self.site.database.exists())
        client=Mock()
        client.get.return_value={**self.envelope(),"station_id":"imm10"}
        with self.assertRaisesRegex(ValueError,"wrong_station"):
            fs.sync(self.site,"admin",client=client,safe=self.idle)
        client.get.assert_called_once_with(fs.CONFIG_URL)
        self.assertFalse(self.site.database.exists())
        for form in ({"state":"draft"},{"digest":"a"*64},{"version":False}):
            resp=self.envelope()
            resp["label_config"].update(form)
            with self.assertRaises(ValueError):
                fs.apply_snapshot(self.site, resp,"admin",safe=self.idle)

    def test_wrong_scan_no_proof_and_network_retry_no_extra_print(self):
        with self.assertRaisesRegex(ValueError,"physical_match"):
            self.attest(self.a,printer=lambda *args:(self.fp,self.fp,"TEST:OTHERLABEL"))
        self.assertFalse(self.acks)
        def noack(body=None):
            if body: raise OSError("outbound interrupted")
            return self.wire()
        with self.assertRaises(OSError):
            self.attest(self.a,wire=noack)
        self.assertEqual(len(self.calls),1)
        self.attest(self.a)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.acks[0]["scan"],"TEST:CD00000054")
        self.assertIsNone(self.native.approved_for("SYNTH75","75"))

    def test_atomic_apply_native_049_cannot_publish_partial_multi_label(self):
        self.attest(self.a)
        with self.assertRaisesRegex(ValueError,"local_print_and_rescan"):
            self.apply()
        self.assertIsNone(self.native.approved_for("SYNTH75","75"))
        self.assertIsNone(fs.read_active("imm11",site=self.site))
        self.attest(self.b)
        self.assertEqual(self.apply(),"applied")
        self.assertEqual(self.apply(),"already_applied")
        self.assertEqual(len(self.native.history()),2)
        self.assertEqual(self.native.approved_for("SYNTH75","75"),self.a)
        self.assertIsNone(self.native.approved_for("SYNTH75","85"))
        self.assertEqual(self.native.approved_for("SYNTH85","85"),self.b)
        self.assertEqual(fs.read_active("imm11",site=self.site)["document"],self.doc)
        with self.assertRaisesRegex(ValueError,"older_revision"):
            self.apply(1)
        self.doc["settings"]["model_groups"].append("other")
        with self.assertRaisesRegex(ValueError,"revision_conflict"):
            self.apply(2)

    def test_idle_lock_and_hand_off_removal_preserve_operating_profile(self):
        with station_lock(self.site.data), self.assertRaises(ValueError):
            self.apply()
        for d in (self.a,self.b):
            self.attest(d)
        self.apply()
        self.doc["labels"]=[self.b]
        self.doc["parts"][0]["enabled"]=False
        with self.assertRaisesRegex(ValueError,"retirement_needs_operator"):
            self.apply(4)
        self.assertEqual(fs.read_active("imm11",site=self.site)["version"],2)
        self.assertEqual(self.apply(4,retire=True),"applied")
        self.assertIsNone(self.native.approved_for("SYNTH75","75"))
        self.assertEqual(self.native.approved_for("SYNTH85","85"),self.b)
        self.assertEqual(self.native.history()[-1]["state"],"retired")
        self.assertFalse((self.data/'field-events.sqlite3').exists())
        self.assertFalse((self.data/'ledger.sqlite3').exists())

    def test_part_scope_semifinished_and_reading_gate(self):
        self.doc["parts"][0]["enabled"]=False
        with self.assertRaisesRegex(ValueError,"label_scope"):
            self.apply()
        self.doc["parts"][0]["enabled"]=True
        for code,gr,side,status in [("SYNTH75N1","70/75","A",True),("SYNTH75N1","70/75","B",False),
                                     ("SYNTH75N1","85","A",False),("SYNTH75XX","70/75","A",False)]:
            self.assertEqual(fs.allow_scan(self.doc,code,gr,side)[0],status)
        self.doc["parts"][0]["part_no"]=fs.COUNT_PART
        self.a["parts"]=[fs.COUNT_PART];self.doc["reading_rules"]=[]
        with self.assertRaisesRegex(ValueError,"label_scope"):
            self.apply()

    def test_derived_usb_sample_varies_by_challenge_without_production_identifiers(self):
        from field_replacement.weigh import label_revisions as lab
        data = fs.sample_bytes(recipe_for("70/75"), self.a, self.nonce)
        other = fs.sample_bytes(recipe_for("70/75"), self.a, "AB12345678")
        self.assertNotEqual(data,other)
        self.assertEqual(data.count(b"^GFA,"),1)
        self.assertEqual(data.count(b"^PQ1,0,1,N"),1)
        self.assertIn(b"TEST-NO-PROD",data)
        self.assertNotIn(b"SYNTH75",data)
        self.assertEqual(lab.SAMPLE["barcode"],"TEST:DO-NOT-USE")
        from field_agent.weigh.scanner_io import FrameDecoder
        f = FrameDecoder()
        self.assertFalse(f.feed(b"TEST:CD000"))
        self.assertEqual(f.feed(b"00054\r")[0]["barcode"],"TEST:CD00000054")

    def test_offline_previous_version_wrong_printer_and_count_lock(self):
        self.attest(self.a);self.attest(self.b)
        self.fp=fs.digest("different device")
        with self.assertRaisesRegex(ValueError,"local_print_and_rescan"):
            self.apply()
        self.assertIsNone(fs.read_active("imm11",site=self.site))

    def test_new_sku_before_weight_calibration_can_print_but_never_issues(self):
        def attached(requested, native):
            self.assertEqual(requested,"iF43")
            return {"printer_mode":"idprt_usb","idprt_device_path":"SYNTH_USBPRINT"}
        fresh = self.a | {"parts":["BRAND-NEW"]}
        recipe, fingerprint, printer = fs._verify_recipe(self.site,fresh,"iF43",resolve_printer=attached)
        self.assertTrue(fs.HEX.fullmatch(fingerprint))
        self.assertEqual(recipe["part"]["size"],"75")
        self.assertEqual(recipe["part"]["part_no"],"TEST049")
        self.assertNotIn(b"BRAND-NEW",fs.sample_bytes(recipe,fresh,self.nonce))
        self.assertFalse((self.data/"weigh.json").exists())
        self.assertFalse((self.data/"field-events.sqlite3").exists())
        self.a["parts"]=["BRAND-NEW"];self.doc["parts"][0]["part_no"]="BRAND-NEW"
        self.doc["reading_rules"]=[]
        self.attest(self.a);self.attest(self.b);self.apply()
        self.assertEqual(self.native.approved_for("BRAND-NEW","75"),self.a)
        self.assertFalse((self.data/"field-events.sqlite3").exists())
        from managed_labels054 import authorized_label, policy_store
        from types import SimpleNamespace
        managed=policy_store(self.doc)
        blank=managed.__new__(managed)
        blank.settings=SimpleNamespace(render_recipes={})
        self.assertEqual(blank._reservation(None,"BRAND-NEW",None,1),(None,"wj_label_scope"))
        self.assertIsNone(authorized_label(self.doc,fs.COUNT_PART))

    def test_route_side_change_requires_current_draft_and_stock_reproof(self):
        self.attest(self.a);self.attest(self.b);self.apply()
        self.doc["parts"][0]["side"]="B"
        with self.assertRaisesRegex(ValueError,"local_print_and_rescan"):
            self.apply(4)
        self.version=3
        self.attest(self.a);self.apply(6)  # missed v4; v6 is an unchanged approved revision
        self.doc["settings"]["printer"]="new-id"
        with self.assertRaisesRegex(ValueError,"local_print_and_rescan"):
            self.apply(8)
        self.version=7
        self.attest(self.a);self.attest(self.b);self.apply(8)
        self.fp=fs.digest("another-physical-device")
        with self.assertRaisesRegex(ValueError,"local_print_and_rescan"):
            self.apply(8)

    def test_devices_scope_and_preservation_of_previous_bindings(self):
        from managed_labels054 import effective_devices
        from types import SimpleNamespace
        def usb(port,vid,pid):
            return SimpleNamespace(device=port,vid=vid,pid=pid,location=port)
        native={"scanner":{"ports":{"A":"COM3"}},"scale":{"port":"COM2"}}
        stock=[usb("COM7",0x26f1,0xd001),usb("COM8",0x26f1,0xd001),usb("COM9",0x067b,0x2303)]
        target={"printer_mode":"idprt_usb","idprt_device_path":"test"}
        policy={"settings":{"ports":{"scanner_a":"COM7","reader":"COM8","scale":"COM9"}}}
        updated=effective_devices(policy,native,stock,target)
        self.assertEqual(updated["scanner"]["ports"],{"A":"COM7","B":"COM8"})
        self.assertEqual(updated["scale"]["port"],"COM9")
        self.assertEqual(native["scanner"]["ports"],{"A":"COM3"})
        with self.assertRaisesRegex(ValueError,"verified_scale"):
            effective_devices({"settings":{"ports":{"scale":"COM7"}}},native,stock,target)

    def test_native_049_count_lock_stops_pull_and_waiting_queue_is_preserved(self):
        from field_replacement.weigh.station.label_revision_admin import _idle_and_no_queue
        import sqlite3
        native=self.root/"native"
        native.mkdir()
        with station_lock(native): pass
        (self.root/"weight-count.json").write_text(json.dumps({"label_data_root":str(native)}))
        q=self.data/"field-events.sqlite3"
        with sqlite3.connect(q) as db:
            db.execute("CREATE TABLE weigh_jobs(state TEXT)")
            db.execute("INSERT INTO weigh_jobs VALUES('uncertain')")
        with patch("field_replacement.weigh.station.label_revision_admin.check_legacy_stopped"):
            with self.assertRaisesRegex(ValueError,"Pending print work"):
                _idle_and_no_queue(self.data)
            with station_lock(native), self.assertRaises(ValueError):
                _idle_and_no_queue(self.data)
        with sqlite3.connect(q) as db:
            self.assertEqual(db.execute("SELECT state FROM weigh_jobs").fetchone(),("uncertain",))
        self.assertFalse(self.site.database.exists())

    def test_managed_actual_ledger_serial_scope_and_reread_proof(self):
        from contextlib import closing
        from decimal import Decimal
        from field_agent.ledger import Ledger
        from field_agent.weigh.rules import CycleEvent, evaluate_weight
        from field_replacement.weigh import handoff
        from field_replacement.weigh.tests.test_compact import HandoffTests, config, PART, STATION, NOW
        from field_pilot.diagnostics import write_json
        from field_replacement.weigh.render import ApprovedSettings
        from managed_labels054 import policy_store
        fixture=HandoffTests();self.addCleanup(fixture.doCleanups);fixture.setUp()
        raw=config("75")
        data=fixture.data.resolve()
        write_json(data/"weigh.json",raw)
        self.assertTrue(fixture.import_floor()["cutover_ready"])
        cutover=(data/handoff.CUTOVER).read_bytes()
        self.doc["parts"][0].update(part_no=PART)
        self.doc["reading_rules"][0].update(part_no=PART,prefix=PART)
        self.a["parts"]=[PART]
        site=fs.Site("imm11", self.root, data, data.parent/"label-revisions", True)
        site.vault.mkdir(mode=0o700)
        self.site=site
        self.attest(self.a); self.attest(self.b); self.apply()
        with closing(Ledger(data/"field-events.sqlite3",STATION)) as ledger:
            settings=ApprovedSettings(raw,data)
            settings.cutover,settings.cutover_print_db,settings.cutover_scan_db=handoff.validated_sources(
                data,{"station_id":STATION,"legacy_root":str(fixture.old)},settings,ledger)
            settings.record_recipes()
            store=policy_store(self.doc)(ledger,settings,clock=lambda:NOW)
            with ledger.read() as conn:
                self.assertEqual(store._reservation(conn,PART,NOW,3),(9,None))
            profile=store.product.profile
            cycle=CycleEvent("accepted",Decimal(60),evaluate_weight(60,profile))
            saved=store.record(cycle,scale_mode="GS",scale_status="ST",moment=NOW)
            self.assertEqual(saved["quantity"],3)
            row,attempt=store.begin_dispatch();store.finish(row,attempt,"submitted")
            with ledger.read() as db:
                product=db.execute("SELECT barcode,serial FROM weigh_jobs ORDER BY serial LIMIT 1").fetchone()
            barcode=product["barcode"];self.assertEqual(product["serial"],9)
            with self.assertRaisesRegex(ValueError,"awaiting_rescan"):
                fs.no_unconfirmed_labels(data)
            reject=store.reread(barcode,"B",request_id="lane-b",moment=NOW)
            self.assertEqual(reject["status"],"review_required")
            self.assertEqual(store.reread(barcode,"B",request_id="lane-b",moment=NOW)["seq"],reject["seq"])
            self.assertEqual(store.reread(barcode,"A",request_id="lane-a",moment=NOW)["status"],"ok")
            self.assertEqual(store.reread(barcode,"A",request_id="different",moment=NOW)["status"],"duplicate")
            with ledger.read() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM weigh_confirmations").fetchone()[0],1)
                self.doc["parts"][0]["enabled"]=False
                self.assertEqual(store._reservation(db,PART,NOW,3),(None,"wj_label_scope"))
                remaining = [row[0] for row in db.execute("SELECT barcode FROM weigh_jobs WHERE barcode<>?", (barcode,))]
            self.doc["parts"][0]["enabled"]=True
            for i,code in enumerate(remaining):
                self.assertEqual(store.reread(code,"A",request_id="open-"+str(i),moment=NOW)["status"],"ok")
            fs.no_unconfirmed_labels(data)
        self.assertEqual(cutover,(data/handoff.CUTOVER).read_bytes())


if __name__ == '__main__':
    main()
