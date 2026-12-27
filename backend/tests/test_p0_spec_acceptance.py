"""Acceptance tests for the P0 spec (C1 entity delete, C2 client scoping, C3 lock overlap, C4 normal balance, H7 409s).

Written from the spec's acceptance criteria, not from the implementation.
"""

import io
import logging
import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.audit.activity import get_engagement
from app.audit.evidence import EvidenceLink, EvidenceVersion
from app.audit.immutability import LOCKED_ENGAGEMENT_MESSAGE
from app.audit.planning import Engagement, EngagementMember
from app.auth.security import create_access_token, hash_password
from app.db.base import Base
from app.db.models import AuditActivity, Entity, FinancialPeriod, ImportBatch, LedgerAccount, Organization, User
from app.db.session import get_db
from app.ingestion import connector_upload
from app.ingestion.pipeline import _ensure_entity_mutable
from app.main import app
from app.rules.engine import check_normal_balance
from conftest import TestingSessionLocal, sign_up
from test_api_integration import _baseline_bytes, _gl_bytes, _strict_fixture_bytes
from test_connector_upload import _setup, _upload

client = TestClient(app)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PASSWORD = "Password123!"
FY25 = (date(2025, 4, 1), date(2026, 3, 31))


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("EVIDENCE_STORAGE_ROOT", str(tmp_path))
    connector_upload.rate_limiter.reset()


# --- helpers (independent of the implementation's own test helpers) ---


def _register():
    response = sign_up(client, {
        "organization_name": f"Spec Firm {uuid.uuid4().hex}",
        "email": f"{uuid.uuid4().hex}@example.com",
        "password": PASSWORD,
    })
    assert response.status_code == 200, response.text
    with TestingSessionLocal() as db:
        org_id = db.scalar(select(User.organization_id).where(User.email == response.json()["email"]))
    return {"Authorization": f"Bearer {response.json()['access_token']}"}, org_id


def _user(org_id: int, role: str):
    with TestingSessionLocal() as db:
        user = User(organization_id=org_id, email=f"{uuid.uuid4().hex}@example.com", hashed_password=hash_password(PASSWORD), role=role)
        db.add(user)
        db.commit()
        user_id = user.id
        token = create_access_token(user_id, org_id)
    return {"Authorization": f"Bearer {token}"}, user_id


def _entity(headers, name="Spec Client") -> int:
    response = client.post("/entities", headers=headers, json={"name": name, "materiality_threshold": "1000.00"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _engagement(headers, entity_id: int, name="FY25", start="2025-04-01", end="2026-03-31") -> int:
    response = client.post("/engagements", headers=headers, json={"entity_id": entity_id, "name": name, "period_start": start, "period_end": end})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _insert_engagement(org_id: int, entity_id: int, *, start=FY25[0], end=FY25[1], status="locked", name=None) -> int:
    with TestingSessionLocal() as db:
        row = Engagement(organization_id=org_id, entity_id=entity_id, name=name or f"Row {uuid.uuid4().hex[:8]}", period_start=start, period_end=end, status=status)
        db.add(row)
        db.commit()
        return row.id


def _add_member(headers, engagement_id: int, user_id: int, role="client"):
    return client.post(f"/engagements/{engagement_id}/planning/members", headers=headers, json={"user_id": user_id, "role": role})


def _evidence(headers, engagement_id: int, body: bytes = b"%PDF-1.7 spec evidence", name="invoice.pdf") -> dict:
    response = client.post(f"/engagements/{engagement_id}/evidence/files", headers=headers, files={"file": (name, body, "application/pdf")})
    assert response.status_code == 201, response.text
    return response.json()


def _sent_evidence(headers, engagement_id: int, body: bytes = b"%PDF-1.7 spec evidence") -> dict:
    """A file on a request sent to the client: one a client login may see."""
    request = client.post(f"/engagements/{engagement_id}/evidence/requests", headers=headers, json={"title": "Invoice"})
    response = client.post(f"/engagements/{engagement_id}/evidence/requests/{request.json()['id']}/upload", headers=headers, files={"file": ("invoice.pdf", body, "application/pdf")})
    assert response.status_code == 201, response.text
    return response.json()


def _storage_keys(engagement_id: int) -> list[str]:
    with TestingSessionLocal() as db:
        return list(db.scalars(select(EvidenceVersion.storage_key).where(EvidenceVersion.engagement_id == engagement_id)))


def _activities(org_id: int, action: str) -> list[AuditActivity]:
    with TestingSessionLocal() as db:
        return list(db.scalars(select(AuditActivity).where(AuditActivity.organization_id == org_id, AuditActivity.action == action)))


def _batches(entity_id: int) -> list[ImportBatch]:
    with TestingSessionLocal() as db:
        return list(db.scalars(select(ImportBatch).where(ImportBatch.entity_id == entity_id).order_by(ImportBatch.id)))


def _tally_upload(headers, entity_id: int, *, contents: bytes | None = None, query: str = ""):
    contents = _strict_fixture_bytes("sample_tally_export.xml") if contents is None else contents
    return client.post(f"/entities/{entity_id}/upload{query}", files={"file": ("sample.xml", contents, "text/xml")}, headers=headers)


def _gl_confirm(headers, entity_id: int, start="2025-04-01", end="2026-03-31"):
    return client.post(
        f"/entities/{entity_id}/upload-xlsx/confirm",
        data={"column_mapping": "{}", "target_period_start": start, "target_period_end": end},
        files={"file": ("gl.xlsx", io.BytesIO(_gl_bytes()), XLSX)},
        headers=headers,
    )


# =============================================================================
# C1 - DELETE /entities/{id}
# =============================================================================


@pytest.mark.parametrize("role", ["manager", "preparer", "client"])
def test_c1_delete_is_403_for_manager_preparer_and_client(role):
    headers, org_id = _register()
    entity_id = _entity(headers)
    other_headers, _ = _user(org_id, role)
    response = client.delete(f"/entities/{entity_id}", headers=other_headers)
    assert response.status_code == 403
    with TestingSessionLocal() as db:
        assert db.get(Entity, entity_id) is not None
    assert _activities(org_id, "entity.deleted") == []


@pytest.mark.parametrize("role", ["admin", "partner"])
def test_c1_delete_is_allowed_for_admin_and_partner(role):
    headers, org_id = _register()
    entity_id = _entity(headers) if role == "admin" else _entity(headers, name="Partner Delete")
    if role == "partner":
        headers, _ = _user(org_id, "partner")
    assert client.delete(f"/entities/{entity_id}", headers=headers).status_code == 204
    with TestingSessionLocal() as db:
        assert db.get(Entity, entity_id) is None


def test_c1_delete_of_unknown_or_other_org_entity_is_404_and_deletes_nothing():
    headers, _ = _register()
    entity_id = _entity(headers)
    other_headers, _ = _register()
    assert client.delete(f"/entities/{entity_id}", headers=other_headers).status_code == 404
    assert client.delete("/entities/999999", headers=headers).status_code == 404
    with TestingSessionLocal() as db:
        assert db.get(Entity, entity_id) is not None


def test_c1_delete_refused_when_any_engagement_is_locked_and_nothing_is_removed(tmp_path):
    headers, org_id = _register()
    entity_id = _entity(headers)
    open_engagement = _engagement(headers, entity_id, name="Open")
    _evidence(headers, open_engagement)
    keys = _storage_keys(open_engagement)
    assert keys and (tmp_path / keys[0]).is_file()
    _insert_engagement(org_id, entity_id, name="Locked FY25", status="locked")

    response = client.delete(f"/entities/{entity_id}", headers=headers)

    assert response.status_code == 409
    assert response.json()["detail"] == LOCKED_ENGAGEMENT_MESSAGE
    with TestingSessionLocal() as db:
        assert db.get(Entity, entity_id) is not None
        assert db.get(Engagement, open_engagement) is not None
    assert (tmp_path / keys[0]).is_file()
    assert _activities(org_id, "entity.deleted") == []


def test_c1_successful_delete_logs_surviving_activity_and_removes_only_this_entitys_files(tmp_path):
    headers, org_id = _register()
    doomed = _entity(headers, name="Doomed Ltd")
    survivor = _entity(headers, name="Survivor Ltd")
    doomed_engagement = _engagement(headers, doomed)
    survivor_engagement = _engagement(headers, survivor)
    _evidence(headers, doomed_engagement, name="doomed.pdf")
    _evidence(headers, survivor_engagement, body=b"%PDF-1.7 keep me", name="keep.pdf")
    doomed_keys = _storage_keys(doomed_engagement)
    survivor_keys = _storage_keys(survivor_engagement)
    assert (tmp_path / doomed_keys[0]).is_file() and (tmp_path / survivor_keys[0]).is_file()

    partner_headers, _ = _user(org_id, "partner")
    assert client.delete(f"/entities/{doomed}", headers=partner_headers).status_code == 204

    with TestingSessionLocal() as db:
        assert db.get(Entity, doomed) is None
        assert db.get(Engagement, doomed_engagement) is None
    activities = _activities(org_id, "entity.deleted")
    assert len(activities) == 1
    assert activities[0].object_type == "entity"
    assert activities[0].object_id == doomed
    assert activities[0].metadata_json == {"entity_id": doomed, "name": "Doomed Ltd"}
    assert not (tmp_path / doomed_keys[0]).exists()
    assert (tmp_path / survivor_keys[0]).is_file()
    # The survivor entity is untouched.
    assert client.get(f"/entities/{survivor}/periods", headers=headers).status_code == 200


def test_c1_delete_of_entity_with_no_engagements_succeeds_and_logs():
    headers, org_id = _register()
    entity_id = _entity(headers, name="Bare")
    assert client.delete(f"/entities/{entity_id}", headers=headers).status_code == 204
    assert [row.object_id for row in _activities(org_id, "entity.deleted")] == [entity_id]


def test_c1_evidence_files_stay_on_disk_when_the_delete_does_not_commit(tmp_path, monkeypatch):
    headers, _ = _register()
    entity_id = _entity(headers)
    engagement_id = _engagement(headers, entity_id)
    _evidence(headers, engagement_id)
    keys = _storage_keys(engagement_id)
    assert (tmp_path / keys[0]).is_file()

    def _commit_fails(self):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(Session, "commit", _commit_fails)
    response = TestClient(app, raise_server_exceptions=False).delete(f"/entities/{entity_id}", headers=headers)
    monkeypatch.undo()

    assert response.status_code == 500
    assert (tmp_path / keys[0]).is_file()


@pytest.mark.parametrize("error", [OSError("device busy"), ValueError("Invalid evidence storage key")])
def test_c1_cleanup_failure_does_not_fail_the_delete(monkeypatch, caplog, error):
    headers, _ = _register()
    entity_id = _entity(headers)
    _evidence(headers, _engagement(headers, entity_id))

    class _Unremovable:
        def unlink(self, missing_ok=False):
            raise error

    monkeypatch.setattr("app.routers.entities._storage_path", lambda key: _Unremovable())
    with caplog.at_level(logging.WARNING):
        response = client.delete(f"/entities/{entity_id}", headers=headers)

    assert response.status_code == 204
    with TestingSessionLocal() as db:
        assert db.get(Entity, entity_id) is None
    assert "Could not remove evidence file" in caplog.text


# =============================================================================
# C2 - client role scoping
# =============================================================================


def test_c2_client_list_and_access_follow_active_membership_only():
    headers, org_id = _register()
    entity_id = _entity(headers)
    member_engagement = _engagement(headers, entity_id, name="Member")
    unlinked_engagement = _engagement(headers, entity_id, name="Unlinked")
    inactive_engagement = _engagement(headers, entity_id, name="Inactive")
    member_file = _sent_evidence(headers, member_engagement)
    unlinked_file = _sent_evidence(headers, unlinked_engagement)
    inactive_file = _sent_evidence(headers, inactive_engagement)
    client_headers, client_id = _user(org_id, "client")
    assert _add_member(headers, member_engagement, client_id).status_code == 201
    assert _add_member(headers, inactive_engagement, client_id).status_code == 201
    with TestingSessionLocal() as db:
        link = db.scalar(select(EngagementMember).where(EngagementMember.engagement_id == inactive_engagement, EngagementMember.user_id == client_id))
        link.is_active = False
        db.commit()

    assert [row["id"] for row in client.get("/engagements", headers=client_headers).json()] == [member_engagement]

    # Active membership: evidence list, download and upload all work.
    assert client.get(f"/engagements/{member_engagement}/evidence", headers=client_headers).status_code == 200
    assert client.get(member_file["download_url"], headers=client_headers).status_code == 200
    # Inactive membership and unlinked engagements are invisible on every evidence route.
    for engagement_id, file_row in ((inactive_engagement, inactive_file), (unlinked_engagement, unlinked_file)):
        assert client.get(f"/engagements/{engagement_id}/evidence", headers=client_headers).status_code == 404
        assert client.get(file_row["download_url"], headers=client_headers).status_code == 404
        upload = client.post(f"/engagements/{engagement_id}/evidence/files", headers=client_headers, files={"file": ("x.pdf", b"%PDF-1.7 x", "application/pdf")})
        assert upload.status_code == 404
    assert client.get(f"/engagements/{inactive_engagement}/evidence/files", headers=client_headers).status_code == 404


@pytest.mark.parametrize(
    "method, path, payload",
    [
        ("get", "/engagements/{e}/evidence", None),
        ("get", "/engagements/{e}/evidence/folders", None),
        ("get", "/engagements/{e}/evidence/files", None),
        ("get", "/engagements/{e}/evidence/files/{f}", None),
        ("get", "/engagements/{e}/evidence/files/{f}/download", None),
        ("get", "/engagements/{e}/evidence/requests", None),
        ("post", "/engagements/{e}/evidence/folders", {"name": "Client folder"}),
        ("post", "/engagements/{e}/evidence/requests", {"title": "Client request"}),
        ("post", "/engagements/{e}/evidence/files/{f}/links", {"target_type": "engagement", "target_id": 0}),
        ("post", "/engagements/{e}/evidence/files/{f}/versions", None),
    ],
)
def test_c2_every_evidence_route_hides_an_engagement_from_an_unlinked_client(method, path, payload):
    headers, org_id = _register()
    engagement_id = _engagement(headers, _entity(headers))
    file_row = _sent_evidence(headers, engagement_id)
    client_headers, _ = _user(org_id, "client")
    url = path.format(e=engagement_id, f=file_row["id"])
    if payload and "target_id" in payload:
        payload = {**payload, "target_id": engagement_id}
    request = getattr(client, method)
    if method == "post" and path.endswith("/versions"):
        response = request(url, headers=client_headers, files={"file": ("v2.pdf", b"%PDF-1.7 v2", "application/pdf")})
    elif payload is None:
        response = request(url, headers=client_headers)
    else:
        response = request(url, headers=client_headers, json=payload)
    assert response.status_code == 404, f"{method} {url}: {response.status_code} {response.text}"


def test_c2_linked_client_can_read_every_evidence_list_and_download():
    headers, org_id = _register()
    engagement_id = _engagement(headers, _entity(headers))
    file_row = _sent_evidence(headers, engagement_id, body=b"%PDF-1.7 readable")
    client_headers, client_id = _user(org_id, "client")
    assert _add_member(headers, engagement_id, client_id).status_code == 201
    for path in ("", "/folders", "/files", "/requests", f"/files/{file_row['id']}"):
        response = client.get(f"/engagements/{engagement_id}/evidence{path}", headers=client_headers)
        assert response.status_code == 200, f"{path}: {response.text}"
    download = client.get(f"/engagements/{engagement_id}/evidence/files/{file_row['id']}/download", headers=client_headers)
    assert download.status_code == 200
    assert download.content == b"%PDF-1.7 readable"


def test_c2_reactivated_membership_restores_listing():
    headers, org_id = _register()
    entity_id = _entity(headers)
    engagement_id = _engagement(headers, entity_id)
    client_headers, client_id = _user(org_id, "client")
    assert _add_member(headers, engagement_id, client_id).status_code == 201
    with TestingSessionLocal() as db:
        db.scalar(select(EngagementMember).where(EngagementMember.engagement_id == engagement_id, EngagementMember.user_id == client_id)).is_active = False
        db.commit()
    assert client.get("/engagements", headers=client_headers).json() == []
    assert _add_member(headers, engagement_id, client_id).status_code == 201
    assert [row["id"] for row in client.get("/engagements", headers=client_headers).json()] == [engagement_id]


def test_c2_client_uploads_and_downloads_only_on_member_engagements():
    headers, org_id = _register()
    entity_id = _entity(headers)
    member_engagement = _engagement(headers, entity_id, name="Mine")
    other_engagement = _engagement(headers, entity_id, name="Not mine")
    staff_file = _evidence(headers, other_engagement, body=b"%PDF-1.7 staff only")
    client_headers, client_id = _user(org_id, "client")
    assert _add_member(headers, member_engagement, client_id).status_code == 201

    body = b"%PDF-1.7 client upload"
    uploaded = client.post(f"/engagements/{member_engagement}/evidence/files", headers=client_headers, files={"file": ("client.pdf", body, "application/pdf")})
    assert uploaded.status_code == 201, uploaded.text
    downloaded = client.get(uploaded.json()["download_url"], headers=client_headers)
    assert downloaded.status_code == 200
    assert downloaded.content == body
    assert client.get(staff_file["download_url"], headers=client_headers).status_code == 404
    refused = client.post(f"/engagements/{other_engagement}/evidence/files", headers=client_headers, files={"file": ("nope.pdf", b"%PDF-1.7 n", "application/pdf")})
    assert refused.status_code == 404


def test_c2_membership_row_pointing_into_another_org_grants_nothing():
    headers_a, org_a = _register()
    headers_b, _ = _register()
    entity_b = _entity(headers_b, name="Other firm client")
    engagement_b = _engagement(headers_b, entity_b)
    file_b = _evidence(headers_b, engagement_b)
    client_headers, client_id = _user(org_a, "client")
    with TestingSessionLocal() as db:
        db.add(EngagementMember(engagement_id=engagement_b, user_id=client_id, role="client"))
        db.commit()

    assert client.get("/engagements", headers=client_headers).json() == []
    assert client.get(f"/engagements/{engagement_b}/evidence", headers=client_headers).status_code == 404
    assert client.get(file_b["download_url"], headers=client_headers).status_code == 404


@pytest.mark.parametrize("role", ["admin", "partner", "manager", "preparer"])
def test_c2_non_client_roles_stay_firm_wide_without_membership(role):
    headers, org_id = _register()
    entity_id = _entity(headers)
    engagement_id = _engagement(headers, entity_id)
    file_row = _evidence(headers, engagement_id)
    staff_headers, _ = _user(org_id, role)
    assert [row["id"] for row in client.get("/engagements", headers=staff_headers).json()] == [engagement_id]
    assert client.get(f"/engagements/{engagement_id}/evidence", headers=staff_headers).status_code == 200
    assert client.get(file_row["download_url"], headers=staff_headers).status_code == 200


def test_c2_get_engagement_helper_refuses_unlinked_and_inactive_clients_with_404():
    with TestingSessionLocal() as db:
        org = Organization(name="Helper Firm")
        db.add(org)
        db.flush()
        entity = Entity(organization_id=org.id, name="Helper", materiality_threshold=Decimal("1"))
        db.add(entity)
        db.flush()
        engagement = Engagement(organization_id=org.id, entity_id=entity.id, name="H", period_start=FY25[0], period_end=FY25[1])
        linked = User(organization_id=org.id, email="linked@firm.com", role="client")
        unlinked = User(organization_id=org.id, email="unlinked@firm.com", role="client")
        db.add_all([engagement, linked, unlinked])
        db.flush()
        db.add(EngagementMember(engagement_id=engagement.id, user_id=linked.id, role="client", is_active=False))
        db.flush()

        for user in (unlinked, linked):
            with pytest.raises(HTTPException) as refused:
                get_engagement(db, engagement.id, user, auditors_only=False)
            assert refused.value.status_code == 404

        member = db.scalar(select(EngagementMember).where(EngagementMember.user_id == linked.id))
        member.is_active = True
        db.flush()
        assert get_engagement(db, engagement.id, linked, auditors_only=False).id == engagement.id
        db.rollback()


# =============================================================================
# C3 - locked engagement overlap guard (shared _ensure_entity_mutable)
# =============================================================================


@pytest.mark.parametrize(
    "locked_period, ingested, blocked",
    [
        # Adjacent periods do not overlap.
        ((date(2025, 4, 1), date(2026, 3, 31)), (date(2024, 4, 1), date(2025, 3, 31)), False),
        ((date(2025, 4, 1), date(2026, 3, 31)), (date(2026, 4, 1), date(2027, 3, 31)), False),
        # One-day overlaps at either boundary block.
        ((date(2025, 4, 1), date(2026, 3, 31)), (date(2024, 4, 1), date(2025, 4, 1)), True),
        ((date(2025, 4, 1), date(2026, 3, 31)), (date(2026, 3, 31), date(2027, 3, 31)), True),
        # Containment in either direction blocks.
        ((date(2025, 4, 1), date(2026, 3, 31)), (date(2025, 6, 1), date(2025, 6, 30)), True),
        ((date(2025, 4, 1), date(2026, 3, 31)), (date(2024, 1, 1), date(2027, 1, 1)), True),
        # Open-ended locked engagement: NULL start or NULL end is unbounded on that side.
        ((None, None), (date(2020, 1, 1), date(2020, 1, 31)), True),
        ((None, date(2025, 6, 30)), (date(2020, 1, 1), date(2020, 1, 31)), True),
        ((None, date(2025, 6, 30)), (date(2025, 7, 1), date(2026, 3, 31)), False),
        ((date(2025, 4, 1), None), (date(2024, 1, 1), date(2025, 3, 31)), False),
        ((date(2025, 4, 1), None), (date(2030, 1, 1), date(2030, 3, 31)), True),
    ],
)
def test_c3_overlap_guard_boundaries(locked_period, ingested, blocked):
    with TestingSessionLocal() as db:
        org = Organization(name="Boundary Firm")
        db.add(org)
        db.flush()
        entity = Entity(organization_id=org.id, name="Boundary", materiality_threshold=Decimal("1"))
        db.add(entity)
        db.flush()
        db.add(Engagement(organization_id=org.id, entity_id=entity.id, name="Locked", period_start=locked_period[0], period_end=locked_period[1], status="locked"))
        db.flush()
        if blocked:
            with pytest.raises(HTTPException) as refused:
                _ensure_entity_mutable(db, entity.id, *ingested)
            assert refused.value.status_code == 409
            assert refused.value.detail == LOCKED_ENGAGEMENT_MESSAGE
        else:
            _ensure_entity_mutable(db, entity.id, *ingested)
        db.rollback()


def test_c3_guard_ignores_non_locked_engagements_and_other_entities():
    with TestingSessionLocal() as db:
        org = Organization(name="Scope Firm")
        db.add(org)
        db.flush()
        entity = Entity(organization_id=org.id, name="Scoped", materiality_threshold=Decimal("1"))
        other = Entity(organization_id=org.id, name="Other", materiality_threshold=Decimal("1"))
        db.add_all([entity, other])
        db.flush()
        db.add_all([
            Engagement(organization_id=org.id, entity_id=entity.id, name="Draft", period_start=FY25[0], period_end=FY25[1], status="draft"),
            Engagement(organization_id=org.id, entity_id=other.id, name="Other locked", period_start=FY25[0], period_end=FY25[1], status="locked"),
        ])
        db.flush()
        _ensure_entity_mutable(db, entity.id, *FY25)
        _ensure_entity_mutable(db, entity.id, None, None)
        db.rollback()


def test_c3_web_upload_with_mismatched_target_is_refused_by_the_file_period_and_batch_is_unchanged():
    headers, org_id = _register()
    entity_id = _entity(headers)
    first = _tally_upload(headers, entity_id)
    assert first.status_code == 200, first.text
    active_id = first.json()["import_batch_id"]
    _insert_engagement(org_id, entity_id)
    periods_before = len(_periods(entity_id))

    response = _tally_upload(headers, entity_id, query="?target_period_start=2027-04-01&target_period_end=2028-03-31")

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == LOCKED_ENGAGEMENT_MESSAGE
    assert [(b.id, b.status) for b in _batches(entity_id)] == [(active_id, "ACTIVE")]
    assert len(_periods(entity_id)) == periods_before


def test_c3_web_upload_whose_target_overlaps_the_lock_is_refused_before_any_write():
    headers, org_id = _register()
    entity_id = _entity(headers)
    _insert_engagement(org_id, entity_id)
    response = _tally_upload(headers, entity_id, query="?clear_only_period=true&target_period_start=2025-06-01&target_period_end=2025-06-30")
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == LOCKED_ENGAGEMENT_MESSAGE
    assert _batches(entity_id) == []
    assert _periods(entity_id) == []


def test_c3_web_upload_with_targets_adjacent_to_a_locked_period_succeeds():
    # Control for the next test: with explicit targets the early check is overlap-based and passes.
    headers, org_id = _register()
    entity_id = _entity(headers)
    _insert_engagement(org_id, entity_id, start=date(2026, 4, 1), end=date(2027, 3, 31))
    response = _tally_upload(headers, entity_id, query="?target_period_start=2025-04-01&target_period_end=2026-03-31")
    assert response.status_code == 200, response.text


def test_c3_web_upload_without_targets_adjacent_to_a_locked_period_succeeds():
    # The file covers FY25 (2025-04-01..2026-03-31); the lock covers only the following year, so no overlap.
    headers, org_id = _register()
    entity_id = _entity(headers)
    _insert_engagement(org_id, entity_id, start=date(2026, 4, 1), end=date(2027, 3, 31))
    response = _tally_upload(headers, entity_id)
    assert response.status_code == 200, response.text


def test_c3_web_upload_without_targets_is_not_blocked_by_an_unrelated_lock_years_away():
    headers, org_id = _register()
    entity_id = _entity(headers)
    _insert_engagement(org_id, entity_id, start=date(2015, 4, 1), end=date(2016, 3, 31))
    response = _tally_upload(headers, entity_id)
    assert response.status_code == 200, response.text


def test_c3_web_upload_is_not_blocked_by_a_draft_engagement_or_another_entitys_lock():
    headers, org_id = _register()
    entity_id = _entity(headers, name="Target")
    other_entity = _entity(headers, name="Locked elsewhere")
    _insert_engagement(org_id, entity_id, status="draft")
    _insert_engagement(org_id, other_entity, status="locked")
    response = _tally_upload(headers, entity_id)
    assert response.status_code == 200, response.text


def test_c3_connector_upload_into_locked_period_is_409_in_connector_shape_with_no_write():
    ctx = _setup()
    _insert_engagement(ctx["org_id"], ctx["entity_id"], start=date(2025, 10, 1), end=date(2025, 12, 31))
    response = _upload(ctx["token"], entity_id=ctx["entity_id"])
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == {"code": "engagement_locked", "message": LOCKED_ENGAGEMENT_MESSAGE}
    with TestingSessionLocal() as db:
        assert db.scalars(select(ImportBatch).where(ImportBatch.entity_id == ctx["entity_id"])).all() == []
        assert db.get(Entity, ctx["entity_id"]).tally_company_guid is None


def test_c3_connector_upload_adjacent_to_locked_period_succeeds():
    ctx = _setup()
    _insert_engagement(ctx["org_id"], ctx["entity_id"], start=date(2026, 4, 1), end=date(2027, 3, 31))
    response = _upload(ctx["token"], entity_id=ctx["entity_id"])
    assert response.status_code == 200, response.text


def test_c3_gl_xlsx_confirm_into_locked_period_is_refused():
    headers, org_id = _register()
    entity_id = _entity(headers)
    _insert_engagement(org_id, entity_id)
    response = _gl_confirm(headers, entity_id)
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == LOCKED_ENGAGEMENT_MESSAGE
    assert _batches(entity_id) == []


def test_c3_baseline_xlsx_into_locked_period_is_refused():
    headers, org_id = _register()
    entity_id = _entity(headers)
    _insert_engagement(org_id, entity_id)
    response = client.post(
        f"/entities/{entity_id}/upload-xlsx/baseline",
        data={"target_period_start": "2025-04-01", "target_period_end": "2026-03-31", "expected_currency": "INR", "expected_balance_date": "2025-03-31"},
        files={"file": ("baseline.xlsx", io.BytesIO(_baseline_bytes()), XLSX)},
        headers=headers,
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == LOCKED_ENGAGEMENT_MESSAGE
    assert _batches(entity_id) == []


@pytest.mark.parametrize("adapter", ["zoho", "sap"])
def test_c3_source_adapter_upload_into_locked_period_is_refused(adapter):
    headers, org_id = _register()
    entity_id = _entity(headers)
    _insert_engagement(org_id, entity_id)
    response = client.post(
        f"/entities/{entity_id}/upload-source",
        headers=headers,
        data={"adapter": adapter, "target_period_start": "2025-04-01", "target_period_end": "2026-03-31"},
        files={"file": ("journal.csv", b"Journal ID,Date,Account Code,Debit,Credit\nJ-1,2025-04-01,1000,100,\nJ-1,2025-04-01,3000,,100\n", "text/csv")},
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == LOCKED_ENGAGEMENT_MESSAGE
    assert _batches(entity_id) == []


def _periods(entity_id: int) -> list[FinancialPeriod]:
    with TestingSessionLocal() as db:
        return list(db.scalars(select(FinancialPeriod).where(FinancialPeriod.entity_id == entity_id)))


# =============================================================================
# C4 - normal balance with null normal_balance
# =============================================================================


def _snapshot(account_id: int, closing: Decimal, entity_id: int = 1):
    return SimpleNamespace(ledger_account_id=account_id, entity_id=entity_id, period_start=FY25[0], closing_balance=closing, opening_balance=Decimal("0"))


def test_c4_null_normal_balance_is_skipped_with_warning_and_other_accounts_are_still_checked(caplog):
    entity = SimpleNamespace(id=1)
    null_account = SimpleNamespace(id=10, name="Suspense", normal_balance=None, group_name=None, group_path=None)
    debit_account = SimpleNamespace(id=11, name="Plant", normal_balance="debit", group_name=None, group_path=None)
    snapshots = [_snapshot(10, Decimal("-500")), _snapshot(11, Decimal("-50"))]

    with caplog.at_level(logging.WARNING, logger="app.rules.engine"):
        exceptions = check_normal_balance(entity, [null_account, debit_account], snapshots, *FY25)

    assert [e.ledger_account_id for e in exceptions] == [11]
    assert exceptions[0].rule_name == "normal_balance_check"
    assert any("10" in record.getMessage() and record.levelno == logging.WARNING for record in caplog.records)


def test_c4_null_normal_balance_without_a_snapshot_is_silent():
    entity = SimpleNamespace(id=1)
    account = SimpleNamespace(id=10, name="No snapshot", normal_balance=None, group_name=None, group_path=None)
    assert check_normal_balance(entity, [account], [], *FY25) == []


def test_c4_empty_string_normal_balance_is_treated_as_missing():
    entity = SimpleNamespace(id=1)
    account = SimpleNamespace(id=10, name="Blank", normal_balance="", group_name=None, group_path=None)
    assert check_normal_balance(entity, [account], [_snapshot(10, Decimal("-5"))], *FY25) == []


def test_c4_four_column_gl_workbook_with_baseline_runs_scrutiny_to_200():
    headers, _ = _register()
    entity_id = _entity(headers)
    gl = _gl_confirm(headers, entity_id)
    assert gl.status_code == 200, gl.text
    baseline = client.post(
        f"/entities/{entity_id}/upload-xlsx/baseline",
        data={"target_period_start": "2025-04-01", "target_period_end": "2026-03-31", "expected_currency": "INR", "expected_balance_date": "2025-03-31"},
        files={"file": ("baseline.xlsx", io.BytesIO(_baseline_bytes()), XLSX)},
        headers=headers,
    )
    assert baseline.status_code == 200, baseline.text
    with TestingSessionLocal() as db:
        # Precondition for the spec case: the minimal GL workbook really leaves normal_balance unset.
        assert db.scalars(select(LedgerAccount).where(LedgerAccount.entity_id == entity_id, LedgerAccount.normal_balance.is_(None))).all()
    run = client.post(f"/entities/{entity_id}/scrutiny-run?period_start=2025-04-01&period_end=2026-03-31", headers=headers)
    assert run.status_code == 200, run.text


# =============================================================================
# H7 - duplicate create and link return 409, not 500
# =============================================================================


@pytest.fixture
def own_db(tmp_path):
    """A database file of its own for the H7 tests.

    conftest binds every session to one shared connection, so the db.rollback() that the 409 handlers
    run also rolls back everything the test committed before. Here each request gets its own session.
    """
    engine = create_engine(f"sqlite:///{tmp_path / 'h7.db'}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_connection, _record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False)

    def _get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _get_db
    yield session_factory
    app.dependency_overrides.pop(get_db, None)
    engine.dispose()


def test_h7_duplicate_engagement_is_409_and_leaves_one_row_and_a_usable_session(own_db):
    headers, _ = _register()
    entity_id = _entity(headers)
    _engagement(headers, entity_id, name="FY25")
    duplicate = client.post("/engagements", headers=headers, json={"entity_id": entity_id, "name": "FY25", "period_start": "2025-04-01", "period_end": "2026-03-31"})
    assert duplicate.status_code == 409, duplicate.text
    listed = client.get("/engagements", headers=headers)
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    with own_db() as db:
        assert db.scalar(select(func.count()).select_from(Engagement).where(Engagement.entity_id == entity_id)) == 1


def test_h7_same_name_with_a_different_period_is_not_a_duplicate(own_db):
    headers, _ = _register()
    entity_id = _entity(headers)
    _engagement(headers, entity_id, name="FY", start="2025-04-01", end="2026-03-31")
    other = client.post("/engagements", headers=headers, json={"entity_id": entity_id, "name": "FY", "period_start": "2026-04-01", "period_end": "2027-03-31"})
    assert other.status_code == 201, other.text


def test_h7_duplicate_evidence_link_is_409_and_keeps_one_link(own_db):
    headers, _ = _register()
    engagement_id = _engagement(headers, _entity(headers))
    file_row = _evidence(headers, engagement_id)
    url = f"/engagements/{engagement_id}/evidence/files/{file_row['id']}/links"
    payload = {"target_type": "engagement", "target_id": engagement_id}
    assert client.post(url, headers=headers, json=payload).status_code == 201
    duplicate = client.post(url, headers=headers, json=payload)
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["detail"] == "Evidence is already linked to this target"
    with own_db() as db:
        assert db.scalar(select(func.count()).select_from(EvidenceLink).where(EvidenceLink.evidence_file_id == file_row["id"])) == 1
    assert client.get(f"/engagements/{engagement_id}/evidence", headers=headers).status_code == 200
