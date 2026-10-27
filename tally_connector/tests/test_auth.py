import logging
import os
import stat
import sys

import pytest

import tally_connector.auth as auth
from tally_connector.auth import DpapiStore, FileStore, get_store, mask, redact

TOKEN = "tcn_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0UvWx"


def test_file_store_round_trip_and_clear(tmp_path):
    store = FileStore(str(tmp_path / "nested" / "token.txt"))
    assert store.load() is None
    store.save(TOKEN)
    assert store.load() == TOKEN
    store.save(TOKEN + "2")
    assert store.load() == TOKEN + "2"
    store.clear()
    assert store.load() is None
    store.clear()  # idempotent


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_file_store_is_0600(tmp_path):
    path = tmp_path / "token.txt"
    FileStore(str(path)).save(TOKEN)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_file_store_warns_once_and_never_logs_token(tmp_path, caplog, monkeypatch):
    monkeypatch.setattr(auth, "_warned_plaintext", False)
    with caplog.at_level(logging.WARNING, logger="tally_connector.auth"):
        FileStore(str(tmp_path / "a")).save(TOKEN)
        FileStore(str(tmp_path / "b")).save(TOKEN)
    assert len(caplog.records) == 1
    assert TOKEN not in caplog.text


def test_repr_never_contains_token(tmp_path):
    store = FileStore(str(tmp_path / "t"))
    store.save(TOKEN)
    assert TOKEN not in repr(store)
    assert TOKEN not in repr(get_store(str(tmp_path)))


def test_get_store_picks_by_platform(tmp_path):
    store = get_store(str(tmp_path))
    assert isinstance(store, DpapiStore if sys.platform == "win32" else FileStore)
    assert os.path.dirname(store.path) == str(tmp_path)


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows only")
def test_dpapi_round_trip_and_blob_is_not_plaintext(tmp_path):
    store = DpapiStore(str(tmp_path / "token.bin"))
    store.save(TOKEN)
    assert store.load() == TOKEN
    assert TOKEN.encode() not in (tmp_path / "token.bin").read_bytes()
    store.clear()
    assert store.load() is None


def test_mask_and_redact():
    assert mask(TOKEN) == "tcn_****" + TOKEN[-4:]
    text = "Authorization: Bearer {} failed; again {}".format(TOKEN, TOKEN)
    out = redact(text, TOKEN)
    assert TOKEN not in out
    assert out.count("tcn_****" + TOKEN[-4:]) == 2
    other = "tcn_" + "Z" * 40
    assert other not in redact("x " + other)
    assert redact("nothing here", None) == "nothing here"
