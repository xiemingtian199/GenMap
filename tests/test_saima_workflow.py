import json
import tempfile
import shutil
import unittest
import zipfile
from copy import deepcopy
from pathlib import Path

import saima_workflow as sw


TEST_TEMP_ROOT = Path(__file__).resolve().parent / "fixtures" / "saima_workflow"
TEST_TEMP_ROOT.mkdir(parents=True, exist_ok=True)


def _clean_fixture_files():
    for child in TEST_TEMP_ROOT.iterdir():
        if child.name == ".gitkeep":
            continue
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()


class _FixedTemporaryDirectory:
    def __init__(self, **_kwargs):
        self.name = str(TEST_TEMP_ROOT)

    def __enter__(self):
        _clean_fixture_files()
        return self.name

    def __exit__(self, *_args):
        _clean_fixture_files()


tempfile.TemporaryDirectory = _FixedTemporaryDirectory



def _phase1(*, complete_hypothesis=False):
    link = {
        "link_id": "L01",
        "order": 1,
        "name": "通勤场景",
        "direction": "随身解决方案",
        "audience": "通勤人群",
        "need": "快速完成清洁",
        "scene": "办公室",
        "core_claim_ids": ["C001"],
        "supporting_claim_ids": [],
        "visual_direction": "暖灰通勤场景，侧光，信息卡克制。",
    }
    if complete_hypothesis:
        link["hypothesis"] = {
            "persona": "注重整洁的通勤人群",
            "state": "时间紧张",
            "scene": "办公室午休",
            "trigger": "临时见客户",
            "job": "快速整理个人状态",
            "risk": "产品占空间且使用麻烦",
            "acceptable_price": "合理日用价格",
            "solution": "便携、易用的清洁产品",
        }
    return {
        "schema_version": "1.0",
        "status": "confirmed",
        "product_root": r"E:\产品\测试品",
        "strategy_markdown": r"E:\产品\测试品\策略.md",
        "product": {"product_id": "TEST-中文", "brand": "恒品", "name": "测试产品"},
        "claims": [{"claim_id": "C001", "evidence_asset_ids": ["P001"]}],
        "compliance": {"forbidden": ["治疗"]},
        "visual_system": {"palette": "蓝白"},
        "assets": [
            {
                "asset_id": "P001",
                "absolute_path": r"E:\产品\测试品\身份图.png",
                "relative_path": "身份图.png",
                "owner": "self",
                "reference_type": "identity",
                "product_form": "单包",
                "summary": "单包正面",
                "upload_to_image_api": True,
            },
            {
                "asset_id": "V001",
                "absolute_path": r"E:\产品\测试品\竞品.png",
                "relative_path": "竞品.png",
                "owner": "competitor",
                "reference_type": "visual",
                "upload_to_image_api": True,
            },
            {
                "asset_id": "P002",
                "absolute_path": r"E:\产品\测试品\证据.png",
                "relative_path": "证据.png",
                "owner": "self",
                "reference_type": "evidence",
                "upload_to_image_api": False,
            },
        ],
        "links": [link],
        "tasks": [
            {
                "task_id": "L01-M01",
                "link_id": "L01",
                "type": "main",
                "sequence": 1,
                "dimensions": "1440×1440",
                "product_form": "单包",
                "reference_asset_ids": ["P001", "V001"],
                "reference_bindings": [
                    {"asset_id": "P001", "purpose": "唯一产品身份基准", "include_in_api": True},
                    {"asset_id": "V001", "purpose": "仅学习构图", "include_in_api": False},
                ],
                "visual_brief": "产品在右，场景在左。",
            }
        ],
        "stage2_contract": {"forbidden_visible_terms": ["需人工复核"]},
    }


def _phase2():
    return {
        "schema_version": "1.0",
        "handoff_source": "phase1_handoff.json",
        "tasks": [
            {
                "task_id": "L01-M01",
                "visible_copy": {
                    "headline": "随身更从容",
                    "subtitle": "通勤场景",
                    "cards": ["便携", "易用"],
                    "footer": "测试产品",
                },
                "prompt_delta": {
                    "composition": "都市办公桌上的产品英雄镜头",
                    "visual_evidence": ["单包正面"],
                    "page_specific_constraints": ["不混入其他规格"],
                },
                "review_notes": ["人工核对包装"],
                "prompt_revision": 7,
            }
        ],
    }


def _set_all_gates_confirmed(template):
    result = deepcopy(template)
    gated_stages = {stage for stages in sw.CONFIRMATION_GATES.values() for stage in stages}
    for node in result["nodes"]:
        if node["stage"] in gated_stages:
            node["status"] = "confirmed"
    return result


class StatusAndHypothesisTests(unittest.TestCase):
    def test_stable_statuses_relations_and_sentence(self):
        self.assertEqual(sw.normalize_status("待复核"), "review")
        self.assertEqual(sw.normalize_status("outdated"), "stale")
        self.assertEqual(sw.normalize_relation("leads-to"), "leads_to")
        with self.assertRaises(sw.SaimaWorkflowError):
            sw.normalize_relation("executes")
        sentence = sw.compose_hypothesis_sentence(
            {
                "persona": "爱干净的通勤人群",
                "state": "时间紧张",
                "scene": "办公室午休",
                "trigger": "临时见客户",
                "job": "快速整理个人状态",
                "risk": "使用麻烦",
                "acceptable_price": "日用价格",
                "solution": "便携清洁产品",
            }
        )
        self.assertEqual(
            sentence,
            "爱干净的通勤人群，在时间紧张和办公室午休下，因为临时见客户，想完成快速整理个人状态，"
            "但担心使用麻烦，因此愿意用日用价格购买便携清洁产品。",
        )

    def test_missing_hypothesis_uses_explicit_placeholder(self):
        sentence = sw.compose_hypothesis_sentence({"persona": "通勤人群"})
        self.assertIn("待补充", sentence)
        self.assertTrue(sentence.endswith("。"))


class LocalInspectionTests(unittest.TestCase):
    def test_read_only_chinese_folder_scan_and_hints(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as temporary:
            root = Path(temporary) / "中文产品"
            nested = root / "素材"
            nested.mkdir(parents=True)
            image = nested / "身份图.PNG"
            image.write_bytes(b"stable-image-bytes")
            before = image.stat()
            result = sw.scan_product_folder(
                root,
                hints={
                    "素材/身份图.PNG": {
                        "owner": "self",
                        "reference_type": "identity",
                        "upload_to_image_api": True,
                        "classification": "classified",
                    }
                },
            )
            after = image.stat()
            self.assertTrue(result["read_only"])
            self.assertEqual(result["file_count"], 1)
            asset = result["assets"][0]
            self.assertEqual(asset["relative_path"], str(Path("素材") / "身份图.PNG"))
            self.assertEqual(asset["media_kind"], "image")
            self.assertEqual(asset["extension"], ".png")
            self.assertEqual(asset["classification"], "unclassified")
            self.assertEqual(asset["owner"], "self")
            self.assertEqual(asset["reference_type"], "identity")
            self.assertFalse(asset["upload_to_image_api"])
            self.assertEqual(len(asset["fingerprint"]), 64)
            self.assertEqual(before.st_size, after.st_size)
            self.assertEqual(before.st_mtime_ns, after.st_mtime_ns)
            again = sw.scan_product_folder(root, hints={"素材/身份图.PNG": {"owner": "self", "reference_type": "identity"}})
            self.assertEqual(asset["asset_id"], again["assets"][0]["asset_id"])

    def test_asset_ids_survive_rename_content_change_and_duplicates(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as temporary:
            root = Path(temporary) / "稳定素材"
            root.mkdir()
            original = root / "原名.png"
            original.write_bytes(b"same-image")
            first = sw.scan_product_folder(root)["assets"][0]

            renamed = root / "改名.png"
            original.rename(renamed)
            after_rename = sw.scan_product_folder(root)["assets"][0]
            self.assertEqual(first["asset_id"], after_rename["asset_id"])

            old_fingerprint = after_rename["fingerprint"]
            renamed.write_bytes(b"changed-image")
            after_change = sw.scan_product_folder(root)["assets"][0]
            self.assertEqual(after_rename["asset_id"], after_change["asset_id"])
            self.assertNotEqual(old_fingerprint, after_change["fingerprint"])

            (root / "副本.png").write_bytes(b"changed-image")
            with_duplicate = sw.scan_product_folder(root)
            ids = [item["asset_id"] for item in with_duplicate["assets"]]
            self.assertEqual(len(ids), 2)
            self.assertEqual(len(set(ids)), 2)
            self.assertIn(after_change["asset_id"], ids)
            self.assertEqual(ids, [item["asset_id"] for item in sw.scan_product_folder(root)["assets"]])

    def test_previous_assets_reuse_path_and_rename_ids_and_report_missing_duplicates(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as temporary:
            root = Path(temporary) / "历史素材"
            root.mkdir()
            payloads = {
                "保留.png": b"keep",
                "旧名.png": b"rename",
                "将缺失.png": b"missing",
                "重复甲.png": b"duplicate",
                "重复乙.png": b"duplicate",
            }
            for name, payload in payloads.items():
                (root / name).write_bytes(payload)
            initial = sw.scan_product_folder(root)
            initial_by_path = {item["relative_path"]: item for item in initial["assets"]}
            self.assertEqual(len({item["asset_id"] for item in initial["assets"]}), 5)

            (root / "保留.png").write_bytes(b"keep-updated")
            (root / "旧名.png").rename(root / "新名.png")
            (root / "将缺失.png").unlink()
            (root / "重复乙.png").rename(root / "重复改名.png")

            current = sw.scan_product_folder(root, previous_assets=initial["assets"])
            current_by_path = {item["relative_path"]: item for item in current["assets"]}
            self.assertEqual(current["previous_asset_count"], 5)
            self.assertEqual(current["matched_previous_asset_count"], 4)
            self.assertEqual(
                [item["asset_id"] for item in current["missing_assets"]],
                [initial_by_path["将缺失.png"]["asset_id"]],
            )
            self.assertEqual(current_by_path["保留.png"]["asset_id"], initial_by_path["保留.png"]["asset_id"])
            self.assertEqual(current_by_path["新名.png"]["asset_id"], initial_by_path["旧名.png"]["asset_id"])
            self.assertEqual(
                current_by_path["重复改名.png"]["asset_id"],
                initial_by_path["重复乙.png"]["asset_id"],
            )
            self.assertEqual(current_by_path["重复甲.png"]["asset_id"], initial_by_path["重复甲.png"]["asset_id"])

            duplicates = [
                item
                for item in current["assets"]
                if item["fingerprint"] == current_by_path["重复甲.png"]["fingerprint"]
            ]
            self.assertEqual(len({item["asset_id"] for item in duplicates}), 2)
            marked = [item for item in duplicates if item["duplicate_of_asset_id"]]
            self.assertEqual(len(marked), 1)
            self.assertIn(marked[0]["duplicate_of_asset_id"], {item["asset_id"] for item in duplicates})
            self.assertNotEqual(marked[0]["duplicate_of_asset_id"], marked[0]["asset_id"])

            repeated = sw.scan_product_folder(root, previous_assets=current)
            self.assertEqual(repeated["missing_assets"], [])
            self.assertEqual(
                [item["asset_id"] for item in repeated["assets"]],
                [item["asset_id"] for item in current["assets"]],
            )

    def test_rescan_preserves_manual_metadata_and_recomputes_upload_safety(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as temporary:
            root = Path(temporary) / "人工元数据"
            root.mkdir()
            (root / "身份.png").write_bytes(b"identity-v1")
            (root / "视觉参考.png").write_bytes(b"visual-reference")
            (root / "待分类.png").write_bytes(b"unknown")
            first = sw.scan_product_folder(root)
            previous = {item["relative_path"]: deepcopy(item) for item in first["assets"]}

            identity = previous["身份.png"]
            identity.update(
                {
                    "owner": "self",
                    "reference_type": "identity",
                    "classification": "review",
                    "upload_to_image_api": True,
                    "conversion_status": "completed",
                    "conversion_quality": "high",
                    "conversion_path": "C:/converted/identity.md",
                    "conversion_backend": "mineru",
                    "summary": "已人工确认的单包正面",
                    "product_form": "单包",
                    "tags": ["身份基准", "正面"],
                    "manual_note": "不得丢失",
                }
            )
            previous["视觉参考.png"].update(
                {
                    "owner": "competitor",
                    "reference_type": "visual",
                    "classification": "classified",
                    "upload_to_image_api": True,
                }
            )
            previous["待分类.png"].update(
                {
                    "owner": "unclassified",
                    "reference_type": "identity",
                    "classification": "classified",
                    "upload_to_image_api": True,
                }
            )
            (root / "身份.png").write_bytes(b"identity-v2")

            rescanned = sw.scan_product_folder(root, previous_assets=list(previous.values()))
            by_path = {item["relative_path"]: item for item in rescanned["assets"]}
            current_identity = by_path["身份.png"]
            self.assertEqual(current_identity["asset_id"], identity["asset_id"])
            self.assertEqual(current_identity["classification"], "classified")
            self.assertTrue(current_identity["upload_to_image_api"])
            for key in ("conversion_status", "conversion_quality", "conversion_path", "conversion_backend", "summary", "product_form", "tags", "manual_note"):
                self.assertEqual(current_identity[key], identity[key])
            self.assertNotEqual(current_identity["fingerprint"], identity["fingerprint"])
            self.assertFalse(by_path["视觉参考.png"]["upload_to_image_api"])
            self.assertEqual(by_path["视觉参考.png"]["classification"], "classified")
            self.assertFalse(by_path["待分类.png"]["upload_to_image_api"])
            self.assertEqual(by_path["待分类.png"]["classification"], "unclassified")

    def test_scan_excludes_generated_directories_but_keeps_ordinary_sources(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as temporary:
            root = Path(temporary) / "目录排除"
            files = {
                "原始普通目录/保留.png": b"keep",
                "普通conversions/仍保留.txt": b"ordinary",
                "saima_delivery/phase1_handoff.json": b"generated",
                "saima_delivery_v2/phase2_output.json": b"generated-v2",
                "final_delivery/result.png": b"final",
                "data/saima/conversions/document.md": b"converted",
                ".pack.building-123/temp.json": b"building",
            }
            for relative, payload in files.items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(payload)

            scanned = sw.scan_product_folder(root)
            self.assertEqual(
                {Path(item["relative_path"]).as_posix() for item in scanned["assets"]},
                {"原始普通目录/保留.png", "普通conversions/仍保留.txt"},
            )
            reasons = {item["reason"] for item in scanned["excluded_directories"]}
            self.assertEqual(
                reasons,
                {
                    "generated_saima_delivery",
                    "generated_final_delivery",
                    "generated_conversion_cache",
                    "generated_building_temp",
                },
            )
            included = sw.scan_product_folder(root, include_generated=True, include_hidden=True)
            self.assertEqual(included["file_count"], len(files))

    def test_scan_marks_competitor_path_without_promoting_it_to_fact(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as temporary:
            root = Path(temporary) / "来源安全"
            competitor = root / "竞品素材" / "误标身份.png"
            competitor.parent.mkdir(parents=True)
            competitor.write_bytes(b"competitor")
            scanned = sw.scan_product_folder(
                root,
                hints={
                    "竞品素材/误标身份.png": {
                        "owner": "self",
                        "reference_type": "identity",
                    }
                },
            )
            asset = scanned["assets"][0]
            self.assertEqual(asset["owner"], "self")
            self.assertTrue(asset["safety_competitor"])
            self.assertTrue(any(flag.startswith("competitor_path:") for flag in asset["safety_flags"]))
            self.assertEqual(asset["classification"], "unclassified")
            self.assertFalse(asset["upload_to_image_api"])

    def test_xlsx_inspection_reads_all_rows_without_openpyxl(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as temporary:
            workbook_path = Path(temporary) / "完整数据.xlsx"
            content_types = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
  <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
  <Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>
</Types>"""
            workbook = """<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
 <sheets><sheet name="产品信息" sheetId="1" r:id="rId1"/></sheets></workbook>"""
            rels = """<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
</Relationships>"""
            shared = """<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="2" uniqueCount="2">
 <si><t>款式编码</t></si><si><r><t>中文</t></r><r><t>名称</t></r></si></sst>"""
            sheet = """<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>
 <row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>
 <row r="2"><c r="A2"><v>7</v></c><c r="C2" t="inlineStr"><is><t>尾列</t></is></c></row>
 <row r="3"><c r="A3" t="b"><v>1</v></c><c r="B3"><f>A2*2</f><v>14</v></c></row>
 </sheetData><mergeCells count="1"><mergeCell ref="A4:B4"/></mergeCells></worksheet>"""
            with zipfile.ZipFile(workbook_path, "w") as archive:
                archive.writestr("[Content_Types].xml", content_types)
                archive.writestr("xl/workbook.xml", workbook)
                archive.writestr("xl/_rels/workbook.xml.rels", rels)
                archive.writestr("xl/sharedStrings.xml", shared)
                archive.writestr("xl/worksheets/sheet1.xml", sheet)
            result = sw.inspect_xlsx(workbook_path)
            self.assertEqual(result["backend"], "stdlib-zip-xml")
            self.assertTrue(result["full_rows"])
            self.assertEqual(result["sheet_count"], 1)
            inspected = result["sheets"][0]
            self.assertEqual(inspected["row_count"], 3)
            self.assertEqual(inspected["max_column"], 3)
            self.assertEqual(inspected["rows"][0]["values"], ["款式编码", "中文名称"])
            self.assertEqual(inspected["rows"][1]["values"], [7, None, "尾列"])
            self.assertTrue(inspected["rows"][2]["values"][0])
            self.assertEqual(inspected["rows"][2]["cells"][1]["formula"], "A2*2")
            self.assertEqual(inspected["merged_ranges"], ["A4:B4"])

    def test_pdf_conversion_inspection_is_explicit_and_read_only(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as temporary:
            pdf = Path(temporary) / "产品资料.pdf"
            pdf.write_bytes(b"%PDF-1.4\nminimal")
            before = pdf.stat()
            fallback = sw.inspect_pdf_conversion(
                pdf,
                mineru_command="definitely-not-a-real-mineru-command",
                fallback_available=True,
                fallback_backend="test-parser",
            )
            self.assertEqual(fallback["status"], "fallback_available")
            self.assertEqual(fallback["preferred_backend"], "test-parser")
            unsupported = sw.inspect_pdf_conversion(
                pdf,
                mineru_command="definitely-not-a-real-mineru-command",
                fallback_available=False,
            )
            self.assertEqual(unsupported["status"], "unsupported")
            self.assertFalse(unsupported["conversion_performed"])
            self.assertFalse(unsupported["source_modified"])
            self.assertEqual(before.st_mtime_ns, pdf.stat().st_mtime_ns)


class PackageAndPreviewTests(unittest.TestCase):
    def test_import_is_stable_and_missing_hypothesis_is_review(self):
        imported = sw.import_saima_packages(_phase1(), _phase2())
        repeated = sw.import_saima_packages(_phase1(), _phase2())
        self.assertEqual(imported["settings"]["workflow"], "saima-v1")
        self.assertEqual([node["id"] for node in imported["nodes"]], [node["id"] for node in repeated["nodes"]])
        self.assertTrue(all(node["type"] in {"saima-form", "saima-transform"} for node in imported["nodes"]))
        self.assertTrue(all(edge["channel"] == "semantic" for edge in imported["connections"]))
        operations = {
            node["data"].get("operation")
            for node in imported["nodes"]
            if node["type"] == "saima-transform"
        }
        self.assertTrue(
            {"parse_assets", "extract_facts", "generate_hypotheses", "generate_selling_visual", "compile_tasks", "compile_prompts"}
            <= operations
        )
        hypothesis_node = next(node for node in imported["nodes"] if node["stage"] == "link-hypotheses")
        self.assertEqual(hypothesis_node["status"], "review")
        hypothesis = hypothesis_node["data"]["links"][0]["hypothesis"]
        self.assertEqual(set(hypothesis["missing_fields"]), set(sw.HYPOTHESIS_FIELDS) - {"scene"})
        self.assertEqual(hypothesis["status"], "review")
        materials = next(node for node in imported["nodes"] if node["stage"] == "materials")
        competitor = next(asset for asset in materials["data"]["assets"] if asset["asset_id"] == "V001")
        self.assertFalse(competitor["upload_to_image_api"])

    def test_round_trip_compiles_compatible_phase_packages(self):
        imported = sw.import_saima_packages(_phase1(complete_hypothesis=True), _phase2())
        imported = _set_all_gates_confirmed(imported)
        compiled = sw.compile_saima_packages(imported)
        phase1 = compiled["phase1_handoff"]
        self.assertEqual(phase1["schema_version"], "1.0")
        self.assertEqual(phase1["status"], "confirmed")
        self.assertEqual(phase1["product"]["product_id"], "TEST-中文")
        self.assertIn("hypothesis", phase1["links"][0])
        self.assertIn("hypothesis_sentence", phase1["links"][0])
        self.assertEqual(phase1["links"][0]["hypothesis"]["status"], "confirmed")
        self.assertFalse(next(item for item in phase1["assets"] if item["asset_id"] == "V001")["upload_to_image_api"])
        phase2 = compiled["phase2_output"]
        self.assertEqual(set(phase2), {"schema_version", "handoff_source", "tasks"})
        self.assertEqual(
            set(phase2["tasks"][0]),
            {"task_id", "visible_copy", "prompt_delta", "review_notes"},
        )

    def test_frontend_stage_aliases_and_candidate_payload_compile(self):
        imported = _set_all_gates_confirmed(sw.import_saima_packages(_phase1(complete_hypothesis=True), _phase2()))
        aliases = {
            "materials": "materials",
            "product-facts": "product_facts",
            "link-hypotheses": "link_hypotheses",
            "visual-directions": "selling_visual",
            "page-tasks": "page_tasks",
            "generation-tasks": "prompt_compilation",
        }
        frontend_nodes = []
        for node in imported["nodes"]:
            if node["stage"] not in aliases:
                continue
            item = deepcopy(node)
            original_stage = item["stage"]
            item["stage"] = aliases[original_stage]
            if original_stage == "materials":
                meta = item["data"].pop("handoffMeta")
                item["data"]["productRoot"] = meta["product_root"]
            elif original_stage == "visual-directions":
                item["data"]["links"] = item["data"].pop("linkVisualDirections")
            elif original_stage == "generation-tasks":
                tasks = item["data"].pop("tasks")
                item["data"] = {
                    "candidate": {"tasks": tasks},
                    "handoffSource": item["data"].get("handoff_source"),
                }
            frontend_nodes.append(item)

        compiled = sw.compile_saima_packages({"nodes": frontend_nodes})
        self.assertEqual(compiled["phase1_handoff"]["status"], "confirmed")
        self.assertEqual(compiled["phase1_handoff"]["product_root"], _phase1()["product_root"])
        self.assertEqual(compiled["phase1_handoff"]["links"][0]["visual_direction"], "暖灰通勤场景，侧光，信息卡克制。")
        self.assertEqual(compiled["phase2_output"]["tasks"][0]["task_id"], "L01-M01")

    def test_competitor_evidence_is_removed_and_hypothesis_metadata_survives(self):
        phase1 = _phase1(complete_hypothesis=True)
        competitor = next(item for item in phase1["assets"] if item["asset_id"] == "V001")
        competitor["reference_type"] = "identity"
        phase1["claims"][0]["evidenceRefs"] = [{"assetId": "P001"}, {"assetId": "V001"}]
        phase1["links"][0]["hypothesis"]["evidence_refs"] = ["P001"]
        phase1["links"][0]["hypothesis"]["gaps"] = ["price_precision"]

        imported = sw.import_saima_packages(phase1, _phase2())
        materials = next(node for node in imported["nodes"] if node["stage"] == "materials")
        normalized_competitor = next(item for item in materials["data"]["assets"] if item["asset_id"] == "V001")
        self.assertEqual(normalized_competitor["reference_type"], "unclassified")
        self.assertEqual(normalized_competitor["classification_issue"], "competitor_reference_type_not_allowed")
        self.assertFalse(normalized_competitor["upload_to_image_api"])

        compiled = sw.compile_phase1_handoff(imported)
        claim = compiled["claims"][0]
        self.assertEqual(claim["evidenceRefs"], [{"assetId": "P001"}])
        self.assertEqual(claim["rejected_evidence_refs"], ["V001"])
        self.assertEqual(claim["status"], "review")
        hypothesis = compiled["links"][0]["hypothesis"]
        self.assertEqual(hypothesis["evidence_refs"], ["P001"])
        self.assertEqual(hypothesis["gaps"], ["price_precision"])

    def test_mislabeled_competitor_path_and_provenance_are_forced_out_everywhere(self):
        phase1 = _phase1(complete_hypothesis=True)
        identity = next(item for item in phase1["assets"] if item["asset_id"] == "P001")
        identity.update(
            {
                "owner": "self",
                "reference_type": "identity",
                "absolute_path": "E:/products/竞品/identity.png",
                "upload_to_image_api": True,
            }
        )
        evidence = next(item for item in phase1["assets"] if item["asset_id"] == "P002")
        evidence.update(
            {
                "owner": "self",
                "reference_type": "evidence",
                "upload_to_image_api": True,
                "provenance": {"owner": "self", "type": "benchmark"},
            }
        )
        phase1["claims"][0]["evidence_asset_ids"] = ["P001", "P002"]
        phase1["tasks"][0]["reference_asset_ids"] = ["P001", "P002"]
        phase1["tasks"][0]["reference_bindings"] = [
            {"asset_id": "P001", "purpose": "mislabeled identity", "include_in_api": True},
            {"asset_id": "P002", "purpose": "mislabeled evidence", "include_in_api": True},
        ]

        imported = _set_all_gates_confirmed(sw.import_saima_packages(phase1, _phase2()))
        materials = next(node for node in imported["nodes"] if node["stage"] == "materials")
        assets = {item["asset_id"]: item for item in materials["data"]["assets"]}
        for asset_id in ("P001", "P002"):
            self.assertEqual(assets[asset_id]["owner"], "competitor")
            self.assertTrue(assets[asset_id]["safety_competitor"])
            self.assertFalse(assets[asset_id]["upload_to_image_api"])

        compiled = sw.compile_phase1_handoff(imported)
        self.assertEqual(compiled["claims"][0]["evidence_asset_ids"], [])
        self.assertEqual(compiled["claims"][0]["rejected_evidence_refs"], ["P001", "P002"])
        self.assertEqual(sw.compile_generation_tasks(imported)[0]["reference_asset_ids"], [])

        preview = sw.compile_generation_preview(imported, "L01-M01", require_existing_paths=False)
        competitor_ids = {
            item["asset_id"]
            for item in preview["blockers"]
            if item["code"] == "competitor_reference"
        }
        self.assertEqual(competitor_ids, {"P001", "P002"})

    def test_confirmed_status_cannot_spoof_empty_gate_content(self):
        imported = _set_all_gates_confirmed(sw.import_saima_packages(_phase1(complete_hypothesis=True), _phase2()))
        materials = next(node for node in imported["nodes"] if node["stage"] == "materials")
        materials["data"]["assets"] = []
        self.assertEqual(sw.compile_phase1_handoff(imported)["status"], "draft")
        preview = sw.compile_generation_preview(imported, "L01-M01")
        invalid = [item for item in preview["blockers"] if item["code"] == "gate_content_invalid"]
        self.assertTrue(invalid)
        self.assertTrue(any(item["stage"] == "materials" for item in invalid))
        self.assertFalse(preview["gates"]["materials"]["confirmed"])

    def test_structured_visual_direction_requires_all_components_and_compiles_text(self):
        imported = _set_all_gates_confirmed(sw.import_saima_packages(_phase1(complete_hypothesis=True), _phase2()))
        visual_node = next(node for node in imported["nodes"] if node["stage"] == "visual-directions")
        direction = {
            "atmosphere": "清晨通勤桌面",
            "primary_color": "暖灰",
            "secondary_color": "橙色",
            "lighting": "柔和侧光",
            "background_elements": ["电脑", "通勤包"],
            "information_components": ["场景标签", "卖点卡"],
        }
        visual_node["data"]["linkVisualDirections"][0]["visual_direction"] = direction
        compiled = sw.compile_phase1_handoff(imported)
        self.assertEqual(compiled["status"], "confirmed")
        self.assertEqual(
            compiled["links"][0]["visual_direction"],
            "场景氛围：清晨通勤桌面；色彩：暖灰搭配橙色；光感：柔和侧光；"
            "背景元素：电脑、通勤包；信息组件：场景标签、卖点卡",
        )

        visual_node["data"]["linkVisualDirections"][0]["visual_direction"] = {
            "atmosphere": "清晨通勤桌面",
            "primary_color": "",
            "lighting": "",
            "information_components": [],
        }
        self.assertEqual(sw.compile_phase1_handoff(imported)["status"], "draft")
        preview = sw.compile_generation_preview(imported, "L01-M01")
        messages = [
            item["message"]
            for item in preview["blockers"]
            if item["code"] == "gate_content_invalid" and item["stage"] == "visual-directions"
        ]
        self.assertTrue(messages)
        self.assertIn("色彩", messages[0])
        self.assertIn("光感", messages[0])
        self.assertIn("信息组件", messages[0])

    def test_preview_hard_blocks_unconfirmed_gates(self):
        imported = sw.import_saima_packages(_phase1(complete_hypothesis=True), _phase2())
        next(node for node in imported["nodes"] if node["stage"] == "materials")["status"] = "review"
        preview = sw.compile_generation_preview(imported, "L01-M01")
        self.assertTrue(preview["blocked"])
        codes = {item["code"] for item in preview["blockers"]}
        self.assertIn("gate_not_confirmed", codes)

    def test_preview_success_includes_filtered_refs_prompt_revision_and_metadata(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as temporary:
            identity_path = Path(temporary) / "身份图.png"
            identity_path.write_bytes(b"\x89PNG\r\n\x1a\nidentity")
            phase1 = _phase1(complete_hypothesis=True)
            next(item for item in phase1["assets"] if item["asset_id"] == "P001")["absolute_path"] = str(identity_path)
            imported = _set_all_gates_confirmed(sw.import_saima_packages(phase1, _phase2()))
            preview = sw.compile_generation_preview(imported, "L01-M01", provider="local-fake", model="fake-image")
            self.assertTrue(preview["ok"], preview["blockers"])
            self.assertEqual(preview["size"], {"width": 1440, "height": 1440, "text": "1440x1440"})
            self.assertEqual(preview["prompt_revision"], 7)
            self.assertEqual([item["asset_id"] for item in preview["references"]], ["P001"])
            self.assertIn({"asset_id": "V001", "reason": "not_selected_for_api"}, preview["filtered_references"])
            self.assertEqual(preview["filtered_reference_paths"], [str(identity_path)])
            self.assertEqual(preview["request_metadata"]["product_id"], "TEST-中文")
            self.assertEqual(preview["request_metadata"]["task_id"], "L01-M01")
            self.assertEqual(preview["provider"], "local-fake")
            self.assertEqual(preview["model"], "fake-image")
            self.assertIn("参考图说明：", preview["prompt"])
            self.assertIn("画面描述：", preview["prompt"])
            self.assertIn("页面中需要带出的文字：", preview["prompt"])
            self.assertNotIn("人工核对包装", preview["prompt"])
            self.assertIn("不混入其他规格", preview["prompt"])

    def test_preview_blocks_competitor_unapproved_size_and_identity_errors(self):
        imported = _set_all_gates_confirmed(sw.import_saima_packages(_phase1(complete_hypothesis=True), _phase2()))
        page_node = next(node for node in imported["nodes"] if node["stage"] == "page-tasks")
        task = page_node["data"]["tasks"][0]
        task.pop("dimensions")
        task["reference_bindings"] = [
            {"asset_id": "V001", "include_in_api": True},
            {"asset_id": "P002", "include_in_api": True},
        ]
        preview = sw.compile_generation_preview(imported, "L01-M01")
        codes = {item["code"] for item in preview["blockers"]}
        self.assertIn("size_missing", codes)
        self.assertIn("competitor_reference", codes)
        self.assertIn("reference_unapproved", codes)
        self.assertIn("identity_reference_not_first", codes)
        self.assertEqual(preview["references"], [])

    def test_semantic_staleness_does_not_follow_legacy_execution_edges(self):
        nodes = [
            {"id": "a", "stage": "a", "status": "confirmed", "revision": 1, "data": {}},
            {"id": "b", "stage": "b", "status": "confirmed", "revision": 1, "data": {}},
            {"id": "c", "stage": "c", "status": "confirmed", "revision": 1, "data": {}},
        ]
        edges = [
            {"from": "a", "to": "b", "channel": "semantic", "relation": "derives"},
            {"from": "b", "to": "c"},
        ]
        updated = sw.mark_downstream_stale(nodes, edges, "a", reason="manual_edit")
        by_id = {node["id"]: node for node in updated}
        self.assertEqual(by_id["a"]["revision"], 2)
        self.assertEqual(by_id["b"]["status"], "stale")
        self.assertEqual(by_id["b"]["staleReason"], "manual_edit")
        self.assertEqual(by_id["c"]["status"], "confirmed")
        self.assertEqual(nodes[0]["revision"], 1)


    def test_saima_channel_cycle_never_marks_source_stale(self):
        nodes = [
            {"id": "a", "stage": "a", "status": "confirmed", "revision": 4, "data": {}},
            {"id": "b", "stage": "b", "status": "confirmed", "revision": 2, "data": {}},
        ]
        edges = [
            {"from": "a", "to": "b", "channel": "saima", "relation": "derives"},
            {"from": "b", "to": "a", "channel": "semantic", "relation": "requires"},
        ]
        updated = sw.mark_downstream_stale(nodes, edges, "a", reason="manual_edit")
        by_id = {node["id"]: node for node in updated}
        self.assertEqual(by_id["a"]["status"], "confirmed")
        self.assertEqual(by_id["a"]["revision"], 5)
        self.assertEqual(by_id["b"]["status"], "stale")
        self.assertEqual(by_id["b"]["upstreamRevisions"], {"a": 4})


class DeliveryArtifactTests(unittest.TestCase):
    def test_versioned_delivery_contains_compatible_json_markdown_and_workbooks(self):
        graph = _set_all_gates_confirmed(sw.import_saima_packages(_phase1(complete_hypothesis=True), _phase2()))
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as temporary:
            desired = Path(temporary) / "赛马交付包"
            manifest = sw.compile_delivery_artifacts(graph, desired)
            self.assertEqual(Path(manifest["output_dir"]), desired.resolve())
            self.assertFalse(manifest["versioned"])
            self.assertEqual(manifest["task_count"], 1)

            disk_manifest = json.loads((desired / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(disk_manifest, manifest)
            for name in manifest["artifacts"]:
                self.assertTrue((desired / name).exists(), name)
            self.assertTrue((desired / "final_delivery").is_dir())
            final_index = json.loads((desired / "final_delivery" / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(final_index["task_count"], 1)
            self.assertEqual(len(final_index["files"]), 6)
            for name in final_index["files"]:
                self.assertEqual((desired / name).read_bytes(), (desired / "final_delivery" / name).read_bytes())

            phase1 = json.loads((desired / "phase1_handoff.json").read_text(encoding="utf-8"))
            phase2 = json.loads((desired / "phase2_output.json").read_text(encoding="utf-8"))
            compiled = json.loads((desired / "compiled_tasks.json").read_text(encoding="utf-8"))
            self.assertEqual(phase1["schema_version"], "1.0")
            self.assertEqual(phase2["tasks"][0]["task_id"], "L01-M01")
            self.assertEqual(compiled["tasks"][0]["reference_asset_ids"], ["P001"])
            self.assertNotIn("竞品.png", str(compiled["tasks"][0]["reference_paths"]))

            strategy = next(desired.glob("*_赛马策略与必要信息.md"))
            self.assertIn("## 链接核心假设", strategy.read_text(encoding="utf-8"))

            display_path = next(desired.glob("*_主图与详情页生图任务表.xlsx"))
            display = sw.inspect_xlsx(display_path)
            self.assertEqual(
                [sheet["name"] for sheet in display["sheets"]],
                ["产品必要信息", "主图提示词", "SKU图提示词", "详情页提示词"],
            )
            main_sheet = next(sheet for sheet in display["sheets"] if sheet["name"] == "主图提示词")
            self.assertEqual(main_sheet["rows"][0]["values"][0], "主图编号")
            self.assertEqual(main_sheet["row_count"], 2)
            final_display = sw.inspect_xlsx(desired / "final_delivery" / display_path.name)
            self.assertEqual(final_display["sheets"][1]["row_count"], 2)

            script_path = next(desired.glob("*_脚本生图交接表.xlsx"))
            script = sw.inspect_xlsx(script_path)
            self.assertEqual(script["sheets"][0]["row_count"], 2)
            self.assertEqual(
                script["sheets"][0]["rows"][0]["values"],
                ["说明", "参考图的位置", "生成提示词"],
            )
            self.assertEqual(sw.inspect_xlsx(desired / "final_delivery" / script_path.name)["sheets"][0]["row_count"], 2)

            second = sw.compile_delivery_artifacts(graph, desired)
            self.assertTrue(second["versioned"])
            self.assertEqual(Path(second["output_dir"]).name, "赛马交付包_v2")
            self.assertTrue(Path(second["output_dir"]).is_dir())


class AtomicRunStoreTests(unittest.TestCase):
    def test_persistence_atomic_update_idempotency_and_conflict(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as temporary:
            moments = iter(("2026-07-22T01:00:00Z", "2026-07-22T01:00:01Z", "2026-07-22T01:00:02Z"))
            path = Path(temporary) / "runs" / "saima_runs.json"
            store = sw.AtomicJSONRunStore(path, clock=lambda: next(moments))
            created = store.create_run(
                {
                    "product_id": "TEST-中文",
                    "link_id": "L01",
                    "task_id": "L01-M01",
                    "prompt_revision": 7,
                    "provider": "fake",
                    "request_id": "",
                },
                run_id="run-1",
                idempotency_key="click-1",
            )
            duplicate = store.create_run(
                {"task_id": "different"},
                run_id="run-2",
                idempotency_key="click-1",
            )
            self.assertEqual(duplicate["run_id"], "run-1")
            updated = store.transition_run(
                "run-1",
                "running",
                request_id="provider-request-1",
                expected_revision=created["revision"],
            )
            self.assertEqual(updated["revision"], 2)
            self.assertEqual(updated["request_id"], "provider-request-1")
            with self.assertRaises(sw.RunStoreConflict):
                store.update_run("run-1", {"status": "failed"}, expected_revision=1)
            reloaded = sw.AtomicJSONRunStore(path)
            persisted = reloaded.get_run("run-1")
            self.assertEqual(persisted["status"], "running")
            self.assertEqual(reloaded.list_runs(task_id="L01-M01")[0]["run_id"], "run-1")
            parsed = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(parsed["runs"]["run-1"]["revision"], 2)
            self.assertEqual(list(path.parent.glob("*.tmp")), [])


    def test_run_status_typos_are_rejected(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as temporary:
            store = sw.AtomicJSONRunStore(Path(temporary) / "runs.json")
            with self.assertRaises(sw.SaimaWorkflowError):
                store.create_run({"task_id": "T1"}, status="runnning")
            created = store.create_run({"task_id": "T1"}, run_id="run-1")
            self.assertEqual(created["status"], "draft")
            with self.assertRaises(sw.SaimaWorkflowError):
                store.list_runs(status="compeleted")
            with self.assertRaises(sw.SaimaWorkflowError):
                store.update_run("run-1", {"status": "suceeded"})


if __name__ == "__main__":
    unittest.main()
