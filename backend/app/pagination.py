"""Opt-in limit/offset for lists that grow with ledger size, with a hard cap on any one response."""
from dataclasses import dataclass

from fastapi import Query, Response
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

MAX_PAGE_SIZE = 5000
TOTAL_HEADER = "X-Total-Count"


@dataclass(frozen=True)
class Page:
    limit: int
    offset: int


def page_params(
    limit: int = Query(MAX_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE, description=f"Rows to return (max {MAX_PAGE_SIZE})"),
    offset: int = Query(0, ge=0, description="Rows to skip"),
) -> Page:
    return Page(limit=limit, offset=offset)


def paginate(db: Session, query: Select, page: Page, response: Response) -> list:
    """Rows for one page of an ordered query; the full match count goes in X-Total-Count."""
    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
    response.headers[TOTAL_HEADER] = str(total)
    return list(db.scalars(query.limit(page.limit).offset(page.offset)).unique())
