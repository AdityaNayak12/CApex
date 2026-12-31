"""Headless view-model behind the Tkinter window (no tkinter import, so it is unit-testable).

All blocking work (Tally, HTTP) happens in worker threads started through `start_sync` or
`background`; the GUI only reads state from its `after()` poll. Details go to connector.log; `notice`
holds what the last action has to tell the user.
The connector token lives in a private attribute and is never part of any state the GUI shows
beyond `masked_token`.
"""

from __future__ import annotations

import logging
import threading
import webbrowser
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from . import tally as tally_module
from .api import ApiClient, ApiError, AuthError
from .auth import TOKEN_PREFIX, TokenStore, mask, redact
from .cli import REJECTED_TEXT
from .config import Config, ConfigError, save_config, validate_ingest_url
from .report import SyncReport
from .sync import FAILED, KIND_AUTH, SyncRequest, SyncSummary, default_period, run_sync
from .tally import Company, TallyError

log = logging.getLogger("tally_connector.gui")

KEEP_OPEN = "Syncing. Keep this window and Tally open."
FY_COUNT = 6  # the year in progress and the five before it


def fy_label(start_year: int) -> str:
    return "FY {}-{:02d}".format(start_year, (start_year + 1) % 100)


class ConnectorVM:
    def __init__(self, cfg: Config, store: TokenStore, tally: Any = None, api_factory: Callable[..., Any] = ApiClient,
                 sync_runner: Callable[..., SyncSummary] = run_sync,
                 today: Optional[Callable[[], date]] = None,
                 open_url: Callable[[str], bool] = webbrowser.open):
        self.cfg = cfg
        self.store = store
        self._tally = tally or tally_module
        self._api_factory = api_factory
        self._sync_runner = sync_runner
        self._open_url = open_url

        self._token: Optional[str] = None
        self._secrets: set = set()  # every token value seen, so logs can redact it
        self.org_name = ""
        self.needs_repair = False

        self.companies: List[Company] = []
        self.entities: List[Dict[str, Any]] = []
        self.selected_company: Optional[str] = None
        self.selected_entity: Optional[int] = None
        self.entity_locked = False
        self._entity_auto = False

        last_full = default_period((today or date.today)())[0].year
        self._fy_ranges: Dict[str, Tuple[date, date]] = {
            fy_label(year): (date(year, 4, 1), date(year + 1, 3, 31))
            for year in range(last_full + 1, last_full + 1 - FY_COUNT, -1)}
        self.fy_choices: List[str] = list(self._fy_ranges)
        self.period_label = fy_label(last_full)

        self.notice = ""
        self.cancel_event = threading.Event()
        self.last_summary: Optional[SyncSummary] = None
        self._busy = False
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None

    def __repr__(self) -> str:
        return "ConnectorVM(paired={}, busy={})".format(self.token_present, self.busy)

    # --- token / status -----------------------------------------------------------

    @property
    def token_present(self) -> bool:
        return bool(self._token)

    @property
    def masked_token(self) -> str:
        return mask(self._token) if self._token else ""

    @property
    def busy(self) -> bool:
        return self._busy

    def status_text(self) -> str:
        if self.needs_repair:
            return "Token rejected - pair the connector again."
        if not self._token:
            return "Not paired."
        return "Paired with {} (token {}).".format(self.org_name or "?", self.masked_token)

    def _remember(self, token: str) -> None:
        self._secrets.add(token)

    def _log(self, message: str) -> str:
        """Write to connector.log. Returns the text with every token masked."""
        text = str(message)
        for secret in self._secrets:
            text = redact(text, secret)
        text = redact(text)
        log.info(text)
        return text

    def _notify(self, message: str) -> None:
        """Log, and show in the window until the next action starts."""
        text = self._log(message)
        self.notice = "{}\n{}".format(self.notice, text) if self.notice else text

    def _auth_failed(self, error: Optional[AuthError] = None) -> None:
        """The server no longer accepts the token: forget it in memory and ask for a re-pair."""
        self.needs_repair = True
        self._token = None
        self.org_name = ""
        self.entities = []
        self.selected_entity = None
        self.entity_locked = self._entity_auto = False
        if error is not None and error.status != 401:
            self._notify("{} Generate a new connector token and pair again.".format(error))
        else:
            self._log(REJECTED_TEXT)

    def _api(self) -> Any:
        base = validate_ingest_url(self.cfg.ingest_base_url)
        return self._api_factory(base, self._token or "", self.cfg.api_timeout_s)

    def _call_api(self, fn: Callable[[Any], Any]) -> Tuple[bool, Any]:
        """Run fn(api); log failures. Returns (ok, value). AuthError flips needs_repair."""
        try:
            return True, fn(self._api())
        except ConfigError as exc:
            self._notify("Server: {}".format(exc))
        except AuthError as exc:
            self._auth_failed(exc)
        except ApiError as exc:
            self._notify("Server: {}".format(exc))
        return False, None

    # --- pairing ------------------------------------------------------------------

    def pair(self, token: str, url: Optional[str] = None) -> bool:
        token = (token or "").strip()
        if not token.startswith(TOKEN_PREFIX):
            self._notify("That does not look like a connector token (it should start with {}).".format(TOKEN_PREFIX))
            return False
        self._remember(token)
        try:
            base = validate_ingest_url(url if url else self.cfg.ingest_base_url)
        except ConfigError as exc:
            self._notify(str(exc))
            return False
        try:
            info = self._api_factory(base, token, self.cfg.api_timeout_s).whoami()
        except AuthError as exc:
            self._auth_failed(exc)
            return False
        except ApiError as exc:
            self._notify("Server: {}".format(exc))
            return False
        if base != self.cfg.ingest_base_url:
            self.cfg.ingest_base_url = base
            save_config(self.cfg)
        self.store.save(token)
        self._token = token
        self.needs_repair = False
        self.org_name = str(info.get("organization_name", "?"))
        self._log("Paired with {} (token {}, saved as {}).".format(
            self.org_name, info.get("token_name", "?"), mask(token)))
        self.refresh_entities()
        return True

    def clear_token(self) -> None:
        self.store.clear()
        self._token = None
        self.org_name = ""
        self.needs_repair = False
        self.entities = []
        self.selected_entity = None
        self.entity_locked = self._entity_auto = False
        self._log("Stored token removed.")

    def initialize(self) -> bool:
        """Startup: load the stored token, confirm it with the server, load entities and companies."""
        ok = True
        token = self.store.load()
        if token:
            self._remember(token)
            self._token = token
            good, info = self._call_api(lambda api: api.whoami())
            if good:
                self.org_name = str(info.get("organization_name", "?"))
                self.needs_repair = False
                self.refresh_entities()
            else:
                ok = False
        self.refresh_companies()
        return ok

    # --- companies / entities -----------------------------------------------------

    def refresh_companies(self) -> bool:
        try:
            companies = self._tally.list_companies(self.cfg)
        except TallyError as exc:
            self.companies = []
            self._notify(str(exc))
            return False
        self.companies = companies
        if not companies:
            self._notify("No company is open in Tally. {}".format(tally_module.NO_COMPANY_HINT))
        guids = [c.guid for c in companies]
        if self.selected_company not in guids:
            self.selected_company = None
        if self.selected_company is None and len(companies) == 1:
            self.selected_company = companies[0].guid
        self._update_lock()
        return bool(companies)

    def refresh_entities(self) -> bool:
        if not self._token:
            return False
        ok, rows = self._call_api(lambda api: api.entities())
        if not ok:
            return False
        self.entities = list(rows)
        if self.selected_entity not in [e.get("id") for e in self.entities]:
            self.selected_entity = None
        self._update_lock()
        return True

    def select_company(self, guid: Optional[str]) -> None:
        self.selected_company = guid or None
        self._update_lock()

    def select_entity(self, entity_id: Optional[int]) -> bool:
        if self.entity_locked:
            return False
        self.selected_entity = entity_id
        self._entity_auto = False
        return True

    def _entity_by_id(self, entity_id: Optional[int]) -> Optional[Dict[str, Any]]:
        return next((e for e in self.entities if e.get("id") == entity_id), None)

    def _update_lock(self) -> None:
        wanted = (self.selected_company or "").casefold()
        bound = None
        if wanted:
            bound = next((e for e in self.entities
                          if (e.get("tally_company_guid") or "").casefold() == wanted), None)
        if bound is not None:
            self.selected_entity = bound.get("id")
            self.entity_locked, self._entity_auto = True, True
            return
        if self._entity_auto:
            self.selected_entity = None
        self.entity_locked = self._entity_auto = False

    # --- period -------------------------------------------------------------------

    def set_period(self, label: str) -> None:
        if label in self._fy_ranges:
            self.period_label = label

    def period_range(self) -> Tuple[date, date]:
        return self._fy_ranges[self.period_label]

    # --- actions ------------------------------------------------------------------

    def can_sync(self) -> Tuple[bool, str]:
        if self._busy:
            return False, "A task is already running."
        if self.needs_repair:
            return False, "The server rejected the token. Pair the connector again."
        if not self._token:
            return False, "Pair the connector first (paste a connector token and press Pair)."
        if not self.selected_company:
            return False, "Choose a Tally company (open it in Tally, then press Refresh)."
        if self.selected_entity is None:
            return False, "Choose the entity to upload into."
        entity = self._entity_by_id(self.selected_entity)
        bound = (entity or {}).get("tally_company_guid")
        if bound and bound.casefold() != self.selected_company.casefold():
            return False, "Entity '{}' is already bound to another Tally company. Choose a different entity.".format(
                entity.get("name", self.selected_entity))
        return True, ""

    def _begin(self) -> bool:
        with self._lock:
            if self._busy:
                return False
            self._busy = True
            self.notice = ""
            return True

    def _spawn(self, target: Callable[[], None]) -> None:
        self._thread = threading.Thread(target=target, name="connector-worker", daemon=True)
        self._thread.start()

    def background(self, fn: Callable[[], Any], on_done: Optional[Callable[[], None]] = None) -> bool:
        """Run fn in a worker thread under the busy flag. Exceptions are logged, never raised."""
        if not self._begin():
            self._log("A task is already running.")
            return False

        def work() -> None:
            try:
                fn()
            except Exception as exc:
                log.exception("worker thread failed")
                self._notify("Unexpected error: {}: {}".format(type(exc).__name__, exc))
            finally:
                self._busy = False
            if on_done is not None:
                on_done()

        self._spawn(work)
        return True

    def start_sync(self, on_done: Optional[Callable[[Optional[SyncSummary]], None]] = None) -> bool:
        ok, reason = self.can_sync()
        if not ok:
            self._log("Cannot sync: {}".format(reason))
            return False
        start, end = self.period_range()
        request = SyncRequest(company_guid=self.selected_company or "", period_start=start, period_end=end,
                              entity_id=self.selected_entity)
        token = self._token or ""
        if not self._begin():
            self._log("A task is already running.")
            return False
        self.cancel_event.clear()
        self.last_summary = None

        def work() -> None:
            summary: Optional[SyncSummary] = None
            report = SyncReport()
            try:
                report = self._open_progress_page(request)
                if not self.needs_repair:  # with a dead token, do not read a whole year from Tally first
                    summary = self._sync_runner(self.cfg, token, [request], self._log, cancel=self.cancel_event,
                                                api_factory=self._api_factory, sleep=self._cancel_sleep,
                                                progress=report.update)
                    self._end_sync(report, *summary.outcome())
                    if any(i.status == FAILED and i.error_kind == KIND_AUTH for i in summary.items):
                        self._auth_failed()
                    else:
                        self.refresh_entities()  # the first upload may have bound the company
            except Exception as exc:
                log.exception("worker thread failed")
                self._end_sync(report, False, "Unexpected error: {}: {}".format(type(exc).__name__, exc))
            finally:
                self.last_summary = summary
                self._busy = False
            if on_done is not None:
                try:
                    on_done(summary)
                except Exception as exc:
                    self._log("Unexpected error: {}: {}".format(type(exc).__name__, exc))

        self._spawn(work)
        return True

    def _open_progress_page(self, request: SyncRequest) -> SyncReport:
        """Tell the server a sync is starting and open the web page that shows it. The sync runs even if this fails."""
        ok, started = self._call_api(lambda api: (api, api.start_sync(
            request.entity_id, request.period_start.isoformat(), request.period_end.isoformat())))
        if not ok:
            if not self.needs_repair:
                self._notify(KEEP_OPEN)
            return SyncReport()
        api, reply = started
        opened = False
        url = str(reply.get("web_url") or "")
        if urlsplit(url).scheme in ("http", "https"):  # the system opens whatever it is given, so only a web page
            try:
                opened = self._open_url(url)
            except (OSError, webbrowser.Error):
                pass
            self._notify("Your browser shows the progress." if opened else
                         "Could not open the browser. Follow the sync at {}".format(url))
        self._notify(KEEP_OPEN)
        return SyncReport(api, reply.get("id"))

    def _end_sync(self, report: SyncReport, ok: bool, message: str) -> None:
        report.finish(ok, message)
        self.notice = ""
        self._notify("{} {}".format("Sync finished." if ok else "Sync failed.", message))

    def _cancel_sleep(self, seconds: float) -> None:
        """Backoff sleep that wakes at once when Cancel is pressed."""
        self.cancel_event.wait(seconds)

    def cancel(self) -> None:
        self.cancel_event.set()
        if self._busy:
            self._notify("Cancelling after the current step...")

    def wait(self, timeout: Optional[float] = None) -> None:
        """Join the worker thread (used by tests)."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
