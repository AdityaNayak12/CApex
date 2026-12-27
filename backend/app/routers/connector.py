import logging
from datetime import datetime
from typing import Optional

import requests
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app import settings
from app.audit.activity import require_auditor
from app.auth.connector_auth import get_connector_token, mint_token, require_token_manager
from app.auth.security import get_current_user
from app.db.models import ConnectorToken, Entity, Organization, User
from app.db.session import StreamAfterDb, get_db
from app.ingestion import connector_upload
from app.jobs.models import BackgroundJob
from app.clock import utcnow

MIN_CONNECTOR_VERSION = "0.1.0"
# GitHub Release the Windows build workflow publishes TallyConnector.exe to.
CONNECTOR_RELEASE_TAG = "tally-connector"
CONNECTOR_EXE = "TallyConnector.exe"
DOWNLOAD_NOT_SET_UP = "The Tally Connector download is not set up on this server yet. Ask your administrator."
DOWNLOAD_UNREACHABLE = "Could not fetch the Tally Connector right now. Try again in a minute."

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/connector", tags=["connector"])


class TokenCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class TokenCreateResponse(BaseModel):
    id: int
    name: str
    token: str
    token_prefix: str
    created_at: datetime


class TokenListItem(BaseModel):
    id: int
    name: str
    token_prefix: str
    created_at: datetime
    last_used_at: Optional[datetime]
    revoked_at: Optional[datetime]
    created_by_email: Optional[str]


@router.post("/tokens", response_model=TokenCreateResponse, status_code=status.HTTP_201_CREATED)
def create_token(
    payload: TokenCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_token_manager(current_user)
    plaintext, prefix, token_hash = mint_token()
    row = ConnectorToken(
        organization_id=current_user.organization_id,
        created_by_user_id=current_user.id,
        name=payload.name,
        token_prefix=prefix,
        token_hash=token_hash,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return TokenCreateResponse(
        id=row.id, name=row.name, token=plaintext, token_prefix=row.token_prefix, created_at=row.created_at
    )


@router.get("/tokens", response_model=list[TokenListItem])
def list_tokens(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_token_manager(current_user)
    rows = (
        db.query(ConnectorToken, User.email)
        .outerjoin(User, User.id == ConnectorToken.created_by_user_id)
        .filter(ConnectorToken.organization_id == current_user.organization_id)
        .order_by(ConnectorToken.created_at.desc(), ConnectorToken.id.desc())
        .all()
    )
    return [
        TokenListItem(
            id=token.id,
            name=token.name,
            token_prefix=token.token_prefix,
            created_at=token.created_at,
            last_used_at=token.last_used_at,
            revoked_at=token.revoked_at,
            created_by_email=email,
        )
        for token, email in rows
    ]


@router.delete("/tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_token(
    token_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_token_manager(current_user)
    row = (
        db.query(ConnectorToken)
        .filter(ConnectorToken.id == token_id, ConnectorToken.organization_id == current_user.organization_id)
        .first()
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Connector token not found.")
    if row.revoked_at is None:
        row.revoked_at = utcnow()
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- token-authenticated endpoints used by the desktop connector ---


class WhoamiResponse(BaseModel):
    organization_id: int
    organization_name: str
    token_name: str
    token_prefix: str
    scopes: str
    min_connector_version: str


class ConnectorEntity(BaseModel):
    id: int
    name: str
    tally_company_guid: Optional[str] = None
    tally_company_name: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class BindCompanyRequest(BaseModel):
    company_guid: str = Field(min_length=1, max_length=64)
    company_name: str = Field(min_length=1, max_length=255)


class UploadResponse(BaseModel):
    import_batch_id: Optional[int] = None  # None while a multi-part set still waits for parts
    entity_id: int
    idempotent_replay: bool
    ledgers: int
    vouchers: int
    vouchers_outside_period: int = 0
    parts_received: Optional[int] = None
    part_count: Optional[int] = None
    message: str


@router.get("/whoami", response_model=WhoamiResponse)
def whoami(
    token: ConnectorToken = Depends(get_connector_token),
    db: Session = Depends(get_db),
):
    organization = db.get(Organization, token.organization_id)
    return WhoamiResponse(
        organization_id=token.organization_id,
        organization_name=organization.name if organization is not None else "",
        token_name=token.name,
        token_prefix=token.token_prefix,
        scopes=token.scopes,
        min_connector_version=MIN_CONNECTOR_VERSION,
    )


@router.get("/entities", response_model=list[ConnectorEntity])
def list_entities(
    token: ConnectorToken = Depends(get_connector_token),
    db: Session = Depends(get_db),
):
    connector_upload.resolve_uploader(db, token)
    return (
        db.query(Entity)
        .filter(Entity.organization_id == token.organization_id)
        .order_by(Entity.name, Entity.id)
        .all()
    )


@router.post("/entities/{entity_id}/bind-company", response_model=ConnectorEntity)
def bind_company(
    entity_id: int,
    payload: BindCompanyRequest,
    rebind: bool = Query(False),
    token: ConnectorToken = Depends(get_connector_token),
    db: Session = Depends(get_db),
):
    connector_upload.resolve_uploader(db, token)
    guid = payload.company_guid.strip()
    name = payload.company_name.strip()
    if not guid or not name:
        raise connector_upload.error(
            422, "invalid_metadata", "company_guid and company_name must not be blank."
        )
    entity = connector_upload.get_org_entity(db, token.organization_id, entity_id)
    changed = connector_upload.plan_binding(db, token.organization_id, entity, guid, rebind=rebind)
    if changed or entity.tally_company_name != name:
        connector_upload.apply_binding(db, entity, guid, name)
        db.commit()
        db.refresh(entity)
    return entity


@router.post("/uploads", response_model=UploadResponse)
def upload_export(
    file: Optional[UploadFile] = File(None),
    metadata: str = Form(""),
    token: ConnectorToken = Depends(get_connector_token),
    db: Session = Depends(get_db),
):
    return connector_upload.process_upload(db, token=token, file=file, metadata_raw=metadata)


@router.get("/jobs/{job_id}")
def get_import_job(
    job_id: str,
    token: ConnectorToken = Depends(get_connector_token),
    db: Session = Depends(get_db),
):
    """A sync set's import, as the connector polls it: the upload reply once it succeeds, the refusal if it fails."""
    job = db.get(BackgroundJob, job_id)
    if job is None or job.kind != "tally_sync" or job.organization_id != token.organization_id \
            or job.params_json.get("token_id") != token.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import not found.")
    return {
        "job_id": job.id,
        "status": job.status,
        "result": job.result_json,
        "error": {"status_code": job.error_status, "detail": job.error_detail} if job.status == "failed" else None,
    }


@router.get("/download")
def download_connector(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Stream TallyConnector.exe from the private repo's release, so staff never need GitHub access."""
    require_auditor(current_user)
    token = settings.connector_github_token()
    if not token:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=DOWNLOAD_NOT_SET_UP)
    api = f"https://api.github.com/repos/{settings.connector_release_repo()}"
    headers = {"Authorization": f"Bearer {token}", "X-GitHub-Api-Version": "2022-11-28"}
    try:
        release = requests.get(f"{api}/releases/tags/{CONNECTOR_RELEASE_TAG}", headers=headers, timeout=10)
        if not release.ok:
            logger.warning("connector release lookup failed: HTTP %s", release.status_code)
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=DOWNLOAD_NOT_SET_UP)
        asset = next((a for a in release.json().get("assets", []) if a.get("name") == CONNECTOR_EXE), None)
        if asset is None:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=DOWNLOAD_NOT_SET_UP)
        # requests drops the Authorization header when GitHub redirects to its storage host.
        upstream = requests.get(
            f"{api}/releases/assets/{asset['id']}",
            headers={**headers, "Accept": "application/octet-stream"},
            stream=True,
            timeout=30,
        )
    except requests.RequestException as exc:
        logger.warning("connector download failed: %s", type(exc).__name__)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=DOWNLOAD_UNREACHABLE)
    if not upstream.ok:
        logger.warning("connector asset fetch failed: HTTP %s", upstream.status_code)
        upstream.close()
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=DOWNLOAD_UNREACHABLE)

    def body():
        try:
            yield from upstream.iter_content(chunk_size=64 * 1024)
        finally:
            upstream.close()

    response_headers = {"Content-Disposition": f'attachment; filename="{CONNECTOR_EXE}"'}
    if upstream.headers.get("Content-Length"):
        response_headers["Content-Length"] = upstream.headers["Content-Length"]
    db.close()
    return StreamAfterDb(body(), media_type="application/octet-stream", headers=response_headers)
