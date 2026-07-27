import asyncio
import json
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import main


FIXTURE_ROOT = Path(__file__).resolve().parent / "fixtures" / "asset_library_category_order"


class AssetLibraryCategoryOrderTests(unittest.TestCase):
    def setUp(self):
        if FIXTURE_ROOT.exists():
            shutil.rmtree(FIXTURE_ROOT)
        FIXTURE_ROOT.mkdir(parents=True)
        self.library_path = FIXTURE_ROOT / "asset_library.json"
        self._write_library()
        self.patches = [
            patch.object(main, "DATA_DIR", str(FIXTURE_ROOT)),
            patch.object(main, "ASSET_LIBRARY_DIR", str(FIXTURE_ROOT / "library")),
            patch.object(main, "ASSET_LIBRARY_PATH", str(self.library_path)),
            patch.object(main, "GLOBAL_LOOP", None),
        ]
        for patcher in self.patches:
            patcher.start()

    def tearDown(self):
        for patcher in reversed(self.patches):
            patcher.stop()
        if FIXTURE_ROOT.exists():
            shutil.rmtree(FIXTURE_ROOT)

    def _write_library(self):
        library = {
            "active_library_id": "default",
            "libraries": [
                {
                    "id": "default",
                    "name": "默认资产库",
                    "type": "asset",
                    "categories": [
                        {"id": "products", "name": "产品", "type": "image", "items": []},
                        {"id": "workflows", "name": "工作流", "type": "workflow", "items": []},
                        {"id": "characters", "name": "角色", "type": "image", "items": []},
                        {"id": "scenes", "name": "场景", "type": "image", "items": []},
                    ],
                }
            ],
        }
        self.library_path.write_text(json.dumps(library, ensure_ascii=False), encoding="utf-8")

    def test_image_group_reorder_persists_without_moving_workflow_group(self):
        response = asyncio.run(
            main.reorder_asset_library_categories(
                main.AssetLibraryCategoryOrderRequest(
                    library_id="default",
                    category_ids=["scenes", "products", "characters"],
                )
            )
        )
        categories = response["library"]["libraries"][0]["categories"]
        self.assertEqual([item["id"] for item in categories], ["scenes", "workflows", "products", "characters"])

        saved = json.loads(self.library_path.read_text(encoding="utf-8"))
        self.assertEqual(
            [item["id"] for item in saved["libraries"][0]["categories"]],
            ["scenes", "workflows", "products", "characters"],
        )
        self.assertIn("/api/asset-library/categories/reorder", [getattr(route, "path", "") for route in main.app.routes])
        asset_manager_source = (Path(__file__).resolve().parents[1] / "static" / "js" / "asset-manager.js").read_text(encoding="utf-8")
        self.assertIn("/api/asset-library/categories/reorder", asset_manager_source)

    def test_canvas_payload_can_reorder_all_category_types(self):
        response = asyncio.run(
            main.reorder_asset_library_categories(
                main.AssetLibraryCategoryOrderRequest(
                    library_id="default",
                    category_ids=["scenes", "workflows", "characters", "products"],
                )
            )
        )
        categories = response["library"]["libraries"][0]["categories"]
        self.assertEqual([item["id"] for item in categories], ["scenes", "workflows", "characters", "products"])

        canvas_source = (Path(__file__).resolve().parents[1] / "static" / "js" / "canvas.js").read_text(encoding="utf-8")
        self.assertIn("reorderCanvasAssetCategories", canvas_source)
        self.assertIn("category_ids:ordered.map(category=>category.id)", canvas_source)
    def test_partial_or_duplicate_order_is_rejected_without_persisting(self):
        with self.assertRaises(HTTPException) as partial:
            asyncio.run(
                main.reorder_asset_library_categories(
                    main.AssetLibraryCategoryOrderRequest(library_id="default", category_ids=["products", "scenes"])
                )
            )
        self.assertEqual(partial.exception.status_code, 400)

        with self.assertRaises(HTTPException) as duplicate:
            asyncio.run(
                main.reorder_asset_library_categories(
                    main.AssetLibraryCategoryOrderRequest(
                        library_id="default",
                        category_ids=["products", "characters", "characters"],
                    )
                )
            )
        self.assertEqual(duplicate.exception.status_code, 400)

        saved = json.loads(self.library_path.read_text(encoding="utf-8"))
        self.assertEqual(
            [item["id"] for item in saved["libraries"][0]["categories"]],
            ["products", "workflows", "characters", "scenes"],
        )


if __name__ == "__main__":
    unittest.main()