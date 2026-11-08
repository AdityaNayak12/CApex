from sqlalchemy import event
from sqlalchemy.orm import DeclarativeBase, Mapper


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy declarative models."""
    pass


@event.listens_for(Mapper, "before_configured")
def _load_all_models() -> None:
    # Models relate across modules by name ("Engagement"); load every model module before names are resolved,
    # so importing any one module on its own works. Deferred to here to avoid import cycles.
    import app.db.registry  # noqa: F401
