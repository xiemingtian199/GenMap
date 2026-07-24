import hashlib
import unittest
from pathlib import Path

import saima_workflow as sw


YL_PHASE1 = Path(
    "E:/\u7535\u5546\u4ea7\u54c1\u8d5b\u9a6c\u9879\u76ee/"
    "CD\u7ea7\u4ea7\u54c1\u57fa\u7840\u8d44\u6599/CD\u7ea7\u56fe\u7247\u7d20\u6750/"
    "YL0293\u9884\u5206\u5207\u808c\u8089\u8d34/outputs/YL0293_saima_handoff/phase1_handoff.json"
)
YL_PHASE2 = YL_PHASE1.with_name("phase2_output_v2.json")
JR_PHASE1 = Path(
    "E:/\u7535\u5546\u589e\u957f\u8ba1\u5212/"
    "\u7f8e\u767d\u7259\u8d341-2\u9636\u6bb5\u8f93\u5165/"
    "JR0497+\u7f8e\u767d\u7259\u8d34/outputs/"
    "JR0497_\u7f8e\u767d\u7259\u8d34_saima_handoff/phase1_handoff.json"
)
JR_XLSX = Path(
    "E:/\u7535\u5546\u589e\u957f\u8ba1\u5212/\u7f8e\u767d\u7259\u8d341-2\u9636\u6bb5\u8f93\u5165/"
    "\u5e97\u900f\u89c6-\u5e02\u573a\u5206\u6790-\u7f8e\u767d\u7259\u8d34-\u9500\u91cfTOP150-"
    "\u5355\u6761\u6570\u636e-2026-07-16 14_34.xlsx"
)


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _node(payload, stage):
    return next(item for item in payload["nodes"] if item.get("stage") == stage)


@unittest.skipUnless(YL_PHASE1.exists() and YL_PHASE2.exists(), "YL0293 fixture is not installed")
class YL0293ReadOnlyCompatibilityTests(unittest.TestCase):
    def test_existing_handoff_and_18_tasks_import_without_source_mutation(self):
        before = (_digest(YL_PHASE1), _digest(YL_PHASE2))
        payload = sw.import_saima_packages(YL_PHASE1, YL_PHASE2)

        self.assertEqual(len(_node(payload, "materials")["data"]["assets"]), 14)
        self.assertEqual(len(_node(payload, "page-tasks")["data"]["tasks"]), 18)
        self.assertEqual(len(_node(payload, "generation-tasks")["data"]["tasks"]), 18)
        self.assertEqual(_node(payload, "link-hypotheses")["status"], "review")
        self.assertEqual(before, (_digest(YL_PHASE1), _digest(YL_PHASE2)))


@unittest.skipUnless(JR_PHASE1.exists(), "JR0497 fixture is not installed")
class JR0497ReadOnlyCompatibilityTests(unittest.TestCase):
    def test_multi_link_handoff_imports_with_explicit_review_state(self):
        before = _digest(JR_PHASE1)
        payload = sw.import_saima_packages(JR_PHASE1)

        self.assertEqual(len(_node(payload, "materials")["data"]["assets"]), 9)
        self.assertEqual(len(_node(payload, "link-hypotheses")["data"]["links"]), 2)
        self.assertEqual(len(_node(payload, "page-tasks")["data"]["tasks"]), 10)
        self.assertEqual(_node(payload, "link-hypotheses")["status"], "review")
        self.assertEqual(before, _digest(JR_PHASE1))


@unittest.skipUnless(JR_XLSX.exists(), "JR0497 market workbook is not installed")
class JR0497WorkbookReadOnlyTests(unittest.TestCase):
    def test_complete_rows_are_parsed_without_source_mutation(self):
        before = _digest(JR_XLSX)
        payload = sw.inspect_xlsx(JR_XLSX)

        self.assertTrue(payload["full_rows"])
        self.assertEqual(payload["sheet_count"], 1)
        self.assertEqual(payload["sheets"][0]["row_count"], 151)
        self.assertEqual(payload["sheets"][0]["max_column"], 12)
        self.assertEqual(before, _digest(JR_XLSX))

if __name__ == "__main__":
    unittest.main()
