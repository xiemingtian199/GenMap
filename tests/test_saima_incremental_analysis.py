import json
import re
import shutil
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

import saima_api
import saima_workflow as workflow


TEST_TEMP_BASE = Path(__file__).resolve().parent / "fixtures" / "saima_incremental_runtime"
CANVAS_JS = Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js"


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
    raise AssertionError("incremental product analysis must not call image generation")


class _SequenceLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def __call__(self, payload):
        self.calls.append(payload)
        if not self.responses:
            raise AssertionError("unexpected extra LLM call")
        return {
            "text": json.dumps(self.responses.pop(0), ensure_ascii=False),
            "model": "fake-incremental-model",
        }


class SaimaIncrementalAnalysisTests(unittest.TestCase):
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

    def test_product_profile_merges_two_current_batches_without_losing_first_facts(self):
        responses = [
            {
                "data": {
                    "document_type": "product_profile",
                    "batch_summary": "本批只总结主图。",
                    "next_input_suggestions": ["可补充详情页素材"],
                    "product": {"name": "渐进分析测试产品"},
                    "facts": [
                        {
                            "fact_id": "FACT-MAIN",
                            "statement": "主图可见蓝色包装。",
                            "evidence_refs": ["SOURCE-MAIN"],
                            "verification_status": "pending_review",
                        }
                    ],
                    "gaps": ["本批未提供详情页"],
                },
                "markdown": "# 第一批：主图\n",
            },
            {
                "data": {
                    "document_type": "product_profile",
                    "batch_summary": "本批只总结详情页。",
                    "next_input_suggestions": ["可补充评论素材"],
                    "facts": [
                        {
                            "fact_id": "FACT-DETAIL",
                            "statement": "详情页展示便携使用场景。",
                            "evidence_refs": ["SOURCE-DETAIL"],
                            "verification_status": "pending_review",
                        }
                    ],
                    "gaps": ["本批未提供评论"],
                },
                "markdown": "# 第二批：详情页\n",
            },
        ]

        with _test_directory() as root:
            output = root / "output"
            output.mkdir(parents=True)
            main_source = output / "主图批次.txt"
            detail_source = output / "详情批次.txt"
            main_source.write_text("第一批仅包含主图观察", encoding="utf-8")
            detail_source.write_text("第二批仅包含详情页观察", encoding="utf-8")
            llm = _SequenceLLM(responses)
            app = self._app(root, llm)

            with TestClient(app) as client:
                first_response = client.post(
                    "/api/saima/manual-analysis",
                    json={
                        "operation": "product_profile",
                        "inputs": [
                            {
                                "asset_id": "SOURCE-MAIN",
                                "name": main_source.name,
                                "absolute_path": str(main_source),
                                "owner": "self",
                            }
                        ],
                        "provider": "fake",
                        "model": "fake-model",
                    },
                )
                self.assertEqual(first_response.status_code, 200, first_response.text)
                first = first_response.json()

                second_response = client.post(
                    "/api/saima/manual-analysis",
                    json={
                        "operation": "product_profile",
                        "inputs": [
                            {
                                "asset_id": "SOURCE-DETAIL",
                                "name": detail_source.name,
                                "absolute_path": str(detail_source),
                                "owner": "self",
                            }
                        ],
                        "current_document": {
                            "data": first["data"],
                            "revision": first["revision"],
                        },
                        "provider": "fake",
                        "model": "fake-model",
                    },
                )

            self.assertEqual(second_response.status_code, 200, second_response.text)
            second = second_response.json()
            self.assertEqual(len(llm.calls), 2)

            second_prompt = json.loads(llm.calls[1]["message"])
            self.assertEqual(
                second_prompt["analysis_scope"]["source_refs"],
                ["SOURCE-DETAIL"],
            )
            self.assertEqual(
                [source["asset_id"] for source in second_prompt["selected_sources"]],
                ["SOURCE-DETAIL"],
            )
            self.assertNotIn("SOURCE-MAIN", second_prompt["analysis_scope"]["source_refs"])
            self.assertEqual(
                second_prompt["current_document"]["facts"][0]["fact_id"],
                "FACT-MAIN",
            )

            facts = {fact["fact_id"]: fact for fact in second["data"]["facts"]}
            self.assertEqual(set(facts), {"FACT-MAIN", "FACT-DETAIL"})
            self.assertEqual(facts["FACT-MAIN"]["evidence_refs"], ["SOURCE-MAIN"])
            self.assertEqual(facts["FACT-DETAIL"]["evidence_refs"], ["SOURCE-DETAIL"])

            batches = second["data"]["analysis_batches"]
            self.assertEqual(len(batches), 2)
            self.assertEqual(batches[0]["source_refs"], ["SOURCE-MAIN"])
            self.assertEqual(batches[1]["source_refs"], ["SOURCE-DETAIL"])
            self.assertTrue(second["requires_manual_acceptance"])
            self.assertEqual(second["diff"]["before"], first["data"])

    def test_canvas_passes_connected_document_as_current_document_before_analysis(self):
        source = CANVAS_JS.read_text(encoding="utf-8")
        match = re.search(
            r"async function runSaimaManualAnalysis\(node\)\{(?P<body>.*?)\n\}\n\nasync function enrichSaimaManualDocument",
            source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(match, "runSaimaManualAnalysis function was not found")
        body = match.group("body")

        target_lookup = "saimaManualConnectedDocument(node.id)"
        run_call = "manual.runAnalysis(node"
        self.assertIn(target_lookup, body)
        self.assertIn(run_call, body)
        self.assertLess(
            body.index(target_lookup),
            body.index(run_call),
            "connected document must be resolved before the analysis request",
        )
        self.assertRegex(
            body,
            r"currentDocument\s*:\s*(?:target\s*\?\s*)?manual\.currentDocumentPayload\s*\(\s*target\s*\)",
            "the connected document payload must be sent as currentDocument",
        )


if __name__ == "__main__":
    unittest.main()
