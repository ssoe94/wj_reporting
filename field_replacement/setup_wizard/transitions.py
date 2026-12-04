"""Guard the installed Windows handoff tools with the approved field checks."""

import base64
import csv
import ctypes
from contextlib import closing
from datetime import date
from hashlib import file_digest
import json
import os
from pathlib import Path
from uuid import uuid4
import re
import sqlite3
import stat
import subprocess

from field_agent.weigh.issuer_policy import transfer_floor


BUNDLE = Path(__file__).resolve().parents[2]
BARCODE = {
    "replacement-deploy.ps1": "3e541bf663c1725989a3a9f8440261d42eb23ec0a28e4fbc2e3e3f16f8babff7",
    "verify-imm10.ps1": "6b1670a123aff806e86b2d1767e57c4bf6802c43b9d6ab136b5a4c45450125c0",
    "activate-imm10.ps1": "de27d330b58a80320c318afc6158c152bef546147f98f0229473a402a35b69d8",
    "rollback-imm10.ps1": "7844979bb2ca8a4e6efd35cb8d69a591bdd2ea519876fee3c008f96a3d184e53",
    "verify-barcode.ps1": "c18e427ebb3260d2d7343ad1a6f4e876d160202b20af0e27d1f13a054ec078a4",
    "activate-barcode.ps1": "9c4f77b5fc2461d333c5236862e78880dcdb465a384e6044d87bf9e3ed92c468",
    "deactivate-barcode.ps1": "4507056a38c86e6fa8bd0cc65c020f828e81b1da457da6899c8463684cc4b410",
}
WEIGH = {
    "replacement-deploy.ps1": "3b17fe8e96b6dd8f801614cb6bacf5ce70f6aba93117648b4c33f383337c5ba9",
    "messages-imm11.psd1": "a08314079798f91771c3e1db48b01ae11bf8115f12133db734229a59251b5ee4",
    "verify-imm11.ps1": "285935e133b0379ec805bcf96a9774bce4bc7b924fc25468cb8c7fe325cf0b3a",
    "activate-imm11.ps1": "c7c015d1eb4a34d7139495a763bc8abc2bf2d68b82b1fe25a716900fe495f60a",
    "deactivate-imm11.ps1": "8b391276d7840ef7f08e8c9e9127e817d9ba5ebb639d9b8e5b3d2cc620587134",
    "carry-serial-imm11.ps1": "6bb8f8d1fb0b9e5afe2330a7f7f06c75f4123caeb7e883127cd31a95c02d964a",
}
STATION = {
    "verify.ps1": "5c10073b54a57a9745cc60c08876413621e3d174482e2976f9f4a6c50f99f05f",
}
JIG = {
    "jig-deploy.ps1": "7901a12a09961e76b237ab13c2e8c3f45d409a549efda82f301f6b7aa17a25d4",
    "jig-deploy.py": "3f67e66a079ab8679fe81019173042556a56115fe2354d5a539b3eaa6cad9ad0",
}
PLAN = {
    "imm11-issuer-plan-046.json": "2dc8e03f08ab48fe10dd1b3d3d5e083d79602ca917007185b80a066ef3854154",
    "imm11-issuer-precheck-046.py": "a96efa606038d057f43a4d9205c304690215781b6d18c6c6d8764aaf7cace44b",
}
SCRIPT_HASHES = {
    "imm10": BARCODE,
    "imm11": WEIGH,
    "barcode": BARCODE,
    "station040": {**STATION, "station-deploy.ps1": "4139d2f2230f988b463819757407750f5c9d31791bf9dd8e63a51b9a6eb97a47"},
    "station041": {**STATION, "station-deploy.ps1": "ad67d3f706cc7c1203cdd7bffd89e3b0c810967881509fb0b379fc8d71a51489"},
    "jig043": JIG,
}
PROFILES = {
    "imm10": ("imm10", "station040", "0.3.4", "0.4.0", {"barcode", "companion", "vision"}),
    "imm11": ("imm11", "station041", "0.3.2b", "0.4.1", {"weigh", "companion", "vision"}),
    "55": ("barcode", "station041", "0.3.4", "0.4.1", {"barcode", "companion", "vision"}),
}
# Digest of the approved archive and of the manifest inside it.
NATIVE_RELEASES = {
    "0.3.4": ("990b8139f9a17c0e96f978de70e9e2d1bde763016163f574602937110595c43a",
              "22e7acce3316c642edd7763d72a4d3065d9a2ce86dc9734177fa4312c5aa5c14"),
    "0.3.2b": ("8a5546b1dec4bde48348d2f9fb46de755fc3a5c13c6d69f76c7bfbf73c669259",
               "78f560b7778bc6abc0799f9ea162c57b97d5b0319197edac83f0aa653acfe641"),
}
SHELL_RELEASES = {
    "imm10": {
        "shell": "08952f341f53b99f07dfaa52baec64d653bfbc907c652327c68110fab6e065b1",
        "barcode": "680e696331e0d7f89213e56e2602e94bf1a3e74ea92706448feeb18ad5883600",
        "companion": "680e696331e0d7f89213e56e2602e94bf1a3e74ea92706448feeb18ad5883600",
        "vision": "19b1a3ad57822c78539f4dca2cd9630b1aaa923550d16d2cac3a502b73dfa9e3",
    },
    "imm11": {
        "shell": "35df640f8357f7c45a8d29a81325745ccc359d5480893d86752c9e5db33e1f7e",
        "companion": "35df640f8357f7c45a8d29a81325745ccc359d5480893d86752c9e5db33e1f7e",
        "vision": "7ec855d138774faeee0437f6130692028e5272be39d4139d31c49f9c080e3933",
        "weigh": NATIVE_RELEASES["0.3.2b"][1],
    },
    "55": {
        "shell": "636ef541ccee6556ea69900d3a330cb995ee5a6dd28466d74f924a4e3c7c219e",
        "barcode": "b9047fa5c13a53fcf074a401930e4d5ed46a329ef8b4a62b25489b9248447258",
        "companion": "b9047fa5c13a53fcf074a401930e4d5ed46a329ef8b4a62b25489b9248447258",
        "vision": "3c1d48f3235bfbf752eeb5d9644981a31f050d3aa0c5f177b3f418ed00fec470",
    },
}
LEGACY_NAMES = {
    "imm10": {"barcodemanager.exe"},
    "55": {"barcodemanager.exe"},
    "imm11": {"weight label station.exe", "weightlabelstation.exe", "weight_label_station.exe"},
}
DEVICES = {
    "imm10": ("scanner", "camera"),
    "imm11": ("scanner", "scale", "printer", "camera"),
    "55": ("scanner", "camera"),
    "jig": ("camera", "signal"),
}
INVENTORY = r"""
$running = @(Get-CimInstance Win32_Process -Filter (
  "Name='BarcodeManager.exe' OR Name='Weight Label Station.exe' OR Name='WeightLabelStation.exe' " +
  "OR Name='Weight_Label_Station.exe' OR Name='python.exe' OR Name='pythonw.exe'") -OperationTimeoutSec 6 |
  Select-Object Name,ExecutablePath,CommandLine)
$com = @([IO.Ports.SerialPort]::GetPortNames())
$printers = @(Get-CimInstance Win32_Printer -OperationTimeoutSec 6 -ErrorAction SilentlyContinue |
  Select-Object -ExpandProperty Name)
$imaging = @(Get-CimInstance Win32_PnPEntity -Filter "PNPClass='Camera' OR PNPClass='Image'" -OperationTimeoutSec 6 -ErrorAction SilentlyContinue |
  Where-Object { $_.Present -and $_.ConfigManagerErrorCode -eq 0 } | Select-Object -ExpandProperty Name)
@{running=$running; com=$com; printers=$printers; imaging=$imaging} | ConvertTo-Json -Depth 4
"""
STATION_ID = re.compile(r"[a-zA-Z0-9_-]{1,64}")


class TransitionBlocked(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _check(condition, code):
    if not condition:
        raise TransitionBlocked(code)


def _regular(path, code):
    target = Path(path)
    _check(target.is_absolute() and ".." not in target.parts, code)
    try:
        for item in (target, *target.parents):
            details = item.lstat()
            _check(not stat.S_ISLNK(details.st_mode)
                   and not (getattr(details, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT), code)
        _check(stat.S_ISREG(target.lstat().st_mode), code)
    except OSError:
        raise TransitionBlocked(code) from None
    return target


def _digest(path, code):
    with _regular(path, code).open("rb") as value:
        return file_digest(value, "sha256").hexdigest()


def _read_json(path, code):
    with _regular(path, code).open("rb") as source:
        payload = source.read(256 * 1024 + 1)
    _check(len(payload) <= 256 * 1024, code)
    value = json.loads(payload.decode("utf-8-sig"))
    _check(isinstance(value, dict), code)
    return value


def _quote(text):
    return "'" + str(text).replace("'", "''") + "'"


def _run(command, code):
    env = {key: val for key, val in os.environ.items()
           if key.upper() not in {"PYTHONHOME", "PYTHONPATH"}}
    try:
        result = subprocess.run(command, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace", timeout=90,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        raise TransitionBlocked(code) from None
    _check(result.returncode == 0, code)
    return result.stdout


def _capture(command, code):
    output = _run(command, code)
    # Native self-tests write a few progress lines before the final JSON.
    decoder = json.JSONDecoder()
    for match in re.finditer(r"(?m)^\s*\{", output):
        candidate = output[match.end() - 1:]
        try:
            payload, end = decoder.raw_decode(candidate)
        except ValueError:
            continue
        if isinstance(payload, dict) and not candidate[end:].strip():
            return payload
    raise TransitionBlocked(code)


def _powershell(statement, code):
    _check(os.name == "nt", code)
    system = ctypes.create_unicode_buffer(512)
    _check(0 < ctypes.windll.kernel32.GetSystemDirectoryW(system, len(system)) < len(system), code)
    exe = Path(system.value) / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    script = "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); " + statement
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return _capture([str(exe), "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded], code)


def _protected_root(path, code):
    # Match the install tools' protected admin-owned code boundary.
    statement = r"""
$ownerSid = [Security.Principal.SecurityIdentifier]
$acl = Get-Acl -LiteralPath ROOT_PATH
$writers = @('S-1-5-32-544','S-1-5-18')
$write = [Security.AccessControl.FileSystemRights]'Write,Delete,DeleteSubdirectoriesAndFiles,ChangePermissions,TakeOwnership'
$unsafe = @($acl.GetAccessRules($true,$true,$ownerSid) | Where-Object {
    $_.AccessControlType -eq 'Allow' -and $_.IdentityReference.Value -notin $writers -and
    ($_.FileSystemRights -band $write)
})
@{protected=($acl.AreAccessRulesProtected -and $acl.GetOwner($ownerSid).Value -in $writers -and $unsafe.Count -eq 0)} | ConvertTo-Json
"""
    result = _powershell(statement.replace("ROOT_PATH", _quote(path)), code)
    _check(result.get("protected") is True, code)


def _status(code, level="green", detail=None):
    result = {"code": code, "level": level}
    if detail:
        result["detail"] = detail
    return result


def _path_key(path):
    return str(path).replace("/", "\\").casefold().rstrip("\\")


class WindowsTransition:
    def __init__(self, profile):
        self.profile = profile
        self.name = profile["profile"]
        self.cfg = profile["transition"]
        self.station_id = profile["station_id"]
        _check(bool(STATION_ID.fullmatch(self.station_id)), "native_payload")
        self.root = Path(self.cfg["native_root"])
        self.data = self.root / "data"
        _check(self.root.is_absolute(), "native_payload")
        self.active_file = self.root / "activation.json"
        if self.name != "jig":
            self.group, self.shell, self.version, self.shell_version, self.roles = PROFILES[self.name]
            self.station = Path(self.cfg["station_root"])
            self.legacy = Path(self.cfg["legacy_root"])
            _check(self.station.is_absolute() and self.legacy.is_absolute(), "native_payload")
            self.native_options = {}
            if self.name == "55":
                self.native_options = {"StationId": self.station_id, "InstallRoot": self.root}

    def _asset(self, directory, name, expected, code):
        path = BUNDLE / directory / name
        _check(_digest(path, code) == expected, code)
        return path

    def _run_ps(self, group, name, code, **arguments):
        hashes = SCRIPT_HASHES[group]
        directory = Path("scripts") / group
        dependencies = {"replacement-deploy.ps1", "station-deploy.ps1", "messages-imm11.psd1", "jig-deploy.py"}
        for dependency in sorted(dependencies & hashes.keys()):
            self._asset(directory, dependency, hashes[dependency], code)
        script = self._asset(directory, name, hashes[name], code)
        syntax = [f"& {_quote(script)}"]
        for key, value in arguments.items():
            if value is not False:
                syntax.append(f"-{key}")
                if value is not True:
                    syntax.append(_quote(value))
        return _powershell(" ".join(syntax), code)

    def _native(self, action, code, **options):
        return self._run_ps(self.group, f"{action}-{self.group}.ps1", code, **self.native_options, **options)

    def _verify_native(self):
        code = "native_payload"
        _protected_root(self.root, code)
        package, manifest = NATIVE_RELEASES[self.version]
        install = _read_json(self.root / ".wj-field-replacement.json", code)
        _check(install.get("packageSha256") == package and _digest(self.root / "SHA256SUMS", code) == manifest,
               code)
        settings = _read_json(self.root / "replacement.json", code)
        # 55 deliberately runs against the normalized working copy created by 046.
        expected = self._handoff() / "working" if self.name == "55" else self.legacy
        _check(settings.get("station_id") == self.station_id
               and _path_key(settings.get("legacy_root", "")) == _path_key(expected), code)
        result = self._native("verify", code, SelfTest=True)
        _check(result.get("action") == "verify" and result.get("version") == self.version
               and result.get("stationId") == self.station_id
               and _path_key(result.get("installRoot", "")) == _path_key(self.root)
               and result.get("shortcutMatches") is True
               and type(result.get("activated")) is bool, code)
        if self.name != "imm11":
            _check(result.get("visionShortcutMatches") is True
                   and result.get("visionWorkbenchShortcutMatches") is True, code)
        return result

    def _verify_shell(self):
        code = "shell_payload"
        mapping = self._verified_shell_map()
        result = self._run_ps(self.shell, "verify.ps1", code, InstallRoot=self.station, SelfTest=True)
        _check(result.get("action") == "verify" and result.get("shell_version") == self.shell_version
               and result.get("launch_enabled") is True and set(result.get("roles", ())) == self.roles, code)
        if self.shell == "station041":
            browser = result.get("browser") or {}
            version = str(browser.get("version", "")).split(".")[0]
            _check(browser.get("path") and version.isdigit() and int(version) >= 109, code)
        native_role = "weigh" if self.name == "imm11" else "barcode"
        entry = mapping.get(native_role, {})
        _check(_path_key(entry.get("data", "")) == _path_key(self.data), code)
        if self.name != "imm11":
            _check(_path_key(mapping.get("companion", {}).get("data", "")) == _path_key(self.data / "vision"),
                   code)
        return result

    def _verified_shell_map(self):
        code = "shell_payload"
        _protected_root(self.station, code)
        mapping = _read_json(self.station / "module-map.json", code)
        _check(set(mapping) == self.roles, code)
        releases = self.station / "releases"
        components = {role: Path(entry["root"]) for role, entry in mapping.items()}
        components["shell"] = releases / "shell" / self.shell_version
        for role, directory in components.items():
            _check(_path_key(directory).startswith(_path_key(releases) + "\\"), code)
            _check(_digest(directory / "SHA256SUMS", code) == SHELL_RELEASES[self.name][role], code)
        return mapping

    def _verify_jig(self):
        code = "native_payload"
        state = _read_json(self.root / "jig-install.json", code)
        layout = state.get("layout", {})
        python = Path(self.cfg["python_exe"])
        _check(_path_key(layout.get("python", "")) == _path_key(python)
               and _path_key(layout.get("data", "")) == _path_key(self.cfg["data_root"]), code)
        result = self._run_ps("jig043", "jig-deploy.ps1", code,
                              Action="Verify", InstallRoot=self.root, PythonExe=python)
        _check(result.get("Action") == "Verify" and result.get("Version") == "0.4.3"
               and result.get("Enabled") is True and result.get("Started") is False, code)
        return result

    def _inventory(self):
        return _powershell(INVENTORY, "replacement_stopped")

    def _idle(self, inventory, *, replacement=True):
        running = inventory.get("running")
        _check(isinstance(running, list), "replacement_stopped")
        _check(not any(row.get("Name", "").casefold() in LEGACY_NAMES[self.name] for row in running),
               "legacy_stopped")
        if replacement:
            roots = [self.root, self.station, self.root.parent / f"FieldPilot-{self.name}"]
            needles = tuple(_path_key(path) + "\\" for path in roots)
            _check(not any(any(needle in _path_key(row.get(key, ""))
                               for needle in needles for key in ("ExecutablePath", "CommandLine"))
                           for row in running), "replacement_stopped")

    def _devices(self, inventory):
        specs = self.cfg.get("devices", {})
        for device in DEVICES[self.name]:
            expected = specs.get(device)
            pool = inventory.get({"camera": "imaging", "printer": "printers"}.get(device, "com"), [])
            present = {name.casefold() for name in pool or []}
            values = [expected] if isinstance(expected, str) else expected
            if not values:
                yield _status("device_" + device, "amber")
            else:
                _check(isinstance(values, list) and all(isinstance(value, str) for value in values),
                       "device_" + device)
                connected = all(value.casefold() in present for value in values)
                yield _status("device_" + device, "green" if connected else "red")

    def _python_command(self, code, args):
        python = _regular(self.root / "python" / "python.exe", code)
        return [str(python), "-I", "-B", *map(str, args)]

    def _python(self, code, *args):
        return _capture(self._python_command(code, args), code)

    def _barcode_handoff(self):
        code = "rollback_review"
        command = self._python_command(code, ("-m", "field_replacement.barcode", "--data-dir", self.data,
                                              "--check-handoff"))
        _check("BARCODE HANDOFF OK" in _run(command, code).splitlines(), code)

    def _issuer(self, code, mode, *, imported=False):
        plan, script = (self._asset("private", name, expected, code) for name, expected in PLAN.items())
        options = ["--source-only"] if mode == "source" else ["--issuer-policy", self._official_policy()]
        if imported:
            options += ["--imported-dir", self.data]
        result = self._python(code, script, "--plan", plan, "--legacy-root", self.legacy, *options)
        _check(len(result.get("active_label_parts", ())) == 1, code)
        return result

    def _official_policy(self):
        return _regular(self.cfg.get("issuer_policy", r"C:\WJ\Transfer-imm11-042\issuer-policy-imm11.json"),
                        "issuer_policy")

    def _current_parts(self):
        raw = self.profile.get("current_parts")
        _check(isinstance(raw, list) and bool(raw), "current_plan")
        parts = [row.get("part_no") if isinstance(row, dict) else row for row in raw]
        _check(all(isinstance(part, str) and part for part in parts), "current_plan")
        return set(parts)

    def _approved_parts_55(self):
        approved = self.cfg.get("approved_parts")
        _check(isinstance(approved, list) and bool(approved)
               and all(isinstance(part, str) and part for part in approved), "current_plan")
        return set(approved)

    def _require_plan_55(self):
        _check(self._approved_parts_55() == self._current_parts(), "current_plan")

    def _issuer_config(self, *, prepare=False):
        source = self._issuer("issuer_source", "source")
        authorized = self._issuer("issuer_policy", "policy")
        part = set(source["active_label_parts"])
        _check(part == set(authorized["active_label_parts"]), "issuer_policy")
        if "current_parts" in self.profile or prepare:
            _check(self._current_parts() == part, "current_plan")
        config = self.data / "weigh.json"
        cutover = self.data / "weigh-cutover.json"
        if not config.exists() and not cutover.exists():
            if not prepare:
                return False
            policy = self._official_policy()
            setup = self._python("issuer_import", "-m", "field_replacement.weigh", "prepare-config",
                                 "--legacy-root", self.legacy, "--issuer-policy", policy, "--output", config)
            _check(setup.get("config_prepared") is True and setup.get("products") == 1
                   and setup.get("production_devices_opened") is False, "issuer_import")
            imported = self._python("issuer_import", "-m", "field_replacement.weigh", "import-floor",
                                    "--data-dir", self.data, "--legacy-root", self.legacy, "--issuer-policy", policy)
            _check(imported.get("cutover_ready") is True, "issuer_import")
        _check(config.is_file() and cutover.is_file(), "issuer_import")
        result = self._issuer("issuer_import", "policy", imported=True)
        _check(result.get("import_verified") is True, "issuer_import")
        for row in result["parts"]:
            if row.get("confirm_transfer_required_for_today"):
                self._verify_transfer(row)
        self._carry_preview()
        return True

    def _verify_transfer(self, row):
        code = "issuer_transfer"
        db = _regular(self.data / "field-events.sqlite3", code)
        try:
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
                assignments = conn.execute("SELECT assignment_id FROM weigh_issuer_grants WHERE part_no=?",
                                           (row["part_no"],)).fetchall()
                _check(len(assignments) == 1, code)
                recorded, _ = transfer_floor(conn, assignments[0][0], date.fromisoformat(row["print_date"]))
                _check(recorded is not None and recorded >= row["old_floor_datecode"], code)
        except sqlite3.Error:
            raise TransitionBlocked(code) from None

    def _carry_preview(self, *, rollback=False):
        code = "rollback_review" if rollback else "issuer_import"
        if rollback and (self.data / "weigh-carry-receipt.json").is_file():
            receipt = self._python(code, "-m", "field_replacement.weigh", "carry-forward",
                                   "--data-dir", self.data,
                                   "--legacy-print-db", self.legacy / "production" / "production.sqlite3",
                                   "--backup-dir", self.root.parent / "FieldReplacement-backups-imm11", "--verify")
            _check(receipt.get("verified") is True and receipt.get("legacy_may_resume") is True, code)
            return
        result = self._native("carry-serial", code)
        _check(result.get("original_unchanged") is True and result.get("carry_pending") is False
               and result.get("reread_reconciliation_required") is False, code)
        if rollback:
            _check(result.get("serial_keys_to_raise") == 0, code)

    def _handoff(self):
        return Path(self.cfg.get("handoff_root", r"C:\WJ\Barcode55Handoff-041"))

    def _fresh_55(self):
        code = "handoff_snapshot"
        sources = (self.legacy / "config.json", self.legacy / "data" / "barcodes.db")
        optional = tuple(sources[1].with_name(sources[1].name + ext) for ext in ("-wal", "-shm", "-journal"))
        with _regular(self._handoff() / "origin-at-close.csv", code).open(encoding="utf-8-sig", newline="") as src:
            _check(os.fstat(src.fileno()).st_size < 16384, code)
            rows = list(csv.DictReader(src))
        current = {}
        for path in (*sources, *(path for path in optional if os.path.lexists(path))):
            state = _regular(path, code).stat()
            ticks = state.st_mtime_ns // 100 + 621355968000000000
            current[_path_key(path)] = (path.name, str(state.st_size), str(ticks), _digest(path, code))
        _check(len(current) == len(rows), code)
        for row in rows:
            values = (row["Name"], row["Bytes"], row["ModifiedUtcTicks"], row["SHA256"].lower())
            _check(current.pop(_path_key(row["Source"]), None) == values, code)

    def _barcode_baseline(self, backup):
        code = "rollback_review"
        path = Path(backup)
        _check(_path_key(path.parent) == _path_key(self.root.parent / "FieldReplacement-backups-55Assembly"), code)
        proof = _read_json(path / "sha256.json", code)
        db = self._handoff() / "working" / "data" / "barcodes.db"
        _check(not any(sidecar.exists() for sidecar in (db.with_name(db.name + ext)
                                                        for ext in ("-wal", "-journal"))), code)
        _check(_digest(path / db.name, code) == proof.get(db.name) == _digest(db, code), code)

    def inspect(self):
        reports = []
        operations = [("native_payload", self._verify_jig if self.name == "jig" else self._verify_native)]
        if self.name != "jig":
            operations.append(("shell_payload", self._verify_shell))
        native = None
        for code, operation in operations:
            try:
                result = operation()
                if code == "native_payload":
                    native = result
                detail = result.get({"native_payload": "version", "shell_payload": "shell_version"}[code])
                reports.append(_status(code, detail=detail or result.get("Version")))
            except (TransitionBlocked, OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
                reports.append(_status(code, "red"))
        try:
            inventory = self._inventory()
            reports.extend(self._devices(inventory))
            if self.name != "jig":
                self._idle(inventory, replacement=False)
                reports.append(_status("legacy_stopped"))
                if native and native.get("activated") is False:
                    self._idle(inventory)
                    reports.append(_status("replacement_stopped"))
        except TransitionBlocked as exc:
            return reports + [_status(exc.code, "red")]
        if self.name == "jig":
            return reports + [_status("jig_trial_pending", "red")]
        if not native or native.get("activated"):
            return reports
        try:
            if self.name == "imm11":
                imported = self._issuer_config()
                reports.extend([_status("issuer_source"), _status("issuer_policy"),
                                _status("issuer_import", "green" if imported else "amber")])
            if self.name == "55":
                self._fresh_55()
                reports.append(_status("handoff_snapshot"))
                self._approved_parts_55()
                if "current_parts" in self.profile:
                    self._require_plan_55()
            if self.name in {"imm11", "55"}:
                reports.append(_status("current_plan", "green" if "current_parts" in self.profile else "amber"))
        except TransitionBlocked as exc:
            reports.append(_status(exc.code, "red"))
        except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
            reports.append(_status("issuer_source" if self.name == "imm11" else "handoff_snapshot", "red"))
        return reports

    def activate(self):
        _check(self.name != "jig", "jig_trial_pending")
        native = self._verify_native()
        _check(native.get("activated") is False, "native_payload")
        self._verify_shell()
        inventory = self._inventory()
        self._idle(inventory)
        for row in self._devices(inventory):
            _check(row["level"] != "red", row["code"])
        if self.name == "imm11":
            self._issuer_config(prepare=True)
        if self.name == "55":
            self._require_plan_55()
            self._fresh_55()
        self._idle(self._inventory())
        if self.name == "55":
            self._fresh_55()
        status = self._native("activate", "activation_failed")
        _check(status.get("action") == "activate" and status.get("activated") is True
               and status.get("started") is False, "activation_failed")
        if self.name == "55":
            try:
                # The native tool rechecks process ownership and takes its backup.
                # Check the original once more before this activation can be used.
                self._fresh_55()
                backup = status["barcodeBackup"]
                self._barcode_baseline(backup)
                database = self.root / ".wizard-barcode-backup"
                pending = database.with_suffix("." + uuid4().hex)
                try:
                    with pending.open("x", encoding="utf-8") as stream:
                        json.dump({"backup": backup, "activation":
                                   _read_json(self.active_file, "rollback_review")["activation_id"]}, stream)
                    pending.replace(database)
                finally:
                    pending.unlink(missing_ok=True)
            except (TransitionBlocked, OSError, ValueError, TypeError, KeyError):
                self._native("deactivate", "rollback_review", RequestStop=True)
                raise TransitionBlocked("handoff_snapshot") from None

    def rollback(self):
        _check(self.name != "jig", "jig_trial_pending")
        native = self._verify_native()
        self._idle(self._inventory(), replacement=False)
        if self.name == "imm10":
            self._idle(self._inventory())
            self._barcode_handoff()
            result = self._native("rollback", "rollback_review", RequestStop=True)
            _check(result.get("action") == "rollback" and result.get("legacyReady") is True,
                   "rollback_review")
            return
        saved = None
        if self.name == "55":
            code = "rollback_review"
            try:
                saved = _read_json(self.root / ".wizard-barcode-backup", code)
                if native["activated"]:
                    _check(saved.get("activation") == _read_json(self.active_file, code).get("activation_id"), code)
            except (TransitionBlocked, OSError, ValueError, TypeError, KeyError):
                saved = None
        stopped = self._native("deactivate", "rollback_review", RequestStop=True)
        _check(stopped.get("activated") is False and stopped.get("stopped") is True, "rollback_review")
        self._idle(self._inventory())
        if self.name == "imm11":
            self._carry_preview(rollback=True)
        else:
            _check(saved is not None, "rollback_review")
            try:
                self._fresh_55()
            except TransitionBlocked:
                raise TransitionBlocked("rollback_review") from None
            self._barcode_baseline(saved["backup"])


def check_launch(profile: dict, role: str) -> Path:
    """Only return a locally attested path for the operator-session launcher."""
    code = "launch_unavailable"
    try:
        adapter = WindowsTransition(profile)
        _check(adapter.name != "jig" and role in {"new", "legacy"}, code)
        adapter._idle(adapter._inventory())
        if role == "new":
            _check(adapter._verify_native().get("activated") is True, code)
            adapter._verify_shell()
            path = _regular(adapter.station / "start-station.cmd", code)
            command = (rf'"%~dp0releases\shell\{adapter.shell_version}\python\python.exe"'
                       ' -I -B -m field_replacement.station serve --data-dir "%~dp0station-data"'
                       ' --module-map "%~dp0module-map.json"')
            _check(path.stat().st_size <= 512
                   and path.read_text(encoding="ascii").splitlines() == ["@echo off", command], code)
            return path
        _check(not os.path.lexists(adapter.active_file), code)
        path = _regular(adapter.cfg["legacy_executable"], code)
        expected = adapter.cfg["legacy_executable_sha256"]
        _check(_path_key(path).startswith(_path_key(adapter.legacy) + "\\")
               and path.name.casefold() in LEGACY_NAMES[adapter.name]
               and _digest(path, code) == expected, code)
        if adapter.name == "imm11":
            adapter._carry_preview(rollback=True)
        if adapter.name == "55":
            saved = _read_json(adapter.root / ".wizard-barcode-backup", "rollback_review")
            adapter._fresh_55()
            adapter._barcode_baseline(saved["backup"])
        return path
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
        raise TransitionBlocked(code) from None


def inspect_transition(profile: dict) -> list[dict]:
    try:
        return WindowsTransition(profile).inspect()
    except TransitionBlocked as exc:
        return [_status(exc.code, "red")]
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
        return [_status("native_payload", "red")]


def inspect_active(profile: dict) -> bool:
    try:
        adapter = WindowsTransition(profile)
        if adapter.name == "jig":
            return False
        state = _read_json(adapter.active_file, "native_payload")
        return state.get("station_id") == adapter.station_id and bool(state.get("activation_id"))
    except (TransitionBlocked, OSError, ValueError, TypeError, KeyError, AttributeError):
        return False


def run_transition(profile: dict, operation: str) -> None:
    try:
        transition = WindowsTransition(profile)
        if operation == "activate":
            transition.activate()
        elif operation == "rollback":
            transition.rollback()
        else:
            raise TransitionBlocked("invalid_action")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
        raise TransitionBlocked("activation_failed" if operation == "activate" else "rollback_review") from None
