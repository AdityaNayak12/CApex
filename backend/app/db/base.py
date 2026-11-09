from sqlalchemy import event, select
from sqlalchemy.orm import DeclarativeBase, Mapper, Session


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy declarative models."""
    pass


def lock_row(db: Session, model: type[Base], pk: int, *extra_where):
    """SELECT ... FOR UPDATE the row, refreshing it so a status read after the lock is current.

    Serialises check-then-write transitions (lock, approve, activate) across concurrent requests.
    shortcut: SQLite ignores FOR UPDATE (dev only); production Postgres enforces it.
    """
    db.flush()  # sessions run autoflush=False; populate_existing would otherwise discard pending edits
    return db.scalar(
        select(model).where(model.id == pk, *extra_where).with_for_update().execution_options(populate_existing=True)
    )


@event.listens_for(Mapper, "before_configured")
def _load_all_models() -> None:
    # Models relate across modules by name ("Engagement"); load every model module before names are resolved,
    # so importing any one module on its own works. Deferred to here to avoid import cycles.
    import app.db.registry  # noqa: F401
