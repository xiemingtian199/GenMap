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

def workbook_many_rows_bytes(data_rows=134) -> bytes:
    stream = BytesIO()
    rows = [
        '<row r="1"><c r="A1" t="inlineStr"><is><t>商品名称</t></is></c><c r="B1" t="inlineStr"><is><t>商品ID</t></is></c></row>'
    ]
    for row_number in range(2, data_rows + 2):
        rows.append(
            f'<row r="{row_number}"><c r="A{row_number}" t="inlineStr"><is><t>商品{row_number}</t></is></c><c r="B{row_number}"><v>{row_number}</v></c></row>'
        )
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
            "xl/worksheets/sheet1.xml",
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>' + "".join(rows) + "</sheetData></worksheet>",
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

    def test_xlsx_context_keeps_all_rows_for_normal_market_workbook(self):
        workbook = FIXTURE_ROOT / "market-many.xlsx"
        workbook.write_bytes(workbook_many_rows_bytes())
        url = "/output/product_opportunities/canvas/source_assets/market-many.xlsx"
        with patch.object(main, "output_file_from_url", return_value=str(workbook)):
            blocks, parsed = main.canvas_llm_attachment_context([{"url": url, "name": f"{SHEET}.xlsx"}])

        self.assertEqual(parsed, [{"url": url, "name": f"{SHEET}.xlsx"}])
        self.assertEqual(len(blocks), 1)
        self.assertIn("第 135 行：A135=商品135 | B135=135", blocks[0])
        self.assertNotIn("已截断", blocks[0])

    def test_xlsx_reader_keeps_a_visible_notice_when_context_is_truncated(self):
        workbook = FIXTURE_ROOT / "market-truncated.xlsx"
        workbook.write_bytes(workbook_many_rows_bytes())

        text = main.read_xlsx_attachment(str(workbook), limit=160)

        self.assertLessEqual(len(text), 160)
        self.assertIn("已截断", text)


    def test_review_context_groups_duplicate_comments_without_losing_counts(self):
        source = "\n".join([
            "\u9644\u4ef6\uff1areviews.xlsx",
            "\u5de5\u4f5c\u8868 1\uff1a\u8bc4\u8bba",
            "\u7b2c 1 \u884c\uff1aA1=\u5e8f\u53f7 | B1=\u521d\u8bc4\u65f6\u95f4 | C1=SKU | D1=\u521d\u8bc4 | E1=\u8ffd\u8bc4 | F1=\u6709\u7528",
            "\u7b2c 2 \u884c\uff1aA2=1 | B2=2026-07-01 | C2=SKU-A | D2=\u53e3\u6c14\u6e05\u65b0 | F2=2",
            "\u7b2c 3 \u884c\uff1aA3=2 | B3=2026-07-02 | C3=SKU-B | D3=\u53e3\u6c14\u6e05\u65b0 | F3=1",
            "\u7b2c 4 \u884c\uff1aA4=3 | B4=2026-07-03 | C4=SKU-A | D4=\u6e05\u6d01\u529b\u4e0d\u8db3 | E4=\u5e0c\u671b\u6539\u8fdb | F4=0",
        ])
        source += "\n".join(
            f"\n\u7b2c {row} \u884c\uff1aA{row}={row - 1} | B{row}=2026-07-04 | C{row}=SKU-A | D{row}=\u53e3\u6c14\u6e05\u65b0 | F{row}=0"
            for row in range(5, 31)
        )

        compacted, changed = main.compact_review_analysis_attachment_block(source)

        self.assertTrue(changed)
        self.assertLess(len(compacted), len(source))
        self.assertIn("\u6570\u636e\u884c=29", compacted)
        self.assertIn("\u6709\u6548\u8bb0\u5f55=29", compacted)
        self.assertIn("\u6b21\u6570=28", compacted)
        self.assertIn("\u884c=2-3,5-30", compacted)
        self.assertIn("\u6709\u7528\u6570\u5408\u8ba1=3", compacted)
        workspace_root = Path(__file__).resolve().parents[1]
        canvas_source = (workspace_root / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        self.assertIn("analysis_profile:data.templateId==='review-analysis'?'review_analysis':''", canvas_source)
if __name__ == "__main__":
    unittest.main()