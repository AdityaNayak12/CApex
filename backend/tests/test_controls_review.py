from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.audit.controls import (
    Control,
    ControlDeficiency,
    ControlQuestionnaire,
    ControlService,
    ControlTest,
    ReviewPoint,
)
from app.audit.planning import Engagement
from app.audit.workpapers import Workpaper, WorkpaperService, WorkpaperVersion
from app.db.base import Base
from app.db.models import AuditActivity, Entity, Organization, User


@pytest.fixture
def session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    with Session(engine) as db:
        db.connection().exec_driver_sql("PRAGMA foreign_keys=ON")
        yield db


@pytest.fixture
def engagement(session):
    organization = Organization(name="Controls Firm")
    session.add(organization)
    session.flush()
    partner = User(organization_id=organization.id, email="partner@controls.example", role="partner")
    manager = User(organization_id=organization.id, email="manager@controls.example", role="manager")
    entity = Entity(organization_id=organization.id, name="Controls Client", materiality_threshold=Decimal("1000"))
    session.add_all([partner, manager, entity])
    session.flush()
    row = Engagement(
        organization_id=organization.id,
        entity_id=entity.id,
        name="FY25 controls engagement",
        period_start=date(2025, 4, 1),
        period_end=date(2026, 3, 31),
        status="under_review",
        created_by_user_id=partner.id,
    )
    session.add(row)
    session.flush()
    return row, partner, manager


def test_controls_questionnaire_tests_and_deficiency_are_engagement_scoped(session, engagement):
    row, partner, _ = engagement
    service = ControlService(session)
    questionnaire = service.create_questionnaire(row.id, title="Internal controls", actor_id=partner.id)
    control = service.create_control(questionnaire.id, code="AP-01", title="Three-way match", actor_id=partner.id)
    control_test = service.create_test(control.id, procedure="Inspect sample invoices", result="passed", actor_id=partner.id)
    deficiency = service.create_deficiency(control.id, title="Missing approval", severity="high", actor_id=partner.id)

    assert questionnaire.engagement_id == row.id
    assert control.engagement_id == row.id
    assert control_test.engagement_id == row.id
    assert deficiency.engagement_id == row.id
    assert session.scalars(select(AuditActivity).where(AuditActivity.engagement_id == row.id)).all()


def test_partner_approval_requires_resolved_blocking_review_points(session, engagement):
    row, partner, manager = engagement
    service = ControlService(session)
    point = service.create_review_point(row.id, title="Clear material deficiency", blocking=True, actor_id=manager.id)

    with pytest.raises(HTTPException) as error:
        service.approve_engagement(row.id, actor_id=partner.id)
    assert error.value.status_code == 409

    service.transition_review_point(point.id, "resolved", actor_id=manager.id, resolution="Remediated")
    assert service.approve_engagement(row.id, actor_id=partner.id).status == "approved"


def test_only_partner_can_lock_engagement_and_lock_activity_is_immutable(session, engagement):
    row, partner, manager = engagement
    service = ControlService(session)
    service.approve_engagement(row.id, actor_id=partner.id)

    with pytest.raises(HTTPException) as error:
        service.lock_engagement(row.id, actor_id=manager.id)
    assert error.value.status_code == 403

    service.lock_engagement(row.id, actor_id=partner.id)
    assert row.status == "locked"
    assert session.scalar(select(AuditActivity).where(AuditActivity.action == "engagement.locked")) is not None


def test_review_queue_scopes_to_organization_and_supports_resolution(session, engagement):
    row, partner, manager = engagement
    service = ControlService(session)
    point = service.create_review_point(row.id, title="Manager review", blocking=False, actor_id=manager.id)
    assert service.review_queue(row.id, actor_id=partner.id) == [point]
    service.transition_review_point(point.id, "in_progress", actor_id=manager.id)
    service.transition_review_point(point.id, "resolved", actor_id=partner.id, resolution="Reviewed")
    assert service.review_queue(row.id, actor_id=partner.id)[0].status == "resolved"
    assert point.reviewer_user_id == partner.id
    assert point.reviewer_decision == "resolved"


def test_locked_engagement_blocks_direct_control_mutation(session, engagement):
    row, partner, _ = engagement
    service = ControlService(session)
    questionnaire = service.create_questionnaire(row.id, title="Internal controls", actor_id=partner.id)
    control = service.create_control(questionnaire.id, code="AP-01", title="Three-way match", actor_id=partner.id)
    service.approve_engagement(row.id, actor_id=partner.id)
    service.lock_engagement(row.id, actor_id=partner.id)

    control.title = "Tampered"
    with pytest.raises(ValueError, match="locked"):
        session.commit()


def test_locked_engagement_rejects_direct_unlock_and_new_control_rows(session, engagement):
    row, partner, _ = engagement
    service = ControlService(session)
    service.approve_engagement(row.id, actor_id=partner.id)
    service.lock_engagement(row.id, actor_id=partner.id)
    session.commit()

    row.status = "under_review"
    with pytest.raises(ValueError, match="locked"):
        session.commit()
    session.rollback()

    session.add(ControlQuestionnaire(organization_id=row.organization_id, engagement_id=row.id, title="Bypass"))
    with pytest.raises(ValueError, match="locked"):
        session.flush()


def test_admin_cannot_approve_engagement(session, engagement):
    row, partner, _ = engagement
    admin = User(organization_id=partner.organization_id, email="admin@controls.example", role="admin")
    session.add(admin)
    session.flush()
    with pytest.raises(HTTPException) as error:
        ControlService(session).approve_engagement(row.id, actor_id=admin.id)
    assert error.value.status_code == 403


def test_locked_engagement_allows_only_workpaper_successor_version(session, engagement):
    row, partner, _ = engagement
    workpaper = Workpaper(
        organization_id=row.organization_id,
        engagement_id=row.id,
        entity_id=row.entity_id,
        workpaper_type="account_rollforward",
        name="Roll-forward",
        status="draft",
        version=1,
    )
    session.add(workpaper)
    session.flush()
    session.add(WorkpaperVersion(workpaper=workpaper, version_number=1, status="draft", payload_json={"rows": [1]}))
    session.flush()
    WorkpaperService(session).transition(workpaper.id, "prepared", actor_id=partner.id)
    WorkpaperService(session).transition(workpaper.id, "manager_review", actor_id=partner.id)
    WorkpaperService(session).transition(workpaper.id, "partner_review", actor_id=partner.id)
    WorkpaperService(session).transition(workpaper.id, "approved", actor_id=partner.id)
    WorkpaperService(session).transition(workpaper.id, "locked", actor_id=partner.id)
    service = ControlService(session)
    service.approve_engagement(row.id, actor_id=partner.id)
    service.lock_engagement(row.id, actor_id=partner.id)
    successor = WorkpaperService(session).update(workpaper.id, {"commentary": "refresh"}, actor_id=partner.id)
    assert successor.version == 2
    assert successor.versions[-1].status == "draft"
