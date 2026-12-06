"""Request IDs and log setup. Every log line from the app carries the ID of the request it belongs to."""
import logging
import os
import re
import time
import uuid
from contextvars import ContextVar

from fastapi import Request
from fastapi.responses import JSONResponse

from app import settings

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")
_INCOMING_ID = re.compile(r"[A-Za-z0-9._-]{8,64}")  # a proxy's ID is reused only if it is safe to log
access_logger = logging.getLogger("app.access")
logger = logging.getLogger("app.errors")


class _RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


def configure_logging() -> None:
    """Log the `app.*` tree to stderr at LOG_LEVEL (default INFO). Uvicorn keeps its own loggers."""
    app_logger = logging.getLogger("app")
    if any(isinstance(f, _RequestIdFilter) for h in app_logger.handlers for f in h.filters):
        return
    handler = logging.StreamHandler()
    handler.addFilter(_RequestIdFilter())
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s"))
    app_logger.addHandler(handler)
    app_logger.setLevel(settings.log_level())
    _init_error_reporting()


def _scrub_event(event: dict, _hint: dict) -> dict:
    """Blank exception messages: upload errors can quote client ledger data. Type and stack frames stay."""
    for exc in (event.get("exception") or {}).get("values") or []:
        exc["value"] = ""
    return event


def _init_error_reporting() -> None:
    """Send ERROR logs and unhandled errors to Sentry, when SENTRY_DSN is set. Errors only, no tracing."""
    dsn = settings.sentry_dsn()
    if dsn is None:
        return
    import sentry_sdk
    from sentry_sdk.integrations.logging import LoggingIntegration

    sentry_sdk.init(
        dsn=dsn,
        before_send=_scrub_event,
        # Unhandled request and job errors reach Sentry through logger.exception; SDK 3 sends no log events by default.
        integrations=[LoggingIntegration(level=None, event_level=logging.ERROR)],
        # Nothing from the request or the job beyond method, path and stack: no user, cookies, headers,
        # query strings (invite and reset tokens), bodies, SQL parameters, job arguments or frame locals.
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "http_headers": {"request": {"mode": "off"}},
            "http_bodies": [],
            "url_query_params": {"mode": "off"},
            "database_query_data": False,
            "queues": False,
            "stack_frame_variables": False,
        },
    )


async def request_context(request: Request, call_next):
    """Tag the request with an ID, log one access line, and turn unhandled errors into a logged 500."""
    incoming = request.headers.get("x-request-id", "")
    request_id = incoming if _INCOMING_ID.fullmatch(incoming) else uuid.uuid4().hex
    token = request_id_var.set(request_id)
    started = time.perf_counter()
    try:
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("Unhandled error on %s %s", request.method, request.url.path)
            response = JSONResponse(status_code=500, content={"detail": "Internal server error.", "request_id": request_id})
        response.headers["X-Request-ID"] = request_id
        # Path only: query strings can carry tokens.
        access_logger.info("%s %s %s %.0fms", request.method, request.url.path, response.status_code, (time.perf_counter() - started) * 1000)
        return response
    finally:
        request_id_var.reset(token)


def error_origin(exc: BaseException) -> str:
    """Type and raising line of an error, without its message: upload errors can quote client ledger data."""
    tb = exc.__traceback__
    while tb is not None and tb.tb_next is not None:
        tb = tb.tb_next
    where = f" at {os.path.basename(tb.tb_frame.f_code.co_filename)}:{tb.tb_lineno}" if tb else ""
    return f"{type(exc).__name__}{where}"
