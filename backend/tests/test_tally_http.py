from datetime import date

import pytest

from app.ingestion.tally_http import TallyConnectorError, build_ledger_request, validate_parsed_tally
from app.ingestion.tally_parser import parse_tally_xml

RESPONSE = b"""<ENVELOPE><HEADER><STATUS>1</STATUS></HEADER><BODY><DATA>
<COMPANY><RENAME>Example Company</RENAME><BOOKSFROM>20250401</BOOKSFROM><BOOKSTO>20260331</BOOKSTO></COMPANY>
<COLLECTION>
<LEDGER NAME="Cash" GUID="LEDGER-CASH"><PARENT>Cash-in-hand</PARENT><OPENINGBALANCE>-100.00</OPENINGBALANCE><CLOSINGBALANCE>-150.00</CLOSINGBALANCE></LEDGER>
<LEDGER NAME="Capital" GUID="LEDGER-CAPITAL"><PARENT>Capital Account</PARENT><OPENINGBALANCE>100.00 Cr</OPENINGBALANCE><CLOSINGBALANCE>150.00 Cr</CLOSINGBALANCE></LEDGER>
</COLLECTION>
<VOUCHER VCHTYPE="Receipt" GUID="VOUCHER-1"><DATE>20250401</DATE><VOUCHERNUMBER>RCPT-1</VOUCHERNUMBER>
<ALLLEDGERENTRIES.LIST><LEDGERNAME>Cash</LEDGERNAME><ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE><AMOUNT>-50.00</AMOUNT></ALLLEDGERENTRIES.LIST>
<ALLLEDGERENTRIES.LIST><LEDGERNAME>Capital</LEDGERNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE><AMOUNT>50.00</AMOUNT></ALLLEDGERENTRIES.LIST>
</VOUCHER>
</DATA></BODY></ENVELOPE>"""


def _parse(content: bytes) -> tuple[dict, bytes]:
    """Same parse and checks the connector upload runs (connector_upload.parse_and_validate_upload)."""
    kwargs = dict(company_name="Example Company", period_start=date(2025, 4, 1), period_end=date(2026, 3, 31))
    parsed = parse_tally_xml(
        content,
        fallback_entity_name=kwargs["company_name"],
        fallback_period_start=kwargs["period_start"],
        fallback_period_end=kwargs["period_end"],
        require_status=True,
        balance_sign="tally",
    )
    validate_parsed_tally(parsed, **kwargs)
    return parsed, content



def test_tally_http_connector_maps_ledger_balances():
    parsed, raw = _parse(RESPONSE)

    assert raw == RESPONSE
    assert parsed["entity"]["name"] == "Example Company"
    assert parsed["ledgers"][0]["closing_balance"] == 150
    assert parsed["ledgers"][1]["closing_balance"] == -150
    assert parsed["ledgers"][0]["external_id"] == "LEDGER-CASH"
    assert parsed["vouchers"][0]["source_voucher_id"] == "VOUCHER-1"
    assert len(parsed["vouchers"][0]["entries"]) == 2


def test_tally_http_connector_rejects_account_export_without_vouchers():
    content = b"""<ENVELOPE><HEADER><STATUS>1</STATUS></HEADER><BODY><DATA>
    <COMPANY><RENAME>Example Company</RENAME><BOOKSFROM>20250401</BOOKSFROM><BOOKSTO>20260331</BOOKSTO></COMPANY>
    <LEDGER NAME="Cash"><PARENT>Cash-in-hand</PARENT><OPENINGBALANCE>0</OPENINGBALANCE><CLOSINGBALANCE>0</CLOSINGBALANCE></LEDGER>
    </DATA></BODY></ENVELOPE>"""

    with pytest.raises(TallyConnectorError, match="no vouchers"):
        _parse(content)


def test_tally_http_connector_fails_loudly_on_empty_response():
    with pytest.raises(TallyConnectorError, match="returned no ledgers"):
        _parse(b"<ENVELOPE><HEADER><STATUS>1</STATUS></HEADER></ENVELOPE>")


def test_tally_connector_request_selects_company_and_period():
    request = build_ledger_request("A & B", date(2025, 4, 1), date(2026, 3, 31)).decode()
    assert "<SVCURRENTCOMPANY>A &amp; B</SVCURRENTCOMPANY>" in request
    assert "1-Apr-2025" in request
    assert "31-Mar-2026" in request
    assert "<ID>LedgerScrutinyCollection</ID>" in request
    assert "<COLLECTION>LedgerScrutinyLedgers, LedgerScrutinyGroups, LedgerScrutinyVouchers</COLLECTION>" in request
    assert "<FETCH>Name, GUID, MasterID, Parent, OpeningBalance, ClosingBalance, IncomeTaxNumber, IsTDSApplicable, TDSApplicable, TDSRateName, TDSDeducteeType, TaxType, TDSDeducteeIsSpecialRate, TDSDeducteeSpecialRate, PartyGSTIN, LedGSTRegDetails.GSTIN, LedGSTRegDetails.ApplicableFrom</FETCH>" in request
    assert "<FETCH>Name, GUID, MasterID, Parent, ReservedName, IsRevenue, IsDeemedPositive, AffectsGrossProfit</FETCH>" in request
    assert "<FETCH>GUID, VCHKEY, MasterID, VoucherNumber, Date, VoucherTypeName, Narration, Reference, ReferenceDate, PartyGSTIN, AllLedgerEntries.LedgerName, AllLedgerEntries.Amount, AllLedgerEntries.IsDeemedPositive</FETCH>" in request
    assert "<NATIVEMETHOD>AllLedgerEntries</NATIVEMETHOD>" not in request


@pytest.mark.parametrize(
    ("content", "match"),
    [
        (b"<not-xml", "invalid XML"),
        (b"<ENVELOPE><HEADER><STATUS>0</STATUS><LINEERROR>opaque-secret-123</LINEERROR></HEADER></ENVELOPE>", "rejected the export request"),
        (b"<ENVELOPE><HEADER><STATUS>1</STATUS></HEADER><LEDGER NAME=\"Cash\"><PARENT>Cash-in-hand</PARENT><OPENINGBALANCE>1</OPENINGBALANCE></LEDGER><VOUCHER VCHTYPE=\"Receipt\"><DATE>20250401</DATE><VOUCHERNUMBER>1</VOUCHERNUMBER><ALLLEDGERENTRIES.LIST><LEDGERNAME>Cash</LEDGERNAME><ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE><AMOUNT>-1</AMOUNT></ALLLEDGERENTRIES.LIST><ALLLEDGERENTRIES.LIST><LEDGERNAME>Cash</LEDGERNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE><AMOUNT>1</AMOUNT></ALLLEDGERENTRIES.LIST></VOUCHER></ENVELOPE>", "closing balance"),
        (b"<ENVELOPE><HEADER><STATUS>1</STATUS></HEADER></ENVELOPE>", "no ledgers"),
    ],
)
def test_tally_connector_normalizes_connector_failures(content, match):
    with pytest.raises(TallyConnectorError, match=match):
        _parse(content)


def test_tally_connector_does_not_expose_opaque_malformed_amount():
    content = RESPONSE.replace(b"-50.00", b"opaque-secret-456", 1)

    with pytest.raises(TallyConnectorError) as exc_info:
        _parse(content)
    assert "opaque-secret-456" not in str(exc_info.value)


def test_tally_connector_rejects_response_without_status():
    with pytest.raises(TallyConnectorError, match="omitted status"):
        _parse(RESPONSE.replace(b"<STATUS>1</STATUS>", b""))
