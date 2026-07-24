import hashlib
import shutil
import unittest
from pathlib import Path

import saima_conversion


FIXTURE_ROOT = Path(__file__).resolve().parent / "fixtures" / "saima_conversion"
OUTPUT_ROOT = FIXTURE_ROOT / "output"


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _clean_output():
    for child in OUTPUT_ROOT.iterdir():
        if child.name == ".gitkeep":
            continue
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()


class SaimaConversionTests(unittest.TestCase):
    def setUp(self):
        _clean_output()

    def tearDown(self):
        _clean_output()

    def test_local_pdf_fallback_is_versioned_and_read_only(self):
        source = FIXTURE_ROOT / "sample.pdf"
        before = _sha256(source)
        result = saima_conversion.convert_pdf_to_markdown(
            source,
            OUTPUT_ROOT,
            mineru_command="definitely-missing-mineru",
        )
        markdown = Path(result["markdown_path"])
        self.assertIn(result["backend"], {"pypdf", "fitz", "pdftotext", "basic_pdf"})
        self.assertEqual(result["quality"], "fallback_embedded_text")
        self.assertIn("Hello Saima", result["markdown_text"])
        self.assertIn("Hello Saima", markdown.read_text(encoding="utf-8"))
        self.assertFalse(result["source_modified"])
        self.assertEqual(before, _sha256(source))


    def test_failed_destination_is_preserved_and_retry_uses_new_version(self):
        source = FIXTURE_ROOT / "sample.pdf"
        fingerprint = _sha256(source)
        failed = OUTPUT_ROOT / f"{source.stem}-{fingerprint[:16]}"
        failed.mkdir(parents=True)
        (failed / "failure.txt").write_text("diagnostic", encoding="utf-8")

        result = saima_conversion.convert_pdf_to_markdown(
            source,
            OUTPUT_ROOT,
            mineru_command="definitely-missing-mineru",
        )

        self.assertTrue((failed / "failure.txt").exists())
        self.assertNotEqual(Path(result["output_dir"]), failed)
        self.assertEqual(Path(result["output_dir"]).name, failed.name + "-v2")

if __name__ == "__main__":
    unittest.main()
