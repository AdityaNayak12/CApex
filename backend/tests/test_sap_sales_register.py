"""A SAP GST sales register as the books of a GSTR-1. All data is synthetic."""
import io

import gst_fixtures as fx
import pytest
from conftest import TestingSessionLocal
from openpyxl import Workbook
from sqlalchemy import select

from app.audit.reconciliations import Reconciliation, parse_reconciliation_file, return_summaries
from test_reconciliation_api import _entity_and_engagement, _register, client

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
OWN = fx.COMPANY["gstin"]
OTHER = fx.gstin("07", OWN[2:12])
C1 = fx.SUPPLIERS["S1"][2]
# "Doc Type" / "DOCTYPE" and "BCOUNTRYNAME" / "B_COUNTRY_NAME" differ only in spacing: the export has all four. "Type" is blank in it.
HEADINGS = ("Doc Num", "Doc Type", "GSTIN_SUPPLIER", "GSTIN_RECEIVER", "LEGALNAME", "Type", "BCOUNTRYNAME", "B_COUNTRY_NAME", "Reference/ODN No.", "DOCUMENTDATE", "INVOICECATEGORY", "DOCTYPE",
            "DRCRNOTETYPE", "ISREVERSECHORPREGST", "HSNCODE", "Taxable Va", "IGST Amoun", "CGST Amoun", "SGST Amoun", "UGST Amoun", "Cess Amoun")


def _line(number, customer, taxable, taxes=(0, 0, 0), *, own=OWN, category="SAL-I", code="R", note="", country="IN", hsn="17011490", reverse=""):
    return (f"70{number}", "RV", own, customer, "Customer", None, country, "Name", number, "15.01.2026", category, code, note, reverse, hsn, *(f"{value:,.2f}" for value in (taxable, *taxes, 0, 0)))


def _sheet(lines, headings=HEADINGS):
    workbook = Workbook()
    for row in (headings, *lines):
        workbook.active.append(row)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def _import(books, kind="gstr1_sales"):
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    return client.post(f"/engagements/{engagement_id}/reconciliations/import", headers=headers, data={"kind": kind},
                       files=[("files", ("gstr1.pdf", fx.gstr1_pdf(), "application/pdf")), ("book_file", ("SAP sales.xlsx", books, XLSX))])


def test_sap_sales_are_placed_in_the_gstr1_sections():
    rows, _, _, metadata, _ = parse_reconciliation_file("sap.xlsx", _sheet([
        _line("A1", C1, 1000, (50, 0, 0)),
        _line("A1", C1, 500, (0, 45, 45)),
        _line("A1", C1, 70),  # an untaxed item on a taxed invoice belongs to table 8
        _line("A2", "", 200, (0, 18, 18)),
        _line("A3", "", 3000, country="NP", code="EUB"),
        _line("A4", "", 400, category="SAL-BOS", code="", hsn="22084092"),
        _line("A5", C1, 100, (18, 0, 0), category="SAL-CDN", code="B2B", note="C"),
        _line("A6", C1, 10, (1, 0, 0), category="SAL-CDN", code="B2B", note="D"),
        _line("A7", "", 20, (0, 1, 1), category="SAL-CDN", code="", note="C"),
        _line("A8", C1, 900, reverse="Y"),
        _line("", C1, 5, (1, 0, 0)),
        _line("A9", C1, 800, code="SEWP"),
        _line("A10", OWN, 60, hsn="22084092"),
    ]))
    assert [(row["invoice_number"], row["type"], row["taxable_amount"], row["tax_amount"], row["document_type"]) for row in rows] == [
        ("A1", "B2B", "1500.00", "140.00", "Invoice"), ("A1", "NIL", "70.00", "0.00", "Invoice"), ("A2", "B2CS", "200.00", "36.00", "Invoice"),
        ("A3", "EXP", "3000.00", "0.00", "Invoice"), ("A4", "NIL", "400.00", "0.00", "Invoice"), ("A5", "CDNR", "100.00", "18.00", "Credit Note"),
        ("A6", "CDNR", "10.00", "1.00", "Debit Note"), ("A7", "B2CS", "-20.00", "-2.00", "Credit Note"), ("A8", "B2B", "900.00", "0.00", "Invoice"),
        ("A9", "NIL", "800.00", "0.00", "Invoice"), ("A10", "NIL", "60.00", "0.00", "Invoice")]
    assert [(row["nil_rated"], row["non_gst"]) for row in rows if row["type"] == "NIL"] == [("70.00", "0"), ("0", "400.00"), ("800.00", "0"), ("0", "60.00")]
    assert len({row["row_id"] for row in rows}) == len(rows)
    assert [row["sheet_rows"] for row in rows[:3]] == [[2, 3], [4], [5]]
    unnumbered, unknown, untaxed, own = metadata["notes"]
    assert unnumbered == "1 row(s) without an invoice number were not read (first: row 12)."
    assert "SEWP (1 rows)" in unknown and "by HSN" in untaxed and own.startswith(f"1 document(s) of 60.00 are billed to the company's own PAN in the same state ({OWN})")


def test_sap_sales_register_is_totalled_beside_the_gstr1_pdf():
    filed = fx.figures()["gstr1"]
    b2b, b2c = ([filed[table][head] for head in ("igst", "cgst", "sgst")] for table in ("4A", "7"))
    response = _import(_sheet([_line("A1", C1, filed["4A"]["value"], b2b), _line("A2", "", filed["7"]["value"] - 5, b2c), _line("A3", C1, 9999, (500, 0, 0), own=OTHER)]))
    assert response.status_code == 201, response.text
    book = next(source for source in response.json()["sources"] if source["source_role"] == "book")
    assert book["row_count"] == 2
    assert book["evidence_reference"]["notes"] == [f"1 documents booked under other GSTINs were left out, because this GSTR-1 is for {OWN}: {OTHER}."]
    with TestingSessionLocal() as db:
        summary, = return_summaries(db.scalar(select(Reconciliation).where(Reconciliation.id == response.json()["id"])))
    tables = {row["code"]: row for row in summary["rows"]}
    assert tables["4A"]["differs"] == [] and tables["4A"]["books"]["value"] == tables["4A"]["values"]["value"]
    assert tables["5 + 7"]["differs"] == ["value"]


@pytest.mark.parametrize("own, kind, message", [
    (OTHER, "gstr1_sales", f"has no documents for GSTIN {OWN}, the one in the GSTR-1"),
    (OWN, "gstr3b_books", "is a SAP sales register. Use it as the books of a GSTR-1 reconciliation"),
])
def test_sap_sales_register_that_cannot_be_the_books_is_refused(own, kind, message):
    response = _import(_sheet([_line("A1", C1, 100, (5, 0, 0), own=own)]), kind)
    assert response.status_code == 422 and message in response.text


@pytest.mark.parametrize("respell", [
    lambda name: name.replace("_", " "),
    lambda name: {"Taxable Va": "Taxable Value"}.get(name, name + "t" if name.endswith("Amoun") else name),  # not cut to ten letters
])
def test_the_register_is_read_however_sap_spells_its_headings(respell):
    lines = [_line("A1", C1, 1000, (50, 0, 0)), _line("A3", "", 3000, country="NP", code="EUB"), _line("A4", "", 400, hsn="22084092")]
    assert parse_reconciliation_file("sap.xlsx", _sheet(lines, [respell(name) for name in HEADINGS]))[0] == parse_reconciliation_file("sap.xlsx", _sheet(lines))[0]


def test_a_sales_register_without_a_needed_column_names_it():
    headings = [{"HSNCODE": "Tariff", "INVOICECATEGORY": "Kind"}.get(name, name) for name in HEADINGS]
    with pytest.raises(ValueError, match="looks like a SAP sales register, but has no column INVOICECATEGORY, HSNCODE"):
        parse_reconciliation_file("sap.xlsx", _sheet([_line("A1", C1, 1000, (50, 0, 0))], headings))


def test_a_sales_register_says_what_is_lost_without_its_optional_columns():
    headings = [{"ISREVERSECHORPREGST": "Other"}.get(name, name) for name in HEADINGS]
    rows, _, _, metadata, _ = parse_reconciliation_file("sap.xlsx", _sheet([_line("A1", C1, 1000, (50, 0, 0)), _line("A2", C1, 900, reverse="Y")], headings))
    assert [row["type"] for row in rows] == ["B2B", "NIL"]
    assert metadata["notes"][0] == "Columns missing from this register, and what follows from it: ISREVERSECHORPREGST (every sale is read as not under reverse charge, so one without tax is counted as nil rated, not in table 4B)."
    assert not any("Columns missing" in note for note in parse_reconciliation_file("sap.xlsx", _sheet([_line("A1", C1, 1000, (50, 0, 0))]))[3]["notes"])
