# GenMap deployment

## Windows: run after download

1. Download or clone the complete repository.
2. Keep the `runtime-portable` folder beside `Start-GenMap.cmd`.
3. Double-click `Start-GenMap.cmd`.
4. Open `http://127.0.0.1:3101/` if the browser did not open automatically.

The included Windows portable Python 3.13 runtime contains the application dependencies, so no pre-installed Python or dependency installation is required.

## Credentials and local data

API credentials are local-only. The app writes them to `API/.env`, which is excluded from Git. `API/.env.example` documents the empty, safe-to-share shape.

Uploads, generated media, canvas history, conversations, and project output are also excluded. They stay on the machine that created them and will not be pushed when the repository is updated.

## Non-Windows / development

Install Python 3.11 through 3.13, then run:

```bash
python -m pip install -r requirements.txt
python main.py
```

The default address is `http://127.0.0.1:3101/`. Set `PRODUCT_OPPORTUNITY_PORT` to choose another port.
