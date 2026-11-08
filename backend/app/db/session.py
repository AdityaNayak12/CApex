import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session


def database_url() -> str:
    url = os.getenv("DATABASE_URL")
    if not url:
        # No silent fallback: a missing setting must not quietly put production data in a local file.
        raise RuntimeError(
            "DATABASE_URL is not set. Use a postgresql+psycopg2:// URL in production; "
            "for local development, sqlite:///./ledger_scrutiny.db works."
        )
    return url


def _engine_options(url: str) -> dict:
    if url.startswith("sqlite"):
        return {"connect_args": {"check_same_thread": False}}
    return {
        "pool_pre_ping": True,  # drop connections the server or a proxy closed while idle
        "pool_recycle": 1800,
        "pool_size": int(os.getenv("DB_POOL_SIZE", "5")),
        "max_overflow": int(os.getenv("DB_MAX_OVERFLOW", "10")),
    }


DATABASE_URL = database_url()
engine = create_engine(DATABASE_URL, **_engine_options(DATABASE_URL))
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db():
    """FastAPI dependency to provide a database session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
