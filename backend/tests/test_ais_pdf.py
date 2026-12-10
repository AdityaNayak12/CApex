"""AIS PDF parser and upload API (AIS M1). Synthetic file; set AIS_REAL_PDF and AIS_REAL_PASSWORD to also run a real one."""

import os
import uuid
from datetime import date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from ais_fixtures import NEW_PAGES, PAGES, PAN, make_pdf
from app.ais.parsers.pdf_parser import parse_ais_pdf, parse_text
from app.ingestion.source_common import AdapterValidationError
from app.main import app
from conftest import sign_up

client = TestClient(app)
PASSWORD = PAN.lower() + "01042001"


def _by_code(rows):
    out = {}
    for row in rows:
        out.setdefault(row["info_code"], []).append(row)
    return out


def test_parses_every_layout_into_canonical_rows():
    result = parse_text(PAGES)
    meta = result["meta"]
    assert (meta["pan"], meta["name"], meta["fy"], meta["as_of"]) == (PAN, "ZENITH TEST BROKERS LIMITED", "2025-26", datetime(2026, 6, 23, 12, 22, 47))
    assert (meta["blocks"], meta["rows"]) == (6, 13)
    rows = _by_code(result["rows"])

    dividend = rows["TDS-194"]
    assert [r["status"] for r in dividend] == ["Active", "Inactive"]  # kept, flagged
    assert (dividend[0]["category"], dividend[0]["source_tan"], dividend[0]["source_name"], dividend[0]["quarter"], dividend[0]["txn_date"]) == ("DIVIDEND", "DELA12345B", "ALPHA BANK", "Q2", date(2025, 8, 14))
    assert dividend[0]["details"] == {"tds_deducted": Decimal("4"), "tds_deposited": Decimal("4")}
    assert dividend[0]["source_ref"] == {"page": 1, "block": 2, "line": 1}

    commission = rows["TDS-194H"]
    assert commission[1]["reported_value"] == Decimal("1234567")
    assert commission[0]["source_name"] == "BETA (OPC) FINCARE PRIVATE LIMITED"
    assert commission[0]["category"] == "RECEIPT_TDS" and commission[0]["modified_value"] is None

    sft = rows["SFT-015"][0]
    assert (sft["category"], sft["source_pan"], sft["txn_date"], sft["details"]["reporting_id"], sft["details"]["reported_on"]) == ("DIVIDEND_SFT", "AAACA1111A", None, "AB770", date(2026, 5, 22))
    # The interest table runs across a page break.
    assert [r["reported_value"] for r in rows["SFT-016(TD)"]] == [Decimal("500"), Decimal("400"), Decimal("300")]

    gst = rows["EXC-GSTR3B"]
    assert [(r["quarter"], r["details"]["return_period"]) for r in gst] == [("Q4", "MAR-2026"), ("Q1", "APR-2025")]
    purchase = rows["EXC-GSTR1(P)"][0]
    assert (purchase["category"], purchase["details"]["supplier_name"], purchase["details"]["supplier_gstin"]) == ("PURCHASE_GST", "DELTA (INDIA) LIMITED", "19AABCD3333D1Z3")

    refund, tax = rows["REFUND"][0], rows["TAX-PAYMENT"][0]
    assert (refund["category"], refund["reported_value"], refund["txn_date"], refund["details"]["refund_fy"]) == ("REFUND", Decimal("123456"), date(2026, 2, 16), "2024-25")
    assert (tax["category"], tax["reported_value"], tax["details"]["cin"]) == ("TAX_PAID", Decimal("60000"), "25061500099999TEST")


def test_rounding_is_tolerated_and_sft_processed_value_is_a_warning():
    meta = parse_text(PAGES)["meta"]
    # The GSTR-3B block totals 3,000 against rows of 2,999 (display rounding): no warning.
    assert meta["warnings"] == [{"block": 1, "code": "SFT-016(TD)", "page": 2, "header_amount": Decimal("1000"), "rows_total": Decimal("1200")}]


@pytest.mark.parametrize("old, new, message", [
    ("2 Q4(Jan-Mar) 30/03/2026 12,34,567 24,691 24,691 Active\n", "", "shows 2 entries"),  # a lost row
    ("1 Q4(Jan-Mar) 31/03/2026 1,00,000 2,000", "1 Q4(Jan-Mar) 31/03/2026 1,00,900 2,000", "totalling"),  # a wrong amount
    ("SR.NO. REPORTED ON DIVIDEND AMOUNT STATUS", "SR.NO. REPORTED ON DIVIDEND AMOUNT FEEDBACK STATUS", "not recognised"),  # a new layout
])
def test_anything_unexpected_rejects_the_whole_file(old, new, message):
    pages = [page.replace(old, new) for page in PAGES]
    assert pages != PAGES
    with pytest.raises(AdapterValidationError, match=message):
        parse_text(pages)


def test_unknown_code_is_kept_as_unmapped():
    pages = [PAGES[0].replace("TDS-194 Dividend received (Section 194)", "TDS-194Z Something new (Section 194Z)"), *PAGES[1:]]
    row = _by_code(parse_text(pages)["rows"])["TDS-194Z"][0]
    assert (row["category"], row["info_description"], row["source_name"]) == ("UNMAPPED", "Something new (Section 194Z)", "ALPHA BANK")


def test_pdf_password_is_required_and_checked():
    content = make_pdf(PAGES, password=PASSWORD)
    assert parse_ais_pdf(content, PASSWORD)["meta"]["rows"] == 13
    with pytest.raises(AdapterValidationError, match="password-protected"):
        parse_ais_pdf(content, None)
    with pytest.raises(AdapterValidationError, match="did not open"):
        parse_ais_pdf(content, "wrong")
    with pytest.raises(AdapterValidationError, match="not a readable PDF"):
        parse_ais_pdf(b"not a pdf", None)


def _engagement(pan=PAN, period=("2025-04-01", "2026-03-31")):
    response = sign_up(client, {"organization_name": f"Firm {uuid.uuid4().hex}", "email": f"{uuid.uuid4().hex}@example.com", "password": "Password123!"})
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    entity = client.post("/entities", headers=headers, json={"name": "AIS Client", "materiality_threshold": "1000.00", **({"pan": pan} if pan else {})}).json()
    engagement = client.post("/engagements", headers=headers, json={"entity_id": entity["id"], "name": "FY26", "period_start": period[0], "period_end": period[1]}).json()
    return headers, engagement["id"]


def _upload(headers, engagement_id, content, password=PASSWORD, name="ais.pdf"):
    return client.post(f"/engagements/{engagement_id}/ais/sources", headers=headers, files={"file": (name, content, "application/pdf")}, data={"password": password} if password else {})


def test_upload_stores_a_version_and_masks_the_pan():
    headers, engagement_id = _engagement()
    content = make_pdf(PAGES, password=PASSWORD)
    response = _upload(headers, engagement_id, content)
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["fy"], body["row_count"], body["parser_version"], body["meta"]["pan"]) == ("2025-26", 13, "ais-pdf-1", "AAACZ****Z")
    assert body["summary"]["DIVIDEND"] == {"rows": 1, "amount": "40.00", "codes": {"TDS-194": {"rows": 1, "amount": "40.00"}}}
    assert PASSWORD not in response.text
    # Same file again is the same version; a re-generated file would be a new one.
    again = _upload(headers, engagement_id, content)
    assert again.status_code == 200 and again.json()["id"] == body["id"]
    assert [s["id"] for s in client.get(f"/engagements/{engagement_id}/ais/sources", headers=headers).json()] == [body["id"]]


@pytest.mark.parametrize("pan, period, password, name, message", [
    ("AAACB9999B", ("2025-04-01", "2026-03-31"), PASSWORD, "ais.pdf", "not the client's PAN AAACB****B"),
    (None, ("2025-04-01", "2026-03-31"), PASSWORD, "ais.pdf", "Set the client's PAN"),
    (PAN, ("2026-04-01", "2027-03-31"), PASSWORD, "ais.pdf", "the engagement covers FY 2026-27"),
    (PAN, ("2025-04-01", "2026-03-31"), None, "ais.pdf", "password-protected"),
    (PAN, ("2025-04-01", "2026-03-31"), PASSWORD, "ais.json", "encrypted for the department's offline utility"),
])
def test_upload_rejects_wrong_client_year_password_or_format(pan, period, password, name, message):
    headers, engagement_id = _engagement(pan, period)
    response = _upload(headers, engagement_id, make_pdf(PAGES, password=PASSWORD), password=password, name=name)
    assert response.status_code == 422 and message in response.json()["detail"], response.text


def test_ais_sources_migration_upgrade_and_downgrade(tmp_path):
    from sqlalchemy import create_engine, inspect
    from test_connector_tokens import _alembic

    db_path = tmp_path / "m.db"
    assert _alembic(db_path, "upgrade", "head").returncode == 0
    assert "ais_sources" in inspect(create_engine(f"sqlite:///{db_path}")).get_table_names()
    assert _alembic(db_path, "downgrade", "20261206_entity_pan").returncode == 0
    assert "ais_sources" not in inspect(create_engine(f"sqlite:///{db_path}")).get_table_names()


def test_parses_the_wrapped_layout_of_later_downloads():
    result = parse_text(NEW_PAGES)
    meta = result["meta"]
    assert (meta["pan"], meta["name"], meta["fy"], meta["as_of"]) == (PAN, "ZENITH TEST BROKERS PRIVATE LIMITED", "2025-26", datetime(2026, 12, 8, 22, 59, 2))
    assert (meta["blocks"], meta["rows"], meta["warnings"]) == (2, 6, [])
    rows = _by_code(result["rows"])
    commission = rows["TDS-194H"]  # wrapped block header; the table runs across the page break
    assert (len(commission), commission[0]["source_name"], commission[0]["source_tan"]) == (3, "EPSILON HOMES PRIVATE LIMITED", "DELE12345E")
    assert [r["source_ref"]["page"] for r in commission] == [1, 1, 2]
    purchases = rows["EXC-GSTR1(P)"]  # rows wrapped over three lines
    assert [(r["details"]["supplier_name"], r["details"]["supplier_gstin"], r["reported_value"]) for r in purchases] == [
        ("DELTA INDIA ONLINE SERVICES PRIVATE LIMITED", "06AABCD3333D1ZZ", Decimal("200")),
        ("DELTA INDIA ONLINE SERVICES PRIVATE LIMITED", "06AABCD3333D1ZZ", Decimal("300")),
    ]
    tax = rows["TAX-PAYMENT"][0]  # header over 12 lines, row over 5
    assert (tax["reported_value"], tax["details"]["heads"], tax["details"]["cin"]) == (Decimal("35910"), "Corporation Tax Payment Self Assessment", "25120600099999TEST")


@pytest.mark.skipif(not os.environ.get("AIS_REAL_PDF"), reason="set AIS_REAL_PDF and AIS_REAL_PASSWORD to parse a real AIS")
def test_real_ais_pdf_round_trips():
    with open(os.environ["AIS_REAL_PDF"], "rb") as handle:
        result = parse_ais_pdf(handle.read(), os.environ.get("AIS_REAL_PASSWORD"))
    assert result["meta"]["rows"] > 0 and result["meta"]["blocks"] > 0
    assert all(row["category"] != "UNMAPPED" for row in result["rows"]), "add the new information codes to ais_codes_v1.json"
