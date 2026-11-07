"""Decide which exception messages are safe to show API clients."""
import logging
import os

logger = logging.getLogger("app.errors")

_APP_DIR = os.path.dirname(os.path.abspath(__file__)) + os.sep
GENERIC_DETAIL = "Invalid request."


def raised_in_app(exc: BaseException) -> bool:
    """True when the innermost traceback frame is inside the ``app`` package.

    App code raises ValueError with messages written for users; libraries (pydantic,
    stdlib parsers, ORM) raise ones that can echo internal data.
    shortcut: C builtins (int(), Decimal(), date.fromisoformat()) add no frame, so their
    messages count as app-raised; they only echo the caller's input. Move to an explicit
    error class if a builtin message ever needs hiding.
    """
    tb = exc.__traceback__
    if tb is None:
        return False
    while tb.tb_next is not None:
        tb = tb.tb_next
    return os.path.abspath(tb.tb_frame.f_code.co_filename).startswith(_APP_DIR)


def public_detail(exc: BaseException, fallback: str = GENERIC_DETAIL) -> str:
    """Message for the response body; library messages are logged and replaced."""
    if raised_in_app(exc):
        return str(exc)
    logger.warning("Hid library error from client: %s", type(exc).__name__, exc_info=exc)
    return fallback
