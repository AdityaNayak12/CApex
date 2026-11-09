from app import settings
from app.settings import database_url
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


def _engine_options(url: str) -> dict:
    if url.startswith("sqlite"):
        return {"connect_args": {"check_same_thread": False}}
    return {
        "pool_pre_ping": True,  # drop connections the server or a proxy closed while idle
        "pool_recycle": 1800,
        "pool_size": settings.db_pool_size(),
        "max_overflow": settings.db_max_overflow(),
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
