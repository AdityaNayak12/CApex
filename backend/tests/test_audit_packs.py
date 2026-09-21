import hashlib
import io
import json
import zipfile
from datetime import date
from decimal import Decimal

import pytest
from openpyxl import load_workbook
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.audit.controls import ControlService, ReviewPoint
from app.audit.evidence import EvidenceFile, EvidenceVersion
from app.audit.packs import AuditPack, AuditPackService, export_audit_pack
from app.audit.planning import Engagement
from app.audit.workpapers import Workpaper, WorkpaperVersion
from app.db.base import Base
from app.db.models import Entity, Organization, User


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


def test_partner_can_approve_then_issue_with_explicit_opinion(session, engagement):
    row, partner, _ = engagement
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
    service.set_opinion(pack.id, actor=partner, opinion_type="qualified", metadata={"basis": "Partner-authored"})
    assert pack.completeness_status == "complete"
    assert pack.sections_json["opinion"] == {"type": "qualified", "metadata": {"basis": "Partner-authored"}}
    approved = service.approve(pack.id, actor=partner)
    assert approved.partner_approved_at is not None
    issued = service.issue(pack.id, actor=partner)
    assert issued.status == "issued"
    assert issued.opinion_type == "qualified"
    service.lock(pack.id, actor=partner)
    assert issued.status == "locked"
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
    assert any(cell.value == 1250.5 for row_cells in workbook.active.iter_rows() for cell in row_cells)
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
