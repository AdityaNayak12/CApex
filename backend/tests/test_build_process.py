"""The child process that builds the full-year reports. Each test runs a real one, on its own SQLite file."""
import os
import subprocess
import sys
import time

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app import build_process


def where_and_what(db, number):
    return os.getpid(), db.execute(text("SELECT :n + 1"), {"n": number}).scalar()


def refuse(db):
    raise HTTPException(409, {"message": "Release checks failing"})


def die(db):
    os._exit(1)


@pytest.fixture
def child(monkeypatch, tmp_path):
    monkeypatch.setenv("HEAVY_BUILD_PROCESS", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'child.db'}")
    yield
    build_process.stop()


def test_builds_run_in_one_child_that_survives_a_refusal_and_is_replaced_after_a_crash(child):
    # None as the session: the child must open its own.
    first, answer = build_process.run(None, where_and_what, 41)
    assert first != os.getpid() and answer == 42

    with pytest.raises(HTTPException) as refused:
        build_process.run(None, refuse)
    assert (refused.value.status_code, refused.value.detail) == (409, {"message": "Release checks failing"})
    assert build_process.run(None, where_and_what, 1)[0] == first

    with pytest.raises(HTTPException) as crashed:
        build_process.run(None, die)
    assert crashed.value.status_code == 503
    assert build_process.run(None, where_and_what, 1)[0] not in (first, os.getpid())


def test_the_child_exits_when_the_server_dies(tmp_path):
    server = "import os\nfrom app import build_process\nfrom test_build_process import where_and_what\nif __name__ == '__main__':\n    print(build_process.run(None, where_and_what, 1)[0], flush=True)\n    os._exit(1)\n"
    (tmp_path / "server.py").write_text(server)
    env = {**os.environ, "HEAVY_BUILD_PROCESS": "1", "DATABASE_URL": f"sqlite:///{tmp_path / 'child.db'}", "PYTHONPATH": os.pathsep.join(path for path in sys.path if path)}
    child_pid = int(subprocess.run([sys.executable, str(tmp_path / "server.py")], env=env, stdout=subprocess.PIPE, text=True, timeout=30).stdout)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            os.kill(child_pid, 0)  # signal 0 only asks whether it is there
        except ProcessLookupError:
            return
        time.sleep(0.05)
    pytest.fail("the build process outlived the server")


def test_builds_run_here_on_the_callers_session_when_switched_off(monkeypatch):
    monkeypatch.setenv("HEAVY_BUILD_PROCESS", "0")
    session = object()
    assert build_process.run(session, lambda db, number: (db, number), 7) == (session, 7)
