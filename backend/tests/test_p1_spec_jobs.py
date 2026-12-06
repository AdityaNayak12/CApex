"""Acceptance tests for the P1 spec item H10: background jobs when REDIS_URL is set, inline when it is not.

Written from the acceptance criteria. Redis is fakeredis; the worker is run in-process through runner.run_job.
Each test gets its own SQLite file, because the worker opens its own session and must see the request's rows.
"""

import io
import re
import uuid
from datetime import date
from pathlib import Path

import fakeredis
import pytest
from fastapi.testclient import TestClient
from rq import Queue
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

from app import jobs
from app.audit.immutability import LOCKED_ENGAGEMENT_MESSAGE
from app.audit.planning import Engagement
from app.auth.security import create_access_token, hash_password
from app.db.base import Base
from app.db.models import ImportBatch, ScrutinyRun, User
from app.db.session import get_db
from app.jobs import runner
from app.jobs.models import BackgroundJob
from app.main import app
from app.routers import uploads as uploads_router
from test_api_integration import _gl_bytes
from conftest import sign_up

client = TestClient(app)
PASSWORD = "Password123!"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
GOLDEN = (Path(__file__).parent / "fixtures" / "golden_tally.xml").read_bytes()
# Parses, but has no vouchers: the canonical import refuses it (422), as the connector tests do.
NO_VOUCHER_XML = re.sub(rb"<VOUCHER\b.*?</VOUCHER>", b"", GOLDEN, flags=re.S)
FY25 = {"period_start": "2025-04-01", "period_end": "2026-03-31"}


@pytest.fixture
def own_db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'jobs.db'}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _foreign_keys_on(dbapi_connection, _record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)

    def _get_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _get_db
    monkeypatch.setattr(runner, "SessionLocal", factory)
    monkeypatch.setenv("EVIDENCE_STORAGE_ROOT", str(tmp_path))
    monkeypatch.delenv("REDIS_URL", raising=False)
    yield factory
    app.dependency_overrides.pop(get_db, None)
    engine.dispose()


class RedisMode:
    """Switches the app between inline (no REDIS_URL) and queued (REDIS_URL set, jobs go to the fake queue)."""

    def __init__(self, monkeypatch, *, is_async: bool):
        self._monkeypatch = monkeypatch
        self.queue = Queue(jobs.QUEUE_NAME, connection=fakeredis.FakeStrictRedis(), is_async=is_async)
        monkeypatch.setattr(jobs, "get_queue", lambda: self.queue)

    def enable(self) -> None:
        self._monkeypatch.setenv("REDIS_URL", "redis://fake:6379/0")

    def disable(self) -> None:
        self._monkeypatch.delenv("REDIS_URL", raising=False)


@pytest.fixture
def redis_mode(monkeypatch, own_db):
    """Queued jobs are stored but never run (no worker), so the job stays 'queued' for the test to inspect."""
    return RedisMode(monkeypatch, is_async=True)


def _register(own_db) -> tuple[dict[str, str], int]:
    email = f"{uuid.uuid4().hex}@example.com"
    response = sign_up(client, {"organization_name": f"Jobs {uuid.uuid4().hex}", "email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    with own_db() as db:
        org_id = db.scalar(select(User.organization_id).where(User.email == email))
    return {"Authorization": f"Bearer {response.json()['access_token']}"}, org_id


def _user(own_db, org_id: int, role: str, *, active: bool = True) -> tuple[dict[str, str], int]:
    with own_db() as db:
        user = User(organization_id=org_id, email=f"{uuid.uuid4().hex}@example.com", hashed_password=hash_password(PASSWORD), role=role, is_active=active)
        db.add(user)
        db.commit()
        return {"Authorization": f"Bearer {create_access_token(user.id, user.organization_id)}"}, user.id


def _entity(headers, name: str = "Jobs Client") -> int:
    response = client.post("/entities", headers=headers, json={"name": name, "materiality_threshold": "100.00"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _tally(headers, entity_id: int, contents: bytes = GOLDEN, name: str = "ready.xml", query: str = ""):
    return client.post(f"/entities/{entity_id}/upload{query}", headers=headers, files={"file": (name, contents, "text/xml")})


def _gl(headers, entity_id: int, *, name: str = "gl.xlsx", contents: bytes | None = None, mapping: str = "{}"):
    return client.post(
        f"/entities/{entity_id}/upload-xlsx/confirm",
        data={"column_mapping": mapping, "target_period_start": "2025-04-01", "target_period_end": "2026-03-31"},
        files={"file": (name, io.BytesIO(_gl_bytes() if contents is None else contents), XLSX)},
        headers=headers,
    )


def _scrutiny(headers, entity_id: int, **params):
    return client.post(f"/entities/{entity_id}/scrutiny-run", headers=headers, params=params or FY25)


def _job_row(own_db, job_id: str) -> dict:
    with own_db() as db:
        row = db.get(BackgroundJob, job_id)
        return {
            "status": row.status, "kind": row.kind, "payload": row.payload, "params": row.params_json,
            "result": row.result_json, "error_status": row.error_status, "error_detail": row.error_detail,
            "started_at": row.started_at, "finished_at": row.finished_at, "organization_id": row.organization_id,
            "entity_id": row.entity_id, "user_id": row.user_id,
        }


def _job_count(own_db) -> int:
    with own_db() as db:
        return db.scalar(select(func.count()).select_from(BackgroundJob))


def _batch_count(own_db, entity_id: int) -> int:
    with own_db() as db:
        return db.scalar(select(func.count()).select_from(ImportBatch).where(ImportBatch.entity_id == entity_id))


def _accepted(response) -> str:
    assert response.status_code == 202, response.text
    body = response.json()
    assert set(body) == {"job_id", "status", "status_url"}, body
    assert body["status"] == "queued"
    assert body["status_url"] == f"/jobs/{body['job_id']}"
    return body["job_id"]


def _lock_fy25(own_db, org_id: int, entity_id: int) -> None:
    with own_db() as db:
        db.add(Engagement(organization_id=org_id, entity_id=entity_id, name=f"Locked {uuid.uuid4().hex[:6]}",
                          period_start=date(2025, 4, 1), period_end=date(2026, 3, 31), status="locked"))
        db.commit()


def _inline_and_queued(redis: RedisMode, send):
    """Run one request inline, then the same request with the queue on. Both results are returned."""
    redis.disable()
    inline = send()
    redis.enable()
    queued = send()
    redis.disable()
    return inline, queued


# --- inline mode: the switch and the routes' own bodies ---


def test_inline_mode_is_selected_only_by_a_non_empty_redis_url(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    assert jobs.async_enabled() is False
    monkeypatch.setenv("REDIS_URL", "")
    assert jobs.async_enabled() is False
    monkeypatch.setenv("REDIS_URL", "redis://fake:6379/0")
    assert jobs.async_enabled() is True


def test_inline_upload_still_answers_200_with_the_ingestion_body(own_db):
    headers, _ = _register(own_db)
    entity_id = _entity(headers)
    response = _tally(headers, entity_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["message"] == "Ingestion successful"
    assert body["entity_id"] == entity_id
    assert body["import_batch_id"] is not None
    assert _batch_count(own_db, entity_id) == 1


def test_inline_error_bodies_are_the_original_strings(own_db):
    headers, org_id = _register(own_db)
    entity_id = _entity(headers)
    client_headers, _ = _user(own_db, org_id, "client")
    wrong_extension = client.post(f"/entities/{entity_id}/upload", headers=headers, files={"file": ("x.csv", b"a,b", "text/csv")})
    assert wrong_extension.status_code == 400
    assert wrong_extension.json() == {"detail": "Only XML files are supported."}
    unknown = client.post("/entities/987654/upload", headers=headers, files={"file": ("x.xml", GOLDEN, "text/xml")})
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": "Entity with ID 987654 not found."}
    forbidden = _tally(client_headers, entity_id)
    assert forbidden.status_code == 403
    assert forbidden.json() == {"detail": "Insufficient role"}
    scrutiny_unknown = client.post("/entities/987654/scrutiny-run", headers=headers, params=FY25)
    assert scrutiny_unknown.status_code == 404
    assert scrutiny_unknown.json() == {"detail": "Entity with ID 987654 not found."}
    gl_wrong = client.post(f"/entities/{entity_id}/upload-xlsx/confirm", headers=headers,
                           data={"column_mapping": "{}", "target_period_start": "2025-04-01", "target_period_end": "2026-03-31"},
                           files={"file": ("legacy.xls", io.BytesIO(b"not an xlsx"), "application/vnd.ms-excel")})
    assert gl_wrong.status_code == 400
    assert gl_wrong.json() == {"detail": "Only XLSX files are supported."}


def test_inline_upload_over_the_size_limit_is_413(own_db, monkeypatch):
    headers, _ = _register(own_db)
    entity_id = _entity(headers)
    monkeypatch.setattr(uploads_router, "MAX_UPLOAD_BYTES", 16)
    response = _tally(headers, entity_id)
    assert response.status_code == 413, response.text
    assert _batch_count(own_db, entity_id) == 0


# --- queued mode: the 202 contract ---


def test_tally_upload_with_redis_answers_202_and_stores_the_bytes_for_the_worker(own_db, redis_mode):
    headers, org_id = _register(own_db)
    entity_id = _entity(headers)
    redis_mode.enable()
    job_id = _accepted(_tally(headers, entity_id))
    job = _job_row(own_db, job_id)
    assert (job["status"], job["kind"], job["entity_id"], job["organization_id"]) == ("queued", "tally_upload", entity_id, org_id)
    assert job["payload"] == GOLDEN
    assert job["params"]["filename"] == "ready.xml"
    assert redis_mode.queue.count == 1
    assert _batch_count(own_db, entity_id) == 0  # nothing ingested in the request


def test_gl_confirm_with_redis_answers_202(own_db, redis_mode):
    headers, _ = _register(own_db)
    entity_id = _entity(headers)
    redis_mode.enable()
    job_id = _accepted(_gl(headers, entity_id))
    job = _job_row(own_db, job_id)
    assert job["kind"] == "gl_xlsx_confirm"
    assert job["params"]["column_mapping"] == "{}"
    assert job["params"]["target_period_start"] == "2025-04-01"
    assert _batch_count(own_db, entity_id) == 0


def test_scrutiny_run_with_redis_answers_202_after_an_inline_upload(own_db, redis_mode):
    headers, _ = _register(own_db)
    entity_id = _entity(headers)
    redis_mode.disable()
    assert _tally(headers, entity_id).status_code == 200
    redis_mode.enable()
    job_id = _accepted(_scrutiny(headers, entity_id))
    job = _job_row(own_db, job_id)
    assert job["kind"] == "scrutiny_run"
    assert job["params"] == {"period_start": "2025-04-01", "period_end": "2026-03-31", "engagement_id": None}
    with own_db() as db:
        assert db.scalar(select(func.count()).select_from(ScrutinyRun)) == 0


# --- queued mode: cheap checks happen before the 202, and answer what inline answers ---


def test_upload_refusals_are_the_same_with_and_without_the_queue_and_create_no_job(own_db, redis_mode, monkeypatch):
    headers, org_id = _register(own_db)
    entity_id = _entity(headers)
    client_headers, _ = _user(own_db, org_id, "client")
    foreign_headers, _ = _register(own_db)
    locked_entity = _entity(headers, name="Locked Client")
    _lock_fy25(own_db, org_id, locked_entity)
    cases = {
        # label: (request, MAX_UPLOAD_BYTES for that case)
        "wrong extension": (lambda: client.post(f"/entities/{entity_id}/upload", headers=headers, files={"file": ("x.csv", GOLDEN, "text/csv")}), None),
        "client role": (lambda: _tally(client_headers, entity_id), None),
        "foreign entity": (lambda: _tally(foreign_headers, entity_id), None),
        "unknown entity": (lambda: client.post("/entities/987654/upload", headers=headers, files={"file": ("x.xml", GOLDEN, "text/xml")}), None),
        "locked period": (lambda: _tally(headers, locked_entity, query="?target_period_start=2025-04-01&target_period_end=2026-03-31"), None),
        "too large": (lambda: _tally(headers, entity_id), 16),
    }
    for label, (send, limit) in cases.items():
        monkeypatch.setattr(uploads_router, "MAX_UPLOAD_BYTES", limit or 32 * 1024 * 1024)
        inline, queued = _inline_and_queued(redis_mode, send)
        assert queued.status_code == inline.status_code, (label, inline.text, queued.text)
        assert queued.status_code != 202, label
        assert queued.json() == inline.json(), label
    assert _job_count(own_db) == 0


def test_gl_refusals_are_the_same_with_and_without_the_queue(own_db, redis_mode):
    headers, org_id = _register(own_db)
    entity_id = _entity(headers)
    locked_entity = _entity(headers, name="Locked GL")
    _lock_fy25(own_db, org_id, locked_entity)
    cases = {
        "wrong extension": lambda: client.post(f"/entities/{entity_id}/upload-xlsx/confirm", headers=headers,
                                               data={"column_mapping": "{}", "target_period_start": "2025-04-01", "target_period_end": "2026-03-31"},
                                               files={"file": ("x.xls", io.BytesIO(b"nope"), "application/vnd.ms-excel")}),
        "bad mapping": lambda: _gl(headers, entity_id, mapping="not json"),
        "locked period": lambda: _gl(headers, locked_entity),
    }
    for label, send in cases.items():
        inline, queued = _inline_and_queued(redis_mode, send)
        assert queued.status_code == inline.status_code, (label, inline.text, queued.text)
        assert queued.status_code != 202, label
        assert queued.json() == inline.json(), label
    assert _job_count(own_db) == 0


def test_scrutiny_refusals_are_the_same_with_and_without_the_queue(own_db, redis_mode):
    headers, org_id = _register(own_db)
    entity_id = _entity(headers)
    client_headers, _ = _user(own_db, org_id, "client")
    cases = {
        "client role": lambda: _scrutiny(client_headers, entity_id),
        "unknown entity": lambda: client.post("/entities/987654/scrutiny-run", headers=headers, params=FY25),
    }
    for label, send in cases.items():
        inline, queued = _inline_and_queued(redis_mode, send)
        assert queued.status_code == inline.status_code, (label, inline.text, queued.text)
        assert queued.status_code != 202, label
        assert queued.json() == inline.json(), label
    assert _job_count(own_db) == 0


def test_scrutiny_readiness_is_checked_by_the_worker_so_the_202_is_returned_first(own_db, redis_mode):
    # The spec's cheap checks are auth, org scope and the lock; dataset readiness runs in the worker.
    headers, _ = _register(own_db)
    entity_id = _entity(headers)
    redis_mode.disable()
    inline = _scrutiny(headers, entity_id)
    assert inline.status_code == 409, inline.text
    redis_mode.enable()
    job_id = _accepted(_scrutiny(headers, entity_id))
    runner.run_job(job_id)
    job = _job_row(own_db, job_id)
    assert (job["status"], job["error_status"]) == ("failed", 409), job
    assert job["error_detail"] == inline.json()["detail"]


def test_scrutiny_run_on_a_locked_engagement_is_409_before_the_queue(own_db, redis_mode):
    headers, org_id = _register(own_db)
    entity_id = _entity(headers)
    redis_mode.disable()
    assert _tally(headers, entity_id).status_code == 200
    _lock_fy25(own_db, org_id, entity_id)
    redis_mode.enable()
    response = _scrutiny(headers, entity_id)
    assert response.status_code == 409, response.text
    assert _job_count(own_db) == 0


# --- GET /jobs/{id}: org-scoped, auditors only ---


def test_job_status_is_visible_to_the_whole_firm_and_hidden_from_other_firms_and_clients(own_db, redis_mode):
    headers, org_id = _register(own_db)
    entity_id = _entity(headers)
    redis_mode.enable()
    job_id = _accepted(_tally(headers, entity_id))

    owner = client.get(f"/jobs/{job_id}", headers=headers)
    assert owner.status_code == 200, owner.text
    body = owner.json()
    assert body["job_id"] == job_id
    assert (body["kind"], body["status"], body["entity_id"]) == ("tally_upload", "queued", entity_id)
    assert "payload" not in body  # the file never comes back through the status route

    partner, _ = _user(own_db, org_id, "partner")
    assert client.get(f"/jobs/{job_id}", headers=partner).status_code == 200

    client_headers, _ = _user(own_db, org_id, "client")
    refused = client.get(f"/jobs/{job_id}", headers=client_headers)
    assert refused.status_code == 403, refused.text

    other_firm = _register(own_db)[0]
    hidden = client.get(f"/jobs/{job_id}", headers=other_firm)
    assert hidden.status_code == 404, hidden.text
    assert hidden.json() == {"detail": "Job not found."}

    assert client.get("/jobs/does-not-exist", headers=headers).status_code == 404
    assert client.get(f"/jobs/{job_id}").status_code == 401


def test_job_status_reports_a_failed_job_with_the_inline_status_and_detail(own_db, redis_mode):
    headers, org_id = _register(own_db)
    entity_id = _entity(headers)
    redis_mode.enable()
    job_id = _accepted(_tally(headers, entity_id))
    _lock_fy25(own_db, org_id, entity_id)
    runner.run_job(job_id)
    body = client.get(f"/jobs/{job_id}", headers=headers).json()
    assert body["status"] == "failed"
    assert body["error"] == {"status_code": 409, "detail": LOCKED_ENGAGEMENT_MESSAGE}
    assert body["result"] is None


# --- the worker ---


def test_worker_runs_a_queued_tally_upload_to_the_inline_result_and_purges_the_file(own_db, redis_mode):
    headers, _ = _register(own_db)
    entity_id = _entity(headers)
    redis_mode.enable()
    job_id = _accepted(_tally(headers, entity_id))
    runner.run_job(job_id)
    job = _job_row(own_db, job_id)
    assert job["status"] == "succeeded"
    assert job["error_status"] is None
    assert job["result"]["message"] == "Ingestion successful"
    assert job["payload"] is None
    assert job["started_at"] is not None and job["finished_at"] is not None
    assert _batch_count(own_db, entity_id) == 1
    with own_db() as db:
        assert db.scalar(select(ImportBatch.status).where(ImportBatch.entity_id == entity_id)) == "ACTIVE"


def test_worker_gl_confirm_gives_the_same_result_as_inline(own_db, redis_mode):
    headers, _ = _register(own_db)
    inline_entity = _entity(headers, name="Inline GL")
    queued_entity = _entity(headers, name="Queued GL")
    redis_mode.disable()
    inline = _gl(headers, inline_entity)
    assert inline.status_code == 200, inline.text
    redis_mode.enable()
    job_id = _accepted(_gl(headers, queued_entity))
    runner.run_job(job_id)
    job = _job_row(own_db, job_id)
    assert job["status"] == "succeeded", job
    for key in ("message", "readiness", "source_family", "status"):
        assert job["result"][key] == inline.json()[key], key
    assert job["result"]["entity_id"] == queued_entity


def test_worker_scrutiny_run_writes_the_run_for_the_job_entity(own_db, redis_mode):
    headers, _ = _register(own_db)
    entity_id = _entity(headers)
    redis_mode.disable()
    assert _tally(headers, entity_id).status_code == 200
    redis_mode.enable()
    job_id = _accepted(_scrutiny(headers, entity_id))
    runner.run_job(job_id)
    job = _job_row(own_db, job_id)
    assert job["status"] == "succeeded", job
    assert "scrutiny_run_id" in job["result"]
    with own_db() as db:
        run = db.get(ScrutinyRun, job["result"]["scrutiny_run_id"])
        assert run is not None and run.entity_id == entity_id


def test_worker_turns_a_bad_file_into_the_same_status_and_message_as_inline(own_db, redis_mode):
    headers, _ = _register(own_db)
    entity_id = _entity(headers)
    redis_mode.disable()
    inline = _tally(headers, entity_id, contents=NO_VOUCHER_XML, name="bad.xml")
    assert inline.status_code >= 400, inline.text
    assert _batch_count(own_db, entity_id) == 1  # the inline refusal keeps a FAILED batch, as before
    redis_mode.enable()
    job_id = _accepted(_tally(headers, entity_id, contents=NO_VOUCHER_XML, name="bad.xml"))
    runner.run_job(job_id)
    job = _job_row(own_db, job_id)
    assert job["status"] == "failed", job
    assert job["error_status"] == inline.status_code
    assert job["error_detail"]["message"] == inline.json()["detail"]["message"]
    # The worker retried the same FAILED batch rather than adding a row.
    assert _batch_count(own_db, entity_id) == 1


def test_worker_turns_a_lock_that_appeared_after_the_202_into_409(own_db, redis_mode):
    headers, org_id = _register(own_db)
    entity_id = _entity(headers)
    redis_mode.enable()
    job_id = _accepted(_tally(headers, entity_id))
    _lock_fy25(own_db, org_id, entity_id)
    runner.run_job(job_id)
    job = _job_row(own_db, job_id)
    assert (job["status"], job["error_status"], job["error_detail"]) == ("failed", 409, LOCKED_ENGAGEMENT_MESSAGE)
    assert _batch_count(own_db, entity_id) == 0


def test_worker_turns_an_unexpected_error_into_a_generic_500_without_its_text(own_db, redis_mode, monkeypatch):
    headers, _ = _register(own_db)
    entity_id = _entity(headers)
    redis_mode.enable()
    job_id = _accepted(_tally(headers, entity_id))

    def boom(*_args, **_kwargs):
        raise RuntimeError("SELECT secret_column FROM users WHERE token='hunter2'")

    monkeypatch.setattr(uploads_router, "ingest_tally_upload", boom)
    runner.run_job(job_id)
    job = _job_row(own_db, job_id)
    assert job["status"] == "failed"
    assert job["error_status"] == 500
    assert job["error_detail"] == "The background job failed."
    assert job["payload"] is None
    shown = client.get(f"/jobs/{job_id}", headers=headers).text
    assert "secret_column" not in shown and "hunter2" not in shown


def test_redelivered_job_is_a_no_op(own_db, redis_mode):
    headers, _ = _register(own_db)
    entity_id = _entity(headers)
    redis_mode.enable()
    job_id = _accepted(_tally(headers, entity_id))
    runner.run_job(job_id)
    first = _job_row(own_db, job_id)
    runner.run_job(job_id)
    runner.run_job(job_id)
    second = _job_row(own_db, job_id)
    assert second["status"] == "succeeded"
    assert second["result"] == first["result"]
    assert second["finished_at"] == first["finished_at"]
    assert _batch_count(own_db, entity_id) == 1


def test_a_job_that_is_already_running_is_not_claimed_again(own_db, redis_mode, monkeypatch):
    headers, _ = _register(own_db)
    entity_id = _entity(headers)
    redis_mode.enable()
    job_id = _accepted(_tally(headers, entity_id))
    with own_db() as db:
        db.get(BackgroundJob, job_id).status = "running"
        db.commit()
    calls = []
    monkeypatch.setattr(runner, "_execute", lambda *args, **kwargs: calls.append(1))
    runner.run_job(job_id)
    assert calls == []
    assert _job_row(own_db, job_id)["status"] == "running"


def test_two_deliveries_of_one_queued_job_execute_it_once(own_db, redis_mode, monkeypatch):
    headers, _ = _register(own_db)
    entity_id = _entity(headers)
    redis_mode.enable()
    job_id = _accepted(_tally(headers, entity_id))
    executed = []
    real_execute = runner._execute

    def counting(db, job):
        executed.append(job.id)
        return real_execute(db, job)

    monkeypatch.setattr(runner, "_execute", counting)
    runner.run_job(job_id)
    runner.run_job(job_id)
    assert executed == [job_id]


def test_run_job_for_an_unknown_id_does_nothing(own_db):
    runner.run_job("00000000-0000-0000-0000-000000000000")  # no exception


def test_worker_refuses_a_job_whose_entity_belongs_to_another_firm(own_db, redis_mode):
    headers, _ = _register(own_db)
    entity_id = _entity(headers)
    _register(own_db)  # a second firm, so there is a foreign organization id to point the job at
    redis_mode.enable()
    job_id = _accepted(_tally(headers, entity_id))
    with own_db() as db:
        job = db.get(BackgroundJob, job_id)
        foreign_org = db.scalar(select(User.organization_id).where(User.organization_id != job.organization_id))
        job.organization_id = foreign_org
        db.commit()
    runner.run_job(job_id)
    job = _job_row(own_db, job_id)
    assert job["status"] == "failed"
    assert job["error_status"] == 404
    assert _batch_count(own_db, entity_id) == 0


def test_inline_already_refuses_a_deactivated_or_demoted_user_that_the_worker_must_match(own_db):
    # The baseline the two policy tests below compare against: the same users are refused by the request path.
    headers, org_id = _register(own_db)
    entity_id = _entity(headers)
    preparer, preparer_id = _user(own_db, org_id, "preparer")
    admin, admin_id = _user(own_db, org_id, "admin")
    with own_db() as db:
        db.get(User, preparer_id).is_active = False
        db.get(User, admin_id).role = "client"
        db.commit()
    assert client.get(f"/entities/{entity_id}/periods", headers=preparer).status_code == 401
    assert _tally(admin, entity_id).status_code == 403
    assert _batch_count(own_db, entity_id) == 0


def test_worker_refuses_the_job_of_a_deactivated_user(own_db, redis_mode):
    # Policy check (not written in the spec): a queued job must not outlive its user's access.
    headers, org_id = _register(own_db)
    entity_id = _entity(headers)
    preparer, preparer_id = _user(own_db, org_id, "preparer")
    redis_mode.enable()
    job_id = _accepted(_tally(preparer, entity_id))
    with own_db() as db:
        db.get(User, preparer_id).is_active = False
        db.commit()
    runner.run_job(job_id)
    job = _job_row(own_db, job_id)
    assert job["status"] == "failed", job
    assert job["error_status"] in (401, 403), job
    assert _batch_count(own_db, entity_id) == 0


def test_worker_refuses_the_job_of_a_user_demoted_to_client(own_db, redis_mode):
    # Policy check (not written in the spec): a queued job must not keep the role it was queued with.
    headers, org_id = _register(own_db)
    entity_id = _entity(headers)
    admin_headers, admin_id = _user(own_db, org_id, "admin")
    redis_mode.enable()
    job_id = _accepted(_tally(admin_headers, entity_id))
    with own_db() as db:
        db.get(User, admin_id).role = "client"
        db.commit()
    runner.run_job(job_id)
    job = _job_row(own_db, job_id)
    assert job["status"] == "failed", job
    assert job["error_status"] in (401, 403), job
    assert _batch_count(own_db, entity_id) == 0


def test_queue_outage_is_503_and_the_job_is_closed_so_it_cannot_run_later(own_db, redis_mode, monkeypatch):
    headers, _ = _register(own_db)
    entity_id = _entity(headers)
    redis_mode.enable()

    def unreachable():
        raise ConnectionError("redis is down")

    monkeypatch.setattr(jobs, "get_queue", unreachable)
    response = _tally(headers, entity_id)
    assert response.status_code == 503, response.text
    assert response.json() == {"detail": "The background queue is unavailable."}
    with own_db() as db:
        row = db.scalar(select(BackgroundJob))
        assert (row.status, row.error_status, row.payload) == ("failed", 503, None)
        assert row.finished_at is not None
    assert _batch_count(own_db, entity_id) == 0


def test_rq_queue_that_runs_jobs_synchronously_gives_the_inline_result_through_the_api(own_db, monkeypatch):
    # The real entry point the worker uses (app.jobs.runner.run_job), resolved by RQ from its dotted path.
    headers, _ = _register(own_db)
    entity_id = _entity(headers)
    sync_mode = RedisMode(monkeypatch, is_async=False)
    sync_mode.enable()
    job_id = _accepted(_tally(headers, entity_id))
    body = client.get(f"/jobs/{job_id}", headers=headers).json()
    assert body["status"] == "succeeded", body
    assert body["result"]["message"] == "Ingestion successful"
    assert _batch_count(own_db, entity_id) == 1


def test_the_worker_entrypoint_refuses_to_start_without_redis_url(own_db, monkeypatch):
    from app.jobs import worker

    monkeypatch.delenv("REDIS_URL", raising=False)
    with pytest.raises(RuntimeError, match="REDIS_URL is not set"):
        worker.main()
