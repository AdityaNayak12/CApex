from datetime import date

import pytest

from app.ingestion.tally_http import TallyConnectorError, validate_parsed_tally

START = date(2025, 4, 1)
END = date(2026, 3, 31)


def _parsed(**overrides):
    parsed = {
        "entity": {"name": "Acme Ltd", "financial_year_start": START, "financial_year_end": END},
        "ledgers": [{"name": "Cash", "closing_balance": 100}],
        "vouchers": [{"voucher_number": "1"}],
    }
    parsed.update(overrides)
    return parsed


def _validate(parsed):
    validate_parsed_tally(parsed, company_name="Acme Ltd", period_start=START, period_end=END)


def test_valid_parsed_passes():
    assert _validate(_parsed()) is None


def test_company_name_mismatch():
    parsed = _parsed()
    parsed["entity"]["name"] = "Other Ltd"
    with pytest.raises(TallyConnectorError, match="company does not match the requested company"):
        _validate(parsed)


def test_period_mismatch():
    parsed = _parsed()
    parsed["entity"]["financial_year_end"] = date(2026, 4, 30)
    with pytest.raises(TallyConnectorError, match="period does not match the requested period"):
        _validate(parsed)


def test_missing_closing_balance():
    with pytest.raises(TallyConnectorError, match="omitted a required closing balance"):
        _validate(_parsed(ledgers=[{"name": "Cash", "closing_balance": None}]))


def test_no_vouchers():
    with pytest.raises(TallyConnectorError, match="returned no vouchers"):
        _validate(_parsed(vouchers=[]))
