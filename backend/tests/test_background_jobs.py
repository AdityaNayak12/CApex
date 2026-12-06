"""H10: slow uploads and scrutiny runs on the RQ worker when REDIS_URL is set.

Inline mode (REDIS_URL unset) is covered by the existing upload and scrutiny tests, which run unchanged.
"""

import io
import uuid
from datetime import date, timedelta
from pathlib import Path

import fakeredis
import jwt
import pytest
from fastapi.testclient import TestClient
from rq import Queue, SimpleWorker
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app import jobs
from app.audit.planning import Engagement
from app.auth.security import create_access_token, hash_password
from app.clock import utcnow
from app.db.base import Base
from app.db.models import ImportBatch, ScrutinyRun, User
from app.db.session import get_db
from app.jobs import runner
from app.jobs.models import BackgroundJob
from app.main import app
from app.routers import scrutiny as scrutiny_router
from app.routers import uploads as uploads_router
from test_api_integration import _gl_bytes
from conftest import sign_up

client = TestClient(app)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
GOLDEN_TALLY = (Path(__file__).parent / "fixtures" / "golden_tally.xml").read_bytes()
FY25 = {"period_start": "2025-04-01", "period_end": "2026-03-31"}
# Differ between two otherwise identical imports, so they are left out when comparing results.
_ID_FIELDS = {"entity_id", "import_batch_id", "active_batch_ids", "source_batch_ids", "source_lineage",
              "dataset_fingerprint", "validation_report", "scrutiny_run_id", "baseline_coverage"}


@pytest.fixture
def own_db(tmp_path, monkeypatch):
    """A database file of its own: conftest's shared connection would let the worker's rollback undo the test's rows."""
    engine = create_engine(f"sqlite:///{tmp_path / 'jobs.db'}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_connection, _record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False)

    def _get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _get_db
    monkeypatch.setattr(runner, "SessionLocal", session_factory)
    monkeypatch.setenv("EVIDENCE_STORAGE_ROOT", str(tmp_path))
    yield session_factory
    app.dependency_overrides.pop(get_db, None)
    engine.dispose()


@pytest.fixture
def use_queue(monkeypatch):
    """Async mode against an in-process Redis. is_async=False runs each job inside enqueue()."""
    connection = fakeredis.FakeStrictRedis()

    def _use(*, is_async: bool = False) -> Queue:
        monkeypatch.setenv("REDIS_URL", "redis://fake:6379/0")
        queue = Queue(jobs.QUEUE_NAME, connection=connection, is_async=is_async)
        monkeypatch.setattr(jobs, "get_queue", lambda: queue)
        return queue

    return _use


def _register():
    response = sign_up(client, {
        "organization_name": f"Jobs Firm {uuid.uuid4().hex}",
        "email": f"{uuid.uuid4().hex}@example.com",
        "password": "Password123!",
    })
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _entity(headers, name="Jobs Client") -> int:
    response = client.post("/entities", headers=headers, json={"name": name, "materiality_threshold": "100.00"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _tally(headers, entity_id, contents=GOLDEN_TALLY, name="ready.xml", query=""):
    return client.post(f"/entities/{entity_id}/upload{query}", headers=headers, files={"file": (name, contents, "text/xml")})


def _gl_confirm(headers, entity_id, contents=None):
    return client.post(
        f"/entities/{entity_id}/upload-xlsx/confirm",
        data={"column_mapping": "{}", "target_period_start": "2025-04-01", "target_period_end": "2026-03-31"},
        files={"file": ("gl.xlsx", io.BytesIO(_gl_bytes() if contents is None else contents), XLSX)},
        headers=headers,
    )


def _accepted(response) -> str:
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "queued"
    assert body["status_url"] == f"/jobs/{body['job_id']}"
    return body["job_id"]


def _job(headers, job_id):
    response = client.get(f"/jobs/{job_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _stable(result: dict) -> dict:
    return {key: value for key, value in result.items() if key not in _ID_FIELDS}


def _lock(db_factory, headers, entity_id):
    with db_factory() as db:
        db.add(Engagement(organization_id=_claims(headers)["organization_id"], entity_id=entity_id, name="Locked FY25",
                          period_start=date(2025, 4, 1), period_end=date(2026, 3, 31), status="locked"))
        db.commit()


def _claims(headers) -> dict:
    return jwt.decode(headers["Authorization"].removeprefix("Bearer "), options={"verify_signature": False})


def _job_count(db_factory) -> int:
    with db_factory() as db:
        return db.scalar(select(func.count()).select_from(BackgroundJob))


def test_async_tally_upload_is_202_and_the_job_returns_the_inline_result(own_db, use_queue, monkeypatch):
    headers = _register()
    inline_entity, async_entity = _entity(headers, "Inline"), _entity(headers, "Async")
    monkeypatch.delenv("REDIS_URL", raising=False)
    inline = _tally(headers, inline_entity)
    assert inline.status_code == 200, inline.text

    use_queue()
    job_id = _accepted(_tally(headers, async_entity))
    job = _job(headers, job_id)
    assert job["status"] == "succeeded", job
    assert job["error"] is None
    assert job["result"]["entity_id"] == async_entity
    assert _stable(job["result"]) == {**_stable(inline.json()), "entity_name": "Async"}
    with own_db() as db:
        row = db.get(BackgroundJob, job_id)
        assert (row.kind, row.payload, row.entity_id) == ("tally_upload", None, async_entity)
        assert row.started_at is not None and row.finished_at is not None


def test_async_gl_confirm_succeeds_with_the_inline_result(own_db, use_queue, monkeypatch):
    headers = _register()
    inline_entity, async_entity = _entity(headers, "Inline"), _entity(headers, "Async")
    monkeypatch.delenv("REDIS_URL", raising=False)
    inline = _gl_confirm(headers, inline_entity)
    assert inline.status_code == 200, inline.text

    use_queue()
    job = _job(headers, _accepted(_gl_confirm(headers, async_entity)))
    assert job["status"] == "succeeded", job
    assert _stable(job["result"]) == {**_stable(inline.json()), "entity_name": "Async"}


def test_async_scrutiny_run_matches_a_following_inline_run(own_db, use_queue, monkeypatch):
    headers = _register()
    entity_id = _entity(headers)
    assert _tally(headers, entity_id).status_code == 200  # inline: REDIS_URL not set yet

    use_queue()
    job = _job(headers, _accepted(client.post(f"/entities/{entity_id}/scrutiny-run", params=FY25, headers=headers)))
    assert job["status"] == "succeeded", job
    monkeypatch.delenv("REDIS_URL")
    inline = client.post(f"/entities/{entity_id}/scrutiny-run", params=FY25, headers=headers)
    assert inline.status_code == 200, inline.text
    assert _stable(job["result"]) == _stable(inline.json())
    with own_db() as db:
        assert db.get(ScrutinyRun, job["result"]["scrutiny_run_id"]).status == "COMPLETED"


def test_request_errors_come_back_at_once_and_create_no_job(own_db, use_queue, monkeypatch):
    use_queue()
    headers = _register()
    entity_id = _entity(headers)

    assert _tally(headers, entity_id, name="ledger.txt").status_code == 400
    assert client.post(
        f"/entities/{entity_id}/upload-xlsx/confirm",
        data={"column_mapping": "{}", "target_period_start": "2025-04-01", "target_period_end": "2026-03-31"},
        files={"file": ("gl.csv", b"a,b", "text/csv")}, headers=headers,
    ).status_code == 400
    assert client.post(
        f"/entities/{entity_id}/upload-xlsx/confirm",
        data={"column_mapping": "not json", "target_period_start": "2025-04-01", "target_period_end": "2026-03-31"},
        files={"file": ("gl.xlsx", io.BytesIO(_gl_bytes()), XLSX)}, headers=headers,
    ).status_code == 400
    assert _tally(headers, 999_999).status_code == 404
    limit = uploads_router.MAX_UPLOAD_BYTES
    monkeypatch.setattr(uploads_router, "MAX_UPLOAD_BYTES", 4)
    assert _tally(headers, entity_id).status_code == 413
    assert _gl_confirm(headers, entity_id).status_code == 413
    monkeypatch.setattr(uploads_router, "MAX_UPLOAD_BYTES", limit)

    _lock(own_db, headers, entity_id)
    query = "?target_period_start=2025-04-01&target_period_end=2026-03-31"
    assert _tally(headers, entity_id, query=query).status_code == 409
    assert _gl_confirm(headers, entity_id).status_code == 409
    assert client.post(f"/entities/{entity_id}/scrutiny-run", params=FY25, headers=headers).status_code == 409
    assert _job_count(own_db) == 0


def test_lock_that_appears_before_the_worker_runs_fails_the_job_with_409(own_db, use_queue):
    queue = use_queue(is_async=True)
    headers = _register()
    entity_id = _entity(headers)
    job_id = _accepted(_gl_confirm(headers, entity_id))
    assert _job(headers, job_id)["status"] == "queued"

    _lock(own_db, headers, entity_id)
    SimpleWorker([queue], connection=queue.connection).work(burst=True)

    job = _job(headers, job_id)
    assert job["status"] == "failed"
    assert job["error"]["status_code"] == 409
    assert job["result"] is None
    with own_db() as db:
        assert db.get(BackgroundJob, job_id).payload is None
        assert db.scalar(select(func.count()).select_from(ImportBatch).where(ImportBatch.entity_id == entity_id)) == 0


def test_bad_file_found_by_the_worker_fails_with_the_inline_status(own_db, use_queue):
    use_queue()
    headers = _register()
    job = _job(headers, _accepted(_tally(headers, _entity(headers), contents=b"<not-tally/>")))
    assert job["status"] == "failed"
    assert job["error"]["status_code"] == 400


def test_unexpected_worker_error_is_a_generic_500(own_db, use_queue, monkeypatch):
    headers = _register()
    entity_id = _entity(headers)
    assert _tally(headers, entity_id).status_code == 200

    def _boom(*_args, **_kwargs):
        raise RuntimeError("SELECT secret FROM internals")

    monkeypatch.setattr(scrutiny_router, "run_scrutiny", _boom)
    use_queue()
    job = _job(headers, _accepted(client.post(f"/entities/{entity_id}/scrutiny-run", params=FY25, headers=headers)))
    assert job["status"] == "failed"
    assert job["error"] == {"status_code": 500, "detail": "The background job failed."}


def test_job_is_hidden_from_other_firms_and_from_clients(own_db, use_queue):
    use_queue()
    headers = _register()
    job_id = _accepted(_gl_confirm(headers, _entity(headers)))
    assert client.get(f"/jobs/{job_id}", headers=_register()).status_code == 404
    assert client.get(f"/jobs/{uuid.uuid4()}", headers=headers).status_code == 404

    with own_db() as db:
        owner = db.get(User, _claims(headers)["user_id"])
        user = User(organization_id=owner.organization_id, email=f"{uuid.uuid4().hex}@example.com",
                    hashed_password=hash_password("Password123!"), role="client")
        db.add(user)
        db.commit()
        client_headers = {"Authorization": f"Bearer {create_access_token(user.id, user.organization_id)}"}
    assert client.get(f"/jobs/{job_id}", headers=client_headers).status_code == 403


def test_redelivered_job_is_a_no_op(own_db, use_queue):
    use_queue()
    headers = _register()
    entity_id = _entity(headers)
    job_id = _accepted(_gl_confirm(headers, entity_id))
    before = _job(headers, job_id)
    assert before["status"] == "succeeded"

    runner.run_job(job_id)

    assert _job(headers, job_id) == before
    with own_db() as db:
        assert db.scalar(select(func.count()).select_from(ImportBatch).where(ImportBatch.entity_id == entity_id)) == 1


def test_unreachable_queue_is_503_and_the_job_is_closed(own_db, use_queue, monkeypatch):
    use_queue()

    class _Down:
        def enqueue(self, *_args, **_kwargs):
            raise ConnectionError("redis down")

    monkeypatch.setattr(jobs, "get_queue", lambda: _Down())
    headers = _register()
    response = _gl_confirm(headers, _entity(headers))
    assert response.status_code == 503
    with own_db() as db:
        job = db.scalars(select(BackgroundJob)).one()
        assert (job.status, job.error_status, job.payload) == ("failed", 503, None)


def test_sixth_outstanding_job_is_429_and_adds_no_row(own_db, use_queue):
    use_queue(is_async=True)  # no worker: jobs stay queued
    headers = _register()
    entity_id = _entity(headers)
    for _ in range(jobs.MAX_OUTSTANDING_JOBS_PER_USER):
        _accepted(client.post(f"/entities/{entity_id}/scrutiny-run", params=FY25, headers=headers))
    refused = client.post(f"/entities/{entity_id}/scrutiny-run", params=FY25, headers=headers)
    assert refused.status_code == 429, refused.text
    assert "in progress" in refused.json()["detail"]
    assert _job_count(own_db) == jobs.MAX_OUTSTANDING_JOBS_PER_USER
    _accepted(client.post(f"/entities/{entity_id}/scrutiny-run", params=FY25, headers=_register_in_same_firm(own_db, headers)))


def _register_in_same_firm(db_factory, headers) -> dict:
    with db_factory() as db:
        user = User(organization_id=_claims(headers)["organization_id"], email=f"{uuid.uuid4().hex}@example.com",
                    hashed_password=hash_password("Password123!"), role="preparer")
        db.add(user)
        db.commit()
        return {"Authorization": f"Bearer {create_access_token(user.id, user.organization_id)}"}


def test_sweep_fails_jobs_no_worker_will_finish_and_leaves_live_ones(own_db, use_queue):
    use_queue(is_async=True)
    headers = _register()
    entity_id = _entity(headers)
    ids = [_accepted(_gl_confirm(headers, entity_id, contents=_gl_bytes() + bytes([i]))) for i in range(4)]
    now = utcnow()
    with own_db() as db:
        stale_running, live_running, stale_queued, live_queued = (db.get(BackgroundJob, job_id) for job_id in ids)
        stale_running.status, stale_running.started_at = "running", now - timedelta(seconds=jobs.JOB_TIMEOUT_SECONDS + 6 * 60)
        live_running.status, live_running.started_at = "running", now - timedelta(seconds=jobs.JOB_TIMEOUT_SECONDS)
        stale_queued.created_at = now - timedelta(hours=25)
        live_queued.created_at = now - timedelta(hours=23)
        db.commit()

    assert runner.sweep_stuck_jobs() == 2

    with own_db() as db:
        rows = [db.get(BackgroundJob, job_id) for job_id in ids]
        assert [row.status for row in rows] == ["failed", "running", "failed", "queued"]
        for row in (rows[0], rows[2]):
            assert (row.error_status, row.error_detail, row.payload) == (500, "The background job did not finish.", None)
            assert row.finished_at is not None
        assert rows[3].payload is not None


def test_integrity_conflict_in_the_worker_is_409(own_db, use_queue, monkeypatch):
    headers = _register()
    entity_id = _entity(headers)
    assert _tally(headers, entity_id).status_code == 200

    def _conflict(*_args, **_kwargs):
        raise IntegrityError("INSERT INTO findings", {}, Exception("UNIQUE constraint failed: secret_index"))

    monkeypatch.setattr(scrutiny_router, "run_scrutiny", _conflict)
    use_queue()
    job = _job(headers, _accepted(client.post(f"/entities/{entity_id}/scrutiny-run", params=FY25, headers=headers)))
    assert job["error"] == {"status_code": 409, "detail": "Conflict: the request conflicts with existing data"}


def test_unparseable_upload_into_a_period_locked_after_the_202_keeps_no_failed_batch(own_db, use_queue):
    queue = use_queue(is_async=True)
    headers = _register()
    entity_id = _entity(headers)
    query = "?target_period_start=2025-04-01&target_period_end=2026-03-31"
    job_id = _accepted(_tally(headers, entity_id, contents=b"<not-tally/>", query=query))
    _lock(own_db, headers, entity_id)
    SimpleWorker([queue], connection=queue.connection).work(burst=True)
    job = _job(headers, job_id)
    assert (job["status"], job["error"]["status_code"]) == ("failed", 409)
    with own_db() as db:
        assert db.scalar(select(func.count()).select_from(ImportBatch).where(ImportBatch.entity_id == entity_id)) == 0


def test_stale_running_jobs_do_not_count_toward_the_cap(own_db, use_queue):
    use_queue(is_async=True)
    headers = _register()
    entity_id = _entity(headers)
    user_id = _claims(headers)["user_id"]
    org_id = _claims(headers)["organization_id"]

    def _running(started_at):
        with own_db() as db:
            db.query(BackgroundJob).delete()
            for _ in range(jobs.MAX_OUTSTANDING_JOBS_PER_USER):
                db.add(BackgroundJob(organization_id=org_id, entity_id=entity_id, user_id=user_id, kind="scrutiny_run",
                                     status="running", started_at=started_at, payload=b"x", params_json={}))
            db.commit()

    _running(utcnow())
    assert client.post(f"/entities/{entity_id}/scrutiny-run", params=FY25, headers=headers).status_code == 429

    _running(utcnow() - timedelta(seconds=jobs.JOB_TIMEOUT_SECONDS + 6 * 60))  # killed: will never finish
    job_id = _accepted(_tally(headers, entity_id))
    with own_db() as db:
        stale = db.scalars(select(BackgroundJob).where(BackgroundJob.id != job_id)).all()
        assert len(stale) == jobs.MAX_OUTSTANDING_JOBS_PER_USER
        assert {(row.status, row.error_status, row.payload) for row in stale} == {("failed", 500, None)}


def test_enqueue_locks_the_users_row_before_counting_outstanding_jobs(own_db, use_queue):
    """SQLite ignores FOR UPDATE, so check the SQL the Postgres dialect would send."""
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.orm import Session

    use_queue(is_async=True)
    headers = _register()
    entity_id = _entity(headers)
    locked_user_reads: list[str] = []

    def capture(state):
        if "FROM users" in str(state.statement):
            sql = str(state.statement.compile(dialect=postgresql.dialect()))
            if "FOR UPDATE" in sql:
                locked_user_reads.append(sql)

    event.listen(Session, "do_orm_execute", capture)
    try:
        _accepted(client.post(f"/entities/{entity_id}/scrutiny-run", params=FY25, headers=headers))
    finally:
        event.remove(Session, "do_orm_execute", capture)
    assert locked_user_reads, "the per-user cap must be checked while holding the user's row lock"
