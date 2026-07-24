import tempfile
import unittest
import json
import shutil
from copy import deepcopy
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

import saima_api
import saima_workflow as sw


def _verified_product(colors=None):
    evidence = ["I-RED"]
    values = {
        "product_id": "P-001",
        "brand": "恒品",
        "name": "测试品",
        "category": "日用",
        "is_medical_device": False,
        "primary_skus": [
            {"color": color, "status": "verified", "evidence_asset_ids": [f"I-{color.upper()}"]}
            for color in (colors or [])
        ],
    }
    return {
        field: {"value": value, "status": "verified", "evidence_asset_ids": evidence}
        for field, value in values.items()
    }


def _compiler_nodes(colors=("red", "blue")):
    assets = [
        {"asset_id": "I-RED", "owner": "self", "reference_type": "identity", "color": "red", "upload_to_image_api": True},
        {"asset_id": "I-BLUE", "owner": "self", "reference_type": "identity", "color": "blue", "upload_to_image_api": True},
        {"asset_id": "E-001", "owner": "self", "reference_type": "evidence", "upload_to_image_api": True},
    ]
    return [
        {"id": "materials", "stage": "materials", "status": "confirmed", "data": {"assets": assets}},
        {
            "id": "facts",
            "stage": "product-facts",
            "status": "confirmed",
            "data": {
                "product": _verified_product(colors),
                "facts": [],
                "claims": [{"claim_id": "C-001", "status": "verified", "evidence_asset_ids": ["E-001"]}],
            },
        },
        {
            "id": "links",
            "stage": "link-hypotheses",
            "status": "confirmed",
            "data": {
                "links": [
                    {
                        "link_id": "L01",
                        "order": 1,
                        "core_claim_ids": ["C-001"],
                        "hypothesis": {
                            "persona": "通勤人群", "state": "忙碌", "scene": "办公室", "trigger": "外出",
                            "job": "整理物品", "risk": "使用麻烦", "acceptable_price": "日用价格", "solution": "测试品",
                        },
                    }
                ]
            },
        },
    ]


class DeterministicCompilerTests(unittest.TestCase):
    def test_compiles_five_main_color_skus_and_detail_map_stably(self):
        first = sw.compile_page_tasks(_compiler_nodes())
        second = sw.compile_page_tasks(deepcopy(_compiler_nodes()))
        self.assertEqual(first, second)
        self.assertEqual(first["compiler_contract"]["name"], sw.PAGE_TASK_COMPILER_NAME)
        self.assertTrue(first["product_field_validation"]["valid"])
        tasks = first["tasks"]
        self.assertEqual(len([task for task in tasks if task["type"] == "main"]), 5)
        skus = [task for task in tasks if task["type"] == "sku"]
        self.assertEqual([task["variant"]["label"] for task in skus], ["blue", "red"])
        self.assertEqual([task["identity_asset_id"] for task in skus], ["I-BLUE", "I-RED"])
        self.assertEqual(len([task for task in tasks if task["type"] == "detail"]), 10)
        self.assertEqual(len(first["detail_page_map"]), 10)
        required = {
            "task_id", "stable_id", "product_id", "link_id", "type", "identity_bindings",
            "evidence_bindings", "visible_copy", "prompt_delta", "dimensions", "risks", "status", "review",
        }
        self.assertTrue(all(required <= set(task) for task in tasks))
        self.assertEqual(len({task["stable_id"] for task in tasks}), len(tasks))
        self.assertTrue(all(task["dimensions"] == "1440x1440" for task in tasks if task["type"] in {"main", "sku"}))
        self.assertTrue(all(task["dimensions"] == "1440x1920" for task in tasks if task["type"] == "detail"))
        self.assertTrue(all(not task["visible_copy"]["headline"] for task in tasks))

    def test_missing_colors_emits_one_review_sku_without_inventing_a_label(self):
        compiled = sw.compile_page_tasks(_compiler_nodes(colors=()))
        skus = [task for task in compiled["tasks"] if task["type"] == "sku"]
        self.assertEqual(len(skus), 1)
        self.assertEqual(skus[0]["variant"]["label"], "")
        self.assertEqual(skus[0]["status"], "review")
        self.assertTrue(any("未提供颜色或 SKU 事实" in note for note in skus[0]["review_notes"]))

    def test_product_fields_validate_evidence_and_states_individually(self):
        product = _verified_product(("red",))
        product["brand"] = {"value": "恒品", "status": "verified", "evidence_asset_ids": ["COMP"]}
        product["category"] = {"value": "日用", "status": "typo", "evidence_asset_ids": ["I-RED"]}
        product["name"] = {"value": "测试品", "status": "rejected", "evidence_asset_ids": ["I-RED"]}
        result = sw.validate_product_facts(
            product,
            assets=[
                {"asset_id": "I-RED", "owner": "self", "reference_type": "identity"},
                {"asset_id": "COMP", "owner": "competitor", "reference_type": "visual"},
            ],
        )
        self.assertFalse(result["valid"])
        self.assertEqual(result["by_field"]["brand"]["status"], "review")
        self.assertEqual(result["by_field"]["brand"]["rejected_evidence_refs"], ["COMP"])
        self.assertEqual(result["by_field"]["category"]["status"], "review")
        self.assertIn("invalid_status:typo", result["by_field"]["category"]["review_reasons"])
        self.assertEqual(result["by_field"]["name"]["status"], "rejected")

    def test_legacy_1_0_import_marks_missing_contract_fields_for_review(self):
        phase1 = {
            "schema_version": "1.0", "status": "confirmed",
            "product": {"product_id": "OLD", "brand": "恒品", "name": "旧任务"},
            "claims": [], "assets": [], "links": [],
            "tasks": [{"task_id": "OLD-M01", "link_id": "OLD-L", "type": "main", "dimensions": "1440x1440"}],
        }
        imported = sw.import_saima_packages(phase1)
        facts = next(node for node in imported["nodes"] if node["stage"] == "product-facts")
        page = next(node for node in imported["nodes"] if node["stage"] == "page-tasks")
        self.assertEqual(facts["status"], "review")
        task = page["data"]["tasks"][0]
        self.assertEqual(task["contract_status"], "review")
        self.assertEqual(task["dimensions"], "1440x1440")
        self.assertNotIn("product_id", task)


class GateAndVisualTests(unittest.TestCase):
    def test_visual_duplicate_uses_normalized_component_signature(self):
        nodes = _compiler_nodes()
        links = deepcopy(nodes[2]["data"]["links"])
        links.append({**deepcopy(links[0]), "link_id": "L02", "order": 2})
        nodes[2]["data"]["links"] = links
        direction_a = {
            "scene": "办公 桌面", "primary_color": "蓝", "secondary_color": "白",
            "light": "柔 光", "information_components": ["卖点 卡"],
        }
        direction_b = {
            "scene": "办公桌面", "primary_color": "蓝", "secondary_color": "白",
            "light": "柔光", "information_components": ["卖点卡"],
        }
        nodes.append({"stage": "visual-directions", "status": "confirmed", "data": {"visual_system": {"palette": "x"}, "links": [
            {"link_id": "L01", "visual_direction": direction_a},
            {"link_id": "L02", "visual_direction": direction_b},
        ]}})
        messages = [message for stage, message in sw._phase1_content_issues(nodes) if stage == "visual-directions"]
        self.assertTrue(any("scene, color, light, components" in message for message in messages), messages)
        nodes[-1]["data"]["links"][1]["visual_direction"]["primary_color"] = "红"
        messages = [message for stage, message in sw._phase1_content_issues(nodes) if stage == "visual-directions"]
        self.assertFalse(any("未形成区分" in message for message in messages), messages)

    def test_gate_four_covers_page_and_generation_contract(self):
        source = _compiler_nodes()
        compiled = sw.compile_page_tasks(source)
        for task in compiled["tasks"]:
            task["status"] = "confirmed"
        nodes = [
            *source,
            {"stage": "visual-directions", "status": "confirmed", "data": {"visual_system": {"palette": "blue"}, "links": [{"link_id": "L01", "visual_direction": {"scene": "办公室", "primary_color": "蓝", "light": "侧光", "information_components": ["卡片"]}}]}},
            {"stage": "page-tasks", "status": "confirmed", "data": compiled},
            {"stage": "generation-tasks", "status": "review", "data": {"tasks": []}},
        ]
        preview = sw.compile_generation_preview(nodes, compiled["tasks"][0]["task_id"], require_existing_paths=False)
        generation_blockers = [item for item in preview["blockers"] if item.get("stage") == "generation-tasks"]
        self.assertTrue(any(item["code"] == "gate_not_confirmed" for item in generation_blockers))
        self.assertTrue(any(item["code"] == "gate_content_invalid" for item in generation_blockers))
        self.assertFalse(preview["gates"]["generation"]["confirmed"])


class DeliverySupplementTests(unittest.TestCase):
    def test_export_keeps_main_long_and_copies_only_approved_local_result_with_lineage(self):
        root = Path(__file__).resolve().parent / "fixtures" / "saima_delivery_p0"
        if root.exists():
            shutil.rmtree(root)
        root.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        approved_image = root / "approved.png"
        approved_image.write_bytes(b"approved-local-image")
        phase1 = {
            "schema_version": "1.0", "status": "confirmed",
            "product": {"product_id": "LONG-1", "brand": "恒品", "name": "长图测试"},
            "claims": [], "assets": [], "links": [{"link_id": "L01", "order": 1}],
            "tasks": [
                {"task_id": "L01-M01", "link_id": "L01", "type": "main", "sequence": 1, "dimensions": "1440x1440"},
                {"task_id": "L01-ML01", "link_id": "L01", "type": "main_long", "sequence": 1, "dimensions": "1440x1920"},
            ],
        }
        phase2 = {"schema_version": "1.0", "tasks": [
            {"task_id": "L01-M01", "visible_copy": {"headline": "方图"}, "prompt_delta": {"composition": "方图构图"}},
            {"task_id": "L01-ML01", "visible_copy": {"headline": "长图"}, "prompt_delta": {"composition": "长图适配"}},
        ]}
        graph = sw.import_saima_packages(phase1, phase2)
        generation = next(node for node in graph["nodes"] if node["stage"] == "generation-tasks")
        long_task = next(task for task in generation["data"]["tasks"] if task["task_id"] == "L01-ML01")
        long_task.update({
            "decision": "approved", "run_id": "run-long", "rework_of": "run-square",
            "result": {"local_path": str(approved_image)},
        })
        compiled = sw.compile_generation_tasks(graph)
        self.assertIn("main_long", {task["type"] for task in compiled})
        manifest = sw.compile_delivery_artifacts(graph, root / "delivery")
        delivery = Path(manifest["output_dir"])
        display = sw.inspect_xlsx(next(delivery.glob("*_主图与详情页生图任务表.xlsx")))
        main_sheet = next(sheet for sheet in display["sheets"] if sheet["name"] == "主图提示词")
        self.assertEqual(main_sheet["row_count"], 3)
        index = json.loads((delivery / "final_delivery" / "index.json").read_text(encoding="utf-8"))
        result = next(item for item in index["approved_results"] if item.get("local_path") == str(approved_image.resolve()))
        self.assertEqual(result["rework_of"], "run-square")
        self.assertTrue((delivery / "final_delivery" / result["copied_file"]).is_file())
class APICompilerTests(unittest.TestCase):
    def test_compile_tasks_transform_never_calls_llm(self):
        async def forbidden_llm(_payload):
            raise AssertionError("compile_tasks must not call an LLM")

        async def unused_image(_payload):
            raise AssertionError("unused")

        root = Path(__file__).resolve().parent / "fixtures" / "saima_compiler_p0"
        root.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        app = FastAPI()
        app.include_router(saima_api.build_router(
            workflow=sw,
            run_store=sw.AtomicJSONRunStore(root / "runs.json"),
            output_dir=str(root / "out"),
            llm_callback=forbidden_llm,
            image_callback=unused_image,
        ))
        target = {"id": "page", "stage": "page_tasks", "status": "empty", "revision": 0, "data": {"tasks": []}}
        with TestClient(app) as client:
            response = client.post("/api/saima/transform", json={
                "operation": "compile_tasks", "nodes": _compiler_nodes(), "target_node": target,
                "candidate_data": {"tasks": [{"task_id": "LLM-FREEFORM"}]},
            })
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertTrue(payload["deterministic"])
        self.assertEqual(payload["model"], "deterministic-page-task-compiler")
        self.assertEqual(len([task for task in payload["node"]["data"]["tasks"] if task["type"] == "main"]), 5)
        self.assertNotIn("LLM-FREEFORM", {task["task_id"] for task in payload["node"]["data"]["tasks"]})


if __name__ == "__main__":
    unittest.main()