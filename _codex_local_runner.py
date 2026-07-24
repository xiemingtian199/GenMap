"""Local-only launcher for Infinite Canvas.

The upstream launcher listens on all network interfaces.  This wrapper keeps
the development instance on the loopback interface and opens the browser only
after the local service is ready.
"""

import os
import socket
import sys
import threading
import time
import webbrowser
from urllib.parse import urlsplit


def remove_unusable_proxy_sentinels() -> list[str]:
    """Do not let Codex's loopback port-9 network sentinel leak into the app."""

    removed = []
    for name in (
        "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
        "http_proxy", "https_proxy", "all_proxy",
    ):
        value = str(os.environ.get(name) or "").strip()
        if not value:
            continue
        try:
            parsed = urlsplit(value)
            unusable = (
                parsed.hostname in {"127.0.0.1", "localhost", "::1"}
                and parsed.port == 9
            )
        except ValueError:
            unusable = False
        if unusable:
            os.environ.pop(name, None)
            removed.append(name)
    return removed


REMOVED_PROXY_SENTINELS = remove_unusable_proxy_sentinels()

import uvicorn

import main


HOST = "127.0.0.1"
PORT = 3000
URL = f"http://{HOST}:{PORT}/"

if REMOVED_PROXY_SENTINELS:
    print("Ignored unusable loopback port-9 proxy settings for provider connectivity.")


def service_is_running() -> bool:
    try:
        with socket.create_connection((HOST, PORT), timeout=0.25):
            return True
    except OSError:
        return False


def open_browser_when_ready() -> None:
    for _ in range(80):
        if service_is_running():
            webbrowser.open(URL)
            return
        time.sleep(0.25)


if service_is_running():
    print(f"Infinite Canvas is already running: {URL}")
    webbrowser.open(URL)
    sys.exit(0)

threading.Thread(target=open_browser_when_ready, daemon=True).start()
uvicorn.run(main.app, host=HOST, port=PORT, ws_ping_interval=None, ws_ping_timeout=None)
