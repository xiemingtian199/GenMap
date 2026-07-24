import base64
import io
import json
import shutil
import unittest
import uuid
import zipfile
from contextlib import contextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

import saima_api
import saima_workflow as workflow


TEST_TEMP_BASE = Path(__file__).resolve().parent / "fixtures" / "saima_manual_runtime"
TEST_TEMP_BASE.mkdir(parents=True, exist_ok=True)

@contextmanager
def _test_directory():
    path = TEST_TEMP_BASE / f"case-{uuid.uuid4().hex}"
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)
    try:
        yield str(path)
    finally:
        shutil.rmtree(path, ignore_errors=True)



async def _unused_image(_payload):
    raise AssertionError("manual material analysis must not call the image-generation provider")


def _write_docx(path: Path, paragraphs):
    body = "".join(
        '<w:p><w:r><w:t>{}</w:t></w:r></w:p>'.format(text)
        for text in paragraphs
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", document)


class _RecordingLLM:
    def __init__(self, response=None, error=None):
        self.calls = []
        self.response = response or {
            "text": json.dumps(
                {
                    "data": {
                        "product": {"name": "测试产品"},
                        "facts": [
                            {
                                "fact_id": "F1",
                                "statement": "完整行事实",
                                "evidence_refs": ["OWN-XLSX", "MADE-UP"],
                                "verification_status": "verified",
                            }
                        ],
                        "gaps": [],
                    },
                    "markdown": "# 我品产品介绍\n\n待复核。",
                },
                ensure_ascii=False,
            ),
            "model": "fake-manual-model",
        }
        self.error = error

    async def __call__(self, payload):
        self.calls.append(payload)
        if self.error:
            raise self.error
        return self.response


class SaimaManualAnalysisTests(unittest.TestCase):
    def _app(self, root: Path, llm):
        app = FastAPI()
        store = workflow.AtomicJSONRunStore(root / "runs.json")
        app.include_router(
            saima_api.build_router(
                workflow=workflow,
                run_store=store,
                output_dir=str(root / "output"),
                llm_callback=llm,
                image_callback=_unused_image,
            )
        )
        return app

    def test_upload_metadata_covers_word_excel_pdf_images_and_legacy_warning(self):
        with _test_directory() as temporary:
            root = Path(temporary)
            llm = _RecordingLLM()
            app = self._app(root, llm)
            with TestClient(app) as client:
                doc = client.post(
                    "/api/saima/supplements",
                    files={"files": ("说明书.doc", b"legacy", "application/msword")},
                )
                xlsx = client.post(
                    "/api/saima/supplements",
                    files={"files": ("市场.xlsx", b"zip-placeholder", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                )
                image_stream = Path(root / "input.png")
                Image.new("RGB", (32, 24), "white").save(image_stream)
                image = client.post(
                    "/api/saima/supplements",
                    files={"files": ("主图.png", image_stream.read_bytes(), "image/png")},
                )
                rejected = client.post(
                    "/api/saima/supplements",
                    files={"files": ("脚本.exe", b"no", "application/octet-stream")},
                )

            self.assertEqual(doc.status_code, 200, doc.text)
            legacy = doc.json()["files"][0]
            self.assertEqual(legacy["file_family"], "word")
            self.assertEqual(legacy["conversion_status"], "needs_conversion")
            self.assertFalse(legacy["analysis_supported"])
            self.assertEqual(xlsx.status_code, 200, xlsx.text)
            self.assertEqual(xlsx.json()["files"][0]["file_family"], "spreadsheet")
            self.assertEqual(image.status_code, 200, image.text)
            self.assertEqual(image.json()["files"][0]["image_width"], 32)
            self.assertEqual(rejected.status_code, 415, rejected.text)
            self.assertEqual(llm.calls, [])

    def test_product_profile_reads_complete_excel_and_excludes_competitor_fact_source(self):
        with _test_directory() as temporary:
            root = Path(temporary)
            output = root / "output"
            output.mkdir(parents=True)
            workbook = output / "product.xlsx"
            workflow._write_xlsx(
                workbook,
                [("产品", [["字段", "值"], ["产品名", "测试产品"], ["最后一行", "FULL_ROW_MARKER"]])],
            )
            competitor = output / "competitor.txt"
            competitor.write_text("COMPETITOR_SECRET", encoding="utf-8")
            llm = _RecordingLLM()
            app = self._app(root, llm)
            request = {
                "operation": "product_profile",
                "inputs": [
                    {
                        "type": "group",
                        "data": {
                            "saimaGroupKind": "self_listing",
                            "items": [
                                {"asset_id": "OWN-XLSX", "name": workbook.name, "absolute_path": str(workbook)}
                            ],
                        },
                    },
                    {
                        "asset_id": "COMP-1",
                        "name": competitor.name,
                        "absolute_path": str(competitor),
                        "owner": "competitor",
                    },
                ],
                "provider": "fake",
                "model": "fake-model",
            }
            with TestClient(app) as client:
                response = client.post("/api/saima/manual-analysis", json=request)

            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(len(llm.calls), 1)
            sent = llm.calls[0]
            self.assertIn("FULL_ROW_MARKER", sent["message"])
            self.assertNotIn("COMPETITOR_SECRET", sent["message"])
            self.assertEqual(sent["provider"], "fake")
            result = response.json()
            self.assertEqual(result["operation"], "product_profile")
            self.assertTrue(result["requires_manual_acceptance"])
            self.assertEqual(result["data"]["facts"][0]["verification_status"], "pending_review")
            self.assertEqual(result["data"]["facts"][0]["evidence_refs"], ["OWN-XLSX"])
            self.assertTrue(result["conversion_records"][0]["full_rows"])
            self.assertTrue(any("排除竞品" in warning for warning in result["warnings"]))
            self.assertTrue(any("未连接的证据" in warning for warning in result["warnings"]))

    def test_product_profile_accepts_null_current_document_for_first_analysis(self):
        with _test_directory() as temporary:
            root = Path(temporary)
            output = root / "output"
            output.mkdir(parents=True)
            main_image = output / "main.png"
            Image.new("RGB", (64, 64), "white").save(main_image)
            llm = _RecordingLLM()
            app = self._app(root, llm)

            with TestClient(app) as client:
                response = client.post(
                    "/api/saima/manual-analysis",
                    json={
                        "operation": "product_profile",
                        "inputs": [
                            {
                                "asset_id": "MAIN-IMAGE-1",
                                "name": main_image.name,
                                "absolute_path": str(main_image),
                                "owner": "self",
                            }
                        ],
                        "current_document": None,
                        "provider": "fake",
                        "model": "fake-model",
                    },
                )

            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(len(llm.calls), 1)
            sent = json.loads(llm.calls[0]["message"])
            self.assertEqual(sent["current_document"], {})
    def test_enrichment_alias_extracts_docx_and_preserves_manual_override(self):
        with _test_directory() as temporary:
            root = Path(temporary)
            output = root / "output"
            output.mkdir(parents=True)
            docx = output / "注册证.docx"
            _write_docx(docx, ["医疗器械注册证", "型号：ABC-01"])
            llm = _RecordingLLM(
                {
                    "text": json.dumps(
                        {
                            "data": {
                                "product": {"name": "AI 覆盖名", "model": "ABC-01"},
                                "facts": [
                                    {
                                        "field": "model",
                                        "statement": "型号 ABC-01",
                                        "evidence_refs": ["CERT-1"],
                                    }
                                ],
                            }
                        },
                        ensure_ascii=False,
                    ),
                    "model": "fake-enrich",
                }
            )
            app = self._app(root, llm)
            current = {
                "revision": 3,
                "data": {"product": {"name": "人工产品名", "brand": "恒品"}, "facts": []},
                "manualOverrides": {
                    "data.product.name": {"value": "人工产品名", "source": "manual"}
                },
            }
            with TestClient(app) as client:
                response = client.post(
                    "/api/saima/manual-analysis",
                    json={
                        "operation": "product_enrichment",
                        "inputs": [
                            {
                                "asset_id": "CERT-1",
                                "absolute_path": str(docx),
                                "name": docx.name,
                                "owner": "self",
                                "document_type": "registration_certificate",
                            }
                        ],
                        "current_document": current,
                        "revision": 3,
                    },
                )

            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn("医疗器械注册证", llm.calls[0]["message"])
            result = response.json()
            self.assertEqual(result["operation"], "product_profile_enrich")
            self.assertEqual(result["revision"], 4)
            self.assertEqual(result["data"]["product"]["name"], "人工产品名")
            self.assertEqual(result["data"]["product"]["brand"], "恒品")
            self.assertIn("data.product.name", result["protected_manual_paths"])
            self.assertTrue(any("确定性生成" in warning for warning in result["warnings"]))

    def test_canvas_document_structured_shapes_are_enrichment_baselines(self):
        with _test_directory() as temporary:
            root = Path(temporary)
            output = root / "output"
            output.mkdir(parents=True)
            evidence = output / "补充证据.txt"
            evidence.write_text("补充型号：MODEL-2", encoding="utf-8")
            llm = _RecordingLLM(
                {
                    "text": json.dumps(
                        {
                            "data": {
                                "product": {"name": "AI 试图覆盖", "model": "MODEL-2"},
                                "facts": [
                                    {
                                        "field": "model",
                                        "statement": "补充型号 MODEL-2",
                                        "evidence_refs": ["EVIDENCE-2"],
                                    }
                                ],
                            }
                        },
                        ensure_ascii=False,
                    ),
                    "model": "fake-canvas-document",
                }
            )
            app = self._app(root, llm)
            cases = [
                (
                    "direct_structured_top_override",
                    {
                        "id": "document-direct",
                        "type": "saima-document",
                        "revision": 8,
                        "structured": {
                            "product": {"name": "人工直连名称", "brand": "恒品"},
                            "facts": [],
                        },
                        "markdown": "# 旧展示稿",
                        "manualOverrides": {
                            "data.structured.product.name": {
                                "value": "人工直连名称",
                                "source": "manual",
                            }
                        },
                    },
                    "人工直连名称",
                    9,
                    "data.structured.product.name",
                ),
                (
                    "nested_document_node_override",
                    {
                        "id": "document-nested",
                        "type": "saima-document",
                        "revision": 11,
                        "document": {
                            "structured": {
                                "product": {"name": "嵌套人工名称", "brand": "恒品"},
                                "facts": [],
                            },
                            "markdown": "# 嵌套旧展示稿",
                        },
                        "node": {
                            "revision": 4,
                            "manualOverrides": {
                                "document.structured.product.name": {
                                    "value": "嵌套人工名称",
                                    "source": "manual",
                                }
                            },
                        },
                    },
                    "嵌套人工名称",
                    12,
                    "document.structured.product.name",
                ),
            ]
            with TestClient(app) as client:
                for label, current, expected_name, expected_revision, protected_path in cases:
                    with self.subTest(label=label):
                        response = client.post(
                            "/api/saima/manual-analysis",
                            json={
                                "operation": "product_profile_enrich",
                                "inputs": [
                                    {
                                        "asset_id": "EVIDENCE-2",
                                        "absolute_path": str(evidence),
                                        "owner": "self",
                                    }
                                ],
                                "current_document": current,
                            },
                        )
                        self.assertEqual(response.status_code, 200, response.text)
                        result = response.json()
                        self.assertEqual(result["revision"], expected_revision)
                        self.assertEqual(result["data"]["product"]["name"], expected_name)
                        self.assertEqual(result["data"]["product"]["brand"], "恒品")
                        self.assertIn(protected_path, result["protected_manual_paths"])
                        self.assertEqual(result["diff"]["before"], current.get("structured") or current["document"]["structured"])
                        self.assertNotIn("markdown", result["diff"]["before"])
                        self.assertNotIn("revision", result["diff"]["before"])

    def test_visual_analysis_sends_connected_images_in_order(self):
        with _test_directory() as temporary:
            root = Path(temporary)
            output = root / "output"
            output.mkdir(parents=True)
            first = output / "search-1.png"
            second = output / "search-2.jpg"
            Image.new("RGB", (40, 40), "red").save(first)
            Image.new("RGB", (50, 30), "blue").save(second)
            llm = _RecordingLLM(
                {
                    "text": json.dumps(
                        {
                            "data": {"style_clusters": [], "source_refs": ["VIS-1", "VIS-2"]},
                            "markdown": "# 视觉分析",
                        },
                        ensure_ascii=False,
                    ),
                    "model": "vision-fake",
                }
            )
            app = self._app(root, llm)
            with TestClient(app) as client:
                response = client.post(
                    "/api/saima/manual-analysis",
                    json={
                        "operation": "visual_style_analysis",
                        "inputs": [
                            {"asset_id": "VIS-1", "absolute_path": str(first), "owner": "market"},
                            {"asset_id": "VIS-2", "absolute_path": str(second), "owner": "market"},
                        ],
                    },
                )

            self.assertEqual(response.status_code, 200, response.text)
            provider_images = llm.calls[0]["images"]
            self.assertEqual(len(provider_images), 2)
            self.assertTrue(all(item.startswith("data:image/") for item in provider_images))
            decoded_sizes = []
            for item in provider_images:
                encoded = item.split(",", 1)[1]
                with Image.open(io.BytesIO(base64.b64decode(encoded))) as decoded:
                    decoded.load()
                    decoded_sizes.append(decoded.size)
            self.assertEqual(decoded_sizes, [(40, 40), (50, 30)])
            sent_message = json.loads(llm.calls[0]["message"])
            self.assertEqual(
                [item["asset_id"] for item in sent_message["selected_sources"]],
                ["VIS-1", "VIS-2"],
            )
            self.assertNotIn(str(first), json.dumps(llm.calls[0], ensure_ascii=False))
            self.assertNotIn(str(second), json.dumps(llm.calls[0], ensure_ascii=False))
            self.assertEqual(response.json()["image_count"], 2)

    def test_provider_image_limit_and_corrupt_image_stop_before_llm(self):
        with _test_directory() as temporary:
            root = Path(temporary)
            output = root / "output"
            output.mkdir(parents=True)
            images = []
            for index in range(saima_api.saima_manual.MAX_PROVIDER_IMAGES + 1):
                path = output / f"batch-{index + 1}.png"
                Image.new("RGB", (16, 16), (index, 0, 0)).save(path)
                images.append(
                    {
                        "asset_id": f"LIMIT-{index + 1}",
                        "absolute_path": str(path),
                        "owner": "market",
                    }
                )
            llm = _RecordingLLM()
            app = self._app(root, llm)
            with TestClient(app) as client:
                too_many = client.post(
                    "/api/saima/manual-analysis",
                    json={"operation": "visual_style_analysis", "inputs": images},
                )
            self.assertEqual(too_many.status_code, 413, too_many.text)
            self.assertIn("拆分", too_many.text)
            self.assertEqual(llm.calls, [])

            corrupt = output / "损坏图片.png"
            corrupt.write_bytes(b"not-an-image")
            with TestClient(app) as client:
                broken = client.post(
                    "/api/saima/manual-analysis",
                    json={
                        "operation": "visual_style_analysis",
                        "inputs": [
                            {
                                "asset_id": "BROKEN-1",
                                "name": corrupt.name,
                                "absolute_path": str(corrupt),
                                "owner": "market",
                            }
                        ],
                    },
                )
            self.assertEqual(broken.status_code, 422, broken.text)
            self.assertIn("图片", broken.text)
            self.assertEqual(llm.calls, [])
    def test_outside_path_legacy_only_and_invalid_provider_json_fail_clearly(self):
        with _test_directory() as temporary:
            root = Path(temporary)
            output = root / "output"
            output.mkdir(parents=True)
            outside = root / "outside.txt"
            outside.write_text("outside", encoding="utf-8")
            legacy = output / "legacy.xls"
            legacy.write_bytes(b"legacy")
            valid = output / "valid.txt"
            valid.write_text("own fact", encoding="utf-8")
            llm = _RecordingLLM({"text": "not-json", "model": "broken"})
            app = self._app(root, llm)
            with TestClient(app) as client:
                forbidden = client.post(
                    "/api/saima/manual-analysis",
                    json={"operation": "competitor_analysis", "inputs": [{"absolute_path": str(outside)}]},
                )
                legacy_response = client.post(
                    "/api/saima/manual-analysis",
                    json={"operation": "competitor_analysis", "inputs": [{"absolute_path": str(legacy)}]},
                )
                invalid = client.post(
                    "/api/saima/manual-analysis",
                    json={
                        "operation": "competitor_analysis",
                        "inputs": [{"asset_id": "C1", "absolute_path": str(valid), "owner": "competitor"}],
                    },
                )

            self.assertEqual(forbidden.status_code, 403, forbidden.text)
            self.assertIn("不在允许", forbidden.text)
            self.assertEqual(legacy_response.status_code, 422, legacy_response.text)
            self.assertIn("DOCX/XLSX", legacy_response.text)
            self.assertEqual(invalid.status_code, 422, invalid.text)
            self.assertIn("符合当前赛马节点结构的 JSON", invalid.text)
            self.assertEqual(len(llm.calls), 1)


if __name__ == "__main__":
    unittest.main()
