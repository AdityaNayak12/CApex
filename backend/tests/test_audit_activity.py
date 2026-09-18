import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.activity import append_activity, require_role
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
def user(session):
    organization = Organization(name="Test Org")
    session.add(organization)
    session.flush()
    row = User(organization_id=organization.id, email="preparer@example.com")
    session.add(row)
    session.flush()
    return row


def test_append_activity_defaults_metadata_to_empty_object(session, user):
    row = append_activity(
        session,
        actor_id=user.id,
        organization_id=user.organization_id,
        action="engagement.created",
        object_type="engagement",
        object_id=7,
    )

    session.commit()

    assert isinstance(row, AuditActivity)
    assert row.metadata_json == {}


def test_append_activity_copies_safe_metadata(session, user):
    metadata = {"status": "draft"}

    row = append_activity(
        session,
        actor_id=user.id,
        organization_id=user.organization_id,
        action="engagement.created",
        object_type="engagement",
        object_id=7,
        metadata=metadata,
    )
    metadata["status"] = "approved"

    assert row.metadata_json == {"status": "draft"}


def test_require_role_rejects_preparer(user):
    user.role = "preparer"

    with pytest.raises(HTTPException) as error:
        require_role(user, "partner")

    assert error.value.status_code == 403


def test_require_role_allows_matching_role(user):
    user.role = "partner"

    assert require_role(user, "manager", "partner") is None


def test_append_activity_rejects_actor_from_other_organization(session, user):
    other_organization = Organization(name="Other Org")
    session.add(other_organization)
    session.flush()
    other_user = User(organization_id=other_organization.id, email="other@example.com")
    session.add(other_user)
    session.flush()

    with pytest.raises(HTTPException) as error:
        append_activity(
            session,
            actor_id=other_user.id,
            organization_id=user.organization_id,
            action="engagement.created",
            object_type="engagement",
            object_id=7,
        )

    assert error.value.status_code == 403


def test_append_activity_rejects_entity_from_other_organization(session, user):
    other_organization = Organization(name="Other Org")
    session.add(other_organization)
    session.flush()
    other_entity = Entity(
        organization_id=other_organization.id,
        name="Other Entity",
        materiality_threshold=100,
    )
    session.add(other_entity)
    session.flush()

    with pytest.raises(HTTPException) as error:
        append_activity(
            session,
            actor_id=user.id,
            organization_id=user.organization_id,
            action="entity.updated",
            object_type="entity",
            object_id=other_entity.id,
            entity_id=other_entity.id,
        )

    assert error.value.status_code == 403


def test_require_role_rejects_unknown_role():
    class UnknownRoleUser:
        role = "auditor"

    with pytest.raises(HTTPException) as error:
        require_role(UnknownRoleUser(), "auditor")

    assert error.value.status_code == 403


def test_user_role_rejects_unknown_value(session):
    with pytest.raises(ValueError):
        User(organization_id=1, email="unknown@example.com", role="auditor")


def test_database_role_constraint_rejects_unknown_value(session, user):
    with pytest.raises(IntegrityError):
        session.execute(
            insert(User).values(
                organization_id=user.organization_id,
                email="invalid@example.com",
                role="auditor",
            )
        )
        session.commit()

    session.rollback()


def test_audit_activity_cannot_be_updated(session, user):
    row = append_activity(
        session,
        actor_id=user.id,
        organization_id=user.organization_id,
        action="engagement.created",
        object_type="engagement",
        object_id=7,
    )
    session.commit()
    row.action = "engagement.deleted"

    with pytest.raises(ValueError, match="immutable"):
        session.flush()

    session.rollback()


def test_audit_activity_cannot_be_deleted(session, user):
    row = append_activity(
        session,
        actor_id=user.id,
        organization_id=user.organization_id,
        action="engagement.created",
        object_type="engagement",
        object_id=7,
    )
    session.commit()
    session.delete(row)

    with pytest.raises(ValueError, match="immutable"):
        session.flush()

    session.rollback()


def test_organization_delete_cascades_activity_cleanup(session, user):
    row = append_activity(
        session,
        actor_id=user.id,
        organization_id=user.organization_id,
        action="engagement.created",
        object_type="engagement",
        object_id=7,
    )
    row_id = row.id
    session.commit()
    organization = session.get(Organization, user.organization_id)
    session.delete(organization)
    session.commit()

    assert session.get(AuditActivity, row_id) is None
