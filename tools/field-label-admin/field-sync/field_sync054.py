"""Token-scoped WJ station revision delivery. No field device or network access at import."""
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import argparse
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
from time import monotonic
from urllib.request import Request

COUNT_PART = "MAM66002511"
CONFIG_URL = "/api/field/v1/station-config/"
PROOF_URL = "/api/field/v1/label-proof/"
CONTRACT = "wj.field.v1"
PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", re.ASCII)
PORT = re.compile(r"COM[1-9][0-9]{0,3}", re.ASCII)
HEX = re.compile(r"[0-9a-f]{64}", re.ASCII)
NONCE = re.compile(r"[0-9A-F]{10}", re.ASCII)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def digest(value):
    return sha256(canonical(value)).hexdigest()


def regular(path):
    path = Path(path)
    for entry in (path, *path.parents):
        attrs = entry.lstat()
        require(not (stat.S_ISLNK(attrs.st_mode) or
                     getattr(attrs, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT), "reparse_path")
    return path


@dataclass(frozen=True)
class Site:
    station: str
    connection: Path
    data: Path
    vault: Path
    weigh: bool

    @property
    def database(self):
        return self.vault / ("revisions.sqlite3" if self.weigh else "station-054.sqlite3")


def site_for(station):
    if station == "imm11":
        base = Path(r"C:\Program Files\Weigh049")
        return Site(station, Path(r"C:\WJ\Station041-imm11\station-data"), base / "data",
                    base / "label-revisions", True)
    require(station == "imm10", "uncommissioned_station")
    return Site(station, Path(r"C:\WJ\Station040-imm10\station-data"),
                Path(r"C:\WJ\FieldReplacement-imm10\data"),
                Path(r"C:\Program Files\WJ Work Start 054\configuration"), False)


def read_active(station, *, site=None):
    """UI snapshot only. Missing file/table is a normal unconfigured/049-only installation."""
    site = site or site_for(station)
    if not site.database.exists():
        return None
    path = regular(site.database)
    if site.weigh and os.name == "nt":
        from field_replacement.weigh.protected_file import require_protected_file
        require_protected_file(path)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='wj054_config'").fetchone():
            return None
        return _current(conn, station)


def _current(conn, station):
    row = conn.execute("SELECT station,version,content,digest FROM wj054_config ORDER BY version DESC LIMIT 1").fetchone()
    if not row:
        return None
    content = json.loads(row[2])
    require(row[0] == station and digest(content) == row[3], "wrong_or_changed_cached_station")
    return {"version": row[1], "document": content, "digest": row[3]}


def allow_scan(document, code, group, side):
    """Additional central rule for a native scanner. Never authorize a native rejection."""
    if not document:
        return True, "native_rules", None
    listed = [p for p in document["parts"] if code.startswith(p["part_no"])]
    if not listed:
        return False, "unlisted_part", None
    part = max(listed, key=lambda p: len(p["part_no"]))
    number = part["part_no"]
    if not part["enabled"] or part["model_group"] != group or (part["side"] and part["side"] != side):
        return False, "disabled_group_or_side", number
    rules = [r for r in document["reading_rules"] if r["part_no"] == number]
    valid = not rules or any(code.startswith(r["prefix"]) and
                             r["min_length"] <= len(code) <= r["max_length"] for r in rules)
    return valid, "ok" if valid else "reading_rule", number


def _safe_text(s, n, blank=False):
    return isinstance(s, str) and len(s) <= n and (bool(s) and s == s.strip() and s.isprintable() or blank and s == "")


def validate(envelope, site):
    require(isinstance(envelope, dict) and envelope.get("contract") == CONTRACT and
            envelope.get("station_id") == site.station, "wrong_station")
    item = envelope.get("label_config")
    if item is None:
        return None
    require(isinstance(item, dict) and item.get("state") == "approved" and
            type(item.get("version")) is int and 0 < item["version"] <= 2**53-1, "approved_revision_required")
    doc = item["document"]
    require(isinstance(doc, dict) and set(doc) == {"parts","reading_rules","labels","settings"} and
            digest(doc) == item.get("digest"), "document_hash")
    settings = doc["settings"]
    require(isinstance(settings, dict) and set(settings) == {"model_groups","ports","printer"}, "settings")
    groups = settings["model_groups"]
    require(isinstance(groups, list) and len(groups) == len(set(groups)) and
            all(_safe_text(g, 100) for g in groups), "model_groups")
    ports = settings["ports"]
    require(isinstance(ports, dict) and set(ports) <= {"scanner_a","scanner_b","reader","scale"} and
            all(isinstance(p,str) and PORT.fullmatch(p) for p in ports.values()) and
            len(set(ports.values())) == len(ports) and _safe_text(settings["printer"],256,True), "devices")
    parts = {}
    require(isinstance(doc["parts"],list) and isinstance(doc["labels"],list) and
            isinstance(doc["reading_rules"],list), "collection")
    for p in doc["parts"]:
        require(set(p) == {"part_no","enabled","model_group","side"} and isinstance(p["part_no"],str)
                and PART.fullmatch(p["part_no"]) and p["part_no"] not in parts and
                type(p["enabled"]) is bool and p["model_group"] in groups and p["side"] in ("","A","B"), "part")
        parts[p["part_no"]] = p
    for rule in doc["reading_rules"]:
        require(set(rule) == {"part_no","prefix","min_length","max_length"} and rule["part_no"] in parts and
                _safe_text(rule["prefix"],128,True) and type(rule["min_length"]) is int and
                type(rule["max_length"]) is int and 1 <= rule["min_length"] <= rule["max_length"] <= 256, "reading_rule")
    covered = set()
    for lab in doc["labels"]:
        require(isinstance(lab, dict) and lab.get("schema") == "wj.label-revision.v1" and
                lab.get("group") in ("70/75","85") and lab.get("kind") in ("fields","zpl") and
                isinstance(lab.get("parts"),list) and lab["parts"] and not covered.intersection(lab["parts"]) and
                all(p in parts and parts[p]["enabled"] and (not site.weigh or p != COUNT_PART)
                    for p in lab["parts"]), "label_scope")
        covered.update(lab["parts"])
        if site.weigh:
            from field_replacement.weigh.label_revisions import normalize
            normalize(lab)
    return item


DDL = (
    "CREATE TABLE IF NOT EXISTS wj054_config(station TEXT NOT NULL,version INTEGER PRIMARY KEY,content TEXT NOT NULL,digest TEXT NOT NULL,received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)",
    "CREATE TABLE IF NOT EXISTS wj054_mapping(digest TEXT PRIMARY KEY,native_id INTEGER NOT NULL UNIQUE)",
    """CREATE TABLE IF NOT EXISTS wj054_proof(station TEXT NOT NULL,version INTEGER NOT NULL,digest TEXT NOT NULL,
       challenge TEXT NOT NULL,recipe_digest TEXT NOT NULL,port TEXT NOT NULL,actor TEXT NOT NULL,context_digest TEXT NOT NULL,
       payload_sha256 TEXT NOT NULL,scanned_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(station,version,digest))""",
    "CREATE TABLE IF NOT EXISTS wj054_ack(station TEXT NOT NULL,version INTEGER NOT NULL,digest TEXT NOT NULL,ack_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(station,version,digest))",
    *(f"""CREATE TRIGGER IF NOT EXISTS {t}_no_{op} BEFORE {op} ON {t}
           BEGIN SELECT RAISE(ABORT,'WJ field history is append-only'); END"""
      for t in ("wj054_config","wj054_proof","wj054_ack") for op in ("UPDATE","DELETE")),
)


@contextmanager
def transaction(site):
    regular(site.vault)
    if site.weigh:
        from field_replacement.weigh.label_revisions import LabelRevisions

        class NativeTransaction(LabelRevisions):
            """Use the native ACL, schema, validation and activation inside one SQLite transaction."""
            @contextmanager
            def _db(self, *, write=False):
                yield self.outer

        repo = NativeTransaction(site.vault)
        with LabelRevisions._db(repo, write=True) as conn:
            repo.outer = conn
            for sql in DDL:
                conn.execute(sql)
            yield conn, repo
    else:
        if site.database.exists():
            regular(site.database)
        with closing(sqlite3.connect(site.database,timeout=3)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            for sql in DDL:
                conn.execute(sql)
            yield conn, None


def no_unconfirmed_labels(root):
    path = root / "field-events.sqlite3"
    if not path.exists():
        return
    with closing(sqlite3.connect(regular(path).as_uri()+"?mode=ro", uri=True, timeout=2)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='weigh_jobs'").fetchone():
            return
        row = conn.execute("""SELECT 1 FROM weigh_jobs j WHERE j.state='submitted' AND j.mode='production'
                           AND NOT EXISTS (SELECT 1 FROM weigh_confirmations c
                               WHERE c.mode=j.mode AND c.barcode=j.barcode) LIMIT 1""").fetchone()
        require(not row, "printed_label_awaiting_rescan")


@contextmanager
def idle(site):
    from field_agent.config import station_lock
    if site.weigh:
        from field_replacement.weigh.station.label_revision_admin import _idle_and_no_queue
        # Verify actual legacy path in the native profile. Never assume a missing
        # production lock is a safe stopped station.
        from field_replacement.weigh.count_only import load_profile
        profile = load_profile(site.data, site.vault.parent / "weight-count.json")
        require(profile.station_id == site.station and profile.connection_root == site.connection and
                (profile.label_data_root / "agent.lock").is_file(), "wrong_weigh_site")
        with _idle_and_no_queue(site.data):
            for root in (site.data, profile.label_data_root):
                no_unconfirmed_labels(root)
            yield
    else:
        require((site.data / "agent.lock").is_file(), "expected_native_lock")
        with station_lock(site.data):
            # The installed 040 shell Python contains WJClient but excludes
            # the separate barcode component. Query its original EXE by name.
            ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            probe = "$ErrorActionPreference='Stop'; if (Get-CimInstance Win32_Process -Filter \"Name='BarcodeManager.exe'\") { exit 2 }"
            stopped = subprocess.run([str(ps),"-NoProfile","-NonInteractive","-Command",probe],
                                     capture_output=True, timeout=8).returncode == 0
            require(stopped, "legacy_barcode_or_state_unknown")
            yield


def _verified_usb(requested, native):
    """Resolve a requested name/path against verified local USB enumeration only."""
    from field_agent.weigh.hardware_io import list_idprt_usb_printers, _normalize_idprt_language
    devices = list_idprt_usb_printers(deadline=monotonic()+3)
    compatible = [d for d in devices if _normalize_idprt_language(d["command"]) == "zpl"]
    if requested and requested != "idprt_usb":
        compatible = [d for d in compatible if requested.casefold() in
                      {d["path"].casefold(),d["label"].casefold(),d["model"].casefold(),
                       ("iDPRT "+d["model"]).casefold()}]
    bound = (native or {}).get("idprt_device_path")
    if bound:
        compatible = [d for d in compatible if d["path"].casefold() == bound.casefold()]
    require(len(compatible) == 1, "verify_named_native_usb_printer")
    return {"printer_mode":"idprt_usb","idprt_device_path":compatible[0]["path"]}


def _verify_recipe(site, template, requested_printer="", *, resolve_printer=_verified_usb):
    """Allow physical layout qualification before a new product has weight/issuer data."""
    from field_replacement.weigh.station.label_revision_admin import _production_context, recipe_for
    existing, _codes, native_printer = _production_context(site.data, template)
    if existing:
        # All products bound to a common template must fit one physically tested stock.
        templates = existing
    else:
        # Prefer a site's already configured stock of the same group. With no such
        # stock yet 049 has one tested 60x30 mm, 300 dpi, three-column sample recipe.
        equivalents, _codes, native_printer = _production_context(site.data, {**template,"parts":[]})
        templates = equivalents or [recipe_for(template["group"])]
    require(not native_printer or native_printer.get("printer_mode") in (None,"idprt_usb"),
            "unsupported_native_printer_route")
    printed = {sha256(sample_bytes(r,template,"0000000000")).hexdigest() for r in templates}
    require(len(printed) == 1, "multiple_physical_stock_layouts")
    target = resolve_printer(requested_printer,native_printer)
    key = digest({"printer": target, "sample_layout": printed.pop(), "group":template["group"]})
    return templates[0], key, target


def route(document):
    settings = document["settings"]
    return (settings["printer"], settings["ports"].get("reader",""))


def proof_context(doc, template):
    scopes = set(template["parts"])
    def scoped(rows):
        return sorted((row for row in rows if row["part_no"] in scopes), key=lambda row:row["part_no"])
    settings = doc["settings"]
    return digest({"parts":scoped(doc["parts"]), "reading_rules":scoped(doc["reading_rules"]),
                   "ports":{k:v for k,v in settings["ports"].items() if k in ("scanner_a","scanner_b","reader")},
                   "printer":settings["printer"]})


def apply_snapshot(site, response, actor, *, retire=False, safe=idle, check_recipe=_verify_recipe):
    item = validate(response, site)
    if item is None:
        return "no_approved_revision"
    version, doc = item["version"], item["document"]
    with safe(site), transaction(site) as (conn, repo):
        prior = _current(conn, site.station)
        if prior is not None:
            require(version >= prior["version"], "older_revision")
            if prior["version"] == version:
                require(prior["digest"] == item["digest"], "revision_conflict")
        if repo:
            templates = {digest(template):template for template in doc["labels"]}
            scopes = {p for template in templates.values() for p in template["parts"]}
            # Retiring a whole scope explicitly hands that scope back to the native owner.
            for old_digest, revision in list(conn.execute("SELECT digest,native_id FROM wj054_mapping")):
                if old_digest in templates:
                    continue
                old = repo.get(revision)
                require(retire or set(old["parts"]) <= scopes, "retirement_needs_operator_handoff")
                if conn.execute("SELECT 1 FROM label_active WHERE revision=?", (revision,)).fetchone():
                    repo.reset(revision, actor, f"WJ {site.station} v{version} scope retired")
                conn.execute("DELETE FROM wj054_mapping WHERE digest=?", (old_digest,))
            for key, template in templates.items():
                existing = conn.execute("SELECT native_id FROM wj054_mapping WHERE digest=?", (key,)).fetchone()
                if existing:
                    require(all((repo.approved_selection(p, "75" if template["group"]=="70/75" else "85") or
                                 (None,))[0] == existing[0] for p in template["parts"]), "local_approval_changed")
                proof = conn.execute("""SELECT p.version,p.recipe_digest FROM wj054_proof p
                    INNER JOIN wj054_ack a USING(station,version,digest)
                    WHERE p.station=? AND p.version<=? AND p.digest=? AND p.context_digest=? ORDER BY p.version DESC LIMIT 1""",
                                     (site.station, version, key, proof_context(doc,template))).fetchone()
                require(proof and check_recipe(site,template,route(doc)[0])[1] == proof[1],
                        "local_print_and_rescan_required")
                if existing:
                    continue
                def check(t):
                    require(check_recipe(site,t,route(doc)[0])[1] == proof[1], "printer_or_recipe_changed")
                reason = f"WJ {site.station} approved v{version}: physical proof {key[:12]}"
                rev = repo.stage(template, actor, reason)
                repo.approve(rev, actor, reason, validate=check)
                conn.execute("INSERT INTO wj054_mapping VALUES(?,?)", (key,rev))
        if prior and prior["version"] == version:
            return "already_applied"
        conn.execute("INSERT INTO wj054_config(station,version,content,digest) VALUES(?,?,?,?)",
                     (site.station, version, canonical(doc).decode(), item["digest"]))
        return "applied"


def device_client(site):
    from field_agent.config import load_connection
    from field_agent.production_context import WJClient
    connection = load_connection(site.connection)
    require(connection.station_id == site.station, "wrong_station_token")
    return WJClient(connection)


def sync(site, actor, *, retire=False, client=None, **options):
    client = client or device_client(site)
    wire = client.get(CONFIG_URL)
    require(wire is not None, "central_unavailable")
    return apply_snapshot(site, wire, actor, retire=retire, **options)


def exchange_proof(client, body=None):
    from field_agent.transport import _json_response
    headers = {"Accept":"application/json","Authorization":client.authorization}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = Request(client.origin + PROOF_URL, data=None if body is None else canonical(body), headers=headers,
                      method="GET" if body is None else "POST")
    with client.opener.open(request, timeout=5) as response:
        wire = _json_response(response)
    require(wire.get("station_id") == client.station_id, "wrong_station")
    return wire


def candidates(site, exchange):
    wire = exchange()
    require(site.weigh and wire.get("station_id") == site.station and type(wire.get("version")) is int
            and isinstance(wire.get("labels"),list), "wrong_proof_response")
    from field_replacement.weigh.label_revisions import normalize
    printer, reader = wire.get("printer"), wire.get("reader")
    require(_safe_text(printer, 120, True) and isinstance(reader,str) and
            (not reader or PORT.fullmatch(reader)), "missing_test_route")
    out = {}
    for row in wire["labels"]:
        lab = row["document"]
        require(normalize(lab) == lab and lab["parts"] and COUNT_PART not in lab["parts"] and
                row["digest"] == digest(lab) and NONCE.fullmatch(row["challenge"])
                and isinstance(row.get("context_digest"),str) and HEX.fullmatch(row["context_digest"]) and
                row["digest"] not in out, "wrong_candidate")
        out[row["digest"]] = {**row, "route": (printer,reader)}
    return wire["version"], out


def sample_bytes(recipe, document, nonce):
    from field_replacement.weigh import label_revisions as lab
    require(NONCE.fullmatch(nonce), "wrong_challenge")
    _part, baseline, width, height = lab._ingredients(recipe, document, sample=True)
    elements = lab._elements(lab._fields(document), {**lab.SAMPLE, "barcode":"TEST:"+nonce}, width, height)
    cell, = lab._render_cells(baseline, elements, height, count=1)
    return baseline["preamble"].encode("ascii") + cell + baseline["epilogue"].encode("ascii")


def confirmed_sample(site, row, port):
    """One non-production label; USB scanner bytes must contain this exact server challenge."""
    from field_agent.weigh.hardware_io import make_printer_transport
    from field_agent.weigh.scanner_io import detect_scanner_ports, detect_wireless_ports, FrameDecoder
    import serial
    from serial.tools import list_ports
    require(os.name == "nt" and PORT.fullmatch(port), "windows_scanner_required")
    recipe, fingerprint, printer = _verify_recipe(site, row["document"], row["route"][0])
    seen = list(list_ports.comports())
    allowed = {device.device.upper() for device in detect_scanner_ports(seen) + detect_wireless_ports(seen)}
    require(port in allowed, "documented_usb_scanner_required")
    expected = "TEST:" + row["challenge"]
    expected_reader = row["route"][1]
    require(not expected_reader or expected_reader == port, "wrong_reader")
    payload = sample_bytes(recipe, row["document"], row["challenge"])
    # Opening the verified scanner first avoids printing when no reader can confirm it.
    with serial.Serial(port=port, baudrate=9600, bytesize=8, parity="N", stopbits=1, timeout=.15) as reader:
        make_printer_transport(printer, preflight_timeout=2)(payload)
        print("시험 라벨 1장을 지정한 리더에 읽히세요. / 请用指定读头扫描刚试印的一张标签。", flush=True)
        decoder = FrameDecoder()
        end = monotonic() + 45
        while monotonic() < end:
            chunk = reader.read(256)
            frames = decoder.feed(chunk) if chunk else decoder.expire()
            if any(f["type"] == "scan" and f["barcode"] == expected for f in frames):
                return fingerprint, sha256(payload).hexdigest(), expected
    raise ValueError("matching_physical_scan_not_observed")


def attest(site, version, signature, port, actor, exchange, *, safe=idle, print_scan=confirmed_sample):
    require(site.weigh and type(version) is int and PORT.fullmatch(port), "invalid_proof_site")
    draft, entries = candidates(site, exchange)
    require(draft == version and signature in entries, "changed_draft_or_digest")
    row = entries[signature]
    expected = "TEST:" + row["challenge"]
    with safe(site), transaction(site) as (conn,_):
        require(not row["route"][1] or row["route"][1] == port, "wrong_reader")
        evidence = conn.execute("""SELECT challenge,recipe_digest FROM wj054_proof
            WHERE station=? AND version=? AND digest=?""", (site.station,version,signature)).fetchone()
        if evidence is None:
            fp, output_sha, scan = print_scan(site, row, port)
            require(scan == expected and HEX.fullmatch(fp) and HEX.fullmatch(output_sha), "physical_match_required")
            conn.execute("""INSERT INTO wj054_proof(station,version,digest,challenge,recipe_digest,port,actor,context_digest,payload_sha256)
                VALUES(?,?,?,?,?,?,?,?,?)""", (site.station,version,signature,row["challenge"],fp,port,actor,
                                                row["context_digest"],output_sha))
        else:
            require(evidence[0] == row["challenge"], "different_draft_challenge")
    # A network failure leaves durable measured evidence for retry, without printing twice.
    nonce = row["challenge"]
    ack = exchange({"version":version,"digest":signature,"test_print_ref":"P054-"+nonce,
                    "rescan_ref":"R054-"+nonce,"scan":expected})
    require(ack.get("recorded") is True and ack.get("version")==version and ack.get("digest")==signature and
            ack.get("station_id")==site.station, "proof_not_acknowledged")
    with transaction(site) as (conn,_):
        conn.execute("INSERT OR IGNORE INTO wj054_ack(station,version,digest) VALUES(?,?,?)",
                     (site.station,version,signature))
    return "physical_proof_acknowledged"


def _admin(site):
    require(os.name == "nt", "windows_field_action")
    import ctypes
    from ctypes import wintypes
    session = wintypes.DWORD()
    require(ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)) and session.value and
            session.value == ctypes.windll.kernel32.WTSGetActiveConsoleSessionId(), "interactive_owner_required")
    require(ctypes.windll.shell32.IsUserAnAdmin(), "elevated_owner_required")
    size = wintypes.DWORD(256)
    result = ctypes.create_unicode_buffer(size.value)
    require(ctypes.windll.advapi32.GetUserNameW(result, ctypes.byref(size)), "owner_identity_required")
    return result.value


def main(argv=None):
    args = argparse.ArgumentParser(description="WJ 승인 설정 / WJ 已批准配置")
    args.add_argument("--station", choices=("imm10","imm11"), required=True)
    args.add_argument("--action", choices=("status","sync","candidates","test-print-scan","label-work"), required=True)
    args.add_argument("--retire-labels", action="store_true",
                      help="Confirm that removed label scopes were handed back locally, with issuing stopped")
    args.add_argument("--version", type=int)
    args.add_argument("--digest")
    args.add_argument("--reader")
    a = args.parse_args(argv)
    site = site_for(a.station)
    try:
        if a.action == "status":
            value = read_active(a.station)
            result = {"station":a.station,"version":value["version"] if value else None}
        elif a.action == "label-work":
            # Field review and count-only flows never call this explicit production entry.
            require(os.name == "nt" and site.weigh, "commissioned_windows_imm11_only")
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from managed_labels054 import run
            run(site)
            return 0
        else:
            actor = _admin(site)
            client = device_client(site)
            if a.action == "sync":
                result = {"station":a.station,"result":sync(site, actor, retire=a.retire_labels, client=client)}
            else:
                require(site.weigh, "imm11_label_station_only")
                def exchange(body=None):
                    return exchange_proof(client,body)
                if a.action == "candidates":
                    version, rows = candidates(site, exchange)
                    result = {"version":version, "labels":[{"digest":h,"group":r["document"]["group"],
                              "parts":r["document"]["parts"]} for h,r in rows.items()]}
                else:
                    require(a.version and isinstance(a.digest,str) and HEX.fullmatch(a.digest) and
                            isinstance(a.reader,str) and PORT.fullmatch(a.reader), "supply_draft_digest_and_reader")
                    result = attest(site,a.version,a.digest,a.reader,actor,exchange)
        print(json.dumps(result,ensure_ascii=True))
        return 0
    except Exception as exc:
        # Field output must never contain credentials, printer paths or decoded product scans.
        reason = str(exc)
        print("HOLD " + (reason if re.fullmatch(r"[a-z][a-z_]{1,70}", reason) else type(exc).__name__))
        return 2


if __name__ == "__main__":
    sys.exit(main())
