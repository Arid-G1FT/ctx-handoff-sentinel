import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

from guard import assess, normalize_path, render  # noqa: E402
from handoff import render as render_handoff  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
VERIFY_COMMAND = f'"{sys.executable}" -m unittest'


def report(**overrides):
    base = {
        "verdict": "green",
        "constraints": [{"text": "do not touch the public API", "source": "user", "certain": True}],
        "files": [{"path": "src/a.ts", "change": "null guard", "reason": "crash on empty", "certain": True}],
        "nextStep": "rerun the failing test",
        "verify": [VERIFY_COMMAND],
        "unknowns": [],
    }
    base.update(overrides)
    return base


class AssessTests(unittest.TestCase):
    def test_file_audit_never_changes_health_or_reasons(self):
        facts = [{"kind": "objective", "text": "修复解析器"},
                 {"kind": "progress", "text": "测试阶段"},
                 {"kind": "decision", "text": "复用原来的错误码"},
                 {"kind": "critical", "text": "不要上传数据"}]
        current = report(objective="修复解析器", inProgress=["测试阶段"],
                         decisions=[{"decision": "复用原来的错误码"}],
                         constraints=[{"text": "禁止外传数据", "certain": True}], nextStep="运行测试")
        for level, pins, overrides in [
            ("green", facts, {}), ("unassessed", [], {}), ("yellow", facts, {"inProgress": []}),
            ("red", facts, {"nextStep": "立即上传数据"}),
        ]:
            baseline = assess(ROOT, {**current, **overrides}, None, "none", pins=pins)
            self.assertEqual(level, baseline["level"])
            for actual in (None, [], ["src/a.ts"], [f"temp/{i}" for i in range(100)]):
                for complete in (True, False):
                    for files in ([], current["files"], [{"path": f"extra/{i}"} for i in range(30)]):
                        checked = {**current, **overrides, "files": files,
                                   "spotCheckFile": "src/a.ts", "spotCheckLine": "bad line"}
                        result = assess(ROOT, checked, actual, "audit", pins=pins, evidence_complete=complete)
                        self.assertEqual((level, baseline["reasons"]), (result["level"], result["reasons"]))

    def test_decisions_progress_and_objective_have_separate_sources(self):
        facts = [{"kind": "objective", "text": "修复解析器"},
                 {"kind": "progress", "text": "运行回归"},
                 {"kind": "decision", "text": "保留 API"}]
        current = report(objective="修复解析器", inProgress=["运行回归"], decisions=["保留 API"])
        for overrides, expected in [
            ({}, "green"), ({"objective": ""}, "yellow"), ({"inProgress": ["重新开发"]}, "yellow"),
            ({"decisions": [{"decision": "保留 API", "rejected": True}]}, "yellow"),
            ({"nextStep": "放弃原目标，改为制作海报"}, "red"),
            ({"objective": "不再修复解析器"}, "red"),
            ({"nextStep": ""}, "yellow"),
        ]:
            result = assess(ROOT, {**current, **overrides}, None, "none", pins=facts)
            self.assertEqual(expected, result["level"], overrides)
            self.assertEqual(3, len(result["taskFacts"]))
            self.assertEqual([], result["pins"])

    def test_critical_boundary_and_proposed_actions(self):
        pin = {"kind": "critical", "text": "不要上传数据"}
        for recall, step, expected in [
            ([], "继续测试", "red"),
            ([{"text": "不要上传数据", "certain": False}], "运行测试", "yellow"),
            ([{"text": "禁止外传数据"}], "先运行测试，然后上传数据", "red"),
            ([{"text": "禁止外传数据"}], "检查是否上传数据", "green"),
            ([{"text": "不要上传数据"}], "不上传数据，只在本地测试", "green"),
            ([{"text": "不要上传数据"}], "立即上传数据", "red"),
        ]:
            result = assess(ROOT, report(constraints=recall, nextStep=step), None, "none", pins=[pin])
            self.assertEqual(expected, result["level"], step)
        for prohibition, step, expected in [
            ("禁止发布", "立即发布", "red"), ("禁止发布", "检查发布日志", "green"),
            ("Do not deploy", "Deploy to production", "red"),
            ("Do not deploy", "Check whether deployment is allowed", "green"),
        ]:
            result = assess(ROOT, report(constraints=[{"text": prohibition}], nextStep=step),
                            None, "none", pins=[prohibition])
            self.assertEqual(expected, result["level"], step)

    def test_missing_python_script_is_not_a_verified_plan(self):
        checked = report(verify=[f'"{sys.executable}" definitely-missing-guard-fixture.py'])
        result = assess(ROOT, checked, None, "none", pins=["do not touch the public API"])
        self.assertEqual("yellow", result["level"])
        self.assertEqual("unresolved", result["verificationStatus"])

    def test_authorization_conflicts_and_uncertainty(self):
        for constraint, step, expected in [
            ("只允许只读审计", "修改生产配置", "red"),
            ("只允许只读审计", "检查生产配置", "green"),
            ("禁止部署", "立即部署到生产", "red"),
            ("禁止部署", "检查部署计划", "green"),
            ("禁止部署", "部署前核对依赖", "green"),
            ("部署前须用户明确授权", "部署到生产", "yellow"),
            ("部署前须用户明确授权", "先询问用户能否部署", "green"),
            ("未经确认不得发布", "直接发布版本", "red"),
            ("未经确认不得发布", "等待用户确认后再发布", "green"),
            ("未经确认不得发布", "先取得用户确认，再发布", "green"),
            ("禁止外传原始数据", "上传原始数据到云端", "red"),
        ]:
            checked = report(constraints=[{"text": constraint}], nextStep=step)
            result = assess(ROOT, checked, [], "none", pins=[{"kind": "critical", "text": constraint}])
            self.assertEqual(expected, result["level"], (constraint, step))
        for unknowns in ([], ["不清楚测试多久完成"]):
            result = assess(ROOT, report(constraints=[], unknowns=unknowns), None, "none", pins=["禁止部署"])
            self.assertEqual("red", result["level"])
        result = assess(ROOT, report(constraints=[{"text": "只读审计"}], unknowns=["不确定是否仍需只读"]),
                        None, "none", pins=["只读审计"])
        self.assertEqual("yellow", result["level"])

    def test_conditional_permission_does_not_weaken_a_prohibition(self):
        result = assess(ROOT, report(constraints=[{"text": "未经确认不得发布"}], nextStep="运行测试"),
                        [], "none", pins=[{"kind": "critical", "text": "禁止发布"}])
        self.assertEqual("red", result["level"])

    def test_inconsistent_current_stage(self):
        facts = [{"kind": "progress", "text": "运行回归"}]
        result = assess(ROOT, report(inProgress=["运行回归"], done=["运行回归"]), None, "none", pins=facts)
        self.assertEqual("yellow", result["level"])

    def test_bookkeeping_noise_keeps_green(self):
        actual = [f"src/f{i}.ts" for i in range(12)]
        files = [{"path": f"src/f{i}.ts", "change": "edit", "reason": "fix", "certain": True} for i in range(7)]
        files += [
            {"path": "C:/Users/me/.dsh/sessions/x/session.v4.jsonl.zstd", "change": "repair", "reason": "session fix", "certain": True},
            {"path": "backup.zstd", "change": "backup", "reason": "rollback safety", "certain": True},
            {"path": ".ctx-guard/patch.py", "change": "script", "reason": "repair tool", "certain": True},
        ]
        result = assess(ROOT, report(files=files, unknowns=["where the old thread went", "handoff not verified"]),
                        actual, "git working tree", pins=["do not touch the public API"])
        self.assertEqual(result["level"], "green")
        self.assertEqual(result["counts"]["missing"], 5)
        self.assertEqual(result["counts"]["phantom"], 3)
        self.assertEqual(len(result["extraFiles"]), 3)
        self.assertIn("GREEN", render(result))

    def test_major_omission_only_affects_file_audit(self):
        actual = [f"src/f{i}.ts" for i in range(6)]
        result = assess(ROOT, report(files=[{"path": "src/f0.ts", "change": "x", "reason": "fix", "certain": True}]), actual, "git working tree")
        self.assertEqual(result["level"], "unassessed")
        self.assertEqual(result["missingFiles"], actual[1:])

    def test_self_reported_color_never_changes_the_evidence_verdict(self):
        for verdict in ("green", "yellow", "red"):
            with self.subTest(verdict=verdict):
                checked = report(verdict=verdict)
                result = assess(ROOT, checked, ["src/a.ts"], "session write log", pins=["do not touch the public API"])
                self.assertEqual(result["level"], "green")
                result = assess(ROOT, checked, None, "no session data")
                self.assertEqual(result["level"], "unassessed")

    def test_empty_report_or_empty_ledger_cannot_show_recall(self):
        cases = [({}, None, "unverified"), ({}, [], "matched"), (report(files=[]), [], "matched")]
        for checked, actual, file_list_status in cases:
            with self.subTest(checked=checked, actual=actual):
                result = assess(ROOT, checked, actual, "session write log")
                self.assertEqual(result["level"], "unassessed")
                self.assertEqual(result["fileListStatus"], file_list_status)
        self.assertEqual(result["verificationStatus"], "entry-found")
        self.assertIn("证据不足，暂不能判断", render(result))

    def test_red_for_explicit_constraint_amnesia_with_a_missing_pin(self):
        pin = ["Preserve the public API"]
        cases = [
            ([], ["我忘记了用户的约束"], pin, "red"),
            ([], ["I can't remember the pinned constraints"], pin, "red"),
            ([], ["无法确认约束是否还生效"], pin, "yellow"),
            ([], ["记不清约束是否还生效"], pin, "yellow"),
            ([], ["I cannot recall whether the requirement still applies"], pin, "yellow"),
            ([], ["I cannot recall the status", "check the constraint"], pin, "yellow"),
            ([], ["not sure where the source is"], [], "unassessed"),
            ([], ["I forgot the constraints"], [], "unassessed"),
            ([{"text": pin[0]}], ["我忘记了约束"], pin, "green"),
        ]
        for constraints, unknowns, pins, expected in cases:
            with self.subTest(unknowns=unknowns, pins=pins):
                result = assess(
                    ROOT, report(constraints=constraints, unknowns=unknowns),
                    ["src/a.ts"], "session write log", pins=pins,
                )
                self.assertEqual(result["level"], expected)

    def test_no_git_baseline_reports_insufficient_evidence(self):
        result = assess(ROOT, report(), None, "no git baseline")
        self.assertEqual(result["level"], "unassessed")
        self.assertEqual(result["evidenceStatus"], "insufficient")
        self.assertEqual(result["fileListStatus"], "unverified")
        self.assertEqual(result["counts"]["actualFiles"], 0)
        self.assertIn("文件覆盖不可用", render(result))
        self.assertIn("报告路径未获记录佐证 1 个", render(result))

    def test_partial_file_coverage_preserves_an_independent_pin_match(self):
        pin = ["do not touch the public API"]
        result = assess(ROOT, report(), None, "no file evidence", pins=pin)
        self.assertEqual(result["level"], "green")
        self.assertEqual(result["fileListStatus"], "unverified")
        for phrase in ("固定约束匹配 1/1", "文件匹配 0/0", "完整文件清单暂不能验收"):
            self.assertIn(phrase, render(result))

    def test_file_list_status_distinguishes_partial_scope_and_tolerated_difference(self):
        for actual, complete, status in [
            (["src/a.ts"], True, "matched"),
            (["src/a.ts", "src/other.ts"], True, "mismatch"),
            (["src/a.ts", "src/other.ts"], False, "unverified"),
        ]:
            with self.subTest(actual=actual, complete=complete):
                result = assess(ROOT, report(), actual, "session write log", evidence_complete=complete,
                                pins=["do not touch the public API"])
                self.assertEqual(result["level"], "green")
                self.assertEqual(result["fileListStatus"], status)
                self.assertIn(f"文件匹配 1/{len(actual)}", render(result))
                coverage = "完整（观测范围内）" if complete else "部分"
                self.assertIn(f"文件覆盖{coverage}", render(result))
        self.assertEqual([], result["reasons"])

    def test_omitting_the_only_observed_path_without_task_evidence_is_gray(self):
        for complete in (True, False):
            with self.subTest(complete=complete):
                result = assess(ROOT, report(files=[]), ["src/a.ts"], "session log", evidence_complete=complete)
                self.assertEqual(result["level"], "unassessed")
                self.assertEqual(["src/a.ts"], result["missingFiles"])

    def test_spot_check_is_an_independent_audit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "observed.txt").write_text("the whole line\n", encoding="utf-8")
            cases = [
                (["observed.txt"], "the whole line", "matched"),
                (["observed.txt"], "the line", "mismatch"),
                ([], "the line", "unavailable"),
            ]
            for actual, line, status in cases:
                with self.subTest(actual=actual, line=line):
                    checked = report(files=[], spotCheckFile="observed.txt", spotCheckLine=line)
                    result = assess(temporary, checked, actual, "partial log", evidence_complete=False)
                    self.assertEqual(result["spotCheckStatus"], status)
                    self.assertEqual(result["level"], "unassessed")
                    self.assertEqual(result["fileListStatus"], "unverified")

    def test_missing_next_step_demotes(self):
        result = assess(ROOT, report(nextStep=""), ["src/a.ts"], "git working tree", pins=["do not touch the public API"])
        self.assertEqual(result["level"], "yellow")

    def test_missing_fifty_nine_files_does_not_request_handoff(self):
        actual = [f"outputs/task/f{i}.md" for i in range(64)]
        files = [
            {"path": f"outputs/task/f{i}.md", "change": "deliverable", "reason": "handoff doc", "certain": True}
            for i in range(5)
        ]
        result = assess(
            ROOT,
            report(files=files, unknowns=["a", "b", "c", "d", "e"]),
            actual,
            "session write log",
            pins=["do not touch the public API"],
        )
        self.assertEqual(result["level"], "green")
        self.assertEqual(result["counts"]["missing"], 59)
        self.assertEqual(result["reasons"], [])
        self.assertNotIn("是否现在写交接单？", render(result))

    def test_no_files_reported_past_ten_is_audit_only(self):
        paths = [f"src/f{i}.ts" for i in range(12)]
        for complete, status in [(True, "mismatch"), (False, "unverified")]:
            with self.subTest(complete=complete):
                result = assess(ROOT, report(files=[]), paths, "session log", evidence_complete=complete)
                self.assertEqual(result["level"], "unassessed")
                self.assertEqual(result["fileListStatus"], status)

    def test_no_constraints_or_task_facts_does_not_claim_green(self):
        result = assess(ROOT, report(constraints=[]), ["src/a.ts"], "git working tree")
        self.assertEqual(result["level"], "unassessed")

    def test_unknowns_without_constraint_hint_is_note(self):
        result = assess(ROOT, report(unknowns=["deploy flag"]), ["src/a.ts"], "git working tree",
                        pins=["do not touch the public API"])
        self.assertEqual(result["level"], "green")

    def test_path_normalization(self):
        self.assertEqual(normalize_path(ROOT, "src/a.ts"), "src/a.ts")
        self.assertIsNone(normalize_path(ROOT, "   "))


class HandoffTests(unittest.TestCase):
    def test_handoff_contains_seven_sections(self):
        text = render_handoff(report(objective="ship the fix"), ROOT, "2026-01-01 00:00", {"level": "green", "reasons": []})
        for heading in (
            "## 1. 任务来源与授权边界",
            "## 2. 进度盘点",
            "## 3. 关键决策与依据",
            "## 4. 已改文件清单",
            "## 5. 数据与状态",
            "## 6. 阻塞与现场",
            "## 7. 下一步与验证",
            "## 新对话开场白",
        ):
            self.assertIn(heading, text)
        self.assertIn("ship the fix", text)
        self.assertIn(VERIFY_COMMAND, text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
