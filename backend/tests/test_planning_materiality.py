"""Scrutiny applies the engagement's planning materiality; the entity's threshold is the editable fallback."""

from decimal import Decimal
from pathlib import Path

from sqlalchemy import select

from app.db.models import AuditActivity, Entity, ScrutinyRun
from conftest import TestingSessionLocal
from test_engagement_api import _engagement, _entity, _register, client

GOLDEN_TALLY = (Path(__file__).parent / "fixtures" / "golden_tally.xml").read_bytes()
FY25 = {"period_start": "2025-04-01", "period_end": "2026-03-31"}


def _run_summary(headers, entity_id) -> dict:
    response = client.post(f"/entities/{entity_id}/scrutiny-run", params=FY25, headers=headers)
    assert response.status_code == 200, response.text
    with TestingSessionLocal() as db:
        return db.get(ScrutinyRun, response.json()["scrutiny_run_id"]).summary


def _ready_entity(headers) -> int:
    entity_id = _entity(headers)
    upload = client.post(f"/entities/{entity_id}/upload", headers=headers, files={"file": ("ready.xml", GOLDEN_TALLY, "text/xml")})
    assert upload.status_code == 200, upload.text
    return entity_id


def test_scrutiny_uses_planning_performance_materiality():
    headers = _register()
    entity_id = _ready_entity(headers)
    engagement_id = _engagement(headers, entity_id)["id"]

    summary = _run_summary(headers, entity_id)
    assert (summary["materiality_source"], summary["materiality_used"]) == ("entity", "1000.00")

    saved = client.post(
        f"/engagements/{engagement_id}/planning/materiality",
        headers=headers,
        json={"benchmark": "revenue", "benchmark_value": "200000", "percentage": "5"},
    )
    assert saved.status_code == 201, saved.text
    summary = _run_summary(headers, entity_id)
    assert (summary["materiality_source"], summary["materiality_used"]) == ("planning_performance", "7500.00")
    with TestingSessionLocal() as db:
        assert db.get(Entity, entity_id).materiality_threshold == Decimal("1000.00")  # the run never writes it


def test_entity_materiality_can_be_edited():
    headers = _register()
    entity_id = _entity(headers)

    updated = client.patch(f"/entities/{entity_id}", headers=headers, json={"materiality_threshold": "2500.50"})
    assert updated.status_code == 200, updated.text
    assert Decimal(updated.json()["materiality_threshold"]) == Decimal("2500.50")
    with TestingSessionLocal() as db:
        activity = db.scalar(select(AuditActivity).where(AuditActivity.action == "entity.materiality_threshold.updated"))
        assert activity.metadata_json == {"before": "1000.00", "after": "2500.50"}

    assert client.patch(f"/entities/{entity_id}", headers=headers, json={"materiality_threshold": None}).status_code == 400
    assert client.patch(f"/entities/{entity_id}", headers=headers, json={"materiality_threshold": "-1"}).status_code == 422
