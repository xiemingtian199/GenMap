import shutil
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

import saima_api
import saima_workflow as workflow


FIXTURE_ROOT = Path(__file__).resolve().parent / "fixtures" / "saima_recovery"


async def _unused(_payload):
    raise AssertionError("recovery test must not submit a generation request")


class SaimaRunRecoveryTests(unittest.TestCase):
    def setUp(self):
        if FIXTURE_ROOT.exists():
            shutil.rmtree(FIXTURE_ROOT)
        FIXTURE_ROOT.mkdir(parents=True)

    def tearDown(self):
        if FIXTURE_ROOT.exists():
            shutil.rmtree(FIXTURE_ROOT)

    def _build(self, store, status_callback=None):
        app = FastAPI()
        app.include_router(
            saima_api.build_router(
                workflow=workflow,
                run_store=store,
                output_dir=str(FIXTURE_ROOT / "output"),
                llm_callback=_unused,
                image_callback=_unused,
                image_status_callback=status_callback,
            )
        )
        return app

    def test_restart_marks_local_inflight_run_retryable(self):
        store = workflow.AtomicJSONRunStore(FIXTURE_ROOT / "runs.json")
        created = store.create_run(
            {
                "mock": True,
                "preview": {"ok": True},
                "task_id": "L01-M01",
            },
            status="running",
        )

        self._build(store)
        recovered = store.get_run(created["run_id"])
        self.assertEqual(recovered["status"], "failed")
        self.assertEqual(recovered["recovery_state"], "retry_required")
        self.assertTrue(recovered["error"]["retryable"])

    def test_restart_queries_persisted_provider_request_and_recovers_result(self):
        calls = []

        async def status_callback(payload):
            calls.append(payload)
            return {
                "status": "succeeded",
                "images": ["/output/recovered.png"],
                "request_id": payload["task_id"],
                "provider_id": payload["provider_id"],
            }

        store = workflow.AtomicJSONRunStore(FIXTURE_ROOT / "runs.json")
        created = store.create_run(
            {
                "mock": False,
                "provider": "fake-provider",
                "request_id": "provider-task-123",
                "preview": {"ok": True},
                "task_id": "L01-M01",
            },
            status="running",
        )
        app = self._build(store, status_callback=status_callback)

        with TestClient(app) as client:
            response = client.get(f"/api/saima/generation/runs/{created['run_id']}")

        self.assertEqual(response.status_code, 200, response.text)
        recovered = response.json()["run"]
        self.assertEqual(recovered["status"], "completed")
        self.assertEqual(recovered["recovery_state"], "provider_reconciled")
        self.assertEqual(recovered["result"]["images"], ["/output/recovered.png"])
        self.assertEqual(
            calls,
            [{"provider_id": "fake-provider", "task_id": "provider-task-123"}],
        )


if __name__ == "__main__":
    unittest.main()
