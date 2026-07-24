import hashlib
import shutil
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

import saima_api
import saima_workflow as workflow


FIXTURE_ROOT = Path(__file__).resolve().parent / "fixtures" / "saima_supplements"


async def _unused(_payload):
    raise AssertionError("supplement upload must not call an AI provider")


class SaimaSupplementUploadTests(unittest.TestCase):
    def setUp(self):
        if FIXTURE_ROOT.exists():
            shutil.rmtree(FIXTURE_ROOT)
        FIXTURE_ROOT.mkdir(parents=True)

    def tearDown(self):
        if FIXTURE_ROOT.exists():
            shutil.rmtree(FIXTURE_ROOT)

    def test_browser_drop_is_copied_as_unclassified_local_material(self):
        app = FastAPI()
        store = workflow.AtomicJSONRunStore(FIXTURE_ROOT / "runs.json")
        app.include_router(
            saima_api.build_router(
                workflow=workflow,
                run_store=store,
                output_dir=str(FIXTURE_ROOT / "output"),
                llm_callback=_unused,
                image_callback=_unused,
            )
        )
        content = b"full-workbook-bytes"
        with TestClient(app) as client:
            response = client.post(
                "/api/saima/supplements",
                files={"files": ("market.xlsx", content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            )

        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertFalse(payload["source_files_modified"])
        item = payload["files"][0]
        stored = Path(item["absolute_path"])
        self.assertTrue(stored.is_file())
        self.assertEqual(stored.read_bytes(), content)
        self.assertEqual(item["fingerprint"], hashlib.sha256(content).hexdigest())
        self.assertEqual(item["classification"], "unclassified")
        self.assertEqual(item["owner"], "unclassified")
        self.assertFalse(item["upload_to_image_api"])
        self.assertEqual(item["source"], "dragged_supplement")
        self.assertTrue(item["url"].startswith("/output/saima_supplements/"))


if __name__ == "__main__":
    unittest.main()
