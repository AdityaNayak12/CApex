"""Engagement controls, review points, and partner sign-off workflow."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Integer, JSON, String, Text, event, func, inspect, select
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from app.audit.activity import append_activity, require_role
from app.audit.planning import Engagement
from app.audit.lineage import scoped_to_engagement
from app.audit.workpapers import Workpaper, WorkpaperEvidenceLink, WorkpaperFindingLink, WorkpaperReviewNote, WorkpaperVersion
from app.db.base import Base, lock_row
from app.db.models import AuditException, User
from app.clock import utcnow


CONTROL_TEST_RESULTS = ("not_started", "passed", "failed", "inconclusive")
CONTROL_DEFICIENCY_STATUSES = ("open", "remediated", "accepted", "closed")
REVIEW_POINT_STATES = ("open", "in_progress", "resolved", "waived")
REVIEW_POINT_TRANSITIONS = {
    "open": {"in_progress", "resolved", "waived"},
    "in_progress": {"open", "resolved", "waived"},
    "resolved": set(),
    "waived": set(),
}
REVIEW_POINT_ROLES = {
    "open": ("admin", "partner", "manager"),
    "in_progress": ("admin", "partner", "manager", "preparer"),
    "resolved": ("admin", "partner", "manager", "preparer"),
    "waived": ("admin", "partner"),
}


class ControlQuestionnaire(Base):
    __tablename__ = "control_questionnaires"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="draft", server_default="draft", index=True)
    owner_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())

    controls: Mapped[list["Control"]] = relationship("Control", back_populates="questionnaire", cascade="all, delete-orphan")


class Control(Base):
    __tablename__ = "controls"
    __table_args__ = (CheckConstraint("status IN ('not_tested', 'effective', 'deficient', 'not_applicable')", name="ck_controls_status"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    questionnaire_id: Mapped[int] = mapped_column(ForeignKey("control_questionnaires.id", ondelete="CASCADE"), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(80), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    risk: Mapped[str | None] = mapped_column(Text, nullable=True)
    assertion: Mapped[str | None] = mapped_column(String(100), nullable=True)
    frequency: Mapped[str | None] = mapped_column(String(50), nullable=True)
    owner_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="not_tested", server_default="not_tested", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())

    questionnaire: Mapped[ControlQuestionnaire] = relationship("ControlQuestionnaire", back_populates="controls")
    tests: Mapped[list["ControlTest"]] = relationship("ControlTest", back_populates="control", cascade="all, delete-orphan")
    deficiencies: Mapped[list["ControlDeficiency"]] = relationship("ControlDeficiency", back_populates="control", cascade="all, delete-orphan")


class ControlTest(Base):
    __tablename__ = "control_tests"
    __table_args__ = (CheckConstraint("result IN ('not_started', 'passed', 'failed', 'inconclusive')", name="ck_control_tests_result"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    control_id: Mapped[int] = mapped_column(ForeignKey("controls.id", ondelete="CASCADE"), nullable=False, index=True)
    procedure: Mapped[str] = mapped_column(Text, nullable=False)
    result: Mapped[str] = mapped_column(String(30), nullable=False, default="not_started", server_default="not_started")
    sample_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evidence_reference: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    tested_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    tested_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())

    control: Mapped[Control] = relationship("Control", back_populates="tests")


class ControlDeficiency(Base):
    __tablename__ = "control_deficiencies"
    __table_args__ = (CheckConstraint("status IN ('open', 'remediated', 'accepted', 'closed')", name="ck_control_deficiencies_status"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    control_id: Mapped[int] = mapped_column(ForeignKey("controls.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    severity: Mapped[str] = mapped_column(String(30), nullable=False, default="moderate", server_default="moderate")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="open", server_default="open", index=True)
    remediation_plan: Mapped[str | None] = mapped_column(Text, nullable=True)
    owner_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    resolved_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())

    control: Mapped[Control] = relationship("Control", back_populates="deficiencies")


class ReviewPoint(Base):
    __tablename__ = "review_points"
    __table_args__ = (CheckConstraint("status IN ('open', 'in_progress', 'resolved', 'waived')", name="ck_review_points_status"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    source_type: Mapped[str] = mapped_column(String(50), nullable=False, default="manual", server_default="manual")
    source_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    priority: Mapped[str] = mapped_column(String(30), nullable=False, default="normal", server_default="normal")
    blocking: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0", index=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="open", server_default="open", index=True)
    assigned_to_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reviewer_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewer_decision: Mapped[str | None] = mapped_column(String(50), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())


REVIEW_SOURCE_MODELS = {
    "control": Control,
    "control_test": ControlTest,
    "control_deficiency": ControlDeficiency,
    "workpaper": Workpaper,
}


def _engagement_status(connection, engagement_id: int) -> str | None:
    return connection.execute(select(Engagement.status).where(Engagement.id == engagement_id)).scalar_one_or_none()


def _prevent_locked_child_mutation(mapper, connection, target) -> None:
    if _engagement_status(connection, target.engagement_id) == "locked":
        raise ValueError("locked engagement controls are immutable")


def _prevent_locked_child_delete(mapper, connection, target) -> None:
    if _engagement_status(connection, target.engagement_id) == "locked":
        raise ValueError("locked engagement controls are immutable")


def _prevent_locked_child_insert(mapper, connection, target) -> None:
    if _engagement_status(connection, target.engagement_id) == "locked":
        raise ValueError("locked engagement controls are immutable")


for _model in (ControlQuestionnaire, Control, ControlTest, ControlDeficiency, ReviewPoint):
    event.listen(_model, "before_insert", _prevent_locked_child_insert)
    event.listen(_model, "before_update", _prevent_locked_child_mutation)
    event.listen(_model, "before_delete", _prevent_locked_child_delete)


@event.listens_for(Session, "before_flush")
def _guard_engagement_lock_boundary(session: Session, flush_context, instances) -> None:
    """Require service-marked lock transitions and block same-flush bypasses."""
    for target in session.dirty:
        if isinstance(target, Engagement):
            history = inspect(target).attrs.status.history
            previous = history.deleted[0] if history.deleted else None
            if target.status == "locked" and previous != "locked" and not getattr(target, "_allow_lock_transition", False):
                raise ValueError("Engagement lock must use the sanctioned approval path")
    for target in session.deleted:
        if isinstance(target, Engagement) and target.status == "locked":
            raise ValueError("locked engagements are immutable")
    for target in (*session.new, *session.dirty):
        if not isinstance(target, (ControlQuestionnaire, Control, ControlTest, ControlDeficiency, ReviewPoint, Workpaper, WorkpaperVersion, WorkpaperEvidenceLink, WorkpaperFindingLink, WorkpaperReviewNote)):
            continue
        engagement_id = getattr(target, "engagement_id", None)
        if engagement_id is None and isinstance(target, (WorkpaperVersion, WorkpaperEvidenceLink, WorkpaperFindingLink, WorkpaperReviewNote)):
            engagement_id = session.scalar(select(Workpaper.engagement_id).where(Workpaper.id == target.workpaper_id))
        engagement = session.get(Engagement, engagement_id) if engagement_id is not None else None
        if engagement is not None and engagement.status == "locked" and not getattr(target, "_allow_successor_creation", False) and not getattr(target, "_allow_locked_successor_mutation", False):
            raise ValueError("locked engagement controls are immutable")


@event.listens_for(Session, "after_flush")
def _clear_lock_transition_markers(session: Session, flush_context) -> None:
    for target in session.dirty:  # a marked row is always a changed one, and reading every loaded row made each flush slower as the client grew
        if isinstance(target, Engagement) and hasattr(target, "_allow_lock_transition"):
            delattr(target, "_allow_lock_transition")


@event.listens_for(Engagement, "before_update")
def _prevent_locked_engagement_mutation(mapper, connection, target) -> None:
    """A locked engagement is an immutable audit boundary.

    The approved -> locked transition is the one sanctioned mutation.  Once
    the database row is already locked, even an attempted unlock or metadata
    edit is rejected before SQL is emitted.
    """
    current_status = connection.execute(select(Engagement.status).where(Engagement.id == target.id)).scalar_one_or_none()
    history = inspect(target).attrs.status.history
    previous_status = history.deleted[0] if history.deleted else current_status
    if current_status == "locked" or (target.status == "locked" and previous_status != "locked" and not getattr(target, "_allow_lock_transition", False)):
        raise ValueError("locked engagements are immutable")


@event.listens_for(Engagement, "before_delete")
def _prevent_locked_engagement_delete(mapper, connection, target) -> None:
    if target.status == "locked" or _engagement_status(connection, target.id) == "locked":
        raise ValueError("locked engagements are immutable")


def unresolved_blocking_review_points(db: Session, engagement_id: int) -> list[ReviewPoint]:
    engagement = db.get(Engagement, engagement_id)
    if engagement is None:
        return []
    return db.scalars(
        select(ReviewPoint).where(
            ReviewPoint.engagement_id == engagement_id,
            ReviewPoint.organization_id == engagement.organization_id,
            ReviewPoint.blocking.is_(True),
            ReviewPoint.status.not_in(("resolved", "waived")),
        ).order_by(ReviewPoint.id)
    ).all()


class ControlService:
    def __init__(self, db: Session):
        self.db = db

    def _scope(self, engagement_id: int, actor_id: int, *, mutable: bool = True) -> tuple[Engagement, User]:
        # Mutations lock the engagement row so they serialise against approve/lock; readers don't.
        engagement = lock_row(self.db, Engagement, engagement_id) if mutable else self.db.get(Engagement, engagement_id)
        actor = self.db.get(User, actor_id)
        if engagement is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Engagement not found")
        if actor is None or actor.organization_id != engagement.organization_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Engagement not found")
        require_role(actor, "admin", "partner", "manager", "preparer")
        if mutable and engagement.status == "locked":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Locked engagement cannot be modified")
        return engagement, actor

    def _scoped_user(self, engagement: Engagement, user_id: int | None) -> int | None:
        if user_id is None:
            return None
        user = self.db.get(User, user_id)
        if user is None or user.organization_id != engagement.organization_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User is outside the engagement organization")
        return user_id

    def _validate_review_source(self, engagement: Engagement, source_type: str, source_id: int | None) -> None:
        if source_id is None:
            return
        model = REVIEW_SOURCE_MODELS.get(source_type)
        if model is not None:
            source = self.db.get(model, source_id)
            if source is None or source.organization_id != engagement.organization_id or source.engagement_id != engagement.id:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review source is outside the engagement")
            return
        if source_type == "finding":
            finding = self.db.get(AuditException, source_id)
            if finding is None or not scoped_to_engagement(self.db, finding, engagement):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review source is outside the engagement")
            return
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Unknown review source type")

    def create_questionnaire(self, engagement_id: int, *, title: str, actor_id: int) -> ControlQuestionnaire:
        engagement, actor = self._scope(engagement_id, actor_id)
        require_role(actor, "admin", "partner", "manager", "preparer")
        questionnaire = ControlQuestionnaire(organization_id=engagement.organization_id, engagement_id=engagement.id, title=title.strip(), owner_user_id=actor.id)
        self.db.add(questionnaire)
        self.db.flush()
        append_activity(self.db, actor_id=actor.id, organization_id=engagement.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="controls.questionnaire_created", object_type="control_questionnaire", object_id=questionnaire.id)
        return questionnaire

    def create_control(self, questionnaire_id: int, *, code: str, title: str, actor_id: int, description: str | None = None, risk: str | None = None, assertion: str | None = None, frequency: str | None = None, owner_user_id: int | None = None) -> Control:
        questionnaire = self.db.get(ControlQuestionnaire, questionnaire_id)
        if questionnaire is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Questionnaire not found")
        engagement, actor = self._scope(questionnaire.engagement_id, actor_id)
        if questionnaire.organization_id != engagement.organization_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Questionnaire not found")
        require_role(actor, "admin", "partner", "manager", "preparer")
        owner_user_id = self._scoped_user(engagement, owner_user_id)
        control = Control(organization_id=engagement.organization_id, engagement_id=engagement.id, questionnaire_id=questionnaire.id, code=code.strip(), title=title.strip(), description=description, risk=risk, assertion=assertion, frequency=frequency, owner_user_id=owner_user_id)
        self.db.add(control)
        self.db.flush()
        append_activity(self.db, actor_id=actor.id, organization_id=engagement.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="controls.control_created", object_type="control", object_id=control.id, metadata={"questionnaire_id": questionnaire.id})
        return control

    def create_test(self, control_id: int, *, procedure: str, actor_id: int, result: str = "not_started", sample_size: int | None = None, evidence_reference: dict[str, Any] | None = None, notes: str | None = None) -> ControlTest:
        control = self.db.get(Control, control_id)
        if control is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Control not found")
        engagement, actor = self._scope(control.engagement_id, actor_id)
        if control.organization_id != engagement.organization_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Control not found")
        require_role(actor, "admin", "partner", "manager", "preparer")
        if result not in CONTROL_TEST_RESULTS:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Unknown control test result")
        control_test = ControlTest(organization_id=engagement.organization_id, engagement_id=engagement.id, control_id=control.id, procedure=procedure.strip(), result=result, sample_size=sample_size, evidence_reference=evidence_reference or {}, notes=notes, tested_by_user_id=actor.id, tested_at=utcnow() if result != "not_started" else None)
        control.status = "effective" if result == "passed" else "deficient" if result == "failed" else control.status
        self.db.add(control_test)
        self.db.flush()
        append_activity(self.db, actor_id=actor.id, organization_id=engagement.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="controls.test_recorded", object_type="control_test", object_id=control_test.id, metadata={"control_id": control.id, "result": result})
        return control_test

    def create_deficiency(self, control_id: int, *, title: str, actor_id: int, severity: str = "moderate", description: str | None = None, remediation_plan: str | None = None, owner_user_id: int | None = None, due_date: date | None = None) -> ControlDeficiency:
        control = self.db.get(Control, control_id)
        if control is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Control not found")
        engagement, actor = self._scope(control.engagement_id, actor_id)
        if control.organization_id != engagement.organization_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Control not found")
        require_role(actor, "admin", "partner", "manager", "preparer")
        owner_user_id = self._scoped_user(engagement, owner_user_id)
        deficiency = ControlDeficiency(organization_id=engagement.organization_id, engagement_id=engagement.id, control_id=control.id, title=title.strip(), description=description, severity=severity, remediation_plan=remediation_plan, owner_user_id=owner_user_id, due_date=due_date)
        control.status = "deficient"
        self.db.add(deficiency)
        self.db.flush()
        if severity.lower() in {"high", "critical"}:
            point = ReviewPoint(organization_id=engagement.organization_id, engagement_id=engagement.id, source_type="control_deficiency", source_id=deficiency.id, title=title.strip(), description=description, priority=severity, blocking=True, created_by_user_id=actor.id)
            self.db.add(point)
            self.db.flush()
            append_activity(self.db, actor_id=actor.id, organization_id=engagement.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="review_point.created", object_type="review_point", object_id=point.id, metadata={"blocking": True, "source_type": "control_deficiency"})
        append_activity(self.db, actor_id=actor.id, organization_id=engagement.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="controls.deficiency_created", object_type="control_deficiency", object_id=deficiency.id, metadata={"control_id": control.id, "severity": severity})
        return deficiency

    def update_deficiency(self, deficiency_id: int, *, actor_id: int, status_value: str | None = None, remediation_plan: str | None = None, owner_user_id: int | None = None, due_date: date | None = None) -> ControlDeficiency:
        deficiency = self.db.get(ControlDeficiency, deficiency_id)
        if deficiency is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Deficiency not found")
        engagement, actor = self._scope(deficiency.engagement_id, actor_id)
        if deficiency.organization_id != engagement.organization_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Deficiency not found")
        control = self.db.get(Control, deficiency.control_id)
        if control is None or control.organization_id != engagement.organization_id or control.engagement_id != engagement.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Deficiency not found")
        require_role(actor, "admin", "partner", "manager", "preparer")
        owner_user_id = self._scoped_user(engagement, owner_user_id)
        if status_value is not None and status_value not in CONTROL_DEFICIENCY_STATUSES:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Unknown deficiency status")
        if status_value is not None:
            deficiency.status = status_value
            if status_value in {"remediated", "accepted", "closed"}:
                deficiency.resolved_by_user_id = actor.id
                deficiency.resolved_at = utcnow()
        if remediation_plan is not None:
            deficiency.remediation_plan = remediation_plan
        if owner_user_id is not None:
            deficiency.owner_user_id = owner_user_id
        if due_date is not None:
            deficiency.due_date = due_date
        append_activity(self.db, actor_id=actor.id, organization_id=engagement.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="controls.deficiency_updated", object_type="control_deficiency", object_id=deficiency.id, metadata={"status": deficiency.status})
        self.db.flush()
        return deficiency

    def create_review_point(self, engagement_id: int, *, title: str, actor_id: int, description: str | None = None, source_type: str = "manual", source_id: int | None = None, priority: str = "normal", blocking: bool = False, assigned_to_user_id: int | None = None) -> ReviewPoint:
        engagement, actor = self._scope(engagement_id, actor_id)
        require_role(actor, "admin", "partner", "manager", "preparer")
        assigned_to_user_id = self._scoped_user(engagement, assigned_to_user_id)
        self._validate_review_source(engagement, source_type, source_id)
        point = ReviewPoint(organization_id=engagement.organization_id, engagement_id=engagement.id, title=title.strip(), description=description, source_type=source_type, source_id=source_id, priority=priority, blocking=blocking, assigned_to_user_id=assigned_to_user_id, created_by_user_id=actor.id)
        self.db.add(point)
        self.db.flush()
        append_activity(self.db, actor_id=actor.id, organization_id=engagement.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="review_point.created", object_type="review_point", object_id=point.id, metadata={"blocking": blocking, "source_type": source_type})
        return point

    def review_queue(self, engagement_id: int, *, actor_id: int) -> list[ReviewPoint]:
        engagement, _ = self._scope(engagement_id, actor_id, mutable=False)
        return self.db.scalars(select(ReviewPoint).where(ReviewPoint.engagement_id == engagement.id, ReviewPoint.organization_id == engagement.organization_id).order_by(ReviewPoint.blocking.desc(), ReviewPoint.id)).all()

    def transition_review_point(self, review_point_id: int, target_status: str, *, actor_id: int, resolution: str | None = None) -> ReviewPoint:
        point = self.db.get(ReviewPoint, review_point_id)
        if point is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review point not found")
        engagement, actor = self._scope(point.engagement_id, actor_id)
        if point.organization_id != engagement.organization_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review point not found")
        if target_status not in REVIEW_POINT_STATES:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Unknown review point status")
        require_role(actor, *REVIEW_POINT_ROLES[target_status])
        if target_status not in REVIEW_POINT_TRANSITIONS.get(point.status, set()):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Invalid review point transition")
        if target_status in {"resolved", "waived"} and not str(resolution or point.resolution or "").strip():
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Resolution is required")
        previous = point.status
        point.status = target_status
        point.resolution = str(resolution).strip() if resolution is not None else point.resolution
        if target_status in {"resolved", "waived"}:
            point.resolved_by_user_id = actor.id
            point.resolved_at = utcnow()
        point.reviewer_user_id = actor.id
        point.reviewer_decision = target_status
        point.reviewed_at = utcnow()
        append_activity(self.db, actor_id=actor.id, organization_id=engagement.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="review_point.status_changed", object_type="review_point", object_id=point.id, metadata={"from_status": previous, "to_status": target_status})
        self.db.flush()
        return point

    def approve_engagement(self, engagement_id: int, *, actor_id: int) -> Engagement:
        engagement, actor = self._scope(engagement_id, actor_id)
        require_role(actor, "admin", "partner")
        if unresolved_blocking_review_points(self.db, engagement.id):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Blocking review points must be resolved before approval")
        if engagement.status not in {"under_review", "approved"}:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Engagement is not ready for partner approval")
        if engagement.status == "approved":
            return engagement
        previous_status = engagement.status
        engagement.status = "approved"
        engagement.approved_by_user_id = actor.id
        engagement.reviewed_by_user_id = actor.id
        engagement.partner_review_state = "approved"
        append_activity(self.db, actor_id=actor.id, organization_id=engagement.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="engagement.approved", object_type="engagement", object_id=engagement.id, metadata={"from_status": previous_status, "to_status": "approved"})
        self.db.flush()
        return engagement

    def lock_engagement(self, engagement_id: int, *, actor_id: int) -> Engagement:
        engagement, actor = self._scope(engagement_id, actor_id)
        require_role(actor, "admin", "partner")
        if engagement.status != "approved":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Engagement must be approved before lock")
        # Review points can still be raised on an approved engagement, so the approval gate is checked again here.
        if unresolved_blocking_review_points(self.db, engagement.id):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Blocking review points must be resolved before lock")
        engagement._allow_lock_transition = True
        engagement.status = "locked"
        engagement.locked_by_user_id = actor.id
        engagement.partner_review_state = "locked"
        append_activity(self.db, actor_id=actor.id, organization_id=engagement.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="engagement.locked", object_type="engagement", object_id=engagement.id, metadata={"from_status": "approved", "to_status": "locked"})
        self.db.flush()
        return engagement


__all__ = [
    "CONTROL_TEST_RESULTS",
    "REVIEW_POINT_STATES",
    "ControlQuestionnaire",
    "Control",
    "ControlTest",
    "ControlDeficiency",
    "ReviewPoint",
    "ControlService",
    "unresolved_blocking_review_points",
]
