"""GenMap process-local Hermes logging compatibility hook.

Hermes Desktop and a GenMap-launched Hermes CLI can legitimately use the same
role profile at the same time.  On Windows, concurrent-log-handler keeps its
per-log lock beside the Desktop-owned profile log, which may be opened with an
exclusive handle.  Redirect only the *lock files* for the child process to its
own task directory; the actual profile, sessions and configuration remain the
same.

This module is loaded automatically by Python when its directory is prepended
to PYTHONPATH.  It is inert outside a GenMap Hermes child process.
"""

from __future__ import annotations

import os


_LOCK_DIRECTORY = os.environ.get("GENMAP_HERMES_LOG_LOCK_DIR", "").strip()
_LOG_HOME = os.environ.get("GENMAP_HERMES_LOG_HOME", "").strip()

if _LOCK_DIRECTORY:
    try:
        os.makedirs(_LOCK_DIRECTORY, exist_ok=True)
        from concurrent_log_handler import ConcurrentRotatingFileHandler

        _original_init = ConcurrentRotatingFileHandler.__init__

        def _genmap_lock_isolated_init(self, *args, **kwargs):
            kwargs.setdefault("lock_file_directory", _LOCK_DIRECTORY)
            return _original_init(self, *args, **kwargs)

        if not getattr(ConcurrentRotatingFileHandler, "_genmap_lock_isolated", False):
            ConcurrentRotatingFileHandler.__init__ = _genmap_lock_isolated_init
            ConcurrentRotatingFileHandler._genmap_lock_isolated = True
    except Exception:
        # Logging must remain best-effort and never prevent the local role from starting.
        pass


if _LOG_HOME:
    try:
        from pathlib import Path
        import hermes_logging

        _original_setup_logging = hermes_logging.setup_logging

        def _genmap_task_logging(*args, **kwargs):
            kwargs["hermes_home"] = Path(_LOG_HOME)
            return _original_setup_logging(*args, **kwargs)

        hermes_logging.setup_logging = _genmap_task_logging
    except Exception:
        # The task can still start when Hermes changes its logging module.
        pass