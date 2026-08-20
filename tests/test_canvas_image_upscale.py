import asyncio
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import main


class CanvasImageUpscaleTests(unittest.TestCase):
    def test_upscale_dimensions_preserve_aspect_ratio_and_target_long_edge(self):
        self.assertEqual(main.upscale_dimensions_to_long_edge(400, 200, 2048), (2048, 1024))
        self.assertEqual(main.upscale_dimensions_to_long_edge(200, 400, 2048), (1024, 2048))
        self.assertEqual(main.upscale_dimensions_to_long_edge(3000, 1500, 2048), (3000, 1500))

    def test_static_canvas_supports_material_and_preview_upscale_actions(self):
        root = __import__("pathlib").Path(__file__).resolve().parents[1]
        canvas = (root / "static/js/canvas.js").read_text(encoding="utf-8")
        template = (root / "static/canvas.html").read_text(encoding="utf-8")

        self.assertIn("data-image-upscale", canvas)
        self.assertIn("queueCanvasImageUpscale", canvas)
        self.assertIn("/api/canvas-image-upscale-tasks", canvas)
        self.assertIn("outputUpscaleBtn", canvas)
        self.assertIn("一键超清 2K", template)

    def test_upscale_is_true_ai_path_with_no_interpolation_fallback(self):
        self.assertEqual(main.AI_UPSCALE_MODEL, "workflow:2058824859437850625")
        self.assertIn("super-resolution", main.canvas_ai_upscale_prompt())
        source = (Path(__file__).resolve().parents[1] / "assets" / "input" / "ai_ref_00974d0f2265.jpg")
        self.assertTrue(source.exists(), "fixture image required for the non-destructive source check")

        with patch("main.runninghub_provider", return_value={"id": "runninghub", "enabled": True, "name": "RunningHub"}), \
             patch("main.runninghub_api_key", return_value="configured"), \
             patch("main.runninghub_entry_config_from_model", return_value={"kind": "workflow", "id": "2058824859437850625", "fields": []}), \
             patch("main.generate_runninghub_entry_image", new=AsyncMock(return_value=({"type": "url", "value": "/assets/output/ai_result.png"}, {"data": {"taskId": "task_1"}}))), \
             patch("main.save_ai_image_to_output", new=AsyncMock(return_value="/assets/output/seedvr2.png")), \
             patch("main.image_output_meta", return_value={"url": "/assets/output/seedvr2.png", "width": 2048, "height": 1024}), \
             patch("main.save_to_history"), \
             patch.object(main, "GLOBAL_LOOP", None):
            result = asyncio.run(main.build_canvas_image_upscale_result(main.CanvasImageUpscaleRequest(
                source_url="/assets/input/ai_ref_00974d0f2265.jpg",
                source_name="fixture.jpg",
            )))

        self.assertEqual(result["type"], "ai-upscale")
        self.assertEqual(result["provider_id"], "runninghub")
        self.assertEqual(result["params"]["fallback"], "disabled")
        self.assertNotIn("lanczos", str(result).lower())


if __name__ == "__main__":
    unittest.main()
