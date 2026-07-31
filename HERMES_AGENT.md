# Bundled Hermes Agent

GenMap includes the runnable Hermes Agent source under `hermes-agent/`, not merely its role templates.

- Source release: Hermes Agent `v0.19.1` (`cc4cab2f592e60a197e796506de9168f74baf3ea`), originally from [NousResearch/hermes-agent](https://github.com/NousResearch/hermes-agent).
- License: MIT. The upstream [LICENSE](./hermes-agent/LICENSE) is retained.
- Local compatibility: `hermes-agent/hermes_cli/web_server.py` includes the current `HERMES_ONE_MODEL_LIBRARY_COMPAT_V1` model-library endpoints used by this local Hermes build.
- Included runtime inputs: source, `uv.lock`, a generated core dependency manifest, Windows/Python 3.13 core wheels, and a bundled `uv.exe` launcher.
- Excluded: API keys, profiles, sessions, memories, logs, caches, uploaded files, generated outputs, Node modules, desktop build output, and machine-bound virtual environments.

## Start

On Windows, run [Start-GenMap.cmd](./Start-GenMap.cmd). On its first run it creates `hermes-agent/.venv` using only the committed wheelhouse and installs the three GenMap profiles. Hermes state is then stored locally under `data/genmap-local-appdata/hermes/`, which is ignored by Git.

To install only the Agent and profiles, run:

```powershell
.\tools\Install-GenMap-HermesAgent.ps1
```

Add your own provider key locally before asking a Hermes role to use a model. The generated virtual environment and all runtime state are intentionally ignored because they record the clone's absolute path and private data; the committed sources and wheels recreate them deterministically.
