"""Sync orchestration: drain the spool, pull each company from Tally, upload with retry."""

from __future__ import annotations

import codecs
import gzip
import os
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, List, Optional, Tuple

from . import __version__
from .api import ApiClient, ApiError, AuthError, PermanentApiError, TransientApiError, retry
from .auth import redact
from .config import Config, ConfigError, validate_ingest_url
from .spool import Spool, SpoolItem
from .tally import (READ_CHUNK_BYTES, TallyError, preflight, pull_ledger_vouchers, sha256_file, sniff_codec,
                    split_export, verify_company_loaded)

UPLOADED, REPLAY, SKIPPED_EMPTY, SPOOLED, FAILED = "uploaded", "replay", "skipped_empty", "spooled", "failed"
# error_kind values on failed items: they decide the process exit code.
KIND_TALLY, KIND_AUTH, KIND_OTHER = "tally", "auth", "other"

_STATUS_ZERO = re.compile(r"<status>\s*0\s*</status>", re.IGNORECASE)
_LINEERROR_OPEN = re.compile(r"<lineerror\b[^>]*>", re.IGNORECASE)
_TAG = re.compile(r"<[^>]*>")
_ENVELOPE_END = "</envelope>"
_HEAD_CHARS = 4096
_TAIL_CHARS = 256
_CARRY_CHARS = 48  # overlap so a tag split across two read chunks is still found
_LINEERROR_CHARS = 2048
# Larger exports go up in parts. Below the server's default 32 MiB cap on decompressed XML
# (MAX_CONNECTOR_XML_BYTES), with room for the masters every part repeats.
PART_XML_BYTES = 24 * 1024 * 1024


@dataclass
class SyncRequest:
    company_guid: str
    period_start: date
    period_end: date
    entity_id: Optional[int] = None


@dataclass
class ItemResult:
    company_name: str
    status: str
    message: str
    import_batch_id: Optional[int] = None
    error_kind: Optional[str] = None  # failed items only: "tally", "auth" or "other"


@dataclass
class SyncSummary:
    items: List[ItemResult] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        kinds = [i.error_kind for i in self.items if i.status == FAILED]
        statuses = [i.status for i in self.items]
        if KIND_AUTH in kinds:
            return 3
        if KIND_TALLY in kinds:
            return 2
        if kinds:
            return 1
        if SPOOLED in statuses:
            return 4
        if statuses and not (UPLOADED in statuses or REPLAY in statuses):
            return 5
        return 0


def default_period(today: Optional[date] = None) -> Tuple[date, date]:
    """Last completed Indian financial year (April to March)."""
    today = today or date.today()
    end_year = today.year if today.month >= 4 else today.year - 1
    return date(end_year - 1, 4, 1), date(end_year, 3, 31)


# --- Tally reply sanity checks ---------------------------------------------------

def inspect_reply(path: str) -> Optional[str]:
    """Return a user-facing problem if the pulled file is a Tally error or truncated, else None.

    Streams the file once, decode-aware (UTF-16 works). Only Tally's own error text is returned,
    never the XML.
    """
    decoder = None
    head = ""
    tail = ""
    carry = ""
    line_error: Optional[str] = None
    capture: Optional[str] = None  # text after <LINEERROR> while its end tag is still unseen
    first = True
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(READ_CHUNK_BYTES)
            if not chunk:
                break
            if decoder is None:
                decoder = codecs.getincrementaldecoder(sniff_codec(chunk[:4096]))("replace")
            text = decoder.decode(chunk)
            if first:
                text = text.lstrip("\ufeff")
                first = False
            if len(head) < _HEAD_CHARS:
                head = (head + text)[:_HEAD_CHARS]
            if line_error is None:
                if capture is None:
                    window = carry + text
                    opened = _LINEERROR_OPEN.search(window)
                    if opened:
                        capture, text_for_error = "", window[opened.end():]
                    else:
                        carry = window[-_CARRY_CHARS:]
                        text_for_error = None
                else:
                    text_for_error = text
                if text_for_error is not None:
                    capture += text_for_error
                    closed = re.search(r"</lineerror>", capture, re.IGNORECASE)
                    if closed or len(capture) >= _LINEERROR_CHARS:
                        line_error = _TAG.sub("", capture[:closed.start()] if closed else capture).strip()
            tail = (tail + text)[-_TAIL_CHARS:]
    if line_error is None and capture is not None:  # file ended inside the element
        line_error = _TAG.sub("", capture).strip()
    if line_error is not None:
        return "Tally reported an error: {}".format(line_error[:300] or "(no details)")
    if _STATUS_ZERO.search(head.lower().split("<body", 1)[0]):
        return "Tally reported an error (STATUS 0) and sent no data. Check the company is open in Tally."
    if not tail.rstrip().lower().endswith(_ENVELOPE_END):
        return "Tally reply was incomplete. Try again; if it keeps happening, narrow the period."
    return None


# --- orchestration ---------------------------------------------------------------

def _gzip_file(src: str, dest: str) -> int:
    with open(src, "rb") as raw, gzip.GzipFile(dest, "wb", compresslevel=6, mtime=0) as out:
        shutil.copyfileobj(raw, out, READ_CHUNK_BYTES)
    return os.path.getsize(dest)


def _remove(*paths: str) -> None:
    for path in paths:
        try:
            os.remove(path)
        except OSError:
            pass


class _Run:
    def __init__(self, cfg: Config, token: str, log: Callable[[str], None],
                 cancel: Optional[threading.Event], api, sleep: Callable[[float], None]):
        self.cfg = cfg
        self.token = token
        self._log = log
        self.cancel = cancel
        self.api = api
        self.sleep = sleep
        self.spool = Spool(cfg.spool_dir)
        self.work_dir = os.path.join(cfg.config_dir, "work")
        self.summary = SyncSummary()
        self.network_down = False  # circuit breaker: set after the first exhausted network failure

    def log(self, message: str) -> None:
        self._log(redact(message, self.token))

    def cancelled(self) -> bool:
        return bool(self.cancel is not None and self.cancel.is_set())

    def add(self, result: ItemResult) -> ItemResult:
        self.summary.items.append(result)
        self.log("{}: {} - {}".format(result.company_name, result.status, result.message))
        return result

    def upload_item(self, item: SpoolItem, label: str = "") -> ItemResult:
        """Upload one spooled item with retry. AuthError propagates so the caller can stop the run."""
        name = str(item.metadata.get("company_name", "?"))
        if self.network_down:
            return ItemResult(name, SPOOLED, "{}Server not reachable earlier in this run. Saved for retry on the next sync."
                              .format(label))

        def on_retry(attempt: int, delay: float, exc: ApiError) -> None:
            self.log("{}: upload attempt {} failed ({}); retrying in {:.1f}s".format(name, attempt, exc, delay))

        try:
            reply = retry(lambda: self.api.upload(item.gz_path, item.metadata), self.cfg.max_retries,
                          sleep=self.sleep, on_retry=on_retry, should_stop=self.cancelled)
        except TransientApiError as exc:
            self.spool.mark_failed(item, str(exc))
            if exc.code == "network_error":
                self.network_down = True  # do not burn the retry budget again for every queued item
            if self.cancelled():
                return ItemResult(name, SPOOLED, "{}Cancelled. Saved for retry on the next sync.".format(label))
            return ItemResult(name, SPOOLED,
                              "{}Server not reachable ({}). Saved for retry on the next sync.".format(label, exc))
        except AuthError:
            raise
        except PermanentApiError as exc:
            self.spool.mark_done(item)  # the server will never accept this export; drop it
            return ItemResult(name, FAILED, "{}Server rejected the upload: {} ({})".format(label, exc.message, exc.code),
                              error_kind=KIND_OTHER)
        except OSError as exc:  # the queued file cannot be opened (locked by antivirus, permissions, ...)
            return self.local_failure(item, name, label, exc)
        self.spool.mark_done(item)
        batch_id = reply.get("import_batch_id")
        if batch_id is None and reply.get("part_count"):
            return ItemResult(name, UPLOADED, "{}part {} of {} sent; the server imports once all parts arrive".format(
                label, int(item.metadata.get("part_index", 0)) + 1, reply["part_count"]))
        detail = "{} vouchers, {} ledgers (batch {})".format(reply.get("vouchers", "?"), reply.get("ledgers", "?"), batch_id)
        if reply.get("vouchers_outside_period"):
            detail += "; skipped {} dated outside the period".format(reply["vouchers_outside_period"])
        if reply.get("idempotent_replay"):
            return ItemResult(name, REPLAY, "{}Server already had this exact export: {}".format(label, detail), batch_id)
        return ItemResult(name, UPLOADED, "{}{}".format(label, detail), batch_id)

    def local_failure(self, item: SpoolItem, name: str, label: str, exc: BaseException) -> ItemResult:
        """A queued export could not be read or processed locally. Keep it spooled and carry on."""
        reason = "{}: {}".format(type(exc).__name__, exc)
        try:
            self.spool.mark_failed(item, reason)
        except Exception:  # bookkeeping must never take the run down either
            pass
        return ItemResult(name, FAILED, "{}Could not read the queued export ({}). It stays queued for the next sync."
                          .format(label, reason), error_kind=KIND_OTHER)

    def auth_stop(self, name: str, exc: ApiError) -> None:
        self.add(ItemResult(name, FAILED, "{} Queued exports are kept; pair the connector again.".format(exc),
                            error_kind=KIND_AUTH))

    def drain(self) -> bool:
        """Upload spooled items oldest first. Returns False when an auth failure stops the run."""
        for item in self.spool.pending():
            if self.cancelled():
                break
            if self.network_down:
                self.log("Server not reachable; the remaining queued exports stay queued.")
                break
            name = str(item.metadata.get("company_name", "?"))
            try:
                self.add(self.upload_item(item, label="(queued) "))
            except AuthError as exc:
                self.auth_stop(name, exc)
                return False
            except Exception as exc:  # one bad queued item must not block the ones behind it
                self.add(self.local_failure(item, name, "(queued) ", exc))
        return True

    def process(self, request: SyncRequest) -> bool:
        """Sync one company. Returns False only when an auth failure must stop the run."""
        try:
            company = verify_company_loaded(self.cfg, request.company_guid)
        except TallyError as exc:
            self.add(ItemResult(request.company_guid, FAILED, str(exc), error_kind=KIND_TALLY))
            return True
        name = company.name
        if not company.guid:
            self.add(ItemResult(name, FAILED, "Tally did not report a GUID for this company.", error_kind=KIND_TALLY))
            return True

        os.makedirs(self.work_dir, exist_ok=True)
        stem = os.path.join(self.work_dir, uuid.uuid4().hex)
        xml_path, gz_path = stem + ".xml", stem + ".xml.gz"
        parts: List[str] = []
        items: List[SpoolItem] = []
        try:
            self.log("{}: pulling {} to {} from Tally".format(name, request.period_start, request.period_end))
            try:
                pulled = pull_ledger_vouchers(self.cfg, company, request.period_start, request.period_end, xml_path)
            except TallyError as exc:
                self.add(ItemResult(name, FAILED, str(exc), error_kind=KIND_TALLY))
                return True
            self.log("{}: received {} bytes from Tally ({} vouchers, {} ledger lines)".format(
                name, pulled.bytes, pulled.voucher_count, pulled.line_count))
            problem = inspect_reply(xml_path)
            if problem is not None:
                self.add(ItemResult(name, FAILED, problem, error_kind=KIND_TALLY))
                return True
            if pulled.voucher_count == 0:
                self.add(ItemResult(name, SKIPPED_EMPTY, "No vouchers in this period; nothing uploaded."))
                return True
            if pulled.line_count == 0:
                # The request names line fields; if this Tally ignores them, uploading would store empty vouchers.
                self.add(ItemResult(name, FAILED, "Tally sent {} vouchers without ledger lines; nothing uploaded. "
                                    "Send connector.log to support.".format(pulled.voucher_count),
                                    error_kind=KIND_TALLY))
                return True
            if self.cancelled():
                self.add(ItemResult(name, FAILED, "Cancelled.", error_kind=KIND_OTHER))
                return True
            metadata = {
                "company_guid": company.guid,
                "company_name": company.name,
                "report_type": "ledger_vouchers",
                "period_start": request.period_start.isoformat(),
                "period_end": request.period_end.isoformat(),
                "connector_version": __version__,
            }
            if request.entity_id is not None:
                metadata["entity_id"] = request.entity_id
            try:
                parts = split_export(xml_path, PART_XML_BYTES)
            except TallyError as exc:
                self.add(ItemResult(name, FAILED, str(exc), error_kind=KIND_OTHER))
                return True
            if parts:
                self.log("{}: too large for one upload; sending it in {} parts".format(name, len(parts)))
                # A server without multi-part support rejects this report_type rather than import a fragment.
                uploads = [(part, sha256_file(part), {"report_type": "ledger_vouchers_part", "upload_id": pulled.sha256,
                                                      "part_index": index, "part_count": len(parts)})
                           for index, part in enumerate(parts)]
            else:
                uploads = [(xml_path, pulled.sha256, {})]
            for src, sha, extra in uploads:
                gz_size = _gzip_file(src, gz_path)
                self.log("{}: compressed to {} bytes".format(name, gz_size))
                items.append(self.spool.add(gz_path, dict(metadata, idempotency_key=sha, **extra)))
        finally:
            _remove(xml_path, xml_path + ".part", gz_path, *parts)
        for item in items:
            try:
                self.add(self.upload_item(item))
            except AuthError as exc:
                self.auth_stop(name, exc)
                return False
        return True


def run_sync(cfg: Config, token: str, requests: List[SyncRequest], log: Callable[[str], None],
             cancel: Optional[threading.Event] = None, api_factory=ApiClient,
             sleep: Callable[[float], None] = time.sleep) -> SyncSummary:
    try:
        validate_ingest_url(cfg.ingest_base_url)
    except ConfigError as exc:
        summary = SyncSummary()
        for request in requests or [None]:
            summary.items.append(ItemResult(request.company_guid if request else "-", FAILED, str(exc),
                                            error_kind=KIND_OTHER))
        return summary

    run = _Run(cfg, token, log, cancel, api_factory(cfg.ingest_base_url, token, cfg.api_timeout_s), sleep)
    if not run.drain():
        return run.summary

    if requests:
        check = preflight(cfg)
        if not check.reachable:
            for request in requests:
                run.add(ItemResult(request.company_guid, FAILED, check.fix_hint, error_kind=KIND_TALLY))
            return run.summary

    for request in requests:
        if run.cancelled():
            run.add(ItemResult(request.company_guid, FAILED, "Cancelled.", error_kind=KIND_OTHER))
            continue
        try:
            keep_going = run.process(request)
        except Exception as exc:  # one company must not take down the others
            run.add(ItemResult(request.company_guid, FAILED,
                               "Unexpected error: {}: {}".format(type(exc).__name__, exc), error_kind=KIND_OTHER))
            keep_going = True
        if not keep_going:
            break
    return run.summary
