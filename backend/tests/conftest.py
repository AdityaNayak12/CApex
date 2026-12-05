import os

# Must precede the app import: these are read when the app is built.
os.environ.setdefault("ALLOWED_HOSTS", "testserver")
# Tests bind their own in-memory database; this only satisfies the required setting.
os.environ.setdefault("DATABASE_URL", "sqlite://")
# Cheap password hashing; cost 12 makes every register/login take ~0.25 s.
os.environ.setdefault("BCRYPT_ROUNDS", "4")
# The startup cleanup of orphaned evidence files has its own test; elsewhere it would only race the fixtures.
os.environ.setdefault("EVIDENCE_GC_ON_START", "0")

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.session import get_db
from app.auth.rate_limit import limiter
from app.main import app

if os.environ["DATABASE_URL"].startswith("sqlite"):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
else:  # CI's backend-postgres job: the same per-test schema on a real Postgres
    engine = create_engine(os.environ["DATABASE_URL"])
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False)


@pytest.fixture(scope="session", autouse=True)
def _postgres_schema():
    # Creating and dropping ~57 tables per test cost ~1 s each on Postgres; build the schema once, truncate per test.
    if engine.dialect.name == "sqlite":
        yield
        return
    with engine.begin() as conn:
        Base.metadata.drop_all(bind=conn)
        Base.metadata.create_all(bind=conn)
    yield
    with engine.begin() as conn:
        Base.metadata.drop_all(bind=conn)


@pytest.fixture(autouse=True)
def db_session_fixture(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-auth-unit-tests-only-12345")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-google-client-id-12345.apps.googleusercontent.com")
    limiter.reset()
    connection = engine.connect()
    if connection.dialect.name == "sqlite":
        connection.execute(text("PRAGMA foreign_keys=ON"))
    TestingSessionLocal.configure(bind=connection)
    postgres = connection.dialect.name != "sqlite"
    if not postgres:
        Base.metadata.create_all(bind=connection)

    def _override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    yield
    app.dependency_overrides.clear()
    if postgres:
        connection.rollback()
        names = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
        connection.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
        connection.commit()
    else:
        Base.metadata.drop_all(bind=connection)
    connection.close()
