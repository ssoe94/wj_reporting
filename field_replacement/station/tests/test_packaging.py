"""Synthetic archive fixtures for the local station delivery tools."""

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from field_replacement import station_packaging as release


def make_component(path, entries):
    with ZipFile(path, "w") as bundle:
        for name, data in entries.items():
            bundle.writestr(name, data)
        bundle.writestr("SHA256SUMS", "".join(
            f"{sha256(data).hexdigest()}  {name}\n" for name, data in entries.items()
        ))


class StationPackagingTests(TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.root = Path(temp)
        self.base = self.root / "0.3.4/field-035" / release.OLD_VISION
        self.imm11 = self.root / "0.3.2b" / release.OLD_WEIGH
        for path in (self.base, self.imm11):
            path.parent.mkdir(parents=True)
        self.site = release.SITE
        self.shell_name = f"{self.site}/field_replacement/station/__main__.py"
        self.vision_name = f"{self.site}/field_replacement/vision_universal/field_launcher.py"
        self.transport_name = f"{self.site}/field_agent/production_context.py"
        self.barcode_name = f"{self.site}/field_replacement/barcode/__main__.py"
        self.barcode_app = f"{self.site}/field_replacement/barcode/app.py"
        self.companion_name = f"{self.site}/field_replacement/vision/__main__.py"
        self.observer_name = f"{self.site}/field_pilot/vision_observer.py"
        self.barcode_agent = f"{self.site}/field_agent/barcode_legacy.py"
        self.cv2_name = f"{self.site}/cv2/cv2.pyd"
        self.serial_name = f"{self.site}/serial/__init__.py"
        self.device_runtime = {"python/python.exe": b"fixture Windows executable", "VERSION.txt": b"0.3.4"}
        make_component(self.base, self.device_runtime | {
            self.vision_name: b"old vision fixture",
            self.barcode_name: b"original barcode bytes",
            self.barcode_app: b"original barcode app bytes",
            self.companion_name: b"original companion bytes",
            self.observer_name: b"original vision log reader bytes",
            self.barcode_agent: b"original barcode agent bytes",
            "start.cmd": b"native barcode launcher",
            self.companion_name.replace("/__main__.py", "/.___main__.py"): b"AppleDouble fixture",
            self.cv2_name: b"fixture OpenCV binary",
            self.serial_name: b"fixture PySerial",
        })
        make_component(self.imm11, self.device_runtime | {
            f"{self.site}/field_replacement/weigh/__main__.py": b"unchanged weigh source",
            release.PINNED_WEIGH_TEST_IGNORE: b"approved inert wheel fixture",
        })

    def build_fixture(self, output, **options):
        def sources(package, _):
            name, payload = {
                "field_replacement/station": (self.shell_name, b"station fixture"),
                "field_replacement/vision": (self.companion_name, b"new companion fixture"),
                "field_replacement/vision_universal": (self.vision_name, b"new vision fixture"),
            }[package]
            parent, base = name.rsplit("/", 1)
            return [(name, payload), (f"{parent}/._{base}", b"external-drive metadata")]

        with patch.multiple(
            release,
            VISION_HASH=release.hash_file(self.base), WEIGH_HASH=release.hash_file(self.imm11),
            source_tree=sources,
        ):
            return release.build(self.root, output, **options)

    def test_assembly_keeps_imm11_exact_and_selects_each_runtime(self):
        outer_path = self.root / "synthetic.zip"
        evidence = self.build_fixture(outer_path)
        self.assertTrue(evidence["imm11_zip_byte_identical"])
        with ZipFile(outer_path) as outer:
            metadata = json.loads(outer.read("release.json"))
            for role in ("shell", "barcode", "companion", "weigh", "vision"):
                packed = outer.read(metadata["modules"][role])
                self.assertEqual(sha256(packed).hexdigest(), metadata["sha256"][metadata["modules"][role]])
                with ZipFile(BytesIO(packed)) as component:
                    names = release._check_inner(component)
                    self.assertFalse(any("/._" in name for name in names))
                    if role in ("shell", "vision"):
                        self.assertEqual(component.read(f"{self.site}/field_replacement/browser.py"), (
                            release.ROOT / "field_replacement/browser.py"
                        ).read_bytes())
                    if role == "weigh":
                        self.assertEqual(packed, self.imm11.read_bytes())
                    elif role == "shell":
                        self.assertIn(self.serial_name, names)
                        self.assertIn(self.shell_name, names)
                        self.assertIn(self.transport_name, names)
                        self.assertEqual(component.read(f"{self.site}/field_agent/uploader.py"), (
                            release.ROOT / "field_agent/uploader.py"
                        ).read_bytes())
                        self.assertNotIn(self.cv2_name, names)
                        self.assertNotIn(self.barcode_name, names)
                    elif role == "vision":
                        self.assertEqual(component.read(self.vision_name), b"new vision fixture")
                        self.assertIn(self.cv2_name, names)
                        self.assertIn(self.transport_name, names)
                    else:
                        self.assertEqual(component.read(self.barcode_name), b"original barcode bytes")
                        self.assertEqual(component.read(self.barcode_app), (
                            release.ROOT / "field_replacement/barcode/app.py"
                        ).read_bytes())
                        self.assertEqual(component.read(self.companion_name), b"new companion fixture")
                        self.assertNotIn(self.cv2_name, names)
            self.assertIn("station-deploy.ps1", outer.namelist())
            self.assertFalse(any(name.startswith("data/") for name in outer.namelist()))

    def test_imm11_shares_one_runtime_with_companion_and_excludes_barcode(self):
        path = self.root / "imm11.zip"
        evidence = self.build_fixture(path, profile="imm11")
        with ZipFile(path) as outer:
            metadata = json.loads(outer.read("release.json"))
            self.assertEqual(metadata["profile"], "imm11")
            self.assertEqual(metadata["modules"], {
                "shell": "components/shell.zip",
                "companion": "components/shell.zip",
                "vision": "components/vision.zip",
                "weigh": "components/weigh.zip",
            })
            members = set(metadata["modules"].values())
            self.assertEqual(set(evidence["checked_inner_entries"]), members)
            self.assertEqual(set(metadata["sha256"]), members)
            self.assertEqual({name for name in outer.namelist() if name.startswith("components/")}, members)
            self.assertEqual(outer.read(metadata["modules"]["weigh"]), self.imm11.read_bytes())
            for role in ("shell", "vision"):
                with self.subTest(role=role):
                    member = metadata["modules"][role]
                    packed = outer.read(member)
                    self.assertEqual(sha256(packed).hexdigest(), metadata["sha256"][member])
                    with ZipFile(BytesIO(packed)) as component:
                        names = release._check_inner(component)
                        self.assertEqual(component.read(self.companion_name), b"new companion fixture")
                        self.assertIn(self.observer_name, names)
                        self.assertNotIn(self.barcode_name, names)
                        self.assertNotIn(self.barcode_app, names)
                        self.assertNotIn(self.barcode_agent, names)
                        self.assertNotIn("start.cmd", names)
                        self.assertEqual(self.cv2_name in names, role == "vision")

    def test_sidecars_are_exactly_the_zip_members_and_cannot_replace_existing_delivery(self):
        archive = self.root / "synthetic.zip"
        self.build_fixture(archive)
        manifest = release.write_delivery_sidecars(archive)
        self.assertEqual(manifest[archive.name], release.hash_file(archive))
        with ZipFile(archive) as bundle:
            for name, digest in manifest.items():
                if name == archive.name:
                    continue
                self.assertEqual(bundle.read(name), (self.root / name).read_bytes())
                self.assertEqual(release.hash_file(self.root / name), digest)
        with self.assertRaises(ValueError):
            release.write_delivery_sidecars(archive)

    def test_inner_verification_rejects_traversal_state_and_digest_mismatch(self):
        bad = self.root / "bad.zip"
        correct = sha256(b"wrong").hexdigest()
        for name, digest in (("../x", correct), ("data/token.txt", correct),
                             ("conf/.git/config", correct), ("valid.py", "0" * 64)):
            with self.subTest(name=name):
                with ZipFile(bad, "w") as archive:
                    payloads = self.device_runtime | {name: b"wrong"}
                    for member, payload in payloads.items():
                        archive.writestr(member, payload)
                    archive.writestr("SHA256SUMS", "".join(
                        f"{digest if member == name else sha256(data).hexdigest()}  {member}\n"
                        for member, data in payloads.items()
                    ))
                with ZipFile(bad) as archive, self.assertRaises(ValueError):
                    release._check_inner(archive)
