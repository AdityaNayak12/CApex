import asyncio

import httpx
import pytest
from fastapi import Depends, FastAPI
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import QueuePool

from app.db import session


@pytest.fixture
def small_app(monkeypatch, tmp_path):
    """An app on the real get_db with two connections, far fewer than the worker threads."""
    engine = create_engine(f"sqlite:///{tmp_path}/pool.db", connect_args={"check_same_thread": False},
                           poolclass=QueuePool, pool_size=2, max_overflow=0, pool_timeout=1)
    monkeypatch.setattr(session, "SessionLocal", sessionmaker(bind=engine))
    monkeypatch.setattr(session, "_turns", asyncio.Semaphore(2))
    app = FastAPI()

    def signed_in(db: Session = Depends(session.get_db)):  # like get_current_user: takes the connection in its own thread step
        db.execute(text("SELECT 1"))

    @app.get("/")
    def read(db: Session = Depends(session.get_db), _user: None = Depends(signed_in)):
        return db.scalar(text("SELECT 1"))

    @app.get("/file")
    def download(db: Session = Depends(session.get_db), _user: None = Depends(signed_in)):
        db.close()
        return session.FileAfterDb(__file__)

    yield app
    engine.dispose()


def _burst(app: FastAPI, count: int) -> list[int]:
    async def run():
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return [r.status_code for r in await asyncio.gather(*(client.get("/") for _ in range(count)))]

    return asyncio.run(run())


def test_more_requests_than_connections_queue_instead_of_stalling(small_app):
    assert _burst(small_app, 200) == [200] * 200


def test_a_request_that_waits_too_long_for_its_turn_gets_503(small_app, monkeypatch):
    monkeypatch.setattr(session, "_turns", asyncio.Semaphore(0))
    monkeypatch.setattr(session, "TURN_TIMEOUT_SECONDS", 0.05)
    assert _burst(small_app, 1) == [503]


def test_stalled_downloads_do_not_hold_database_turns(small_app):
    async def run():
        stalled = 0

        async def stall(message):  # a client that asked for the file and reads nothing
            nonlocal stalled
            stalled += 1
            await asyncio.Event().wait()

        async def receive():
            await asyncio.Event().wait()

        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "path": "/file", "raw_path": b"/file",
                 "query_string": b"", "root_path": "", "scheme": "http", "headers": [], "server": ("test", 80), "client": ("test", 1)}
        downloads = [asyncio.create_task(small_app(dict(scope), receive, stall)) for _ in range(5)]
        async with asyncio.timeout(5):
            while stalled < 5:
                await asyncio.sleep(0.01)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=small_app), base_url="http://test") as client:
                assert (await client.get("/")).status_code == 200
        for task in downloads:
            task.cancel()
        await asyncio.gather(*downloads, return_exceptions=True)
        assert session._turns._value == 2  # each turn given back once, not twice

    asyncio.run(run())
