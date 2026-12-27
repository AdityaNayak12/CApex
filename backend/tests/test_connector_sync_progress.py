"""The connector reports a sync's progress; the import page reads it back."""

from datetime import timedelta

import pytest

from app.clock import utcnow
from app.db.models import ConnectorSync
from conftest import TestingSessionLocal
from test_connector_tokens import _make_user
from test_connector_upload import (  # noqa: F401 - background and the limiter reset are fixtures
    _async_sync_upload, _bearer, _reset_rate_limiter, _setup, _sync_parts, _unrolled_parts, background, client)

PERIOD = {"period_start": "2025-04-01", "period_end": "2026-03-31"}


def _start(ctx, entity_id=None):
    return client.post("/connector/syncs", headers=_bearer(ctx["token"]),
                       json={"entity_id": entity_id or ctx["entity_id"], **PERIOD})


def _report(ctx, sync_id, **body):
    return client.put(f"/connector/syncs/{sync_id}", headers=_bearer(ctx["token"]),
                      json={"status": "running", "percent": 10, "message": "Reading", **body})


def _shown(ctx):
    response = client.get(f"/connector/entities/{ctx['entity_id']}/sync", headers=ctx["jwt"])
    assert response.status_code == 200, response.text
    return response.json()


def test_start_returns_the_import_page_link_and_the_page_sees_progress(monkeypatch):
    monkeypatch.setenv("APP_BASE_URL", "https://app.example.com/")
    ctx = _setup()
    assert _shown(ctx) is None
    started = _start(ctx)
    assert started.status_code == 201, started.text
    assert started.json()["web_url"] == (
        f"https://app.example.com/app/import?sync={ctx['entity_id']}&from=2025-04-01&to=2026-03-31")
    assert _report(ctx, started.json()["id"], percent=30, message="Reading vouchers (2 of 5)").status_code == 204
    shown = _shown(ctx)
    assert (shown["status"], shown["percent"], shown["message"]) == ("running", 30, "Reading vouchers (2 of 5)")
    assert (shown["period_start"], shown["period_end"]) == ("2025-04-01", "2026-03-31")


def test_link_falls_back_to_the_frontend_origin(monkeypatch):
    monkeypatch.delenv("APP_BASE_URL", raising=False)
    monkeypatch.setenv("CORS_ORIGINS", "https://web.example.com,https://other.example.com")
    assert _start(_setup()).json()["web_url"].startswith("https://web.example.com/app/import?sync=")


def test_an_error_inside_tally_reaches_the_page():
    ctx = _setup()
    sync_id = _start(ctx).json()["id"]
    _report(ctx, sync_id, status="failed", message="Tally is not answering for 'ABC'.")
    shown = _shown(ctx)
    assert shown["status"] == "failed" and shown["message"] == "Tally is not answering for 'ABC'."


def test_a_connector_that_goes_silent_shows_as_failed_until_it_reports_again():
    ctx = _setup()
    sync_id = _start(ctx).json()["id"]
    with TestingSessionLocal() as db:
        db.get(ConnectorSync, sync_id).updated_at = utcnow() - timedelta(minutes=5)
        db.commit()
    shown = _shown(ctx)
    assert shown["status"] == "failed" and "stopped reporting" in shown["message"]
    _report(ctx, sync_id)
    assert _shown(ctx)["status"] == "running"


def test_a_new_sync_replaces_the_last_one():
    ctx = _setup()
    first = _start(ctx).json()["id"]
    _report(ctx, first, status="failed", message="old error")
    second = _start(ctx).json()["id"]
    assert _shown(ctx)["id"] == second and _shown(ctx)["status"] == "running"
    assert _report(ctx, first).status_code == 404
    with TestingSessionLocal() as db:
        assert db.query(ConnectorSync).filter(ConnectorSync.entity_id == ctx["entity_id"]).count() == 1


def test_the_import_outranks_what_the_connector_last_said(background):  # noqa: F811
    ctx = _setup()
    sync_id = _start(ctx).json()["id"]
    job_id = _async_sync_upload(ctx, _sync_parts((4, 3))).json()["job_id"]
    assert _report(ctx, sync_id, percent=75, job_id=job_id).status_code == 204
    with TestingSessionLocal() as db:  # the connector was closed: only the job counts now
        db.get(ConnectorSync, sync_id).updated_at = utcnow() - timedelta(minutes=5)
        db.commit()
    assert _shown(ctx)["status"] == "running"
    background.run()
    shown = _shown(ctx)
    assert (shown["status"], shown["percent"]) == ("succeeded", 100)
    assert "vouchers" in shown["message"]


def test_a_refused_import_shows_the_servers_reason(background):  # noqa: F811
    ctx = _setup()
    sync_id = _start(ctx).json()["id"]
    job_id = _async_sync_upload(ctx, _unrolled_parts()).json()["job_id"]
    _report(ctx, sync_id, percent=75, job_id=job_id)
    background.run()
    shown = _shown(ctx)
    assert shown["status"] == "failed" and "roll forward" in shown["message"]


def test_syncs_stay_inside_the_firm(background):  # noqa: F811
    ctx, other = _setup(), _setup()
    sync_id = _start(ctx).json()["id"]
    assert _start(other, entity_id=ctx["entity_id"]).status_code == 404
    assert _report(other, sync_id).status_code == 404
    assert client.get(f"/connector/entities/{ctx['entity_id']}/sync", headers=other["jwt"]).status_code == 404
    job_id = _async_sync_upload(other, _sync_parts((4, 3))).json()["job_id"]
    assert _report(ctx, sync_id, job_id=job_id).status_code == 404  # another firm's import
    client_login, _, _ = _make_user("client", ctx["org_id"])
    assert client.get(f"/connector/entities/{ctx['entity_id']}/sync", headers=client_login).status_code == 403


@pytest.mark.parametrize("body", [{"percent": 101}, {"status": "paused"}, {"message": "x" * 2001}])
def test_bad_reports_are_refused(body):
    ctx = _setup()
    assert _report(ctx, _start(ctx).json()["id"], **body).status_code == 422
