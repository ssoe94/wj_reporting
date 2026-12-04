"""Imm11 managed label work, only after the native 049 production handoff."""
from copy import copy, deepcopy
from pathlib import Path

from field_sync054 import COUNT_PART, allow_scan, digest, proof_context, read_active, require, _verified_usb, _verify_recipe


def group_for(document, part):
    return next((p["model_group"] for p in document["parts"] if p["part_no"]==part and p["enabled"]), None)


def authorized_label(document, part):
    if part == COUNT_PART or group_for(document,part) is None:
        return None
    return next((label for label in document["labels"] if part in label["parts"]), None)


def policy_store(document):
    from native_adapters054 import managed_reread
    from field_replacement.weigh.store import CompactWeighStore

    class ManagedStore(CompactWeighStore):
        def _reservation(self, conn, part, moment, quantity):
            template = authorized_label(document,part)
            current = self.settings.render_recipes.get(part,{})
            if template is None or current.get("label_revision") != template:
                return None, "wj_label_scope"
            # Validate the issued barcode shape from the actual native part, site, vendor
            # and date; the native code still chooses and reserves the actual serial.
            from field_agent.protocol import event_time
            from field_agent.weigh.serials import make_barcode
            first, blocked = super()._reservation(conn,part,moment,quantity)
            if blocked:
                return first,blocked
            route = next(p for p in document["parts"] if p["part_no"]==part)
            for serial in range(first,first+quantity):
                code = make_barcode(part,serial,self.settings.code,event_time(moment).date())
                if not allow_scan(document,code,route["model_group"],route["side"])[0]:
                    return None, "wj_reading_rule"
            return first,None

        def additional_read_rule(self, code, product, slot):
            part = product.profile.part_no
            group = group_for(document,part)
            return bool(authorized_label(document,part) and
                        allow_scan(document,code,group,slot)[0])

        reread = managed_reread
    return ManagedStore


def effective_devices(policy, native, available, verified_printer):
    from field_agent.weigh.scanner_io import detect_scanner_ports, detect_wireless_ports, port_identity
    chosen = policy["settings"]["ports"]
    devices = deepcopy(native)
    devices["printer"] = verified_printer
    if "scale" in chosen:
        p = next((p for p in available if p.device.upper()==chosen["scale"] and p.vid==0x067b), None)
        require(p is not None, "verified_scale_required")
        devices["scale"] = {**devices.get("scale",{}), "port":p.device.upper()}
    scanner = deepcopy(devices.get("scanner",{}))
    fixed = {p.device.upper():p for p in detect_scanner_ports(available)}
    wireless = {p.device.upper():p for p in detect_wireless_ports(available)}
    lanes = {lane:chosen[key] for lane,key in (("A","scanner_a"),("B","scanner_b")) if key in chosen}
    if "reader" in chosen:
        p = chosen["reader"]
        if p in wireless:
            lanes["W"] = p
            scanner["wireless_enabled"] = True
        elif p in fixed:
            # A sole designated fixed reader is A unless both fixed lanes were already assigned;
            # do not silently repurpose a third fixed reader as the wireless lane.
            free = [lane for lane in ("A","B") if lane not in lanes]
            require(free, "confirm_reader_lane")
            lanes[free[0]]=p
        else:
            raise ValueError("verified_reader_required")
    for lane,port in lanes.items():
        candidates = wireless if lane=="W" else fixed
        require(port in candidates, "verified_reader_required")
        scanner.setdefault("ports",{})[lane] = port
        scanner.setdefault("identities",{})[lane] = port_identity(candidates[port])
    if lanes:
        scanner["locked_lanes"] = sorted(set(scanner.get("locked_lanes",[]))|set(lanes))
    devices["scanner"] = scanner
    return devices


def run(site):
    import json
    from contextlib import closing
    import sqlite3
    from time import monotonic
    from serial.tools.list_ports import comports
    from field_agent.config import station_lock
    from field_agent.weigh.app import make_devices
    from field_agent.weigh.settings import hash_json
    from field_replacement.common import session
    from field_replacement.weigh.count_only import load_profile
    from field_replacement.weigh.operations import prepare_storage
    from native_adapters054 import managed_operate
    require(site.weigh, "imm11_label_station_only")
    profile = load_profile(site.data, site.vault.parent/"weight-count.json")
    require(profile.part_no == COUNT_PART and profile.station_id == site.station and
            (profile.label_data_root/"agent.lock").is_file(), "wrong_weigh_site")
    # Both station and count-native locks are held for the entire shift. Serial floor,
    # authority, recipe recording, original app activation and device owners remain native.
    with station_lock(profile.label_data_root), session(site.data,"weigh_label",initialize=prepare_storage) as runtime:
        snapshot = read_active(site.station, site=site)
        require(snapshot and snapshot["document"]["labels"], "approved_labels_required")
        policy = snapshot["document"]
        def devices(settings, *, scanner_config, printer_preflight_timeout):
            selected = set(settings.products)
            commissioned = [lab for lab in policy["labels"] if selected.intersection(lab["parts"])]
            require(commissioned, "calibrate_and_commission_label_part")
            with closing(sqlite3.connect(site.database.as_uri()+"?mode=ro",uri=True)) as conn:
                for lab in commissioned:
                    row = conn.execute("""SELECT p.recipe_digest FROM wj054_proof p JOIN wj054_ack a
                        USING(station,version,digest) WHERE station=? AND digest=? AND version<=? AND context_digest=?
                        ORDER BY version DESC LIMIT 1""",
                        (site.station,digest(lab),snapshot["version"],proof_context(policy,lab))).fetchone()
                    require(row and _verify_recipe(site,lab,policy["settings"]["printer"])[1]==row[0],
                            "printer_stock_changed_repeat_proof")
            target = _verified_usb(policy["settings"]["printer"],settings.devices.get("printer"))
            updated = effective_devices(policy,{**settings.devices,"scanner":scanner_config},list(comports()),target)
            settings.devices = updated
            settings.printer_route = hash_json({"printer":updated["printer"],"mode":settings.mode})
            return make_devices(settings, scanner_config=updated["scanner"],
                                printer_preflight_timeout=printer_preflight_timeout)
        return managed_operate(site.data,runtime,devices,policy_store(policy))
