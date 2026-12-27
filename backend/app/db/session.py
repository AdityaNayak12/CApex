import asyncio

from app import settings
from app.settings import database_url
from fastapi import Depends, HTTPException, Request, status
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


def _engine_options(url: str) -> dict:
    if url.startswith("sqlite"):
        return {"connect_args": {"check_same_thread": False}}
    return {
        "pool_pre_ping": True,  # drop connections the server or a proxy closed while idle
        "pool_recycle": 1800,
        "pool_size": settings.db_pool_size(),
        "max_overflow": settings.db_max_overflow(),
    }


DATABASE_URL = database_url()
engine = create_engine(DATABASE_URL, **_engine_options(DATABASE_URL))
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


# A request keeps its connection until it ends, and each of its sync steps needs a worker thread. With more requests than
# connections, every thread ends up waiting for a connection while the requests that hold one wait for a thread, and the
# whole app stalls. So requests queue here, on the event loop, where waiting takes no thread. One connection stays out of
# the count for the readiness check and background jobs, which do not queue.
_turns = asyncio.Semaphore(max(1, settings.db_pool_size() + settings.db_max_overflow() - 1))
TURN_TIMEOUT_SECONDS = 30


async def _db_turn(request: Request):
    try:
        async with asyncio.timeout(TURN_TIMEOUT_SECONDS):
            await _turns.acquire()
    except TimeoutError:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="The server is busy. Please try again in a moment.") from None
    held = True

    def end_turn():
        nonlocal held
        if held:
            held = False
            _turns.release()

    request.state.end_db_turn = end_turn
    try:
        yield
    finally:
        end_turn()


class _AfterDb:
    """A download sent after the request has given up its database turn. A request normally keeps it until the last byte
    is out, so a few slow downloads would hold every connection. The route closes its session before returning this."""

    async def __call__(self, scope, receive, send):
        scope.get("state", {}).get("end_db_turn", lambda: None)()
        await super().__call__(scope, receive, send)


class FileAfterDb(_AfterDb, FileResponse):
    pass


class StreamAfterDb(_AfterDb, StreamingResponse):
    pass


def get_db(_turn: None = Depends(_db_turn)):
    """FastAPI dependency to provide a database session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
