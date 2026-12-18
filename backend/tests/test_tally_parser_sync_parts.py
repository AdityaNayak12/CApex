"""Parser support for connector 0.3 sync parts: voucher-only parts, company identity, skipped flagged vouchers."""

from datetime import date
from pathlib import Path

import pytest

from app.ingestion.tally_parser import TallyConnectorError, parse_tally_xml

FIXTURE = Path(__file__).parent / "fixtures" / "tally_prime_collection_synthetic.xml"
KW = dict(fallback_entity_name="Synthetic Traders LLP", fallback_period_start=date(2025, 4, 1),
          fallback_period_end=date(2026, 3, 31), require_status=True, balance_sign="tally")


def _xml() -> bytes:
    return FIXTURE.read_bytes()


def _voucher_only() -> bytes:
    xml = _xml()
    return xml[:xml.index(b"<GROUP NAME")] + xml[xml.index(b"<VOUCHER REMOTEID"):]


def test_voucher_only_part_parses_without_ledgers_when_allowed():
    with pytest.raises(TallyConnectorError, match="no ledgers"):
        parse_tally_xml(_voucher_only(), **KW)
    parsed = parse_tally_xml(_voucher_only(), require_ledgers=False, **KW)
    assert (parsed["ledgers"], parsed["groups"], len(parsed["vouchers"])) == ([], [], 7)


def test_company_guid_is_read_only_when_present():
    assert "guid" not in parse_tally_xml(_xml(), **KW)["entity"]
    xml = _xml().replace(b"<GROUP NAME", b'<COMPANY NAME="Synthetic Traders LLP"><GUID>g-1</GUID></COMPANY>'
                                         b"<GROUP NAME", 1)
    assert parse_tally_xml(xml, **KW)["entity"]["guid"] == "g-1"


@pytest.mark.parametrize("flag", [b"ISCANCELLED", b"ISOPTIONAL"])
def test_cancelled_and_optional_vouchers_are_skipped_and_counted(flag):
    xml = _xml()
    first = xml.index(b"<VOUCHER REMOTEID")
    head = xml.index(b">", first) + 1
    xml = xml[:head] + b"<" + flag + b">Yes</" + flag + b">" + xml[head:]
    parsed = parse_tally_xml(xml, **KW)
    assert len(parsed["vouchers"]) == 6 and parsed["vouchers_cancelled_or_optional"] == 1
    assert "vouchers_cancelled_or_optional" not in parse_tally_xml(_xml(), **KW)
