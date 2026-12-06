"""Source-backed workpaper registry, persistence, and versioning."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Callable, Mapping

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Text, UniqueConstraint, event, func, inspect, select
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from app.audit.activity import append_activity
from app.audit.evidence import EvidenceFile, EvidenceVersion
from app.audit.planning import Engagement
from app.audit.lineage import scoped_to_engagement
from app.db.base import Base, lock_row
from app.db.models import AuditException, User
from app.clock import utcnow


WORKPAPER_STATES = ("draft", "prepared", "manager_review", "partner_review", "approved", "issued", "locked")
WORKPAPER_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"prepared"},
    "prepared": {"manager_review", "draft"},
    "manager_review": {"partner_review", "draft"},
    "partner_review": {"approved", "draft"},
    "approved": {"issued", "locked", "draft"},
    "issued": {"locked"},
    "locked": set(),
}
WORKPAPER_TRANSITION_ROLES: dict[str, tuple[str, ...]] = {
    "prepared": ("admin", "partner", "manager", "preparer"),
    "manager_review": ("admin", "partner", "manager"),
    "partner_review": ("admin", "partner", "manager"),
    "approved": ("admin", "partner"),
    "issued": ("admin", "partner"),
    "locked": ("admin", "partner"),
    "draft": ("admin", "partner", "manager"),
}


class AlreadyLinked(ValueError):
    """The evidence or finding is already linked to this workpaper version."""


@dataclass(frozen=True)
class WorkpaperSpec:
    key: str
    title: str
    required_sources: tuple[str, ...]
    extractor: Callable[[Mapping[str, Any]], Any]


# Keep one registry: variable reports belong in JSON, not one table per schedule.
_SPECS = (
    ("engagement_planning", "Engagement planning", ("engagement",)),
    ("risk_assessment", "Risk assessment", ("planning.risks",)),
    ("materiality_assessment", "Materiality assessment", ("planning.materiality",)),
    ("sampling_plan", "Sampling plan", ("planning.sampling",)),
    ("schedule_iii_balance_sheet", "Schedule III balance sheet", ("analytics.balance_sheet",)),
    ("schedule_iii_profit_loss", "Schedule III profit and loss", ("analytics.profit_and_loss",)),
    ("financial_statements_notes", "Notes to the financial statements", ("financial_statements.notes",)),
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
    ("tds_clause34", "TDS reconciliation and Clause 34", ("tds.clause34",)),
    ("ais_reconciliation", "AIS reconciliation", ("ais.reconciliation",)),
    ("pf_reconciliation", "PF reconciliation", ("reconciliations.pf",)),
    ("pt_reconciliation", "PT reconciliation", ("reconciliations.pt",)),
    ("esi_reconciliation", "ESI reconciliation", ("reconciliations.esi",)),
    ("evidence_index", "Evidence index", ("evidence",)),
    ("audit_trail", "Audit trail", ("audit_activity",)),
    ("workpaper_summary", "Workpaper summary", ("workpapers",)),
)
WORKPAPER_REGISTRY: dict[str, WorkpaperSpec] = {
    key: WorkpaperSpec(key, title, sources, lambda source_data, path=sources[0]: _extract_path(source_data, path))
    for key, title, sources in _SPECS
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
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())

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
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())

    workpaper: Mapped[Workpaper] = relationship("Workpaper", back_populates="versions")


class WorkpaperEvidenceLink(Base):
    __tablename__ = "workpaper_evidence_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    workpaper_id: Mapped[int] = mapped_column(ForeignKey("workpapers.id", ondelete="CASCADE"), nullable=False, index=True)
    version_id: Mapped[int | None] = mapped_column(ForeignKey("workpaper_versions.id", ondelete="SET NULL"), nullable=True, index=True)
    evidence_file_id: Mapped[int | None] = mapped_column(ForeignKey("evidence_files.id", ondelete="CASCADE"), nullable=True, index=True)
    evidence_version_id: Mapped[int | None] = mapped_column(ForeignKey("evidence_versions.id", ondelete="CASCADE"), nullable=True, index=True)
    link_role: Mapped[str] = mapped_column(String(50), nullable=False, default="supporting", server_default="supporting")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())

    workpaper: Mapped[Workpaper] = relationship("Workpaper", back_populates="evidence_links")


class WorkpaperFindingLink(Base):
    __tablename__ = "workpaper_finding_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    workpaper_id: Mapped[int] = mapped_column(ForeignKey("workpapers.id", ondelete="CASCADE"), nullable=False, index=True)
    version_id: Mapped[int | None] = mapped_column(ForeignKey("workpaper_versions.id", ondelete="SET NULL"), nullable=True, index=True)
    exception_id: Mapped[int] = mapped_column(ForeignKey("exceptions.id", ondelete="CASCADE"), nullable=False, index=True)
    link_role: Mapped[str] = mapped_column(String(50), nullable=False, default="addressed", server_default="addressed")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())

    workpaper: Mapped[Workpaper] = relationship("Workpaper", back_populates="finding_links")


class WorkpaperReviewNote(Base):
    __tablename__ = "workpaper_review_notes"

    id: Mapped[int] = mapped_column(primary_key=True)
    workpaper_id: Mapped[int] = mapped_column(ForeignKey("workpapers.id", ondelete="CASCADE"), nullable=False, index=True)
    version_id: Mapped[int | None] = mapped_column(ForeignKey("workpaper_versions.id", ondelete="SET NULL"), nullable=True, index=True)
    author_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())

    workpaper: Mapped[Workpaper] = relationship("Workpaper", back_populates="review_notes")


@event.listens_for(Workpaper, "before_update")
def _prevent_locked_workpaper_update(mapper, connection, target) -> None:
    allow_successor = getattr(target, "_allow_successor_creation", False)
    allow_locked_successor = getattr(target, "_allow_locked_successor_mutation", False)
    engagement_locked = connection.execute(select(Engagement.status).where(Engagement.id == target.engagement_id)).scalar_one_or_none() == "locked"
    if engagement_locked and not (allow_successor or allow_locked_successor):
        raise ValueError("locked engagements are immutable; create a successor version")
    history = inspect(target).attrs.status.history
    if allow_successor:
        delattr(target, "_allow_successor_creation")
        return
    if allow_locked_successor:
        delattr(target, "_allow_locked_successor_mutation")
    previous_status = history.deleted[0] if history.deleted else None
    transitioning_to_locked = target.status == "locked" and history.has_changes() and previous_status != "locked"
    if previous_status == "locked" or (target.status == "locked" and not transitioning_to_locked):
        raise ValueError("locked workpapers are immutable; create a successor version")


@event.listens_for(Workpaper, "before_delete")
def _prevent_locked_workpaper_delete(mapper, connection, target) -> None:
    if connection.execute(select(Engagement.status).where(Engagement.id == target.engagement_id)).scalar_one_or_none() == "locked" or target.status == "locked":
        raise ValueError("locked workpapers are immutable; create a successor version")


@event.listens_for(WorkpaperVersion, "before_update")
def _prevent_locked_version_update(mapper, connection, target) -> None:
    allow_locked_successor = getattr(target, "_allow_locked_successor_mutation", False)
    scope = connection.execute(
        select(Workpaper.status, Engagement.status)
        .join(Engagement, Engagement.id == Workpaper.engagement_id)
        .where(Workpaper.id == target.workpaper_id)
    ).one_or_none()
    if (target.status == "locked" or (scope is not None and (scope[0] == "locked" or scope[1] == "locked"))) and not allow_locked_successor:
        raise ValueError("locked workpaper versions are immutable")
    if allow_locked_successor:
        delattr(target, "_allow_locked_successor_mutation")
    history = inspect(target).attrs.status.history
    previous_status = history.deleted[0] if history.deleted else None
    transitioning_to_locked = target.status == "locked" and history.has_changes() and previous_status != "locked"
    if previous_status == "locked" or (target.status == "locked" and not transitioning_to_locked):
        raise ValueError("locked workpaper versions are immutable")


@event.listens_for(Workpaper, "before_insert")
def _prevent_locked_workpaper_insert(mapper, connection, target) -> None:
    if connection.execute(select(Engagement.status).where(Engagement.id == target.engagement_id)).scalar_one_or_none() == "locked":
        raise ValueError("locked engagements are immutable; create a successor version")


@event.listens_for(WorkpaperVersion, "before_insert")
def _prevent_locked_version_insert(mapper, connection, target) -> None:
    workpaper_status = connection.execute(select(Workpaper.status).where(Workpaper.id == target.workpaper_id)).scalar_one_or_none()
    engagement_id = connection.execute(select(Workpaper.engagement_id).where(Workpaper.id == target.workpaper_id)).scalar_one_or_none()
    allow_locked_successor = getattr(target, "_allow_locked_successor_mutation", False)
    if (workpaper_status == "locked" or connection.execute(select(Engagement.status).where(Engagement.id == engagement_id)).scalar_one_or_none() == "locked") and not allow_locked_successor:
        raise ValueError("locked workpaper versions are immutable")
    if allow_locked_successor:
        delattr(target, "_allow_locked_successor_mutation")


@event.listens_for(WorkpaperVersion, "before_delete")
def _prevent_locked_version_delete(mapper, connection, target) -> None:
    allow_locked_successor = getattr(target, "_allow_locked_successor_mutation", False)
    scope = connection.execute(
        select(Workpaper.status, Engagement.status)
        .join(Engagement, Engagement.id == Workpaper.engagement_id)
        .where(Workpaper.id == target.workpaper_id)
    ).one_or_none()
    if (target.status == "locked" or (scope is not None and (scope[0] == "locked" or scope[1] == "locked"))) and not allow_locked_successor:
        raise ValueError("locked workpaper versions are immutable")


def _prevent_locked_workpaper_link_mutation(mapper, connection, target) -> None:
    allow_locked_successor = getattr(target, "_allow_locked_successor_mutation", False)
    workpaper_id = target.workpaper_id
    status_row = connection.execute(
        select(Workpaper.status, Engagement.status)
        .join(Engagement, Engagement.id == Workpaper.engagement_id)
        .where(Workpaper.id == workpaper_id)
    ).one_or_none()
    if status_row is not None and (status_row[0] == "locked" or status_row[1] == "locked") and not allow_locked_successor:
        raise ValueError("locked workpapers are immutable")
    if allow_locked_successor:
        delattr(target, "_allow_locked_successor_mutation")


for _link_model in (WorkpaperEvidenceLink, WorkpaperFindingLink, WorkpaperReviewNote):
    event.listen(_link_model, "before_insert", _prevent_locked_workpaper_link_mutation)
    event.listen(_link_model, "before_update", _prevent_locked_workpaper_link_mutation)
    event.listen(_link_model, "before_delete", _prevent_locked_workpaper_link_mutation)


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


_MISSING = object()


def _extract_path(source_data: Mapping[str, Any], path: str) -> Any:
    candidate: Any = source_data
    for part in path.split("."):
        if not isinstance(candidate, Mapping) or part not in candidate:
            return _MISSING
        candidate = candidate[part]
    return candidate


def _has_source_content(value: Any) -> bool:
    if value is _MISSING or value in (None, [], {}, ""):
        return False
    if isinstance(value, Mapping):
        if str(value.get("status", "")).lower() in {"unsupported", "missing_inputs"}:
            return False
        meaningful = [child for key, child in value.items() if key not in {"status", "missing_inputs", "unsupported"}]
        return any(_has_source_content(child) for child in meaningful)
    if isinstance(value, (list, tuple)):
        return any(_has_source_content(child) for child in value)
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
    extracted, missing = _inspect_inputs(spec, data)
    if missing:
        return WorkpaperGenerationResult(workpaper_type, "missing_inputs", {}, {}, missing)
    payload = extracted if isinstance(extracted, Mapping) else {"rows": extracted}
    return WorkpaperGenerationResult(workpaper_type, "ready", _json_ready(payload), _json_ready(_source_references(data)))


def _inspect_inputs(spec: WorkpaperSpec, data: Mapping[str, Any]) -> tuple[Any, tuple[str, ...]]:
    """(extracted rows, missing sources); an empty `missing` means the type can be generated."""
    if not data:
        return None, spec.required_sources
    extracted = spec.extractor(data)
    missing = tuple(source for source in spec.required_sources if not _has_source_content(extracted))
    if not missing and not _source_references(data):
        return extracted, spec.required_sources
    return extracted, missing


def missing_workpaper_inputs(workpaper_type: str, source_data: Mapping[str, Any] | None = None) -> tuple[str, ...]:
    """What generate_workpaper would report as missing, without building the (possibly large) payload."""
    return _inspect_inputs(WORKPAPER_REGISTRY[workpaper_type], _mapping(source_data))[1]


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
        if "status" in changes:
            if len(changes) > 1:
                raise ValueError("Status transitions must be submitted separately from workpaper edits")
            target_status = str(changes.pop("status"))
            self.transition(workpaper_id, target_status, actor_id=actor_id)
            workpaper = self.db.get(Workpaper, workpaper_id)
            if not changes:
                return workpaper
        old_status = workpaper.status
        engagement = self.db.get(Engagement, workpaper.engagement_id)
        engagement_locked = engagement is not None and engagement.status == "locked"
        if engagement_locked and old_status != "locked" and workpaper.version < 2:
            raise ValueError("Locked engagement cannot be modified")
        if engagement_locked and old_status != "locked":
            workpaper._allow_locked_successor_mutation = True
        if old_status == "locked":
            previous_version = workpaper.version
            previous_version_row = workpaper.versions[-1] if workpaper.versions else None
            previous_payload = dict(previous_version_row.payload_json or {}) if previous_version_row else _payload_from_workpaper(workpaper)
            source_dataset_fingerprint = previous_version_row.source_dataset_fingerprint if previous_version_row else None
            source_references = dict(previous_version_row.source_references or {}) if previous_version_row else {}
            professional_references = list(previous_version_row.professional_references or []) if previous_version_row else []
            # Switch the identity row first; persisting the immutable prior
            # version may mark its parent dirty during relationship bookkeeping.
            workpaper._allow_successor_creation = True
            workpaper.status = "draft"
            workpaper.version += 1
            workpaper.locked_at = None
            for key in ("name", "commentary", "prepared_by_user_id", "reviewed_by_user_id"):
                if key in changes:
                    setattr(workpaper, key, changes[key])
            if not workpaper.versions:
                previous_version_row = WorkpaperVersion(
                    workpaper=workpaper,
                    version_number=previous_version,
                    status="locked",
                    payload_json=previous_payload,
                    source_dataset_fingerprint=source_dataset_fingerprint,
                    source_references=source_references,
                    professional_references=professional_references,
                    prepared_by_user_id=workpaper.prepared_by_user_id,
                    reviewed_by_user_id=workpaper.reviewed_by_user_id,
                    locked_at=utcnow(),
                )
                previous_version_row._allow_locked_successor_mutation = True
                self.db.add(previous_version_row)
            version = WorkpaperVersion(
                workpaper=workpaper,
                version_number=workpaper.version,
                status="draft",
                payload_json={**previous_payload, **changes},
                source_dataset_fingerprint=source_dataset_fingerprint,
                source_references=source_references,
                professional_references=professional_references,
                prepared_by_user_id=workpaper.prepared_by_user_id,
                reviewed_by_user_id=workpaper.reviewed_by_user_id,
            )
            version._allow_locked_successor_mutation = True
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
                if engagement_locked:
                    workpaper.versions[-1]._allow_locked_successor_mutation = True
                workpaper.versions[-1].payload_json = {**_payload_from_workpaper(workpaper), **changes}
                if "status" in changes:
                    workpaper.versions[-1].status = str(changes["status"])
                    if changes["status"] == "locked":
                        workpaper.locked_at = utcnow()
        self.db.flush()
        return workpaper

    def transition(self, workpaper_id: int, target_status: str, *, actor_id: int | None) -> Workpaper:
        workpaper = self.db.get(Workpaper, workpaper_id)
        actor = self.db.get(User, actor_id) if actor_id is not None else None
        if workpaper is None:
            raise ValueError("Workpaper not found")
        engagement = self.db.get(Engagement, workpaper.engagement_id)
        engagement_locked = engagement is not None and engagement.status == "locked"
        if engagement_locked and (workpaper.status == "locked" or workpaper.version < 2):
            raise ValueError("Locked engagement cannot be modified")
        if actor is None or actor.organization_id != workpaper.organization_id:
            raise ValueError("Actor is outside the organization")
        if target_status not in WORKPAPER_STATES:
            raise ValueError("Unknown workpaper status")
        if target_status not in WORKPAPER_TRANSITIONS.get(workpaper.status, set()):
            raise ValueError(f"Invalid workpaper transition: {workpaper.status} -> {target_status}")
        allowed_roles = WORKPAPER_TRANSITION_ROLES[target_status]
        if actor.role not in allowed_roles:
            raise ValueError("Insufficient role for workpaper transition")

        # SA 220: Segregation of duties - preparer cannot be reviewer/approver
        if target_status in ("manager_review", "partner_review", "approved") and workpaper.prepared_by_user_id == actor.id:
            raise ValueError("SA 220: Preparer cannot be reviewer/approver")

        if engagement_locked:
            workpaper._allow_locked_successor_mutation = True
        workpaper.status = target_status
        if target_status == "locked":
            workpaper.locked_at = utcnow()
        current = workpaper.versions[-1] if workpaper.versions else None
        if current is not None:
            if engagement_locked or target_status == "locked":
                current._allow_locked_successor_mutation = True
            current.status = target_status
            if target_status == "locked":
                current.locked_at = workpaper.locked_at
        action = "workpaper.locked" if target_status == "locked" else "workpaper.status_transition"
        append_activity(
            self.db,
            actor_id=actor.id,
            organization_id=workpaper.organization_id,
            entity_id=workpaper.entity_id,
            engagement_id=workpaper.engagement_id,
            action=action,
            object_type="workpaper",
            object_id=workpaper.id,
            metadata={"from_status": inspect(workpaper).attrs.status.history.deleted[0] if inspect(workpaper).attrs.status.history.deleted else None, "to_status": target_status},
        )
        self.db.flush()
        return workpaper

    def _scoped_version(self, workpaper: Workpaper, version_id: int | None) -> int | None:
        if version_id is None:
            return None
        version = self.db.get(WorkpaperVersion, version_id)
        if version is None or version.workpaper_id != workpaper.id:
            raise ValueError("Workpaper version is outside the workpaper")
        return version_id

    def _scoped_workpaper(self, workpaper_id: int, actor_id: int) -> tuple[Workpaper, User]:
        workpaper = self.db.get(Workpaper, workpaper_id)
        actor = self.db.get(User, actor_id)
        if workpaper is None:
            raise ValueError("Workpaper not found")
        if actor is None or actor.organization_id != workpaper.organization_id:
            raise ValueError("Workpaper is outside the organization")
        engagement = self.db.get(Engagement, workpaper.engagement_id)
        if workpaper.status == "locked" or (engagement is not None and engagement.status == "locked" and workpaper.version < 2):
            raise ValueError("locked workpapers are immutable")
        return workpaper, actor

    def add_evidence_link(self, workpaper_id: int, *, version_id: int | None, evidence_file_id: int | None = None, evidence_version_id: int | None = None, link_role: str = "supporting", actor_id: int) -> WorkpaperEvidenceLink:
        workpaper, actor = self._scoped_workpaper(workpaper_id, actor_id)
        version_id = self._scoped_version(workpaper, version_id)
        if evidence_file_id is None and evidence_version_id is None:
            raise ValueError("An evidence file or version is required")
        evidence_file = self.db.get(EvidenceFile, evidence_file_id) if evidence_file_id is not None else None
        evidence_version = self.db.get(EvidenceVersion, evidence_version_id) if evidence_version_id is not None else None
        if (evidence_file_id is not None and evidence_file is None) or (evidence_version_id is not None and evidence_version is None):
            raise ValueError("Evidence is outside the workpaper engagement")
        scoped = (evidence_file, evidence_version)
        if any(target is None or target.engagement_id != workpaper.engagement_id or target.organization_id != workpaper.organization_id for target in scoped if target is not None):
            raise ValueError("Evidence is outside the workpaper engagement")
        if evidence_file is not None and evidence_version is not None and evidence_version.evidence_file_id != evidence_file.id:
            raise ValueError("Evidence version does not belong to the evidence file")
        if evidence_file is not None and evidence_version is None:
            has_version = self.db.scalar(
                select(EvidenceVersion.id).where(
                    EvidenceVersion.evidence_file_id == evidence_file.id,
                    EvidenceVersion.organization_id == workpaper.organization_id,
                    EvidenceVersion.engagement_id == workpaper.engagement_id,
                ).order_by(EvidenceVersion.version_number.desc(), EvidenceVersion.id.desc()).limit(1)
            )
            if has_version is None:
                raise ValueError("Evidence file has no version to export")
        lock_row(self.db, Workpaper, workpaper.id)  # serialises link creation so two requests cannot both pass the duplicate check
        if self.db.scalar(select(WorkpaperEvidenceLink.id).where(
            WorkpaperEvidenceLink.workpaper_id == workpaper.id,
            WorkpaperEvidenceLink.version_id.is_(None) if version_id is None else WorkpaperEvidenceLink.version_id == version_id,
            WorkpaperEvidenceLink.evidence_file_id.is_(None) if evidence_file_id is None else WorkpaperEvidenceLink.evidence_file_id == evidence_file_id,
            WorkpaperEvidenceLink.evidence_version_id.is_(None) if evidence_version_id is None else WorkpaperEvidenceLink.evidence_version_id == evidence_version_id,
        )) is not None:
            raise AlreadyLinked("This evidence is already linked to the workpaper")
        link = WorkpaperEvidenceLink(workpaper_id=workpaper.id, version_id=version_id, evidence_file_id=evidence_file_id, evidence_version_id=evidence_version_id, link_role=link_role)
        if workpaper.version >= 2 and self.db.get(Engagement, workpaper.engagement_id).status == "locked":
            link._allow_locked_successor_mutation = True
        self.db.add(link)
        append_activity(self.db, actor_id=actor.id, organization_id=actor.organization_id, entity_id=workpaper.entity_id, engagement_id=workpaper.engagement_id, action="workpaper.evidence_linked", object_type="workpaper", object_id=workpaper.id, metadata={"version_id": version_id, "evidence_version_id": evidence_version_id, "evidence_file_id": evidence_file_id})
        self.db.flush()
        return link

    def add_finding_link(self, workpaper_id: int, *, version_id: int | None, exception_id: int, link_role: str = "addressed", actor_id: int) -> WorkpaperFindingLink:
        workpaper, actor = self._scoped_workpaper(workpaper_id, actor_id)
        version_id = self._scoped_version(workpaper, version_id)
        finding = self.db.get(AuditException, exception_id)
        engagement = workpaper.engagement
        if finding is None or not scoped_to_engagement(self.db, finding, engagement):
            raise ValueError("Finding is outside the workpaper engagement period or scope")
        lock_row(self.db, Workpaper, workpaper.id)  # serialises link creation so two requests cannot both pass the duplicate check
        if self.db.scalar(select(WorkpaperFindingLink.id).where(
            WorkpaperFindingLink.workpaper_id == workpaper.id,
            WorkpaperFindingLink.version_id.is_(None) if version_id is None else WorkpaperFindingLink.version_id == version_id,
            WorkpaperFindingLink.exception_id == exception_id,
        )) is not None:
            raise AlreadyLinked("This finding is already linked to the workpaper")
        link = WorkpaperFindingLink(workpaper_id=workpaper.id, version_id=version_id, exception_id=exception_id, link_role=link_role)
        if workpaper.version >= 2 and self.db.get(Engagement, workpaper.engagement_id).status == "locked":
            link._allow_locked_successor_mutation = True
        self.db.add(link)
        append_activity(self.db, actor_id=actor.id, organization_id=actor.organization_id, entity_id=workpaper.entity_id, engagement_id=workpaper.engagement_id, action="workpaper.finding_linked", object_type="workpaper", object_id=workpaper.id, metadata={"version_id": version_id, "exception_id": exception_id})
        self.db.flush()
        return link

    def add_review_note(self, workpaper_id: int, *, version_id: int | None, body: str, actor_id: int) -> WorkpaperReviewNote:
        workpaper, actor = self._scoped_workpaper(workpaper_id, actor_id)
        version_id = self._scoped_version(workpaper, version_id)
        body = body.strip()
        if not body:
            raise ValueError("Review note is required")
        note = WorkpaperReviewNote(workpaper_id=workpaper.id, version_id=version_id, author_user_id=actor.id, body=body)
        if workpaper.version >= 2 and self.db.get(Engagement, workpaper.engagement_id).status == "locked":
            note._allow_locked_successor_mutation = True
        self.db.add(note)
        append_activity(self.db, actor_id=actor.id, organization_id=actor.organization_id, entity_id=workpaper.entity_id, engagement_id=workpaper.engagement_id, action="workpaper.review_note_added", object_type="workpaper", object_id=workpaper.id, metadata={"version_id": version_id})
        self.db.flush()
        return note


__all__ = [
    "missing_workpaper_inputs",
    "WORKPAPER_REGISTRY",
    "WORKPAPER_TYPES",
    "WORKPAPER_STATES",
    "WORKPAPER_TRANSITIONS",
    "WORKPAPER_TRANSITION_ROLES",
    "Workpaper",
    "WorkpaperVersion",
    "WorkpaperEvidenceLink",
    "WorkpaperFindingLink",
    "WorkpaperReviewNote",
    "WorkpaperGenerationResult",
    "WorkpaperService",
    "generate_workpaper",
]
