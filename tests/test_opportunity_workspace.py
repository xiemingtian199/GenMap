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


class OpportunityFolderImportTests(unittest.TestCase):
    def setUp(self):
        if FIXTURE_ROOT.exists():
            shutil.rmtree(FIXTURE_ROOT)
        FIXTURE_ROOT.mkdir(parents=True)
        self.app = FastAPI()
        self.app.include_router(opportunity_workspace.build_router(output_dir=str(FIXTURE_ROOT / "output")))

    def tearDown(self):
        if FIXTURE_ROOT.exists():
            shutil.rmtree(FIXTURE_ROOT)

    def test_folder_import_preserves_relative_paths_for_every_asset(self):
        with TestClient(self.app) as client:
            response = client.post(
                "/api/opportunity/workspaces/canvas-folder/assets",
                data={
                    "relative_paths": ["资料包/说明.md", "资料包/数据/市场.csv"],
                    "folder_name": "资料包",
                },
                files=[
                    ("files", ("说明.md", "# 产品说明".encode("utf-8"), "text/markdown")),
                    ("files", ("市场.csv", b"name,price\nA,99", "text/csv")),
                ],
            )

        self.assertEqual(response.status_code, 200, response.text)
        assets = response.json()["files"]
        self.assertEqual(len(assets), 2)
        self.assertEqual([item["source_relative_path"] for item in assets], ["资料包/说明.md", "资料包/数据/市场.csv"])
        self.assertTrue(all(item["folder_name"] == "资料包" for item in assets))
        self.assertEqual([item["media_kind"] for item in assets], ["document", "spreadsheet"])

        manifest = json.loads((FIXTURE_ROOT / "output" / "product_opportunities" / "canvas-folder" / "workspace_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual([item["source_relative_path"] for item in manifest["assets"]], ["资料包/说明.md", "资料包/数据/市场.csv"])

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


    def test_product_document_comparison_and_prompt_extractor_templates_are_available(self):
        library = opportunity_workspace.default_template_library()
        templates = library["node_templates"]

        product_document = templates["product-document-summary"]
        competitor = templates["competitor-summary"]
        comparison = templates["product-comparison"]
        extractor = templates["prompt-extractor"]

        self.assertTrue(product_document["immutable"])
        self.assertEqual(product_document["input_requirements"][0]["name"], "我品资料")
        self.assertIn("不少于 10 个 FAB 行", product_document["prompt"])
        self.assertIn("我品基础信息文档", product_document["output_requirements"])
        self.assertIn("fab_selling_points", product_document["output_fields"])

        self.assertEqual(competitor["version"], 2)
        self.assertIn("竞品基础信息文档", competitor["output_requirements"])
        self.assertIn("Feature、Advantage、Benefit", competitor["prompt"])
        self.assertIn("competitor_fab", competitor["output_fields"])

        self.assertEqual(
            [item["name"] for item in comparison["input_requirements"]],
            ["我品基础信息文档", "竞品基础信息文档"],
        )
        self.assertIn("素材调整建议", comparison["output_requirements"])
        self.assertIn("asset_adjustment_recommendations", comparison["output_fields"])

        self.assertEqual(extractor["category"], "处理")
        self.assertIn("prompt_cards", extractor["prompt"])
        self.assertIn("独立卡片", extractor["prompt"])
        self.assertIn("prompt_count", extractor["output_fields"])

        workspace_root = Path(__file__).resolve().parents[1]
        canvas_source = (workspace_root / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        self.assertIn("function opportunityPromptCardsFromResult", canvas_source)
        self.assertIn("function opportunityCreatePromptTextAssets", canvas_source)
        self.assertIn("imagePrompt:card.prompt", canvas_source)
        self.assertIn("promptExtractionCard:true", canvas_source)
    def test_link_performance_analysis_template_unifies_link_and_promotion_data(self):
        template = opportunity_workspace.default_template_library()["node_templates"]["link-performance-analysis"]

        self.assertTrue(template["immutable"])
        self.assertEqual(template["category"], "分析")
        self.assertEqual(
            [item["name"] for item in template["input_requirements"]],
            ["近期链接经营数据", "推广数据", "平台与指标口径"],
        )
        self.assertTrue(template["input_requirements"][0]["required"])
        self.assertFalse(template["input_requirements"][1]["required"])
        self.assertIn("曝光、点击、转化、客单、退货", template["prompt"])
        self.assertIn("同步变化", template["prompt"])
        self.assertIn("无法归因", template["prompt"])
        self.assertIn('"type":"bar|line|pie"', template["output_requirements"])
        self.assertIn("推广数据单独分析", template["output_requirements"])
        self.assertEqual(
            template["output_fields"],
            ["data_scope", "link_performance", "trend_charts", "traffic_diagnosis", "conversion_diagnosis", "unit_price_diagnosis", "return_diagnosis", "promotion_analysis", "attribution_assessment", "optimization_actions", "gaps"],
        )
if __name__ == "__main__":
    unittest.main()
