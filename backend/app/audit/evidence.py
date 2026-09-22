"""Engagement-scoped evidence storage and review workflow."""

from __future__ import annotations

import hashlib
import mimetypes
import os
import re
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import UploadFile
from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Integer, JSON, String, UniqueConstraint, event, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.audit.planning import Engagement
from app.db.base import Base
from app.ingestion.limits import UploadTooLargeError, read_upload_limited


DEFAULT_MAX_EVIDENCE_BYTES = 32 * 1024 * 1024
MAX_EVIDENCE_BYTES = DEFAULT_MAX_EVIDENCE_BYTES
REQUEST_STATES = ("requested", "uploaded", "under_review", "accepted", "rejected", "resubmitted")
REQUEST_TRANSITIONS: dict[str, set[str]] = {
    "requested": {"uploaded"},
    "uploaded": {"under_review", "rejected"},
    "under_review": {"accepted", "rejected"},
    "rejected": {"resubmitted"},
    "resubmitted": {"under_review"},
    "accepted": set(),
}
ALLOWED_MEDIA_TYPES = frozenset(
    {
        "application/pdf",
        "image/bmp",
        "image/gif",
        "image/jpeg",
        "image/png",
        "image/svg+xml",
        "image/tiff",
        "image/webp",
        "text/csv",
        "application/csv",
        "application/vnd.ms-excel",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/xml",
        "text/xml",
    }
)
EvidenceTargetType = Literal["engagement", "evidence_request", "audit_task", "exception", "journal_entry"]
EVIDENCE_TARGET_TYPES = ("engagement", "evidence_request", "audit_task", "exception", "journal_entry")
SUPPORTED_LINK_TYPES = frozenset(EVIDENCE_TARGET_TYPES)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def evidence_storage_root() -> Path:
    return Path(os.getenv("EVIDENCE_STORAGE_ROOT", ".evidence-storage")).expanduser().resolve()


def evidence_size_limit() -> int:
    raw = os.getenv("EVIDENCE_MAX_UPLOAD_BYTES") or os.getenv("EVIDENCE_MAX_BYTES")
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    return MAX_EVIDENCE_BYTES


def _safe_filename(filename: str | None) -> str:
    name = Path(str(filename or "upload").replace("\\", "/")).name
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip(" .")
    return (name or "upload")[:512]


def _storage_path(storage_key: str) -> Path:
    root = evidence_storage_root()
    path = (root / storage_key).resolve()
    if path != root and root not in path.parents:
        raise ValueError("Invalid evidence storage key")
    return path


def _media_type(upload: UploadFile, filename: str) -> str:
    content_type = (upload.content_type or mimetypes.guess_type(filename)[0] or "").lower().split(";", 1)[0].strip()
    if content_type not in ALLOWED_MEDIA_TYPES:
        raise ValueError("Unsupported evidence media type")
    return content_type


def validate_evidence_bytes(data: bytes, media_type: str, *, filename: str = "") -> None:
    """Reject active content while retaining legacy text/PDF fixtures.

    PDF and spreadsheet uploads require their expected signatures. SVG/XML are
    never served inline and active documents are rejected.
    """
    if media_type in {"image/svg+xml", "application/xml", "text/xml"}:
        lowered = data[:256 * 1024].lower()
        if b"<!doctype" in lowered or b"<!entity" in lowered or b"<script" in lowered or b"javascript:" in lowered:
            raise ValueError("Active SVG/XML evidence is not permitted")
    if media_type == "application/pdf" and not data.lstrip().startswith(b"%PDF-"):
        raise ValueError("PDF evidence has an invalid file signature")
    if media_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" and not data.startswith(b"PK"):
            raise ValueError("XLSX evidence has an invalid file signature")


def cleanup_evidence_version(version: "EvidenceVersion | None") -> None:
    """Best-effort removal for a materialized version that was not committed."""
    if version is None:
        return


def gc_evidence_storage(db: Any, *, dry_run: bool = False) -> list[str]:
    """Remove unreferenced generated objects below the evidence root."""
    referenced = {str(row[0]) for row in db.query(EvidenceVersion.storage_key).all()}
    root = evidence_storage_root()
    removed: list[str] = []
    if not root.exists():
        return removed
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        key = str(path.relative_to(root))
        if key in referenced:
            continue
        removed.append(key)
        if not dry_run:
            try:
                path.unlink()
            except OSError:
                pass
    return removed
    try:
        path = _storage_path(version.storage_key)
        if path.is_file():
            path.unlink()
    except (OSError, ValueError):
        return


class EvidenceFolder(Base):
    __tablename__ = "evidence_folders"
    __table_args__ = (UniqueConstraint("engagement_id", "parent_id", "name", name="uq_evidence_folder_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("evidence_folders.id", ondelete="CASCADE"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow, server_default=func.now())

    engagement: Mapped[Engagement] = relationship("Engagement")
    parent: Mapped["EvidenceFolder | None"] = relationship("EvidenceFolder", remote_side=[id], back_populates="children")
    children: Mapped[list["EvidenceFolder"]] = relationship("EvidenceFolder", back_populates="parent", cascade="all, delete-orphan")
    files: Mapped[list["EvidenceFile"]] = relationship("EvidenceFile", back_populates="folder")

    @property
    def parent_folder_id(self) -> int | None:
        return self.parent_id


class EvidenceFile(Base):
    __tablename__ = "evidence_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    folder_id: Mapped[int | None] = mapped_column(ForeignKey("evidence_folders.id", ondelete="SET NULL"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    tags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow, server_default=func.now())
    # Intentionally an integer pointer rather than a second FK: the versions
    # table already points back to this file, so a FK here creates a DDL cycle.
    latest_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    engagement: Mapped[Engagement] = relationship("Engagement")
    folder: Mapped[EvidenceFolder | None] = relationship("EvidenceFolder", back_populates="files")
    versions: Mapped[list["EvidenceVersion"]] = relationship(
        "EvidenceVersion", back_populates="file", foreign_keys="EvidenceVersion.evidence_file_id", cascade="all, delete-orphan"
    )


class EvidenceVersion(Base):
    __tablename__ = "evidence_versions"
    __table_args__ = (UniqueConstraint("evidence_file_id", "version_number", name="uq_evidence_version_number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    evidence_file_id: Mapped[int | None] = mapped_column(ForeignKey("evidence_files.id", ondelete="CASCADE"), nullable=True, index=True)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    media_type: Mapped[str] = mapped_column(String(150), nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    uploader_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow, server_default=func.now())

    file: Mapped[EvidenceFile | None] = relationship("EvidenceFile", back_populates="versions", foreign_keys=[evidence_file_id])

    @property
    def storage_path(self) -> str:
        """Internal convenience only; routers never serialize this value."""
        return str(_storage_path(self.storage_key))


class EvidenceRequest(Base):
    __tablename__ = "evidence_requests"
    __table_args__ = (CheckConstraint("status IN ('requested', 'uploaded', 'under_review', 'accepted', 'rejected', 'resubmitted')", name="ck_evidence_request_status"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    folder_id: Mapped[int | None] = mapped_column(ForeignKey("evidence_folders.id", ondelete="SET NULL"), nullable=True, index=True)
    evidence_file_id: Mapped[int | None] = mapped_column(ForeignKey("evidence_files.id", ondelete="SET NULL"), nullable=True, index=True)
    rejected_version_id: Mapped[int | None] = mapped_column(ForeignKey("evidence_versions.id", ondelete="SET NULL"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="requested", server_default="requested", index=True)
    requested_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    assigned_to_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    rejection_note: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow, server_default=func.now())

    engagement: Mapped[Engagement] = relationship("Engagement")
    evidence_file: Mapped[EvidenceFile | None] = relationship("EvidenceFile")


class EvidenceComment(Base):
    __tablename__ = "evidence_comments"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    evidence_file_id: Mapped[int | None] = mapped_column(ForeignKey("evidence_files.id", ondelete="CASCADE"), nullable=True, index=True)
    evidence_request_id: Mapped[int | None] = mapped_column(ForeignKey("evidence_requests.id", ondelete="CASCADE"), nullable=True, index=True)
    author_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    body: Mapped[str] = mapped_column(String(4000), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow, server_default=func.now())


class EvidenceLink(Base):
    __tablename__ = "evidence_links"
    __table_args__ = (
        UniqueConstraint("evidence_file_id", "target_type", "target_id", name="uq_evidence_link_target"),
        CheckConstraint("target_type IN ('engagement', 'evidence_request', 'audit_task', 'exception', 'journal_entry')", name="ck_evidence_link_target_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    evidence_file_id: Mapped[int] = mapped_column(ForeignKey("evidence_files.id", ondelete="CASCADE"), nullable=False, index=True)
    target_type: Mapped[EvidenceTargetType] = mapped_column(String(50), nullable=False)
    target_id: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow, server_default=func.now())


@event.listens_for(EvidenceVersion, "before_update")
def _prevent_evidence_version_update(mapper, connection, target) -> None:
    raise ValueError("EvidenceVersion rows are immutable")


def transition_request(
    request: EvidenceRequest,
    target_status: str,
    *,
    newer_version_attached: bool | None = None,
) -> EvidenceRequest:
    if target_status not in REQUEST_STATES:
        raise ValueError("Unknown evidence request status")
    if target_status not in REQUEST_TRANSITIONS.get(request.status, set()):
        raise ValueError("Invalid evidence request transition")
    if target_status in {"uploaded", "under_review", "accepted"} and not getattr(request, "evidence_file_id", None):
        raise ValueError("Evidence file is required before this transition")
    if target_status == "under_review" and getattr(request, "rejected_version_id", None):
        if newer_version_attached is not True:
            raise ValueError("A newer evidence version is required after rejection")
    request.status = target_status
    request.updated_at = _utcnow()
    return request


async def store_evidence_version(
    upload: UploadFile,
    *,
    organization_id: int,
    engagement_id: int,
    uploader_id: int,
    evidence_file_id: int | None = None,
    validate_magic: bool = False,
) -> EvidenceVersion:
    """Materialize one immutable evidence version using a generated key."""
    filename = _safe_filename(upload.filename)
    media_type = _media_type(upload, filename)
    try:
        data = await read_upload_limited(upload, evidence_size_limit())
    except UploadTooLargeError:
        raise
    if validate_magic:
        validate_evidence_bytes(data, media_type, filename=filename)
    storage_key = uuid.uuid4().hex
    path = _storage_path(storage_key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return EvidenceVersion(
        organization_id=organization_id,
        engagement_id=engagement_id,
        evidence_file_id=evidence_file_id,
        version_number=1,
        storage_key=storage_key,
        content_sha256=hashlib.sha256(data).hexdigest(),
        original_filename=filename,
        media_type=media_type,
        byte_size=len(data),
        uploader_id=uploader_id,
    )


__all__ = [
    "ALLOWED_MEDIA_TYPES",
    "EvidenceComment",
    "EvidenceFile",
    "EvidenceFolder",
    "EvidenceLink",
    "EvidenceRequest",
    "EvidenceVersion",
    "EvidenceTargetType",
    "MAX_EVIDENCE_BYTES",
    "REQUEST_STATES",
    "REQUEST_TRANSITIONS",
    "evidence_storage_root",
    "validate_evidence_bytes",
    "cleanup_evidence_version",
    "gc_evidence_storage",
    "store_evidence_version",
    "transition_request",
]
