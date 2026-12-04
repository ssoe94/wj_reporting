from hashlib import sha256
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase, mock
from zipfile import ZipFile

from field_replacement.setup_wizard import packaging


class PackageTests(TestCase):
    def test_archive_is_deterministic_and_manifest_rejects_changed_member(self):
        files = {"python/pythonw.exe": b"runtime", "run-wizard.py": b"wizard"}
        with TemporaryDirectory() as directory:
            first = Path(directory) / "first.zip"
            second = Path(directory) / "second.zip"
            checks = packaging.write_archive(first, files)
            self.assertEqual(checks, packaging.write_archive(second, dict(reversed(list(files.items())))))
            self.assertEqual(first.read_bytes(), second.read_bytes())
            broken = Path(directory) / "broken.zip"
            with ZipFile(broken, "x") as archive:
                for name, data in files.items():
                    archive.writestr(name, data + b"changed")
                archive.writestr("SHA256SUMS", packaging.digest_rows(checks))
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                packaging.inspect_archive(broken)

    def test_archive_refuses_windows_case_collision_or_traversal(self):
        for paths in (("SAME.py", "same.py"), ("../x.py", "x.py")):
            with self.subTest(paths=paths), TemporaryDirectory() as directory:
                with self.assertRaises(ValueError):
                    packaging.write_archive(Path(directory) / "invalid.zip", dict.fromkeys(paths, b"x"))

    def test_delivery_parts_have_order_and_reconstruct_payload(self):
        with TemporaryDirectory() as directory, mock.patch.object(packaging, "PART_BYTES", 4):
            root = Path(directory)
            payload = b"one!two!end"
            archive = root / packaging.ZIP_NAME
            archive.write_bytes(payload)
            checks = packaging.split_package(archive, root / "parts")
            paths = [f"parts/wizard.part{number:02}" for number in (1, 2, 3)]
            self.assertEqual(list(checks), paths)
            self.assertEqual(b"".join((root / name).read_bytes() for name in paths), payload)
            for name in paths:
                self.assertEqual(sha256((root / name).read_bytes()).hexdigest(), checks[name])

    def test_runtime_payload_excludes_private_profiles_dev_tests_and_appledouble(self):
        paths = packaging.collect_code()
        self.assertIn("run-wizard.py", paths)
        self.assertIn("open-browser.ps1", paths)
        self.assertIn("field_agent/config.py", paths)
        self.assertIn("field_replacement/setup_wizard/__main__.py", paths)
        for filename in paths:
            self.assertFalse(filename.startswith("private/"))
            self.assertNotIn(".json", filename)
            self.assertNotIn("/tests/", filename)
            self.assertNotIn("/._", filename)
            self.assertNotIn("/__pycache__/", filename)
