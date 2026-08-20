import unittest
import zipfile
from io import BytesIO
from pathlib import Path

import main


def tabular_workbook_bytes(data_rows: int = 1305) -> bytes:
    stream = BytesIO()
    rows = ['<row r="1"><c r="A1" t="inlineStr"><is><t>date</t></is></c><c r="B1" t="inlineStr"><is><t>gmv</t></is></c></row>']
    for row_number in range(2, data_rows + 2):
        rows.append(f'<row r="{row_number}"><c r="A{row_number}" t="inlineStr"><is><t>2026-08-{(row_number % 28) + 1:02d}</t></is></c><c r="B{row_number}"><v>{row_number}</v></c></row>')
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr(
            "xl/workbook.xml",
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="daily" sheetId="1" r:id="rId1" /></sheets></workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Target="worksheets/sheet1.xml" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" /></Relationships>',
        )
        archive.writestr("xl/worksheets/sheet1.xml", '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>' + "".join(rows) + "</sheetData></worksheet>")
    return stream.getvalue()


class HermesPersistentSessionTests(unittest.TestCase):
    def test_exposes_three_consolidated_hermes_roles_and_migrates_legacy_nodes(self):
        self.assertEqual(list(main.HERMES_PROFILE_CATALOG), ["dataops", "visualops", "productops"])
        self.assertEqual(main.hermes_profile_catalog_entry("dataops")["label"], "Hermes 数据分析员")
        self.assertEqual(main.hermes_profile_catalog_entry("launchassets"), {})
        source = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        self.assertIn("id:'dataops'", source)
        self.assertIn("id:'visualops'", source)
        self.assertIn("id:'productops'", source)
        self.assertIn("HERMES_PROFILE_MIGRATION", source)
        self.assertNotIn("HERMES_LEGACY_PROFILE_LABELS", source)

    def test_extracts_session_id_from_quiet_cli_stderr(self):
        session_id = main.hermes_session_id_from_output(
            "analysis complete",
            "session_id: 20260731_101530_a1b2c3",
        )
        self.assertEqual(session_id, "20260731_101530_a1b2c3")

    def test_rejects_unsafe_session_id(self):
        with self.assertRaises(Exception):
            main.normalize_hermes_session_id("../../not-a-session")

    def test_cli_failure_does_not_render_session_id_as_error(self):
        detail = main.hermes_cli_error_detail("", "session_id: 20260731_104359_7dfeb9", 1)
        self.assertNotIn("session_id", detail)
        self.assertIn("model provider", detail)

    def test_task_payload_exposes_session_link_without_prompt_body(self):
        payload = main.hermes_task_payload({
            "id": "hermes_test",
            "status": "succeeded",
            "profile": "launchassets",
            "canvas_id": "canvas-1",
            "hermes_session_id": "20260731_101530_a1b2c3",
            "session_source": "genmap",
            "task": "private task body",
        })
        self.assertEqual(payload["hermes_session_id"], "20260731_101530_a1b2c3")
        self.assertEqual(payload["session_source"], "genmap")
        self.assertNotIn("task", payload)

    def test_frontend_keeps_persistent_session_controls(self):
        source = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        self.assertIn("session_id:node.hermesSessionId", source)
        self.assertIn("/api/hermes-agent/sessions/open", source)
        self.assertIn("/api/hermes-agent/memory", source)

    def test_hermes_receives_materials_from_group_cards(self):
        source = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        self.assertIn("function reconcileMaterialGroupMembership()", source)
        self.assertIn("{childType:'opportunity-card', groupType:'group'}", source)
        self.assertIn("const opportunityGroup = opportunityIsMaterialGroup(item);", source)

    def test_hermes_result_is_materialized_as_a_rich_text_output_card(self):
        source = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        self.assertIn("function createHermesOutputMaterial", source)
        self.assertIn("function ensureHermesOutputMaterialCards", source)
        self.assertIn("data-hermes-open-output", source)
        self.assertIn("openOpportunityResultReader(node)", source)

    def test_data_hermes_report_supports_traceable_follow_up_analysis(self):
        source = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        self.assertIn("function openHermesFollowupDrawer", source)
        self.assertIn("function openHermesFollowupFromNode", source)
        self.assertIn("function hermesFollowupContextCards", source)
        self.assertIn("data-hermes-followup-output", source)
        self.assertIn("parentOutputId", source)
        self.assertIn("relation:'followup'", source)
        self.assertIn("followupDataSnapshotAt", source)
        workflow = (Path(__file__).resolve().parents[1] / "static" / "js" / "opportunity-workflow.js").read_text(encoding="utf-8")
        self.assertIn("data.isFollowup", workflow)

    def test_data_followup_reuses_dashboard_preview_instead_of_markdown_reader(self):
        source = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        self.assertIn("function openOpportunityResultReader(result, options={})", source)
        self.assertIn("!options.forceMarkdown && source && activeHermesProfileId(source.hermesProfile)==='dataops'", source)
        self.assertIn("openOpportunityHtmlReport(result);", source)
        self.assertIn("openOpportunityResultReader(result,{forceMarkdown:true})", source)

    def test_follow_up_manifest_keeps_original_report_context(self):
        report = "x" * 7600
        manifest = main.hermes_context_manifest({"cards": [
            {"name": "source.csv", "media_kind": "spreadsheet", "text": "raw"},
            {"name": "original report", "media_kind": "analysis_result", "is_followup_report": True, "text": report},
        ]})
        self.assertIn("x" * 7000, manifest)

    def test_dataops_manifest_uses_preextracted_file_evidence(self):
        context = {"cards": [{
            "name": "daily-data.xlsx",
            "media_kind": "spreadsheet",
            "text": "Imported spreadsheet material.",
            "extracted_text": "field_a,field_b\n2026-08-01,123\n",
        }]}
        manifest = main.hermes_context_manifest(context, profile_id="dataops")
        self.assertIn("extracted data", manifest)
        self.assertIn("field_a,field_b", manifest)
        self.assertNotIn("Imported spreadsheet material.", manifest)
        prompt = main.hermes_agent_prompt("dataops", "Analyze the daily trend.", context, "hermes_" + "d" * 32)
        self.assertIn("No complete structured table bundle is available", prompt)
        self.assertNotIn("Do not re-open, re-read, or inspect the same copied spreadsheet", prompt)
        self.assertIn("field_a,field_b", prompt)

    def test_dataops_context_builds_complete_xlsx_bundle_beyond_inline_excerpt_limit(self):
        bundle = main._full_xlsx_tabular_bundle(BytesIO(tabular_workbook_bytes()))
        bundle["source_name"] = "daily.xlsx"
        bundle["total_rows"] = sum(sheet["row_count"] for sheet in bundle["sheets"])
        self.assertTrue(bundle["coverage"]["complete"])
        self.assertEqual(bundle["total_rows"], 1305)
        self.assertEqual(len(bundle["sheets"][0]["rows"]), 1305)
        summary = main.hermes_tabular_bundle_summary(bundle)
        context = {"cards": [{
            "name": "daily.xlsx", "media_kind": "spreadsheet", "full_data_file": "data/01_daily.full-data.json", "data_coverage": summary,
        }], "data_bundle_manifest": [{"name": "daily.xlsx", "full_data_file": "data/01_daily.full-data.json", **summary}]}
        manifest = main.hermes_context_manifest(context, profile_id="dataops")
        self.assertIn("full tabular data", manifest)
        self.assertIn("rows=1305", manifest)
        prompt = main.hermes_agent_prompt("dataops", "Analyze all rows.", context, "hermes_" + "f" * 32)
        self.assertIn("fully parsed the table sources", prompt)
        self.assertIn("data/01_daily.full-data.json", prompt)


    def test_html_report_escapes_untrusted_markup(self):
        report = main.hermes_report_html("????", "# ??\n\n<script>alert('unsafe')</script>")
        self.assertIn("????", report)
        self.assertIn("&lt;script&gt;", report)
        self.assertNotIn("<script>alert", report)

    def test_canvas_exposes_sandboxed_html_report_preview(self):
        canvas = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        workflow = (Path(__file__).resolve().parents[1] / "static" / "js" / "opportunity-workflow.js").read_text(encoding="utf-8")
        self.assertIn("function openOpportunityHtmlReport", canvas)
        self.assertIn("frame.setAttribute('sandbox','')", canvas)
        self.assertIn("?? HTML ??", workflow)


    def test_canvas_execution_prompt_carries_manifest_and_unique_execution_id(self):
        prompt = main.hermes_agent_prompt("datareview", "??????", {"cards":[{"name":"??.csv","media_kind":"spreadsheet","text":"??????"}]}, "hermes_" + "b" * 32)
        self.assertIn("genmap:hermes_" + "b" * 32, prompt)
        self.assertIn("??.csv", prompt)
        self.assertIn("Do not return, edit, summarize, or reuse a prior manual-chat report", prompt)
        result = main.hermes_json_result('{"execution_id":"genmap:hermes_test","summary":"ok","report_html":"<h1>??</h1>"}')
        self.assertEqual(result["execution_id"], "genmap:hermes_test")

    def test_hermes_direct_html_is_sanitized_and_preserved_for_preview(self):
        task_id = "hermes_" + "a" * 32
        result = {"summary":"??", "report_html":"<article><h1>????</h1><script>alert(1)</script><svg viewBox='0 0 10 10'><circle cx='5' cy='5' r='4'/></svg></article>"}
        run_dir = Path(__file__).resolve().parent / "fixtures" / ".hermes-direct-report-tmp"
        run_dir.mkdir(exist_ok=True)
        try:
            main.write_hermes_html_report(run_dir, task_id, result, "datareview", "??")
            report = (run_dir / "report.html").read_text(encoding="utf-8")
        finally:
            report_path = run_dir / "report.html"
            if report_path.exists():
                report_path.unlink()
            run_dir.rmdir()
        self.assertEqual(result["report_source"], "hermes_html")
        self.assertIn("????", report)
        self.assertIn("<svg", report)
        self.assertNotIn("<script", report)
        self.assertEqual(result["report_preview_url"], f"/api/hermes-agent/tasks/{task_id}/report.html")

    def test_dataops_html_report_uses_traceable_dashboard_shell(self):
        task_id = "hermes_" + "c" * 32
        result = {"summary":"ok", "report_html":"<section id='metrics' class='dashboard-kpis'><article class='metric-card'><small>GMV</small><strong>100</strong></article></section>"}
        run_dir = Path(__file__).resolve().parent / "fixtures" / ".hermes-dashboard-report-tmp"
        run_dir.mkdir(exist_ok=True)
        try:
            main.write_hermes_html_report(run_dir, task_id, result, "dataops", "test task")
            report = (run_dir / "report.html").read_text(encoding="utf-8")
        finally:
            report_path = run_dir / "report.html"
            if report_path.exists():
                report_path.unlink()
            run_dir.rmdir()
        self.assertIn("dashboard-shell", report)
        self.assertIn("dashboard-kpis", report)
        self.assertIn("dashboard-data-health", report)
        self.assertIn("dashboard-action-card", report)
        self.assertIn('data-dashboard-version="2"', report)
        self.assertNotIn("Hermes Hermes", report)
        self.assertIn("test task", report)

    def test_dataops_prompt_requires_visual_reading_order_without_fabricated_metrics(self):
        prompt = main.hermes_agent_prompt("dataops", "Analyze the daily trend.", {"cards": [{
            "name": "daily-data.xlsx",
            "media_kind": "spreadsheet",
            "extracted_text": "date,gmv\n2026-08-01,123\n",
        }]}, "hermes_" + "e" * 32)
        self.assertIn("dashboard-data-health", prompt)
        self.assertIn("dashboard-hero-grid", prompt)
        self.assertIn("dashboard-action-card", prompt)
        self.assertIn("prefer no chart to a weak chart", prompt)
        self.assertIn("do not render an 'Execution metadata' section", prompt)

    def test_legacy_data_dashboard_is_served_with_compact_metadata(self):
        legacy = """<!doctype html><html><head><title>Hermes Hermes 数据分析员 报告</title></head><body><div class=\"dashboard-shell\"><h1>Hermes Hermes 数据分析员 报告</h1><section class=\"execution-metadata\"><h3>Execution metadata</h3><p>very long context</p></section></div></body></html>"""
        upgraded = main.hermes_upgrade_legacy_dashboard_html(legacy)
        self.assertIn('data-dashboard-version="2"', upgraded)
        self.assertIn("legacy-data-context", upgraded)
        self.assertIn("genmap-data-dashboard-legacy-compat", upgraded)
        self.assertNotIn("Hermes Hermes", upgraded)


if __name__ == "__main__":
    unittest.main()
