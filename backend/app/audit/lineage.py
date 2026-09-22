"""Small, central scope predicates used by every cross-phase link.

Legacy rows predate an engagement foreign key.  They are accepted only when
there is exactly one engagement for the entity and period; a matching entity
alone is never sufficient.
"""
from __future__ import annotations

from datetime import date
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.planning import Engagement
from app.db.models import JournalEntry, JournalLine


def unambiguous_legacy_engagement(db: Session, *, entity_id: int, period_start: date | None, period_end: date | None) -> int | None:
    query = select(Engagement.id).where(Engagement.entity_id == entity_id)
    if period_start is not None:
        query = query.where(Engagement.period_start == period_start)
    if period_end is not None:
        query = query.where(Engagement.period_end == period_end)
    ids = list(db.scalars(query.limit(2)).all())
    return ids[0] if len(ids) == 1 else None


def scoped_to_engagement(db: Session, row: object, engagement: Engagement) -> bool:
    """Return true only for an exact engagement/entity/period lineage."""
    row_engagement = getattr(row, "engagement_id", None)
    if row_engagement is not None:
        return row_engagement == engagement.id
    if getattr(row, "entity_id", None) != engagement.entity_id:
        return False
    return unambiguous_legacy_engagement(
        db,
        entity_id=engagement.entity_id,
        period_start=getattr(row, "period_start", None),
        period_end=getattr(row, "period_end", None),
    ) == engagement.id


def journal_entry_scoped(db: Session, entry: JournalEntry, engagement: Engagement) -> bool:
    if entry.entity_id != engagement.entity_id:
        return False
    if engagement.period_start is not None and entry.posting_date < engagement.period_start:
        return False
    if engagement.period_end is not None and entry.posting_date > engagement.period_end:
        return False
    # If the batch carries a financial period, require the exact period dates.
    period = getattr(entry.import_batch, "financial_period", None)
    if period is not None and (
        engagement.period_start is not None and period.period_start != engagement.period_start
        or engagement.period_end is not None and period.period_end != engagement.period_end
    ):
        return False
    return True


def journal_line_scoped(db: Session, line_id: int | None, engagement: Engagement) -> bool:
    if line_id is None:
        return False
    line = db.scalar(select(JournalLine).where(JournalLine.id == line_id))
    return line is not None and journal_entry_scoped(db, line.journal_entry, engagement)


__all__ = ["journal_entry_scoped", "journal_line_scoped", "scoped_to_engagement", "unambiguous_legacy_engagement"]
