"""Token-authenticated upload path for the Tally desktop connector.

The connector sends a gzip-compressed Tally ledger/voucher export plus JSON
metadata. Everything after authentication reuses the same parse, validate and
ingest code as the server-side Tally pull so both paths yield identical data.
"""

import hashlib
import logging
import math
import re
import threading
import time
import zlib
from collections import defaultdict, deque
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Deque, Dict, Literal, Optional

from fastapi import HTTPException, UploadFile, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import settings
from app.audit.activity import require_auditor
from app.audit.immutability import LOCKED_ENGAGEMENT_MESSAGE
from app.clock import utcnow
from app.db.models import ConnectorToken, ConnectorUploadPart, Entity, ImportBatch, User
from app.ingestion.limits import (
    MAX_UPLOAD_BYTES,
    UploadTooLargeError,
    read_upload_limited,
)
from app.ingestion.tally_http import validate_parsed_tally
from app.ingestion.tally_normalizer import VoucherStream
from app.ingestion.tally_parser import TallyConnectorError, parse_tally_xml
from app.ingestion.schema import SourceFamily
from app.observability import error_origin
from app.ingestion.pipeline import (
    _BatchIngestionError,
    _ensure_entity_mutable,
    _existing_import_batch,
    _ingest_tally_batch,
    _ingestion_failure_detail,
    _ingestion_response,
    _safe_tally_error,
)

logger = logging.getLogger(__name__)

UPLOAD_RATE_LIMIT = 30
UPLOAD_RATE_WINDOW_SECONDS = 60
MAX_GZIP_RATIO = 200
_GZIP_CHUNK_BYTES = 1024 * 1024
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
# Parts are parsed one at a time, so this bounds storage and import time, not memory.
MAX_UPLOAD_PARTS = 32
# First key of the per-entity upload advisory lock; the second is the entity id.
_UPLOAD_LOCK_NAMESPACE = 0x7A11
# An incomplete set older than this is dropped; the connector re-pulls on the next sync.
UPLOAD_PART_TTL = timedelta(hours=24)


def error(status_code: int, code: str, message: str, headers: Optional[Dict[str, str]] = None, **extra: Any) -> HTTPException:
    detail: Dict[str, Any] = {"code": code, "message": message}
    detail.update(extra)
    return HTTPException(status_code=status_code, detail=detail, headers=headers)


# --- rate limiting ---


class SlidingWindowRateLimiter:
    """In-process sliding window keyed by an arbitrary hashable (here the token id)."""

    def __init__(self, limit: int, window_seconds: float) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._hits: Dict[Any, Deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: Any, now: Optional[float] = None) -> Optional[int]:
        """Record a hit. Return None if allowed, else whole seconds until a slot frees."""
        current = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and current - hits[0] >= self.window_seconds:
                hits.popleft()
            if len(hits) >= self.limit:
                return max(1, math.ceil(self.window_seconds - (current - hits[0])))
            hits.append(current)
            return None

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


rate_limiter = SlidingWindowRateLimiter(UPLOAD_RATE_LIMIT, UPLOAD_RATE_WINDOW_SECONDS)


# --- gzip ---


class GzipTooLargeError(ValueError):
    """Decompressed output exceeds the byte cap or the allowed expansion ratio."""


class InvalidGzipError(ValueError):
    """Input is not a complete, well-formed gzip stream."""


def read_gzip_bounded(raw: bytes, max_out: int, max_ratio: int = MAX_GZIP_RATIO) -> bytes:
    """Gunzip ``raw`` without ever materializing more than the allowed output."""
    allowed = min(max_out, max(len(raw), 1) * max_ratio)
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    chunks: list = []
    total = 0
    pending = raw
    try:
        while not decompressor.eof:
            chunk = decompressor.decompress(pending, _GZIP_CHUNK_BYTES)
            total += len(chunk)
            if total > allowed:
                raise GzipTooLargeError("Decompressed payload exceeds the allowed size.")
            if chunk:
                chunks.append(chunk)
            pending = decompressor.unconsumed_tail
            if not chunk and not pending:
                break
    except zlib.error as exc:
        raise InvalidGzipError("Upload is not valid gzip data.") from exc
    if not decompressor.eof:
        raise InvalidGzipError("Upload is not valid gzip data.")
    return b"".join(chunks)


# --- metadata ---


class UploadMetadata(BaseModel):
    company_guid: str = Field(min_length=1, max_length=64)
    company_name: str = Field(min_length=1, max_length=255)
    entity_id: Optional[int] = None
    # A part has its own type so a server without multi-part support refuses it instead of importing a fragment.
    # tally_sync_part (connector 0.3+): part 0 holds the masters and company identity, the other parts hold
    # vouchers only, and voucher_count is the connector's census of the year.
    report_type: Literal["ledger_vouchers", "ledger_vouchers_part", "tally_sync_part"]
    period_start: date
    period_end: date
    connector_version: str = Field(min_length=1, max_length=32)
    idempotency_key: str
    # Multi-part uploads: upload_id is the sha256 of the whole pull; idempotency_key is this part's.
    upload_id: Optional[str] = None
    part_index: Optional[int] = Field(default=None, ge=0)
    part_count: Optional[int] = Field(default=None, ge=1, le=MAX_UPLOAD_PARTS)
    voucher_count: Optional[int] = Field(default=None, ge=0)

    @field_validator("company_guid", "company_name", "connector_version")
    @classmethod
    def _stripped(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("idempotency_key", "upload_id")
    @classmethod
    def _hex(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and not _HEX64.match(value):
            raise ValueError("must be 64 lowercase hex characters")
        return value

    @model_validator(mode="after")
    def _period_order(self) -> "UploadMetadata":
        if self.period_start > self.period_end:
            raise ValueError("period_start must be on or before period_end")
        return self

    @model_validator(mode="after")
    def _parts(self) -> "UploadMetadata":
        fields = (self.upload_id, self.part_index, self.part_count)
        if any(value is None for value in fields) and any(value is not None for value in fields):
            raise ValueError("upload_id, part_index and part_count go together")
        if (self.report_type != "ledger_vouchers") != (self.part_count is not None):
            raise ValueError(f"report_type {self.report_type} needs upload_id, part_index and part_count")
        if self.sync_v2 != (self.voucher_count is not None):
            raise ValueError("voucher_count goes with report_type tally_sync_part only")
        if self.sync_v2 and self.part_count < 2:
            raise ValueError("a tally_sync_part set has the masters part and at least one voucher part")
        if self.part_count is not None and self.part_index >= self.part_count:
            raise ValueError("part_index must be below part_count")
        return self

    @property
    def multipart(self) -> bool:
        return self.part_count is not None and self.part_count > 1

    @property
    def sync_v2(self) -> bool:
        return self.report_type == "tally_sync_part"


def parse_metadata(raw: str) -> UploadMetadata:
    try:
        return UploadMetadata.model_validate_json(raw)
    except ValidationError as exc:
        fields = sorted({".".join(str(p) for p in e["loc"]) or "metadata" for e in exc.errors()})
        raise error(
            422,
            "invalid_metadata",
            "Upload metadata is invalid: " + ", ".join(fields) + ".",
        ) from None


# --- company binding ---


def plan_binding(db: Session, org_id: int, entity: Entity, guid: str, *, rebind: bool) -> bool:
    """Validate a binding without writing. Return True if the entity row must change."""
    elsewhere = (
        db.query(Entity.id)
        .filter(Entity.organization_id == org_id, Entity.tally_company_guid == guid, Entity.id != entity.id)
        .first()
    )
    if elsewhere is not None:
        raise error(
            status.HTTP_409_CONFLICT,
            "guid_bound_elsewhere",
            "This Tally company is already bound to a different entity.",
        )
    if entity.tally_company_guid is not None and entity.tally_company_guid != guid and not rebind:
        raise error(
            status.HTTP_409_CONFLICT,
            "entity_bound_to_other_company",
            "This entity is already bound to a different Tally company.",
        )
    return entity.tally_company_guid != guid


def apply_binding(db: Session, entity: Entity, guid: str, name: str) -> None:
    entity.tally_company_guid = guid
    entity.tally_company_name = name
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise error(
            status.HTTP_409_CONFLICT,
            "guid_bound_elsewhere",
            "This Tally company is already bound to a different entity.",
        ) from None


def get_org_entity(db: Session, org_id: int, entity_id: int) -> Entity:
    entity = db.query(Entity).filter(Entity.id == entity_id, Entity.organization_id == org_id).first()
    if entity is None:
        raise error(status.HTTP_404_NOT_FOUND, "entity_not_found", "Entity not found.")
    return entity


# --- upload ---


def parse_and_validate_upload(xml: bytes, meta: "UploadMetadata") -> dict:
    """Parse + validate decompressed XML exactly as the server-side Tally pull does."""
    parsed = _parse_upload(xml, meta)
    _validate_upload(parsed, meta)
    return parsed


def _parse_upload(xml: bytes, meta: "UploadMetadata", *, masters: bool = True) -> dict:
    return parse_tally_xml(
        xml,
        fallback_entity_name=meta.company_name,
        fallback_period_start=meta.period_start,
        fallback_period_end=meta.period_end,
        require_status=True,
        balance_sign="tally",
        # Tally ignores the requested dates for voucher collections and can send vouchers from outside the period.
        keep_period=(meta.period_start, meta.period_end),
        require_ledgers=masters,
    )


def _validate_upload(parsed: dict, meta: "UploadMetadata") -> None:
    validate_parsed_tally(
        parsed,
        company_name=meta.company_name,
        period_start=meta.period_start,
        period_end=meta.period_end,
    )


# --- multi-part uploads ---


def _stage_part(db: Session, entity: Entity, meta: UploadMetadata, raw: bytes) -> int:
    """Store one part of a set (a retried part is a no-op). Returns how many parts of the set are stored."""
    db.query(ConnectorUploadPart).filter(
        ConnectorUploadPart.created_at < utcnow() - UPLOAD_PART_TTL
    ).delete(synchronize_session=False)
    rows = (
        db.query(ConnectorUploadPart)
        .filter(ConnectorUploadPart.entity_id == entity.id, ConnectorUploadPart.upload_id == meta.upload_id)
        .all()
    )
    if any((row.part_count, row.period_start, row.period_end) != (meta.part_count, meta.period_start, meta.period_end)
           for row in rows):
        raise error(422, "part_mismatch", "This part does not match the parts of this export already received.")
    same = next((row for row in rows if row.part_index == meta.part_index), None)
    if same is not None and same.xml_sha256 != meta.idempotency_key:
        raise error(422, "part_mismatch", "A different part with this number was already received for this export.")
    if same is None:
        db.add(ConnectorUploadPart(
            entity_id=entity.id,
            upload_id=meta.upload_id,
            part_index=meta.part_index,
            part_count=meta.part_count,
            period_start=meta.period_start,
            period_end=meta.period_end,
            xml_sha256=meta.idempotency_key,
            gz_bytes=raw,
        ))
    try:
        db.commit()
    except IntegrityError:  # the same part arrived twice at once; the other request stored it
        db.rollback()
    return (
        db.query(ConnectorUploadPart)
        .filter(ConnectorUploadPart.entity_id == entity.id, ConnectorUploadPart.upload_id == meta.upload_id)
        .count()
    )


def _drop_parts(db: Session, entity_id: int, upload_id: str) -> None:
    """Delete a set's staged parts once its batch holds the raw export; otherwise they double its storage."""
    db.query(ConnectorUploadPart).filter(
        ConnectorUploadPart.entity_id == entity_id, ConnectorUploadPart.upload_id == upload_id
    ).delete(synchronize_session=False)
    db.commit()


def _imported_set(db: Session, entity_id: int, meta: UploadMetadata) -> Optional[ImportBatch]:
    """The active batch a multi-part set was already imported as, found by upload id (its parts are deleted).

    Same period only: the same export sent for another period goes on to the duplicate_period_mismatch 409.
    """
    return (
        db.query(ImportBatch)
        .filter(
            ImportBatch.entity_id == entity_id,
            ImportBatch.source == "tally_connector",
            ImportBatch.status == "ACTIVE",
            ImportBatch.source_metadata["idempotency_key"].as_string() == meta.upload_id,
            ImportBatch.coverage_start == meta.period_start,
            ImportBatch.coverage_end == meta.period_end,
        )
        .order_by(ImportBatch.id.desc())
        .first()
    )


def _assemble_parts(db: Session, entity: Entity, meta: UploadMetadata) -> Optional[tuple[bytes, dict, list[dict]]]:
    """Check every stored part, then return (raw gzip of all parts, parsed export with vouchers read part by part,
    roll-forward differences an approver let through).

    None when the parts are gone: a concurrent attempt imported the set and deleted them while this one waited.

    Only one part is parsed at a time: once here to validate the whole set before anything is written,
    and again while the import streams its vouchers.
    """
    # Row locks serialize a retried last part behind the first attempt, which then finds the batch and replays.
    rows = (
        db.query(ConnectorUploadPart)
        .filter(ConnectorUploadPart.entity_id == entity.id, ConnectorUploadPart.upload_id == meta.upload_id)
        .order_by(ConnectorUploadPart.part_index)
        .with_for_update()
        .all()
    )
    if len(rows) < meta.part_count:
        return None
    blobs = [row.gz_bytes for row in rows]

    def parse(index: int) -> dict:
        # v2: only part 0 carries masters; older sets repeat them in every part.
        return _parse_upload(read_gzip_bounded(blobs[index], settings.max_connector_xml_bytes()), meta,
                             masters=not meta.sync_v2 or index == 0)

    masters: Optional[dict] = None
    seen: set = set()
    count = outside = flagged = 0
    movements: Dict[str, Decimal] = defaultdict(Decimal)
    for index in range(len(blobs)):
        part = parse(index)
        for voucher in part["vouchers"]:
            if voucher["source_voucher_id"] in seen:
                raise TallyConnectorError(
                    f"Tally response contains duplicate voucher identifier '{voucher['source_voucher_id']}'."
                )
            seen.add(voucher["source_voucher_id"])
            for line in voucher["entries"]:
                movements[line["ledger_name"]] += line["amount"] if line["type"] == "debit" else -line["amount"]
        count += len(part["vouchers"])
        outside += part["vouchers_outside_period"]
        flagged += part.get("vouchers_cancelled_or_optional", 0)
        if masters is None:
            masters = {**part, "vouchers": None}
    assert masters is not None  # called only once part_count parts are stored

    def vouchers():
        for index in range(len(blobs)):
            yield from parse(index)["vouchers"]

    parsed = {**masters, "vouchers": VoucherStream(vouchers, count), "vouchers_outside_period": outside}
    differences: list[dict] = []
    if meta.sync_v2:
        differences = _check_sync(masters, meta, count + outside + flagged, movements,
                                  allow_rollforward=bool(entity.tally_rollforward_override))
    # Concatenated gzip members are one valid gzip stream: the raw record of the whole set.
    return b"".join(blobs), parsed, differences


class RollForwardError(TallyConnectorError):
    """Ledger balances that the vouchers don't explain: a voucher, a line or a period is missing."""

    def __init__(self, ledgers: list[dict], unmatched_names: list[str]):
        super().__init__(f"{len(ledgers)} ledgers do not roll forward: opening + vouchers differs from closing.")
        self.ledgers = ledgers
        self.unmatched_names = unmatched_names


ROLL_FORWARD_TOLERANCE = Decimal("0.01")
ROLL_FORWARD_LISTED = 50


def roll_forward_differences(ledgers: list[dict], movements: Dict[str, Decimal]) -> list[dict]:
    """Ledgers whose opening + voucher movement (debit positive) is not their closing, largest first."""
    rows = []
    for ledger in ledgers:
        # shortcut: Tally computes the reserved Profit & Loss A/c (under Primary) instead of posting to it;
        # matched by group, so a user ledger placed directly under Primary is skipped too.
        if ledger["group_name"] == "Primary" or ledger.get("closing_balance") is None:
            continue
        moved = movements.get(ledger["name"], Decimal("0"))
        difference = ledger["opening_balance"] + moved - ledger["closing_balance"]
        if abs(difference) > ROLL_FORWARD_TOLERANCE:
            rows.append({"ledger": ledger["name"], "opening": str(ledger["opening_balance"]), "vouchers": str(moved),
                         "closing": str(ledger["closing_balance"]), "difference": str(difference)})
    return sorted(rows, key=lambda row: -abs(Decimal(row["difference"])))


def _check_sync(masters: dict, meta: UploadMetadata, received: int, movements: Dict[str, Decimal], *,
                allow_rollforward: bool = False) -> list[dict]:
    """Connector 0.3 checks: the company Tally named, the census count, and the ledger roll-forward.

    Returns the roll-forward differences, which are only ever non-empty when allow_rollforward is set.
    """
    guid = masters["entity"].get("guid")
    if guid != meta.company_guid:
        raise TallyConnectorError(
            "The masters part does not name the company being synced. Open only that company in Tally and sync again."
        )
    if received != meta.voucher_count:
        raise TallyConnectorError(
            f"The parts hold {received} vouchers but Tally listed {meta.voucher_count} for the year. Sync again."
        )
    differences = roll_forward_differences(masters["ledgers"], movements)
    if differences and not allow_rollforward:
        unmatched = sorted(set(movements) - {ledger["name"] for ledger in masters["ledgers"]})
        raise RollForwardError(differences, unmatched)
    return differences


def _wait_for_entity_upload(db: Session, entity_id: int) -> None:
    """Hold one connector upload per entity until this transaction ends.

    A connector that times out retries while the first attempt is still importing; without this the retry
    imports the same export in parallel in the same worker, which ran production out of memory on 2026-12-12.
    The retry now waits, then finds the committed batch and replays it.
    shortcut: Postgres only (SQLite runs one request at a time in dev and tests).
    """
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:ns, :entity_id)"),
                   {"ns": _UPLOAD_LOCK_NAMESPACE, "entity_id": entity_id})


def resolve_uploader(db: Session, token: ConnectorToken) -> User:
    """The token's creator, or 403 token_owner_invalid when they may no longer upload."""
    denied = error(
        status.HTTP_403_FORBIDDEN,
        "token_owner_invalid",
        "The user who created this connector token can no longer upload. Create a new token.",
    )
    user = db.get(User, token.created_by_user_id) if token.created_by_user_id is not None else None
    if user is None or not user.is_active or user.organization_id != token.organization_id:
        raise denied
    try:
        require_auditor(user)
    except HTTPException:
        raise denied from None
    return user


def _replay_response(batch: ImportBatch, entity: Entity, parsed: Optional[dict]) -> dict:
    """parsed is None for a part of a set imported earlier: its other parts are gone, so counts come from the batch."""
    report = batch.validation_report or {}
    return {
        "import_batch_id": batch.id,
        "entity_id": entity.id,
        "idempotent_replay": True,
        "ledgers": len(parsed["ledgers"]) if parsed else report.get("ledger_count", 0),
        "vouchers": len(parsed["vouchers"]) if parsed else report.get("voucher_count", 0),
        "vouchers_outside_period": (parsed["vouchers_outside_period"] if parsed
                                    else report.get("vouchers_outside_period", 0)),
        "message": "This export was already imported; returning the existing batch.",
    }


def process_upload(
    db: Session,
    *,
    token: ConnectorToken,
    file: Optional[UploadFile],
    metadata_raw: str,
) -> dict:
    token_id = token.id
    org_id = token.organization_id

    # 1. rate limit
    retry_after = rate_limiter.check(token_id)
    if retry_after is not None:
        raise error(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "rate_limited",
            "Too many uploads. Retry later.",
            headers={"Retry-After": str(retry_after)},
        )

    # 2. uploader identity
    uploader = resolve_uploader(db, token)

    if file is None:
        raise error(422, "invalid_metadata", "Upload file part is missing.")
    meta = parse_metadata(metadata_raw)

    # 3. resolve entity (no writes yet)
    entity = (
        db.query(Entity)
        .filter(Entity.organization_id == org_id, Entity.tally_company_guid == meta.company_guid)
        .first()
    )
    bind_needed = False
    if entity is None:
        if meta.entity_id is None:
            raise error(
                422,
                "company_not_mapped",
                "This Tally company is not mapped to an entity. Pick an entity to bind it to.",
            )
        entity = get_org_entity(db, org_id, meta.entity_id)
        bind_needed = plan_binding(db, org_id, entity, meta.company_guid, rebind=False)
    previous_binding = (entity.tally_company_guid, entity.tally_company_name)

    # 4. read + decompress
    try:
        raw = read_upload_limited(file, MAX_UPLOAD_BYTES)
    except UploadTooLargeError:
        raise error(
            413, "payload_too_large", "Upload exceeds the maximum allowed size."
        ) from None
    try:
        xml = read_gzip_bounded(raw, settings.max_connector_xml_bytes(), max_ratio=MAX_GZIP_RATIO)
    except GzipTooLargeError:
        raise error(
            413,
            "payload_too_large",
            "Decompressed export exceeds the maximum allowed size.",
        ) from None
    except InvalidGzipError:
        raise error(422, "invalid_gzip", "Upload is not valid gzip data.") from None

    # 5. idempotency key
    if hashlib.sha256(xml).hexdigest() != meta.idempotency_key:
        raise error(
            422,
            "idempotency_mismatch",
            "Idempotency key does not match the uploaded export.",
        )

    # 6. parse + validate (same path as the server-side pull); a multi-part set waits for its last part
    if meta.multipart:
        done = _imported_set(db, entity.id, meta)
        if done is not None:  # a part re-sent after its set was imported
            logger.info("connector upload replay token_id=%s batch_id=%s", token_id, done.id)
            return _replay_response(done, entity, None)
        received = _stage_part(db, entity, meta, raw)
        if received < meta.part_count:
            logger.info("connector upload part token_id=%s part=%s/%s", token_id, meta.part_index + 1, meta.part_count)
            return {
                "import_batch_id": None,
                "entity_id": entity.id,
                "idempotent_replay": False,
                "ledgers": 0,
                "vouchers": 0,
                "parts_received": received,
                "part_count": meta.part_count,
                "message": f"Part {meta.part_index + 1} of {meta.part_count} received; waiting for the rest.",
            }
        if imports_in_background(meta):
            return _enqueue_import(db, token_id=token_id, entity=entity, uploader=uploader, meta=meta)
    return _import(db, token_id=token_id, entity=entity, uploader=uploader, meta=meta, xml=xml,
                   bind_needed=bind_needed, previous_binding=previous_binding)


def _import(db: Session, *, token_id: int, entity: Entity, uploader: User, meta: UploadMetadata, xml: bytes,
            bind_needed: bool, previous_binding: tuple) -> dict:
    """Steps 6 to 8 of an upload: parse and check (a whole set once its last part is stored), then ingest."""
    contents = xml
    differences: list[dict] = []
    if not meta.multipart:  # the last part of a set is serialized by its part-row locks instead
        _wait_for_entity_upload(db, entity.id)
    try:
        if meta.multipart:
            assembled = _assemble_parts(db, entity, meta)
            if assembled is None:
                done = _imported_set(db, entity.id, meta)
                if done is None:
                    raise TallyConnectorError("Some parts of this export are missing. Send the export again.")
                logger.info("connector upload replay token_id=%s batch_id=%s", token_id, done.id)
                return _replay_response(done, entity, None)
            contents, parsed, differences = assembled
            _validate_upload(parsed, meta)
        else:
            parsed = parse_and_validate_upload(xml, meta)
    except RollForwardError as exc:
        logger.warning("Connector upload rejected: %s ledgers do not roll forward", len(exc.ledgers))
        # Kept on the entity so an approver can read the ledgers and let the next sync import anyway.
        entity.tally_rollforward_rejection = {
            "at": utcnow().isoformat(), "period_start": meta.period_start.isoformat(),
            "period_end": meta.period_end.isoformat(), "ledger_count": len(exc.ledgers),
            "ledgers": exc.ledgers[:ROLL_FORWARD_LISTED],
            "unmatched_names": exc.unmatched_names[:ROLL_FORWARD_LISTED],
        }
        db.commit()
        raise error(422, "rollforward_mismatch", _safe_tally_error(exc), ledger_count=len(exc.ledgers),
                    ledgers=exc.ledgers[:ROLL_FORWARD_LISTED]) from None
    except Exception as exc:  # noqa: BLE001 - every parser failure is a client data problem
        logger.warning("Connector upload rejected: %s", error_origin(exc))
        raise error(
            422, "invalid_tally_data", _safe_tally_error(exc)
        ) from None

    # 7. replay pre-check; a SUPERSEDED or FAILED duplicate is re-activated or retried by the ingest below
    existing = _existing_import_batch(db, entity.id, contents)
    if existing is not None and existing.status == "ACTIVE":
        # Duplicates are scoped by content only; the same bytes must not stand in for another period's import.
        if (existing.coverage_start, existing.coverage_end) != (meta.period_start, meta.period_end):
            raise error(
                status.HTTP_409_CONFLICT,
                "duplicate_period_mismatch",
                f"This exact Tally export was already imported for {existing.coverage_start} to "
                f"{existing.coverage_end}. The same export cannot be imported for a different period.",
            )
        if bind_needed:
            apply_binding(db, entity, meta.company_guid, meta.company_name)
            db.commit()
        logger.info("connector upload replay token_id=%s batch_id=%s", token_id, existing.id)
        if meta.multipart:
            _drop_parts(db, entity.id, meta.upload_id)
        return _replay_response(existing, entity, parsed)

    # 8. ingest; binding rides in the same transaction.
    # Content-hash races are already absorbed (savepoint) inside stage_import_batch, so
    # no separate IntegrityError replay branch is needed here.
    # Lock check before the binding UPDATE: engagements are locked before the entity, as in delete and web ingest.
    try:
        _ensure_entity_mutable(db, entity.id, meta.period_start, meta.period_end)
    except HTTPException:
        raise error(status.HTTP_409_CONFLICT, "engagement_locked", LOCKED_ENGAGEMENT_MESSAGE) from None
    if bind_needed:
        apply_binding(db, entity, meta.company_guid, meta.company_name)
    try:
        batch = _ingest_tally_batch(
            db,
            entity=entity,
            current_user=uploader,
            parsed_data=parsed,
            contents=contents,
            period_start=meta.period_start,
            period_end=meta.period_end,
            source="tally_connector",
            original_filename=f"tally-connector-{meta.period_end.isoformat()}.xml",
            source_metadata={
                "connector": "tally_connector",
                "token_id": token_id,
                "connector_version": meta.connector_version,
                "company_guid": meta.company_guid,
                "company_name": meta.company_name,
                "idempotency_key": meta.upload_id if meta.multipart else meta.idempotency_key,
                "report_type": "ledger_vouchers",
                **({"part_count": meta.part_count, "raw_format": "gzip_parts"} if meta.multipart else {}),
                **({"rollforward_override": {**entity.tally_rollforward_override, "ledger_count": len(differences),
                                             "ledgers": differences[:ROLL_FORWARD_LISTED]}} if differences else {}),
            },
        )
    except _BatchIngestionError as exc:
        if bind_needed:  # the failed-batch bookkeeping committed the binding; undo it
            entity.tally_company_guid, entity.tally_company_name = previous_binding
            db.commit()
        detail = _ingestion_failure_detail(
            db,
            entity,
            source_family=SourceFamily.TALLY.value,
            message=exc.safe_message,
            period_start=meta.period_start,
            failed_batch_id=exc.batch_id,
            failed_batch_status=exc.batch_status,
            failed_batch_report=exc.batch_report,
            errors=[exc.safe_message],
        )
        detail["code"] = "ingestion_failed"
        raise HTTPException(status_code=422, detail=detail) from None
    except HTTPException as exc:
        if exc.detail != LOCKED_ENGAGEMENT_MESSAGE:
            db.rollback()
            raise
        raise error(exc.status_code, "engagement_locked", LOCKED_ENGAGEMENT_MESSAGE) from None
    except Exception:
        db.rollback()
        raise

    if meta.sync_v2 and (entity.tally_rollforward_rejection or entity.tally_rollforward_override):
        # A year imported: an earlier refusal is settled, and a leave to import is used up (or no longer needed).
        entity.tally_rollforward_rejection = entity.tally_rollforward_override = None
        db.commit()
    if meta.multipart:
        _drop_parts(db, entity.id, meta.upload_id)
    summary = _ingestion_response(db, entity, batch, message="Tally connector import successful")
    logger.info("connector upload ok token_id=%s batch_id=%s", token_id, batch.id)
    return {
        "import_batch_id": batch.id,
        "entity_id": entity.id,
        "idempotent_replay": False,
        "ledgers": len(parsed["ledgers"]),
        "vouchers": len(parsed["vouchers"]),
        "vouchers_outside_period": parsed["vouchers_outside_period"],
        "message": summary.message,
    }


# --- background import (connector 0.4) ---

BACKGROUND_IMPORT_FROM = (0, 4, 0)


def imports_in_background(meta: UploadMetadata) -> bool:
    """Connector 0.4 and later poll for a sync set's import; 0.3 waits on its last part's request."""
    if not meta.sync_v2:
        return False
    try:
        version = tuple(int(piece) for piece in meta.connector_version.split(".")[:3])
    except ValueError:
        return False
    return version >= BACKGROUND_IMPORT_FROM


def _enqueue_import(db: Session, *, token_id: int, entity: Entity, uploader: User, meta: UploadMetadata):
    """All parts are stored: hand the import to a background job and answer 202 with where to poll."""
    from app.jobs import enqueue_job  # app.jobs imports the routers' modules lazily, and they import this one
    from app.jobs.models import BackgroundJob

    reply = {"import_batch_id": None, "entity_id": entity.id, "idempotent_replay": False, "ledgers": 0,
             "vouchers": 0, "parts_received": meta.part_count, "part_count": meta.part_count,
             "message": f"All {meta.part_count} parts received; importing."}
    pending = db.scalar(select(BackgroundJob).where(
        BackgroundJob.entity_id == entity.id,
        BackgroundJob.kind == "tally_sync",
        BackgroundJob.status.in_(("queued", "running")),
        BackgroundJob.params_json["upload_id"].as_string() == meta.upload_id,
    ))
    if pending is not None:  # the last part sent again while its import runs: poll the same job
        return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content={
            **reply, "job_id": pending.id, "status": pending.status, "status_url": f"/connector/jobs/{pending.id}"})
    logger.info("connector upload queued token_id=%s parts=%s", token_id, meta.part_count)
    return enqueue_job(db, kind="tally_sync", user=uploader, entity=entity,
                       params={"meta": meta.model_dump(mode="json"), "token_id": token_id,
                               "upload_id": meta.upload_id},
                       status_path="/connector/jobs", reply=reply)


def run_background_import(db: Session, entity: Entity, uploader: User, params: dict) -> dict:
    """The job: the same import the last part's request runs for older connectors."""
    meta = UploadMetadata.model_validate(params["meta"])
    previous_binding = (entity.tally_company_guid, entity.tally_company_name)
    bind_needed = entity.tally_company_guid != meta.company_guid and plan_binding(
        db, entity.organization_id, entity, meta.company_guid, rebind=False)
    return _import(db, token_id=params["token_id"], entity=entity, uploader=uploader, meta=meta, xml=b"",
                   bind_needed=bind_needed, previous_binding=previous_binding)
