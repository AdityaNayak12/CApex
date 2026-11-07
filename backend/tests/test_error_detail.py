import asyncio
import json
from datetime import datetime

import pytest
from pydantic import BaseModel

from app.db.models import User
from app.errors import GENERIC_DETAIL, public_detail
from app.main import _value_error_handler


class _Payload(BaseModel):
    amount: int


def _caught(fn) -> BaseException:
    with pytest.raises(ValueError) as info:
        fn()
    return info.value


def test_app_raised_message_is_shown():
    exc = _caught(lambda: User(email="a@example.com", role="bogus"))
    assert public_detail(exc) == "Invalid user role: bogus"


@pytest.mark.parametrize("fn", [
    lambda: _Payload(amount="secret-internal-value"),  # pydantic ValidationError echoes the input
    lambda: datetime.strptime("secret-internal-value", "%Y"),  # stdlib _strptime frame
])
def test_library_message_is_hidden(fn, caplog):
    exc = _caught(fn)
    assert public_detail(exc) == GENERIC_DETAIL
    assert "Hid library error" in caplog.text


def test_global_handler_hides_library_errors_and_keeps_locked_409():
    library = _caught(lambda: _Payload(amount="secret-internal-value"))
    response = asyncio.run(_value_error_handler(None, library))
    assert response.status_code == 422
    assert json.loads(response.body) == {"detail": GENERIC_DETAIL}

    from app.db.models import _prevent_audit_activity_update

    immutable = _caught(lambda: _prevent_audit_activity_update(None, None, None))
    response = asyncio.run(_value_error_handler(None, immutable))
    assert response.status_code == 409
    assert json.loads(response.body) == {"detail": "AuditActivity rows are immutable"}
