import uuid
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from app.auth.security import create_access_token, hash_password
from app.db.models import AuditException, ScrutinyRun, User
from app import jobs as jobs_module
from app.jobs import INTERRUPTED, Job, claim, recover_interrupted, run_pending
from app.main import app
from app.routers import scrutiny as scrutiny_router
from conftest import TestingSessionLocal, job_sessions

client = TestClient(app)
PERIOD = {"period_start": "2025-04-01", "period_end": "2026-03-31"}


def _register() -> tuple[dict, dict]:
    response = client.post("/auth/register", json={
        "organization_name": f"Jobs Firm {uuid.uuid4().hex}",
        "email": f"{uuid.uuid4().hex}@example.com",
        "password": "Password123!",
    })
    assert response.status_code == 201, response.text
    body = response.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body


def _same_org_headers(owner: dict, role: str) -> dict:
    with TestingSessionLocal() as db:
        user = User(organization_id=owner["organization_id"], email=f"{uuid.uuid4().hex}@example.com",
                    hashed_password=hash_password("Password123!"), role=role, email_verified=True)
        db.add(user)
        db.flush()
        token = create_access_token(user.id, user.organization_id)
        db.commit()
    return {"Authorization": f"Bearer {token}"}


def _ready_entity(headers: dict, *, engagement: bool = False) -> tuple[int, int | None]:
    entity_id = client.post("/entities", headers=headers, json={"name": "Jobs entity", "materiality_threshold": "100.00"}).json()["id"]
    fixture = Path(__file__).parent / "fixtures" / "golden_tally.xml"
    upload = client.post(f"/entities/{entity_id}/upload", headers=headers, files={"file": ("ready.xml", fixture.read_bytes(), "text/xml")})
    assert upload.status_code == 200, upload.text
    engagement_id = None
    if engagement:
        created = client.post("/engagements", headers=headers, json={"entity_id": entity_id, "name": "FY 2025-26", **PERIOD})
        assert created.status_code == 201, created.text
        engagement_id = created.json()["id"]
    return entity_id, engagement_id


def _queue(entity_id: int, headers: dict):
    return client.post(f"/entities/{entity_id}/scrutiny-run", params=PERIOD, headers=headers)


def _counts() -> tuple[int, int]:
    with TestingSessionLocal() as db:
        return db.scalar(select(func.count()).select_from(ScrutinyRun)), db.scalar(select(func.count()).select_from(AuditException))


def test_scrutiny_run_is_queued_then_succeeds_with_the_summary():
    headers, _ = _register()
    entity_id, _ = _ready_entity(headers)
    queued = _queue(entity_id, headers)
    assert queued.status_code == 202, queued.text
    body = queued.json()
    assert set(body) == {"id", "kind", "status", "result", "error", "created_at", "started_at", "finished_at"}
    assert (body["kind"], body["status"], body["result"]) == ("scrutiny_run", "queued", None)
    assert _counts() == (0, 0)  # nothing computed in the request

    assert run_pending(job_sessions()) == 1
    job = client.get(f"/jobs/{body['id']}", headers=headers).json()
    assert job["status"] == "succeeded" and job["error"] is None
    assert job["started_at"] and job["finished_at"]
    assert job["result"]["status"] == "success"
    with TestingSessionLocal() as db:
        run = db.get(ScrutinyRun, job["result"]["scrutiny_run_id"])
        assert run.status == "COMPLETED"
        assert job["result"]["exceptions_count"] == db.scalar(
            select(func.count()).select_from(AuditException).where(AuditException.scrutiny_run_id == run.id))


def test_second_post_while_active_returns_the_same_job():
    headers, _ = _register()
    entity_id, _ = _ready_entity(headers)
    first = _queue(entity_id, headers)
    second = _queue(entity_id, headers)
    assert first.status_code == second.status_code == 202
    assert first.json()["id"] == second.json()["id"]
    assert run_pending(job_sessions()) == 1
    # Once finished, a new POST queues a new job.
    third = _queue(entity_id, headers)
    assert third.status_code == 202 and third.json()["id"] != first.json()["id"]


def test_get_job_is_scoped_to_the_organization_and_refuses_clients():
    headers, owner = _register()
    entity_id, _ = _ready_entity(headers)
    job_id = _queue(entity_id, headers).json()["id"]
    other_headers, _ = _register()
    assert client.get(f"/jobs/{job_id}", headers=other_headers).status_code == 404
    assert client.get(f"/jobs/{job_id}", headers=_same_org_headers(owner, "client")).status_code == 403
    colleague = client.get(f"/jobs/{job_id}", headers=_same_org_headers(owner, "manager"))
    assert colleague.status_code == 200 and colleague.json()["id"] == job_id


def test_synchronous_checks_still_fail_the_post():
    headers, _ = _register()
    assert _queue(999_999, headers).status_code == 404
    not_ready = client.post("/entities", headers=headers, json={"name": "Empty", "materiality_threshold": "0"}).json()["id"]
    assert _queue(not_ready, headers).status_code == 409
    entity_id, engagement_id = _ready_entity(headers, engagement=True)
    with TestingSessionLocal() as db:
        db.execute(text("UPDATE engagements SET status = 'locked' WHERE id = :id"), {"id": engagement_id})
        db.commit()
    assert _queue(entity_id, headers).status_code == 409
    with TestingSessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Job)) == 0


def test_run_time_recheck_failure_fails_the_job_and_commits_nothing():
    headers, _ = _register()
    entity_id, engagement_id = _ready_entity(headers, engagement=True)
    job_id = _queue(entity_id, headers).json()["id"]
    with TestingSessionLocal() as db:
        db.execute(text("UPDATE engagements SET status = 'locked' WHERE id = :id"), {"id": engagement_id})
        db.commit()
    run_pending(job_sessions())
    job = client.get(f"/jobs/{job_id}", headers=headers).json()
    assert job["status"] == "failed"
    assert "locked" in job["error"].lower()
    assert _counts() == (0, 0)


def test_inactive_queuer_fails_the_job():
    headers, owner = _register()
    entity_id, _ = _ready_entity(headers)
    job_id = _queue(entity_id, headers).json()["id"]
    with TestingSessionLocal() as db:
        db.get(User, owner["user_id"]).is_active = False
        db.commit()
    run_pending(job_sessions())
    with TestingSessionLocal() as db:
        job = db.get(Job, job_id)
        assert job.status == "failed" and job.error
    assert _counts() == (0, 0)


def test_unexpected_error_fails_with_a_generic_message_and_commits_nothing(monkeypatch, caplog):
    headers, _ = _register()
    entity_id, _ = _ready_entity(headers)
    job_id = _queue(entity_id, headers).json()["id"]

    def broken(*_args, **_kwargs):
        raise RuntimeError("secret ledger detail")

    monkeypatch.setattr(scrutiny_router, "run_scrutiny", broken)
    run_pending(job_sessions())
    job = client.get(f"/jobs/{job_id}", headers=headers).json()
    assert job["status"] == "failed"
    assert str(job_id) in job["error"]
    assert "secret" not in job["error"]
    assert "secret" not in caplog.text and "RuntimeError" in caplog.text
    assert _counts() == (0, 0)


def test_a_job_is_claimed_only_once():
    headers, _ = _register()
    entity_id, _ = _ready_entity(headers)
    job_id = _queue(entity_id, headers).json()["id"]
    with TestingSessionLocal() as db:
        assert claim(db, job_id) is True
        assert claim(db, job_id) is False
        assert db.get(Job, job_id).status == "running"
    assert run_pending(job_sessions()) == 0
    assert _counts() == (0, 0)


def test_restart_fails_running_jobs_and_keeps_queued_ones():
    headers, _ = _register()
    first_entity, _ = _ready_entity(headers)
    second_entity, _ = _ready_entity(headers)
    running_id = _queue(first_entity, headers).json()["id"]
    queued_id = _queue(second_entity, headers).json()["id"]
    with TestingSessionLocal() as db:
        assert claim(db, running_id)
    assert recover_interrupted(job_sessions()) == 1
    with TestingSessionLocal() as db:
        interrupted = db.get(Job, running_id)
        assert (interrupted.status, interrupted.error) == ("failed", INTERRUPTED)
        assert interrupted.finished_at is not None
        assert db.get(Job, queued_id).status == "queued"
    assert run_pending(job_sessions()) == 1
    with TestingSessionLocal() as db:
        assert db.get(Job, queued_id).status == "succeeded"


def test_a_failure_that_cannot_be_recorded_is_logged_and_the_queue_moves_on(monkeypatch, caplog):
    headers, _ = _register()
    first_entity, _ = _ready_entity(headers)
    second_entity, _ = _ready_entity(headers)
    stuck_id = _queue(first_entity, headers).json()["id"]
    next_id = _queue(second_entity, headers).json()["id"]
    real_run, real_update = scrutiny_router.run_scrutiny, jobs_module.update
    state = {"run_failed": False, "write_failed": False}

    def run_once_broken(*args, **kwargs):
        if not state["run_failed"]:
            state["run_failed"] = True
            raise RuntimeError("secret ledger detail")
        return real_run(*args, **kwargs)

    def update_breaks_the_failure_write(*args, **kwargs):
        if state["run_failed"] and not state["write_failed"]:
            state["write_failed"] = True
            raise OSError("database is locked")
        return real_update(*args, **kwargs)

    monkeypatch.setattr(scrutiny_router, "run_scrutiny", run_once_broken)
    monkeypatch.setattr(jobs_module, "update", update_breaks_the_failure_write)
    assert run_pending(job_sessions()) == 2
    assert f"Job {stuck_id}: could not record its failure: OSError at" in caplog.text
    assert "database is locked" not in caplog.text
    with TestingSessionLocal() as db:
        assert db.get(Job, stuck_id).status == "running"  # left for restart recovery
        assert db.get(Job, next_id).status == "succeeded"
    assert recover_interrupted(job_sessions()) == 1
