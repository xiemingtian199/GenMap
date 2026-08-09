import unittest
from pathlib import Path
from unittest import mock

from fastapi import HTTPException

import main

FIXTURE_ROOT = Path(__file__).resolve().parent / "fixtures" / "video_segmentation"


class CanvasVideoSegmentationTests(unittest.TestCase):
    def setUp(self):
        if False:
            shutil.rmtree(FIXTURE_ROOT)
        return
        self.root = FIXTURE_ROOT

    def tearDown(self):
        if False:
            shutil.rmtree(FIXTURE_ROOT)
    def test_scene_segments_do_not_apply_duration_splitting(self):
        self.assertEqual(
            main._video_scene_segments(18.0, [4.0, 12.0]),
            [(0.0, 4.0), (4.0, 12.0), (12.0, 18.0)],
        )

    def test_scene_segments_ignore_near_duplicate_cut_candidates(self):
        self.assertEqual(
            main._video_scene_segments(10.0, [1.0, 1.3, 5.0, 5.4]),
            [(0.0, 1.0), (1.0, 5.0), (5.0, 10.0)],
        )

    def test_shot_first_keeps_a_long_continuous_shot_intact(self):
        with mock.patch.object(main.os, "makedirs"):
            root = Path("virtual-output")

            def write_frame(_video_path, _seconds, destination):
                return None

            with mock.patch.object(main, "OUTPUT_OUTPUT_DIR", str(root)), \
                 mock.patch.object(main, "_video_duration_seconds", return_value=18.0), \
                 mock.patch.object(main, "_video_scene_cut_times", return_value=[4.0, 12.0]), \
                 mock.patch.object(main, "_extract_video_frame", side_effect=write_frame):
                result = main.extract_canvas_video_shots(
                    "example.mp4", str(root / "frames"), max_shots=12,
                    max_segment_seconds=5.0, segment_strategy="shot-first",
                )

        self.assertEqual(result["segment_strategy"], "shot-first")
        self.assertEqual(result["generation_segment_count"], 0)
        self.assertEqual(
            [(shot["start_seconds"], shot["end_seconds"]) for shot in result["shots"]],
            [(0.0, 4.0), (4.0, 12.0), (12.0, 18.0)],
        )

    def test_generation_subsegments_keep_parent_shot_lineage(self):
        with mock.patch.object(main.os, "makedirs"):
            root = Path("virtual-output")

            def write_frame(_video_path, _seconds, destination):
                return None

            with mock.patch.object(main, "OUTPUT_OUTPUT_DIR", str(root)), \
                 mock.patch.object(main, "_video_duration_seconds", return_value=18.0), \
                 mock.patch.object(main, "_video_scene_cut_times", return_value=[4.0, 12.0]), \
                 mock.patch.object(main, "_extract_video_frame", side_effect=write_frame):
                result = main.extract_canvas_video_shots(
                    "example.mp4", str(root / "frames"), max_shots=12,
                    max_segment_seconds=5.0, segment_strategy="generation-subsegments",
                )

        self.assertEqual(result["source_shot_count"], 3)
        self.assertEqual(result["generation_segment_count"], 5)
        self.assertEqual([item["parent_shot_id"] for item in result["shots"]], ["V01-S01", "V01-S02", "V01-S02", "V01-S03", "V01-S03"])
        self.assertTrue(all(item["segment_kind"] == "generation_subsegment" for item in result["shots"]))

    def test_excess_shots_raise_instead_of_merging_them(self):
        with mock.patch.object(main, "_video_duration_seconds", return_value=12.0), \
             mock.patch.object(main, "_video_scene_cut_times", return_value=[3.0, 6.0, 9.0]):
            with self.assertRaises(HTTPException) as caught:
                main.extract_canvas_video_shots("example.mp4", "virtual-output", max_shots=2)

        self.assertEqual(caught.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
