from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.planning import (
    AuditTask,
    Engagement,
    EngagementMember,
    MaterialityAssessment,
    SamplingPlan,
    calculate_sample_size,
    transition_planning,
)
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
    organization = Organization(name="Planning Firm")
    session.add(organization)
    session.flush()
    user = User(
        organization_id=organization.id,
        email="partner@example.com",
        role="partner",
    )
    entity = Entity(
        organization_id=organization.id,
        name="Planning Client",
        materiality_threshold=Decimal("1000.00"),
    )
    session.add_all([user, entity])
    session.flush()
    row = Engagement(
        organization_id=organization.id,
        entity_id=entity.id,
        name="FY25 audit",
        period_start=date(2025, 4, 1),
        period_end=date(2026, 3, 31),
        created_by_user_id=user.id,
    )
    session.add(row)
    session.flush()
    return row, user


def test_planning_lifecycle_requires_valid_transition_and_records_activity(session, engagement):
    row, partner = engagement
    assert transition_planning(session, row, "prepared", partner).status == "prepared"
    assert transition_planning(session, row, "under_review", partner).status == "under_review"
    assert transition_planning(session, row, "approved", partner).status == "approved"
    assert transition_planning(session, row, "locked", partner).status == "locked"

    actions = session.scalars(
        select(AuditActivity).where(AuditActivity.engagement_id == row.id).order_by(AuditActivity.id)
    ).all()
    assert [action.metadata_json["to_status"] for action in actions] == [
        "prepared",
        "under_review",
        "approved",
        "locked",
    ]


def test_rejection_requires_note_and_returns_to_draft(session, engagement):
    row, partner = engagement
    row.status = "under_review"
    session.flush()

    with pytest.raises(HTTPException) as error:
        transition_planning(session, row, "draft", partner)
    assert error.value.status_code == 422

    transition_planning(session, row, "draft", partner, note="Add signed engagement letter")
    assert row.status == "draft"
    assert row.rejection_note == "Add signed engagement letter"


def test_invalid_transition_and_locked_engagement_are_rejected(session, engagement):
    row, partner = engagement
    with pytest.raises(HTTPException) as error:
        transition_planning(session, row, "approved", partner)
    assert error.value.status_code == 409

    transition_planning(session, row, "prepared", partner)
    transition_planning(session, row, "under_review", partner)
    transition_planning(session, row, "approved", partner)
    transition_planning(session, row, "locked", partner)
    with pytest.raises(HTTPException) as error:
        transition_planning(session, row, "draft", partner, note="change")
    assert error.value.status_code == 409


def test_calculation_inputs_and_results_are_persisted(session, engagement):
    row, _ = engagement
    materiality = MaterialityAssessment(
        engagement_id=row.id,
        benchmark="profit_before_tax",
        benchmark_value=Decimal("100000"),
        percentage=Decimal("5"),
        overall_materiality=Decimal("5000"),
        performance_materiality=Decimal("3750"),
        inputs_json={"benchmark_value": "100000", "percentage": "5"},
        calculation_result={"overall_materiality": "5000.00"},
    )
    sampling = SamplingPlan(
        engagement_id=row.id,
        population_name="Revenue transactions",
        population_size=1000,
        method="random",
        sample_size=91,
        random_seed="fy25-revenue",
        inputs_json={"population_size": 1000, "confidence_level": "95"},
        calculation_result={"sample_size": 91},
    )
    session.add_all([materiality, sampling])
    session.commit()

    assert session.get(MaterialityAssessment, materiality.id).calculation_result == {"overall_materiality": "5000.00"}
    assert session.get(SamplingPlan, sampling.id).inputs_json["population_size"] == 1000


def test_audit_task_has_engagement_owner(session, engagement):
    row, partner = engagement
    task = AuditTask(
        engagement_id=row.id,
        title="Obtain bank confirmations",
        assigned_to_user_id=partner.id,
    )
    session.add(task)
    session.commit()
    assert session.get(AuditTask, task.id).engagement_id == row.id


def test_member_role_is_restricted_to_known_user_roles(session, engagement):
    row, partner = engagement
    with pytest.raises(ValueError):
        EngagementMember(engagement_id=row.id, user_id=partner.id, role="auditor")

    with pytest.raises(IntegrityError):
        session.execute(
            text("INSERT INTO engagement_members (engagement_id, user_id, role, is_active) VALUES (:engagement_id, :user_id, :role, 1)"),
            {"engagement_id": row.id, "user_id": partner.id, "role": "auditor"},
        )
    session.rollback()


def test_sample_size_rounds_decimal_ratio_up_at_boundary():
    # N=99 and a 1% tolerable error produce an exact Decimal ratio of 98;
    # the boundary must not be changed by binary float conversion.
    result = calculate_sample_size(
        {
            "population_size": 99,
            "confidence_level": "95",
            "tolerable_error": "1",
            "expected_error": "50",
        }
    )
    assert result["sample_size"] == 98

def test_sa530_sample_size_validity():
    # SA 530 requirement: sample size must be sufficient to reduce sampling risk
    # This should be accepted as sample_size >= minimum_sample
    result = calculate_sample_size({
        "population_size": 1000,
        "confidence_level": "95",
        "tolerable_error": "5",
        "expected_error": "0",
        "method": "random",
        "sample_size": 100
    })
    assert result["sample_size"] == 100

    # This should be rejected because sample size is too small (undersized)
    with pytest.raises(ValueError, match="SA 530 violation: Sample size 10 is below the statistically required minimum"):
        calculate_sample_size({
            "population_size": 1000,
            "confidence_level": "95",
            "tolerable_error": "5",
            "expected_error": "0",
            "method": "random",
            "sample_size": 10
        })

def test_sa530_selection_method_validity():
    # SA 530 requirement: selection method must provide each unit a chance of selection
    with pytest.raises(ValueError, match="SA 530 violation: Sampling method 'haphazard' does not provide each unit a chance of selection"):
        calculate_sample_size({
            "population_size": 1000,
            "confidence_level": "95",
            "tolerable_error": "5",
            "expected_error": "0",
            "method": "haphazard"
        })
