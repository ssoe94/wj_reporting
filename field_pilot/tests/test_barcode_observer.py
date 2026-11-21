from pathlib import Path
import tempfile
import unittest

from field_pilot.barcode_observer import BarcodeLogObserver, parse_line


def line(message, stamp="2026-11-21 10:00:00"):
    return (stamp + ",100 - WARNING - " + message + "\r\n").encode()


class BarcodeObserverTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.path = root / "legacy" / "app.log"
        self.path.parent.mkdir()
        self.state = root / "pilot" / "cursor.json"

    def append(self, data):
        with self.path.open("ab") as stream:
            stream.write(data)

    def observer(self):
        return BarcodeLogObserver(self.path, self.state)

    def test_normalization_masks_payload_and_keeps_attribution(self):
        fixture = line("Scanner B reconnect pending on COM13: PermissionError(13, '拒绝访问') | hidden=SECRET")
        expected = {
            "kind": "barcode.scanner_retrying", "category": "device", "observed_at": "2026-11-21T10:00:00+08:00",
            "lane": "B", "port": "COM13", "cause": "access_denied", "count": 1,
        }
        self.assertEqual(parse_line(fixture), expected)
        self.assertIsNone(parse_line(line("Field target parts set: SECRET")))
        self.assertIsNone(parse_line(line("Scanner B connected on COM13", "2026-99-21 10:00:00")))
        self.assertEqual(parse_line(line("Network monitor started on SYNTHETIC-HOST"))["category"], "program")

    def test_cursor_restart_groups_retries_and_does_not_mutate_source(self):
        first = line("Scanner B reconnect pending on COM13: 找不到指定")
        newer = line("Scanner B reconnect pending on COM13: 找不到指定", "2026-11-21 10:00:31")
        self.append(first + newer)
        observer = self.observer()
        found = observer.poll()
        self.assertEqual([(r["cause"], r["count"], r["observed_at"]) for r in found],
                         [("port_not_found", 2, "2026-11-21T10:00:31+08:00")])
        self.assertEqual(self.path.read_bytes(), first + newer)
        self.assertEqual(self.observer().poll(), [])

    def test_partial_line_and_equal_size_rewrite(self):
        data = line("Scanner A connected on COM8")
        self.append(data[:-2])
        observer = self.observer()
        self.assertEqual(observer.poll(), [])
        self.append(data[-2:])
        self.assertEqual(observer.poll()[0]["lane"], "A")
        # A writer truncates and rewrites the same inode with equal-length content.
        self.path.write_bytes(line("Scanner B connected on COM9"))
        found = observer.poll()
        self.assertEqual([r["kind"] for r in found], ["barcode.log_source_changed", "barcode.scanner_opened"])
        self.assertEqual(found[-1]["port"], "COM9")

    def test_source_absent_and_recovery(self):
        observer = self.observer()
        self.assertEqual(observer.poll()[0]["cause"], "source_missing")
        self.assertEqual(observer.poll(), [])
        self.append(line("Scanner A connected on COM8"))
        self.assertEqual([r["kind"] for r in observer.poll()],
                         ["barcode.log_readable", "barcode.scanner_opened"])

    def test_bounded_variants_and_initial_tail(self):
        self.append(b"x" * (64 * 1024) + b"\n")
        self.append(b"".join(line(f"Scanner A connected on COM{n}") for n in range(1, 71)))
        found = self.observer().poll()
        self.assertEqual(len(found), 33)
        self.assertEqual(found[0]["count"], 38)
        self.assertEqual(found[-1]["port"], "COM32")

    def test_rejects_source_as_cursor(self):
        with self.assertRaises(ValueError):
            BarcodeLogObserver(self.path, self.path)


if __name__ == "__main__":
    unittest.main()
