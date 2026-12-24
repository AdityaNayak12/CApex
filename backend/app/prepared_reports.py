"""Builds the large reports after every import, and after a restart, so nobody waits for them on a first visit.

One thread in the web process does it, a client at a time and a report at a time, so a person who opens another
client waits for at most one of these builds.
shortcut: with Redis the imports run in a worker process, which cannot reach the web process's reports; there the
first visit still builds them. Queue the client through Redis if a deployment ever needs both.
"""

import logging
import threading
from collections.abc import Callable
from typing import Any

from fastapi import HTTPException
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session, SessionTransaction

from app.db.models import FinancialPeriod, ImportBatch
from app.db.session import SessionLocal
from app.ingestion.schema import BatchStatus

logger = logging.getLogger(__name__)

_SESSION_KEY = "prepare_reports_for"
_changed = threading.Condition()
_waiting: dict[int, None] = {}  # entity ids in order, each once
_thread: threading.Thread | None = None


def prepare_after_commit(session: Session, entity_id: int) -> None:
    """Prepare this client's reports once the transaction ends: until then other sessions cannot read its rows."""
    session.info.setdefault(_SESSION_KEY, set()).add(entity_id)


@event.listens_for(Session, "after_transaction_end")
def _transaction_ended(session: Session, transaction: SessionTransaction) -> None:
    # No parent: the whole transaction, not a savepoint in it. After a rollback the reports are still current, so
    # preparing them again only reads their stamps.
    if transaction.parent is None and _SESSION_KEY in session.info:
        _add(session.info.pop(_SESSION_KEY))


def start() -> None:
    """Called by the API as it starts. Without it imports queue nothing, as in scripts, workers and tests."""
    global _thread
    with _changed:
        _thread = threading.Thread(target=_run, name="prepare-reports", daemon=True)
        _thread.start()


def stop() -> None:
    global _thread
    with _changed:
        _thread = None
        _waiting.clear()
        _changed.notify_all()


def _add(entity_ids: Any) -> None:
    with _changed:
        if _thread is not None:
            _waiting.update(dict.fromkeys(entity_ids))
            _changed.notify_all()


def _stopped() -> bool:
    return _thread is not threading.current_thread()


def _run() -> None:
    try:
        with SessionLocal() as db:
            _add(imported_entities(db))
    except Exception:
        logger.exception("Could not list the clients whose reports to prepare")
    while True:
        with _changed:
            _changed.wait_for(lambda: _waiting or _stopped())
            if _stopped():
                return
            entity_id = next(iter(_waiting))
            del _waiting[entity_id]  # an import that lands from here on queues the client again
        try:
            with SessionLocal() as db:
                prepare_entity(db, entity_id, _stopped)
        except Exception:
            if not _stopped():
                logger.exception("Could not prepare the reports of entity %s", entity_id)


def imported_entities(db: Session) -> list[int]:
    """Every client with imported books, the latest import first."""
    return list(db.scalars(
        select(ImportBatch.entity_id).where(ImportBatch.status == BatchStatus.ACTIVE.value)
        .group_by(ImportBatch.entity_id).order_by(func.max(ImportBatch.id).desc())
    ))


def prepare_entity(db: Session, entity_id: int, stopped: Callable[[], bool] = lambda: False) -> None:
    from app.audit.planning import Engagement  # the routers import the ingestion code that imports this module
    from app.ingestion.datasets import dataset_summary
    from app.routers.analytics import prepare_analytics
    from app.routers.financials import prepare_mapping, prepare_statements

    for period_start in db.scalars(
        select(FinancialPeriod.period_start).join(ImportBatch, ImportBatch.financial_period_id == FinancialPeriod.id)
        .where(ImportBatch.entity_id == entity_id, ImportBatch.status == BatchStatus.ACTIVE.value).distinct()
    ).all():
        dataset_summary(db, entity_id, period_start, store=True)
    engagement_ids = db.scalars(
        select(Engagement.id).where(Engagement.entity_id == entity_id).order_by(Engagement.period_end.desc(), Engagement.id.desc())
    ).all()
    for engagement_id in engagement_ids:
        for prepare in (prepare_analytics, prepare_mapping, prepare_statements):
            if stopped():
                return
            try:
                prepare(db, db.get(Engagement, engagement_id))
            except HTTPException as exc:  # such as no constitution yet: the page tells the user the same
                logger.info("%s skipped for engagement %s: %s", prepare.__name__, engagement_id, exc.detail)
            except Exception:
                db.rollback()
                if stopped():
                    return
                logger.exception("%s failed for engagement %s", prepare.__name__, engagement_id)
