import shutil
import unittest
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

    def test_canvas_save_is_atomic_and_leaves_no_partial_file(self):
        canvas = self._create(title="atomic-save", kind="classic")
        path = Path(main.canvas_path(canvas["id"]))
        with mock.patch.object(main.os, "replace", wraps=main.os.replace) as replace:
            response = self._save(canvas["id"], canvas["updated_at"], title="after-atomic-save")
        self.assertEqual(response.status_code, 200, response.text)
        replace.assert_called()
        self.assertTrue(path.exists())
        self.assertFalse(list(path.parent.glob(f"{canvas['id']}.*.tmp")))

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

    def test_custom_api_does_not_inherit_environment_proxy_by_default(self):
        self.assertEqual(main.api_provider_httpx_options({"id": "custom-api"}), {"trust_env": False})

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


    def test_unified_full_and_specialist_profiles_persist_without_splitting_editor(self):
        full = self._create(title="full", kind="classic", workflow="full-canvas-v1", profile="full")
        data = self._create(title="data", kind="classic", workflow="data-analysis-v1", profile="data")
        video = self._create(title="video", kind="classic", workflow="video-replication-v1", profile="video-replication")
        smart = self._create(title="smart", kind="smart", workflow="smart-media-v1", profile="smart")
        self.assertEqual(full["kind"], "classic")
        self.assertEqual(full["settings"], {"workflow": "full-canvas-v1", "canvas_profile": "full"})
        # The board renders a newly created card before it reloads from disk.
        # Keep these normalized response fields so a selected data canvas does
        # not momentarily fall back to the full-canvas card/editor.
        self.assertEqual(data["workflow"], "data-analysis-v1")
        self.assertEqual(data["profile"], "data")
        self.assertEqual(data["settings"]["canvas_profile"], "data")
        self.assertEqual(video["settings"]["canvas_profile"], "video-replication")
        self.assertEqual(smart["kind"], "smart")
        self.assertEqual(smart["settings"]["canvas_profile"], "smart")
        self.assertTrue(main.is_full_function_canvas_workflow("", "classic"))
        self.assertTrue(main.is_full_function_canvas_workflow("product-opportunity-v1", "classic"))
        self.assertTrue(main.is_full_function_canvas_workflow("full-canvas-v1", "classic"))
        self.assertTrue(main.is_full_function_canvas_workflow("data-analysis-v1", "classic"))
        self.assertTrue(main.is_full_function_canvas_workflow("video-replication-v1", "classic"))
        self.assertFalse(main.is_full_function_canvas_workflow("smart-media-v1", "smart"))

class CanvasCreateFlowStaticTests(unittest.TestCase):
    def test_create_form_collects_name_group_and_type_before_creating(self):
        source = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas-list.js").read_text(encoding="utf-8")
        self.assertIn("所属分组", source)
        self.assertIn("画布类型", source)
        self.assertIn("full-canvas-v1", source)
        self.assertIn("data-analysis-v1", source)
        self.assertIn("video-replication-v1", source)
        self.assertIn("profile: spec.profile || ''", source)
        self.assertIn("if(!name)", source)
        self.assertIn("newCanvasBtn.addEventListener('click', () => openCreateCard(boardCenterWorld()));", source)
        self.assertNotIn("createSaimaCanvasOnBoard", source)

    def test_video_breakdown_reference_lookup_handles_missing_source_node(self):
        source = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        self.assertIn("function llmInputImages(node){\n    if(!node) return [];", source)
        self.assertIn(
            "frameNode?.videoBreakdown?.productReference || (sourceNode ? videoAnalysisProductRefs(sourceNode)[0] : null)",
            source,
        )

    def test_asset_library_video_kind_is_preserved_and_repaired_on_open(self):
        source = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        self.assertIn("function createImageCardFromUrl(url, point, name='image', declaredKind='')", source)
        self.assertIn("['image','video','audio'].includes(declared)", source)
        self.assertIn("repairCanvasMediaKindsFromAssetLibrary", source)
        self.assertIn("node.mediaKind = kind;", source)
        self.assertIn("payload.name || 'asset', payload.kind || ''", source)

    def test_open_canvas_initializes_video_script_layout_migration_before_save_check(self):
        source = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        open_canvas = source.split("async function openCanvas(id){", 1)[1].split("function applyRemoteCanvasData", 1)[0]
        declaration = "const videoScriptRewriteLayoutChanged = migrateLegacyVideoScriptRewriteLayouts();"
        self.assertIn(declaration, open_canvas)
        self.assertLess(
            open_canvas.index(declaration),
            open_canvas.index("videoScriptRewriteLayoutChanged || hermesOutputMaterialChanged"),
        )

    def test_new_card_is_selected_and_delete_button_removes_card_directly(self):
        source = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        self.assertIn(
            "nodes.push(node);\n    selected.clear();\n    selected.add(node.id);\n    render();",
            source,
        )
        delete_button = source.split("function deleteNodeFromButton(id, event){", 1)[1].split("function deleteConnection", 1)[0]
        self.assertIn("deleteNode(id, event);", delete_button)
        self.assertNotIn("clearNodeContentBeforeDelete(id)", delete_button)


    def test_video_breakdown_materializes_first_frame_only_for_generation(self):
        source = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        self.assertIn("function seedanceVideoGenerationMode(node){ return 'first-frame'; }", source)
        self.assertIn("function seedanceVideoShotAnalysisFrameUrls(node){", source)
        self.assertIn("group.items=shotPlan ? [first.id,shotPlan.id,prompt.id] : [first.id,prompt.id];", source)
        self.assertIn("nodes.push(group,first,...(shotPlan ? [shotPlan] : []),prompt);", source)
        self.assertIn("[card?.first_id].forEach(frameId=>{", source)
        self.assertIn("latest.cards.flatMap(card=>[card?.first_id]).filter(Boolean);", source)
        self.assertIn("const requiresVideoFrames = isVideoAnalysis && (!isScriptRewrite || scriptPhase === 'analysis');", source)
        self.assertIn("const requestedVideoShots=Array.isArray(options.videoShots) ? options.videoShots : seedanceVideoShotManifest(node);", source)
        self.assertIn("async function runSeedanceVideoAnalysisBatches(node, input, options={})", source)
        self.assertIn("已完成的镜头会自动保留；如上游中断，可再次点击继续。", source)
        self.assertIn("String(node?.llmProvider || '').trim().toLowerCase()==='custom-api'", source)

    def test_seedance_video_shots_do_not_repeat_full_video_frames(self):
        source = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
        self.assertIn("has_explicit_video_shots", source)
        self.assertIn("for video in ([] if has_explicit_video_shots else video_inputs[:3])", source)
        self.assertIn("image_max_size = 720 if has_explicit_video_shots", source)
        self.assertNotIn("nodes.push(group,first,prompt,last);", source)
        self.assertIn("FINAL GENERATION MODE: first-frame I2V only.", main.SEEDANCE_VIDEO_BREAKDOWN_JSON_SYSTEM_PROMPT)


if __name__ == "__main__":
    def test_unified_canvas_chrome_does_not_redefine_header_renderer(self):
        source = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        self.assertIn("FULL_FUNCTION_CANVAS_WORKFLOWS", source)
        self.assertIn("canvasWorkspaceProfile", source)
        self.assertIn("const workspaceHeading=sidebar.querySelector", source)
        self.assertNotIn("renderOpportunityWorkbenchHeaderBase", source)

    unittest.main()
