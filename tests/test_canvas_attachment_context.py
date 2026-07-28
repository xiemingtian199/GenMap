import asyncio
import json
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

    def test_xlsx_reader_supports_two_thousand_rows_per_sheet(self):
        workbook = FIXTURE_ROOT / "market-2000.xlsx"
        workbook.write_bytes(workbook_many_rows_bytes(data_rows=2000))
        text = main.read_xlsx_attachment(str(workbook), limit=1_500_000)
        self.assertIn("第 2001 行：A2001=商品2001 | B2001=2001", text)
        self.assertNotIn("已截断", text)

    def test_xlsx_reader_marks_sheet_row_limit_as_truncated(self):
        workbook = FIXTURE_ROOT / "market-over-row-limit.xlsx"
        workbook.write_bytes(workbook_many_rows_bytes(data_rows=2500))
        text = main.read_xlsx_attachment(str(workbook), limit=1_500_000)
        self.assertIn("已截断", text)
        self.assertIn("工作表超过", text)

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
        self.assertIn("data.templateId==='review-analysis'?'review_analysis':data.templateId==='link-performance-analysis'?'link_performance_analysis':data.templateId==='visual-analysis'?'visual_analysis':'processor_text'", canvas_source)
        self.assertIn("OPPORTUNITY_PROCESSOR_REQUEST_TIMEOUT_MS", canvas_source)

    def test_link_performance_context_compacts_rows_without_dropping_business_metrics(self):
        rows = [
            "附件：links.xlsx",
            "工作表 1：经营数据",
            "第 1 行：A1=统计日期 | B1=商品ID | C1=商品名称 | D1=商品访客数 | E1=支付金额 | F1=成功退款金额 | G1=客单价 | H1=商品浏览量",
        ]
        rows.extend(
            f"第 {row} 行：A{row}=2026-07-27 | B{row}=SKU-{row} | C{row}=产品 {row} | D{row}=10 | E{row}=100 | F{row}=3 | G{row}=10 | H{row}=30"
            for row in range(2, 82)
        )
        source = "\n".join(rows)
        compacted, changed = main.compact_link_performance_attachment_block(source, max_chars=10000)
        self.assertTrue(changed)
        self.assertIn("数据行=80", compacted)
        self.assertIn("源行", compacted)
        self.assertIn("SKU-2", compacted)
        self.assertIn("SKU-81", compacted)
        self.assertIn("支付金额", compacted)
        self.assertIn("成功退款金额", compacted)

    def test_link_performance_profile_uses_all_loaded_rows_for_local_statistics(self):
        rows = [
            "附件：links.xlsx",
            "工作表 1：经营数据",
            "第 1 行：A1=统计日期 | B1=商品ID | C1=商品名称 | D1=商品访客数 | E1=支付金额 | F1=成功退款金额",
        ]
        rows.extend(
            f"第 {row} 行：A{row}=2026-07-{(row % 3) + 1:02d} | B{row}=SKU-{row % 5} | C{row}=产品 {row % 5} | D{row}={row} | E{row}={row * 10} | F{row}=1"
            for row in range(2, 2002)
        )
        profiles = main.link_performance_table_profiles(["\n".join(rows)])
        context = main.link_performance_profiles_text(profiles)
        self.assertEqual(profiles[0]["rows_analyzed"], 2000)
        self.assertEqual(profiles[0]["rows_loaded"], 2000)
        self.assertIn("支付金额", context)
        self.assertIn("Top 实体", context)

class CanvasLLMStreamingTests(unittest.TestCase):
    def test_link_performance_uses_one_sse_request_and_assembles_text(self):
        class FakeStreamResponse:
            status_code = 200
            headers = {"content-type": "text/event-stream"}
            request = main.httpx.Request("POST", "https://unit.test/v1/chat/completions")

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def aread(self):
                return b""

            async def aiter_lines(self):
                yield 'data: {"choices":[{"delta":{"content":"完整"},"finish_reason":null}]}'
                yield 'data: {"choices":[{"delta":{"content":"报告"},"finish_reason":"stop"}],"usage":{"total_tokens":12}}'
                yield "data: [DONE]"

        class FakeAsyncClient:
            stream_calls = []

            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            def stream(self, method, url, **kwargs):
                self.stream_calls.append({"method": method, "url": url, **kwargs})
                return FakeStreamResponse()

            async def post(self, *args, **kwargs):
                raise AssertionError("链接数据分析不应在流式失败前额外补发同步请求")

        provider = {"id": "custom-api", "protocol": "openai", "base_url": "https://unit.test/v1"}
        for profile in ("link_performance_analysis", "review_analysis", "processor_text", "visual_analysis"):
            FakeAsyncClient.stream_calls = []
            payload = main.CanvasLLMRequest(
                message="输出分析报告",
                provider="custom-api",
                model="gpt-5.6-terra",
                analysis_profile=profile,
                images=["https://unit.test/vi-reference.png"] if profile == "visual_analysis" else [],
            )
            with patch.object(main, "get_api_provider", return_value=provider), \
                 patch.object(main, "resolve_chat_provider", return_value=("https://unit.test/v1", {"Authorization": "Bearer test"}, "gpt-5.6-terra")), \
                 patch.object(main, "canvas_llm_image_batches", return_value=([], {})), \
                 patch.object(main, "media_reference_to_url", return_value="https://unit.test/vi-reference.png"), \
                 patch.object(main.httpx, "AsyncClient", FakeAsyncClient):
                result = asyncio.run(main.canvas_llm(payload))

            self.assertEqual(result["text"], "完整报告")
            self.assertEqual(result["finish_reason"], "stop")
            self.assertEqual(result["raw_usage"], {"total_tokens": 12})
            self.assertEqual(len(FakeAsyncClient.stream_calls), 1)
            self.assertTrue(FakeAsyncClient.stream_calls[0]["json"]["stream"])

class CanvasLLMStreamConnectionRetryTests(unittest.TestCase):
    def test_visual_analysis_retries_tls_failure_only_before_stream_response(self):
        class FakeStreamResponse:
            status_code = 200
            headers = {"content-type": "text/event-stream"}
            request = main.httpx.Request("POST", "https://unit.test/v1/chat/completions")

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def aread(self):
                return b""

            async def aiter_lines(self):
                yield 'data: {"choices":[{"delta":{"content":"visual report"},"finish_reason":null}]}'
                yield 'data: {"choices":[{"delta":{"content":" complete"},"finish_reason":"stop"}]}'
                yield "data: [DONE]"

        class RetryAsyncClient:
            stream_calls = []

            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            def stream(self, method, url, **kwargs):
                RetryAsyncClient.stream_calls.append({"method": method, "url": url, **kwargs})
                if len(RetryAsyncClient.stream_calls) == 1:
                    raise main.httpx.ConnectError(
                        "TLS handshake terminated before response",
                        request=main.httpx.Request(method, url),
                    )
                return FakeStreamResponse()

            async def post(self, *args, **kwargs):
                raise AssertionError("safe stream reconnect must not fall back to a second synchronous request")

        provider = {"id": "custom-api", "protocol": "openai", "base_url": "https://unit.test/v1"}
        payload = main.CanvasLLMRequest(
            message="analyze the VI reference",
            provider="custom-api",
            model="gpt-5.6-terra",
            analysis_profile="visual_analysis",
            images=["https://unit.test/vi-reference.png"],
        )
        with patch.object(main, "get_api_provider", return_value=provider), \
             patch.object(main, "resolve_chat_provider", return_value=("https://unit.test/v1", {"Authorization": "Bearer test"}, "gpt-5.6-terra")), \
             patch.object(main, "canvas_llm_image_batches", return_value=([], {})), \
             patch.object(main, "media_reference_to_url", return_value="https://unit.test/vi-reference.png"), \
             patch.object(main.httpx, "AsyncClient", RetryAsyncClient):
            result = asyncio.run(main.canvas_llm(payload))

        self.assertEqual(result["text"], "visual report complete")
        self.assertEqual(result["finish_reason"], "stop")
        self.assertEqual(len(RetryAsyncClient.stream_calls), 2)
        self.assertTrue(all(call["json"]["stream"] for call in RetryAsyncClient.stream_calls))
class CanvasAttachmentGroupCoverageTests(unittest.TestCase):
    def setUp(self):
        if FIXTURE_ROOT.exists():
            shutil.rmtree(FIXTURE_ROOT)
        FIXTURE_ROOT.mkdir(parents=True)

    def tearDown(self):
        if FIXTURE_ROOT.exists():
            shutil.rmtree(FIXTURE_ROOT)

    def test_attachment_context_considers_every_file_in_a_group(self):
        path_by_url = {}
        refs = []
        for index in range(6):
            path = FIXTURE_ROOT / f"document-{index + 1}.md"
            path.write_text(f"文件 {index + 1} 的独立内容", encoding="utf-8")
            url = f"/output/product_opportunities/canvas/source_assets/document-{index + 1}.md"
            path_by_url[url] = str(path)
            refs.append({"url": url, "name": f"资料包/文档/document-{index + 1}.md"})

        with patch.object(main, "output_file_from_url", side_effect=lambda url: path_by_url.get(url)):
            blocks, parsed = main.canvas_llm_attachment_context(refs, total_limit=6000)

        self.assertEqual(len(parsed), 6)
        self.assertEqual([item["name"] for item in parsed], [item["name"] for item in refs])
        self.assertIn("文件 6 的独立内容", "\n".join(blocks))


class CanvasVisualImageBatchTests(unittest.TestCase):
    def tall_image_data_url(self):
        stream = BytesIO()
        main.Image.new("RGB", (90, 9000), (18, 72, 140)).save(stream, format="PNG")
        return "data:image/png;base64," + main.base64.b64encode(stream.getvalue()).decode("ascii")

    def test_visual_analysis_sampling_keeps_original_resolution_tiles(self):
        tiles, info = main.canvas_llm_long_image_tiles(self.tall_image_data_url(), max_tiles=5)
        self.assertIsNotNone(info)
        self.assertEqual(len(tiles), 5)
        self.assertTrue(info["sampled"])
        self.assertGreater(info["total_segments"], info["segments"])
        first_tile = main.Image.open(BytesIO(main.base64.b64decode(tiles[0].split(",", 1)[1])))
        self.assertEqual(first_tile.size, (90, main.CANVAS_LLM_LONG_IMAGE_TILE_HEIGHT))

    def test_visual_analysis_batches_representatives_without_long_images(self):
        batches, info = main.canvas_llm_image_batches([f"image-{index}" for index in range(9)], force_batches=True)
        self.assertEqual(info["mode"], "image_batches")
        self.assertEqual(len(batches), 2)
        self.assertEqual(sum(map(len, batches)), 9)

    def test_visual_analysis_long_image_batch_is_bounded(self):
        batches, info = main.canvas_llm_image_batches([self.tall_image_data_url()], max_long_image_tiles=5, force_batches=True)
        self.assertEqual(len(batches), 1)
        self.assertEqual(len(batches[0]), 5)
        self.assertTrue(info["long_images"][0]["sampled"])

    def test_visual_analysis_frontend_uses_folder_representatives(self):
        workspace_root = Path(__file__).resolve().parents[1]
        canvas_source = (workspace_root / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        self.assertIn("opportunityVisualAnalysisImageReferences", canvas_source)
        self.assertIn("visual_input_selection", canvas_source)
if __name__ == "__main__":
    unittest.main()
