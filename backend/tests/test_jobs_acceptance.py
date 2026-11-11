"""Acceptance checks for background scrutiny jobs that the first job tests do not reach."""

import logging
import threading
import time
import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

import app.main as app_main
from app.audit.immutability import LOCKED_ENGAGEMENT_MESSAGE
from app.audit.planning import Engagement
from app.auth import rate_limit
from app.db.base import Base
from app.db.models import AuditException, Organization, ScrutinyRun, User
from app import jobs as jobs_module
from app.jobs import HANDLERS, INTERRUPTED, POLL_SECONDS, Job, JobWorker, claim, enqueue, run_job, run_pending
from app.main import app
from app.routers import scrutiny as scrutiny_router
from conftest import TestingSessionLocal, job_sessions
from test_connector_tokens import _alembic
from test_jobs import PERIOD, _counts, _queue, _ready_entity, _register, _same_org_headers

client = TestClient(app)
MIGRATION_HEAD = "20261111_jobs"
JOB_COLUMNS = {
    "id", "organization_id", "created_by_user_id", "kind", "status", "params", "result", "error",
    "created_at", "started_at", "finished_at",
}


# --- helpers for worker tests on a file-backed database (no shared in-memory connection across threads) ---


@pytest.fixture
def file_factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'jobs.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autocommit=False, autoflush=False)
    engine.dispose()


@pytest.fixture
def probe(monkeypatch):
    """A job kind that records its runs. Registered only for the test; production handlers are untouched."""
    calls: list[int] = []
    lock = threading.Lock()

    def handler(db, user, params):
        with lock:
            calls.append(params["n"])
        time.sleep(params.get("sleep", 0))
        return {"n": params["n"]}

    monkeypatch.setitem(HANDLERS, "probe", handler)
    return calls


def _owner(factory) -> int:
    with factory() as db:
        org = Organization(name="Worker firm")
        db.add(org)
        db.flush()
        user = User(organization_id=org.id, email=f"{uuid.uuid4().hex}@example.com", role="partner", email_verified=True)
        db.add(user)
        db.commit()
        return user.id


def _enqueue_probe(factory, user_id: int, n: int, sleep: float = 0) -> int:
    with factory() as db:
        return enqueue(db, db.get(User, user_id), "probe", {"n": n, "sleep": sleep}).id


def _wait_for(predicate, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def _worker_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "job-worker"]


def _job_status(factory, job_id: int) -> str:
    with factory() as db:
        return db.get(Job, job_id).status


# --- criterion 1: migration and model ---


def _assert_jobs_table(engine) -> None:
    insp = inspect(engine)
    assert {c["name"] for c in insp.get_columns("jobs")} == JOB_COLUMNS
    model_nullable = {c.name: c.nullable for c in Job.__table__.columns}
    db_nullable = {c["name"]: c["nullable"] for c in insp.get_columns("jobs")}
    assert db_nullable == model_nullable
    assert {"ix_jobs_organization_id", "ix_jobs_status"} <= {i["name"] for i in insp.get_indexes("jobs")}
    assert "ck_jobs_status" in {c["name"] for c in insp.get_check_constraints("jobs")}
    with engine.begin() as conn:
        with pytest.raises(IntegrityError):
            conn.execute(text("INSERT INTO jobs (organization_id, kind, status, params) VALUES (1, 'x', 'bogus', '{}')"))


def test_jobs_table_is_registered_on_the_orm_metadata_and_matches_the_spec():
    assert "jobs" in Base.metadata.tables
    assert {c.name for c in Job.__table__.columns} == JOB_COLUMNS
    assert Job.__table__.c.status.nullable is False


def test_migration_adds_the_jobs_table_to_an_existing_database(tmp_path):
    db_path = tmp_path / "m.db"
    # The base revision builds the full schema, including jobs; drop it to model a deployment from before this change.
    assert _alembic(db_path, "upgrade", "20261110_engagement_rule_pack").returncode == 0
    engine = create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE jobs"))
    up = _alembic(db_path, "upgrade", "head")
    assert up.returncode == 0, up.stderr
    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == MIGRATION_HEAD
    _assert_jobs_table(engine)

    down = _alembic(db_path, "downgrade", "-1")
    assert down.returncode == 0, down.stderr
    assert not inspect(engine).has_table("jobs")

    again = _alembic(db_path, "upgrade", "head")
    assert again.returncode == 0, again.stderr
    _assert_jobs_table(engine)


def test_migration_upgrade_and_downgrade_on_a_fresh_database(tmp_path):
    db_path = tmp_path / "fresh.db"
    up = _alembic(db_path, "upgrade", "head")
    assert up.returncode == 0, up.stderr
    engine = create_engine(f"sqlite:///{db_path}")
    _assert_jobs_table(engine)
    down = _alembic(db_path, "downgrade", "-1")
    assert down.returncode == 0, down.stderr
    assert not inspect(engine).has_table("jobs")
    again = _alembic(db_path, "upgrade", "head")
    assert again.returncode == 0, again.stderr
    _assert_jobs_table(engine)


# --- criterion 2: synchronous checks keep their status and detail; 202 body; no computation in the request ---


def test_post_answers_202_without_running_the_rules_engine(monkeypatch):
    headers, _ = _register()
    entity_id, _ = _ready_entity(headers)

    def must_not_run(*_args, **_kwargs):
        raise AssertionError("the rules engine ran inside the request")

    monkeypatch.setattr(scrutiny_router, "run_scrutiny", must_not_run)
    response = _queue(entity_id, headers)
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "queued"
    assert _counts() == (0, 0)


def test_post_refuses_client_role_with_the_same_403_detail():
    headers, owner = _register()
    entity_id, _ = _ready_entity(headers)
    response = _queue(entity_id, _same_org_headers(owner, "client"))
    assert response.status_code == 403
    assert response.json()["detail"] == "Insufficient role"
    with TestingSessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Job)) == 0


def test_post_requires_the_period_query_params():
    headers, _ = _register()
    entity_id, _ = _ready_entity(headers)
    response = client.post(f"/entities/{entity_id}/scrutiny-run", params={"period_start": "2025-04-01"}, headers=headers)
    assert response.status_code == 422


def test_post_unknown_entity_is_404_with_the_original_detail():
    headers, _ = _register()
    response = _queue(999_999, headers)
    assert response.status_code == 404
    assert response.json()["detail"] == "Entity with ID 999999 not found."


def test_post_not_ready_dataset_is_409_with_the_readiness_detail():
    headers, _ = _register()
    entity_id = client.post("/entities", headers=headers, json={"name": "Not ready", "materiality_threshold": "0"}).json()["id"]
    response = _queue(entity_id, headers)
    assert response.status_code == 409
    assert response.json()["detail"]["message"].startswith("Dataset is not ready for scrutiny")
    with TestingSessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Job)) == 0


def test_post_locked_engagement_is_409_with_the_lock_message():
    headers, _ = _register()
    entity_id, engagement_id = _ready_entity(headers, engagement=True)
    with TestingSessionLocal() as db:
        db.execute(text("UPDATE engagements SET status = 'locked' WHERE id = :id"), {"id": engagement_id})
        db.commit()
    response = _queue(entity_id, headers)
    assert response.status_code == 409
    assert response.json()["detail"] == LOCKED_ENGAGEMENT_MESSAGE


def test_post_ambiguous_engagement_is_409_with_the_engagement_ids():
    headers, owner = _register()
    entity_id, engagement_id = _ready_entity(headers, engagement=True)
    with TestingSessionLocal() as db:
        db.add(Engagement(organization_id=owner["organization_id"], entity_id=entity_id, name="FY25 second scope",
                          period_start=date(2025, 4, 1), period_end=date(2026, 3, 31), status="approved",
                          created_by_user_id=db.scalar(select(User.id).where(User.organization_id == owner["organization_id"]))))
        db.commit()
    response = _queue(entity_id, headers)
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["message"] == "An explicit engagement_id is required because multiple engagements share this entity and period."
    assert len(detail["engagement_ids"]) == 2 and engagement_id in detail["engagement_ids"]


def test_post_periodless_engagement_is_409_with_the_engagement_ids():
    headers, _ = _register()
    entity_id, engagement_id = _ready_entity(headers, engagement=True)
    with TestingSessionLocal() as db:
        db.execute(text("UPDATE engagements SET period_start = NULL, period_end = NULL WHERE id = :id"), {"id": engagement_id})
        db.commit()
    response = _queue(entity_id, headers)
    assert response.status_code == 409
    assert response.json()["detail"] == {
        "message": "An explicit engagement_id is required because this entity has a periodless engagement.",
        "engagement_ids": [engagement_id],
    }


def test_post_engagement_period_mismatch_and_unknown_engagement_keep_their_details():
    headers, _ = _register()
    entity_id, engagement_id = _ready_entity(headers, engagement=True)
    mismatch = client.post(
        f"/entities/{entity_id}/scrutiny-run",
        params={"period_start": "2024-04-01", "period_end": "2025-03-31", "engagement_id": engagement_id},
        headers=headers,
    )
    assert mismatch.status_code == 409
    assert mismatch.json()["detail"] == "Scrutiny period does not match the requested engagement."
    unknown = client.post(
        f"/entities/{entity_id}/scrutiny-run",
        params={**PERIOD, "engagement_id": 999_999},
        headers=headers,
    )
    assert unknown.status_code == 404
    assert unknown.json()["detail"] == "Engagement not found for this entity."


def test_heavy_rate_limit_applies_to_the_queue_route(monkeypatch):
    headers, _ = _register()
    entity_id, _ = _ready_entity(headers)  # the upload already used one slot of the heavy budget
    monkeypatch.setattr(rate_limit, "HEAVY_LIMIT", 3)
    assert _queue(entity_id, headers).status_code == 202
    assert _queue(entity_id, headers).status_code == 202
    assert _queue(entity_id, headers).status_code == 429


# --- criterion 3: dedupe ---


def test_dedupe_returns_the_running_job():
    headers, _ = _register()
    entity_id, _ = _ready_entity(headers)
    job_id = _queue(entity_id, headers).json()["id"]
    with TestingSessionLocal() as db:
        assert claim(db, job_id) is True
    again = _queue(entity_id, headers)
    assert again.status_code == 202
    assert again.json()["id"] == job_id
    assert again.json()["status"] == "running"


def test_dedupe_treats_implicit_and_explicit_engagement_as_the_same_scope():
    headers, _ = _register()
    entity_id, engagement_id = _ready_entity(headers, engagement=True)
    implicit = _queue(entity_id, headers).json()["id"]
    explicit = client.post(
        f"/entities/{entity_id}/scrutiny-run",
        params={**PERIOD, "engagement_id": engagement_id},
        headers=headers,
    )
    assert explicit.status_code == 202
    assert explicit.json()["id"] == implicit


def test_different_entities_get_different_jobs():
    headers, _ = _register()
    first, _ = _ready_entity(headers)
    second, _ = _ready_entity(headers)
    assert _queue(first, headers).json()["id"] != _queue(second, headers).json()["id"]


# --- criterion 4: GET /jobs/{id} ---


def test_get_job_unknown_id_is_404_and_anonymous_is_401():
    headers, _ = _register()
    assert client.get("/jobs/999999", headers=headers).status_code == 404
    assert client.get("/jobs/1").status_code == 401


def test_every_auditor_role_in_the_firm_can_read_the_job():
    headers, owner = _register()
    entity_id, _ = _ready_entity(headers)
    job_id = _queue(entity_id, headers).json()["id"]
    for role in ("admin", "partner", "manager", "preparer"):
        response = client.get(f"/jobs/{job_id}", headers=_same_org_headers(owner, role))
        assert response.status_code == 200, (role, response.text)


# --- criterion 5: succeeded result is the ScrutinyRunSummary and nothing else ---


def test_succeeded_result_has_exactly_the_summary_fields():
    headers, _ = _register()
    entity_id, _ = _ready_entity(headers)
    job_id = _queue(entity_id, headers).json()["id"]
    assert run_pending(job_sessions()) == 1
    job = client.get(f"/jobs/{job_id}", headers=headers).json()
    assert job["status"] == "succeeded"
    assert set(job["result"]) == {"status", "exceptions_count", "scrutiny_run_id"}
    assert job["result"]["status"] == "success"
    assert job["created_at"] <= job["started_at"] <= job["finished_at"]
    with TestingSessionLocal() as db:
        run = db.get(ScrutinyRun, job["result"]["scrutiny_run_id"])
        assert run is not None and run.status == "COMPLETED"
        assert job["result"]["exceptions_count"] == db.scalar(
            select(func.count()).select_from(AuditException).where(AuditException.scrutiny_run_id == run.id))


# --- criterion 6: run-time re-check ---


def test_lock_between_queue_and_run_fails_with_the_exact_lock_message():
    headers, _ = _register()
    entity_id, engagement_id = _ready_entity(headers, engagement=True)
    job_id = _queue(entity_id, headers).json()["id"]
    with TestingSessionLocal() as db:
        db.execute(text("UPDATE engagements SET status = 'locked' WHERE id = :id"), {"id": engagement_id})
        db.commit()
    assert run_pending(job_sessions()) == 1
    job = client.get(f"/jobs/{job_id}", headers=headers).json()
    assert (job["status"], job["error"], job["result"]) == ("failed", LOCKED_ENGAGEMENT_MESSAGE, None)
    assert _counts() == (0, 0)


def test_readiness_lost_between_queue_and_run_fails_with_the_gate_detail():
    headers, _ = _register()
    entity_id, _ = _ready_entity(headers)
    job_id = _queue(entity_id, headers).json()["id"]
    with TestingSessionLocal() as db:
        db.execute(text("UPDATE import_batches SET status = 'SUPERSEDED' WHERE entity_id = :id"), {"id": entity_id})
        db.commit()
    assert run_pending(job_sessions()) == 1
    job = client.get(f"/jobs/{job_id}", headers=headers).json()
    assert job["status"] == "failed"
    assert isinstance(job["error"], dict)
    assert job["error"]["message"].startswith("Dataset is not ready for scrutiny")
    assert job["error"]["readiness"] != "READY"
    assert _counts() == (0, 0)


def test_queuer_removed_between_queue_and_run_fails_the_job():
    headers, _ = _register()
    entity_id, _ = _ready_entity(headers)
    job_id = _queue(entity_id, headers).json()["id"]
    # ON DELETE SET NULL on jobs.created_by_user_id: the row survives, the user link is gone.
    with TestingSessionLocal() as db:
        db.execute(text("UPDATE jobs SET created_by_user_id = NULL WHERE id = :id"), {"id": job_id})
        db.commit()
    assert run_pending(job_sessions()) == 1
    job = client.get(f"/jobs/{job_id}", headers=headers).json()
    assert job["status"] == "failed"
    assert job["error"] == "The user who queued this job is no longer active."
    assert _counts() == (0, 0)


def test_refused_run_whose_failure_cannot_be_recorded_is_logged_and_the_queue_moves_on(monkeypatch, caplog):
    headers, _ = _register()
    locked_entity, engagement_id = _ready_entity(headers, engagement=True)
    ok_entity, _ = _ready_entity(headers)
    stuck_id = _queue(locked_entity, headers).json()["id"]
    next_id = _queue(ok_entity, headers).json()["id"]
    with TestingSessionLocal() as db:
        db.execute(text("UPDATE engagements SET status = 'locked' WHERE id = :id"), {"id": engagement_id})
        db.commit()
    real_update = jobs_module.update
    writes: list[int] = []

    def update_fails_the_failure_write(*args, **kwargs):
        # Write 1 is the claim of the stuck job; write 2 is recording its refusal.
        writes.append(1)
        if len(writes) == 2:
            raise OSError("database is locked")
        return real_update(*args, **kwargs)

    monkeypatch.setattr(jobs_module, "update", update_fails_the_failure_write)
    assert run_pending(job_sessions()) == 2
    assert f"Job {stuck_id}: could not record its failure: OSError at" in caplog.text
    with TestingSessionLocal() as db:
        assert db.get(Job, stuck_id).status == "running"  # left for restart recovery
        assert db.get(Job, next_id).status == "succeeded"
    assert _counts()[0] == 1  # only the unlocked entity's run was committed


# --- criterion 7: unexpected error ---


def test_unexpected_error_is_generic_exact_and_logged_by_origin(monkeypatch, caplog):
    headers, _ = _register()
    entity_id, _ = _ready_entity(headers)
    job_id = _queue(entity_id, headers).json()["id"]

    def broken(*_args, **_kwargs):
        raise RuntimeError("client ledger row 42 amount 9999")

    monkeypatch.setattr(scrutiny_router, "run_scrutiny", broken)
    with caplog.at_level(logging.ERROR, logger="app.jobs"):
        assert run_pending(job_sessions()) == 1
    job = client.get(f"/jobs/{job_id}", headers=headers).json()
    assert job["status"] == "failed"
    assert job["error"] == f"Job {job_id} failed unexpectedly. Try again, or report job {job_id} if it keeps failing."
    assert "ledger" not in job["error"] and "RuntimeError" not in job["error"]
    assert f"Job {job_id} failed: RuntimeError at test_jobs_acceptance.py:" in caplog.text
    assert "client ledger row" not in caplog.text
    assert _counts() == (0, 0)


# --- criterion 8: atomic claim ---


def test_claimed_job_is_not_run_by_a_second_pass(probe, file_factory):
    user_id = _owner(file_factory)
    job_id = _enqueue_probe(file_factory, user_id, 1)
    with file_factory() as db:
        assert claim(db, job_id) is True
    with file_factory() as db:
        assert run_job(db, job_id) is False
    assert run_pending(file_factory) == 0
    assert probe == []


def test_concurrent_workers_run_each_queued_job_exactly_once(probe, file_factory):
    user_id = _owner(file_factory)
    job_ids = [_enqueue_probe(file_factory, user_id, n, sleep=0.02) for n in range(12)]
    errors: list[BaseException] = []

    def drain():
        try:
            run_pending(file_factory)
        except BaseException as exc:  # surfaced below; a thread must not swallow it
            errors.append(exc)

    threads = [threading.Thread(target=drain) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors, errors
    assert sorted(probe) == list(range(12))  # every job ran, none twice
    assert {_job_status(file_factory, j) for j in job_ids} == {"succeeded"}


# --- criterion 9: worker ordering, wake, poll, stop, startup recovery, lifespan ---


def test_run_pending_takes_the_oldest_queued_job_first(probe, file_factory):
    user_id = _owner(file_factory)
    first = _enqueue_probe(file_factory, user_id, 1)
    second = _enqueue_probe(file_factory, user_id, 2)
    third = _enqueue_probe(file_factory, user_id, 3)
    with file_factory() as db:
        # Newest id, oldest created_at: created_at decides the order, not the id.
        db.execute(text("UPDATE jobs SET created_at = '2020-01-01 00:00:00' WHERE id = :id"), {"id": third})
        db.commit()
    assert run_pending(file_factory) == 3
    assert probe == [3, 1, 2]
    assert [_job_status(file_factory, j) for j in (first, second, third)] == ["succeeded"] * 3


def test_worker_thread_is_a_named_daemon_and_stops_cleanly(probe, file_factory):
    user_id = _owner(file_factory)
    worker = JobWorker(file_factory)
    worker.start()
    try:
        threads = _worker_threads()
        assert len(threads) == 1 and threads[0].daemon and threads[0].is_alive()
        _enqueue_probe(file_factory, user_id, 7)
        assert _wait_for(lambda: probe == [7], timeout=5)
    finally:
        worker.stop()
    assert not _worker_threads()


def test_enqueue_wakes_an_idle_worker_before_the_poll_interval(probe, file_factory):
    user_id = _owner(file_factory)
    worker = JobWorker(file_factory)
    worker.start()
    try:
        time.sleep(0.3)  # let the worker finish its first empty pass and go to sleep
        started = time.monotonic()
        _enqueue_probe(file_factory, user_id, 9)
        assert _wait_for(lambda: probe == [9], timeout=POLL_SECONDS + 2)
        assert time.monotonic() - started < 1.5, "the enqueue did not wake the worker"
    finally:
        worker.stop()


def test_worker_polls_for_a_job_inserted_without_a_wake(probe, file_factory):
    user_id = _owner(file_factory)
    worker = JobWorker(file_factory)
    worker.start()
    try:
        time.sleep(0.3)
        with file_factory() as db:
            # Bypasses enqueue(), so no wake is sent: only the poll can find it.
            db.add(Job(organization_id=db.get(User, user_id).organization_id, created_by_user_id=user_id,
                       kind="probe", status="queued", params={"n": 11}))
            db.commit()
        assert _wait_for(lambda: probe == [11], timeout=POLL_SECONDS + 3)
    finally:
        worker.stop()


def test_startup_fails_running_jobs_and_still_runs_queued_ones(probe, file_factory):
    user_id = _owner(file_factory)
    with file_factory() as db:
        organization_id = db.get(User, user_id).organization_id
        db.add(Job(organization_id=organization_id, created_by_user_id=user_id, kind="probe", status="running",
                   params={"n": 0}, started_at=func.now()))
        db.commit()
        interrupted_id = db.scalar(select(Job.id).where(Job.status == "running"))
    queued_id = _enqueue_probe(file_factory, user_id, 5)
    worker = JobWorker(file_factory)
    worker.start()
    try:
        with file_factory() as db:
            interrupted = db.get(Job, interrupted_id)
            assert (interrupted.status, interrupted.error) == ("failed", INTERRUPTED)
            assert interrupted.finished_at is not None
        assert _wait_for(lambda: _job_status(file_factory, queued_id) == "succeeded", timeout=5)
        assert probe == [5]
    finally:
        worker.stop()


def test_lifespan_starts_the_worker_on_the_real_session_factory_and_stops_it_on_shutdown(monkeypatch, probe, file_factory):
    user_id = _owner(file_factory)
    monkeypatch.setattr(app_main, "SessionLocal", file_factory)
    with TestClient(app_main.app):
        threads = _worker_threads()
        assert len(threads) == 1 and threads[0].daemon and threads[0].is_alive()
        _enqueue_probe(file_factory, user_id, 21)
        assert _wait_for(lambda: probe == [21], timeout=5)
    assert not _worker_threads()


def test_api_tests_do_not_leave_a_worker_thread_running():
    assert not _worker_threads()

