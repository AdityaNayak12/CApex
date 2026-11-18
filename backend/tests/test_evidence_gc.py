"""M10: orphaned evidence files are collected, without touching live, in-flight or foreign files."""
import os
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.audit import evidence as evidence_module
from app.audit.evidence import GC_MIN_AGE_SECONDS, gc_evidence_storage
from app.main import app


class FakeDb:
    """Just enough of a session for the one query the cleanup makes."""

    def __init__(self, referenced):
        self.referenced = referenced

    def query(self, _column):
        return self

    def all(self):
        return [(key,) for key in self.referenced]


@pytest.fixture
def root(monkeypatch, tmp_path):
    monkeypatch.setenv("EVIDENCE_STORAGE_ROOT", str(tmp_path))
    return tmp_path


def _file(root, name=None, *, age_seconds=0):
    name = name or uuid.uuid4().hex
    path = root / name
    path.write_bytes(b"x")
    stamp = time.time() - age_seconds
    os.utime(path, (stamp, stamp))
    return name


DAY = GC_MIN_AGE_SECONDS


def _live(root, count=4):
    return [_file(root, age_seconds=10 * DAY) for _ in range(count)]


def test_old_unreferenced_files_are_removed_and_reported(root):
    live = _live(root)
    orphan = _file(root, age_seconds=DAY + 60)
    assert gc_evidence_storage(FakeDb(live)) == [orphan]
    assert not (root / orphan).exists()
    assert all((root / name).exists() for name in live)


def test_referenced_files_stay_whatever_their_age(root):
    live = _file(root, age_seconds=10 * DAY)
    assert gc_evidence_storage(FakeDb([live])) == []
    assert (root / live).exists()


def test_a_file_newer_than_the_minimum_age_may_be_an_upload_in_flight(root):
    live = _live(root)
    fresh = _file(root, age_seconds=60)
    assert gc_evidence_storage(FakeDb(live)) == []
    assert (root / fresh).exists()
    assert gc_evidence_storage(FakeDb(live), min_age_seconds=30) == [fresh]


def test_files_that_are_not_ours_are_never_touched(root):
    foreign = _file(root, "notes.txt", age_seconds=10 * DAY)
    wrong_length = _file(root, uuid.uuid4().hex[:31], age_seconds=10 * DAY)
    upper_case = _file(root, uuid.uuid4().hex.upper(), age_seconds=10 * DAY)
    nested_dir = root / "sub"
    nested_dir.mkdir()
    nested = _file(nested_dir, age_seconds=10 * DAY)
    assert gc_evidence_storage(FakeDb([])) == []
    assert all((root / name).exists() for name in (foreign, wrong_length, upper_case))
    assert (nested_dir / nested).exists()


def test_dry_run_lists_without_deleting(root):
    live = _live(root)
    orphan = _file(root, age_seconds=DAY + 60)
    assert gc_evidence_storage(FakeDb(live), dry_run=True) == [orphan]
    assert (root / orphan).exists()


def test_a_missing_root_is_not_an_error(monkeypatch, tmp_path):
    monkeypatch.setenv("EVIDENCE_STORAGE_ROOT", str(tmp_path / "does-not-exist"))
    assert gc_evidence_storage(FakeDb([])) == []


def test_the_cleanup_runs_at_startup_unless_turned_off(monkeypatch):
    calls = []
    monkeypatch.setattr(main_module, "collect_orphaned_evidence", lambda: calls.append(1))
    monkeypatch.setenv("EVIDENCE_GC_ON_START", "1")
    with TestClient(app):
        pass
    for _ in range(50):  # the thread is a daemon: give it a moment
        if calls:
            break
        time.sleep(0.02)
    assert calls == [1]

    monkeypatch.setenv("EVIDENCE_GC_ON_START", "0")
    with TestClient(app):
        pass
    time.sleep(0.1)
    assert calls == [1]


def test_collect_orphaned_evidence_never_raises(monkeypatch):
    def boom(_db, **_kw):
        raise RuntimeError("disk gone")

    monkeypatch.setattr(evidence_module, "gc_evidence_storage", boom)
    assert evidence_module.collect_orphaned_evidence() == []


def test_it_refuses_to_delete_when_most_files_look_orphaned(root, caplog):
    """An empty or older database (recreated volume, restored backup, two databases on one directory) must not wipe the vault."""
    files = [_file(root, age_seconds=10 * DAY) for _ in range(6)]
    with caplog.at_level("WARNING"):
        assert gc_evidence_storage(FakeDb([])) == []
    assert "wrong database" in caplog.text
    assert all((root / name).exists() for name in files)
    # Half is the limit, not over it: 3 orphans among 6 are collected.
    assert sorted(gc_evidence_storage(FakeDb(files[:3]))) == sorted(files[3:])


def test_the_guard_can_be_overridden_on_purpose(root):
    files = [_file(root, age_seconds=10 * DAY) for _ in range(4)]
    assert sorted(gc_evidence_storage(FakeDb([]), max_fraction=None)) == sorted(files)
    assert not any((root / name).exists() for name in files)


def test_a_dry_run_reports_orphans_even_when_the_guard_would_stop_a_real_run(root):
    files = [_file(root, age_seconds=10 * DAY) for _ in range(3)]
    assert sorted(gc_evidence_storage(FakeDb([]), dry_run=True)) == sorted(files)
