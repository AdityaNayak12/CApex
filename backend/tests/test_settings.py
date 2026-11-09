import pytest

from app import settings
from app.main import on_startup


@pytest.mark.parametrize("value", ["too-short", "replace-with-a-long-random-value"])
def test_weak_or_example_secret_key_stops_startup(monkeypatch, value):
    monkeypatch.setenv("SECRET_KEY", value)
    with pytest.raises(RuntimeError, match="at least 32 characters"):
        on_startup()


@pytest.mark.parametrize("name, value", [
    ("BCRYPT_ROUNDS", "3"),
    ("DB_POOL_SIZE", "lots"),
    ("EVIDENCE_MAX_BYTES", "0"),
    ("MAX_CONNECTOR_XML_BYTES", "-1"),
    ("LOG_LEVEL", "chatty"),
])
def test_malformed_setting_stops_startup_and_names_the_variable(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError, match=name):
        on_startup()


def test_defaults_and_overrides(monkeypatch):
    for name in ("DB_POOL_SIZE", "DB_MAX_OVERFLOW", "EVIDENCE_MAX_UPLOAD_BYTES", "EVIDENCE_MAX_BYTES"):
        monkeypatch.delenv(name, raising=False)
    assert (settings.db_pool_size(), settings.db_max_overflow()) == (5, 10)
    assert settings.evidence_max_upload_bytes() == settings.EVIDENCE_MAX_BYTES_DEFAULT
    monkeypatch.setenv("DB_MAX_OVERFLOW", "0")
    monkeypatch.setenv("EVIDENCE_MAX_BYTES", "100")
    assert settings.db_max_overflow() == 0
    assert settings.evidence_max_upload_bytes() == 100
    monkeypatch.setenv("EVIDENCE_MAX_UPLOAD_BYTES", "200")  # the current name wins over the older one
    assert settings.evidence_max_upload_bytes() == 200
    settings.validate()
