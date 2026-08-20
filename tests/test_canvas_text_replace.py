import unittest
from pathlib import Path

from PIL import Image

import main


class CanvasTextReplaceTests(unittest.TestCase):
    def test_locked_composite_only_uses_generated_pixels_inside_text_region(self):
        source = Image.new("RGBA", (12, 10), (17, 33, 51, 255))
        generated = Image.new("RGBA", (12, 10), (202, 111, 42, 255))
        result = main.compose_text_replace_locked_images(
            source,
            generated,
            [{"x": 3, "y": 2, "w": 4, "h": 3, "text": "新文字"}],
        )

        self.assertEqual(result.getpixel((0, 0)), (17, 33, 51, 255))
        self.assertEqual(result.getpixel((11, 9)), (17, 33, 51, 255))
        self.assertEqual(result.getpixel((3, 2)), (202, 111, 42, 255))
        self.assertEqual(result.getpixel((6, 4)), (202, 111, 42, 255))
        self.assertEqual(result.getpixel((7, 4)), (17, 33, 51, 255))

    def test_text_replace_frontend_has_dedicated_mode_and_locked_prompt(self):
        root = Path(__file__).resolve().parents[1]
        editor = (root / "static/js/image-annotation-editor.js").read_text(encoding="utf-8")
        canvas = (root / "static/js/canvas.js").read_text(encoding="utf-8")
        template = (root / "static/canvas.html").read_text(encoding="utf-8")

        self.assertIn("text_replace", editor)
        self.assertIn("Only replace the original text", editor)
        self.assertIn("Everything outside the selected rectangles is locked", editor)
        self.assertIn("text_regions", editor)
        self.assertIn("outputTextReplaceBtn", canvas)
        self.assertIn("data-image-text-replace", canvas)
        self.assertIn("AI 识别改字", template)


if __name__ == "__main__":
    unittest.main()
