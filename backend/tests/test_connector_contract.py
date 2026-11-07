"""AC-4: the connector HTTP upload persists exactly what the upload parser produces for the same bytes."""

import gzip
import hashlib
from datetime import date
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import LedgerAccount, TrialBalanceSnapshot
from app.ingestion.connector_upload import UploadMetadata, parse_and_validate_upload, read_gzip_bounded
from app.ingestion.tally_normalizer import normalize_tally_data
from conftest import TestingSessionLocal
from test_connector_upload import _entity_row, _setup, _upload

FIXTURE = Path(__file__).parent / "fixtures" / "tally_prime_collection_synthetic.xml"
COMPANY = "Synthetic Traders LLP"
PERIOD_START = date(2025, 4, 1)
PERIOD_END = date(2026, 3, 31)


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


def test_http_upload_persists_same_data_as_upload_parser():
    parsed, _ = _upload_path(FIXTURE.read_bytes())
    expected_accounts, expected_snapshots = _normalize_fresh(parsed)
    assert expected_accounts and expected_snapshots

    ctx = _setup()
    response = _upload(ctx["token"], entity_id=ctx["entity_id"])
    assert response.status_code == 200, response.text
    assert _entity_row(ctx["entity_id"]).tally_company_name == COMPANY

    with TestingSessionLocal() as db:
        accounts, snapshots = _read_entity(db, ctx["entity_id"])
    assert accounts == expected_accounts
    assert snapshots == expected_snapshots
