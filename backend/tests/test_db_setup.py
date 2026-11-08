import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

import app.main as main
from app.db.session import _engine_options, database_url

client = TestClient(main.app)
BACKEND_DIR = Path(__file__).resolve().parents[1]


def test_readiness_checks_the_database(monkeypatch):
    assert client.get("/health/ready").json() == {"status": "ok", "database": "ok"}
    monkeypatch.setattr(main, "engine", create_engine("sqlite:////nonexistent-dir/x.db"))
    res = client.get("/health/ready")
    assert res.status_code == 503 and res.json()["database"] == "unreachable"
    assert client.get("/health").status_code == 200  # liveness stays independent


def test_database_url_is_required(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="DATABASE_URL is not set"):
        database_url()


def test_server_databases_get_a_checked_sized_pool(monkeypatch):
    monkeypatch.setenv("DB_POOL_SIZE", "7")
    options = _engine_options("postgresql+psycopg2://u:p@db/x")
    assert options["pool_pre_ping"] is True and options["pool_size"] == 7
    assert "pool_pre_ping" not in _engine_options("sqlite:///x.db")


@pytest.mark.parametrize("module", ["app.rules.compliance", "app.audit.planning", "app.tds.models", "app.financials.models"])
def test_any_model_module_imports_on_its_own(module):
    # A fresh interpreter, so nothing else has loaded the other model modules first.
    code = f"import {module}; from sqlalchemy.orm import configure_mappers; configure_mappers()"
    result = subprocess.run([sys.executable, "-c", code], cwd=BACKEND_DIR, capture_output=True, text=True,
                            env={"PATH": "", "PYTHONPATH": str(BACKEND_DIR), "DATABASE_URL": "sqlite://"})
    assert result.returncode == 0, result.stderr[-2000:]


def test_startup_does_not_create_tables(monkeypatch):
    called = []
    monkeypatch.setattr("app.db.base.Base.metadata.create_all", lambda *a, **k: called.append(1))
    main.on_startup()
    assert called == []
