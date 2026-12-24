import threading
from pathlib import Path

import pytest
from conftest import TestingSessionLocal
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_financials import _register, _setup

from app import prepared_reports
from app.audit.planning import Engagement
from app.db.models import AuditException, DatasetSummary, Entity
from app.main import app
from app.routers import analytics as analytics_router
from app.routers import financials as financials_router

client = TestClient(app)
PAGES = ("analytics", "financials/mapping", "financials/statements")


@pytest.fixture
def queued(monkeypatch):
    """The clients queued for preparing, as if the API's thread were running."""
    waiting = {}
    monkeypatch.setattr(prepared_reports, "_thread", threading.current_thread())
    monkeypatch.setattr(prepared_reports, "_waiting", waiting)
    return waiting


def test_a_client_is_queued_when_the_import_commits_and_not_at_a_savepoint(queued):
    with TestingSessionLocal() as db:
        with db.begin_nested():
            prepared_reports.prepare_after_commit(db, 7)
        assert list(queued) == []
        with pytest.raises(ValueError):
            with db.begin_nested():
                raise ValueError
        db.commit()
        assert list(queued) == [7]
        queued.clear()
        db.commit()
        assert list(queued) == []


def test_nothing_is_queued_while_the_thread_is_not_running():
    prepared_reports._add([7])
    assert prepared_reports._waiting == {}


def test_an_import_queues_its_client(queued):
    headers = _register("manager")
    entity_id = client.post("/entities", headers=headers, json={"name": "Any client", "materiality_threshold": "100"}).json()["id"]
    queued.clear()
    xml = (Path(__file__).parent / "sample_tally_export.xml").read_bytes()
    response = client.post(f"/entities/{entity_id}/upload", headers=headers, files={"file": ("tally.xml", xml, "application/xml")})
    assert response.status_code == 200, response.text
    assert list(queued) == [entity_id]


def test_an_engagement_created_after_the_import_queues_its_client(queued):
    headers = _register("manager")
    _setup(headers)
    with TestingSessionLocal() as db:
        assert list(queued) == [db.scalar(select(Entity.id))]


def _builds(monkeypatch):
    built = []
    for module, name in ((analytics_router, "analytics_body"), (financials_router, "mapping_body"), (financials_router, "statements_body")):
        real = getattr(module, name)
        monkeypatch.setattr(module, name, lambda *args, _real=real, _name=name: built.append(_name) or _real(*args))
    return built


def test_every_clients_first_visit_finds_its_reports_ready(monkeypatch):
    clients = []
    for _ in range(3):
        headers = _register("manager")
        clients.append((headers, _setup(headers)[0]))
    with TestingSessionLocal() as db:
        entity_ids = prepared_reports.imported_entities(db)
        assert len(entity_ids) == 3
        for entity_id in entity_ids:
            prepared_reports.prepare_entity(db, entity_id)
        assert set(db.scalars(select(DatasetSummary.entity_id))) == set(entity_ids)
    built = _builds(monkeypatch)
    for headers, engagement_id in clients:
        for page in PAGES:
            assert client.get(f"/engagements/{engagement_id}/{page}", headers=headers).status_code == 200
    assert built == []


def test_preparing_saves_no_findings_until_someone_opens_analytics():
    headers = _register("manager")
    engagement_id, _ids = _setup(headers)

    def findings():
        with TestingSessionLocal() as db:
            return db.scalar(select(func.count(AuditException.id)).where(AuditException.engagement_id == engagement_id))

    with TestingSessionLocal() as db:
        prepared_reports.prepare_entity(db, db.get(Engagement, engagement_id).entity_id)
    assert findings() == 0
    report = client.get(f"/engagements/{engagement_id}/analytics", headers=headers).json()
    assert report["variance_findings"]
    assert findings() == len(report["variance_findings"]) + len(report.get("tb_agreement_findings") or [])
    saved = findings()
    client.get(f"/engagements/{engagement_id}/analytics", headers=headers)
    assert findings() == saved


def test_a_client_without_a_statement_format_still_gets_analytics(monkeypatch):
    headers = _register("manager")
    engagement_id, _ids = _setup(headers, constitution=None)
    with TestingSessionLocal() as db:
        prepared_reports.prepare_entity(db, db.get(Engagement, engagement_id).entity_id)
    built = _builds(monkeypatch)
    assert client.get(f"/engagements/{engagement_id}/analytics", headers=headers).status_code == 200
    assert built == []


def test_the_thread_prepares_waiting_clients_survives_a_failure_and_stops(monkeypatch):
    prepared, second = [], threading.Event()

    def prepare(_db, entity_id, _stopped):
        prepared.append(entity_id)
        if entity_id == 1:
            raise RuntimeError("one bad client")
        second.set()

    monkeypatch.setattr(prepared_reports, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(prepared_reports, "imported_entities", lambda _db: [1, 2])
    monkeypatch.setattr(prepared_reports, "prepare_entity", prepare)
    prepared_reports.start()
    thread = prepared_reports._thread
    try:
        assert second.wait(5)
        assert prepared == [1, 2]
    finally:
        prepared_reports.stop()
    thread.join(5)
    assert not thread.is_alive()


def test_a_client_or_year_without_books_is_no_error(caplog):
    headers = _register("manager")
    engagement_id, _ids = _setup(headers)
    with TestingSessionLocal() as db:
        with_books = db.get(Engagement, engagement_id).entity_id
    empty = client.post("/entities", headers=headers, json={"name": "No books", "materiality_threshold": "100", "constitution": "company"}).json()["id"]
    for entity_id, start, end in ((with_books, "2022-04-01", "2023-03-31"), (empty, "2025-04-01", "2026-03-31")):
        created = client.post("/engagements", headers=headers, json={"entity_id": entity_id, "name": "Empty year", "period_start": start, "period_end": end})
        assert created.status_code == 201, created.text
        with TestingSessionLocal() as db:
            prepared_reports.prepare_entity(db, entity_id)
    assert [record.message for record in caplog.records if record.levelname == "ERROR"] == []
