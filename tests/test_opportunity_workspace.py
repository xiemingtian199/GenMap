import io
import json
import shutil
import unittest
import zipfile
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

import opportunity_workspace


FIXTURE_ROOT = Path(__file__).resolve().parent / "fixtures" / "opportunity_workspace"


def _xlsx_with_embedded_media() -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\" />")
        archive.writestr("xl/workbook.xml", "<workbook xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\" />")
        archive.writestr("xl/media/image1.png", b"embedded-image-bytes")
    return stream.getvalue()


class OpportunitySpreadsheetImportTests(unittest.TestCase):
    def setUp(self):
        if FIXTURE_ROOT.exists():
            shutil.rmtree(FIXTURE_ROOT)
        FIXTURE_ROOT.mkdir(parents=True)
        self.app = FastAPI()
        self.app.include_router(opportunity_workspace.build_router(output_dir=str(FIXTURE_ROOT / "output")))

    def tearDown(self):
        if FIXTURE_ROOT.exists():
            shutil.rmtree(FIXTURE_ROOT)

    def test_xlsx_import_keeps_only_the_workbook_asset(self):
        workbook = _xlsx_with_embedded_media()
        with TestClient(self.app) as client:
            response = client.post(
                "/api/opportunity/workspaces/canvas-1/assets",
                files={"files": ("market.xlsx", workbook, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            )

        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(len(payload["files"]), 1)
        asset = payload["files"][0]
        self.assertEqual(asset["name"], "market.xlsx")
        self.assertEqual(asset["media_kind"], "spreadsheet")
        self.assertEqual(Path(asset["absolute_path"]).read_bytes(), workbook)
        self.assertNotEqual(asset.get("source"), "xlsx_embedded_media")

        manifest = json.loads((FIXTURE_ROOT / "output" / "product_opportunities" / "canvas-1" / "workspace_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["assets"]), 1)
        self.assertEqual(manifest["assets"][0]["media_kind"], "spreadsheet")


class OpportunitySystemTemplateTests(unittest.TestCase):
    def test_ecommerce_strategy_and_detail_page_templates_are_available(self):
        library = opportunity_workspace.default_template_library()
        templates = library["node_templates"]

        strategy = templates["ecommerce-strategy"]
        detail_page = templates["detail-page-planning"]

        self.assertTrue(strategy["immutable"])
        self.assertEqual(strategy["version"], 2)
        self.assertEqual(strategy["category"], "策略")
        self.assertTrue(any(item["required"] for item in strategy["input_requirements"]))
        self.assertIn("消费者购买决策链", strategy["prompt"])
        self.assertIn("商品身份通常只承担识别和筛选作用", strategy["prompt"])
        self.assertIn("消费者购买决策链", strategy["output_requirements"])
        self.assertIn("主利益必须优先承接需求或痛点", strategy["output_requirements"])

        self.assertTrue(detail_page["immutable"])
        self.assertEqual(detail_page["category"], "策略")
        self.assertEqual(
            [item["name"] for item in detail_page["input_requirements"][:2]],
            ["平台与商品信息", "产品实拍或商品图"],
        )
        self.assertIn("6–10", detail_page["output_requirements"])
    def test_review_analysis_template_requires_comment_table_and_wordcloud_report(self):
        library = opportunity_workspace.default_template_library()
        review = library["node_templates"]["review-analysis"]

        self.assertTrue(review["immutable"])
        self.assertEqual(review["category"], "分析")
        self.assertEqual(review["input_requirements"][0]["name"], "产品评论表格")
        self.assertEqual(review["input_requirements"][0]["allowed_types"], ["file"])
        self.assertTrue(review["input_requirements"][0]["required"])
        self.assertIn("有效评论", review["prompt"])
        self.assertIn('"wordcloud"', review["output_requirements"])
        self.assertIn("差评分布", review["output_requirements"])
        self.assertEqual(
            review["output_fields"],
            ["data_quality", "review_statistics", "negative_review_distribution", "keyword_frequency", "keyword_wordcloud", "people_needs_scenarios", "opportunities", "gaps"],
        )

        workspace_root = Path(__file__).resolve().parents[1]
        canvas_source = (workspace_root / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        canvas_css = (workspace_root / "static" / "css" / "canvas.css").read_text(encoding="utf-8")
        self.assertIn("'wordcloud'", canvas_source)
        self.assertIn("opportunity-chart-wordcloud", canvas_source)
        self.assertIn("opportunity-chart-wordcloud", canvas_css)

    def test_fantasy_life_force_portrait_template_preserves_identity_and_separates_references(self):
        library = opportunity_workspace.default_template_library()
        portrait = library["node_templates"]["fantasy-life-force-portrait"]

        self.assertTrue(portrait["immutable"])
        self.assertEqual(portrait["category"], "\u751f\u6210")
        self.assertEqual(portrait["input_requirements"][0]["name"], "\u4eba\u50cf\u7d20\u6750\u6216\u521b\u4f5c\u7b80\u62a5")
        self.assertTrue(portrait["input_requirements"][0]["required"])
        self.assertIn("\u4e25\u683c\u4fdd\u6301\u539f\u4eba\u7269\u8eab\u4efd", portrait["prompt"])
        self.assertIn("\u81f3\u5c11\u6539\u53d8", portrait["prompt"])
        self.assertIn("\u53c2\u8003\u56fe\u8131\u654f\u8bb0\u5f55", portrait["output_requirements"])
        self.assertIn("portrait_prompt", portrait["output_fields"])


if __name__ == "__main__":
    unittest.main()
