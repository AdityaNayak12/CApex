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
from app.ingestion.connector_upload import UploadMetadata, parse_and_validate_upload, read_gzip_bounded
from app.ingestion.tally_http import fetch_trial_balance
from app.ingestion.tally_normalizer import normalize_tally_data
from conftest import TestingSessionLocal
from test_connector_upload import _entity_row, _setup, _upload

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


def _metadata(xml: bytes) -> UploadMetadata:
    return UploadMetadata(
        company_guid="guid-contract",
        company_name=COMPANY,
        report_type="ledger_vouchers",
        period_start=PERIOD_START,
        period_end=PERIOD_END,
        connector_version="0.1.0",
        idempotency_key=hashlib.sha256(xml).hexdigest(),
    )


def _upload_path(xml: bytes):
    """Run the exact production parse+validate used by process_upload, after a gzip round trip."""
    round_tripped = read_gzip_bounded(gzip.compress(xml), 32 * 1024 * 1024)
    return parse_and_validate_upload(round_tripped, _metadata(round_tripped)), round_tripped


def _normalize_fresh(parsed):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        entity = normalize_tally_data(parsed, session)
        session.commit()
        return _read_entity(session, entity.id)
    finally:
        session.close()
        engine.dispose()


def _read_entity(session, entity_id):
    accounts = sorted(
        (a.name, a.normal_balance, a.group_name) for a in session.query(LedgerAccount).filter_by(entity_id=entity_id)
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
        for s in session.query(TrialBalanceSnapshot).filter_by(entity_id=entity_id)
    )
    return accounts, snapshots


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


def test_http_upload_persists_same_data_as_server_pull(monkeypatch):
    xml = FIXTURE.read_bytes()
    pulled, _ = _server_pull(monkeypatch, xml)
    expected_accounts, expected_snapshots = _normalize_fresh(pulled)
    assert expected_accounts and expected_snapshots

    ctx = _setup()
    response = _upload(ctx["token"], entity_id=ctx["entity_id"])
    assert response.status_code == 200, response.text
    assert _entity_row(ctx["entity_id"]).tally_company_name == COMPANY

    with TestingSessionLocal() as db:
        accounts, snapshots = _read_entity(db, ctx["entity_id"])
    assert accounts == expected_accounts
    assert snapshots == expected_snapshots
