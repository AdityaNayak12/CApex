"""One child process for the full-year report builds.

Python runs one thread at a time per process, so a build in the web process slowed every other request while it ran.
The rate limiter and everything else kept in memory stays in the web process, so this needs no Redis.
"""
import logging
import multiprocessing
import os
import threading
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from typing import Any, NamedTuple

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app import settings

logger = logging.getLogger(__name__)

# True only inside the child, which may keep large data between builds.
in_child = False

_pool: ProcessPoolExecutor | None = None
_LOCK = threading.Lock()


class _Refused(NamedTuple):
    status_code: int
    detail: Any


def run(db: Session, fn: Callable[..., Any], *args: Any) -> Any:
    """`fn(db, *args)` in the build process, with a session of its own; builds queue there one at a time.

    fn must be a module-level function, and its arguments and result must pickle: pass ids, not rows.
    With HEAVY_BUILD_PROCESS=0 it runs here, on the caller's session.
    """
    if not settings.heavy_build_process():
        return fn(db, *args)
    pool = _executor()
    try:
        result = pool.submit(_call, fn, args).result()
    except BrokenProcessPool as exc:  # the child died, most likely out of memory; the next build gets a new one
        logger.exception("The report build process stopped")
        _discard(pool)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The report could not be built just now. Try again.") from exc
    if isinstance(result, _Refused):
        raise HTTPException(result.status_code, result.detail)
    return result


def start() -> None:
    """Start the child and load the app in it now, so the first report does not wait for that."""
    if settings.heavy_build_process():
        _executor().submit(int)  # the child starts with its first task


def stop() -> None:
    if _pool is not None:
        _discard(_pool)


def _executor() -> ProcessPoolExecutor:
    global _pool
    with _LOCK:
        if _pool is None:
            # spawn: forking a process that already runs threads can copy a lock that nobody will ever release
            _pool = ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn"), initializer=_prepare_child)
        return _pool


def _discard(pool: ProcessPoolExecutor) -> None:
    global _pool
    with _LOCK:
        if _pool is pool:  # not one that another request has already replaced
            _pool = None
    pool.shutdown(wait=False, cancel_futures=True)


def _prepare_child() -> None:
    global in_child
    in_child = True
    threading.Thread(target=_exit_with_parent, name="exit-with-parent", daemon=True).start()
    from app.routers import financials  # noqa: F401  (brings in the analytics build too)


def _exit_with_parent() -> None:
    """Otherwise a child of a stopped server waits for work forever, holding its memory."""
    multiprocessing.parent_process().join()
    os._exit(0)


def _call(fn: Callable[..., Any], args: tuple[Any, ...]) -> Any:
    from app.db import registry  # noqa: F401  (relationships name models from every module)
    from app.db.session import SessionLocal

    try:
        with SessionLocal() as db:
            return fn(db, *args)
    except HTTPException as exc:  # it does not unpickle, and a result that cannot be read breaks the pool
        return _Refused(exc.status_code, exc.detail)
