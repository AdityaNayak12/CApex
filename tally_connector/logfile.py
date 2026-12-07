"""Rotating debug log in the connector's config folder, so a failed pull can be sent to support.

Everything under the "tally_connector" logger lands here. A filter redacts token-shaped text,
including tracebacks, as a backstop to the per-call redaction the callers already do.
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import platform
from typing import Optional

from . import __version__
from .auth import redact

LOG_FILE_NAME = "connector.log"
MAX_BYTES = 2 * 1024 * 1024
BACKUP_COUNT = 3

log = logging.getLogger("tally_connector")


class _Redact(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg, record.args = redact(record.getMessage()), None
        if record.exc_info:
            record.exc_text = redact(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        return True


def setup(config_dir: str) -> Optional[str]:
    """Send the connector's log to <config_dir>/connector.log. Returns the path, or None if unwritable."""
    path = os.path.join(config_dir, LOG_FILE_NAME)
    for old in [h for h in log.handlers if getattr(h, "_connector_log", False)]:
        if getattr(old, "baseFilename", None) == os.path.abspath(path):
            return path
        log.removeHandler(old)
        old.close()
    try:
        os.makedirs(config_dir, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT,
                                                       encoding="utf-8")
    except OSError:
        return None  # logging must never stop a pull
    handler._connector_log = True  # type: ignore[attr-defined]
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(threadName)s] %(name)s: %(message)s"))
    handler.addFilter(_Redact())
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    # No argv: `pair --token` would put a token, possibly malformed and so unredactable, in the file.
    log.info("connector %s started: %s, Python %s", __version__, platform.platform(), platform.python_version())
    return path
