import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.audit.activity import append_activity, require_role
from app.db.base import Base
from app.db.models import AuditActivity, Organization, User


@pytest.fixture
def session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    with Session(engine) as db:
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
