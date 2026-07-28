import shutil
import unittest
from unittest.mock import patch
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
import httpx

import main


FIXTURE_ROOT = Path(__file__).resolve().parent / "fixtures" / "canvas_regression"


class CanvasWorkflowRegressionTests(unittest.TestCase):
    def setUp(self):
        if FIXTURE_ROOT.exists():
            shutil.rmtree(FIXTURE_ROOT)
        (FIXTURE_ROOT / "canvases").mkdir(parents=True)
        self._tick = 1_800_000_000_000
        self.patches = [
            mock.patch.object(main, "CANVAS_DIR", str(FIXTURE_ROOT / "canvases")),
            mock.patch.object(main, "PROJECTS_PATH", str(FIXTURE_ROOT / "projects.json")),
            mock.patch.object(main, "now_ms", side_effect=self._now_ms),
        ]
        for patcher in self.patches:
            patcher.start()
        self.client = TestClient(main.app)

    def tearDown(self):
        self.client.close()
        for patcher in reversed(self.patches):
            patcher.stop()
        if FIXTURE_ROOT.exists():
            shutil.rmtree(FIXTURE_ROOT)

    def _now_ms(self):
        self._tick += 1
        return self._tick

    def _create(self, **payload):
        response = self.client.post("/api/canvases", json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["canvas"]

    def _save(self, canvas_id, base_updated_at, **overrides):
        body = {
            "title": "saved",
            "icon": "layers",
            "nodes": [],
            "connections": [],
            "viewport": {"x": 0, "y": 0, "scale": 1},
            "logs": [],
            "client_id": "test-client",
            "base_updated_at": base_updated_at,
        }
        body.update(overrides)
        return self.client.put(f"/api/canvases/{canvas_id}", json=body)

    def test_saima_settings_persist_and_missing_settings_does_not_clear(self):
        canvas = self._create(title="saima", kind="classic", workflow="saima-v1")
        canvas_id = canvas["id"]
        self.assertEqual(canvas["settings"]["workflow"], "saima-v1")
        self.assertTrue(canvas["settings"]["saimaManualMode"])
        self.assertEqual(canvas["settings"]["interactionMode"], "manual-wiring")
        self.assertTrue(canvas["settings"]["saimaTemplateInitialized"])
        self.assertEqual(canvas["nodes"], [])

        response = self._save(
            canvas_id,
            canvas["updated_at"],
            settings={"workflow": "saima-v1", "productRoot": "E:/product"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        saved = response.json()["canvas"]

        legacy = self._save(canvas_id, saved["updated_at"], title="legacy-client")
        self.assertEqual(legacy.status_code, 200, legacy.text)
        loaded = self.client.get(f"/api/canvases/{canvas_id}").json()["canvas"]
        self.assertEqual(loaded["settings"]["workflow"], "saima-v1")
        self.assertEqual(loaded["settings"]["productRoot"], "E:/product")

    def test_touch_does_not_advance_content_revision(self):
        canvas = self._create(title="opened", kind="classic")
        original_revision = canvas["updated_at"]

        touched = self.client.post(f"/api/canvases/{canvas['id']}/touch")
        self.assertEqual(touched.status_code, 200, touched.text)
        self.assertEqual(touched.json()["updated_at"], original_revision)

        saved = self._save(canvas["id"], original_revision, title="saved-after-open")
        self.assertEqual(saved.status_code, 200, saved.text)
    def test_conflict_rejects_stale_payload_without_overwriting_remote(self):
        canvas = self._create(title="base", kind="classic", workflow="saima-v1")
        stale_base = canvas["updated_at"]
        remote = self._save(
            canvas["id"],
            stale_base,
            title="remote-version",
            settings={"workflow": "saima-v1"},
        )
        self.assertEqual(remote.status_code, 200, remote.text)

        conflict = self._save(
            canvas["id"],
            stale_base,
            title="stale-local-version",
            settings={"workflow": "saima-v1"},
        )
        self.assertEqual(conflict.status_code, 409, conflict.text)
        loaded = self.client.get(f"/api/canvases/{canvas['id']}").json()["canvas"]
        self.assertEqual(loaded["title"], "remote-version")

    def test_manual_saima_nodes_and_semantic_edges_round_trip(self):
        canvas = self._create(title="manual-saima", kind="classic", workflow="saima-v1")
        asset = {
            "id": "asset-1",
            "type": "saima-form",
            "stage": "manual-asset",
            "status": "review",
            "data": {"manualKind": "asset", "asset": {"asset_id": "a-1", "owner": "self"}},
        }
        analysis = {
            "id": "analysis-1",
            "type": "saima-transform",
            "stage": "product-profile-analysis",
            "status": "empty",
            "data": {"manualKind": "analysis", "manualOperation": "product_profile"},
        }
        edge = {
            "id": "edge-1",
            "from": "asset-1",
            "to": "analysis-1",
            "channel": "saima",
            "relation": "supports",
        }
        response = self._save(
            canvas["id"],
            canvas["updated_at"],
            nodes=[asset, analysis],
            connections=[edge],
            settings=canvas["settings"],
        )
        self.assertEqual(response.status_code, 200, response.text)
        loaded = self.client.get(f"/api/canvases/{canvas['id']}").json()["canvas"]
        self.assertEqual(loaded["nodes"][0]["data"]["manualKind"], "asset")
        self.assertEqual(loaded["nodes"][1]["data"]["manualOperation"], "product_profile")
        self.assertEqual(loaded["connections"], [edge])
        self.assertTrue(loaded["settings"]["saimaManualMode"])
    def test_connect_error_detail_is_actionable_when_exception_text_is_empty(self):
        detail = main.network_error_detail(httpx.ConnectError(""))
        self.assertIn("ConnectError", detail)
        self.assertIn("连接建立失败", detail)

    def test_custom_api_uses_active_windows_system_proxy(self):
        with patch.object(main, "windows_system_http_proxy_url", return_value="http://127.0.0.1:17891"):
            self.assertEqual(
                main.api_provider_httpx_options({"id": "custom-api"}),
                {"trust_env": False, "proxy": "http://127.0.0.1:17891"},
            )

    def test_custom_api_does_not_inherit_environment_proxy_without_active_system_proxy(self):
        with patch.object(main, "windows_system_http_proxy_url", return_value=""):
            self.assertEqual(main.api_provider_httpx_options({"id": "custom-api"}), {"trust_env": False})

    def test_custom_api_explicit_direct_setting_overrides_system_proxy(self):
        with patch.object(main, "windows_system_http_proxy_url", return_value="http://127.0.0.1:17891"):
            self.assertEqual(
                main.api_provider_httpx_options({"id": "custom-api", "use_environment_proxy": False}),
                {"trust_env": False},
            )

    def test_legacy_classic_and_smart_canvas_still_work(self):
        classic = self._create(title="classic", kind="classic")
        smart = self._create(title="smart", kind="smart")
        self.assertEqual(classic["kind"], "classic")
        self.assertEqual(classic["settings"], {})
        self.assertEqual(smart["kind"], "smart")
        self.assertEqual(self.client.get("/static/canvas.html").status_code, 200)
        self.assertEqual(self.client.get("/static/smart-canvas.html").status_code, 200)

    def test_creation_preserves_selected_group_and_workflow_type(self):
        project_response = self.client.post("/api/projects", json={"name": "策略分组"})
        self.assertEqual(project_response.status_code, 200, project_response.text)
        project_id = project_response.json()["project"]["id"]

        smart = self._create(title="智能分析", kind="smart", project=project_id)
        opportunity = self._create(
            title="产品机会研究",
            kind="classic",
            workflow="product-opportunity-v1",
            project=project_id,
        )

        self.assertEqual(smart["project"], project_id)
        self.assertEqual(smart["kind"], "smart")
        self.assertEqual(opportunity["project"], project_id)
        self.assertEqual(opportunity["kind"], "classic")
        self.assertEqual(opportunity["settings"]["workflow"], "product-opportunity-v1")


    def test_product_opportunity_canvas_starts_with_standard_profile_and_task_zone(self):
        canvas = self._create(title="商品页面", kind="classic", workflow="product-opportunity-v1")
        nodes = canvas["nodes"]
        profile = next(node for node in nodes if node["data"]["opportunityKind"] == "product_profile")
        task_groups = [node for node in nodes if node["data"]["opportunityKind"] == "task_group"]
        tasks = [node for node in nodes if node["data"]["opportunityKind"] == "image_task"]

        self.assertTrue(profile["data"]["standard"])
        self.assertEqual(profile["data"]["basic"]["platform"], "天猫")
        self.assertEqual([group["data"]["categoryType"] for group in task_groups], ["main", "sku", "detail"])
        self.assertTrue(all(group["data"]["createdTaskIds"] == [] for group in task_groups))
        self.assertEqual(tasks, [])
        self.assertEqual(canvas["settings"]["productProfileTaskMode"], "category")
        self.assertTrue(canvas["settings"]["productProfileV12Initialized"])
class CanvasCreateFlowStaticTests(unittest.TestCase):
    def test_v12_product_profile_frontend_has_profile_tasks_and_preview_hooks(self):
        root = Path(__file__).resolve().parents[1]
        workflow_source = (root / "static" / "js" / "opportunity-workflow.js").read_text(encoding="utf-8")
        canvas_source = (root / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        self.assertIn("product_profile", workflow_source)
        self.assertIn("renderProductProfile", workflow_source)
        self.assertIn("addOpportunityImageTaskFromGroup", canvas_source)
        self.assertIn("renderOpportunityTmallPreview", canvas_source)
        self.assertIn("product-document-summary", canvas_source)
    def test_markdown_asset_cards_have_preview_and_rich_text_reader_hooks(self):
        root = Path(__file__).resolve().parents[1]
        workflow_source = (root / "static" / "js" / "opportunity-workflow.js").read_text(encoding="utf-8")
        canvas_source = (root / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        css_source = (root / "static" / "css" / "canvas.css").read_text(encoding="utf-8")
        self.assertIn("function isMarkdownAsset", workflow_source)
        self.assertIn("renderMarkdownAssetPreview", workflow_source)
        self.assertIn("onOpenMarkdownAssetReader", workflow_source)
        self.assertIn("function opportunityMarkdownPreviewState", canvas_source)
        self.assertIn("function openOpportunityMarkdownAssetReader", canvas_source)
        self.assertIn("function opportunityMarkdownReaderState", canvas_source)
        self.assertIn("function extractProductProfileSourceSuggestions", canvas_source)
        self.assertIn("profileFieldCandidateFromTable", canvas_source)
        self.assertIn("已解析（商品档案）", canvas_source)
        self.assertIn("Range:`bytes=0-${OPPORTUNITY_MARKDOWN_PREVIEW_MAX_BYTES-1}`", canvas_source)
        self.assertIn("opportunity-markdown-asset-preview", css_source)

    def test_create_form_collects_name_group_and_type_before_creating(self):
        source = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas-list.js").read_text(encoding="utf-8")
        self.assertIn("所属分组", source)
        self.assertIn("画布类型", source)
        self.assertIn("'product-opportunity'", source)
        self.assertIn("if(!name)", source)
        self.assertIn("newSaimaCanvasBtn?.addEventListener('click', () => openCreateCard(boardCenterWorld(), 'product-opportunity'));", source)
        self.assertNotIn("createSaimaCanvasOnBoard", source)



if __name__ == "__main__":
    unittest.main()
