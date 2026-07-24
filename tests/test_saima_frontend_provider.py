import json
import shutil
import subprocess
import unittest
from pathlib import Path


MODULE_PATH = Path(__file__).resolve().parents[1] / "static" / "js" / "saima-manual-workflow.js"


class SaimaFrontendProviderTests(unittest.TestCase):
    def test_provider_selection_skips_unconfigured_modelscope_and_migrates_model(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js is required for the frontend helper regression test")
        module_path = json.dumps(str(MODULE_PATH))
        script = f"""
require({module_path});
const api = globalThis.SaimaManualWorkflow;
const providers = [
  {{id:'modelscope', enabled:true, has_key:false, primary:false, chat_models:['Qwen/Qwen3-235B-A22B']}},
  {{id:'custom-api', enabled:true, has_key:true, primary:false, chat_models:['gpt-5.6-terra']}}
];
const migrated = api.selectChatConfig(providers, 'modelscope', 'Qwen/Qwen3-235B-A22B');
if (JSON.stringify(migrated) !== JSON.stringify({{provider:'custom-api', model:'gpt-5.6-terra'}})) throw new Error(JSON.stringify(migrated));
const kept = api.selectChatConfig(providers, 'custom-api', 'gpt-5.6-terra');
if (JSON.stringify(kept) !== JSON.stringify({{provider:'custom-api', model:'gpt-5.6-terra'}})) throw new Error(JSON.stringify(kept));
const primary = api.selectChatConfig([
  {{id:'first', enabled:true, has_key:true, primary:false, chat_models:['first-model']}},
  {{id:'preferred', enabled:true, has_key:true, primary:true, chat_models:['preferred-model']}}
], '', 'wrong-model');
if (JSON.stringify(primary) !== JSON.stringify({{provider:'preferred', model:'preferred-model'}})) throw new Error(JSON.stringify(primary));
if (api.selectChatConfig([providers[0]], 'modelscope', 'Qwen/Qwen3-235B-A22B') !== null) throw new Error('unconfigured provider should stop locally');
"""
        result = subprocess.run(
            [node, "-e", script],
            cwd=str(MODULE_PATH.parent),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)


if __name__ == "__main__":
    unittest.main()