import json
import os
import time
import types
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

import saima_api
import saima_workflow as workflow


TEST_FIXED_ROOT = Path(__file__).resolve().parent / "fixtures" / "saima_api"
os.environ["SAIMA_TEST_TMP"] = str(TEST_FIXED_ROOT)
TEST_TEMP_BASE = Path(os.environ.get("SAIMA_TEST_TMP", r"C:\tmp"))
TEST_TEMP_BASE.mkdir(parents=True, exist_ok=True)
def _clean_fixture_files():
    for name in ("runs.json", "identity.png", "\u4ea7\u54c1 \u56fe.png"):
        path = TEST_TEMP_BASE / name
        if path.exists():
            path.unlink()
    for path in TEST_TEMP_BASE.glob("saima_mock_*.png"):
        path.unlink()
    for path in (TEST_TEMP_BASE / "output").glob("saima_mock_*.png"):
        path.unlink()


class _FixedTemporaryDirectory:
    def __init__(self, **_kwargs):
        self.name = str(TEST_TEMP_BASE)

    def __enter__(self):
        _clean_fixture_files()
        return self.name

    def __exit__(self, *_args):
        _clean_fixture_files()


tempfile = types.SimpleNamespace(TemporaryDirectory=_FixedTemporaryDirectory)


async def _unused_image_provider(_payload):
    raise AssertionError("mock tests must not call a real image provider")


async def _fake_llm(_payload):
    return {"text": json.dumps({"value": "AI", "locked": "AI overwrite"}, ensure_ascii=False), "model": "fake-llm"}


def _packages(identity_path: Path):
    phase1 = {
        "schema_version": "1.0",
        "status": "confirmed",
        "product_root": str(identity_path.parent),
        "strategy_markdown": "",
        "product": {"product_id": "API-TEST", "brand": "恒品", "name": "测试产品"},
        "claims": [{"claim_id": "C001", "statement": "独立包装", "evidence_asset_ids": ["P001"]}],
        "compliance": {"forbidden": ["治疗"]},
        "visual_system": {"palette": "蓝白"},
        "assets": [
            {
                "asset_id": "P001",
                "absolute_path": str(identity_path),
                "relative_path": identity_path.name,
                "owner": "self",
                "reference_type": "identity",
                "product_form": "single_pack",
                "summary": "单包正面身份图",
                "upload_to_image_api": True,
            }
        ],
        "links": [
            {
                "link_id": "L01",
                "order": 1,
                "name": "通勤",
                "direction": "便携",
                "visual_direction": "办公室午休，冷白侧光，蓝白信息卡",
                "hypothesis": {
                    "persona": "注重整洁的通勤人群",
                    "state": "时间紧张",
                    "scene": "办公室午休",
                    "trigger": "临时见客户",
                    "job": "快速整理个人状态",
                    "risk": "使用麻烦",
                    "acceptable_price": "日用可接受价格",
                    "solution": "便携易用的解决方案",
                },
            }
        ],
        "tasks": [
            {
                "task_id": "L01-M01",
                "link_id": "L01",
                "type": "main",
                "sequence": 1,
                "dimensions": "256x256",
                "product_form": "single_pack",
                "identity_asset_id": "P001",
                "reference_asset_ids": ["P001"],
                "reference_bindings": [
                    {"asset_id": "P001", "purpose": "产品身份基准", "include_in_api": True}
                ],
                "visual_brief": "单包产品居中，保留品牌和包装结构。",
            }
        ],
        "stage2_contract": {"forbidden_visible_terms": ["需人工复核"]},
    }
    phase2 = {
        "schema_version": "1.0",
        "handoff_source": "phase1_handoff.json",
        "tasks": [
            {
                "task_id": "L01-M01",
                "visible_copy": {"headline": "随身轻松用"},
                "prompt_delta": {"composition": "产品居中，左上标题"},
                "review_notes": [],
                "prompt_revision": 3,
            }
        ],
    }
    imported = workflow.import_saima_packages(phase1, phase2)
    for node in imported["nodes"]:
        if node["stage"] in {"materials", "product-facts", "link-hypotheses", "visual-directions", "page-tasks"}:
            node["status"] = "confirmed"
    return imported


class SaimaAPITests(unittest.TestCase):
    def _app(self, root: Path):
        store = workflow.AtomicJSONRunStore(root / "runs.json")
        app = FastAPI()
        app.include_router(
            saima_api.build_router(
                workflow=workflow,
                run_store=store,
                output_dir=str(root / "output"),
                llm_callback=_fake_llm,
                image_callback=_unused_image_provider,
            )
        )
        return app, store

    def test_scan_is_read_only_and_unclassified(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_BASE) as tmp:
            root = Path(tmp)
            source = root / "产品 图.png"
            Image.new("RGB", (20, 20), "white").save(source)
            before = source.stat()
            app, _ = self._app(root)
            with TestClient(app) as client:
                response = client.post("/api/saima/scan", json={"root": str(root)})
            self.assertEqual(response.status_code, 200, response.text)
            payload = response.json()
            self.assertTrue(payload["read_only"])
            asset = next(item for item in payload["assets"] if item["name"] == source.name)
            self.assertEqual(asset["classification"], "unclassified")
            self.assertFalse(asset["upload_to_image_api"])
            after = source.stat()
            self.assertEqual((before.st_size, before.st_mtime_ns), (after.st_size, after.st_mtime_ns))

    def test_transform_returns_diff_and_protects_manual_override(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_BASE) as tmp:
            root = Path(tmp)
            app, _ = self._app(root)
            target = {
                "id": "target",
                "type": "saima-form",
                "stage": "product_facts",
                "status": "confirmed",
                "revision": 4,
                "data": {"value": "old", "locked": "manual"},
                "manualOverrides": {
                    "data.locked": {"source": "manual", "revision": 4, "value": "manual"}
                },
            }
            with TestClient(app) as client:
                response = client.post(
                    "/api/saima/transform",
                    json={"operation": "extract_facts", "nodes": [target], "target_node": target},
                )
            self.assertEqual(response.status_code, 200, response.text)
            candidate = response.json()
            self.assertTrue(candidate["requires_manual_acceptance"])
            self.assertEqual(candidate["node"]["status"], "draft")
            self.assertEqual(candidate["node"]["revision"], 5)
            self.assertEqual(candidate["node"]["data"]["locked"], "manual")
            self.assertIn("data.locked", candidate["diff"]["protected_manual_paths"])

    def test_preview_mock_run_idempotency_and_persistence(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_BASE) as tmp:
            root = Path(tmp)
            identity = root / "identity.png"
            Image.new("RGB", (80, 120), "white").save(identity)
            imported = _packages(identity)
            app, store = self._app(root)
            request = {
                "nodes": imported["nodes"],
                "task_id": "L01-M01",
                "provider_id": "mock",
                "model": "saima-mock",
                "canvas_id": "canvas-1",
                "idempotency_key": "same-click",
                "mock": True,
            }
            with TestClient(app) as client:
                preview = client.post("/api/saima/generation/preview", json=request)
                self.assertEqual(preview.status_code, 200, preview.text)
                self.assertTrue(preview.json()["ok"], preview.text)
                first = client.post("/api/saima/generation/runs", json=request)
                self.assertEqual(first.status_code, 200, first.text)
                first_data = first.json()
                second = client.post("/api/saima/generation/runs", json=request)
                self.assertEqual(second.status_code, 200, second.text)
                self.assertTrue(second.json()["duplicate"])
                self.assertEqual(first_data["run"]["run_id"], second.json()["run"]["run_id"])
                run_id = first_data["run"]["run_id"]
                final = None
                for _ in range(30):
                    final = client.get(f"/api/saima/generation/runs/{run_id}").json()["run"]
                    if final["status"] in {"completed", "failed"}:
                        break
                    time.sleep(0.02)
            self.assertEqual(final["status"], "completed", final)
            self.assertEqual(final["product_id"], "API-TEST")
            self.assertEqual(final["link_id"], "L01")
            self.assertEqual(final["task_id"], "L01-M01")
            self.assertEqual(final["prompt_revision"], 3)
            self.assertTrue(final["result"]["images"])
            reloaded = workflow.AtomicJSONRunStore(root / "runs.json")
            self.assertEqual(reloaded.get_run(run_id)["status"], "completed")
            self.assertEqual(store.get_run(run_id)["request_id"], final["request_id"])

    def test_mock_failure_can_retry_without_real_provider(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_BASE) as tmp:
            root = Path(tmp)
            identity = root / "identity.png"
            Image.new("RGB", (80, 120), "white").save(identity)
            imported = _packages(identity)
            app, _ = self._app(root)
            request = {
                "nodes": imported["nodes"],
                "task_id": "L01-M01",
                "provider_id": "mock",
                "model": "saima-mock",
                "mock": True,
                "mock_outcome": "failure",
            }
            with TestClient(app) as client:
                created = client.post("/api/saima/generation/runs", json=request)
                self.assertEqual(created.status_code, 200, created.text)
                run_id = created.json()["run"]["run_id"]
                failed = None
                for _ in range(30):
                    failed = client.get(f"/api/saima/generation/runs/{run_id}").json()["run"]
                    if failed["status"] == "failed":
                        break
                    time.sleep(0.02)
                self.assertEqual(failed["status"], "failed", failed)
                retry = client.post(
                    f"/api/saima/generation/runs/{run_id}/retry",
                    json={"mock_outcome": "success"},
                )
                self.assertEqual(retry.status_code, 200, retry.text)
                retry_id = retry.json()["run"]["run_id"]
                completed = None
                for _ in range(30):
                    completed = client.get(f"/api/saima/generation/runs/{retry_id}").json()["run"]
                    if completed["status"] in {"completed", "failed"}:
                        break
                    time.sleep(0.02)
            self.assertEqual(completed["status"], "completed", completed)
            self.assertEqual(completed["retry_of"], run_id)


if __name__ == "__main__":
    unittest.main()
