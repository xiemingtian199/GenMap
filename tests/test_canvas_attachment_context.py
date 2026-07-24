import shutil
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import main


FIXTURE_ROOT = Path(__file__).resolve().parent / "fixtures" / "canvas_attachment_context"
SHEET = "\u5e02\u573a\u6570\u636e"
BRAND = "\u54c1\u724c"
PRICE = "\u73b0\u4ef7"
BRAND_A = "\u54c1\u724cA"


def workbook_bytes() -> bytes:
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="{SHEET}" sheetId="1" r:id="rId1" /></sheets></workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Target="worksheets/sheet1.xml" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" /></Relationships>',
        )
        archive.writestr(
            "xl/sharedStrings.xml",
            f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>{BRAND}</t></si><si><t>{PRICE}</t></si><si><t>{BRAND_A}</t></si></sst>',
        )
        archive.writestr(
            "xl/worksheets/sheet1.xml",
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row><row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>99</v></c></row></sheetData></worksheet>',
        )
    return stream.getvalue()


class CanvasAttachmentContextTests(unittest.TestCase):
    def setUp(self):
        if FIXTURE_ROOT.exists():
            shutil.rmtree(FIXTURE_ROOT)
        FIXTURE_ROOT.mkdir(parents=True)

    def tearDown(self):
        if FIXTURE_ROOT.exists():
            shutil.rmtree(FIXTURE_ROOT)

    def test_xlsx_attachment_is_read_into_canvas_llm_context(self):
        workbook = FIXTURE_ROOT / "market.xlsx"
        workbook.write_bytes(workbook_bytes())
        url = "/output/product_opportunities/canvas/source_assets/market.xlsx"
        with patch.object(main, "output_file_from_url", return_value=str(workbook)):
            blocks, parsed = main.canvas_llm_attachment_context([{"url": url, "name": f"{SHEET}.xlsx"}])

        self.assertEqual(parsed, [{"url": url, "name": f"{SHEET}.xlsx"}])
        self.assertEqual(len(blocks), 1)
        self.assertIn(f"\u5de5\u4f5c\u8868 1\uff1a{SHEET}", blocks[0])
        self.assertIn(f"\u7b2c 2 \u884c\uff1aA2={BRAND_A} | B2=99", blocks[0])


if __name__ == "__main__":
    unittest.main()