"""Offline regressions for both legacy Cognex text formats and cursors."""

import json
import tempfile
import unittest
from pathlib import Path

from field_pilot.vision_observer import observe


def line(category, message, time="13:09:00", ms="003", encoding="gb18030"):
    return f"2026-11-21 {time} {ms}---{category}|{message}\r\n".encode(encoding)


class VisionObserverTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "20261121_RecordLog.txt"

    def append(self, data):
        with self.source.open("ab") as handle:
            handle.write(data)

    def test_records_signals_and_cleanup_are_distinct(self):
        self.source.write_bytes(b"".join([
            line("执行", "相机一运算结果为：OK"),
            line("执行", "相机2运算结果为:NG", "13:09:01", encoding="utf-8"),
            line("执行", "相机1接收到拍照信号！"),
            line("执行", "相机1VPP运行完成"),
            line("执行", "相机1发送NG信号,线号为：1", "13:09:02"),
            line("执行", "相机1检测到产品挪开，停止发送NG信号"),
            line("图像", r"D:\PRIVATE\NG\file.bmp删除图片成功！"),
            line("异常", "线路状态获取失败"),
        ]))
        sample, state = observe(self.root)
        self.assertEqual({"OK": 1, "NG": 0}, sample["camera"]["1"]["result_rows"])
        self.assertEqual({"OK": 0, "NG": 1}, sample["camera"]["2"]["result_rows"])
        self.assertEqual({"OK": 0, "NG": 1}, sample["camera"]["1"]["signal_rows"])
        self.assertEqual(1, sample["camera"]["1"]["trigger_rows"])
        self.assertEqual(1, sample["camera"]["1"]["completion_rows"])
        self.assertEqual(1, sample["counts"]["line_status_fetch_failed"])
        self.assertEqual(1, sample["counts"]["image_cleanup_rows"])
        self.assertEqual("2026-11-21T13:09:01.003", sample["last_result_at_local"])
        self.assertEqual("initial_sample", sample["files"][0]["reset_reason"])
        self.assertNotIn("PRIVATE", json.dumps([sample, state]))
        repeated, _ = observe(self.root, json.loads(json.dumps(state)))
        self.assertEqual({}, repeated["counts"])
        self.assertEqual({}, repeated["camera"])
        self.assertEqual(sample["last_result_at_local"], repeated["last_result_at_local"])

    def test_partial_gb18030_line_is_counted_on_completion_only(self):
        self.source.touch()
        _, state = observe(self.root)
        data = line("执行", "相机二运算结果为：NG")
        head, tail = data[:31], data[31:]
        self.append(head)
        sample, state = observe(self.root, state)
        self.assertEqual({}, sample["camera"])
        self.assertEqual(len(head), sample["files"][0]["pending_bytes"])
        self.append(tail)
        sample, state = observe(self.root, state)
        self.assertEqual(1, sample["camera"]["2"]["result_rows"]["NG"])
        sample, _ = observe(self.root, state)
        self.assertEqual({}, sample["camera"])

    def test_diagnostic_error_and_load_are_sanitized(self):
        self.source.write_bytes(line("执行", "VPP加载成功！"))
        err = self.root / "20261121_ERR.txt"
        err.write_bytes(
            "2026-11-21 14:03:04 027---InvalidArgument=“500”的值对于“index”无效。\r\n"
            "参数名: index\r\n".encode("gb18030")
        )
        sample, state = observe(self.root)
        self.assertEqual(1, sample["counts"]["vpp_loaded_rows"])
        self.assertEqual(1, sample["counts"]["invalid_argument_index_rows"])
        self.assertEqual("2026-11-21T14:03:04.027", sample["last_index_error_at_local"])
        self.assertEqual({}, sample["camera"])
        self.assertNotIn("500", json.dumps(sample["counts"]))
        self.assertEqual(sample["last_vpp_load_at_local"], state["last_vpp_load_at_local"])

    def test_tail_budget_and_recovery_after_oversized_line(self):
        self.source.touch()
        _, state = observe(self.root)
        self.append(b"x" * (35 * 1024) + b"\r\n" + line("执行", "相机1运算结果为:OK"))
        sample, state = observe(self.root, state)
        self.assertEqual(1, sample["counts"]["oversized_rows"])
        self.assertEqual(16 * 1024, sample["files"][0]["read_bytes"])
        self.assertGreater(sample["backlog_bytes"], 0)
        sample, state = observe(self.root, state)
        self.assertNotIn("oversized_rows", sample["counts"])
        sample, _ = observe(self.root, state)
        self.assertEqual(1, sample["camera"]["1"]["result_rows"]["OK"])

    def test_same_inode_rewrite_is_an_explicit_reset(self):
        first = line("执行", "相机1运算结果为:OK")
        second = line("执行", "相机1运算结果为:NG")
        self.assertEqual(len(first), len(second))
        self.source.write_bytes(first)
        _, state = observe(self.root)
        self.source.write_bytes(second)
        sample, _ = observe(self.root, state)
        self.assertEqual("content_changed_at_cursor", sample["files"][0]["reset_reason"])
        self.assertEqual(1, sample["camera"]["1"]["result_rows"]["NG"])

    def test_symlink_and_non_log_file_excluded(self):
        elsewhere = self.root / "private.txt"
        elsewhere.write_bytes(line("执行", "相机1运算结果为:OK"))
        try:
            self.source.symlink_to(elsewhere)
        except OSError:
            self.skipTest("symlink unavailable")
        sample, _ = observe(self.root)
        self.assertEqual("partial_read", sample["status"])
        self.assertEqual({}, sample["camera"])
        self.assertNotIn("private", json.dumps(sample))

    def test_only_newest_eight_files_with_bounded_initial_tail(self):
        for date in range(1, 13):
            path = self.root / f"202611{date:02}_RecordLog.txt"
            path.write_bytes(b"x" * 40 * 1024 + b"\n" + line("执行", "相机一运算结果为:NG"))
        sample, state = observe(self.root)
        self.assertEqual(8, len(state["files"]))
        self.assertEqual(8 * 16 * 1024, sum(x["read_bytes"] for x in sample["files"]))
        self.assertEqual(8, sample["camera"]["1"]["result_rows"]["NG"])
        self.assertNotIn("20261104_RecordLog.txt", state["files"])


if __name__ == "__main__":
    unittest.main()
