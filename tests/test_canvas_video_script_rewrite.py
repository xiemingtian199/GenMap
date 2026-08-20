import unittest
from pathlib import Path

import main


class CanvasVideoScriptRewriteTests(unittest.TestCase):
    def test_rewrite_profile_uses_dedicated_schema(self):
        payload = main.CanvasLLMRequest(
            message="根据视频和我品信息改写脚本",
            analysis_profile="seedance_video_script_rewrite",
        )

        prompt = main.canvas_llm_system_prompt(payload)

        self.assertIn("own_product_script", prompt)
        self.assertIn("turnaround_prompt", prompt)
        self.assertIn("first_frame_instruction", prompt)
        self.assertIn("seedance_prompt", prompt)
        self.assertIn("product_required", prompt)

    def test_script_production_profile_uses_direct_script_schema(self):
        payload = main.CanvasLLMRequest(
            message="# S01\n角色进入展厅",
            analysis_profile="seedance_script_production",
        )

        prompt = main.canvas_llm_system_prompt(payload)

        self.assertIn("Do not analyse or imitate a source video", prompt)
        self.assertIn("turnaround_prompt", prompt)
        self.assertIn("first_frame_instruction", prompt)
        self.assertIn("seedance_prompt", prompt)

    def test_json_mode_has_a_user_visible_json_instruction(self):
        messages = [{"role": "system", "content": "Use a strict output schema."}]

        prepared = main.canvas_llm_json_mode_messages(messages)

        self.assertEqual(messages, [{"role": "system", "content": "Use a strict output schema."}])
        self.assertEqual(prepared[-1]["role"], "user")
        self.assertIn("json", prepared[-1]["content"].lower())

    def test_hermes_output_materializes_without_manual_open(self):
        script = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")

        self.assertIn("outputMaterial=createHermesOutputMaterial(node,{newVersion:true,followup});", script)
        self.assertIn("if(outputMaterial){\n            render();", script)
        self.assertIn("focusHermesOutputMaterial(node.id)", script)

    def test_project_page_has_one_canvas_creation_entry(self):
        root = Path(__file__).resolve().parents[1]
        html = (root / "static" / "canvas-list.html").read_text(encoding="utf-8")
        script = (root / "static" / "js" / "canvas-list.js").read_text(encoding="utf-8")

        self.assertIn('id="newCanvasBtn"', html)
        self.assertNotIn('id="newSaimaCanvasBtn"', html)
        self.assertNotIn("newSaimaCanvasBtn", script)
    def test_frontend_exposes_script_rewrite_workflow(self):
        script = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")

        self.assertIn("seedance_video_script_rewrite", script)
        self.assertIn("视频脚本分析与仿写", script)
        self.assertIn("materializeVideoScriptRewriteCards", script)
        self.assertIn("analysis_profile:isScriptProduction ? 'seedance_script_production'", script)
        self.assertIn("seedance_video_script_rewrite", script)

    def test_script_analysis_material_supports_rich_text_preview_and_next_step(self):
        script = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")

        self.assertIn("function openPromptRichTextReader(node)", script)
        self.assertIn("data-prompt-rich-preview", script)
        self.assertIn("textarea.addEventListener('dblclick'", script)
        self.assertIn("data-video-script-next", script)
        self.assertIn("下一步：填写仿写方向与产品植入", script)

    def test_rewrite_outputs_are_sectioned_and_legacy_groups_migrate(self):
        script = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")

        self.assertIn("function layoutVideoScriptRewriteSections", script)
        self.assertIn("function migrateLegacyVideoScriptRewriteLayouts", script)
        self.assertIn("仿写脚本 · 总览", script)
        self.assertIn("镜头执行包", script)
        self.assertIn("videoScriptRewriteLayoutChanged", script)
        self.assertIn("shot-groups-v2", script)
        self.assertIn("function videoScriptRewriteShotId", script)

    def test_rewrite_marks_product_only_for_relevant_first_frame_and_keeps_gemini_prompt_clean(self):
        script = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")

        self.assertIn("function videoScriptShotNeedsProductReference", script)
        self.assertIn("该镜头需要产品植入，请先回到节点顶部选择我品产品图", script)
        self.assertIn("analysisProductImages:[]", script)
        self.assertIn("const supportsVideoProductReference=isVideoBreakdown || isVideoScriptRewrite || isScriptProduction", script)
        self.assertIn("const promptSourceTypes = new Set(['prompt','groupPrompt','promptGroup']);", script)
        self.assertIn("const prompt = (connectedPrompt || manualBrief).slice(0, 6000);", script)

    def test_rewrite_keeps_emotion_and_dialogue_in_video_prompt_contract(self):
        script = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        prompt = main.SEEDANCE_VIDEO_SCRIPT_REWRITE_V2_JSON_SYSTEM_PROMPT

        self.assertIn('"emotion"', prompt)
        self.assertIn('"speaking"', prompt)
        self.assertIn('"dialogue"', prompt)
        self.assertIn("function videoShotSpeechConstraint", script)
        self.assertIn("const speechConstraint=videoShotSpeechConstraint(shot);", script)

    def test_video_shot_limit_accepts_96_and_frontend_auto_updates_local_cap(self):
        request = main.CanvasVideoShotRequest(max_shots=96)
        script = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")

        self.assertEqual(request.max_shots, 96)
        self.assertIn("Math.min(96, Number(node?.videoShotLimit", script)
        self.assertIn("node.videoShotLimit=detected", script)

    def test_rewrite_context_keeps_all_shot_ids_with_bounded_fields(self):
        source = {
            "shots": [
                {
                    "shot_id": f"V01-S{index:02d}",
                    "scene_id": "S01",
                    "observed_action": "A" * 800,
                    "purpose": "B" * 800,
                    "start_state": "C" * 800,
                    "end_state": "D" * 800,
                    "continuity_lock": "E" * 800,
                    "shot_contract": {"camera": "F" * 800},
                }
                for index in range(1, 69)
            ]
        }

        context = main.compact_seedance_video_script_rewrite_context(source)

        self.assertEqual(len(context["shots"]), 68)
        self.assertEqual(context["shots"][0]["shot_id"], "V01-S01")
        self.assertEqual(context["shots"][-1]["shot_id"], "V01-S68")
        self.assertLessEqual(len(context["shots"][0]["visual_beat"]), 150)
        self.assertLessEqual(len(context["shots"][0]["framing"]), 190)

    def test_rewrite_uses_project_plan_then_bounded_shot_batches(self):
        source = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
        script = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")

        self.assertIn("SEEDANCE_VIDEO_SCRIPT_REWRITE_PROJECT_JSON_SYSTEM_PROMPT", source)
        self.assertIn("SEEDANCE_VIDEO_SCRIPT_REWRITE_SHOT_BATCH_JSON_SYSTEM_PROMPT", source)
        self.assertIn("shot_batch_size = 12 if payload.provider == \"custom-api\" else 16", source)
        self.assertIn("shots:(source.shots || []).map(compactShot)", script)

    def test_frontend_exposes_direct_script_production_entry(self):
        root = Path(__file__).resolve().parents[1]
        script = (root / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        html = (root / "static" / "canvas.html").read_text(encoding="utf-8")

        self.assertIn("function addScriptProductionNode", script)
        self.assertIn("seedance_script_production", script)
        self.assertIn("renderScriptProductionPane", script)
        self.assertIn("剧本制片", html)

    def test_script_production_can_continue_to_material_and_video_tasks(self):
        script = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")

        self.assertIn("function createScriptProductionMaterialTasks", script)
        self.assertIn("function createScriptProductionVideoTasks", script)
        self.assertIn("data-script-production-materials", script)
        self.assertIn("data-script-production-videos", script)
        self.assertIn("requiredGeneratedInputs", script)
        self.assertIn("referenceInstruction", script)
        self.assertIn("type:'gemini-web-video'", script)

    def test_script_production_schema_supports_cast_and_shot_assignments(self):
        prompt = main.SEEDANCE_SCRIPT_PRODUCTION_JSON_SYSTEM_PROMPT

        self.assertIn('"characters":[{"character_id"', prompt)
        self.assertIn('"character_ids":[]', prompt)


if __name__ == "__main__":
    unittest.main()
