from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from app.audit import controls as controls_module
from app.audit.controls import ControlService
from app.audit.planning import Engagement
from app.db import base as base_module
from app.db.base import Base, lock_row
from app.db.models import Entity, Organization, User


@pytest.fixture
def session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    with Session(engine, autoflush=False) as db:
        yield db


@pytest.fixture
def engagement(session):
    org = Organization(name="Lock Firm")
    session.add(org)
    session.flush()
    partner = User(organization_id=org.id, email="p@lock.example", role="partner")
    entity = Entity(organization_id=org.id, name="Lock Client", materiality_threshold=Decimal("1000"))
    session.add_all([partner, entity])
    session.flush()
    row = Engagement(organization_id=org.id, entity_id=entity.id, name="FY25", period_start=date(2025, 4, 1),
                     period_end=date(2026, 3, 31), status="approved", created_by_user_id=partner.id)
    session.add(row)
    session.flush()
    return row, partner


def test_lock_row_emits_for_update_on_postgres(session, engagement):
    row, _ = engagement
    captured = []
    real_scalar = session.scalar
    session.scalar = lambda stmt, *a, **k: (captured.append(stmt), real_scalar(stmt, *a, **k))[1]
    lock_row(session, Engagement, row.id)
    assert "FOR UPDATE" in str(captured[0].compile(dialect=postgresql.dialect()))


def test_lock_row_refreshes_stale_loaded_row(session, engagement):
    row, _ = engagement
    session.commit()
    assert row.status == "approved"  # loaded into the identity map
    # Another transaction locks the engagement behind this session's back.
    session.execute(update(Engagement).where(Engagement.id == row.id).values(status="locked"), execution_options={"synchronize_session": False})
    assert row.status == "approved"  # stale
    assert lock_row(session, Engagement, row.id).status == "locked"


def test_lock_row_keeps_pending_edits(session, engagement):
    row, _ = engagement
    row.name = "renamed"  # unflushed; autoflush is off
    assert lock_row(session, Engagement, row.id).name == "renamed"


def test_lock_row_respects_extra_where(session, engagement):
    row, _ = engagement
    assert lock_row(session, Engagement, row.id, Engagement.organization_id == row.organization_id + 1) is None


def test_engagement_transitions_take_the_row_lock(session, engagement, monkeypatch):
    row, partner = engagement
    seen = []
    real = base_module.lock_row
    monkeypatch.setattr(controls_module, "lock_row", lambda db, model, pk, *w: (seen.append((model, pk)), real(db, model, pk, *w))[1])
    ControlService(session).lock_engagement(row.id, actor_id=partner.id)
    assert (Engagement, row.id) in seen
