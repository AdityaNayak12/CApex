from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import settings
from app.audit.activity import append_activity, require_role, get_engagement
from app.audit.immutability import require_mutable_engagement
from app.audit.lineage import journal_entry_scoped, scoped_to_engagement
from app.audit.evidence import (
    EvidenceTargetType,
    SUPPORTED_LINK_TYPES,
    EvidenceComment,
    EvidenceFile,
    EvidenceFolder,
    EvidenceLink,
    EvidenceRequest,
    EvidenceVersion,
    UploadTooLargeError,
    _storage_path,
    cleanup_evidence_version,
    client_can_see_file,
    store_evidence_version,
    transition_request,
)
from app.audit.checklist import STANDARD, pool_item, to_xlsx as checklist_xlsx
from app.auth.rate_limit import limit_heavy
from app.auth.security import get_current_user
from app.audit.planning import AuditTask, Engagement, EngagementMember
from app.clock import utcnow
from app.db.models import AuditException, Entity, JournalEntry, User
from app.db.session import FileAfterDb, get_db
from app.errors import public_detail
from app.routers.engagements import PersonResponse


router = APIRouter(tags=["evidence"])


def _trim_required(value: str, label: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError(f"{label} is required")
    return value


def _trim_optional(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


class FolderInput(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    parent_id: int | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return _trim_required(value, "Folder name")


class RequestInput(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    description: str | None = None
    folder_id: int | None = None
    assigned_to_user_id: int | None = None
    due_date: date | None = None
    # A draft waits on the documents required list until someone requests it; by default the client sees it at once.
    draft: bool = False
    # Adds a standard item from the shared pool under its checklist key, so a later scrutiny run never asks twice.
    pool_code: str | None = Field(None, max_length=64)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        return _trim_required(value, "Request title")

    @field_validator("description")
    @classmethod
    def normalize_description(cls, value: str | None) -> str | None:
        return _trim_optional(value)


class RequestTransitionInput(BaseModel):
    status: str
    note: str | None = None

    @field_validator("note")
    @classmethod
    def normalize_note(cls, value: str | None) -> str | None:
        return _trim_optional(value)


class RequestUpdate(BaseModel):
    assigned_to_user_id: int | None = None
    due_date: date | None = None
    description: str | None = None
    folder_id: int | None = None

    @field_validator("description")
    @classmethod
    def normalize_description(cls, value: str | None) -> str | None:
        return _trim_optional(value)


class CommentInput(BaseModel):
    body: str = Field(min_length=1, max_length=4000)
    evidence_request_id: int | None = None

    @field_validator("body")
    @classmethod
    def validate_body(cls, value: str) -> str:
        return _trim_required(value, "Comment body")


class LinkInput(BaseModel):
    target_type: EvidenceTargetType
    target_id: int


class EvidenceVersionResponse(BaseModel):
    id: int
    evidence_file_id: int | None
    version_number: int
    content_sha256: str
    original_filename: str
    media_type: str
    byte_size: int
    uploader_id: int | None
    created_at: Any
    download_url: str

    model_config = ConfigDict(from_attributes=True)


class EvidenceFileResponse(BaseModel):
    id: int
    engagement_id: int
    folder_id: int | None
    name: str
    description: str | None
    tags: list[str]
    created_by_user_id: int | None
    created_at: Any
    download_url: str | None = None
    versions: list[EvidenceVersionResponse]


class EvidenceRequestResponse(BaseModel):
    id: int
    engagement_id: int
    folder_id: int | None
    evidence_file_id: int | None
    rejected_version_id: int | None
    title: str
    description: str | None
    status: str
    requested_by_user_id: int | None
    assigned_to_user_id: int | None
    due_date: date | None
    rejection_note: str | None
    finding_fingerprint: str | None = None
    checklist_key: str | None = None
    na_reason: str | None = None
    published_at: Any = None
    source: str
    created_at: Any
    updated_at: Any

    model_config = ConfigDict(from_attributes=True)


class SendRequestsInput(BaseModel):
    # None sends every draft still to be received.
    request_ids: list[int] | None = None
    # How the firm told the client, for the activity log; the app itself sends nothing.
    channel: Literal["email", "whatsapp"] | None = None


class PoolItemResponse(BaseModel):
    code: str
    title: str
    description: str
    on_list: bool


class EvidenceFolderResponse(BaseModel):
    id: int
    engagement_id: int
    parent_id: int | None
    name: str
    created_by_user_id: int | None
    created_at: Any

    model_config = ConfigDict(from_attributes=True)


class EvidenceCommentResponse(BaseModel):
    id: int
    evidence_file_id: int | None
    evidence_request_id: int | None
    author_id: int | None
    body: str
    created_at: Any

    model_config = ConfigDict(from_attributes=True)


class EvidenceLinkResponse(BaseModel):
    id: int
    evidence_file_id: int
    target_type: str
    target_id: int
    created_by_user_id: int | None
    created_at: Any

    model_config = ConfigDict(from_attributes=True)


class EvidenceRoomResponse(BaseModel):
    folders: list[EvidenceFolderResponse]
    files: list[EvidenceFileResponse]
    requests: list[EvidenceRequestResponse]
    comments: list[EvidenceCommentResponse]
    links: list[EvidenceLinkResponse]
    people: list[PersonResponse]  # names for the user ids above; see _people for what a client login gets


def _engagement(db: Session, engagement_id: int, user: User) -> Engagement:
    # No auditor check: client users upload evidence.
    return get_engagement(db, engagement_id, user, auditors_only=False)


def _folder(db: Session, engagement: Engagement, folder_id: int | None) -> EvidenceFolder | None:
    if folder_id is None:
        return None
    row = db.scalar(select(EvidenceFolder).where(EvidenceFolder.id == folder_id, EvidenceFolder.engagement_id == engagement.id, EvidenceFolder.organization_id == engagement.organization_id))
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence folder not found")
    return row


def _visible_files(engagement: Engagement, user: User):
    """The engagement's files this user may see: client users never see the firm's internal files."""
    query = select(EvidenceFile).where(EvidenceFile.engagement_id == engagement.id, EvidenceFile.organization_id == engagement.organization_id)
    if user.role == "client":
        query = query.where(client_can_see_file())
    return query.order_by(EvidenceFile.id)


def _file(db: Session, engagement: Engagement, file_id: int, user: User) -> EvidenceFile:
    row = db.scalar(_visible_files(engagement, user).where(EvidenceFile.id == file_id))
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence file not found")
    return row


def _request(db: Session, engagement: Engagement, request_id: int, user: User) -> EvidenceRequest:
    row = db.scalar(select(EvidenceRequest).where(EvidenceRequest.id == request_id, EvidenceRequest.engagement_id == engagement.id, EvidenceRequest.organization_id == engagement.organization_id))
    if row is None or (user.role == "client" and row.published_at is None):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence request not found")
    return row


def _visible_requests(engagement: Engagement, user: User):
    """The engagement's requests this user may see: client users never see drafts the firm has not sent."""
    query = select(EvidenceRequest).where(EvidenceRequest.engagement_id == engagement.id)
    if user.role == "client":
        query = query.where(EvidenceRequest.published_at.is_not(None))
    return query.order_by(EvidenceRequest.id)


def _people(db: Session, engagement: Engagement, user: User) -> list[User]:
    """Names for the room's user ids: the firm's staff and the client logins on this engagement. A client login gets only
    the client logins, never the staff; the page calls anyone it cannot name for a client the audit team."""
    members = select(EngagementMember.user_id).where(EngagementMember.engagement_id == engagement.id)
    room_clients = and_(User.role == "client", User.id.in_(members))
    shown = room_clients if user.role == "client" else or_(User.role != "client", room_clients)
    return db.scalars(select(User).where(User.organization_id == engagement.organization_id, shown).order_by(User.email)).all()


def _activity(db: Session, engagement: Engagement, user: User, action: str, object_type: str, object_id: int, metadata: dict[str, Any] | None = None) -> None:
    append_activity(
        db,
        actor_id=user.id,
        organization_id=user.organization_id,
        entity_id=engagement.entity_id,
        engagement_id=engagement.id,
        action=action,
        object_type=object_type,
        object_id=object_id,
        metadata=metadata,
    )


def _check_quota(db: Session, engagement: Engagement, incoming: int, *, existing_file: EvidenceFile | None = None) -> None:
    # A file quota prevents one version from consuming the entire tenant; an
    # organization quota bounds aggregate retained immutable versions.
    max_file = settings.evidence_max_file_bytes()
    max_org = settings.evidence_max_org_bytes()
    if incoming > max_file:
        raise UploadTooLargeError("Evidence file exceeds the maximum per-file quota")
    used = db.scalar(select(func.coalesce(func.sum(EvidenceVersion.byte_size), 0)).where(EvidenceVersion.organization_id == engagement.organization_id)) or 0
    if int(used) + incoming > max_org:
        raise UploadTooLargeError("Evidence organization quota exceeded")


def _version_response(version: EvidenceVersion, engagement_id: int) -> dict[str, Any]:
    return {
        "id": version.id,
        "evidence_file_id": version.evidence_file_id,
        "version_number": version.version_number,
        "content_sha256": version.content_sha256,
        "original_filename": version.original_filename,
        "media_type": version.media_type,
        "byte_size": version.byte_size,
        "uploader_id": version.uploader_id,
        "created_at": version.created_at,
        "download_url": f"/engagements/{engagement_id}/evidence/versions/{version.id}/download",
    }


def _file_response(db: Session, file: EvidenceFile) -> dict[str, Any]:
    versions = db.scalars(select(EvidenceVersion).where(EvidenceVersion.evidence_file_id == file.id).order_by(EvidenceVersion.version_number)).all()
    return {
        "id": file.id,
        "engagement_id": file.engagement_id,
        "folder_id": file.folder_id,
        "name": file.name,
        "description": file.description,
        "tags": file.tags or [],
        "created_by_user_id": file.created_by_user_id,
        "created_at": file.created_at,
        "download_url": f"/engagements/{file.engagement_id}/evidence/files/{file.id}/download" if versions else None,
        "versions": [_version_response(item, file.engagement_id) for item in versions],
    }


def _request_response(row: EvidenceRequest) -> EvidenceRequest:
    return row


def _latest_version(db: Session, file_id: int | None) -> EvidenceVersion | None:
    if file_id is None:
        return None
    return db.scalar(
        select(EvidenceVersion)
        .where(EvidenceVersion.evidence_file_id == file_id)
        .order_by(EvidenceVersion.version_number.desc())
        .limit(1)
    )


def _newer_version_attached(db: Session, request: EvidenceRequest) -> bool:
    latest = _latest_version(db, request.evidence_file_id)
    if latest is None:
        return False
    if request.rejected_version_id is None:
        return True
    rejected = db.get(EvidenceVersion, request.rejected_version_id)
    return (
        rejected is not None
        and rejected.evidence_file_id == latest.evidence_file_id
        and latest.version_number > rejected.version_number
    )


@router.get("/engagements/{engagement_id}/evidence", response_model=EvidenceRoomResponse)
def get_evidence_room(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    folders = db.scalars(select(EvidenceFolder).where(EvidenceFolder.engagement_id == engagement.id).order_by(EvidenceFolder.id)).all()
    files = db.scalars(_visible_files(engagement, current_user)).all()
    requests = db.scalars(_visible_requests(engagement, current_user)).all()
    comments = db.scalars(select(EvidenceComment).where(EvidenceComment.engagement_id == engagement.id).order_by(EvidenceComment.id)).all()
    links = db.scalars(select(EvidenceLink).where(EvidenceLink.engagement_id == engagement.id).order_by(EvidenceLink.id)).all()
    if current_user.role == "client":
        shown, shown_files = {row.id for row in requests}, {row.id for row in files}
        comments = [c for c in comments if (c.evidence_request_id is None or c.evidence_request_id in shown) and (c.evidence_file_id is None or c.evidence_file_id in shown_files)]
        links = []  # they tie files to the firm's findings, tasks and entries
    return {"folders": folders, "files": [_file_response(db, file) for file in files], "requests": requests, "comments": comments, "links": links, "people": _people(db, engagement, current_user)}


@router.get("/engagements/{engagement_id}/evidence/folders", response_model=list[EvidenceFolderResponse])
def list_folders(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    return db.scalars(select(EvidenceFolder).where(EvidenceFolder.engagement_id == engagement.id).order_by(EvidenceFolder.id)).all()


@router.get("/engagements/{engagement_id}/evidence/files", response_model=list[EvidenceFileResponse])
def list_files(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    files = db.scalars(_visible_files(engagement, current_user)).all()
    return [_file_response(db, row) for row in files]


@router.post("/engagements/{engagement_id}/evidence/folders", response_model=EvidenceFolderResponse, status_code=status.HTTP_201_CREATED)
def create_folder(engagement_id: int, payload: FolderInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, "admin", "partner", "manager", "preparer")
    _folder(db, engagement, payload.parent_id)
    row = EvidenceFolder(organization_id=engagement.organization_id, engagement_id=engagement.id, parent_id=payload.parent_id, name=payload.name.strip(), created_by_user_id=current_user.id)
    db.add(row)
    db.flush()
    _activity(db, engagement, current_user, "evidence.folder_created", "evidence_folder", row.id, {"name": row.name})
    db.commit()
    db.refresh(row)
    return row


@router.delete("/engagements/{engagement_id}/evidence/folders/{folder_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_folder(engagement_id: int, folder_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, "admin", "partner", "manager", "preparer")
    folder = _folder(db, engagement, folder_id)
    # Subfolders go with it; files and requests are never deleted, they move to Root.
    parents = {row.id: row.parent_id for row in db.scalars(select(EvidenceFolder).where(EvidenceFolder.engagement_id == engagement.id))}
    doomed = {folder.id}
    grew = True
    while grew:
        grew = False
        for fid, pid in parents.items():
            if pid in doomed and fid not in doomed:
                doomed.add(fid)
                grew = True
    db.execute(update(EvidenceFile).where(EvidenceFile.folder_id.in_(doomed)).values(folder_id=None))
    db.execute(update(EvidenceRequest).where(EvidenceRequest.folder_id.in_(doomed)).values(folder_id=None))
    db.expire_all()
    name = folder.name
    db.delete(db.get(EvidenceFolder, folder_id))
    _activity(db, engagement, current_user, "evidence.folder_deleted", "evidence_folder", folder_id, {"name": name, "subfolders": len(doomed) - 1})
    db.commit()


def _upload_file(
    *,
    db: Session,
    engagement: Engagement,
    current_user: User,
    upload: UploadFile,
    folder_id: int | None = None,
    tags: str | None = None,
    description: str | None = None,
    existing_file: EvidenceFile | None = None,
) -> EvidenceFile:
    folder = _folder(db, engagement, folder_id)
    version = None
    try:
        version = store_evidence_version(upload, organization_id=engagement.organization_id, engagement_id=engagement.id, uploader_id=current_user.id, validate_magic=True)
        _check_quota(db, engagement, version.byte_size, existing_file=existing_file)
    except Exception:
        cleanup_evidence_version(version)
        raise
    normalized_tags = sorted({tag.strip()[:80] for tag in (tags or "").split(",") if tag.strip()})
    normalized_description = _trim_optional(description)
    if existing_file is None:
        row = EvidenceFile(organization_id=engagement.organization_id, engagement_id=engagement.id, folder_id=folder.id if folder else None, name=version.original_filename, description=normalized_description, tags=normalized_tags, created_by_user_id=current_user.id)
        db.add(row)
        db.flush()
        version.evidence_file_id = row.id
        version.version_number = 1
    else:
        row = existing_file
        if folder is not None:
            row.folder_id = folder.id
        if tags is not None:
            row.tags = normalized_tags
        if description is not None:
            row.description = normalized_description
        latest_number = db.scalar(select(EvidenceVersion.version_number).where(EvidenceVersion.evidence_file_id == row.id).order_by(EvidenceVersion.version_number.desc()).limit(1)) or 0
        version.evidence_file_id = row.id
        version.version_number = latest_number + 1
    db.add(version)
    db.flush()
    row.latest_version_id = version.id
    _activity(db, engagement, current_user, "evidence.version_uploaded", "evidence_file", row.id, {"version": version.version_number, "byte_size": version.byte_size, "media_type": version.media_type, "content_sha256": version.content_sha256})
    return row


@router.post("/engagements/{engagement_id}/evidence/files", response_model=EvidenceFileResponse, status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_heavy)])
def upload_file(
    engagement_id: int,
    file: UploadFile = File(...),
    folder_id: int | None = Form(None),
    tags: str | None = Form(None),
    description: str | None = Form(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    engagement = _engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, "admin", "partner", "manager", "preparer", "client")
    try:
        row = _upload_file(db=db, engagement=engagement, current_user=current_user, upload=file, folder_id=folder_id, tags=tags, description=description)
        db.commit()
    except UploadTooLargeError as error:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=public_detail(error))
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=public_detail(error))
    db.refresh(row)
    return _file_response(db, row)


@router.get("/engagements/{engagement_id}/evidence/files/{file_id}", response_model=EvidenceFileResponse)
def get_file(engagement_id: int, file_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    return _file_response(db, _file(db, engagement, file_id, current_user))


@router.post("/engagements/{engagement_id}/evidence/files/{file_id}/versions", response_model=EvidenceFileResponse, status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_heavy)])
def upload_version(
    engagement_id: int,
    file_id: int,
    file: UploadFile = File(...),
    tags: str | None = Form(None),
    description: str | None = Form(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    engagement = _engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, "admin", "partner", "manager", "preparer", "client")
    row = _file(db, engagement, file_id, current_user)
    # Once review starts, evidence is part of the audit record: what the auditor reviewed must stay what downloads.
    if db.scalar(select(EvidenceRequest.id).where(EvidenceRequest.evidence_file_id == row.id, EvidenceRequest.status.in_(("under_review", "accepted"))).limit(1)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This file is under review or accepted, so it cannot be replaced. Upload the new document as a separate file.")
    try:
        _upload_file(db=db, engagement=engagement, current_user=current_user, upload=file, existing_file=row, tags=tags, description=description)
        db.commit()
    except UploadTooLargeError as error:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=public_detail(error))
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=public_detail(error))
    db.refresh(row)
    return _file_response(db, row)


def _send_version(db: Session, version: EvidenceVersion) -> FileAfterDb:
    path = _storage_path(version.storage_key)
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence content not found")
    # FileResponse writes Content-Disposition itself, RFC 5987-encoding names that are not plain ASCII.
    response = FileAfterDb(path, media_type=version.media_type, filename=version.original_filename, headers={"X-Content-Type-Options": "nosniff"})
    db.close()
    return response


@router.get("/engagements/{engagement_id}/evidence/files/{file_id}/download")
def download_file(engagement_id: int, file_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    row = _file(db, engagement, file_id, current_user)
    version = db.scalar(select(EvidenceVersion).where(EvidenceVersion.evidence_file_id == row.id).order_by(EvidenceVersion.version_number.desc()))
    if version is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence version not found")
    return _send_version(db, version)


@router.get("/engagements/{engagement_id}/evidence/versions/{version_id}/download")
def download_version(engagement_id: int, version_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    version = db.scalar(select(EvidenceVersion).where(EvidenceVersion.id == version_id, EvidenceVersion.engagement_id == engagement.id, EvidenceVersion.organization_id == engagement.organization_id))
    if version is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence version not found")
    if current_user.role == "client":
        _file(db, engagement, version.evidence_file_id, current_user)
    return _send_version(db, version)


@router.get("/engagements/{engagement_id}/evidence/requests", response_model=list[EvidenceRequestResponse])
def list_requests(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    return db.scalars(_visible_requests(engagement, current_user)).all()


@router.get("/engagements/{engagement_id}/evidence/requests/{request_id}", response_model=EvidenceRequestResponse)
def get_request(engagement_id: int, request_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    return _request(db, engagement, request_id, current_user)


@router.post("/engagements/{engagement_id}/evidence/requests", response_model=EvidenceRequestResponse, status_code=status.HTTP_201_CREATED)
def create_request(engagement_id: int, payload: RequestInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, "admin", "partner", "manager", "preparer")
    _folder(db, engagement, payload.folder_id)
    if payload.assigned_to_user_id is not None:
        assigned = db.scalar(select(User).where(User.id == payload.assigned_to_user_id, User.organization_id == engagement.organization_id))
        if assigned is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assigned user not found")
    title, description, key = payload.title.strip(), payload.description, None
    if payload.pool_code is not None:
        item = pool_item(payload.pool_code)
        if item is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not a document in the standard list")
        title, description, key = item.title, item.description, item.key
        existing = db.scalar(select(EvidenceRequest).where(EvidenceRequest.engagement_id == engagement.id, EvidenceRequest.checklist_key == key))
        if existing is not None:
            if existing.status != "not_applicable":
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This document is already on the list")
            # Removed earlier: bring the same request back rather than raise a second one.
            existing.status, existing.na_reason = "requested", None
            _activity(db, engagement, current_user, "evidence.request_restored", "evidence_request", existing.id, {"title": existing.title})
            db.commit()
            db.refresh(existing)
            return existing
    row = EvidenceRequest(organization_id=engagement.organization_id, engagement_id=engagement.id, title=title, description=description, folder_id=payload.folder_id, requested_by_user_id=current_user.id, assigned_to_user_id=payload.assigned_to_user_id, due_date=payload.due_date, checklist_key=key, published_at=None if payload.draft else utcnow())
    db.add(row)
    db.flush()
    _activity(db, engagement, current_user, "evidence.request_created", "evidence_request", row.id, {"title": row.title})
    db.commit()
    db.refresh(row)
    return row


@router.post("/engagements/{engagement_id}/evidence/requests/send", response_model=list[EvidenceRequestResponse])
def send_requests(engagement_id: int, payload: SendRequestsInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Send draft requests to the client: they appear in the client's evidence room, with one notification for the batch."""
    engagement = _engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, "admin", "partner", "manager", "preparer")
    # Not-to-be-received drafts stay with the firm; there is nothing for the client to do on them.
    query = select(EvidenceRequest).where(EvidenceRequest.engagement_id == engagement.id, EvidenceRequest.published_at.is_(None), EvidenceRequest.status != "not_applicable")
    if payload.request_ids is not None:
        query = query.where(EvidenceRequest.id.in_(payload.request_ids))
    rows = db.scalars(query.order_by(EvidenceRequest.id)).all()
    if not rows:
        return []
    now = utcnow()
    for row in rows:
        row.published_at = now
    _activity(db, engagement, current_user, "evidence.requests_sent", "engagement", engagement.id, {"count": len(rows), "request_ids": [row.id for row in rows], "channel": payload.channel})
    db.commit()
    return rows


@router.get("/engagements/{engagement_id}/evidence/pool", response_model=list[PoolItemResponse])
def document_pool(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """The standard documents "Add document" offers, including those the checklist left out for this entity."""
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, "admin", "partner", "manager", "preparer")
    listed = set(db.scalars(select(EvidenceRequest.checklist_key).where(
        EvidenceRequest.engagement_id == engagement.id, EvidenceRequest.checklist_key.like("std:%"), EvidenceRequest.status != "not_applicable")))
    items = [pool_item(standard.code) for standard in STANDARD]
    return [PoolItemResponse(code=item.key.removeprefix("std:"), title=item.title, description=item.description, on_list=item.key in listed) for item in items]


@router.get("/engagements/{engagement_id}/evidence/checklist.xlsx")
def export_checklist(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Every document request as a spreadsheet, for clients who answer by email rather than in the evidence room."""
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, "admin", "partner", "manager", "preparer")
    rows = db.scalars(_visible_requests(engagement, current_user)).all()
    order = {"Standard": 0, "Ledger": 1, "Finding": 2, "Other": 3}
    rows = sorted(rows, key=lambda row: (order[row.source], row.id))
    entity = db.get(Entity, engagement.entity_id)
    period = f"{engagement.period_start:%d %b %Y} to {engagement.period_end:%d %b %Y}" if engagement.period_start and engagement.period_end else "not set"
    content = checklist_xlsx(rows, entity_name=entity.name if entity else "Client", period=period)
    return Response(content=content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="documents-engagement-{engagement.id}.xlsx"'})


@router.patch("/engagements/{engagement_id}/evidence/requests/{request_id}", response_model=EvidenceRequestResponse)
def update_request(engagement_id: int, request_id: int, payload: RequestUpdate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, "admin", "partner", "manager", "preparer")
    row = _request(db, engagement, request_id, current_user)
    _folder(db, engagement, payload.folder_id)
    if payload.assigned_to_user_id is not None:
        assigned = db.scalar(select(User).where(User.id == payload.assigned_to_user_id, User.organization_id == engagement.organization_id))
        if assigned is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assigned user not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(row, key, value)
    # The UI files a request under its attached file's folder, so the file moves with it.
    if "folder_id" in payload.model_fields_set and row.evidence_file_id:
        _file(db, engagement, row.evidence_file_id, current_user).folder_id = payload.folder_id
    _activity(db, engagement, current_user, "evidence.request_updated", "evidence_request", row.id, {"fields": sorted(payload.model_dump(exclude_unset=True))})
    db.commit()
    db.refresh(row)
    return row


@router.delete("/engagements/{engagement_id}/evidence/requests/{request_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_request(engagement_id: int, request_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, "admin", "partner", "manager", "preparer")
    row = _request(db, engagement, request_id, current_user)
    if row.evidence_file_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This request has an uploaded file. Remove the file first, or keep the request as the record.")
    db.execute(delete(EvidenceComment).where(EvidenceComment.evidence_request_id == row.id))
    db.execute(delete(EvidenceLink).where(EvidenceLink.target_type == "evidence_request", EvidenceLink.target_id == row.id))
    title = row.title
    db.delete(row)
    _activity(db, engagement, current_user, "evidence.request_deleted", "evidence_request", request_id, {"title": title})
    db.commit()


@router.post("/engagements/{engagement_id}/evidence/requests/{request_id}/transition", response_model=EvidenceRequestResponse)
def change_request_status(engagement_id: int, request_id: int, payload: RequestTransitionInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    row = _request(db, engagement, request_id, current_user)
    if payload.status in {"uploaded", "resubmitted"}:
        require_role(current_user, "admin", "partner", "manager", "preparer", "client")
    else:
        require_role(current_user, "admin", "partner", "manager", "preparer")
    previous = row.status
    latest_version = _latest_version(db, row.evidence_file_id)
    if payload.status in {"uploaded", "under_review", "accepted"} and latest_version is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An attached evidence version is required before this transition")
    try:
        transition_request(
            row,
            payload.status,
            newer_version_attached=_newer_version_attached(db, row),
        )
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=public_detail(error))
    if payload.status == "not_applicable":
        if not payload.note:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Say why this document is not to be received")
        row.na_reason = payload.note
    elif payload.status == "requested":
        row.na_reason = None
    elif payload.status == "rejected":
        if not payload.note or not payload.note.strip():
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Rejection note is required")
        row.rejection_note = payload.note.strip()
        row.rejected_version_id = latest_version.id if latest_version is not None else None
    elif payload.status in {"uploaded", "resubmitted", "under_review", "accepted"}:
        row.rejection_note = None if payload.status != "under_review" else row.rejection_note
    # A draft's moves are the firm's own housekeeping: the client hears nothing until it is sent.
    action = "evidence.request_transition" if row.published_at is not None else "evidence.draft_transition"
    _activity(db, engagement, current_user, action, "evidence_request", row.id, {"from_status": previous, "to_status": row.status, "note": payload.note})
    db.commit()
    db.refresh(row)
    return row


@router.post("/engagements/{engagement_id}/evidence/requests/{request_id}/upload", response_model=EvidenceFileResponse, status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_heavy)])
def upload_request_evidence(
    engagement_id: int,
    request_id: int,
    file: UploadFile = File(...),
    tags: str | None = Form(None),
    description: str | None = Form(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    engagement = _engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, "admin", "partner", "manager", "preparer", "client")
    request_row = _request(db, engagement, request_id, current_user)
    if request_row.status not in {"requested", "resubmitted", "uploaded"}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Request is not accepting uploads")
    try:
        row = _upload_file(
            db=db,
            engagement=engagement,
            current_user=current_user,
            upload=file,
            folder_id=request_row.folder_id,
            tags=tags,
            description=description,
            existing_file=_file(db, engagement, request_row.evidence_file_id, current_user) if request_row.evidence_file_id else None,
        )
        request_row.evidence_file_id = row.id
        if request_row.status == "requested":
            transition_request(request_row, "uploaded")
        db.commit()
    except UploadTooLargeError as error:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=public_detail(error))
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=public_detail(error))
    db.refresh(row)
    return _file_response(db, row)


@router.delete("/engagements/{engagement_id}/evidence/requests/{request_id}/file", status_code=status.HTTP_204_NO_CONTENT)
def remove_request_evidence(engagement_id: int, request_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, "admin", "partner", "manager", "preparer", "client")
    request_row = _request(db, engagement, request_id, current_user)
    # Once review starts, evidence is part of the audit record and stays; this only undoes a wrong upload.
    if request_row.status != "uploaded" or not request_row.evidence_file_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Only an uploaded file that has not entered review can be removed")
    file_row = _file(db, engagement, request_row.evidence_file_id, current_user)
    stored = [SimpleNamespace(storage_key=v.storage_key) for v in file_row.versions]
    name = file_row.name
    db.execute(delete(EvidenceLink).where(EvidenceLink.evidence_file_id == file_row.id))
    db.execute(delete(EvidenceComment).where(EvidenceComment.evidence_file_id == file_row.id))
    request_row.evidence_file_id = None
    request_row.status = "requested"
    db.flush()
    db.delete(file_row)
    _activity(db, engagement, current_user, "evidence.file_removed", "evidence_request", request_row.id, {"file": name, "versions": len(stored)})
    db.commit()
    for version in stored:
        cleanup_evidence_version(version)


def _target_exists(db: Session, engagement: Engagement, target_type: str, target_id: int) -> bool:
    if target_type == "engagement":
        return target_id == engagement.id
    models = {"evidence_request": EvidenceRequest, "audit_task": AuditTask, "exception": AuditException, "journal_entry": JournalEntry}
    model = models.get(target_type)
    if model is None:
        return False
    row = db.scalar(select(model).where(model.id == target_id))
    if row is None:
        return False
    if target_type == "exception":
        return scoped_to_engagement(db, row, engagement)
    if target_type == "journal_entry":
        return journal_entry_scoped(db, row, engagement)
    return getattr(row, "engagement_id", None) == engagement.id


@router.post("/engagements/{engagement_id}/evidence/files/{file_id}/links", response_model=EvidenceLinkResponse, status_code=status.HTTP_201_CREATED)
def link_evidence(engagement_id: int, file_id: int, payload: LinkInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, "admin", "partner", "manager", "preparer")
    row = _file(db, engagement, file_id, current_user)
    if payload.target_type not in SUPPORTED_LINK_TYPES or not _target_exists(db, engagement, payload.target_type, payload.target_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence link target not found")
    link = EvidenceLink(organization_id=engagement.organization_id, engagement_id=engagement.id, evidence_file_id=row.id, target_type=payload.target_type, target_id=payload.target_id, created_by_user_id=current_user.id)
    db.add(link)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Evidence is already linked to this target") from None
    _activity(db, engagement, current_user, "evidence.link_created", "evidence_link", link.id, {"target_type": link.target_type, "target_id": link.target_id})
    db.commit()
    db.refresh(link)
    return link


@router.post("/engagements/{engagement_id}/evidence/files/{file_id}/comments", response_model=EvidenceCommentResponse, status_code=status.HTTP_201_CREATED)
def comment_on_file(engagement_id: int, file_id: int, payload: CommentInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    _file(db, engagement, file_id, current_user)
    if payload.evidence_request_id is not None:
        request_row = _request(db, engagement, payload.evidence_request_id, current_user)
        if request_row.evidence_file_id != file_id:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Evidence request is not attached to this file")
    comment = EvidenceComment(organization_id=engagement.organization_id, engagement_id=engagement.id, evidence_file_id=file_id, evidence_request_id=payload.evidence_request_id, author_id=current_user.id, body=payload.body.strip())
    db.add(comment)
    db.flush()
    _activity(db, engagement, current_user, "evidence.comment_added", "evidence_file", file_id, {"comment_id": comment.id})
    db.commit()
    db.refresh(comment)
    return comment


@router.post("/engagements/{engagement_id}/evidence/requests/{request_id}/comments", response_model=EvidenceCommentResponse, status_code=status.HTTP_201_CREATED)
def comment_on_request(engagement_id: int, request_id: int, payload: CommentInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    _request(db, engagement, request_id, current_user)
    comment = EvidenceComment(organization_id=engagement.organization_id, engagement_id=engagement.id, evidence_request_id=request_id, author_id=current_user.id, body=payload.body.strip())
    db.add(comment)
    db.flush()
    _activity(db, engagement, current_user, "evidence.comment_added", "evidence_request", request_id, {"comment_id": comment.id})
    db.commit()
    db.refresh(comment)
    return comment


__all__ = ["router"]
