"""A SAP GST purchase register as the books of a GSTR-2B. All data is synthetic."""
import io
import json

import gst_fixtures as fx
import pytest
from conftest import TestingSessionLocal
from openpyxl import Workbook
from sqlalchemy import select

from app.audit.reconciliations import ReconciliationSource, parse_reconciliation_file
from app.ingestion.sap_gst import ROUNDING_NOTE
from test_gst_returns import PORTAL_NAME, _2b_without_summaries
from test_reconciliation_api import _entity_and_engagement, _register, client

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
OWN = fx.COMPANY["gstin"]
OTHER = fx.gstin("07", OWN[2:12])
S1 = fx.SUPPLIERS["S1"][2]
HEADINGS = ("DOC_YEAR", "Doc Num", "DOCUMENT_T", "GSTIN_SUPPLIER", "GSTIN_RECEIVER", "LEGALNAME", "POSTING_DA", "GL_ACCOUNT", "Reference", "DOCUMENTDA", "DOCUMENTVA", "PLACEOFSUP", "PLACEOFSUP",
            "INVOICECAT", "DRCRNOTETY", "ISREVERSEC", "TAXABLEVAL", "IGSTAMOUNT", "CGSTAMOUNT", "SGSTAMOUNT", "UGSTAMOUNT", "CESSAMOUNT", "CO_CODE", "ITCELIGIBI")


def _line(document, number, supplier, taxable, taxes=(0, 0, 0), receiver=OWN, reverse="NO", note="", ledger="4085000"):
    amounts = [f"{value:,.2f}" for value in (taxable, *taxes, 0, 0)]
    return ("2026", document, "RE", supplier, receiver, "Supplier", "31.01.2026", ledger, number, "05.01.2026", "999,999.00", "09", "Uttar Pradesh",
            "PUR-CDN" if note else "PUR-I", note, reverse, *amounts, "1000", "INPUT")


def _sheet(lines, headings=HEADINGS):
    workbook = Workbook()
    for row in ((), headings, *lines):  # SAP leaves the first row blank
        workbook.active.append(row)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def _register_xlsx(receiver=OWN, extra=()):
    """The synthetic purchases as SAP exports them: two item rows per document."""
    lines = []
    for index, row in enumerate(r for r in fx.purchase_rows() if not r.get("only_2b")):
        taxes = [row["book_taxes"][head] for head in ("igst", "cgst", "sgst")]
        note = "C" if row.get("credit_note") else ""
        lines.append(_line(f"51{index:08d}", row["number"], row["gstin"], row["book_taxable"] - 100, taxes, receiver, note=note))
        lines.append(_line(f"51{index:08d}", row["number"], row["gstin"], 100, receiver=receiver, note=note, ledger="4086001"))
    return _sheet([*lines, *extra])


def _import(source, books, kind="gst_2b_purchases"):
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    return client.post(f"/engagements/{engagement_id}/reconciliations/import", headers=headers, data={"kind": kind},
                       files=[("files", (PORTAL_NAME, source, XLSX)), ("book_file", ("SAP register.xlsx", books, XLSX))])


def test_sap_items_become_one_row_per_document():
    rows, _, _, metadata, _ = parse_reconciliation_file("sap.xlsx", _sheet([
        _line("1", "7", S1, 1000, (180, 0, 0)),
        _line("1", "7", S1, 500, (90, 0, 0), ledger="4086001"),
        _line("2", "8", S1, 2000, (100, 0, 0), reverse="YES"),
        _line("3", "9", S1, 300, (54, 0, 0), note="D"),
        _line("", "", "", 3800),
    ]))
    assert [(row["voucher_number"], row["invoice_value"], row["tax_amount"], row["document_type"]) for row in rows] == [
        ("1", "1770.00", "270.00", "Invoice"), ("2", "2000.00", "100.00", "Invoice"), ("3", "354.00", "54.00", "Debit Note")]
    assert [row["sheet_rows"] for row in rows] == [[3, 4], [5], [6]]
    assert rows[0]["taxable_ledger"] == "4085000, 4086001" and rows[0]["invoice_date"] == "2026-01-05"
    assert metadata["notes"] == ["1 row(s) without a document number were not read (first: row 7).", ROUNDING_NOTE]
    # Half a rupee for each figure SAP rounded: two items, one tax head each.
    assert rows[0]["rounding"] == {"taxable_amount": "1", "tax_amount": "1"} and rows[1]["rounding"] == {"taxable_amount": "0.5", "tax_amount": "0.5"}
    paise, *_ = parse_reconciliation_file("sap.xlsx", _sheet([_line("1", "7", S1, 1000.5, (180, 0, 0)), _line("2", "8", S1, 2000, (100, 0, 0))]))
    assert not any("rounding" in row for row in paise)  # a register that holds paise is not rounded


@pytest.mark.parametrize("renamed", [("TAXABLEVAL",), ("DOCUMENTDA",), ("Doc Num", "Reference", "SGSTAMOUNT")])
def test_a_purchase_register_without_a_needed_column_names_it(renamed):
    headings = ["Other" if name in renamed else name for name in HEADINGS]
    with pytest.raises(ValueError, match=f"looks like a SAP purchase register, but has no column {', '.join(renamed)}\\."):
        parse_reconciliation_file("sap.xlsx", _sheet([_line("1", "7", S1, 1000, (180, 0, 0))], headings))


def test_a_purchase_register_says_what_is_lost_without_its_optional_columns():
    gone = ("LEGALNAME", "ISREVERSEC", "DRCRNOTETY")
    headings = ["Other" if name in gone else name for name in HEADINGS]
    rows, _, _, metadata, _ = parse_reconciliation_file("sap.xlsx", _sheet([_line("1", "7", S1, 1000.5, (180, 0, 0), reverse="YES")], headings))
    assert rows[0]["reverse_charge"] == "" and rows[0]["invoice_value"] == "1180.50"
    note, = metadata["notes"]  # no count of blank names: the column is missing altogether
    assert note.startswith("Columns missing from this register, and what follows from it: LEGALNAME (supplier names are blank")
    assert "; DRCRNOTETY (a credit note cannot be told from a debit note); ISREVERSEC (every purchase is read as not under reverse charge" in note
    assert "POSTING_DA" not in note


def test_a_purchase_register_counts_the_documents_without_a_supplier():
    nameless = list(_line("3", "9", "", 300.5))
    nameless[HEADINGS.index("LEGALNAME")] = None
    metadata = parse_reconciliation_file("sap.xlsx", _sheet([_line("1", "7", S1, 1000), _line("2", "8", "", 500), nameless]))[3]
    assert metadata["notes"] == ["Of the 3 documents in the whole file, without supplier GSTIN: 2, without supplier name: 1. These are matched only by the details they do have."]


def test_an_ordinary_file_with_some_of_the_headings_is_not_taken_for_a_sap_register():
    workbook = Workbook()
    for row in (("invoice_number", "gstin", "Doc Num", "Reference", "GSTIN Supplier", "GSTIN Receiver", "IGST Amount", "CGST Amount", "SGST Amount"), ("7", S1, "1", "7", S1, OWN, 180, 0, 0)):
        workbook.active.append(row)
    output = io.BytesIO()
    workbook.save(output)
    rows, _, _, metadata, _ = parse_reconciliation_file("books.xlsx", output.getvalue())
    assert rows[0]["invoice_number"] == "7" and "source_family" not in metadata


def test_sap_register_against_the_2b_reports_the_planted_differences():
    response = _import(_2b_without_summaries(), _register_xlsx(extra=[_line("5200000001", "DEL-1", fx.SUPPLIERS["S5"][2], 700, receiver=OTHER)]))
    assert response.status_code == 201, response.text
    body = response.json()
    assert len(body["matches"]) == 9
    assert {item["code"] for item in body["exceptions"]} == set().union(*fx.PLANTED.values())
    book = next(source for source in body["sources"] if source["source_role"] == "book")
    assert book["row_count"] == len(book["rows"]) == 11
    assert book["evidence_reference"]["notes"] == [f"1 documents booked under other GSTINs were left out, because this GSTR-2B is for {OWN}: {OTHER}."]


@pytest.mark.parametrize("receiver, kind, message", [
    (OTHER, "gst_2b_purchases", f"has no documents for GSTIN {OWN}"),
    (OWN, "gstr1_sales", "is a SAP purchase register"),
])
def test_sap_register_that_cannot_be_the_books_is_refused(receiver, kind, message):
    response = _import(fx.gstr2b_xlsx(), _register_xlsx(receiver), kind)
    assert response.status_code == 422 and message in response.text


def test_sap_register_added_later_keeps_only_the_2b_gstin():
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    rows = json.loads(json.dumps(parse_reconciliation_file("2b.xlsx", fx.gstr2b_xlsx())[0], default=str))
    created = client.post(f"/engagements/{engagement_id}/reconciliations", headers=headers, json={"kind": "gst_2b_purchases", "source_rows": rows, "book_rows": []})
    assert created.status_code == 201, created.text
    with TestingSessionLocal() as db:  # as an uploaded 2B stores it
        db.scalar(select(ReconciliationSource).where(ReconciliationSource.reconciliation_id == created.json()["id"])).evidence_reference = {"gstin": OWN}
        db.commit()
    url = f"/engagements/{engagement_id}/reconciliations/{created.json()['id']}/books"

    refused = client.post(url, headers=headers, files={"book_file": ("sap.xlsx", _register_xlsx(OTHER), XLSX)})
    assert refused.status_code == 422 and f"no documents for GSTIN {OWN}" in refused.text
    added = client.post(url, headers=headers, files={"book_file": ("sap.xlsx", _register_xlsx(extra=[_line("5200000001", "DEL-1", S1, 700, receiver=OTHER)]), XLSX)})
    assert added.status_code == 200, added.text
    assert len(added.json()["matches"]) == 9
    assert {item["code"] for item in added.json()["exceptions"]} == set().union(*fx.PLANTED.values())
