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
from app.main import app
from app.rules.engine import check_normal_balance
from conftest import TestingSessionLocal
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
    response = client.post("/auth/register", json={
        "organization_name": f"Spec Firm {uuid.uuid4().hex}",
        "email": f"{uuid.uuid4().hex}@example.com",
        "password": PASSWORD,
    })
    assert response.status_code == 201, response.text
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
