"""Engagement-scoped evidence storage and review workflow."""

from __future__ import annotations

import hashlib
import html
import io
import logging
import mimetypes
import re
import time
import zipfile
import uuid
from xml.etree import ElementTree
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import UploadFile
from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Integer, JSON, String, UniqueConstraint, event, func, or_, select
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.audit.planning import Engagement
from app.db.base import Base
from app.db.models import User
from app.ingestion.limits import UploadTooLargeError, read_upload_limited
from app.clock import utcnow
from app.settings import EVIDENCE_MAX_BYTES_DEFAULT, evidence_storage_root
from app.settings import evidence_max_upload_bytes as evidence_size_limit


logger = logging.getLogger(__name__)

MAX_EVIDENCE_BYTES = EVIDENCE_MAX_BYTES_DEFAULT
REQUEST_STATES = ("requested", "uploaded", "under_review", "accepted", "rejected", "resubmitted", "not_applicable")
REQUEST_TRANSITIONS: dict[str, set[str]] = {
    "requested": {"uploaded", "not_applicable"},
    # Not to be received: the firm decided the client need not send it; reopening asks for it again.
    "not_applicable": {"requested"},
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


XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_BINARY_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"II*\x00", "image/tiff"),
    (b"MM\x00*", "image/tiff"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "application/vnd.ms-excel"),
)
# Which sniffed types satisfy each declared type. A type absent here must match exactly.
_COMPATIBLE = {
    "application/xml": {"application/xml", "image/svg+xml"},
    "text/xml": {"application/xml", "image/svg+xml"},
    "application/csv": {"text/csv"},
    # Chrome, Edge and Firefox on Windows with Excel installed declare a .csv as ms-excel, and "XLS" downloads from
    # banks are often HTML, SpreadsheetML XML or tab-separated text rather than an OLE workbook.
    "application/vnd.ms-excel": {"application/vnd.ms-excel", "text/csv", "application/xml"},
}
_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")

# Handlers in SVG/HTML, by the part after "on". Matching known names keeps ordinary attributes such as online="1" valid.
_EVENT_NAMES = frozenset(
    "abort activate animationend animationiteration animationstart begin beforeunload blur change click contextmenu copy cut "
    "dblclick drag dragend dragenter dragleave dragover dragstart drop end error focus focusin focusout hashchange input "
    "invalid keydown keypress keyup load message mousedown mouseenter mouseleave mousemove mouseout mouseover mouseup "
    "mousewheel pagehide pageshow paste pointerdown pointerenter pointerleave pointermove pointerout pointerover pointerup "
    "popstate readystatechange repeat reset resize scroll select show storage submit toggle touchcancel touchend touchmove "
    "touchstart transitionend unload wheel zoom".split()
)
_ACTIVE_TAGS = frozenset({"script", "iframe", "embed", "object", "applet", "foreignobject", "handler", "listener"})
_ANIMATION_TAGS = frozenset({"set", "animate", "animatetransform", "animatemotion"})
_URL_ATTRIBUTES = frozenset({"href", "src", "to", "from", "by", "values", "action", "formaction", "data", "poster", "background"})
_SCRIPT_URL = re.compile(r"(?:javascript|vbscript):")
_SAFE_DATA_URL = re.compile(r"data:image/(?:png|jpe?g|gif|webp)[;,]")
_LOOSE_EVENT_ATTRIBUTE = re.compile(r"<[^<>]*[\s\"'/]on(?:" + "|".join(sorted(_EVENT_NAMES)) + r")\s*=")
_LOOSE_ACTIVE_TAG = re.compile(r"<\s*(?:script|iframe|embed|object|applet|foreignobject)\b")
_LOOSE_URL_ATTRIBUTE = re.compile(r"""\b(?:href|src|action|formaction|data|poster|background|to|from|by|values)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""")
_XLSX_WORKBOOK_PART_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
_PACKAGE_PART_LIMIT = 8 * 1024 * 1024  # the two XML parts read below are small; a huge one is not a workbook


def _as_utf8(data: bytes) -> bytes:
    """Excel's "Unicode Text" export is UTF-16 with a BOM; look at it as text like any other CSV or XML."""
    if data[:2] in _UTF16_BOMS:
        try:
            return data.decode("utf-16").encode("utf-8")
        except UnicodeError:
            return data
    return data


def _is_xlsx_package(archive: zipfile.ZipFile) -> bool:
    """A real workbook: well-formed content types declaring the workbook part, a well-formed workbook.xml, no macro project."""
    names = set(archive.namelist())
    if not {"[Content_Types].xml", "xl/workbook.xml"} <= names or "xl/vbaProject.bin" in names:
        return False
    parts = {}
    try:
        for name in ("[Content_Types].xml", "xl/workbook.xml"):
            if archive.getinfo(name).file_size > _PACKAGE_PART_LIMIT:
                return False
            raw = archive.read(name)
            if b"<!entity" in raw.lower():
                return False
            parts[name] = ElementTree.fromstring(raw)
    except Exception:  # noqa: BLE001 - malformed XML, bad CRC, corrupt or encrypted entries: all mean "not a workbook"
        return False
    local = lambda element: str(element.tag).rsplit("}", 1)[-1]  # noqa: E731
    if local(parts["xl/workbook.xml"]) != "workbook":
        return False
    return any(
        local(element) == "Override" and element.get("PartName") == "/xl/workbook.xml" and element.get("ContentType") == _XLSX_WORKBOOK_PART_TYPE
        for element in parts["[Content_Types].xml"].iter()
    )


def sniff_media_type(data: bytes) -> str | None:
    """What the bytes actually are, from their signature; None when nothing recognisable."""
    data = _as_utf8(data)
    head = data[:16]
    for signature, media_type in _BINARY_SIGNATURES:
        if head.startswith(signature):
            return media_type
    if head[:2] == b"BM" and len(data) >= 26 and data[6:10] == b"\x00\x00\x00\x00":  # reserved BMP fields; plain text starting "BM" is not an image
        return "image/bmp"
    if head[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.lstrip()[:5] == b"%PDF-":
        return "application/pdf"
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                return XLSX_MEDIA_TYPE if _is_xlsx_package(archive) else None
        except zipfile.BadZipFile:
            return None
    text = data.lstrip(b"\xef\xbb\xbf \t\r\n")
    if text.startswith(b"<"):
        return "image/svg+xml" if b"<svg" in text[:4096].lower() else "application/xml"
    if b"\x00" not in data[:8192]:
        return "text/csv"  # plain text is the only thing left a CSV can be
    return None


def _url_is_active(value: str) -> bool:
    cleaned = re.sub(r"[\s\x00-\x20]+", "", html.unescape(value)).lower()  # "jav&#x61;script:", "java\tscript:"
    return bool(_SCRIPT_URL.match(cleaned)) or (cleaned.startswith("data:") and not _SAFE_DATA_URL.match(cleaned))


def _has_active_markup(data: bytes) -> bool:
    """Whether SVG, XML or HTML-like content could run script if someone opened it in a browser."""
    lowered = data.lower()
    if b"<!entity" in lowered or re.search(rb"<!doctype[^>]*\[", lowered):  # entity expansion and internal DTD subsets
        return True
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError:
        # Not well-formed (HTML exports usually are not): fall back to looking at the text itself.
        text = html.unescape(lowered.decode("utf-8", "ignore"))
        return bool(
            _SCRIPT_URL.search(re.sub(r"\s+", "", text))
            or _LOOSE_ACTIVE_TAG.search(text)
            or _LOOSE_EVENT_ATTRIBUTE.search(text)
            or any(_url_is_active(next(group for group in match.groups() if group is not None)) for match in _LOOSE_URL_ATTRIBUTE.finditer(text))
        )
    for element in root.iter():
        tag = str(element.tag).rsplit("}", 1)[-1].lower()
        if tag in _ACTIVE_TAGS:
            return True
        attributes = {str(name).rsplit("}", 1)[-1].lower(): str(value) for name, value in element.attrib.items()}
        if tag in _ANIMATION_TAGS:  # <set attributeName="onmouseover" to="..."/> assigns a handler
            target = attributes.get("attributename", "").strip().lower()
            if target.startswith("on") or target == "href":
                return True
        for name, value in attributes.items():
            if name.startswith("on") and name[2:] in _EVENT_NAMES:
                return True
            if name in _URL_ATTRIBUTES and _url_is_active(value):
                return True
    return False


def validate_evidence_bytes(data: bytes, media_type: str, *, filename: str = "") -> None:
    """Reject files whose content is not what they claim to be, and SVG/XML that could run script.

    The declared type comes from the client, so it is checked against the bytes: an executable sent as image/png,
    or a zip that is not a workbook, is refused. Downloads are attachments, so the markup check is defence in depth.
    """
    sniffed = sniff_media_type(data)
    if sniffed not in _COMPATIBLE.get(media_type, {media_type}):
        raise ValueError("The file content does not match its declared type (invalid file signature)")
    if sniffed in {"image/svg+xml", "application/xml"} and _has_active_markup(_as_utf8(data)):
        raise ValueError("Active SVG/XML evidence is not permitted")


def cleanup_evidence_version(version: "EvidenceVersion | None") -> None:
    """Best-effort removal for a materialized version that was not committed."""
    if version is None:
        return
    try:
        path = _storage_path(version.storage_key)
        if path.is_file():
            path.unlink()
    except (OSError, ValueError):
        return


_STORAGE_KEY = re.compile(r"[0-9a-f]{32}")  # uuid4().hex, as generated by store_evidence_version
GC_MIN_AGE_SECONDS = 24 * 3600


GC_MAX_REMOVED_FRACTION = 0.5


def gc_evidence_storage(
    db: Any, *, dry_run: bool = False, min_age_seconds: float = GC_MIN_AGE_SECONDS, max_fraction: float | None = GC_MAX_REMOVED_FRACTION,
) -> list[str]:
    """Remove stored files that no evidence version points to; returns the keys removed (or, for a dry run, that would be).

    A file is written before its row is committed, so a recent one may belong to an upload in flight: only files
    older than `min_age_seconds` are touched. Only files named like a generated storage key directly under the root
    are considered, so anything else sharing the directory is left alone.

    Orphans are rare. If more than `max_fraction` of the stored files look orphaned, the likelier cause is the wrong
    database (a recreated volume, a backup restored from before the uploads, two databases sharing one directory),
    so nothing is deleted. `max_fraction=None` overrides that.
    """
    referenced = {str(row[0]) for row in db.query(EvidenceVersion.storage_key).all()}
    root = evidence_storage_root()
    if not root.is_dir():
        return []
    cutoff = time.time() - min_age_seconds
    stored = [path for path in sorted(root.iterdir()) if path.is_file() and _STORAGE_KEY.fullmatch(path.name)]
    orphans = []
    for path in stored:
        try:
            if path.name not in referenced and path.stat().st_mtime <= cutoff:
                orphans.append(path)
        except OSError:
            continue
    if not dry_run and max_fraction is not None and len(orphans) > max_fraction * len(stored):
        logger.warning(
            "Skipping evidence cleanup: %d of %d stored files look orphaned, which points at the wrong database or a restore. "
            "Check DATABASE_URL, then run python -m app.audit.evidence_gc --force if they really are orphans.",
            len(orphans), len(stored),
        )
        return []
    removed = []
    for path in orphans:
        try:
            if not dry_run:
                path.unlink()
        except OSError:
            continue
        removed.append(path.name)
    return removed


def collect_orphaned_evidence() -> list[str]:
    """Run the cleanup in its own session; never raises, so it is safe on a startup thread."""
    from app.db.session import SessionLocal

    try:
        with SessionLocal() as db:
            removed = gc_evidence_storage(db)
        if removed:
            logger.info("Removed %d orphaned evidence file(s)", len(removed))
        return removed
    except Exception:
        logger.exception("Evidence storage cleanup failed")
        return []


class EvidenceFolder(Base):
    __tablename__ = "evidence_folders"
    __table_args__ = (UniqueConstraint("engagement_id", "parent_id", "name", name="uq_evidence_folder_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("evidence_folders.id", ondelete="CASCADE"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())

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
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())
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
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())

    file: Mapped[EvidenceFile | None] = relationship("EvidenceFile", back_populates="versions", foreign_keys=[evidence_file_id])

    @property
    def storage_path(self) -> str:
        """Internal convenience only; routers never serialize this value."""
        return str(_storage_path(self.storage_key))


class EvidenceRequest(Base):
    __tablename__ = "evidence_requests"
    __table_args__ = (
        CheckConstraint("status IN ('requested', 'uploaded', 'under_review', 'accepted', 'rejected', 'resubmitted', 'not_applicable')", name="ck_evidence_request_status"),
        UniqueConstraint("engagement_id", "finding_fingerprint", name="uq_evidence_request_finding"),
        UniqueConstraint("engagement_id", "checklist_key", name="uq_evidence_request_checklist"),
    )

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
    # Set when the request was raised from a finding; the fingerprint survives scrutiny re-runs, the finding row does not.
    finding_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Set when the client document checklist raised it ("std:<code>" or "ledger:<kind>:<ledger>"); re-runs skip known keys.
    checklist_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    na_reason: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    # None while a generated request is a draft the client cannot see; "Send to client" stamps it.
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())

    engagement: Mapped[Engagement] = relationship("Engagement")
    evidence_file: Mapped[EvidenceFile | None] = relationship("EvidenceFile")

    @property
    def source(self) -> str:
        """Where the request came from: Standard or Ledger (the checklist), Finding, or Other (raised by hand)."""
        key = self.checklist_key or ""
        if key.startswith("std:"):
            return "Standard"
        if key.startswith("ledger:"):
            return "Ledger"
        return "Finding" if self.finding_fingerprint else "Other"


class EvidenceComment(Base):
    __tablename__ = "evidence_comments"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    evidence_file_id: Mapped[int | None] = mapped_column(ForeignKey("evidence_files.id", ondelete="CASCADE"), nullable=True, index=True)
    evidence_request_id: Mapped[int | None] = mapped_column(ForeignKey("evidence_requests.id", ondelete="CASCADE"), nullable=True, index=True)
    author_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    body: Mapped[str] = mapped_column(String(4000), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())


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
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())


@event.listens_for(EvidenceVersion, "before_update")
def _prevent_evidence_version_update(mapper, connection, target) -> None:
    raise ValueError("EvidenceVersion rows are immutable")


def client_can_see_file():
    """SQL condition on EvidenceFile: what a client login may see of an engagement's files. That is whatever a client
    login uploaded, and the file on any request sent to the client. Everything else is the firm's own."""
    sent = select(EvidenceRequest.evidence_file_id).where(EvidenceRequest.published_at.is_not(None), EvidenceRequest.evidence_file_id.is_not(None))
    return or_(EvidenceFile.created_by_user_id.in_(select(User.id).where(User.role == "client")), EvidenceFile.id.in_(sent))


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
    request.updated_at = utcnow()
    return request


def store_evidence_version(
    upload: UploadFile,
    *,
    organization_id: int,
    engagement_id: int,
    uploader_id: int,
    evidence_file_id: int | None = None,
    validate_magic: bool = True,
) -> EvidenceVersion:
    """Materialize one immutable evidence version using a generated key."""
    filename = _safe_filename(upload.filename)
    media_type = _media_type(upload, filename)
    try:
        data = read_upload_limited(upload, evidence_size_limit())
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
