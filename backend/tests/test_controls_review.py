from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.audit.controls import (
    Control,
    ControlQuestionnaire,
    ControlService,
)
from app.audit.planning import Engagement
from app.audit.workpapers import Workpaper, WorkpaperService, WorkpaperVersion
from app.db.base import Base
from app.db.models import AuditActivity, Entity, Organization, User
from app.routers import controls as controls_router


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
    assert not hasattr(row, "_allow_lock_transition")  # one use only: the flush that locked it takes the permission away


def test_a_flush_does_not_scan_every_loaded_row(session, engagement, monkeypatch):
    monkeypatch.setattr(type(session.identity_map), "values", lambda _map: pytest.fail("a flush hook read every loaded row"))
    session.add(Organization(name="Another firm"))
    session.flush()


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


def test_waiving_review_point_requires_resolution(session, engagement):
    row, partner, _ = engagement
    service = ControlService(session)
    point = service.create_review_point(row.id, title="Document waiver", actor_id=partner.id)
    with pytest.raises(HTTPException) as error:
        service.transition_review_point(point.id, "waived", actor_id=partner.id)
    assert error.value.status_code == 422
    assert service.transition_review_point(point.id, "waived", actor_id=partner.id, resolution="Accepted by partner").status == "waived"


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


def test_direct_lock_and_same_flush_child_mutation_are_rejected(session, engagement):
    row, partner, _ = engagement
    service = ControlService(session)
    questionnaire = service.create_questionnaire(row.id, title="Internal controls", actor_id=partner.id)
    control = service.create_control(questionnaire.id, code="AP-01", title="Three-way match", actor_id=partner.id)
    row.status = "locked"
    control.title = "Tampered in same flush"
    with pytest.raises(ValueError, match="sanctioned|immutable"):
        session.commit()


def test_locked_engagement_cannot_be_deleted(session, engagement):
    row, partner, _ = engagement
    service = ControlService(session)
    service.approve_engagement(row.id, actor_id=partner.id)
    service.lock_engagement(row.id, actor_id=partner.id)
    session.commit()
    session.delete(row)
    with pytest.raises(ValueError, match="locked"):
        session.commit()


def test_control_review_ids_are_scoped_to_org_and_engagement(session, engagement):
    row, partner, _ = engagement
    foreign_org = Organization(name="Foreign Controls Firm")
    session.add(foreign_org)
    session.flush()
    foreign_user = User(organization_id=foreign_org.id, email="foreign@controls.example", role="manager")
    foreign_entity = Entity(organization_id=foreign_org.id, name="Foreign Client", materiality_threshold=Decimal("1000"))
    session.add_all([foreign_user, foreign_entity])
    session.flush()
    foreign_engagement = Engagement(organization_id=foreign_org.id, entity_id=foreign_entity.id, name="Foreign engagement", status="under_review")
    session.add(foreign_engagement)
    session.flush()
    foreign_questionnaire = ControlQuestionnaire(organization_id=foreign_org.id, engagement_id=foreign_engagement.id, title="Foreign")
    session.add(foreign_questionnaire)
    session.flush()
    with pytest.raises(HTTPException) as error:
        ControlService(session).create_control(foreign_questionnaire.id, code="F-1", title="Foreign", owner_user_id=foreign_user.id, actor_id=partner.id)
    assert error.value.status_code == 404

    questionnaire = ControlService(session).create_questionnaire(row.id, title="Internal controls", actor_id=partner.id)
    with pytest.raises(HTTPException) as error:
        ControlService(session).create_control(questionnaire.id, code="AP-01", title="Owner", owner_user_id=foreign_user.id, actor_id=partner.id)
    assert error.value.status_code == 404


def test_questionnaire_serialization_hides_same_org_cross_engagement_controls(session, engagement):
    row, partner, _ = engagement
    service = ControlService(session)
    questionnaire = service.create_questionnaire(row.id, title="Engagement A controls", actor_id=partner.id)
    other_entity = Entity(organization_id=row.organization_id, name="Same Firm Client B", materiality_threshold=Decimal("1000"))
    session.add(other_entity)
    session.flush()
    other_engagement = Engagement(
        organization_id=row.organization_id,
        entity_id=other_entity.id,
        name="FY25 controls engagement B",
        period_start=row.period_start,
        period_end=row.period_end,
        status="under_review",
        created_by_user_id=partner.id,
    )
    session.add(other_engagement)
    session.flush()
    other_questionnaire = ControlQuestionnaire(organization_id=row.organization_id, engagement_id=other_engagement.id, title="Engagement B controls")
    session.add(other_questionnaire)
    session.flush()
    valid = Control(organization_id=row.organization_id, engagement_id=row.id, questionnaire_id=questionnaire.id, code="A-1", title="Valid")
    cross_engagement = Control(organization_id=row.organization_id, engagement_id=other_engagement.id, questionnaire_id=questionnaire.id, code="B-1", title="Wrong engagement")
    session.add_all([valid, cross_engagement])
    session.flush()

    malformed_parent = Control(id=999, organization_id=row.organization_id, engagement_id=row.id, questionnaire_id=other_questionnaire.id, code="B-2", title="Wrong questionnaire")
    serialized_questionnaire = ControlQuestionnaire(
        id=questionnaire.id,
        organization_id=row.organization_id,
        engagement_id=row.id,
        title=questionnaire.title,
        controls=[
            Control(id=valid.id, organization_id=valid.organization_id, engagement_id=valid.engagement_id, questionnaire_id=valid.questionnaire_id, code=valid.code, title=valid.title),
            Control(id=cross_engagement.id, organization_id=cross_engagement.organization_id, engagement_id=cross_engagement.engagement_id, questionnaire_id=cross_engagement.questionnaire_id, code=cross_engagement.code, title=cross_engagement.title),
            malformed_parent,
        ],
    )
    payload = controls_router._serialize_questionnaire(serialized_questionnaire)

    assert [control["id"] for control in payload["controls"]] == [valid.id]


def test_review_point_source_and_assignee_are_scoped(session, engagement):
    row, partner, _ = engagement
    foreign_org = Organization(name="Foreign Review Firm")
    session.add(foreign_org)
    session.flush()
    foreign_user = User(organization_id=foreign_org.id, email="foreign-review@controls.example", role="manager")
    foreign_entity = Entity(organization_id=foreign_org.id, name="Foreign Review Client", materiality_threshold=Decimal("1000"))
    session.add_all([foreign_user, foreign_entity])
    session.flush()
    foreign_engagement = Engagement(organization_id=foreign_org.id, entity_id=foreign_entity.id, name="Foreign review engagement", status="under_review")
    session.add(foreign_engagement)
    session.flush()
    foreign_questionnaire = ControlQuestionnaire(organization_id=foreign_org.id, engagement_id=foreign_engagement.id, title="Foreign")
    session.add(foreign_questionnaire)
    session.flush()
    foreign_control = Control(organization_id=foreign_org.id, engagement_id=foreign_engagement.id, questionnaire_id=foreign_questionnaire.id, code="F-1", title="Foreign")
    session.add(foreign_control)
    session.flush()
    service = ControlService(session)
    with pytest.raises(HTTPException) as error:
        service.create_review_point(row.id, title="Foreign source", source_type="control", source_id=foreign_control.id, actor_id=partner.id)
    assert error.value.status_code == 404
    with pytest.raises(HTTPException) as error:
        service.create_review_point(row.id, title="Foreign assignee", assigned_to_user_id=foreign_user.id, actor_id=partner.id)
    assert error.value.status_code == 404


def test_admin_can_approve_and_lock_engagement(session, engagement):
    row, partner, _ = engagement
    admin = User(organization_id=partner.organization_id, email="admin@controls.example", role="admin")
    session.add(admin)
    session.flush()
    service = ControlService(session)
    assert service.approve_engagement(row.id, actor_id=admin.id).status == "approved"
    assert service.lock_engagement(row.id, actor_id=admin.id).status == "locked"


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
    WorkpaperService(session).update(workpaper.id, {"commentary": "refresh again"}, actor_id=partner.id)
    WorkpaperService(session).transition(workpaper.id, "prepared", actor_id=partner.id)
    draft_version = successor.versions[-1]
    draft_version.payload_json = {"tampered": True}
    with pytest.raises(ValueError, match="locked"):
        session.commit()
