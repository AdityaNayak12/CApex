"""The connector's request builder must match the server's byte for byte."""

import os
import sys
from datetime import date

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from app.ingestion.tally_http import build_ledger_request as backend_build  # noqa: E402
from tally_connector.tally import build_ledger_request as client_build  # noqa: E402


def test_client_request_is_byte_identical_to_backend():
    for start, end in [(date(2025, 4, 1), date(2026, 3, 31)), (date(2024, 12, 9), date(2025, 1, 5))]:
        assert client_build("A & B <Co>", start, end) == backend_build("A & B <Co>", start, end)
