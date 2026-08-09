import unittest
from pathlib import Path

import main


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
        self.assertIn("Do not re-open, re-read, or inspect the same copied spreadsheet", prompt)
        self.assertIn("field_a,field_b", prompt)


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
        self.assertIn("test task", report)


if __name__ == "__main__":
    unittest.main()
