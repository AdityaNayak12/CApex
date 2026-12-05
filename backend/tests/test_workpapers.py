from datetime import date
from decimal import Decimal
import io
import uuid
import zipfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.audit.planning import Engagement
from app.audit.evidence import EvidenceFile, EvidenceVersion
from app.audit.exports import export_evidence_zip
from app.audit.workpapers import (
    WORKPAPER_REGISTRY,
    AlreadyLinked,
    Workpaper,
    WorkpaperVersion,
    WorkpaperService,
    generate_workpaper,
)
from app.db.base import Base
from app.db.models import AuditActivity, AuditException, Entity, Organization, User
from app.main import app
from app.routers import workpapers as workpaper_router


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


def test_registry_has_exactly_34_typed_generators():
    assert len(WORKPAPER_REGISTRY) == 34
    assert len(set(WORKPAPER_REGISTRY)) == 34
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
            "analytics": {"rollforward": [{"account": "Cash", "closing_balance": 1250.5}]},
            "dataset_fingerprint": "a" * 64,
            "source_batch_ids": [11],
        },
    )
    assert result.status == "ready"
    assert result.payload["rows"][0]["closing_balance"] == 1250.5
    assert result.source_references["dataset_fingerprint"] == "a" * 64


def test_unrelated_payload_cannot_satisfy_type_specific_source(engagement):
    row, _ = engagement
    result = generate_workpaper(
        row,
        "fixed_assets",
        {"payload": {"rows": [{"account": "Cash"}]}, "dataset_fingerprint": "a" * 64},
    )
    assert result.status == "missing_inputs"
    assert result.missing_inputs == ("analytics.fixed_assets",)


def test_router_does_not_generate_analytics_from_fingerprint_only(session, engagement, monkeypatch):
    row, _ = engagement
    monkeypatch.setattr(workpaper_router, "_dataset_for_engagement", lambda db, engagement: {"dataset_fingerprint": "e" * 64})
    assert workpaper_router._source_data(session, row, "account_rollforward") is None


def test_findings_source_is_scoped_to_engagement_period(session, engagement):
    row, _ = engagement
    matching = AuditException(entity_id=row.entity_id, period_start=row.period_start, period_end=row.period_end, rule_name="MATCH", severity="warning", message="In scope")
    outside = AuditException(entity_id=row.entity_id, period_start=date(2024, 4, 1), period_end=date(2025, 3, 31), rule_name="OUTSIDE", severity="warning", message="Out of scope")
    session.add_all([matching, outside])
    session.flush()
    source = workpaper_router._source_data(session, row, "findings_summary")
    assert [item["id"] for item in source["findings"]] == [matching.id]


def test_status_transitions_require_roles_and_record_lock_activity(session, engagement):
    row, preparer = engagement
    partner = User(organization_id=row.organization_id, email="lock-partner@example.com", role="partner")
    session.add(partner)
    workpaper = Workpaper(organization_id=row.organization_id, engagement_id=row.id, entity_id=row.entity_id, workpaper_type="engagement_planning", name="Planning")
    session.add(workpaper)
    session.flush()
    service = WorkpaperService(session)
    service.transition(workpaper.id, "prepared", actor_id=preparer.id)
    service.transition(workpaper.id, "manager_review", actor_id=partner.id)
    service.transition(workpaper.id, "partner_review", actor_id=partner.id)
    service.transition(workpaper.id, "approved", actor_id=partner.id)
    with pytest.raises(ValueError, match="role"):
        service.transition(workpaper.id, "locked", actor_id=preparer.id)
    service.transition(workpaper.id, "locked", actor_id=partner.id)
    assert workpaper.locked_at is not None
    assert session.scalars(select(WorkpaperVersion).where(WorkpaperVersion.workpaper_id == workpaper.id)).all() == []
    assert any(activity.action == "workpaper.locked" for activity in session.scalars(select(AuditActivity)).all())


def test_locked_workpaper_edit_creates_successor_version(session, engagement):
    row, user = engagement
    partner = User(organization_id=row.organization_id, email="successor-partner@example.com", role="partner")
    session.add(partner)
    session.flush()
    workpaper = Workpaper(
        organization_id=row.organization_id,
        engagement_id=row.id,
        entity_id=row.entity_id,
        workpaper_type="account_rollforward",
        name="Account roll-forward",
        status="draft",
        version=1,
        prepared_by_user_id=user.id,
        reviewed_by_user_id=user.id,
    )
    session.add(workpaper)
    session.add(WorkpaperVersion(
        workpaper=workpaper,
        version_number=1,
        status="draft",
        payload_json={"source": "rows"},
        source_dataset_fingerprint="c" * 64,
        source_references={"source_batch_ids": [9]},
        professional_references=["SA 230"],
        prepared_by_user_id=user.id,
        locked_at=None,
    ))
    session.flush()
    service = WorkpaperService(session)
    service.transition(workpaper.id, "prepared", actor_id=user.id)
    service.transition(workpaper.id, "manager_review", actor_id=partner.id)
    service.transition(workpaper.id, "partner_review", actor_id=partner.id)
    service.transition(workpaper.id, "approved", actor_id=partner.id)
    service.transition(workpaper.id, "locked", actor_id=partner.id)
    updated = service.update(workpaper.id, {"commentary": "changed"}, actor_id=user.id)
    assert updated.version == workpaper.version == 2
    assert updated.status == "draft"
    assert updated.commentary == "changed"
    assert len(updated.versions) == 2
    assert updated.versions[-1].payload_json["commentary"] == "changed"
    assert updated.versions[-1].source_dataset_fingerprint == "c" * 64
    assert updated.versions[-1].source_references == {"source_batch_ids": [9]}
    assert updated.versions[-1].professional_references == ["SA 230"]
    assert updated.versions[-1].reviewed_by_user_id == user.id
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


def test_locked_rows_cannot_be_unlocked_or_mutated_directly(session, engagement):
    row, user = engagement
    partner = User(organization_id=row.organization_id, email="immutable-partner@example.com", role="partner")
    session.add(partner)
    session.flush()
    workpaper = Workpaper(
        organization_id=row.organization_id,
        engagement_id=row.id,
        entity_id=row.entity_id,
        workpaper_type="account_rollforward",
        name="Account roll-forward",
        status="draft",
        version=1,
        prepared_by_user_id=user.id,
    )
    session.add(workpaper)
    session.add(WorkpaperVersion(workpaper=workpaper, version_number=1, status="draft", payload_json={"rows": [1]}))
    session.flush()
    service = WorkpaperService(session)
    service.transition(workpaper.id, "prepared", actor_id=user.id)
    service.transition(workpaper.id, "manager_review", actor_id=partner.id)
    service.transition(workpaper.id, "partner_review", actor_id=partner.id)
    service.transition(workpaper.id, "approved", actor_id=partner.id)
    service.transition(workpaper.id, "locked", actor_id=partner.id)
    session.commit()

    locked = session.get(Workpaper, workpaper.id)
    locked.status = "draft"
    with pytest.raises(ValueError, match="locked"):
        session.commit()
    session.rollback()

    locked = session.get(Workpaper, workpaper.id)
    locked.name = "tampered"
    with pytest.raises(ValueError, match="locked"):
        session.commit()
    session.rollback()

    version = session.scalar(select(WorkpaperVersion).where(WorkpaperVersion.workpaper_id == workpaper.id))
    version.payload_json = {"rows": ["tampered"]}
    with pytest.raises(ValueError, match="locked"):
        session.commit()
    session.rollback()

    version = session.scalar(select(WorkpaperVersion).where(WorkpaperVersion.workpaper_id == workpaper.id))
    version.status = "draft"
    with pytest.raises(ValueError, match="locked"):
        session.commit()
    session.rollback()


def test_locked_workpaper_rejects_direct_version_insert_and_delete(session, engagement):
    row, user = engagement
    partner = User(organization_id=row.organization_id, email="version-guard-partner@example.com", role="partner")
    session.add(partner)
    session.flush()
    workpaper = Workpaper(organization_id=row.organization_id, engagement_id=row.id, entity_id=row.entity_id, workpaper_type="engagement_planning", name="Planning")
    session.add(workpaper)
    session.flush()
    version = WorkpaperVersion(workpaper_id=workpaper.id, version_number=1, status="draft", payload_json={})
    session.add(version)
    session.flush()
    service = WorkpaperService(session)
    service.transition(workpaper.id, "prepared", actor_id=user.id)
    service.transition(workpaper.id, "manager_review", actor_id=partner.id)
    service.transition(workpaper.id, "partner_review", actor_id=partner.id)
    service.transition(workpaper.id, "approved", actor_id=partner.id)
    service.transition(workpaper.id, "locked", actor_id=partner.id)
    session.commit()

    session.add(WorkpaperVersion(workpaper_id=workpaper.id, version_number=2, status="draft", payload_json={}))
    with pytest.raises(ValueError, match="locked"):
        session.flush()
    session.rollback()

    version = session.scalar(select(WorkpaperVersion).where(WorkpaperVersion.workpaper_id == workpaper.id))
    session.delete(version)
    with pytest.raises(ValueError, match="locked"):
        session.commit()


def test_locked_successor_keeps_prior_version_immutable(session, engagement):
    row, user = engagement
    partner = User(organization_id=row.organization_id, email="prior-version-partner@example.com", role="partner")
    session.add(partner)
    workpaper = Workpaper(organization_id=row.organization_id, engagement_id=row.id, entity_id=row.entity_id, workpaper_type="engagement_planning", name="Planning")
    session.add(workpaper)
    session.add(WorkpaperVersion(workpaper=workpaper, version_number=1, status="draft", payload_json={"rows": [1]}))
    session.flush()
    service = WorkpaperService(session)
    for status_value, actor_id in (("prepared", user.id), ("manager_review", partner.id), ("partner_review", partner.id), ("approved", partner.id), ("locked", partner.id)):
        service.transition(workpaper.id, status_value, actor_id=actor_id)
    service.update(workpaper.id, {"commentary": "successor"}, actor_id=user.id)
    session.commit()

    prior = session.scalar(select(WorkpaperVersion).where(WorkpaperVersion.workpaper_id == workpaper.id, WorkpaperVersion.version_number == 1))
    prior.payload_json = {"rows": ["tampered"]}
    with pytest.raises(ValueError, match="locked"):
        session.commit()
    session.rollback()

    prior = session.scalar(select(WorkpaperVersion).where(WorkpaperVersion.workpaper_id == workpaper.id, WorkpaperVersion.version_number == 1))
    session.delete(prior)
    with pytest.raises(ValueError, match="locked"):
        session.commit()

def test_scoped_link_service_preserves_version_ids(session, engagement):
    row, user = engagement
    workpaper = Workpaper(organization_id=row.organization_id, engagement_id=row.id, entity_id=row.entity_id, workpaper_type="engagement_planning", name="Planning")
    session.add(workpaper)
    session.flush()
    version = WorkpaperVersion(workpaper_id=workpaper.id, version_number=1, status="draft", payload_json={})
    session.add(version)
    evidence_file = EvidenceFile(organization_id=row.organization_id, engagement_id=row.id, name="support.pdf", created_by_user_id=user.id)
    session.add(evidence_file)
    session.flush()
    evidence_version = EvidenceVersion(organization_id=row.organization_id, engagement_id=row.id, evidence_file_id=evidence_file.id, version_number=1, storage_key="test-support", content_sha256="d" * 64, original_filename="support.pdf", media_type="application/pdf", byte_size=1, uploader_id=user.id)
    other_file = EvidenceFile(organization_id=row.organization_id, engagement_id=row.id, name="other.pdf", created_by_user_id=user.id)
    finding = AuditException(entity_id=row.entity_id, period_start=row.period_start, period_end=row.period_end, rule_name="TEST", severity="warning", message="Test finding")
    outside_finding = AuditException(entity_id=row.entity_id, period_start=date(2024, 4, 1), period_end=date(2025, 3, 31), rule_name="OUTSIDE", severity="warning", message="Out of scope")
    session.add_all([evidence_version, other_file, finding, outside_finding])
    session.flush()
    with pytest.raises(ValueError, match="does not belong"):
        WorkpaperService(session).add_evidence_link(workpaper.id, version_id=version.id, evidence_file_id=other_file.id, evidence_version_id=evidence_version.id, actor_id=user.id)
    evidence = WorkpaperService(session).add_evidence_link(workpaper.id, version_id=version.id, evidence_version_id=evidence_version.id, actor_id=user.id)
    finding_link = WorkpaperService(session).add_finding_link(workpaper.id, version_id=version.id, exception_id=finding.id, actor_id=user.id)
    with pytest.raises(ValueError, match="period"):
        WorkpaperService(session).add_finding_link(workpaper.id, version_id=version.id, exception_id=outside_finding.id, actor_id=user.id)
    note = WorkpaperService(session).add_review_note(workpaper.id, version_id=version.id, body="Reviewed", actor_id=user.id)
    assert (evidence.version_id, finding_link.version_id, note.version_id) == (version.id, version.id, version.id)
    with pytest.raises(AlreadyLinked):
        WorkpaperService(session).add_evidence_link(workpaper.id, version_id=version.id, evidence_version_id=evidence_version.id, actor_id=user.id)
    with pytest.raises(AlreadyLinked):
        WorkpaperService(session).add_finding_link(workpaper.id, version_id=version.id, exception_id=finding.id, actor_id=user.id)


def test_file_only_evidence_link_resolves_latest_version_for_export(session, engagement, monkeypatch, tmp_path):
    row, user = engagement
    workpaper = Workpaper(organization_id=row.organization_id, engagement_id=row.id, entity_id=row.entity_id, workpaper_type="engagement_planning", name="Planning")
    evidence_file = EvidenceFile(organization_id=row.organization_id, engagement_id=row.id, name="support.pdf", created_by_user_id=user.id)
    session.add_all([workpaper, evidence_file])
    session.flush()
    storage = tmp_path / "support.pdf"
    storage.write_bytes(b"support")
    monkeypatch.setenv("EVIDENCE_STORAGE_ROOT", str(tmp_path))
    version = EvidenceVersion(organization_id=row.organization_id, engagement_id=row.id, evidence_file_id=evidence_file.id, version_number=1, storage_key="support.pdf", content_sha256="d" * 64, original_filename="support.pdf", media_type="application/pdf", byte_size=7, uploader_id=user.id)
    session.add(version)
    session.flush()
    link = WorkpaperService(session).add_evidence_link(workpaper.id, version_id=None, evidence_file_id=evidence_file.id, actor_id=user.id)
    assert link.evidence_version_id is None
    evidence = workpaper_router._evidence_for_export(session, workpaper)
    assert [item.id for item in evidence] == [version.id]
    with zipfile.ZipFile(io.BytesIO(export_evidence_zip({"id": workpaper.id, "workpaper_type": workpaper.workpaper_type}, evidence))) as archive:
        assert archive.read("support.pdf") == b"support"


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

def test_sa_220_segregation_of_duties_preparer_cannot_review(session, engagement):
    """
    Test SA 220 Segregation of Duties:
    Asserts that the same user cannot be both preparer and reviewer/approver on the same workpaper.
    Also covers the case where a role change mid-engagement attempts to collapse this separation.
    """
    row, preparer = engagement
    workpaper = Workpaper(
        organization_id=row.organization_id,
        engagement_id=row.id,
        entity_id=row.entity_id,
        workpaper_type="account_rollforward",
        name="Segregation of Duties Test", prepared_by_user_id=preparer.id
    )
    session.add(workpaper)
    session.add(WorkpaperVersion(workpaper=workpaper, version_number=1, status="draft", payload_json={}))
    session.flush()

    service = WorkpaperService(session)
    
    # 1. Preparer prepares the workpaper
    service.transition(workpaper.id, "prepared", actor_id=preparer.id)
    assert workpaper.status == "prepared"
    assert workpaper.prepared_by_user_id == preparer.id

    # 2. Preparer attempts to review it as a manager (role change to manager/partner shouldn't bypass the SA 220 check)
    preparer.role = "partner" # Simulate role change mid-engagement
    session.flush()

    with pytest.raises(ValueError, match="SA 220: Preparer cannot be reviewer/approver"):
        service.transition(workpaper.id, "manager_review", actor_id=preparer.id)
        
    # 3. Different user (reviewer) can review and approve it
    reviewer = User(organization_id=row.organization_id, email="reviewer@sa220.example", role="partner")
    session.add(reviewer)
    session.flush()
    
    service.transition(workpaper.id, "manager_review", actor_id=reviewer.id)
    assert workpaper.status == "manager_review"


def test_workpaper_readiness_lists_every_type_and_saves_nothing():
    owner = _headers()
    engagement_id = _api_engagement(owner)
    rows = client.get(f"/engagements/{engagement_id}/workpaper-readiness", headers=owner).json()
    assert [row["workpaper_type"] for row in rows] == list(WORKPAPER_REGISTRY)
    by_type = {row["workpaper_type"]: row for row in rows}

    assert by_type["engagement_planning"]["status"] == "ready"
    assert by_type["risk_assessment"]["status"] == "missing_inputs"
    assert by_type["risk_assessment"]["missing_inputs"] == ["planning.risks"]
    assert by_type["risk_assessment"]["obtainable"] is True
    # Every type has a source path now: none is reported as not obtainable.
    no_source = {key for key, row in by_type.items() if not row["obtainable"]}
    assert no_source == set()
    assert by_type["bank_reconciliation"]["missing_inputs"] == ["analytics.bank_reconciliation"]
    assert client.get(f"/engagements/{engagement_id}/workpapers", headers=owner).json() == []

    # Readiness follows the data: with one workpaper saved, the summary schedule becomes ready.
    assert by_type["workpaper_summary"]["status"] == "missing_inputs"
    assert client.post(f"/engagements/{engagement_id}/workpapers", headers=owner, json={"workpaper_type": "engagement_planning"}).status_code == 201
    after = {row["workpaper_type"]: row for row in client.get(f"/engagements/{engagement_id}/workpaper-readiness", headers=owner).json()}
    assert after["workpaper_summary"]["status"] == "ready"

    assert client.get(f"/engagements/{engagement_id}/workpaper-readiness", headers=_headers()).status_code == 404


def test_disclosure_backed_workpapers_generate_from_financial_statement_forms():
    owner = _headers()
    engagement_id = _api_engagement(owner)
    readiness = {row["workpaper_type"]: row for row in client.get(f"/engagements/{engagement_id}/workpaper-readiness", headers=owner).json()}
    for key in ("fixed_assets", "related_party", "contingent_liabilities"):
        assert readiness[key]["status"] == "missing_inputs"
    entity_id = client.get(f"/engagements/{engagement_id}", headers=owner).json()["entity_id"]
    assert client.patch(f"/entities/{entity_id}", headers=owner, json={"constitution": "company"}).status_code == 200  # picks the statement format

    forms = {
        "ppe_movement": {"assets": [{"asset_class": "Plant", "kind": "tangible", "gross_opening": "1000", "additions": "500", "disposals": "100", "dep_opening": "200", "dep_for_year": "150", "dep_on_disposals": "50"}]},
        "related_parties": {"parties": [{"name": "Holdco Ltd", "relationship": "Holding company"}], "transactions": [{"party": "Holdco Ltd", "nature": "Loan taken", "amount": "25000"}]},
    }
    for code, payload in forms.items():
        saved = client.put(f"/engagements/{engagement_id}/financials/disclosures/{code}", headers=owner, json={"payload": payload})
        assert saved.status_code == 200, saved.text
    not_applicable = client.post(
        f"/engagements/{engagement_id}/financials/disclosures/contingencies/confirm",
        headers=owner,
        json={"status": "not_applicable", "reason": "No contingent liabilities or commitments at year end."},
    )
    assert not_applicable.status_code == 200, not_applicable.text

    fixed = client.post(f"/engagements/{engagement_id}/workpapers", headers=owner, json={"workpaper_type": "fixed_assets"})
    assert fixed.status_code == 201, fixed.text
    assert fixed.json()["status"] == "draft"
    asset = fixed.json()["payload"]["assets"][0]
    assert (asset["gross_closing"], asset["dep_closing"], asset["net_block"]) == ("1400", "300", "1100")
    assert fixed.json()["source_references"]["source_references"]["form_code"] == "ppe_movement"

    related = client.post(f"/engagements/{engagement_id}/workpapers", headers=owner, json={"workpaper_type": "related_party"}).json()
    assert related["payload"]["transactions"] == [{"party": "Holdco Ltd", "nature": "Loan taken", "amount": "25000"}]
    contingent = client.post(f"/engagements/{engagement_id}/workpapers", headers=owner, json={"workpaper_type": "contingent_liabilities"}).json()
    assert contingent["payload"]["not_applicable"] == "No contingent liabilities or commitments at year end."

    # Confirmed with both tables empty: a nil statement, not missing inputs. An unconfirmed empty draft stays missing.
    nil = client.post(f"/engagements/{engagement_id}/financials/disclosures/contingencies/confirm", headers=owner, json={"status": "confirmed", "payload": {"contingent": [], "commitments": []}})
    assert nil.status_code == 200, nil.text
    contingent = client.post(f"/engagements/{engagement_id}/workpapers", headers=owner, json={"workpaper_type": "contingent_liabilities"})
    assert contingent.status_code == 201, contingent.text
    assert contingent.json()["payload"]["none_reported"]
    assert client.put(f"/engagements/{engagement_id}/financials/disclosures/contingencies", headers=owner, json={"payload": {"contingent": [], "commitments": []}}).status_code == 200
    readiness = {row["workpaper_type"]: row for row in client.get(f"/engagements/{engagement_id}/workpaper-readiness", headers=owner).json()}
    assert readiness["contingent_liabilities"]["status"] == "missing_inputs"


def test_loans_advances_come_from_ledgers_under_the_loans_group(session, engagement, monkeypatch):
    from app.db.models import LedgerAccount

    row, _ = engagement
    loan = LedgerAccount(entity_id=row.entity_id, name="Staff loan - R Mehta", group_name="Staff Advances",
                         group_path=[{"name": "Staff Advances", "reserved_name": None}, {"name": "Loans & Advances (Asset)", "reserved_name": "Loans & Advances (Asset)"}])
    other = LedgerAccount(entity_id=row.entity_id, name="Sales", group_name="Sales Accounts")
    session.add_all([loan, other])
    session.flush()
    snapshot = {"opening_balance": Decimal("0"), "total_debits": Decimal("5000"), "total_credits": Decimal("1000"), "closing_balance": Decimal("4000")}
    dataset = {"dataset_fingerprint": "fp", "source_batch_ids": [7], "snapshots": [{"ledger_account_id": loan.id, **snapshot}, {"ledger_account_id": other.id, **snapshot}]}

    monkeypatch.setattr(workpaper_router, "_schedule_iii", lambda *_: None)
    assert workpaper_router._source_data(session, row, "loans_advances") is None
    monkeypatch.setattr(workpaper_router, "_schedule_iii", lambda *_: (dataset, {}))
    source = workpaper_router._source_data(session, row, "loans_advances")
    result = generate_workpaper(row, "loans_advances", source)
    assert result.status == "ready"
    assert [item["counterparty"] for item in result.payload["loans_and_advances"]] == ["Staff loan - R Mehta"]
    assert result.source_references["dataset_fingerprint"] == "fp"
