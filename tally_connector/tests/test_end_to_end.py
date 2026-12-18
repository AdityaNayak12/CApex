"""Real client against the real FastAPI app (uvicorn in a subprocess) and a fake Tally."""

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

import pytest

from tally_connector import cli
from tally_connector.sync import SyncRequest, run_sync
from tally_connector.tally import tcp_open
from tally_connector.tests import fake_tally as ft

REPO = Path(__file__).resolve().parents[2]
BACKEND = REPO / "backend"
FIXTURE = BACKEND / "tests" / "fixtures" / "tally_prime_collection_synthetic.xml"
GUID = "a64a1111-2222-3333-4444-555566667777"

needs_backend = pytest.mark.skipif(
    not FIXTURE.exists() or any(importlib.util.find_spec(m) is None for m in ("fastapi", "uvicorn", "sqlalchemy")),
    reason="backend dependencies or fixture not available in this interpreter")


@pytest.fixture
def server(tmp_path, free_port):
    db_file = tmp_path / "e2e.db"
    env = dict(os.environ, PYTHONPATH=str(BACKEND), PYTHONUNBUFFERED="1")
    env.pop("DATABASE_URL", None)
    proc = subprocess.Popen(
        [sys.executable, str(Path(__file__).with_name("e2e_server.py")), str(db_file), str(free_port)],
        cwd=str(BACKEND), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        line = proc.stdout.readline()
        if not line:
            pytest.fail("backend failed to start: " + proc.stderr.read()[-2000:])
        seed = json.loads(line)
        deadline = time.time() + 30
        while not tcp_open("127.0.0.1", free_port, timeout=0.5):
            if proc.poll() is not None or time.time() > deadline:
                pytest.fail("backend did not listen: " + (proc.stderr.read()[-2000:] if proc.poll() is not None else ""))
            time.sleep(0.1)
        seed.update(url="http://127.0.0.1:{}".format(free_port), db=str(db_file))
        yield seed
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def _rows(db, sql, *args):
    conn = sqlite3.connect(db)
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


@needs_backend
def test_full_flow_against_real_server(server, fake_tally, make_cfg):
    fake_tally.ledger_reply = FIXTURE.read_bytes()
    cfg = make_cfg(fake_tally.port, ingest_base_url=server["url"], max_retries=1)
    logs = []
    request = SyncRequest(GUID, date(2025, 4, 1), date(2026, 3, 31), entity_id=server["entity_id"])

    summary = run_sync(cfg, server["token"], [request], logs.append, sleep=lambda s: None)
    assert [i.status for i in summary.items] == ["uploaded"], [i.message for i in summary.items]
    assert summary.exit_code == 0

    batches = _rows(server["db"], "select id, status, source, entity_id from import_batches")
    assert len(batches) == 1 and batches[0][1] == "ACTIVE" and batches[0][3] == server["entity_id"]
    assert summary.items[0].message.startswith("7 vouchers, 12 ledgers")  # server's own count of the 7 fixture vouchers
    (lines,) = _rows(server["db"], "select count(*) from transactions")[0]
    assert lines > 0
    bound = _rows(server["db"], "select tally_company_guid, tally_company_name from entities where id = ?",
                  server["entity_id"])
    assert bound == [(GUID, "ABC & Sons Pvt Ltd")]

    again = run_sync(cfg, server["token"], [request], logs.append, sleep=lambda s: None)
    assert [i.status for i in again.items] == ["replay"] and again.exit_code == 0
    assert _rows(server["db"], "select count(*) from import_batches") == [(1,)]
    assert _rows(server["db"], "select count(*) from transactions") == [(lines,)]
    assert server["token"] not in "\n".join(logs)

    # the company is now mapped: no entity_id needed
    no_entity = SyncRequest(GUID, date(2025, 4, 1), date(2026, 3, 31))
    assert run_sync(cfg, server["token"], [no_entity], logs.append, sleep=lambda s: None).items[0].status == "replay"


@needs_backend
def test_balances_that_do_not_roll_forward_are_rejected(server, fake_tally, make_cfg):
    # A voucher moved out of the year while Tally's closings still include it: the server skips the voucher,
    # so two ledgers no longer roll forward and nothing is imported.
    fake_tally.ledger_reply = FIXTURE.read_bytes().replace(
        b'<DATE TYPE="Date">20250405</DATE>', b'<DATE TYPE="Date">20260405</DATE>', 1)
    cfg = make_cfg(fake_tally.port, ingest_base_url=server["url"], max_retries=1)
    request = SyncRequest(GUID, date(2025, 4, 1), date(2026, 3, 31), entity_id=server["entity_id"])

    summary = run_sync(cfg, server["token"], [request], [].append, sleep=lambda s: None)
    item = summary.items[0]
    assert item.status == "failed" and "rollforward_mismatch" in item.message and "2 ledgers" in item.message
    assert summary.exit_code == 1
    assert _rows(server["db"], "select count(*) from import_batches") == [(0,)]


@needs_backend
def test_cli_pair_and_bad_token_against_real_server(server, fake_tally, tmp_path, capsys, monkeypatch):
    for name in ("TALLY_CONNECTOR_INGEST_URL", "TALLY_HOST", "TALLY_PORT", "TALLY_CONNECTOR_HOME"):
        monkeypatch.delenv(name, raising=False)
    config = tmp_path / "cfg" / "config.json"
    base = ["--config", str(config)]
    bad = "tcn_" + "q" * 43
    assert cli.main(base + ["pair", "--token", bad, "--url", server["url"]]) == 3
    assert "Token rejected by server" in capsys.readouterr().out
    assert cli.main(base + ["pair", "--token", server["token"], "--url", server["url"]]) == 0
    assert "E2E Firm" in capsys.readouterr().out
    assert cli.main(base + ["entities"]) == 0
    assert "Synthetic Traders" in capsys.readouterr().out
