"""Versioned, source-backed final audit packs."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Mapping

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, UniqueConstraint, event, func, inspect, select, text
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.audit.activity import append_activity, require_role
from app.audit.controls import Control, ControlDeficiency, ControlQuestionnaire, ControlTest, ReviewPoint
from app.audit.evidence import EvidenceFile, EvidenceLink, EvidenceVersion
from app.audit.exports import export_evidence_zip, export_pdf, export_xlsx
from app.audit.findings import reviewable_finding
from app.audit.next_steps import next_steps
from app.audit.planning import Engagement
from app.audit.reconciliations import Reconciliation, ReconciliationException, ReconciliationMatch, ReconciliationSource
from app.audit.workpapers import Workpaper
from app.db.base import Base, lock_row
from app.db.models import AuditActivity, AuditException, User
from app.clock import utcnow


PACK_STATES = ("draft", "approved", "issued", "locked")
PACK_PROTECTED_STATES = {"approved", "issued", "locked"}
PACK_WRITE_ROLES = ("admin", "partner", "manager", "preparer")
# Same roles that approve and lock an engagement, so a firm whose only senior user is its admin can still issue a pack.
PACK_SIGN_ROLES = ("admin", "partner")


def _json_safe(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        # Keep report amounts numeric for XLSX export; JSON has no Decimal type.
        return float(value)
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    return value


def _hash_manifest(manifest: Mapping[str, Any]) -> str:
    encoded = json.dumps(_json_safe(manifest), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(encoded).hexdigest()


class AuditPack(Base):
    __tablename__ = "audit_packs"
    __table_args__ = (UniqueConstraint("engagement_id", "version", name="uq_audit_pack_engagement_version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft", server_default="draft", index=True)
    completeness_status: Mapped[str] = mapped_column(String(20), nullable=False, default="incomplete", server_default="incomplete", index=True)
    missing_inputs_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    blocking_reasons_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    unresolved_items_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    evidence_index_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    source_dataset_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    source_references_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    professional_references_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    audit_trail_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    review_status_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    signoff_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    sections_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    manifest_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    opinion_type: Mapped[str | None] = mapped_column(String(80), nullable=True)
    opinion_metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    sa700_metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    sa705_metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    sa706_metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    udin_metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    partner_approved_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    partner_approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    issued_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    locked_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())

    @property
    def missing_inputs(self) -> list[Any]: return self.missing_inputs_json or []
    @property
    def blocking_reasons(self) -> list[Any]: return self.blocking_reasons_json or []
    @property
    def unresolved_items(self) -> list[Any]: return self.unresolved_items_json or []
    @property
    def evidence_index(self) -> list[Any]: return self.evidence_index_json or []
    @property
    def source_references(self) -> dict[str, Any]: return self.source_references_json or {}
    @property
    def professional_references(self) -> list[Any]: return self.professional_references_json or []
    @property
    def audit_trail(self) -> list[Any]: return self.audit_trail_json or []
    @property
    def review_status(self) -> dict[str, Any]: return self.review_status_json or {}
    @property
    def sections(self) -> dict[str, Any]: return self.sections_json or {}
    @property
    def manifest(self) -> dict[str, Any]: return self.manifest_json or {}
    @property
    def content_sha256(self) -> str: return self.manifest_sha256


def _is_audit_pack_mapper(mapper: Any) -> bool:
    return getattr(mapper, "class_", mapper) is AuditPack


def _install_bulk_pack_guards() -> None:
    if getattr(Session, "_audit_pack_bulk_guards_installed", False):
        return
    original_update = Session.bulk_update_mappings
    original_insert = Session.bulk_insert_mappings

    def guarded_update(self: Session, mapper: Any, mappings: list[dict[str, Any]], *args: Any, **kwargs: Any):
        if _is_audit_pack_mapper(mapper):
            raise ValueError("bulk audit-pack DML is forbidden; use the sanctioned service transition")
        return original_update(self, mapper, mappings, *args, **kwargs)

    def guarded_insert(self: Session, mapper: Any, mappings: list[dict[str, Any]], *args: Any, **kwargs: Any):
        if _is_audit_pack_mapper(mapper):
            raise ValueError("bulk audit-pack inserts are forbidden; use the sanctioned draft service flow")
        return original_insert(self, mapper, mappings, *args, **kwargs)

    Session.bulk_update_mappings = guarded_update  # type: ignore[method-assign]
    Session.bulk_insert_mappings = guarded_insert  # type: ignore[method-assign]
    Session._audit_pack_bulk_guards_installed = True


_install_bulk_pack_guards()


def _actor(db: Session, actor: User | int | None) -> User:
    row = db.get(User, actor) if isinstance(actor, int) else actor
    if row is None:
        raise ValueError("Actor is required")
    return row


def _engagement(db: Session, engagement_id: int, actor: User) -> Engagement:
    # Locked so concurrent builds can't both read the same max(version).
    row = lock_row(db, Engagement, engagement_id, Engagement.organization_id == actor.organization_id)
    if row is None:
        raise ValueError("Engagement not found")
    return row


def _activity_item(row: AuditActivity) -> dict[str, Any]:
    return {
        "id": row.id,
        "action": row.action,
        "object_type": row.object_type,
        "object_id": row.object_id,
        "actor_id": row.actor_id,
        "organization_id": row.organization_id,
        "entity_id": row.entity_id,
        "engagement_id": row.engagement_id,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "metadata": row.metadata_json or {},
    }


def _finding_item(row: AuditException) -> dict[str, Any]:
    return {
        "id": row.id,
        "status": row.status,
        "severity": row.severity,
        "rule_id": row.rule_id,
        "rule_version": row.rule_version,
        "fingerprint": row.fingerprint,
        "message": row.message,
        "explanation": row.explanation,
        "suggested_action": next_steps(row)[0],
        "professional_reference": row.professional_reference,
        "journal_entry_id": row.journal_entry_id,
        "account_refs": row.account_refs or [],
        "journal_refs": row.journal_refs or [],
        "source_reference": row.source_reference or {},
        "evidence_reference": row.evidence_reference or {},
        "resolution_metadata": row.resolution_metadata or {},
    }


def _workpaper_item(row: Workpaper) -> dict[str, Any]:
    version = max(row.versions, key=lambda item: (item.version_number, item.id)) if row.versions else None
    return {
        "id": row.id, "workpaper_type": row.workpaper_type, "status": row.status, "version": row.version,
        "version_id": version.id if version else None, "version_number": version.version_number if version else None,
        "prepared_by_user_id": version.prepared_by_user_id if version else row.prepared_by_user_id,
        "reviewed_by_user_id": version.reviewed_by_user_id if version else row.reviewed_by_user_id,
        "payload": version.payload_json if version else {},
        "source_dataset_fingerprint": version.source_dataset_fingerprint if version else None,
        "source_references": version.source_references if version else {},
        "professional_references": version.professional_references if version else [],
    }


class AuditPackService:
    def __init__(self, db: Session, actor: User | int | None = None):
        self.db, self.actor = db, actor

    def _actor(self, actor: User | int | None = None) -> User:
        return _actor(self.db, actor if actor is not None else self.actor)

    def _pack(self, pack_id: int, actor: User | int | None = None) -> tuple[AuditPack, User]:
        user = self._actor(actor)
        pack = lock_row(self.db, AuditPack, pack_id, AuditPack.organization_id == user.organization_id)
        if pack is None:
            raise ValueError("Audit pack not found")
        return pack, user

    def _refresh_manifest(self, pack: AuditPack) -> None:
        pack.manifest_json = _json_safe({
            "pack_id": pack.id,
            "organization_id": pack.organization_id,
            "engagement_id": pack.engagement_id,
            "entity_id": pack.entity_id,
            "version": pack.version,
            "status": pack.status,
            "sections": pack.sections_json,
            "missing_inputs": pack.missing_inputs_json,
            "blocking_reasons": pack.blocking_reasons_json,
            "unresolved_items": pack.unresolved_items_json,
            "evidence_index": pack.evidence_index_json,
            "source_dataset_fingerprint": pack.source_dataset_fingerprint,
            "source_references": pack.source_references_json,
            "professional_references": pack.professional_references_json,
            "audit_trail": pack.audit_trail_json,
            "review_status": pack.review_status_json,
            "signoff": pack.signoff_json,
            "udin_metadata": pack.udin_metadata_json,
            "opinion_type": pack.opinion_type,
            "opinion_metadata": pack.opinion_metadata_json,
            "sa_700": pack.sa700_metadata_json,
            "sa_705": pack.sa705_metadata_json,
            "sa_706": pack.sa706_metadata_json,
        })
        pack.manifest_sha256 = _hash_manifest(pack.manifest_json)

    @staticmethod
    def _sync_sections(pack: AuditPack) -> None:
        pack.sections_json = {
            **(pack.sections_json or {}),
            "opinion": {"type": pack.opinion_type, "metadata": pack.opinion_metadata_json or {}},
            "sa_700": pack.sa700_metadata_json or {},
            "sa_705": pack.sa705_metadata_json or {},
            "sa_706": pack.sa706_metadata_json or {},
            "udin": pack.udin_metadata_json or {},
            "signoff": pack.signoff_json or {},
        }

    def _authorize_transition(self, pack: AuditPack, transition: str) -> None:
        """Give the database guard a one-statement transition capability."""
        connection = self.db.connection()
        if not inspect(connection).has_table("audit_pack_transition_tokens"):
            return
        self.db.execute(text("DELETE FROM audit_pack_transition_tokens WHERE pack_id = :pack_id"), {"pack_id": pack.id})
        self.db.execute(
            text("INSERT INTO audit_pack_transition_tokens (pack_id, transition) VALUES (:pack_id, :transition)"),
            {"pack_id": pack.id, "transition": transition},
        )

    def _collect(self, engagement: Engagement) -> dict[str, Any]:
        workpapers = self.db.scalars(select(Workpaper).where(Workpaper.organization_id == engagement.organization_id, Workpaper.engagement_id == engagement.id, Workpaper.entity_id == engagement.entity_id).order_by(Workpaper.id)).all()
        for row in workpapers: row.versions
        evidence_files = self.db.scalars(select(EvidenceFile).where(EvidenceFile.organization_id == engagement.organization_id, EvidenceFile.engagement_id == engagement.id).order_by(EvidenceFile.id)).all()
        evidence_index = [
            {"file_id": file.id, "version_id": version.id, "name": file.name, "filename": version.original_filename, "media_type": version.media_type, "byte_size": version.byte_size, "version_number": version.version_number, "content_sha256": version.content_sha256}
            for file in evidence_files
            for version in sorted(file.versions, key=lambda item: (item.version_number, item.id))
            if version.organization_id == engagement.organization_id and version.engagement_id == engagement.id
        ]
        finding_query = select(AuditException).where(AuditException.engagement_id == engagement.id, AuditException.entity_id == engagement.entity_id, reviewable_finding())
        if engagement.period_start is not None:
            finding_query = finding_query.where(AuditException.period_start == engagement.period_start)
        if engagement.period_end is not None:
            finding_query = finding_query.where(AuditException.period_end == engagement.period_end)
        findings = self.db.scalars(finding_query.order_by(AuditException.id)).all()
        unresolved_findings = [item for item in findings if str(item.status).lower() not in {"resolved", "accepted_risk", "false_positive", "cleared", "reviewed"}]
        review_points = self.db.scalars(select(ReviewPoint).where(ReviewPoint.organization_id == engagement.organization_id, ReviewPoint.engagement_id == engagement.id).order_by(ReviewPoint.id)).all()
        unresolved_review = [item for item in review_points if item.status not in {"resolved", "waived"}]
        blocking_review = [item for item in unresolved_review if item.blocking]
        reconciliations = self.db.scalars(select(Reconciliation).where(Reconciliation.organization_id == engagement.organization_id, Reconciliation.engagement_id == engagement.id, Reconciliation.entity_id == engagement.entity_id).order_by(Reconciliation.id)).all()
        # Discarded ones stay in the lineage for traceability but do not block the pack.
        unresolved_reconciliations = [item for item in reconciliations if item.status not in {"approved", "discarded"}]
        questionnaires = self.db.scalars(select(ControlQuestionnaire).where(ControlQuestionnaire.organization_id == engagement.organization_id, ControlQuestionnaire.engagement_id == engagement.id).order_by(ControlQuestionnaire.id)).all()
        controls = self.db.scalars(select(Control).where(Control.organization_id == engagement.organization_id, Control.engagement_id == engagement.id).order_by(Control.id)).all()
        control_tests = self.db.scalars(select(ControlTest).where(ControlTest.organization_id == engagement.organization_id, ControlTest.engagement_id == engagement.id).order_by(ControlTest.id)).all()
        deficiencies = self.db.scalars(select(ControlDeficiency).where(ControlDeficiency.organization_id == engagement.organization_id, ControlDeficiency.engagement_id == engagement.id).order_by(ControlDeficiency.id)).all()
        controls_by_questionnaire: dict[int, list[dict[str, Any]]] = {}
        tests_by_control: dict[int, list[dict[str, Any]]] = {}
        deficiencies_by_control: dict[int, list[dict[str, Any]]] = {}
        for test in control_tests:
            tests_by_control.setdefault(test.control_id, []).append({"id": test.id, "procedure": test.procedure, "result": test.result, "sample_size": test.sample_size, "evidence_reference": test.evidence_reference or {}, "notes": test.notes, "tested_by_user_id": test.tested_by_user_id, "tested_at": test.tested_at})
        for deficiency in deficiencies:
            deficiencies_by_control.setdefault(deficiency.control_id, []).append({"id": deficiency.id, "title": deficiency.title, "description": deficiency.description, "severity": deficiency.severity, "status": deficiency.status, "remediation_plan": deficiency.remediation_plan, "owner_user_id": deficiency.owner_user_id, "due_date": deficiency.due_date, "resolved_by_user_id": deficiency.resolved_by_user_id, "resolved_at": deficiency.resolved_at})
        for control in controls:
            controls_by_questionnaire.setdefault(control.questionnaire_id, []).append({"id": control.id, "code": control.code, "title": control.title, "description": control.description, "risk": control.risk, "assertion": control.assertion, "frequency": control.frequency, "owner_user_id": control.owner_user_id, "status": control.status, "tests": tests_by_control.get(control.id, []), "deficiencies": deficiencies_by_control.get(control.id, [])})
        control_items = [{"id": questionnaire.id, "title": questionnaire.title, "status": questionnaire.status, "owner_user_id": questionnaire.owner_user_id, "controls": controls_by_questionnaire.get(questionnaire.id, [])} for questionnaire in questionnaires]
        open_deficiencies = [item for item in deficiencies if item.status not in {"remediated", "accepted", "closed"}]
        material_deficiencies = [item for item in open_deficiencies if str(item.severity).lower() in {"critical", "high", "major", "significant", "material"}]
        unresolved_control_tests = [item for item in control_tests if item.result not in {"passed", "not_applicable"}]
        controls_section = {"questionnaires": control_items, "controls": [{"id": item.id, "code": item.code, "title": item.title, "status": item.status} for item in controls], "tests": [item for values in tests_by_control.values() for item in values], "deficiencies": [item for values in deficiencies_by_control.values() for item in values], "status_counts": {"questionnaires": dict(sorted(Counter(item.status for item in questionnaires).items())), "controls": dict(sorted(Counter(item.status for item in controls).items())), "tests": dict(sorted(Counter(item.result for item in control_tests).items())), "deficiencies": dict(sorted(Counter(item.status for item in deficiencies).items()))}}
        audit_rows = self.db.scalars(select(AuditActivity).where(AuditActivity.organization_id == engagement.organization_id, AuditActivity.engagement_id == engagement.id).order_by(AuditActivity.id)).all()
        finding_lineage: dict[str, list[dict[str, Any]]] = {}
        if findings:
            links = self.db.scalars(select(EvidenceLink).where(EvidenceLink.organization_id == engagement.organization_id, EvidenceLink.engagement_id == engagement.id, EvidenceLink.target_type == "exception", EvidenceLink.target_id.in_([item.id for item in findings]))).all()
            for link in links:
                versions = self.db.scalars(select(EvidenceVersion).where(EvidenceVersion.evidence_file_id == link.evidence_file_id, EvidenceVersion.organization_id == engagement.organization_id, EvidenceVersion.engagement_id == engagement.id).order_by(EvidenceVersion.version_number)).all()
                finding_lineage.setdefault(str(link.target_id), []).append({"evidence_link_id": link.id, "evidence_file_id": link.evidence_file_id, "versions": [{"version_id": version.id, "content_sha256": version.content_sha256} for version in versions]})
        reconciliation_lineage: dict[str, Any] = {}
        for recon in reconciliations:
            sources = self.db.scalars(select(ReconciliationSource).where(ReconciliationSource.reconciliation_id == recon.id).order_by(ReconciliationSource.id)).all()
            matches = self.db.scalars(select(ReconciliationMatch).where(ReconciliationMatch.reconciliation_id == recon.id).order_by(ReconciliationMatch.id)).all()
            exceptions = self.db.scalars(select(ReconciliationException).where(ReconciliationException.reconciliation_id == recon.id).order_by(ReconciliationException.id)).all()
            reconciliation_lineage[str(recon.id)] = {"sources": [{"id": source.id, "sha256": source.content_sha256, "row_ids": [str(item.get("row_id")) for item in source.rows or []]} for source in sources], "matches": [{"id": item.id, "source_row_ids": item.source_row_ids or [], "book_row_ids": item.book_row_ids or [], "journal_line_id": item.journal_line_id} for item in matches], "exceptions": [{"id": item.id, "source_row_ids": item.source_row_ids or [], "book_row_ids": item.book_row_ids or [], "journal_line_id": item.journal_line_id, "resolution": item.resolution, "status": item.status} for item in exceptions]}
        workpaper_items = [_workpaper_item(item) for item in workpapers]
        fingerprints = sorted({item["source_dataset_fingerprint"] for item in workpaper_items if item["source_dataset_fingerprint"]})
        source_references = {
            "engagement": {"id": engagement.id, "entity_id": engagement.entity_id, "period_start": engagement.period_start, "period_end": engagement.period_end, "rule_pack": engagement.rule_pack_snapshot},
            "workpapers": {str(item["id"]): item["source_references"] for item in workpaper_items if item["source_references"]},
            "findings": {str(item.id): {"source_reference": item.source_reference or {}, "evidence_reference": item.evidence_reference or {}, "evidence_links": finding_lineage.get(str(item.id), [])} for item in findings},
            "reconciliations": {str(item.id): {"kind": item.kind, "input_fingerprint": item.input_fingerprint, **reconciliation_lineage.get(str(item.id), {})} for item in reconciliations},
            "evidence": [{"file_id": item["file_id"], "version_id": item["version_id"], "content_sha256": item["content_sha256"]} for item in evidence_index],
            "controls": {"questionnaires": [item.id for item in questionnaires], "controls": [item.id for item in controls], "tests": {str(item.id): item.evidence_reference or {} for item in control_tests}, "deficiencies": [item.id for item in deficiencies]},
            "dataset_fingerprints": fingerprints,
        }
        professional_references = sorted({reference for item in workpaper_items for reference in item["professional_references"]} | {item.professional_reference for item in findings if item.professional_reference})
        unresolved_items = ([{"kind": "finding", **_finding_item(item)} for item in unresolved_findings]
            + [{"kind": "review_point", "id": item.id, "status": item.status, "title": item.title, "blocking": item.blocking} for item in unresolved_review]
            + [{"kind": "reconciliation", "id": item.id, "status": item.status, "kind_name": item.kind} for item in unresolved_reconciliations]
            + [{"kind": "control_deficiency", "id": item.id, "control_id": item.control_id, "status": item.status, "severity": item.severity, "title": item.title} for item in open_deficiencies]
            + [{"kind": "control_test", "id": item.id, "control_id": item.control_id, "result": item.result} for item in unresolved_control_tests])
        missing_inputs = (["workpapers"] if not workpapers else []) + (["evidence_index"] if not evidence_index else [])
        blocking_reasons = (["engagement_not_approved"] if engagement.status not in {"approved", "locked"} else [])
        blocking_reasons += [f"missing_input:{item}" for item in missing_inputs]
        blocking_reasons += [f"blocking_review_point:{item.id}" for item in blocking_review]
        blocking_reasons += [f"unresolved_finding:{item.id}" for item in unresolved_findings]
        blocking_reasons += [f"reconciliation_not_approved:{item.id}" for item in unresolved_reconciliations]
        blocking_reasons += [f"workpaper_not_final:{item['id']}" for item in workpaper_items if item["status"] not in {"approved", "issued", "locked"}]
        blocking_reasons += [f"unresolved_material_control_deficiency:{item.id}" for item in material_deficiencies]
        blocking_reasons += [f"unresolved_control_deficiency:{item.id}" for item in open_deficiencies if item not in material_deficiencies]
        blocking_reasons += [f"control_test_not_complete:{item.id}" for item in unresolved_control_tests]
        review_status = {"review_point_count": len(review_points), "open_review_point_count": len(unresolved_review), "blocking_review_point_count": len(blocking_review), "finding_count": len(findings), "unresolved_finding_count": len(unresolved_findings), "finding_status_counts": dict(sorted(Counter(item.status for item in findings).items())), "reconciliation_count": len(reconciliations), "unapproved_reconciliation_count": len(unresolved_reconciliations), "workpaper_status_counts": dict(sorted(Counter(item["status"] for item in workpaper_items).items())), "questionnaire_count": len(questionnaires), "control_count": len(controls), "control_test_count": len(control_tests), "control_test_not_complete_count": len(unresolved_control_tests), "control_deficiency_count": len(deficiencies), "open_control_deficiency_count": len(open_deficiencies), "material_open_control_deficiency_count": len(material_deficiencies)}
        letter = engagement.letter_metadata or {}
        sections = {
            "findings": [_finding_item(item) for item in findings], "exceptions": [_finding_item(item) for item in findings],
            "misstatements": letter.get("misstatements", {"status": "not_provided"}), "management_letter": letter.get("management_letter", {"status": "not_provided"}), "form_3cd": letter.get("form_3cd", {"status": "not_provided"}),
            "schedule_iii": [item for item in workpaper_items if str(item["workpaper_type"]).startswith("schedule_iii")],
            "reconciliations": [{"id": item.id, "kind": item.kind, "status": item.status, "source_total": item.source_total, "matched_total": item.matched_total, "exception_total": item.exception_total} for item in reconciliations],
            "workpapers": workpaper_items, "evidence_index": evidence_index, "review_status": review_status,
            "controls": controls_section,
            "signoff": {"engagement_status": engagement.status, "approved_by_user_id": engagement.approved_by_user_id, "locked_by_user_id": engagement.locked_by_user_id},
            "udin": letter.get("udin", {}), "sa_700": letter.get("sa_700", {}), "sa_705": letter.get("sa_705", {}), "sa_706": letter.get("sa_706", {}),
        }
        dataset_fingerprint = fingerprints[0] if len(fingerprints) == 1 else (_hash_manifest({"fingerprints": fingerprints}) if fingerprints else None)
        return {"workpapers": workpapers, "evidence_index": evidence_index, "missing_inputs": missing_inputs, "blocking_reasons": blocking_reasons, "unresolved_items": unresolved_items, "review_status": review_status, "sections": _json_safe(sections), "source_references": _json_safe(source_references), "professional_references": professional_references, "source_dataset_fingerprint": dataset_fingerprint, "audit_trail": [_activity_item(item) for item in audit_rows]}

    def build(self, engagement_id: int, actor: User | int | None = None) -> AuditPack:
        user = self._actor(actor)
        engagement = _engagement(self.db, engagement_id, user)
        require_role(user, *PACK_WRITE_ROLES)
        data = self._collect(engagement)
        version = (self.db.scalar(select(func.max(AuditPack.version)).where(AuditPack.organization_id == user.organization_id, AuditPack.engagement_id == engagement.id)) or 0) + 1
        blocking_reasons = [*data["blocking_reasons"], "opinion_not_authored"]
        completeness = "complete" if not data["missing_inputs"] and not blocking_reasons else "incomplete"
        pack = AuditPack(
            organization_id=engagement.organization_id, engagement_id=engagement.id, entity_id=engagement.entity_id, version=version,
            status="draft", completeness_status=completeness, missing_inputs_json=data["missing_inputs"], blocking_reasons_json=blocking_reasons, unresolved_items_json=data["unresolved_items"], evidence_index_json=data["evidence_index"], source_dataset_fingerprint=data["source_dataset_fingerprint"], source_references_json=data["source_references"], professional_references_json=data["professional_references"], audit_trail_json=data["audit_trail"], review_status_json=data["review_status"], signoff_json={"status": "draft"}, sections_json=data["sections"], manifest_json={}, manifest_sha256="0" * 64, created_by_user_id=user.id,
        )
        self.db.add(pack)
        self.db.flush()
        self._sync_sections(pack)
        generated = append_activity(self.db, actor_id=user.id, organization_id=engagement.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="audit_pack.generated", object_type="audit_pack", object_id=pack.id, metadata={"version": pack.version, "completeness_status": pack.completeness_status})
        pack.audit_trail_json = [*data["audit_trail"], _activity_item(generated)]
        self._refresh_manifest(pack)
        self.db.flush()
        return pack

    def set_opinion(self, pack_id: int, *, actor: User | int | None = None, opinion_type: str, metadata: Mapping[str, Any] | None = None, sa700: Mapping[str, Any] | None = None, sa705: Mapping[str, Any] | None = None, sa706: Mapping[str, Any] | None = None, udin: Mapping[str, Any] | None = None) -> AuditPack:
        pack, user = self._pack(pack_id, actor)
        require_role(user, *PACK_SIGN_ROLES)
        if pack.status != "draft":
            raise ValueError("Approved or issued audit packs are immutable")
        if not opinion_type.strip():
            raise ValueError("Opinion type is required")
        pack.opinion_type = opinion_type.strip()
        pack.blocking_reasons_json = [reason for reason in (pack.blocking_reasons_json or []) if reason != "opinion_not_authored"]
        pack.completeness_status = "complete" if not pack.missing_inputs_json and not pack.blocking_reasons_json else "incomplete"
        pack.opinion_metadata_json = _json_safe(dict(metadata or {}))
        pack.sa700_metadata_json = _json_safe(dict(sa700 or {}))
        pack.sa705_metadata_json = _json_safe(dict(sa705 or {}))
        pack.sa706_metadata_json = _json_safe(dict(sa706 or {}))
        pack.udin_metadata_json = _json_safe(dict(udin or {}))
        self._sync_sections(pack)
        activity = append_activity(self.db, actor_id=user.id, organization_id=pack.organization_id, entity_id=pack.entity_id, engagement_id=pack.engagement_id, action="audit_pack.opinion_updated", object_type="audit_pack", object_id=pack.id, metadata={"version": pack.version, "opinion_type": pack.opinion_type})
        pack.audit_trail_json = [*(pack.audit_trail_json or []), _activity_item(activity)]
        self._refresh_manifest(pack)
        self.db.flush()
        return pack

    def approve(self, pack_id: int, *, actor: User | int | None = None) -> AuditPack:
        pack, user = self._pack(pack_id, actor)
        require_role(user, *PACK_SIGN_ROLES)
        if pack.status != "draft":
            raise ValueError("Audit pack is not in draft")
        if pack.completeness_status != "complete":
            raise ValueError("Audit pack is incomplete: " + ", ".join(pack.blocking_reasons_json or pack.missing_inputs_json))
        activity = append_activity(self.db, actor_id=user.id, organization_id=pack.organization_id, entity_id=pack.entity_id, engagement_id=pack.engagement_id, action="audit_pack.approved", object_type="audit_pack", object_id=pack.id, metadata={"version": pack.version})
        pack._allow_transition = True
        pack.status = "approved"
        pack.partner_approved_by_user_id = user.id
        pack.partner_approved_at = utcnow()
        pack.signoff_json = {"status": "approved", "partner_user_id": user.id, "approved_at": pack.partner_approved_at.isoformat() if pack.partner_approved_at else None}
        self._sync_sections(pack)
        pack.audit_trail_json = [*(pack.audit_trail_json or []), _activity_item(activity)]
        self._refresh_manifest(pack)
        self._authorize_transition(pack, "draft->approved")
        self.db.flush()
        return pack

    def issue(self, pack_id: int, *, actor: User | int | None = None) -> AuditPack:
        pack, user = self._pack(pack_id, actor)
        require_role(user, *PACK_SIGN_ROLES)
        if pack.status != "approved" or pack.partner_approved_at is None:
            raise ValueError("Partner or admin approval is required before issuance")
        if pack.opinion_type is None:
            raise ValueError("An authored opinion is required before issuance")
        activity = append_activity(self.db, actor_id=user.id, organization_id=pack.organization_id, entity_id=pack.entity_id, engagement_id=pack.engagement_id, action="audit_pack.issued", object_type="audit_pack", object_id=pack.id, metadata={"version": pack.version, "opinion_type": pack.opinion_type})
        pack._allow_transition = True
        pack.status = "issued"
        pack.issued_by_user_id = user.id
        pack.issued_at = utcnow()
        pack.signoff_json = {**(pack.signoff_json or {}), "status": "issued", "issued_by_user_id": user.id, "issued_at": pack.issued_at.isoformat() if pack.issued_at else None}
        self._sync_sections(pack)
        pack.audit_trail_json = [*(pack.audit_trail_json or []), _activity_item(activity)]
        self._refresh_manifest(pack)
        self._authorize_transition(pack, "approved->issued")
        self.db.flush()
        return pack

    def lock(self, pack_id: int, *, actor: User | int | None = None) -> AuditPack:
        pack, user = self._pack(pack_id, actor)
        require_role(user, *PACK_SIGN_ROLES)
        if pack.status != "issued":
            raise ValueError("Issued audit pack is required before lock")
        activity = append_activity(self.db, actor_id=user.id, organization_id=pack.organization_id, entity_id=pack.entity_id, engagement_id=pack.engagement_id, action="audit_pack.locked", object_type="audit_pack", object_id=pack.id, metadata={"version": pack.version})
        pack._allow_transition = True
        pack.status = "locked"
        pack.locked_by_user_id = user.id
        pack.locked_at = utcnow()
        pack.signoff_json = {**(pack.signoff_json or {}), "status": "locked", "locked_by_user_id": user.id, "locked_at": pack.locked_at.isoformat() if pack.locked_at else None}
        self._sync_sections(pack)
        pack.audit_trail_json = [*(pack.audit_trail_json or []), _activity_item(activity)]
        self._refresh_manifest(pack)
        self._authorize_transition(pack, "issued->locked")
        self.db.flush()
        return pack


@event.listens_for(Session, "after_flush")
def _clear_pack_transition_marker(session: Session, flush_context) -> None:
    for row in session.dirty:  # see _clear_lock_transition_markers in controls.py
        if isinstance(row, AuditPack) and hasattr(row, "_allow_transition"):
            delattr(row, "_allow_transition")


@event.listens_for(Session, "do_orm_execute")
def _prevent_bulk_pack_dml(orm_execute_state) -> None:
    """Bulk ORM DML bypasses mapper events, so force pack changes through services."""
    if not (orm_execute_state.is_update or orm_execute_state.is_delete):
        return
    statement = orm_execute_state.statement
    table = getattr(statement, "table", None)
    tables = [table] if table is not None else list(statement.get_final_froms())
    if any(getattr(item, "name", None) == AuditPack.__tablename__ for item in tables):
        raise ValueError("bulk audit-pack DML is forbidden; use the sanctioned service transition")


@event.listens_for(AuditPack, "before_insert")
def _validate_pack_scope(mapper, connection, target) -> None:
    if target.status != "draft":
        raise ValueError("Audit packs must be created in draft status")
    row = connection.execute(select(Engagement.organization_id, Engagement.entity_id).where(Engagement.id == target.engagement_id)).one_or_none()
    if row is None or target.organization_id != row[0] or target.entity_id != row[1]:
        raise ValueError("Audit pack is outside the engagement scope")


@event.listens_for(AuditPack, "before_update")
def _prevent_protected_pack_mutation(mapper, connection, target) -> None:
    current = connection.execute(select(AuditPack.status).where(AuditPack.id == target.id)).scalar_one_or_none()
    history = inspect(target).attrs.status.history
    previous = history.deleted[0] if history.deleted else current
    becoming_protected = target.status in PACK_PROTECTED_STATES and previous not in PACK_PROTECTED_STATES
    if (current in PACK_PROTECTED_STATES or becoming_protected) and not getattr(target, "_allow_transition", False):
        raise ValueError("Approved or issued audit packs are immutable")


@event.listens_for(AuditPack, "before_delete")
def _prevent_protected_pack_delete(mapper, connection, target) -> None:
    current = connection.execute(select(AuditPack.status).where(AuditPack.id == target.id)).scalar_one_or_none()
    if current in PACK_PROTECTED_STATES or target.status in PACK_PROTECTED_STATES:
        raise ValueError("Approved or issued audit packs are immutable")


def build_audit_pack(db: Session, engagement_id: int, actor: User | int) -> AuditPack:
    return AuditPackService(db).build(engagement_id, actor=actor)


def export_audit_pack(pack: AuditPack, kind: str, evidence: list[Any] | None = None) -> bytes:
    """Reuse the deterministic workpaper exporters for final pack artifacts."""
    if pack.status in ("issued", "locked"):
        udin_meta = pack.udin_metadata_json or {}
        udin = str(udin_meta.get("udin", "")).strip()
        if not udin or not re.match(r"^[A-Z0-9]{18}$", udin, re.IGNORECASE):
            raise ValueError("UDIN is missing or malformed on partner-signed document")

    data = {
        "id": pack.id,
        "name": f"Final audit pack v{pack.version}",
        "workpaper_type": "final_audit_pack",
        "status": pack.status,
        "version": pack.version,
        "prepared_by_user_id": pack.created_by_user_id,
        "reviewed_by_user_id": pack.partner_approved_by_user_id,
        "payload_json": pack.sections_json,
        "manifest": pack.manifest_json,
        "manifest_sha256": pack.manifest_sha256,
        "source_references": pack.source_references_json,
        "professional_references": pack.professional_references_json,
        "evidence_links": pack.evidence_index_json,
        "finding_links": pack.unresolved_items_json,
        "review_notes": [{"status": pack.completeness_status, "blocking_reasons": pack.blocking_reasons_json}],
        "audit_trail": pack.audit_trail_json,
        "udin": pack.udin_metadata_json.get("udin") if pack.udin_metadata_json else None,
    }
    if kind == "pdf":
        return export_pdf(data)
    if kind == "xlsx":
        return export_xlsx(data)
    if kind == "zip":
        return export_evidence_zip(data, evidence or [])
    raise ValueError("Unsupported audit pack export kind")


__all__ = ["AuditPack", "AuditPackService", "build_audit_pack", "export_audit_pack", "PACK_STATES"]
