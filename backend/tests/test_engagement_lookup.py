from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.audit.activity import get_engagement
from app.audit.planning import Engagement, EngagementMember
from app.db.models import Entity, Organization, User
from conftest import TestingSessionLocal


def test_lookup_is_firm_scoped_and_refuses_clients_unless_asked():
    db = TestingSessionLocal()
    firm, other = Organization(name="Firm"), Organization(name="Other")
    db.add_all([firm, other])
    db.flush()
    entity = Entity(organization_id=firm.id, name="Client", materiality_threshold=Decimal("1"))
    db.add(entity)
    db.flush()
    engagement = Engagement(organization_id=firm.id, entity_id=entity.id, name="FY25", period_start=date(2025, 4, 1), period_end=date(2026, 3, 31))
    preparer = User(organization_id=firm.id, email="p@firm.com", role="preparer")
    client = User(organization_id=firm.id, email="c@firm.com", role="client")
    outsider = User(organization_id=other.id, email="o@other.com", role="admin")
    db.add_all([engagement, preparer, client, outsider])
    db.flush()

    assert get_engagement(db, engagement.id, preparer).id == engagement.id
    with pytest.raises(HTTPException) as refused:
        get_engagement(db, engagement.id, client)
    assert refused.value.status_code == 403
    # Clients see only engagements they are a member of.
    with pytest.raises(HTTPException) as not_member:
        get_engagement(db, engagement.id, client, auditors_only=False)
    assert not_member.value.status_code == 404
    db.add(EngagementMember(engagement_id=engagement.id, user_id=client.id, role="client"))
    db.flush()
    assert get_engagement(db, engagement.id, client, auditors_only=False).id == engagement.id
    with pytest.raises(HTTPException) as hidden:
        get_engagement(db, engagement.id, outsider)
    assert hidden.value.status_code == 404
    db.close()
