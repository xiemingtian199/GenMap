import ast
import os
import unittest
from pathlib import Path
from unittest.mock import patch


class LocalRunnerEnvironmentTests(unittest.TestCase):
    def _load_scrubber(self):
        source_path = Path(__file__).resolve().parents[1] / "_codex_local_runner.py"
        tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
        selected = [
            node
            for node in tree.body
            if (
                isinstance(node, ast.Import)
                and any(alias.name == "os" for alias in node.names)
            )
            or isinstance(node, ast.ImportFrom)
            and node.module == "urllib.parse"
            or isinstance(node, ast.FunctionDef)
            and node.name == "remove_unusable_proxy_sentinels"
        ]
        namespace = {}
        exec(compile(ast.Module(body=selected, type_ignores=[]), str(source_path), "exec"), namespace)
        return namespace["remove_unusable_proxy_sentinels"]

    def test_port_9_sentinel_is_removed_without_touching_real_proxy(self):
        scrub = self._load_scrubber()
        with patch.dict(
            os.environ,
            {
                "HTTP_PROXY": "http://127.0.0.1:9",
                "HTTPS_PROXY": "http://localhost:9",
                "ALL_PROXY": "http://127.0.0.1:17891",
            },
            clear=False,
        ):
            removed = scrub()
            self.assertNotIn("HTTP_PROXY", os.environ)
            self.assertNotIn("HTTPS_PROXY", os.environ)
            self.assertEqual(os.environ["ALL_PROXY"], "http://127.0.0.1:17891")
            self.assertEqual(set(removed), {"HTTP_PROXY", "HTTPS_PROXY"})


if __name__ == "__main__":
    unittest.main()
