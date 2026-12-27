import hashlib
import io
import json
import time
import zipfile
from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException
from openpyxl import load_workbook
from pypdf import PdfReader
from sqlalchemy import create_engine, delete, select, update
from sqlalchemy.orm import Session

from app.audit.controls import ControlService
from app.audit.evidence import EvidenceFile, EvidenceVersion
from app.audit.findings import engagement_finding_scope
from app.audit.packs import AuditPack, AuditPackService, export_audit_pack
from app.audit.planning import Engagement
from app.audit.workpapers import Workpaper, WorkpaperVersion
from app.db.base import Base
from app.db.models import AuditException, Entity, Organization, User
from app.routers.scrutiny import trigger_scrutiny_run


@pytest.fixture
def session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    with Session(engine) as db:
        db.connection().exec_driver_sql("PRAGMA foreign_keys=ON")
        yield db


@pytest.fixture
def engagement(session):
    organization = Organization(name="Final Pack Firm")
    session.add(organization)
    session.flush()
    partner = User(organization_id=organization.id, email="pack-partner@example.com", role="partner")
    manager = User(organization_id=organization.id, email="pack-manager@example.com", role="manager")
    entity = Entity(organization_id=organization.id, name="Final Pack Client", materiality_threshold=Decimal("1000"))
    session.add_all([partner, manager, entity])
    session.flush()
    row = Engagement(
        organization_id=organization.id,
        entity_id=entity.id,
        name="FY25 final pack engagement",
        period_start=date(2025, 4, 1),
        period_end=date(2026, 3, 31),
        status="approved",
        created_by_user_id=partner.id,
    )
    session.add(row)
    session.flush()
    return row, partner, manager


def test_pack_never_defaults_to_unmodified_opinion(session, engagement):
    row, partner, _ = engagement
    pack = AuditPackService(session).build(row.id, actor=partner)

    assert pack.opinion_type is None
    assert pack.partner_approved_at is None
    assert pack.status == "draft"
    assert pack.completeness_status == "incomplete"
    assert "opinion_not_authored" in pack.blocking_reasons
    assert pack.missing_inputs
    assert pack.blocking_reasons


def test_pack_collects_evidence_lineage_and_hashes(session, engagement):
    row, partner, _ = engagement
    workpaper = Workpaper(
        organization_id=row.organization_id,
        engagement_id=row.id,
        entity_id=row.entity_id,
        workpaper_type="engagement_planning",
        name="Planning",
        status="approved",
        version=1,
        prepared_by_user_id=partner.id,
    )
    evidence_file = EvidenceFile(organization_id=row.organization_id, engagement_id=row.id, name="support.pdf", created_by_user_id=partner.id)
    session.add_all([workpaper, evidence_file])
    session.flush()
    session.add(WorkpaperVersion(
        workpaper_id=workpaper.id,
        version_number=1,
        status="approved",
        payload_json={"rows": [{"amount": 1250.5}]},
        source_dataset_fingerprint="a" * 64,
        source_references={"source_batch_ids": [11]},
        professional_references=["SA 230"],
        prepared_by_user_id=partner.id,
        reviewed_by_user_id=partner.id,
    ))
    session.add(EvidenceVersion(
        organization_id=row.organization_id,
        engagement_id=row.id,
        evidence_file_id=evidence_file.id,
        version_number=1,
        storage_key="support.pdf",
        content_sha256="b" * 64,
        original_filename="support.pdf",
        media_type="application/pdf",
        byte_size=10,
        uploader_id=partner.id,
    ))
    session.flush()

    pack = AuditPackService(session).build(row.id, actor=partner)
    expected_hash = hashlib.sha256(json.dumps(pack.manifest_json, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
    assert pack.manifest_sha256 == expected_hash
    assert pack.source_dataset_fingerprint == "a" * 64
    assert pack.professional_references_json == ["SA 230"]
    assert pack.evidence_index_json[0]["content_sha256"] == "b" * 64
    assert pack.sections_json["schedule_iii"] is not None


def test_unresolved_review_items_block_approval_and_issue(session, engagement):
    row, partner, manager = engagement
    point = ControlService(session).create_review_point(row.id, title="Open review item", blocking=True, actor_id=manager.id)
    pack = AuditPackService(session).build(row.id, actor=partner)

    assert point.id in [item["id"] for item in pack.unresolved_items_json]
    with pytest.raises(ValueError, match="blocking|complete"):
        AuditPackService(session).approve(pack.id, actor=partner)


def test_partner_approval_required_before_issuance(session, engagement):
    row, partner, _ = engagement
    pack = AuditPackService(session).build(row.id, actor=partner)

    with pytest.raises(ValueError, match="approval"):
        AuditPackService(session).issue(pack.id, actor=partner)


def test_pack_versions_are_scoped_and_approved_rows_are_immutable(session, engagement):
    row, partner, _ = engagement
    service = AuditPackService(session)
    first = service.build(row.id, actor=partner)
    second = service.build(row.id, actor=partner)
    assert (first.version, second.version) == (1, 2)

    first.status = "approved"
    with pytest.raises(ValueError, match="immutable|sanctioned"):
        session.commit()
    session.rollback()

    foreign = Organization(name="Foreign Final Pack Firm")
    session.add(foreign)
    session.flush()
    foreign_user = User(organization_id=foreign.id, email="foreign-pack@example.com", role="partner")
    session.add(foreign_user)
    session.flush()
    with pytest.raises(ValueError, match="outside|not found"):
        service.build(row.id, actor=foreign_user)


@pytest.mark.parametrize("signer_role", ["partner", "admin"])
def test_partner_or_admin_can_approve_issue_and_lock_with_explicit_opinion(session, engagement, signer_role):
    row, partner, _ = engagement
    signer = partner
    if signer_role == "admin":
        signer = User(organization_id=row.organization_id, email="pack-admin-signer@example.com", role="admin")
        session.add(signer)
        session.flush()
    workpaper = Workpaper(organization_id=row.organization_id, engagement_id=row.id, entity_id=row.entity_id, workpaper_type="engagement_planning", name="Planning", status="approved", version=1, prepared_by_user_id=partner.id)
    evidence_file = EvidenceFile(organization_id=row.organization_id, engagement_id=row.id, name="support.pdf", created_by_user_id=partner.id)
    session.add_all([workpaper, evidence_file])
    session.flush()
    session.add_all([
        WorkpaperVersion(workpaper_id=workpaper.id, version_number=1, status="approved", payload_json={}, prepared_by_user_id=partner.id),
        EvidenceVersion(organization_id=row.organization_id, engagement_id=row.id, evidence_file_id=evidence_file.id, version_number=1, storage_key="support.pdf", content_sha256="c" * 64, original_filename="support.pdf", media_type="application/pdf", byte_size=1, uploader_id=partner.id),
    ])
    session.flush()
    service = AuditPackService(session)
    pack = service.build(row.id, actor=partner)
    service.set_opinion(pack.id, actor=signer, opinion_type="qualified", metadata={"basis": "Partner-authored"})
    assert pack.completeness_status == "complete"
    assert pack.sections_json["opinion"] == {"type": "qualified", "metadata": {"basis": "Partner-authored"}}
    approved = service.approve(pack.id, actor=signer)
    assert approved.partner_approved_at is not None
    assert approved.partner_approved_by_user_id == signer.id
    assert not hasattr(approved, "_allow_transition")  # one use only: the flush that approved it takes the permission away
    issued = service.issue(pack.id, actor=signer)
    assert issued.status == "issued"
    assert issued.issued_by_user_id == signer.id
    assert issued.opinion_type == "qualified"
    service.lock(pack.id, actor=signer)
    assert issued.status == "locked"
    assert issued.locked_by_user_id == signer.id
    issued.opinion_type = "unmodified"
    with pytest.raises(ValueError, match="immutable"):
        session.commit()


def test_pack_exports_reuse_readable_formats(session, engagement):
    row, partner, _ = engagement
    workpaper = Workpaper(organization_id=row.organization_id, engagement_id=row.id, entity_id=row.entity_id, workpaper_type="engagement_planning", name="Planning", status="approved", version=1, prepared_by_user_id=partner.id)
    evidence_file = EvidenceFile(organization_id=row.organization_id, engagement_id=row.id, name="support.pdf", created_by_user_id=partner.id)
    session.add_all([workpaper, evidence_file])
    session.flush()
    session.add_all([
        WorkpaperVersion(workpaper_id=workpaper.id, version_number=1, status="approved", payload_json={"amount": 1250.5}, prepared_by_user_id=partner.id),
        EvidenceVersion(organization_id=row.organization_id, engagement_id=row.id, evidence_file_id=evidence_file.id, version_number=1, storage_key="support.pdf", content_sha256="d" * 64, original_filename="support.pdf", media_type="application/pdf", byte_size=1, uploader_id=partner.id),
    ])
    session.flush()
    pack = AuditPackService(session).build(row.id, actor=partner)
    pdf = export_audit_pack(pack, "pdf")
    assert pdf.startswith(b"%PDF")
    assert b"Final audit pack" in pdf
    workbook = load_workbook(io.BytesIO(export_audit_pack(pack, "xlsx")), data_only=True)
    assert any(cell.value == 1250.5 for sheet in workbook for row_cells in sheet.iter_rows() for cell in row_cells)
    with zipfile.ZipFile(io.BytesIO(export_audit_pack(pack, "zip"))) as archive:
        assert "manifest.json" in archive.namelist()
        manifest = json.loads(archive.read("manifest.json"))
        for member in manifest["files"]:
            assert hashlib.sha256(archive.read(member["filename"])).hexdigest() == member["sha256"]


def test_pack_zip_hashes_scoped_evidence(session, engagement, monkeypatch, tmp_path):
    row, partner, _ = engagement
    monkeypatch.setenv("EVIDENCE_STORAGE_ROOT", str(tmp_path))
    content = b"approved evidence"
    (tmp_path / "support.pdf").write_bytes(content)
    evidence_file = EvidenceFile(organization_id=row.organization_id, engagement_id=row.id, name="support.pdf", created_by_user_id=partner.id)
    session.add(evidence_file)
    session.flush()
    session.add(EvidenceVersion(
        organization_id=row.organization_id,
        engagement_id=row.id,
        evidence_file_id=evidence_file.id,
        version_number=1,
        storage_key="support.pdf",
        content_sha256=hashlib.sha256(content).hexdigest(),
        original_filename="support.pdf",
        media_type="application/pdf",
        byte_size=len(content),
        uploader_id=partner.id,
    ))
    session.flush()
    pack = AuditPackService(session).build(row.id, actor=partner)
    with zipfile.ZipFile(io.BytesIO(export_audit_pack(pack, "zip", list(evidence_file.versions)))) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["files"] == [{"filename": "support.pdf", "sha256": hashlib.sha256(content).hexdigest(), "byte_size": len(content)}]


def test_protected_pack_rejects_bulk_update_and_delete(session, engagement):
    row, partner, _ = engagement
    workpaper = Workpaper(organization_id=row.organization_id, engagement_id=row.id, entity_id=row.entity_id, workpaper_type="engagement_planning", name="Planning", status="approved", version=1, prepared_by_user_id=partner.id)
    evidence_file = EvidenceFile(organization_id=row.organization_id, engagement_id=row.id, name="support.pdf", created_by_user_id=partner.id)
    session.add_all([workpaper, evidence_file])
    session.flush()
    session.add_all([
        WorkpaperVersion(workpaper_id=workpaper.id, version_number=1, status="approved", payload_json={}, prepared_by_user_id=partner.id),
        EvidenceVersion(organization_id=row.organization_id, engagement_id=row.id, evidence_file_id=evidence_file.id, version_number=1, storage_key="bulk.pdf", content_sha256="e" * 64, original_filename="bulk.pdf", media_type="application/pdf", byte_size=1, uploader_id=partner.id),
    ])
    session.flush()
    service = AuditPackService(session)
    pack = service.build(row.id, actor=partner)
    service.set_opinion(pack.id, actor=partner, opinion_type="qualified")
    service.approve(pack.id, actor=partner)
    with pytest.raises(ValueError, match="bulk|immutable"):
        session.execute(update(AuditPack).values(opinion_type="unmodified"))
    session.rollback()
    with pytest.raises(ValueError, match="bulk|immutable"):
        session.execute(delete(AuditPack).where(AuditPack.id == pack.id))
    session.rollback()
    with pytest.raises(ValueError, match="bulk|immutable"):
        session.bulk_update_mappings(AuditPack, [{"id": pack.id, "opinion_type": "bulk mutation"}])
    with pytest.raises(ValueError, match="protected|draft"):
        session.bulk_insert_mappings(AuditPack, [{
            "organization_id": row.organization_id,
            "engagement_id": row.id,
            "entity_id": row.entity_id,
            "version": 99,
            "status": "approved",
            "manifest_sha256": "a" * 64,
        }])
    with pytest.raises(ValueError, match="bulk|draft"):
        session.bulk_insert_mappings(AuditPack, [{
            "organization_id": row.organization_id + 1,
            "engagement_id": row.id,
            "entity_id": row.entity_id,
            "version": 100,
            "status": "draft",
            "manifest_sha256": "b" * 64,
        }])


def test_pack_findings_are_exactly_engagement_scoped(session, engagement):
    row, partner, _ = engagement
    other = Engagement(organization_id=row.organization_id, entity_id=row.entity_id, name="FY25 second scope", period_start=row.period_start, period_end=row.period_end, status="approved", created_by_user_id=partner.id)
    session.add(other)
    session.flush()
    first = AuditException(engagement_id=row.id, entity_id=row.entity_id, period_start=row.period_start, period_end=row.period_end, rule_name="FIRST", severity="warning", message="first")
    second = AuditException(engagement_id=other.id, entity_id=other.entity_id, period_start=other.period_start, period_end=other.period_end, rule_name="SECOND", severity="warning", message="second")
    unmapped = AuditException(engagement_id=row.id, entity_id=row.entity_id, period_start=row.period_start, period_end=row.period_end, rule_name="analytics_mapping", rule_id="ANALYTICS-MAPPING", severity="warning", message="not mapped", status="open")
    session.add_all([first, second, unmapped])
    session.flush()
    pack = AuditPackService(session).build(row.id, actor=partner)
    assert [item["id"] for item in pack.sections_json["findings"]] == [first.id]
    assert all(item["id"] != second.id for item in pack.unresolved_items_json)


def test_scrutiny_requires_explicit_engagement_for_ambiguous_or_periodless_scope(session, engagement):
    row, partner, _ = engagement
    session.add(Engagement(organization_id=row.organization_id, entity_id=row.entity_id, name="FY25 second scope", period_start=row.period_start, period_end=row.period_end, status="approved", created_by_user_id=partner.id))
    session.flush()
    with pytest.raises(HTTPException) as ambiguous:
        trigger_scrutiny_run(row.entity_id, row.period_start, row.period_end, engagement_id=None, current_user=partner, db=session)
    assert ambiguous.value.status_code == 409
    row.period_start = None
    row.period_end = None
    session.flush()
    with pytest.raises(HTTPException) as periodless:
        trigger_scrutiny_run(row.entity_id, date(2025, 4, 1), date(2026, 3, 31), engagement_id=None, current_user=partner, db=session)
    assert periodless.value.status_code == 409


def test_periodless_pack_requires_explicit_finding_scope(session, engagement):
    row, partner, _ = engagement
    row.period_start = None
    row.period_end = None
    session.flush()
    session.add_all([
        AuditException(engagement_id=row.id, entity_id=row.entity_id, period_start=date(2025, 4, 1), period_end=date(2026, 3, 31), rule_name="EXPLICIT", rule_id="EXPLICIT", severity="warning", message="explicit"),
        AuditException(engagement_id=None, entity_id=row.entity_id, period_start=date(2025, 4, 1), period_end=date(2026, 3, 31), rule_name="LEGACY", severity="warning", message="legacy"),
    ])
    session.flush()
    pack = AuditPackService(session).build(row.id, actor=partner)
    assert [item["rule_id"] for item in pack.sections_json["findings"]] == ["EXPLICIT"]


def test_periodless_sibling_makes_legacy_finding_scope_ambiguous(session, engagement):
    row, partner, _ = engagement
    session.add(Engagement(organization_id=row.organization_id, entity_id=row.entity_id, name="periodless scope", status="approved", created_by_user_id=partner.id))
    legacy = AuditException(entity_id=row.entity_id, engagement_id=None, period_start=row.period_start, period_end=row.period_end, rule_name="LEGACY", severity="warning", message="legacy")
    session.add(legacy)
    session.flush()
    predicate = engagement_finding_scope(session, row)
    assert session.scalars(select(AuditException).where(AuditException.entity_id == row.entity_id, predicate)).all() == []


def test_pack_includes_controls_and_blocks_open_material_deficiency(session, engagement):
    row, partner, manager = engagement
    service = ControlService(session)
    questionnaire = service.create_questionnaire(row.id, title="ITGC", actor_id=manager.id)
    control = service.create_control(questionnaire.id, actor_id=manager.id, code="IT-01", title="Access review", risk="High", assertion="Existence")
    control_test = service.create_test(control.id, actor_id=manager.id, procedure="Inspect evidence", result="failed", evidence_reference={"file_id": 7})
    deficiency = service.create_deficiency(control.id, actor_id=manager.id, title="Access review gap", severity="high")
    session.flush()
    pack = AuditPackService(session).build(row.id, actor=partner)
    controls = pack.sections_json["controls"]
    assert controls["questionnaires"][0]["id"] == questionnaire.id
    assert controls["questionnaires"][0]["controls"][0]["tests"][0]["id"] == control_test.id
    assert controls["deficiencies"][0]["id"] == deficiency.id
    assert pack.review_status_json["control_test_count"] == 1
    assert pack.review_status_json["open_control_deficiency_count"] == 1
    assert f"unresolved_material_control_deficiency:{deficiency.id}" in pack.blocking_reasons_json


def test_pack_preserves_workpaper_preparer_reviewer_and_activity_scope(session, engagement):
    row, partner, manager = engagement
    workpaper = Workpaper(organization_id=row.organization_id, engagement_id=row.id, entity_id=row.entity_id, workpaper_type="engagement_planning", name="Planning", status="approved", version=1, prepared_by_user_id=manager.id, reviewed_by_user_id=partner.id)
    evidence_file = EvidenceFile(organization_id=row.organization_id, engagement_id=row.id, name="scope.pdf", created_by_user_id=manager.id)
    session.add_all([workpaper, evidence_file])
    session.flush()
    session.add_all([
        WorkpaperVersion(workpaper_id=workpaper.id, version_number=1, status="approved", payload_json={}, prepared_by_user_id=manager.id, reviewed_by_user_id=partner.id),
        EvidenceVersion(organization_id=row.organization_id, engagement_id=row.id, evidence_file_id=evidence_file.id, version_number=1, storage_key="scope.pdf", content_sha256="f" * 64, original_filename="scope.pdf", media_type="application/pdf", byte_size=1, uploader_id=manager.id),
    ])
    session.flush()
    pack = AuditPackService(session).build(row.id, actor=partner)
    item = pack.sections_json["workpapers"][0]
    assert item["prepared_by_user_id"] == manager.id
    assert item["reviewed_by_user_id"] == partner.id
    activity = pack.audit_trail_json[-1]
    assert activity["created_at"]
    assert activity["organization_id"] == row.organization_id
    assert activity["entity_id"] == row.entity_id
    assert activity["engagement_id"] == row.id


def test_pack_exports_are_byte_deterministic_and_embed_manifest(session, engagement, monkeypatch, tmp_path):
    row, partner, _ = engagement
    content = b"deterministic evidence"
    monkeypatch.setenv("EVIDENCE_STORAGE_ROOT", str(tmp_path))
    (tmp_path / "deterministic.pdf").write_bytes(content)
    workpaper = Workpaper(organization_id=row.organization_id, engagement_id=row.id, entity_id=row.entity_id, workpaper_type="engagement_planning", name="Planning", status="approved", version=1, prepared_by_user_id=partner.id)
    evidence_file = EvidenceFile(organization_id=row.organization_id, engagement_id=row.id, name="deterministic.pdf", created_by_user_id=partner.id)
    session.add_all([workpaper, evidence_file])
    session.flush()
    evidence_version = EvidenceVersion(organization_id=row.organization_id, engagement_id=row.id, evidence_file_id=evidence_file.id, version_number=1, storage_key="deterministic.pdf", content_sha256=hashlib.sha256(content).hexdigest(), original_filename="deterministic.pdf", media_type="application/pdf", byte_size=len(content), uploader_id=partner.id)
    session.add_all([WorkpaperVersion(workpaper_id=workpaper.id, version_number=1, status="approved", payload_json={"amount": 1250.5}, prepared_by_user_id=partner.id), evidence_version])
    session.flush()
    pack = AuditPackService(session).build(row.id, actor=partner)
    evidence = [evidence_version]
    first = {kind: export_audit_pack(pack, kind, evidence) for kind in ("pdf", "xlsx", "zip")}
    time.sleep(1.05)
    second = {kind: export_audit_pack(pack, kind, evidence) for kind in ("pdf", "xlsx", "zip")}
    assert first == second
    for artifact in first.values():
        assert pack.manifest_sha256.encode() in artifact
    with zipfile.ZipFile(io.BytesIO(first["zip"])) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["audit_pack_manifest_sha256"] == pack.manifest_sha256
        assert manifest["audit_pack_manifest"] == pack.manifest_json


def test_locked_pack_pdf_is_extractable_with_large_manifest(session, engagement):
    row, partner, _ = engagement
    workpaper = Workpaper(organization_id=row.organization_id, engagement_id=row.id, entity_id=row.entity_id, workpaper_type="engagement_planning", name="Planning", status="approved", version=1, prepared_by_user_id=partner.id)
    evidence_file = EvidenceFile(organization_id=row.organization_id, engagement_id=row.id, name="support.pdf", created_by_user_id=partner.id)
    session.add_all([workpaper, evidence_file])
    session.flush()
    session.add_all([
        WorkpaperVersion(workpaper_id=workpaper.id, version_number=1, status="approved", payload_json={"long_lineage": "source-" * 5000}, prepared_by_user_id=partner.id),
        EvidenceVersion(organization_id=row.organization_id, engagement_id=row.id, evidence_file_id=evidence_file.id, version_number=1, storage_key="support.pdf", content_sha256="a" * 64, original_filename="support.pdf", media_type="application/pdf", byte_size=1, uploader_id=partner.id),
    ])
    session.flush()
    service = AuditPackService(session)
    pack = service.build(row.id, actor=partner)
    service.set_opinion(pack.id, actor=partner, opinion_type="qualified", udin={"udin": "24123456ABCDEF1234"})
    service.approve(pack.id, actor=partner)
    service.issue(pack.id, actor=partner)
    service.lock(pack.id, actor=partner)
    first_pdf = export_audit_pack(pack, "pdf")
    second_pdf = export_audit_pack(pack, "pdf")
    assert first_pdf == second_pdf
    reader = PdfReader(io.BytesIO(first_pdf))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert text
    assert len(reader.pages) > 1
    assert pack.manifest_sha256 in text

def _setup_valid_pack(session, row, partner):
    workpaper = Workpaper(organization_id=row.organization_id, engagement_id=row.id, entity_id=row.entity_id, workpaper_type="engagement_planning", name="Planning", status="approved", version=1, prepared_by_user_id=partner.id)
    evidence_file = EvidenceFile(organization_id=row.organization_id, engagement_id=row.id, name="support.pdf", created_by_user_id=partner.id)
    session.add_all([workpaper, evidence_file])
    session.flush()
    session.add_all([
        WorkpaperVersion(workpaper_id=workpaper.id, version_number=1, status="approved", payload_json={"amount": 1250.5}, prepared_by_user_id=partner.id),
        EvidenceVersion(organization_id=row.organization_id, engagement_id=row.id, evidence_file_id=evidence_file.id, version_number=1, storage_key="support.pdf", content_sha256="a" * 64, original_filename="support.pdf", media_type="application/pdf", byte_size=1, uploader_id=partner.id),
    ])
    session.flush()

def test_export_rejects_missing_or_malformed_udin_on_issued_pack(session, engagement):
    row, partner, _ = engagement
    _setup_valid_pack(session, row, partner)
    service = AuditPackService(session)
    pack = service.build(row.id, actor=partner)
    service.set_opinion(pack.id, actor=partner, opinion_type="unmodified", udin={"udin": "INVALID"})
    service.approve(pack.id, actor=partner)
    service.issue(pack.id, actor=partner)
    
    with pytest.raises(ValueError, match="UDIN is missing or malformed"):
        export_audit_pack(pack, "pdf")

    # Fix it with a valid 18-character alphanumeric UDIN
    pack._allow_transition = True
    pack.status = "draft"
    service.set_opinion(pack.id, actor=partner, opinion_type="unmodified", udin={"udin": "24123456ABCDEF1234"})
    service.approve(pack.id, actor=partner)
    service.issue(pack.id, actor=partner)
    
    # Should not raise
    export_audit_pack(pack, "pdf")


def test_udin_persists_through_exports(session, engagement, monkeypatch, tmp_path):
    row, partner, _ = engagement
    _setup_valid_pack(session, row, partner)
    monkeypatch.setenv("EVIDENCE_STORAGE_ROOT", str(tmp_path))
    service = AuditPackService(session)
    pack = service.build(row.id, actor=partner)
    
    valid_udin = "24123456ABCDEF1234"
    service.set_opinion(pack.id, actor=partner, opinion_type="unmodified", udin={"udin": valid_udin})
    service.approve(pack.id, actor=partner)
    service.issue(pack.id, actor=partner)
    
    # Test PDF
    pdf_bytes = export_audit_pack(pack, "pdf")
    assert valid_udin.encode() in pdf_bytes
    
    # Test XLSX
    xlsx_bytes = export_audit_pack(pack, "xlsx")
    assert load_workbook(io.BytesIO(xlsx_bytes), data_only=True).sheetnames
    assert len(xlsx_bytes) > 0
    
    # Test ZIP
    zip_bytes = export_audit_pack(pack, "zip")
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
        assert "manifest.json" in archive.namelist()
        manifest = json.loads(archive.read("manifest.json"))
        assert "udin" in manifest.get("audit_pack_manifest", {}).get("udin_metadata", {})
        assert manifest["audit_pack_manifest"]["udin_metadata"]["udin"] == valid_udin



def test_admin_can_sign_a_pack_and_non_senior_roles_cannot(session, engagement):
    row, partner, manager = engagement
    admin = User(organization_id=row.organization_id, email="pack-admin@example.com", role="admin")
    session.add(admin)
    session.flush()
    service = AuditPackService(session)
    pack = service.build(row.id, actor=partner)

    for step in (
        lambda: service.set_opinion(pack.id, actor=manager, opinion_type="unmodified"),
        lambda: service.approve(pack.id, actor=manager),
        lambda: service.issue(pack.id, actor=manager),
        lambda: service.lock(pack.id, actor=manager),
    ):
        with pytest.raises(HTTPException) as refused:
            step()
        assert refused.value.status_code == 403

    authored = service.set_opinion(pack.id, actor=admin, opinion_type="unmodified")
    assert authored.opinion_type == "unmodified"
    # Past the role check the admin meets the normal workflow rules, not a 403.
    with pytest.raises(ValueError):
        service.issue(pack.id, actor=admin)
    with pytest.raises(ValueError):
        service.lock(pack.id, actor=admin)


def test_issue_before_approval_does_not_name_a_role_only_one_of_the_signers_has(session, engagement):
    row, _, _ = engagement
    admin = User(organization_id=row.organization_id, email="pack-admin-msg@example.com", role="admin")
    session.add(admin)
    session.flush()
    service = AuditPackService(session)
    pack = service.build(row.id, actor=admin)
    with pytest.raises(ValueError, match="Partner or admin approval is required before issuance"):
        service.issue(pack.id, actor=admin)


def test_discarded_reconciliation_stays_in_the_pack_lineage_without_blocking_it(session, engagement):
    from app.audit.reconciliations import Reconciliation

    row, partner, _ = engagement
    kept = Reconciliation(organization_id=row.organization_id, engagement_id=row.id, entity_id=row.entity_id, kind="gst_2b_purchases", status="exceptions")
    discarded = Reconciliation(organization_id=row.organization_id, engagement_id=row.id, entity_id=row.entity_id, kind="gst_2b_purchases", status="discarded", discard_reason="No books")
    session.add_all([kept, discarded])
    session.flush()
    pack = AuditPackService(session).build(row.id, actor=partner)
    assert f"reconciliation_not_approved:{kept.id}" in pack.blocking_reasons_json
    assert f"reconciliation_not_approved:{discarded.id}" not in pack.blocking_reasons_json
    assert {item["id"]: item["status"] for item in pack.sections_json["reconciliations"]} == {kept.id: "exceptions", discarded.id: "discarded"}
