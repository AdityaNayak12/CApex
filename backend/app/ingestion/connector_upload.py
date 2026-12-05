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
from collections import deque
from datetime import date
from typing import Any, Deque, Dict, Literal, Optional

from fastapi import HTTPException, UploadFile, status
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import settings
from app.audit.activity import require_auditor
from app.audit.immutability import LOCKED_ENGAGEMENT_MESSAGE
from app.db.models import ConnectorToken, Entity, ImportBatch, User
from app.ingestion.limits import (
    MAX_UPLOAD_BYTES,
    UploadTooLargeError,
    read_upload_limited,
)
from app.ingestion.tally_http import validate_parsed_tally
from app.ingestion.tally_parser import parse_tally_xml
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
    report_type: Literal["ledger_vouchers"]
    period_start: date
    period_end: date
    connector_version: str = Field(min_length=1, max_length=32)
    idempotency_key: str

    @field_validator("company_guid", "company_name", "connector_version")
    @classmethod
    def _stripped(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("idempotency_key")
    @classmethod
    def _hex(cls, value: str) -> str:
        if not _HEX64.match(value):
            raise ValueError("must be 64 lowercase hex characters")
        return value

    @model_validator(mode="after")
    def _period_order(self) -> "UploadMetadata":
        if self.period_start > self.period_end:
            raise ValueError("period_start must be on or before period_end")
        return self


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
    parsed = parse_tally_xml(
        xml,
        fallback_entity_name=meta.company_name,
        fallback_period_start=meta.period_start,
        fallback_period_end=meta.period_end,
        require_status=True,
        balance_sign="tally",
        # Tally ignores the requested dates for voucher collections and can send vouchers from outside the period.
        keep_period=(meta.period_start, meta.period_end),
    )
    validate_parsed_tally(
        parsed,
        company_name=meta.company_name,
        period_start=meta.period_start,
        period_end=meta.period_end,
    )
    return parsed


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


def _replay_response(batch: ImportBatch, entity: Entity, parsed: dict) -> dict:
    return {
        "import_batch_id": batch.id,
        "entity_id": entity.id,
        "idempotent_replay": True,
        "ledgers": len(parsed["ledgers"]),
        "vouchers": len(parsed["vouchers"]),
        "vouchers_outside_period": parsed["vouchers_outside_period"],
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

    # 6. parse + validate (same path as the server-side pull)
    try:
        parsed = parse_and_validate_upload(xml, meta)
    except Exception as exc:  # noqa: BLE001 - every parser failure is a client data problem
        logger.warning("Connector upload rejected: %s", error_origin(exc))
        raise error(
            422, "invalid_tally_data", _safe_tally_error(exc)
        ) from None

    # 7. replay pre-check; a SUPERSEDED or FAILED duplicate is re-activated or retried by the ingest below
    existing = _existing_import_batch(db, entity.id, xml)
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
            contents=xml,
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
                "idempotency_key": meta.idempotency_key,
                "report_type": meta.report_type,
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
