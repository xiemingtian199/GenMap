import unittest

import saima_api


class SaimaManualOverrideTests(unittest.TestCase):
    def test_missing_parent_objects_are_created_for_protected_values(self):
        target = {
            "revision": 2,
            "status": "confirmed",
            "data": {"sections": [{"title": "manual"}]},
            "manualOverrides": {
                "data.sections[0].title": {
                    "source": "manual",
                    "revision": 2,
                    "value": "manual",
                }
            },
        }

        candidate = saima_api._candidate_node(target, {})
        self.assertEqual(candidate["node"]["data"]["sections"][0]["title"], "manual")
        self.assertIn(
            "data.sections[0].title",
            candidate["diff"]["protected_manual_paths"],
        )


if __name__ == "__main__":
    unittest.main()
