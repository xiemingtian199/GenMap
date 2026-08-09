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
        self.assertIn("analysis_profile:isScriptRewrite", script)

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
        self.assertIn("const supportsVideoProductReference=isVideoBreakdown || isVideoScriptRewrite", script)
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


if __name__ == "__main__":
    unittest.main()
