"""Source-backed workpaper registry, persistence, and versioning."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Mapping

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Text, UniqueConstraint, event, func, inspect
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from app.audit.activity import append_activity
from app.audit.planning import Engagement
from app.db.base import Base


WORKPAPER_STATES = ("draft", "prepared", "manager_review", "partner_review", "approved", "issued", "locked")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@dataclass(frozen=True)
class WorkpaperSpec:
    key: str
    title: str
    required_sources: tuple[str, ...]


# Keep one registry: variable reports belong in JSON, not one table per schedule.
_SPECS = (
    ("engagement_planning", "Engagement planning", ("engagement",)),
    ("risk_assessment", "Risk assessment", ("planning.risks",)),
    ("materiality_assessment", "Materiality assessment", ("planning.materiality",)),
    ("sampling_plan", "Sampling plan", ("planning.sampling",)),
    ("schedule_iii_balance_sheet", "Schedule III balance sheet", ("analytics.balance_sheet",)),
    ("schedule_iii_profit_loss", "Schedule III profit and loss", ("analytics.profit_and_loss",)),
    ("lead_schedule", "Lead schedule", ("analytics.lead_schedules",)),
    ("account_rollforward", "Account roll-forward", ("analytics.rollforward",)),
    ("prior_period_comparison", "Prior-period comparison", ("analytics.prior_period_comparison",)),
    ("monthly_trends", "Monthly trends", ("analytics.monthly_trends",)),
    ("quarterly_trends", "Quarterly trends", ("analytics.quarterly_trends",)),
    ("receivables_ageing", "Receivables ageing", ("analytics.receivables_ageing",)),
    ("payables_ageing", "Payables ageing", ("analytics.payables_ageing",)),
    ("fixed_assets", "Fixed assets", ("analytics.fixed_assets",)),
    ("bank_reconciliation", "Bank reconciliation", ("analytics.bank_reconciliation",)),
    ("related_party", "Related-party schedule", ("analytics.related_party",)),
    ("loans_advances", "Loans and advances", ("analytics.loans_advances",)),
    ("contingent_liabilities", "Contingent liabilities", ("analytics.contingent_liabilities",)),
    ("findings_summary", "Findings summary", ("findings",)),
    ("exception_register", "Exception register", ("findings",)),
    ("journal_entry_testing", "Journal-entry testing", ("journal_entries",)),
    ("gst_2b_purchases", "GST 2B purchases reconciliation", ("reconciliations.gst_2b_purchases",)),
    ("gstr1_sales", "GSTR-1 sales reconciliation", ("reconciliations.gstr1_sales",)),
    ("gstr3b_books", "GSTR-3B books reconciliation", ("reconciliations.gstr3b_books",)),
    ("tds_26as", "TDS 26AS reconciliation", ("reconciliations.tds_26as",)),
    ("tds_deductor_deductee", "TDS deductor-deductee reconciliation", ("reconciliations.tds_deductor_deductee",)),
    ("pf_reconciliation", "PF reconciliation", ("reconciliations.pf",)),
    ("pt_reconciliation", "PT reconciliation", ("reconciliations.pt",)),
    ("esi_reconciliation", "ESI reconciliation", ("reconciliations.esi",)),
    ("evidence_index", "Evidence index", ("evidence",)),
    ("audit_trail", "Audit trail", ("audit_activity",)),
    ("workpaper_summary", "Workpaper summary", ("workpapers",)),
)
WORKPAPER_REGISTRY: dict[str, WorkpaperSpec] = {
    key: WorkpaperSpec(key, title, sources) for key, title, sources in _SPECS
}
WORKPAPER_TYPES = tuple(WORKPAPER_REGISTRY)


class Workpaper(Base):
    __tablename__ = "workpapers"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    workpaper_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    commentary: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="draft", server_default="draft", index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    prepared_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow, server_default=func.now())

    engagement: Mapped[Engagement] = relationship("Engagement")
    versions: Mapped[list["WorkpaperVersion"]] = relationship(
        "WorkpaperVersion", back_populates="workpaper", cascade="all, delete-orphan", order_by="WorkpaperVersion.version_number"
    )
    evidence_links: Mapped[list["WorkpaperEvidenceLink"]] = relationship(
        "WorkpaperEvidenceLink", back_populates="workpaper", cascade="all, delete-orphan"
    )
    finding_links: Mapped[list["WorkpaperFindingLink"]] = relationship(
        "WorkpaperFindingLink", back_populates="workpaper", cascade="all, delete-orphan"
    )
    review_notes: Mapped[list["WorkpaperReviewNote"]] = relationship(
        "WorkpaperReviewNote", back_populates="workpaper", cascade="all, delete-orphan"
    )


class WorkpaperVersion(Base):
    __tablename__ = "workpaper_versions"
    __table_args__ = (UniqueConstraint("workpaper_id", "version_number", name="uq_workpaper_version_number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    workpaper_id: Mapped[int] = mapped_column(ForeignKey("workpapers.id", ondelete="CASCADE"), nullable=False, index=True)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="draft", server_default="draft")
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    source_dataset_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    source_references: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    professional_references: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    prepared_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow, server_default=func.now())

    workpaper: Mapped[Workpaper] = relationship("Workpaper", back_populates="versions")


class WorkpaperEvidenceLink(Base):
    __tablename__ = "workpaper_evidence_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    workpaper_id: Mapped[int] = mapped_column(ForeignKey("workpapers.id", ondelete="CASCADE"), nullable=False, index=True)
    version_id: Mapped[int | None] = mapped_column(ForeignKey("workpaper_versions.id", ondelete="SET NULL"), nullable=True, index=True)
    evidence_file_id: Mapped[int | None] = mapped_column(ForeignKey("evidence_files.id", ondelete="CASCADE"), nullable=True, index=True)
    evidence_version_id: Mapped[int | None] = mapped_column(ForeignKey("evidence_versions.id", ondelete="CASCADE"), nullable=True, index=True)
    link_role: Mapped[str] = mapped_column(String(50), nullable=False, default="supporting", server_default="supporting")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow, server_default=func.now())

    workpaper: Mapped[Workpaper] = relationship("Workpaper", back_populates="evidence_links")


class WorkpaperFindingLink(Base):
    __tablename__ = "workpaper_finding_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    workpaper_id: Mapped[int] = mapped_column(ForeignKey("workpapers.id", ondelete="CASCADE"), nullable=False, index=True)
    version_id: Mapped[int | None] = mapped_column(ForeignKey("workpaper_versions.id", ondelete="SET NULL"), nullable=True, index=True)
    exception_id: Mapped[int] = mapped_column(ForeignKey("exceptions.id", ondelete="CASCADE"), nullable=False, index=True)
    link_role: Mapped[str] = mapped_column(String(50), nullable=False, default="addressed", server_default="addressed")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow, server_default=func.now())

    workpaper: Mapped[Workpaper] = relationship("Workpaper", back_populates="finding_links")


class WorkpaperReviewNote(Base):
    __tablename__ = "workpaper_review_notes"

    id: Mapped[int] = mapped_column(primary_key=True)
    workpaper_id: Mapped[int] = mapped_column(ForeignKey("workpapers.id", ondelete="CASCADE"), nullable=False, index=True)
    version_id: Mapped[int | None] = mapped_column(ForeignKey("workpaper_versions.id", ondelete="SET NULL"), nullable=True, index=True)
    author_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow, server_default=func.now())

    workpaper: Mapped[Workpaper] = relationship("Workpaper", back_populates="review_notes")


@event.listens_for(Workpaper, "before_update")
def _prevent_locked_workpaper_update(mapper, connection, target) -> None:
    history = inspect(target).attrs.status.history
    transitioning_to_locked = target.status == "locked" and history.has_changes() and history.deleted and history.deleted[0] != "locked"
    if target.status == "locked" and not transitioning_to_locked:
        raise ValueError("locked workpapers are immutable; create a successor version")


@event.listens_for(WorkpaperVersion, "before_update")
def _prevent_locked_version_update(mapper, connection, target) -> None:
    history = inspect(target).attrs.status.history
    transitioning_to_locked = target.status == "locked" and history.has_changes() and history.deleted and history.deleted[0] != "locked"
    if target.status == "locked" and not transitioning_to_locked:
        raise ValueError("locked workpaper versions are immutable")


@dataclass(frozen=True)
class WorkpaperGenerationResult:
    workpaper_type: str
    status: str
    payload: dict[str, Any]
    source_references: dict[str, Any]
    missing_inputs: tuple[str, ...] = ()
    professional_references: tuple[str, ...] = ()

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    def to_dict(self) -> dict[str, Any]:
        return {
            "workpaper_type": self.workpaper_type,
            "status": self.status,
            "payload": self.payload,
            "source_references": self.source_references,
            "missing_inputs": list(self.missing_inputs),
            "professional_references": list(self.professional_references),
        }


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if hasattr(value, "to_dict"):
        candidate = value.to_dict()
        return dict(candidate) if isinstance(candidate, Mapping) else {}
    return {}


def _json_ready(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): _json_ready(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(child) for child in value]
    return value


def _source_references(source_data: Mapping[str, Any]) -> dict[str, Any]:
    refs: dict[str, Any] = {}
    for key in ("dataset_fingerprint", "source_batch_ids", "source_references", "source_refs", "source_reference"):
        if source_data.get(key) not in (None, {}, [], ""):
            refs[key] = source_data[key]
    if not refs:
        data_keys = [key for key in source_data if key not in {"payload", "report", "data"}]
        if data_keys:
            refs["source_keys"] = sorted(data_keys)
    return refs


def _required_source_present(source_data: Mapping[str, Any], required: str) -> bool:
    parts = required.split(".")
    if parts[0] not in source_data:
        # Generic caller-provided rows are accepted as an already selected
        # source; API callers provide the namespaced source and get strict checks.
        return True
    candidate: Any = source_data
    for part in parts:
        if not isinstance(candidate, Mapping) or part not in candidate:
            return False
        candidate = candidate[part]
    if candidate in (None, [], {}, ""):
        return False
    if isinstance(candidate, Mapping) and str(candidate.get("status", "")).lower() in {"unsupported", "missing_inputs"}:
        return False
    return True


def generate_workpaper(
    engagement: Engagement | Mapping[str, Any],
    workpaper_type: str,
    source_data: Mapping[str, Any] | None = None,
    **_: Any,
) -> WorkpaperGenerationResult:
    """Generate a deterministic payload only when source data is supplied.

    An absent dataset is a visible missing-input result, never an invented blank
    schedule.  Source data is intentionally passed in by the caller so this
    pure service remains reusable by API and batch workflows.
    """
    try:
        spec = WORKPAPER_REGISTRY[workpaper_type]
    except KeyError as exc:
        raise ValueError(f"Unsupported workpaper type: {workpaper_type}") from exc
    data = _mapping(source_data)
    if not data:
        return WorkpaperGenerationResult(workpaper_type, "missing_inputs", {}, {}, spec.required_sources)
    missing = tuple(source for source in spec.required_sources if not _required_source_present(data, source))
    if missing:
        return WorkpaperGenerationResult(workpaper_type, "missing_inputs", {}, {}, missing)
    payload = data.get("payload") or data.get("report") or data.get("data")
    if payload is None:
        payload = {key: value for key, value in data.items() if key not in {"dataset_fingerprint", "source_batch_ids", "source_references", "source_refs", "source_reference"}}
    if not payload:
        return WorkpaperGenerationResult(workpaper_type, "missing_inputs", {}, {}, spec.required_sources)
    payload = _mapping(payload) if not isinstance(payload, list) else {"rows": payload}
    refs = _source_references(data)
    if not refs:
        return WorkpaperGenerationResult(workpaper_type, "missing_inputs", {}, {}, spec.required_sources)
    return WorkpaperGenerationResult(workpaper_type, "ready", _json_ready(payload), _json_ready(refs))


def _payload_from_workpaper(workpaper: Workpaper) -> dict[str, Any]:
    if workpaper.versions:
        return dict(workpaper.versions[-1].payload_json or {})
    return {"commentary": workpaper.commentary} if workpaper.commentary else {}


class WorkpaperService:
    def __init__(self, db: Session):
        self.db = db

    def update(self, workpaper_id: int, changes: Mapping[str, Any], *, actor_id: int | None = None) -> Workpaper:
        workpaper = self.db.get(Workpaper, workpaper_id)
        if workpaper is None:
            raise ValueError("Workpaper not found")
        changes = dict(changes)
        old_status = workpaper.status
        if old_status == "locked":
            previous_version = workpaper.version
            previous_payload = _payload_from_workpaper(workpaper)
            # Switch the identity row first; persisting the immutable prior
            # version may mark its parent dirty during relationship bookkeeping.
            workpaper.status = "draft"
            workpaper.version += 1
            workpaper.locked_at = None
            for key in ("name", "commentary", "prepared_by_user_id", "reviewed_by_user_id"):
                if key in changes:
                    setattr(workpaper, key, changes[key])
            if not workpaper.versions:
                self.db.add(WorkpaperVersion(
                    workpaper=workpaper,
                    version_number=previous_version,
                    status="locked",
                    payload_json=previous_payload,
                    prepared_by_user_id=workpaper.prepared_by_user_id,
                    reviewed_by_user_id=workpaper.reviewed_by_user_id,
                    locked_at=_utcnow(),
                ))
            version = WorkpaperVersion(
                workpaper=workpaper,
                version_number=workpaper.version,
                status="draft",
                payload_json={**previous_payload, **changes},
                prepared_by_user_id=workpaper.prepared_by_user_id,
            )
            self.db.add(version)
            if actor_id is not None:
                append_activity(
                    self.db,
                    actor_id=actor_id,
                    organization_id=workpaper.organization_id,
                    entity_id=workpaper.entity_id,
                    engagement_id=workpaper.engagement_id,
                    action="workpaper.successor_version_created",
                    object_type="workpaper",
                    object_id=workpaper.id,
                    metadata={"from_version": previous_version, "to_version": workpaper.version},
                )
        else:
            for key in ("name", "commentary", "status", "prepared_by_user_id", "reviewed_by_user_id"):
                if key in changes:
                    setattr(workpaper, key, changes[key])
            if changes and workpaper.versions:
                workpaper.versions[-1].payload_json = {**_payload_from_workpaper(workpaper), **changes}
                if "status" in changes:
                    workpaper.versions[-1].status = str(changes["status"])
                    if changes["status"] == "locked":
                        workpaper.locked_at = _utcnow()
        self.db.flush()
        return workpaper


__all__ = [
    "WORKPAPER_REGISTRY",
    "WORKPAPER_TYPES",
    "WORKPAPER_STATES",
    "Workpaper",
    "WorkpaperVersion",
    "WorkpaperEvidenceLink",
    "WorkpaperFindingLink",
    "WorkpaperReviewNote",
    "WorkpaperGenerationResult",
    "WorkpaperService",
    "generate_workpaper",
]
