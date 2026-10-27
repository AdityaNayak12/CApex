"""AC-4: the connector upload path and the server pull parse the same bytes identically."""

import gzip
import hashlib
from datetime import date
from pathlib import Path

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import LedgerAccount, TrialBalanceSnapshot
from app.ingestion.connector_upload import read_gzip_bounded
from app.ingestion.tally_http import fetch_trial_balance, validate_parsed_tally
from app.ingestion.tally_normalizer import normalize_tally_data
from app.ingestion.tally_parser import parse_tally_xml

FIXTURE = Path(__file__).parent / "fixtures" / "tally_prime_collection_synthetic.xml"
COMPANY = "Synthetic Traders LLP"
PERIOD_START = date(2025, 4, 1)
PERIOD_END = date(2026, 3, 31)


class _Stream:
    def __init__(self, response):
        self.response = response

    def __enter__(self):
        return self.response

    def __exit__(self, *_args):
        self.response.close()


def _server_pull(monkeypatch, xml: bytes):
    def fake_stream(*args, **kwargs):
        return _Stream(httpx.Response(200, content=xml, request=httpx.Request("POST", args[1])))

    monkeypatch.setattr("app.ingestion.tally_http.httpx.stream", fake_stream)
    return fetch_trial_balance(
        endpoint="http://8.8.8.8:9000",
        company_name=COMPANY,
        period_start=PERIOD_START,
        period_end=PERIOD_END,
    )


def _upload_path(xml: bytes):
    round_tripped = read_gzip_bounded(gzip.compress(xml), 32 * 1024 * 1024)
    parsed = parse_tally_xml(
        round_tripped,
        fallback_entity_name=COMPANY,
        fallback_period_start=PERIOD_START,
        fallback_period_end=PERIOD_END,
        require_status=True,
        balance_sign="tally",
    )
    validate_parsed_tally(parsed, company_name=COMPANY, period_start=PERIOD_START, period_end=PERIOD_END)
    return parsed, round_tripped


def _normalize_fresh(parsed):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        entity = normalize_tally_data(parsed, session)
        session.commit()
        accounts = sorted(
            (a.name, a.normal_balance, a.group_name) for a in session.query(LedgerAccount).filter_by(entity_id=entity.id)
        )
        snapshots = sorted(
            (
                s.ledger_account.name,
                s.period_start,
                s.period_end,
                s.opening_balance,
                s.total_debits,
                s.total_credits,
                s.closing_balance,
            )
            for s in session.query(TrialBalanceSnapshot).filter_by(entity_id=entity.id)
        )
        return accounts, snapshots
    finally:
        session.close()
        engine.dispose()


def test_upload_path_equals_server_pull_for_same_bytes(monkeypatch):
    xml = FIXTURE.read_bytes()
    pulled, pulled_raw = _server_pull(monkeypatch, xml)
    uploaded, uploaded_raw = _upload_path(xml)

    assert pulled_raw == uploaded_raw == xml
    assert hashlib.sha256(pulled_raw).hexdigest() == hashlib.sha256(uploaded_raw).hexdigest()
    assert pulled == uploaded

    pulled_accounts, pulled_snapshots = _normalize_fresh(pulled)
    uploaded_accounts, uploaded_snapshots = _normalize_fresh(uploaded)
    assert pulled_accounts and pulled_snapshots
    assert pulled_accounts == uploaded_accounts
    assert pulled_snapshots == uploaded_snapshots
