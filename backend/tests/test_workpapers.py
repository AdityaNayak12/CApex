from datetime import date
from decimal import Decimal
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.audit.planning import Engagement
from app.audit.workpapers import (
    WORKPAPER_REGISTRY,
    Workpaper,
    WorkpaperService,
    generate_workpaper,
)
from app.db.base import Base
from app.db.models import Entity, Organization, User
from app.main import app


client = TestClient(app)


@pytest.fixture
def session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    with Session(engine) as db:
        db.connection().exec_driver_sql("PRAGMA foreign_keys=ON")
        yield db


@pytest.fixture
def engagement(session):
    org = Organization(name="Workpaper Firm")
    session.add(org)
    session.flush()
    user = User(organization_id=org.id, email="preparer@workpaper.example", role="preparer")
    entity = Entity(organization_id=org.id, name="Workpaper Client", materiality_threshold=Decimal("1000"))
    session.add_all([user, entity])
    session.flush()
    row = Engagement(
        organization_id=org.id,
        entity_id=entity.id,
        name="FY25 workpaper engagement",
        period_start=date(2025, 4, 1),
        period_end=date(2026, 3, 31),
        created_by_user_id=user.id,
    )
    session.add(row)
    session.flush()
    return row, user


def test_registry_has_exactly_32_typed_generators():
    assert len(WORKPAPER_REGISTRY) == 32
    assert len(set(WORKPAPER_REGISTRY)) == 32
    assert all(spec.required_sources for spec in WORKPAPER_REGISTRY.values())


def test_every_generator_reports_missing_inputs_without_fake_payload(engagement):
    row, _ = engagement
    for workpaper_type in WORKPAPER_REGISTRY:
        result = generate_workpaper(row, workpaper_type)
        assert result.status == "missing_inputs"
        assert result.missing_inputs
        assert not result.source_references


def test_generation_uses_source_fingerprint_and_payload(engagement):
    row, _ = engagement
    result = generate_workpaper(
        row,
        "account_rollforward",
        source_data={
            "dataset_fingerprint": "a" * 64,
            "source_batch_ids": [11],
            "rows": [{"account": "Cash", "closing_balance": 1250.5}],
        },
    )
    assert result.status == "ready"
    assert result.payload["rows"][0]["closing_balance"] == 1250.5
    assert result.source_references["dataset_fingerprint"] == "a" * 64


def test_locked_workpaper_edit_creates_successor_version(session, engagement):
    row, user = engagement
    workpaper = Workpaper(
        organization_id=row.organization_id,
        engagement_id=row.id,
        entity_id=row.entity_id,
        workpaper_type="account_rollforward",
        name="Account roll-forward",
        status="locked",
        version=1,
        prepared_by_user_id=user.id,
    )
    session.add(workpaper)
    session.flush()
    service = WorkpaperService(session)
    updated = service.update(workpaper.id, {"commentary": "changed"}, actor_id=user.id)
    assert updated.version == workpaper.version == 2
    assert updated.status == "draft"
    assert updated.commentary == "changed"
    assert len(updated.versions) == 2
    assert updated.versions[-1].payload_json["commentary"] == "changed"
    assert session.scalar(select(Workpaper).where(Workpaper.id == workpaper.id)).version == 2


def test_locked_version_rows_are_immutable(session, engagement):
    row, user = engagement
    workpaper = Workpaper(
        organization_id=row.organization_id,
        engagement_id=row.id,
        entity_id=row.entity_id,
        workpaper_type="account_rollforward",
        name="Account roll-forward",
        status="locked",
        version=1,
        prepared_by_user_id=user.id,
    )
    session.add(workpaper)
    session.commit()
    workpaper.name = "tampered"
    with pytest.raises(ValueError, match="locked"):
        session.commit()


def _headers() -> dict[str, str]:
    response = client.post(
        "/auth/register",
        json={"organization_name": f"Firm {uuid.uuid4().hex}", "email": f"{uuid.uuid4().hex}@example.com", "password": "Password123!"},
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _api_engagement(headers: dict[str, str]) -> int:
    entity = client.post("/entities", headers=headers, json={"name": "API Client", "materiality_threshold": "1000"})
    assert entity.status_code == 201, entity.text
    engagement = client.post(
        "/engagements",
        headers=headers,
        json={"entity_id": entity.json()["id"], "name": "API Engagement", "period_start": "2025-04-01", "period_end": "2026-03-31"},
    )
    assert engagement.status_code == 201, engagement.text
    return engagement.json()["id"]


def test_workpaper_api_is_engagement_scoped_and_exposes_missing_inputs():
    owner = _headers()
    engagement_id = _api_engagement(owner)
    created = client.post(f"/engagements/{engagement_id}/workpapers", headers=owner, json={"workpaper_type": "engagement_planning"})
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "draft"
    workpaper_id = created.json()["id"]
    assert client.get(f"/engagements/{engagement_id}/workpapers/{workpaper_id}", headers=owner).status_code == 200
    missing = client.post(f"/engagements/{engagement_id}/workpapers", headers=owner, json={"workpaper_type": "fixed_assets"})
    assert missing.status_code == 201
    assert missing.json()["status"] == "missing_inputs"
    foreign = _headers()
    assert client.get(f"/engagements/{engagement_id}/workpapers", headers=foreign).status_code == 404
