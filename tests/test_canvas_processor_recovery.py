import datetime
import unittest

import main


class CanvasProcessorRecoveryTests(unittest.TestCase):
    def test_old_running_processor_becomes_retryable_failure(self):
        now = datetime.datetime(2026, 7, 27, 4, 0, tzinfo=datetime.timezone.utc)
        old = now - datetime.timedelta(seconds=main.OPPORTUNITY_PROCESSOR_RECOVERY_GRACE_SECONDS + 1)
        current = now - datetime.timedelta(seconds=main.OPPORTUNITY_PROCESSOR_RECOVERY_GRACE_SECONDS - 1)
        canvas = {
            "settings": {"workflow": "product-opportunity-v1"},
            "nodes": [
                {"id": "old", "status": "running", "data": {"opportunityKind": "processor", "lastRunStartedAt": old.isoformat().replace("+00:00", "Z")}},
                {"id": "current", "status": "running", "data": {"opportunityKind": "processor", "lastRunStartedAt": current.isoformat().replace("+00:00", "Z")}},
                {"id": "asset", "status": "running", "data": {"opportunityKind": "asset", "lastRunStartedAt": old.isoformat().replace("+00:00", "Z")}},
            ],
        }

        self.assertTrue(main.recover_stale_opportunity_processor_runs(canvas, now=now))
        self.assertEqual(canvas["nodes"][0]["status"], "failed")
        self.assertTrue(canvas["nodes"][0]["data"]["lastRunError"])
        self.assertEqual(canvas["nodes"][1]["status"], "running")
        self.assertEqual(canvas["nodes"][2]["status"], "running")


if __name__ == "__main__":
    unittest.main()