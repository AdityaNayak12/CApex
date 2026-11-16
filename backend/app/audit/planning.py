"""Engagement planning records and the small planning state machine."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from typing import Any, Optional

from fastapi import HTTPException, status
from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Integer, JSON, Numeric, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship, validates

from app.audit.activity import append_activity, require_role
from app.db.base import Base
from app.db.models import Entity, FinancialPeriod, User, VALID_ROLES
from app.clock import utcnow


PLANNING_STATES = ("draft", "prepared", "under_review", "approved", "locked")
PLANNING_TRANSITIONS = {
    "draft": {"prepared"},
    "prepared": {"under_review"},
    "under_review": {"approved", "draft"},
    "approved": {"locked"},
    "locked": set(),
}
TRANSITION_ROLES = {
    "prepared": ("admin", "partner", "manager", "preparer"),
    "under_review": ("admin", "partner", "manager", "preparer"),
    "approved": ("admin", "partner"),
    "draft": ("admin", "partner", "manager"),
    "locked": ("admin", "partner"),
}


class Engagement(Base):
    """One organization-scoped audit engagement."""

    __tablename__ = "engagements"
    __table_args__ = (
        UniqueConstraint("organization_id", "entity_id", "name", "period_start", "period_end", name="uq_engagement_identity"),
        CheckConstraint("period_start IS NULL OR period_end IS NULL OR period_start <= period_end", name="ck_engagement_period_order"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    financial_period_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("financial_periods.id", ondelete="SET NULL"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False, default="Audit engagement", server_default="Audit engagement")
    period_start: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    period_end: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    scope: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    letter_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    # The entity's rule pack as resolved when the engagement was created; later pack edits do not change it.
    rule_pack_snapshot: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft", server_default="draft", index=True)
    partner_review_state: Mapped[str] = mapped_column(
        String(30), nullable=False, default="not_started", server_default="not_started"
    )
    rejection_note: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    created_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    partner_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    prepared_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    locked_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())

    entity: Mapped[Entity] = relationship("Entity")
    financial_period: Mapped[Optional[FinancialPeriod]] = relationship("FinancialPeriod")
    members: Mapped[list["EngagementMember"]] = relationship(
        "EngagementMember", back_populates="engagement", cascade="all, delete-orphan"
    )
    checklist: Mapped[list["PlanningChecklist"]] = relationship(
        "PlanningChecklist", back_populates="engagement", cascade="all, delete-orphan"
    )
    risks: Mapped[list["RiskAssessment"]] = relationship(
        "RiskAssessment", back_populates="engagement", cascade="all, delete-orphan"
    )
    materiality_assessments: Mapped[list["MaterialityAssessment"]] = relationship(
        "MaterialityAssessment", back_populates="engagement", cascade="all, delete-orphan"
    )
    sampling_plans: Mapped[list["SamplingPlan"]] = relationship(
        "SamplingPlan", back_populates="engagement", cascade="all, delete-orphan"
    )
    tasks: Mapped[list["AuditTask"]] = relationship(
        "AuditTask", back_populates="engagement", cascade="all, delete-orphan"
    )


class EngagementMember(Base):
    __tablename__ = "engagement_members"
    __table_args__ = (
        UniqueConstraint("engagement_id", "user_id", name="uq_engagement_member_user"),
        CheckConstraint(
            "role IN ('admin', 'partner', 'manager', 'preparer', 'client')",
            name="ck_engagement_members_role",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(30), nullable=False, default="preparer", server_default="preparer")
    member_role: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    added_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())

    engagement: Mapped[Engagement] = relationship("Engagement", back_populates="members")
    user: Mapped[User] = relationship("User")

    @validates("role")
    def validate_role(self, key: str, value: str) -> str:
        if value not in VALID_ROLES:
            raise ValueError(f"Invalid engagement member role: {value}")
        return value


class PlanningChecklist(Base):
    __tablename__ = "planning_checklists"
    __table_args__ = (UniqueConstraint("engagement_id", "item_key", name="uq_planning_checklist_item"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    item_key: Mapped[str] = mapped_column(String(100), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    is_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    notes: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    completed_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    engagement: Mapped[Engagement] = relationship("Engagement", back_populates="checklist")


class RiskAssessment(Base):
    __tablename__ = "risk_assessments"

    id: Mapped[int] = mapped_column(primary_key=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    risk_area: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    inherent_risk: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    control_risk: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    residual_risk: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    risk_rating: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    response: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    rationale: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    inputs_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    calculation_result: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    assessed_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())

    engagement: Mapped[Engagement] = relationship("Engagement", back_populates="risks")


class MaterialityAssessment(Base):
    __tablename__ = "materiality_assessments"

    id: Mapped[int] = mapped_column(primary_key=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    benchmark: Mapped[str] = mapped_column(String(100), nullable=False)
    benchmark_value: Mapped[Optional[Decimal]] = mapped_column(Numeric(20, 2), nullable=True)
    percentage: Mapped[Optional[Decimal]] = mapped_column(Numeric(8, 4), nullable=True)
    performance_percentage: Mapped[Optional[Decimal]] = mapped_column(Numeric(8, 4), nullable=True)
    trivial_error_percentage: Mapped[Optional[Decimal]] = mapped_column(Numeric(8, 4), nullable=True)
    overall_materiality: Mapped[Optional[Decimal]] = mapped_column(Numeric(20, 2), nullable=True)
    performance_materiality: Mapped[Optional[Decimal]] = mapped_column(Numeric(20, 2), nullable=True)
    trivial_error: Mapped[Optional[Decimal]] = mapped_column(Numeric(20, 2), nullable=True)
    inputs_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    calculation_result: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    calculation_version: Mapped[str] = mapped_column(String(30), nullable=False, default="1", server_default="1")
    prepared_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())

    engagement: Mapped[Engagement] = relationship("Engagement", back_populates="materiality_assessments")


class SamplingPlan(Base):
    __tablename__ = "sampling_plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    population_name: Mapped[str] = mapped_column(String(255), nullable=False)
    population_size: Mapped[int] = mapped_column(Integer, nullable=False)
    method: Mapped[str] = mapped_column(String(50), nullable=False, default="random", server_default="random")
    sampling_method: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    confidence_level: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False, default=Decimal("95"), server_default="95")
    tolerable_error: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False, default=Decimal("5"), server_default="5")
    expected_error: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False, default=Decimal("0"), server_default="0")
    sample_size: Mapped[int] = mapped_column(Integer, nullable=False)
    random_seed: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    inputs_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    calculation_result: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    calculation_version: Mapped[str] = mapped_column(String(30), nullable=False, default="1", server_default="1")
    prepared_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())

    engagement: Mapped[Engagement] = relationship("Engagement", back_populates="sampling_plans")


class AuditTask(Base):
    __tablename__ = "audit_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="todo", server_default="todo")
    priority: Mapped[str] = mapped_column(String(20), nullable=False, default="normal", server_default="normal")
    assigned_to_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewer_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    due_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())

    engagement: Mapped[Engagement] = relationship("Engagement", back_populates="tasks")


def _money(value: Decimal | int | float | str | None) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def calculate_materiality(data: dict[str, Any]) -> dict[str, Any]:
    """Calculate and return persisted materiality values from explicit inputs."""
    benchmark_value = _money(data.get("benchmark_value", data.get("benchmark_amount")))
    percentage = Decimal(str(data.get("percentage", data.get("benchmark_percentage", 5))))
    overall = _money(data.get("overall_materiality"))
    if overall is None and benchmark_value is not None:
        overall = _money(benchmark_value * percentage / Decimal("100"))
    performance_percentage = Decimal(str(data.get("performance_percentage", 75)))
    trivial_percentage = Decimal(str(data.get("trivial_error_percentage", 5)))
    performance = _money(data.get("performance_materiality"))
    if performance is None and overall is not None:
        performance = _money(overall * performance_percentage / Decimal("100"))
    trivial = _money(data.get("trivial_error"))
    if trivial is None and overall is not None:
        trivial = _money(overall * trivial_percentage / Decimal("100"))
    return {
        "benchmark_value": format(benchmark_value, "f") if benchmark_value is not None else None,
        "percentage": format(percentage, "f"),
        "performance_percentage": format(performance_percentage, "f"),
        "trivial_error_percentage": format(trivial_percentage, "f"),
        "overall_materiality": format(overall, "f") if overall is not None else None,
        "performance_materiality": format(performance, "f") if performance is not None else None,
        "trivial_error": format(trivial, "f") if trivial is not None else None,
        "calculation_version": "1",
    }


def calculate_sample_size(data: dict[str, Any]) -> dict[str, Any]:
    """Calculate a deterministic finite-population sample size."""
    population = max(0, int(data.get("population_size", 0)))
    confidence = Decimal(str(data.get("confidence_level", 95)))
    tolerable_error = Decimal(str(data.get("tolerable_error", 5)))
    expected_error = Decimal(str(data.get("expected_error", 0)))
    
    if population == 0:
        minimum_sample = 0
    else:
        # Fixed planning constants keep the calculation reproducible without a statistics dependency.
        z = Decimal("1.96") if confidence >= 95 else Decimal("1.645") if confidence >= 90 else Decimal("1.282")
        error = max(Decimal("0.01"), tolerable_error / Decimal("100"))
        expected = min(Decimal("0.5"), max(Decimal("0.01"), expected_error / Decimal("100")))
        numerator = Decimal(population) * z * z * expected * (Decimal("1") - expected)
        denominator = error * error * Decimal(max(population - 1, 1)) + z * z * expected * (Decimal("1") - expected)
        minimum_sample = max(1, min(population, int((numerator / denominator).to_integral_value(rounding=ROUND_CEILING))))
        
    explicit = data.get("sample_size")
    if explicit is not None:
        sample = max(0, min(population, int(explicit)))
        if sample < minimum_sample:
            raise ValueError(f"SA 530 violation: Sample size {sample} is below the statistically required minimum {minimum_sample} for the given risk/materiality inputs.")
    else:
        sample = minimum_sample

    method = data.get("method", "random")
    if method not in ("random", "systematic"):
        raise ValueError(f"SA 530 violation: Sampling method '{method}' does not provide each unit a chance of selection.")

    return {
        "population_size": population,
        "confidence_level": format(confidence, "f"),
        "tolerable_error": format(tolerable_error, "f"),
        "expected_error": format(expected_error, "f"),
        "sample_size": sample,
        "calculation_version": "1",
    }


def transition_planning(
    db: Session,
    engagement: Engagement,
    target_status: str,
    actor: User,
    note: str | None = None,
) -> Engagement:
    """Apply one explicit planning transition and append its immutable history entry."""
    target_status = "draft" if target_status == "rejected" else target_status
    if target_status not in PLANNING_STATES:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Unknown planning status")
    # Check least privilege before state validity so a disallowed action never
    # leaks workflow state to the caller.
    require_role(actor, *TRANSITION_ROLES[target_status])
    if target_status in ("approved", "locked"):
        # One approval path and one lock path: the partner sign-off gates (blocking review points, row lock) live there.
        from app.audit.controls import ControlService  # controls sits above planning

        service = ControlService(db)
        if target_status == "approved":
            return service.approve_engagement(engagement.id, actor_id=actor.id)
        return service.lock_engagement(engagement.id, actor_id=actor.id)
    if engagement.status not in PLANNING_STATES or target_status not in PLANNING_TRANSITIONS.get(engagement.status, set()):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Invalid planning transition")
    if target_status == "draft" and not str(note or "").strip():
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Rejection note is required")

    previous_status = engagement.status
    engagement.status = target_status
    engagement.updated_at = utcnow()
    engagement.rejection_note = str(note).strip() if target_status == "draft" else None
    if target_status == "prepared":
        engagement.prepared_by_user_id = actor.id
    elif target_status == "under_review":
        engagement.reviewed_by_user_id = actor.id
        engagement.partner_review_state = "under_review"
    elif target_status == "draft":
        engagement.partner_review_state = "rejected"

    append_activity(
        db,
        actor_id=actor.id,
        organization_id=engagement.organization_id,
        entity_id=engagement.entity_id,
        engagement_id=engagement.id,
        action=f"engagement.planning_{target_status}",
        object_type="engagement",
        object_id=engagement.id,
        metadata={"from_status": previous_status, "to_status": target_status, "note": note},
    )
    db.flush()
    return engagement


__all__ = [
    "PLANNING_STATES",
    "Engagement",
    "EngagementMember",
    "PlanningChecklist",
    "RiskAssessment",
    "MaterialityAssessment",
    "SamplingPlan",
    "AuditTask",
    "calculate_materiality",
    "calculate_sample_size",
    "transition_planning",
]
