import shutil
import unittest
from copy import deepcopy
from pathlib import Path

from PIL import Image

import saima_api
import saima_workflow as workflow
from tests.test_saima_api import _packages


FIXTURE_ROOT = Path(__file__).resolve().parent / "fixtures" / "saima_long_reference"


class SaimaLongAdaptationReferenceTests(unittest.TestCase):
    def setUp(self):
        if FIXTURE_ROOT.exists():
            shutil.rmtree(FIXTURE_ROOT)
        (FIXTURE_ROOT / "output").mkdir(parents=True)

    def tearDown(self):
        if FIXTURE_ROOT.exists():
            shutil.rmtree(FIXTURE_ROOT)

    def test_approved_square_result_is_second_reference_and_never_silently_dropped(self):
        identity = FIXTURE_ROOT / "identity.png"
        approved = FIXTURE_ROOT / "output" / "approved.png"
        Image.new("RGB", (80, 120), "white").save(identity)
        Image.new("RGB", (120, 80), "blue").save(approved)
        graph = _packages(identity)
        page = next(node for node in graph["nodes"] if node["stage"] == "page-tasks")
        generation = next(node for node in graph["nodes"] if node["stage"] == "generation-tasks")
        source = deepcopy(page["data"]["tasks"][0])
        source.update(
            {
                "task_id": "L01-M01-LONG",
                "type": "main_long",
                "task_kind": "main_long",
                "dimensions": "1440x1920",
                "is_long_adaptation": True,
                "adaptation_source_run_id": "run-square",
                "approved_result_reference": {
                    "run_id": "run-square",
                    "images": ["/output/approved.png"],
                    "usage": "visual_style_reference",
                    "identity_reference_must_remain_first": True,
                },
            }
        )
        page["data"]["tasks"].append(source)
        generation["data"]["tasks"].append(
            {
                "task_id": source["task_id"],
                "visible_copy": {"headline": "long adaptation"},
                "prompt_delta": {
                    "composition": "vertical adaptation",
                    "visual_evidence": [],
                    "page_specific_constraints": [],
                },
                "prompt_revision": 4,
            }
        )
        for node in graph["nodes"]:
            if node["stage"] in {
                "materials",
                "product-facts",
                "link-hypotheses",
                "visual-directions",
                "page-tasks",
                "generation-tasks",
            }:
                node["status"] = "confirmed"

        preview = workflow.compile_generation_preview(
            graph["nodes"],
            source["task_id"],
            provider="mock",
            model="test",
            require_existing_paths=True,
        )
        blocker_codes = {item["code"] for item in preview["blockers"]}
        self.assertNotIn("adaptation_reference_missing", blocker_codes)
        self.assertEqual(preview["references"][0]["reference_type"], "identity")
        self.assertEqual(preview["references"][1]["url"], "/output/approved.png")

        online = saima_api._online_payload(
            preview,
            {"/output/": str(FIXTURE_ROOT / "output")},
        )
        self.assertEqual(len(online["reference_images"]), 2)
        self.assertTrue(all(item["url"].startswith("data:image/") for item in online["reference_images"]))


if __name__ == "__main__":
    unittest.main()
