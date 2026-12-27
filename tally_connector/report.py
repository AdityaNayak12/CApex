"""Reports a running sync to the server, so the web page can show its progress and its error."""

from __future__ import annotations

import logging
import threading
from typing import Any, Dict, Optional

from .api import ApiError, retry
from .auth import redact

log = logging.getLogger("tally_connector.report")

BEAT_S = 15.0  # one Tally request can take many minutes; the server calls a sync dead after 90 s without a report
MIN_GAP_S = 1.0
MESSAGE_CHARS = 2000


class SyncReport:
    """Sends the latest state from its own thread. It never raises: a sync must not fail over its progress bar.

    Without a sync_id (the server could not be told, or is too old) every call is a no-op.
    """

    def __init__(self, api: Any = None, sync_id: Optional[str] = None, beat_s: float = BEAT_S,
                 min_gap_s: float = MIN_GAP_S):
        self._api, self._sync_id = api, sync_id
        self._beat_s, self._min_gap_s = beat_s, min_gap_s
        self._state: Dict[str, Any] = {"status": "running", "percent": 0, "message": "Starting", "job_id": None}
        self._changed, self._stop = threading.Event(), threading.Event()
        self._thread: Optional[threading.Thread] = None
        if sync_id:
            self._thread = threading.Thread(target=self._run, name="connector-report", daemon=True)
            self._thread.start()

    def update(self, percent: float, message: str, job_id: Optional[str] = None) -> None:
        self._state = dict(self._state, percent=int(percent), message=redact(message)[:MESSAGE_CHARS],
                           job_id=job_id or self._state["job_id"])
        self._changed.set()

    def finish(self, ok: bool, message: str) -> None:
        """Stop the thread, then send how the sync ended."""
        self._stop.set()
        self._changed.set()
        thread, self._thread = self._thread, None
        if thread is None:  # nothing to report to, or already finished
            return
        thread.join()
        self._state = dict(self._state, status="succeeded" if ok else "failed",
                           percent=100 if ok else self._state["percent"], message=redact(message)[:MESSAGE_CHARS])
        self._send(max_retries=3)

    def _run(self) -> None:
        while not self._stop.is_set():
            self._changed.wait(self._beat_s)
            if self._stop.is_set():
                return
            self._changed.clear()
            self._send()
            self._stop.wait(self._min_gap_s)  # quick changes in a row become one report

    def _send(self, max_retries: int = 0) -> None:
        state = self._state
        try:
            retry(lambda: self._api.report_sync(self._sync_id, state), max_retries)
        except ApiError as exc:
            log.info("progress report not sent: %s", exc)
        except Exception:
            log.exception("progress report failed")
