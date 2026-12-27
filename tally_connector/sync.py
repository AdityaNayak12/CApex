"""Sync orchestration: drain the spool, pull each company from Tally, upload with retry."""

from __future__ import annotations

import codecs
import gzip
import hashlib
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
from .tally import (CANARY_TIMEOUT_S, READ_CHUNK_BYTES, Company, TallyError, canary_request, census_request,
                    chunk_request, decode_reply, identity_request, masters_request, parse_identity, plan_chunks, post,
                    post_to_file, preflight, read_census, scan_chunk, sha256_file, sniff_codec, verify_company_loaded)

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
# Every uploaded part stays below the server's default 32 MiB cap on decompressed XML (MAX_CONNECTOR_XML_BYTES).
PART_XML_BYTES = 24 * 1024 * 1024
# About 2.4 KB a voucher on real Tally (probe 0.6): about 20 MB a chunk. A bigger chunk is halved and pulled again.
CHUNK_VOUCHERS = 8000
# The server imports a sync set after its last part; the connector polls until it ends (job timeout is 30 min).
IMPORT_POLL_S = 5.0
IMPORT_WAIT_S = 40 * 60
# Where the web page's loading bar stands when Tally has been read, and when every part is uploaded.
READ_PERCENT, UPLOADED_PERCENT = 50, 75
CANARY_FIX = ("Tally is not answering for '{}'. Look at the Tally window for an open message, prompt or "
              "'please wait', close it, check the company is open, then sync again.")


class _Edited(Exception):
    """Vouchers changed in Tally while the year was being pulled."""


@dataclass
class YearPull:
    masters: str
    chunks: List[str]
    voucher_count: int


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

    def outcome(self) -> Tuple[bool, str]:
        """(imported, message) for the company synced, plus any earlier queued export the server refused."""
        if not self.items:
            return False, "Nothing was synced."
        *earlier, last = self.items
        lines = ["{}: {}".format(i.company_name, i.message) for i in earlier if i.status == FAILED]
        return last.status in (UPLOADED, REPLAY), "\n".join([last.message] + lines)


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
        return "Tally reply was incomplete. Try again; if it keeps happening, send connector.log to support."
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


def _no_progress(percent: float, message: str, job_id: Optional[str] = None) -> None:
    pass


class _Run:
    def __init__(self, cfg: Config, token: str, log: Callable[[str], None],
                 cancel: Optional[threading.Event], api, sleep: Callable[[float], None],
                 progress: Callable[..., None] = _no_progress):
        self.cfg = cfg
        self.token = token
        self._log = log
        self.cancel = cancel
        self.api = api
        self.sleep = sleep
        self.progress = progress
        self.spool = Spool(cfg.spool_dir)
        self.work_dir = os.path.join(cfg.config_dir, "work")
        self.summary = SyncSummary()
        self.network_down = False  # circuit breaker: set after the first exhausted network failure
        self.company_name = ""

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
            if reply.get("job_id"):
                if not label:  # the page follows this sync's own import, not one left over from an earlier sync
                    self.progress(UPLOADED_PERCENT, "Checking and importing the vouchers", str(reply["job_id"]))
                reply = self.await_import(name, str(reply["job_id"]))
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

    def await_import(self, name: str, job_id: str) -> dict:
        """Poll the import the last part started. A failed import raises as an inline upload would have; one not
        over yet raises TransientApiError, so the last part stays queued and the next sync finds the same import."""
        self.log("{}: all parts sent; the server is importing".format(name))
        for _ in range(int(IMPORT_WAIT_S / IMPORT_POLL_S)):
            if self.cancelled():
                raise TransientApiError(0, "cancelled", "Cancelled while the server was importing.")
            job = retry(lambda: self.api.import_job(job_id), self.cfg.max_retries,
                        sleep=self.sleep, should_stop=self.cancelled)
            if job.get("status") == "succeeded":
                return job.get("result") or {}
            if job.get("status") == "failed":
                error = job.get("error") or {}
                detail = error.get("detail")
                code, message = (detail.get("code"), detail.get("message")) if isinstance(detail, dict) else (None, detail)
                status = int(error.get("status_code") or 500)
                code, message = str(code or "http_{}".format(status)), str(message or "The import failed.")
                if status >= 500:  # the server stopped mid-import: sending the last part again starts it again
                    raise TransientApiError(status, code, message)
                raise PermanentApiError(status, code, message)
            self.sleep(IMPORT_POLL_S)
        raise TransientApiError(0, "import_slow", "The server was still importing after {} minutes."
                                .format(IMPORT_WAIT_S // 60))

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
        pending = self.spool.pending()
        if pending:
            self.progress(1, "Sending an export saved from an earlier sync")
        for at, item in enumerate(pending):
            if self.cancelled():
                break
            if self.network_down:
                self.log("Server not reachable; the remaining queued exports stay queued.")
                break
            name = str(item.metadata.get("company_name", "?"))
            try:
                result = self.upload_item(item, label="(queued) ")
                upload_id = item.metadata.get("upload_id")
                more = upload_id and any(p.metadata.get("upload_id") == upload_id for p in pending[at + 1:])
                if not (more and result.status in (UPLOADED, REPLAY)):  # one line per upload, not per part
                    self.add(result)
            except AuthError as exc:
                self.auth_stop(name, exc)
                return False
            except Exception as exc:  # one bad queued item must not block the ones behind it
                self.add(self.local_failure(item, name, "(queued) ", exc))
        return True

    # --- pulling a year ---

    def fetch(self, body: bytes, label: str, files: List[str]) -> str:
        """Pull one Tally reply to a work file and check it. A timeout re-checks Tally before giving up."""
        path = os.path.join(self.work_dir, "{}-{}.xml".format(uuid.uuid4().hex, label))
        files.append(path)
        try:
            post_to_file(self.cfg.tally_host, self.cfg.tally_port, body, self.cfg.tally_timeout_s, path)
        except TallyError:
            self.canary(self.company_name)
            raise
        problem = inspect_reply(path)
        if problem is not None:
            raise TallyError(problem)
        return path

    def canary(self, name: str) -> None:
        try:
            raw = post(self.cfg.tally_host, self.cfg.tally_port, canary_request(name), CANARY_TIMEOUT_S)
        except TallyError:
            raise TallyError(CANARY_FIX.format(name)) from None
        if "<GROUP" not in decode_reply(raw).upper():
            raise TallyError(CANARY_FIX.format(name))

    def identity(self, company: Company):
        raw = post(self.cfg.tally_host, self.cfg.tally_port, identity_request(company.name), CANARY_TIMEOUT_S)
        found = parse_identity(raw)
        if found.guid.casefold() != company.guid.casefold():
            raise TallyError("Tally answered for '{}', not '{}'. Close the other companies in Tally and sync again."
                             .format(found.name, company.name))
        return found

    def chunk(self, company: Company, request: SyncRequest, low: int, high: int, want: List[int],
              files: List[str]) -> List[str]:
        """Pull vouchers with AlterID in (low, high]; they must be exactly `want`. Too big: split in two."""
        for attempt in (1, 2):
            path = self.fetch(chunk_request(company.name, request.period_start, request.period_end, low, high),
                              "chunk", files)
            ids, lines = scan_chunk(path)
            if sorted(ids) == want and (lines or not ids):
                break
            os.remove(path)
            if attempt == 2:
                if ids and not lines:
                    raise TallyError("Tally sent {} vouchers without ledger lines; nothing uploaded. "
                                     "Send connector.log to support.".format(len(ids)))
                raise _Edited("Tally sent {} vouchers for AlterIDs {}-{}, expected {}.".format(
                    len(ids), low + 1, high, len(want)))
            self.log("{}: AlterIDs {}-{} came back with {} vouchers, expected {}; pulling again".format(
                company.name, low + 1, high, len(ids), len(want)))
        if os.path.getsize(path) > PART_XML_BYTES:
            if len(want) < 2:
                raise TallyError("One voucher is too large to upload. Send connector.log to support.")
            os.remove(path)
            middle = want[len(want) // 2 - 1]
            return (self.chunk(company, request, low, middle, want[:len(want) // 2], files)
                    + self.chunk(company, request, middle, high, want[len(want) // 2:], files))
        return [path]

    def pull_year(self, company: Company, request: SyncRequest, files: List[str]) -> Optional[YearPull]:
        """Canary, identity, masters, census, then AlterID chunks checked against the census. None: no vouchers."""
        name, start, end = company.name, request.period_start, request.period_end
        self.progress(2, "Checking that Tally is answering")
        self.canary(name)
        before = self.identity(company)
        self.progress(5, "Reading ledgers and groups from Tally")
        masters = self.fetch(masters_request(name, start, end), "masters", files)
        self.progress(10, "Listing the year's vouchers in Tally")
        census_path = self.fetch(census_request(name, start, end), "census", files)
        census = read_census(census_path)
        os.remove(census_path)
        if not census:
            return None
        outside = sum(not start.strftime("%Y%m%d") <= r.date <= end.strftime("%Y%m%d") for r in census)
        if outside == len(census):
            raise TallyError("Tally listed {} vouchers, none dated {} to {}, so it did not open that year. "
                             "Send connector.log to support.".format(outside, start, end))
        if outside:  # the server skips them and still counts them against the census
            self.log("{}: {} of {} vouchers are dated outside the year".format(name, outside, len(census)))
        plan = plan_chunks([r.alter_id for r in census], CHUNK_VOUCHERS)
        self.log("{}: {} vouchers in the year; pulling them in {} chunks".format(name, len(census), len(plan)))
        chunks: List[str] = []
        for index, (low, high, want) in enumerate(plan, 1):
            if self.cancelled():
                raise TallyError("Cancelled.")
            self.progress(12 + (READ_PERCENT - 12) * (index - 1) / len(plan),
                          "Reading vouchers from Tally ({} of {})".format(index, len(plan)))
            chunks += self.chunk(company, request, low, high, want, files)
            self.log("{}: chunk {} of {} ({} vouchers, {} bytes)".format(
                name, index, len(plan), len(want), sum(os.path.getsize(p) for p in chunks[-1:])))
        if self.identity(company).alt_vch_id != before.alt_vch_id:
            raise _Edited("Vouchers were changed in Tally during the pull.")
        return YearPull(masters, chunks, len(census))

    def process(self, request: SyncRequest) -> bool:
        """Sync one company. Returns False only when an auth failure must stop the run."""
        start, end = request.period_start, request.period_end
        if (start.month, start.day, end.month, end.day, end.year - start.year) != (4, 1, 3, 31, 1):
            # Tally scopes vouchers correctly only for whole months, and the server checks a whole year.
            self.add(ItemResult(request.company_guid, FAILED, "Sync a whole financial year (1 April to 31 March); "
                                "{} to {} is not one.".format(start, end), error_kind=KIND_OTHER))
            return True
        try:
            company = verify_company_loaded(self.cfg, request.company_guid)
        except TallyError as exc:
            self.add(ItemResult(request.company_guid, FAILED, str(exc), error_kind=KIND_TALLY))
            return True
        name = self.company_name = company.name
        if not company.guid:
            self.add(ItemResult(name, FAILED, "Tally did not report a GUID for this company.", error_kind=KIND_TALLY))
            return True

        os.makedirs(self.work_dir, exist_ok=True)
        files: List[str] = []
        items: List[SpoolItem] = []
        try:
            self.log("{}: pulling {} to {} from Tally".format(name, request.period_start, request.period_end))
            pulled = None
            for attempt in (1, 2):
                try:
                    pulled = self.pull_year(company, request, files)
                    break
                except _Edited as exc:
                    _remove(*files)
                    files.clear()
                    if attempt == 2:
                        self.add(ItemResult(name, FAILED, "{} Vouchers are being edited in Tally; sync again when it "
                                            "is idle.".format(exc), error_kind=KIND_TALLY))
                        return True
                    self.log("{}: {} Pulling the year again.".format(name, exc))
                except TallyError as exc:
                    self.add(ItemResult(name, FAILED, str(exc), error_kind=KIND_OTHER if self.cancelled() else KIND_TALLY))
                    return True
            if pulled is None:
                self.add(ItemResult(name, SKIPPED_EMPTY, "No vouchers in this period; nothing uploaded."))
                return True
            self.progress(READ_PERCENT, "Preparing the upload")
            paths = [pulled.masters] + pulled.chunks
            shas = [sha256_file(path) for path in paths]
            metadata = {
                "company_guid": company.guid,
                "company_name": company.name,
                "report_type": "tally_sync_part",
                "period_start": request.period_start.isoformat(),
                "period_end": request.period_end.isoformat(),
                "connector_version": __version__,
                "upload_id": hashlib.sha256("".join(shas).encode("ascii")).hexdigest(),
                "part_count": len(paths),
                "voucher_count": pulled.voucher_count,
            }
            if request.entity_id is not None:
                metadata["entity_id"] = request.entity_id
            gz_path = os.path.join(self.work_dir, uuid.uuid4().hex + ".xml.gz")
            files.append(gz_path)
            for index, (path, sha) in enumerate(zip(paths, shas)):
                _gzip_file(path, gz_path)
                # A chunk can repeat byte for byte in a later pull with new masters: key the queue by upload too.
                key = hashlib.sha256((metadata["upload_id"] + sha).encode("ascii")).hexdigest()
                items.append(self.spool.add(gz_path, dict(metadata, idempotency_key=sha, part_index=index), key=key))
            self.log("{}: {} vouchers in {} parts queued for upload".format(name, pulled.voucher_count, len(paths)))
        finally:
            _remove(*files)
        result = None
        for sent, item in enumerate(items):  # one line per company: the last part's reply, or the first part that did not go up
            self.progress(READ_PERCENT + (UPLOADED_PERCENT - READ_PERCENT) * sent / len(items),
                          "Uploading ({} of {})".format(sent + 1, len(items)))
            try:
                result = self.upload_item(item)
            except AuthError as exc:
                self.auth_stop(name, exc)
                return False
            if result.status not in (UPLOADED, REPLAY):
                if result.status == FAILED:  # the server refused a part, so it will never import this upload
                    for rest in items[sent + 1:]:
                        self.spool.mark_done(rest)
                break
        self.add(result)
        return True


def run_sync(cfg: Config, token: str, requests: List[SyncRequest], log: Callable[[str], None],
             cancel: Optional[threading.Event] = None, api_factory=ApiClient,
             sleep: Callable[[float], None] = time.sleep,
             progress: Callable[..., None] = _no_progress) -> SyncSummary:
    try:
        validate_ingest_url(cfg.ingest_base_url)
    except ConfigError as exc:
        summary = SyncSummary()
        for request in requests or [None]:
            summary.items.append(ItemResult(request.company_guid if request else "-", FAILED, str(exc),
                                            error_kind=KIND_OTHER))
        return summary

    run = _Run(cfg, token, log, cancel, api_factory(cfg.ingest_base_url, token, cfg.api_timeout_s), sleep, progress)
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
