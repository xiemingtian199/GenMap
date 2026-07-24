import copy
import json
import shutil
import subprocess
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

import saima_api
import saima_workflow as workflow


TEST_TEMP_BASE = Path(__file__).resolve().parent / "fixtures" / "saima_main_image_runtime"
MODULE_PATH = Path(__file__).resolve().parents[1] / "static" / "js" / "saima-manual-workflow.js"


@contextmanager
def _test_directory():
    TEST_TEMP_BASE.mkdir(parents=True, exist_ok=True)
    path = TEST_TEMP_BASE / f"case-{uuid.uuid4().hex}"
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


async def _unused_image(_payload):
    raise AssertionError("main-image analysis regression must not call image generation")


class _SequenceLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def __call__(self, payload):
        self.calls.append(payload)
        if not self.responses:
            raise AssertionError("unexpected extra LLM call")
        response = self.responses.pop(0)
        return {
            "text": json.dumps(response, ensure_ascii=False),
            "model": "fake-main-image-model",
        }


def _evidence(asset_id, location):
    return {"asset_id": asset_id, "evidence_location": location}


def _main_image_result(asset_id="MAIN-1"):
    return {
        "data": {
            "document_type": "product_profile",
            "batch_summary": "本批仅分析一张我品主图，形成主图内容、卖点、视觉和产品基础知识草稿。",
            "next_input_suggestions": ["可继续补充详情页或评论素材"],
            "product": {"brand": "恒易", "name": "恒易便携装"},
            "facts": [
                {
                    "fact_id": "FACT-PACK",
                    "field": "package_form",
                    "statement": "主图可见蓝白盒装。",
                    "verification_status": "verified",
                    "evidence_refs": [
                        _evidence(asset_id, "包装正面"),
                        _evidence("MADE-UP", "模型虚构来源"),
                    ],
                }
            ],
            "page_claims": [
                {
                    "claim_id": "CLAIM-PORTABLE",
                    "claim": "页面突出便携使用。",
                    "claim_type": "page_claim",
                    "verification_status": "pending_review",
                    "evidence_refs": [_evidence(asset_id, "画面右侧卖点卡")],
                }
            ],
            "main_image_analysis": {
                "content_summary": "画面展示蓝白盒装产品、品牌名和便携场景信息。",
                "images": [
                    {
                        "asset_id": asset_id,
                        "content_summary": "产品包装位于画面中央，右侧有卖点信息卡。",
                        "visual_style": {
                            "palette": ["蓝色", "白色"],
                            "lighting": "明亮高调光",
                            "background": "蓝白渐变背景",
                            "composition": "产品居中，信息卡分列",
                            "product_ratio": "约占画面三分之一",
                            "typography": "粗体中文标题",
                            "info_components": ["主标题", "卖点卡", "包装图"],
                        },
                        "evidence_refs": [_evidence(asset_id, "整张主图")],
                    }
                ],
                "selling_point_summary": "页面卖点集中表达便携、易理解和盒装规格。",
                "selling_point_ids": ["CLAIM-PORTABLE"],
                "visual_style_summary": {
                    "palette": ["蓝色", "白色"],
                    "lighting": "明亮高调光",
                    "background": "蓝白渐变",
                    "composition": "产品居中并配置信息卡",
                    "product_ratio": "中等产品占比",
                    "typography": "粗体中文标题与小号说明",
                    "info_components": ["主标题", "卖点卡", "包装图"],
                },
                "product_basics_summary": "从包装正面可见品牌、品名和盒装形态，均待进一步核验。",
                "product_fact_ids": ["FACT-PACK"],
                "evidence_boundary": "仅为主图画面观察与页面宣称，不能替代说明书、标签或检测报告。",
                "source_refs": [asset_id],
            },
            "gaps": ["本批未提供详情页、说明书和评论"],
            "risk_notes": [],
        }
    }


def _page_result(kind, asset_id):
    if kind == "detail":
        return {
            "data": {
                "document_type": "product_profile",
                "batch_summary": "本批仅补充详情页观察。",
                "facts": [
                    {
                        "fact_id": "FACT-DETAIL",
                        "statement": "详情页展示开盒形态。",
                        "verification_status": "pending_review",
                        "evidence_refs": [_evidence(asset_id, "详情页中部")],
                    }
                ],
                "page_claims": [],
                "gaps": ["本批未提供评论"],
            }
        }
    return {
        "data": {
            "document_type": "product_profile",
            "batch_summary": "本批仅补充评论观察。",
            "facts": [],
            "page_claims": [
                {
                    "claim_id": "CLAIM-REVIEW",
                    "claim": "评论中有人提到便于携带。",
                    "claim_type": "review_observation",
                    "verification_status": "pending_review",
                    "evidence_refs": [_evidence(asset_id, "评论截图第一条")],
                }
            ],
            "gaps": ["评论不能替代产品事实证据"],
        }
    }


class SaimaMainImageAnalysisTests(unittest.TestCase):
    def _app(self, root, llm):
        app = FastAPI()
        app.include_router(
            saima_api.build_router(
                workflow=workflow,
                run_store=workflow.AtomicJSONRunStore(root / "runs.json"),
                output_dir=str(root / "output"),
                llm_callback=llm,
                image_callback=_unused_image,
            )
        )
        return app

    @staticmethod
    def _image(root, name, color="white"):
        path = root / "output" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (96, 72), color).save(path)
        return path

    @staticmethod
    def _input(asset_id, path):
        return {
            "asset_id": asset_id,
            "name": path.name,
            "absolute_path": str(path),
            "owner": "self",
            "document_type": "unclassified",
            "reference_type": "unclassified",
        }

    def test_unclassified_main_image_name_requires_complete_main_image_analysis(self):
        with _test_directory() as root:
            image = self._image(root, "主图-01.jpg")
            llm = _SequenceLLM([_main_image_result()])
            app = self._app(root, llm)

            with TestClient(app) as client:
                response = client.post(
                    "/api/saima/manual-analysis",
                    json={
                        "operation": "product_profile",
                        "inputs": [self._input("MAIN-1", image)],
                        "provider": "fake",
                        "model": "fake-model",
                    },
                )

            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(len(llm.calls), 1)
            self.assertTrue(llm.calls[0]["json_mode"])
            data = response.json()["data"]
            analysis = data["main_image_analysis"]
            for key in (
                "content_summary",
                "images",
                "selling_point_summary",
                "selling_point_ids",
                "visual_style_summary",
                "product_basics_summary",
                "product_fact_ids",
                "evidence_boundary",
                "source_refs",
            ):
                self.assertTrue(analysis[key], key)
            self.assertEqual(analysis["images"][0]["asset_id"], "MAIN-1")
            self.assertTrue(analysis["images"][0]["content_summary"])
            self.assertTrue(analysis["images"][0]["visual_style"])
            self.assertTrue(
                {
                    "palette", "lighting", "background", "composition",
                    "product_ratio", "typography", "info_components",
                }.issubset(analysis["visual_style_summary"])
            )
            self.assertEqual(analysis["selling_point_ids"], ["CLAIM-PORTABLE"])
            self.assertEqual(analysis["product_fact_ids"], ["FACT-PACK"])
            self.assertEqual(analysis["source_refs"], ["MAIN-1"])
            self.assertEqual(data["facts"][0]["verification_status"], "pending_review")
            self.assertEqual(data["facts"][0]["evidence_refs"], ["MAIN-1"])
            self.assertEqual(data["page_claims"][0]["evidence_refs"], ["MAIN-1"])
            self.assertEqual(analysis["images"][0]["evidence_refs"], ["MAIN-1"])
            self.assertTrue(any("MADE-UP" in warning for warning in response.json()["warnings"]))

    def test_unclassified_main_image_rejects_product_only_shallow_result(self):
        with _test_directory() as root:
            image = self._image(root, "主图-01.jpg")
            llm = _SequenceLLM([{"data": {"product": {"brand": "恒易"}}}])
            app = self._app(root, llm)

            with TestClient(app) as client:
                response = client.post(
                    "/api/saima/manual-analysis",
                    json={
                        "operation": "product_profile",
                        "inputs": [self._input("MAIN-1", image)],
                    },
                )

            self.assertEqual(response.status_code, 422, response.text)
            self.assertRegex(response.text, r"main_image_analysis|主图")
            self.assertEqual(len(llm.calls), 1)

    def test_detail_and_review_batches_preserve_main_image_analysis_and_history(self):
        with _test_directory() as root:
            main_image = self._image(root, "主图-01.jpg", "white")
            detail_image = self._image(root, "详情页-01.jpg", "blue")
            review_image = self._image(root, "评论-01.jpg", "gray")
            llm = _SequenceLLM(
                [
                    _main_image_result("MAIN-1"),
                    _page_result("detail", "DETAIL-1"),
                    _page_result("review", "REVIEW-1"),
                ]
            )
            app = self._app(root, llm)
            manual_path = "data.main_image_analysis.product_basics_summary"
            manual_value = "人工确认保留：当前只能确认蓝白盒装外观。"

            with TestClient(app) as client:
                first_response = client.post(
                    "/api/saima/manual-analysis",
                    json={
                        "operation": "product_profile",
                        "inputs": [self._input("MAIN-1", main_image)],
                        "node_id": "ANALYSIS-1",
                    },
                )
                self.assertEqual(first_response.status_code, 200, first_response.text)
                first = first_response.json()
                expected_main = copy.deepcopy(first["data"]["main_image_analysis"])
                expected_main["product_basics_summary"] = manual_value

                second_response = client.post(
                    "/api/saima/manual-analysis",
                    json={
                        "operation": "product_profile",
                        "inputs": [self._input("DETAIL-1", detail_image)],
                        "current_document": {
                            "data": first["data"],
                            "revision": first["revision"],
                            "manualOverrides": {
                                manual_path: {"value": manual_value, "source": "manual"}
                            },
                        },
                        "node_id": "ANALYSIS-1",
                    },
                )
                self.assertEqual(second_response.status_code, 200, second_response.text)
                second = second_response.json()

                third_response = client.post(
                    "/api/saima/manual-analysis",
                    json={
                        "operation": "product_profile",
                        "inputs": [self._input("REVIEW-1", review_image)],
                        "current_document": {
                            "data": second["data"],
                            "revision": second["revision"],
                            "manualOverrides": {
                                manual_path: {"value": manual_value, "source": "manual"}
                            },
                        },
                        "node_id": "ANALYSIS-1",
                    },
                )

            self.assertEqual(third_response.status_code, 200, third_response.text)
            third = third_response.json()
            self.assertEqual(third["data"]["main_image_analysis"], expected_main)
            self.assertIn(manual_path, second["protected_manual_paths"])
            self.assertIn(manual_path, third["protected_manual_paths"])
            self.assertEqual(
                {item["fact_id"] for item in third["data"]["facts"]},
                {"FACT-PACK", "FACT-DETAIL"},
            )
            self.assertEqual(
                {item["claim_id"] for item in third["data"]["page_claims"]},
                {"CLAIM-PORTABLE", "CLAIM-REVIEW"},
            )
            batches = third["data"]["analysis_batches"]
            self.assertEqual(len(batches), 3)
            self.assertEqual(
                [item["source_refs"] for item in batches],
                [["MAIN-1"], ["DETAIL-1"], ["REVIEW-1"]],
            )
            self.assertEqual(batches[0]["batch_id"], first["data"]["analysis_batches"][0]["batch_id"])
            self.assertEqual(batches[0]["batch_summary"], first["data"]["analysis_batches"][0]["batch_summary"])


class SaimaMainImageFrontendTests(unittest.TestCase):
    def test_document_card_prefers_batch_summary_and_four_sections_over_raw_markdown_json(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js is required for the frontend summary regression test")
        script = "require(" + json.dumps(str(MODULE_PATH)) + ");\n" + r"""
const api = globalThis.SaimaManualWorkflow;
const documentNode = api.createDocumentNode({
  title: '我品产品介绍文档',
  markdown: '# 我品产品介绍\n\n## product\n\n{"brand":"RAW-BRAND-MUST-NOT-SHOW"}',
  structured: {
    batch_summary: '本批已完成我品主图四区分析。',
    main_image_analysis: {
      content_summary: '主图内容：蓝白盒装产品居中展示。',
      images: [{asset_id:'MAIN-1', content_summary:'蓝白盒装', visual_style:{palette:['蓝','白']}}],
      selling_point_summary: '页面卖点：便携和规格清晰。',
      selling_point_ids: ['CLAIM-1'],
      visual_style_summary: {
        palette:['蓝','白'], lighting:'明亮', background:'渐变', composition:'居中',
        product_ratio:'中等', typography:'粗体', info_components:['标题','卖点卡']
      },
      product_basics_summary: '产品基础知识：品牌、品名和盒装形态待复核。',
      product_fact_ids: ['FACT-1'],
      evidence_boundary: '仅为页面观察。',
      source_refs: ['MAIN-1']
    },
    analysis_batches: [{batch_id:'B1'}]
  },
  evidence_refs: ['MAIN-1'],
  version: 1
});
const html = api.renderNodeBodyHtml(documentNode);
for (const expected of [
  '本批已完成我品主图四区分析',
  '主图内容',
  '页面卖点',
  '视觉风格',
  '产品基础知识'
]) {
  if (!html.includes(expected)) throw new Error('missing card section: ' + expected + '\n' + html);
}
if (html.includes('RAW-BRAND-MUST-NOT-SHOW')) throw new Error('raw markdown JSON leaked into summary card');
"""
        result = subprocess.run(
            [node, "-e", script],
            cwd=str(MODULE_PATH.parent),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)


if __name__ == "__main__":
    unittest.main()
