import unittest

from field_replacement.station.sidecar import beside, window_state


class SidecarTests(unittest.TestCase):
    def test_never_chooses_overlapping_or_outside_placement(self):
        self.assertIsNone(beside((0, 0, 1024, 728), (0, 0, 1024, 728), 448, 154))
        self.assertEqual(
            beside((0, 0, 1024, 680), (0, 0, 1600, 900), 448, 154), (0, 688)
        )
        self.assertEqual(
            beside((-1500, 10, -590, 770), (-1536, 0, 0, 800), 448, 154), (-582, 10)
        )
        self.assertEqual(
            beside((504, 0, 1536, 800), (0, 0, 1536, 800), 448, 154), (48, 0)
        )

    def test_uses_mapped_machine_and_distinguishes_read_only_plan_states(self):
        state = {"config": {"machine_number": 8}, "token_configured": True,
                 "modules": [{"id": "weigh", "state": "running"}],
                 "wj_plan": {"status": "current", "machine_number": 9, "parts": ["DEMO-12"]}}
        self.assertEqual(window_state(state, "ko")[2], "생산 공정 · 사출 · 8호기")
        self.assertIn("호기 확인 필요 · DEMO-12", window_state(state, "ko")[3])
        state["wj_plan"] = {"status": "cached", "parts": ["DEMO-12"]}
        self.assertIn("上次收到的计划 · DEMO-12", window_state(state, "zh")[3])
        state["wj_plan"] = {"status": "empty", "parts": []}
        self.assertIn("현재 계획 없음", window_state(state, "ko")[3])
        state["wj_plan"] = {"status": "unavailable", "reason": "station_unmapped"}
        self.assertIn("未查询", window_state(state, "zh")[3])
        self.assertIn("확인 불가", window_state(state, "ko", lost=True)[3])

    def test_compares_recent_scanned_part_to_current_or_planned_parts(self):
        plan = {"status": "current", "parts": ["DEMO-12"],
                "comparison": {"status": "mismatch", "part_no": "DEMO-13"}}
        state = {"config": {"machine_number": 8}, "wj_plan": plan}
        self.assertIn("계획과 다른 스캔 품번 DEMO-13 · DEMO-12", window_state(state, "ko")[3])
        self.assertIn("扫码料号与计划不符 DEMO-13 · DEMO-12", window_state(state, "zh")[3])
        self.assertNotIn("DEMO-13", window_state(state, "ko", lost=True)[3])
        plan["status"] = "cached"
        self.assertNotIn("DEMO-13", window_state(state, "ko")[3])
        plan["status"] = "planned"
        self.assertIn("계획과 다른 스캔 품번 DEMO-13", window_state(state, "ko")[3])

    def test_assembly_binding_distinguishes_plan_and_missing_plan(self):
        plan = {"status": "planned", "production_process": "assembly", "assembly_line": "B",
                "source": "assembly_line_plan", "parts": ["DEMO-12"]}
        state = {"config": {"production_process": "assembly", "assembly_line": "A"}, "wj_plan": plan}
        self.assertEqual(window_state(state, "zh")[2], "生产工序 · 组装 · A 线")
        self.assertIn("请核对组装产线 · 组装计划·未确认开工 · DEMO-12", window_state(state, "zh")[3])
        plan["part_details"] = [{"part_no": "DEMO-12", "model_name": "DEMO-MODEL"}]
        self.assertIn("DEMO-12 (DEMO-MODEL)", window_state(state, "zh")[3])
        plan.update(status="unavailable", reason="no_assembly_plan", assembly_line="A", parts=[])
        self.assertIn("당일 조립 계획 없음", window_state(state, "ko")[3])


if __name__ == "__main__":
    unittest.main()
