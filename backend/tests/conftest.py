import os

# Must precede the app import: these are read when the app is built.
os.environ.setdefault("ALLOWED_HOSTS", "testserver")
# Tests bind their own in-memory database; this only satisfies the required setting.
os.environ.setdefault("DATABASE_URL", "sqlite://")
# Cheap password hashing; cost 12 makes every register/login take ~0.25 s.
os.environ.setdefault("BCRYPT_ROUNDS", "4")

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.session import get_db
from app.auth.rate_limit import limiter
from app.main import app

engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False)


@pytest.fixture(autouse=True)
def db_session_fixture(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-auth-unit-tests-only-12345")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-google-client-id-12345.apps.googleusercontent.com")
    limiter.reset()
    connection = engine.connect()
    connection.execute(text("PRAGMA foreign_keys=ON"))
    TestingSessionLocal.configure(bind=connection)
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
    Base.metadata.drop_all(bind=connection)
    connection.close()
