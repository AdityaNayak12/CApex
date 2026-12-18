"""End-to-end smoke test of a built (or source) connector CLI against fake servers.

Starts FakeTally and FakeApi from the test helpers, then drives the CLI as a
subprocess: `pair` (exercises the real token store, DPAPI on Windows), then `sync`.
Asserts exit code 0 for both and one upload in two parts (masters, then vouchers) at the fake API.

Usage (from the repo root):
    python tally_connector/build/smoke.py                          # runs python -m tally_connector
    python tally_connector/build/smoke.py --exe dist\\TallyConnectorCli.exe
"""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from tally_connector.tests import fake_tally as ft  # noqa: E402
from tally_connector.tests.fake_api import FakeApi  # noqa: E402

GUID = "a64a1111-2222-3333-4444-555566667777"


def run(cmd: List[str], env: dict, label: str) -> subprocess.CompletedProcess:
    result = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            universal_newlines=True, timeout=120)
    print("--- {} (exit {}) ---".format(label, result.returncode))
    print(result.stdout)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--exe", nargs="+", default=[sys.executable, "-m", "tally_connector"],
                        help="command that runs the connector CLI (default: python -m tally_connector)")
    args = parser.parse_args()
    exe = list(args.exe)

    tally = ft.FakeTallyServer(ledger_reply=ft.voucher_xml(3))
    api = FakeApi()
    try:
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, TALLY_CONNECTOR_HOME=home, TALLY_CONNECTOR_INGEST_URL=api.url,
                       TALLY_PORT=str(tally.port), TALLY_HOST="127.0.0.1")
            env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")

            paired = run(exe + ["pair", "--token", api.token], env, "pair")
            assert paired.returncode == 0, "pair exited {}".format(paired.returncode)
            assert "Paired with" in paired.stdout, "pair did not confirm pairing"
            assert api.token not in paired.stdout, "token leaked in pair output"
            assert any(r["path"] == "/connector/whoami" for r in api.requests), "pair did not call whoami"

            synced = run(exe + ["sync", "--company", GUID, "--entity", "1"], env, "sync")
            assert synced.returncode == 0, "sync exited {}".format(synced.returncode)
            assert api.token not in synced.stdout, "token leaked in sync output"
            uploads = api.uploads()
            assert len(uploads) == 2, "expected 2 part uploads, got {}".format(len(uploads))
            parts = sorted(api.batches.values(), key=lambda b: b["metadata"]["part_index"])
            assert len(parts) == 2, "expected 2 stored parts, got {}".format(len(parts))
            assert len({p["metadata"]["upload_id"] for p in parts}) == 1, "parts belong to different uploads"
            assert [p["xml"].count(b"<VOUCHER ") for p in parts] == [0, 3], "expected masters, then 3 vouchers"
            for part in parts:
                assert part["metadata"]["report_type"] == "tally_sync_part"
                assert part["metadata"]["idempotency_key"] == hashlib.sha256(part["xml"]).hexdigest()
            assert any("Export" in b for b in tally.bodies), "no Export request reached Tally"
    finally:
        tally.stop()
        api.stop()
    print("smoke OK: pair + sync, 1 upload in 2 parts")
    return 0


if __name__ == "__main__":
    sys.exit(main())
