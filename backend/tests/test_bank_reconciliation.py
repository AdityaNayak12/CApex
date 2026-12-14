"""Bank statement vs bank ledger matching."""

from decimal import Decimal

from app.audit.reconciliations import BANK_ONLY, BOOKS_ONLY, normalize_kind, result_for_kind
from app.ingestion.bank_statement import parse_bank_statement


def _statement(*lines: str) -> list[dict]:
    body = "Date,Narration,Chq./Ref.No.,Withdrawal Amt.,Deposit Amt.,Closing Balance\n" + "\n".join(lines) + "\n"
    return list(parse_bank_statement(body.encode(), "statement.csv").source_rows)


def _book(row_id: str, day: str, debit: str = "", credit: str = "", reference: str = "") -> dict:
    return {"row_id": row_id, "date": day, "debit": debit, "credit": credit, "reference": reference}


def test_bank_kind_and_aliases():
    assert normalize_kind("bank") == normalize_kind("bank_reconciliation") == normalize_kind("BRS") == "bank"


def test_matches_by_amount_and_date_and_reports_each_side():
    statement = _statement(
        "01/04/25,NEFT CR-ACME,N1,,100000.00,150000.00",
        "05/04/25,SERVICE CHARGES,,118.00,,149882.00",
    )
    books = [
        _book("receipt", "2025-04-02", debit="100000.00"),  # one day apart: within the window
        _book("cheque-issued", "2025-03-30", credit="40000.00"),  # not yet presented
    ]
    result = result_for_kind("bank", statement, books, amount_tolerance=Decimal("0.01"), date_tolerance_days=3)

    assert [(m.book_row_ids, m.source_amount) for m in result.matches] == [(("receipt",), Decimal("100000.00"))]
    by_code = {e.code: e for e in result.exceptions}
    assert by_code[BANK_ONLY].source_amount == Decimal("-118.00")
    assert by_code[BOOKS_ONLY].book_row_ids == ("cheque-issued",)
    assert by_code[BOOKS_ONLY].source_amount == Decimal("-40000.00")
    assert result.conservation_ok
    assert result.source_total == Decimal("99882.00")


def test_same_amount_rows_pair_by_cheque_then_nearest_date_never_by_position():
    statement = _statement(
        "10/04/25,CHQ PAID,000456,5000.00,,1000.00",
        "20/04/25,CHQ PAID,000123,5000.00,,-4000.00",
        "25/04/25,ATM,,250.00,,-4250.00",
    )
    books = [
        _book("chq-123", "2025-04-18", credit="5000.00", reference="000123"),
        _book("chq-456", "2025-04-09", credit="5000.00", reference="000456"),
        _book("unrelated", "2025-04-25", credit="999.00"),
    ]
    result = result_for_kind("bank", statement, books, date_tolerance_days=15)

    pairs = {m.source_row_ids[0].split(":")[-1]: m.book_row_ids[0] for m in result.matches}
    assert pairs == {"000456": "chq-456", "000123": "chq-123"}
    assert {e.code for e in result.exceptions} == {BANK_ONLY, BOOKS_ONLY}  # the 250 and the 999 are not forced together


def test_outside_the_date_window_does_not_match():
    statement = _statement("01/04/25,NEFT,,,500.00,500.00")
    result = result_for_kind("bank", statement, [_book("late", "2025-04-20", debit="500.00")], date_tolerance_days=3)
    assert result.matches == ()
    assert sorted(e.code for e in result.exceptions) == [BANK_ONLY, BOOKS_ONLY]


def test_bank_reconciliation_from_the_imported_bank_ledger():
    from pathlib import Path

    from test_engagement_api import _engagement, _entity, _register, client

    headers = _register()
    entity_id = _entity(headers)
    engagement_id = _engagement(headers, entity_id)["id"]
    tally = (Path(__file__).parent / "fixtures" / "golden_tally.xml").read_bytes().replace(b"<PARENT>Cash-in-hand</PARENT>", b"<PARENT>Bank Accounts</PARENT>")
    assert client.post(f"/entities/{entity_id}/upload", headers=headers, files={"file": ("books.xml", tally, "text/xml")}).status_code == 200

    ledgers = client.get(f"/engagements/{engagement_id}/reconciliations/bank-ledgers", headers=headers).json()
    assert [ledger["name"] for ledger in ledgers] == ["110000"]

    statement = b"Date,Narration,Chq./Ref.No.,Withdrawal Amt.,Deposit Amt.,Closing Balance\n02/04/25,CASH DEPOSIT,,,1000.00,1000.00\n30/04/25,SERVICE CHARGES,,50.00,,950.00\n"
    form = {"kind": "bank", "adapter": "bank_statement", "book_ledger_id": str(ledgers[0]["id"]), "date_tolerance_days": "3"}
    response = client.post(f"/engagements/{engagement_id}/reconciliations/import", headers=headers, data=form, files={"source_file": ("statement.csv", statement, "text/csv")})
    assert response.status_code == 201, response.text
    body = response.json()
    assert len(body["matches"]) == 1 and body["matches"][0]["journal_line_id"] is not None
    assert [(e["code"], e["source_amount"]) for e in body["exceptions"]] == [("BANK_ONLY", "-50.00")]
    summary = body["bank_summary"]
    assert (summary["ledger_name"], summary["book_closing_balance"], summary["bank_debits_not_in_books"]) == ("110000", "1000.00", "50.00")
    assert (summary["expected_bank_balance"], summary["statement_closing_balance"], summary["difference"]) == ("950.00", "950.00", "0.00")

    workpaper = client.post(f"/engagements/{engagement_id}/workpapers", headers=headers, json={"workpaper_type": "bank_reconciliation"})
    assert workpaper.status_code == 201, workpaper.text
    assert workpaper.json()["payload"]["statements"][0]["difference"] == "0.00"

    # A discarded bank reconciliation no longer feeds the workpaper.
    discard = client.post(f"/engagements/{engagement_id}/reconciliations/{body['id']}/discard", headers=headers, json={"reason": "Wrong account"})
    assert discard.status_code == 200, discard.text
    readiness = {row["workpaper_type"]: row for row in client.get(f"/engagements/{engagement_id}/workpaper-readiness", headers=headers).json()}
    assert readiness["bank_reconciliation"]["status"] == "missing_inputs"

    not_bank = client.post(f"/engagements/{engagement_id}/reconciliations/import", headers=headers, data={**form, "kind": "pf"}, files={"source_file": ("statement.csv", statement, "text/csv")})
    assert not_bank.status_code == 422


_PURCHASE_TALLY = b"""<ENVELOPE><BODY><IMPORTDATA><REQUESTDESC><REPORTNAME>All Ledger Entries</REPORTNAME></REQUESTDESC><REQUESTDATA>
<COMPANY><RENAME>Ledger Fixture Co</RENAME><BOOKSFROM>20250401</BOOKSFROM><BOOKSTO>20260331</BOOKSTO></COMPANY>
<TALLYMESSAGE><LEDGER NAME="Purchases"><PARENT>Purchase Accounts</PARENT><OPENINGBALANCE>0.00 Dr</OPENINGBALANCE><CLOSINGBALANCE>1000.00 Dr</CLOSINGBALANCE></LEDGER></TALLYMESSAGE>
<TALLYMESSAGE><LEDGER NAME="HDFC Bank"><PARENT>Bank Accounts</PARENT><OPENINGBALANCE>0.00 Dr</OPENINGBALANCE><CLOSINGBALANCE>300.00 Cr</CLOSINGBALANCE></LEDGER></TALLYMESSAGE>
<TALLYMESSAGE><LEDGER NAME="Input CGST"><PARENT>Duties &amp; Taxes</PARENT><OPENINGBALANCE>0.00 Dr</OPENINGBALANCE><CLOSINGBALANCE>90.00 Dr</CLOSINGBALANCE></LEDGER></TALLYMESSAGE>
<TALLYMESSAGE><LEDGER NAME="Input SGST"><PARENT>Duties &amp; Taxes</PARENT><OPENINGBALANCE>0.00 Dr</OPENINGBALANCE><CLOSINGBALANCE>90.00 Dr</CLOSINGBALANCE></LEDGER></TALLYMESSAGE>
<TALLYMESSAGE><LEDGER NAME="Acme Supplies"><PARENT>Sundry Creditors</PARENT><PARTYGSTIN>29ABCDE1234F1Z5</PARTYGSTIN><OPENINGBALANCE>0.00 Cr</OPENINGBALANCE><CLOSINGBALANCE>880.00 Cr</CLOSINGBALANCE></LEDGER></TALLYMESSAGE>
<TALLYMESSAGE><VOUCHER VCHTYPE="Purchase"><DATE>20250630</DATE><VOUCHERNUMBER>P-1</VOUCHERNUMBER><REFERENCE>INV/77</REFERENCE><REFERENCEDATE>20250628</REFERENCEDATE>
<ALLLEDGERENTRIES.LIST><LEDGERNAME>Purchases</LEDGERNAME><ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE><AMOUNT>-1000.00</AMOUNT></ALLLEDGERENTRIES.LIST>
<ALLLEDGERENTRIES.LIST><LEDGERNAME>Input CGST</LEDGERNAME><ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE><AMOUNT>-90.00</AMOUNT></ALLLEDGERENTRIES.LIST>
<ALLLEDGERENTRIES.LIST><LEDGERNAME>Input SGST</LEDGERNAME><ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE><AMOUNT>-90.00</AMOUNT></ALLLEDGERENTRIES.LIST>
<ALLLEDGERENTRIES.LIST><LEDGERNAME>Acme Supplies</LEDGERNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE><AMOUNT>1180.00</AMOUNT></ALLLEDGERENTRIES.LIST>
</VOUCHER></TALLYMESSAGE>
<TALLYMESSAGE><VOUCHER VCHTYPE="Payment"><DATE>20250701</DATE><VOUCHERNUMBER>PY-1</VOUCHERNUMBER>
<ALLLEDGERENTRIES.LIST><LEDGERNAME>Acme Supplies</LEDGERNAME><ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE><AMOUNT>-300.00</AMOUNT></ALLLEDGERENTRIES.LIST>
<ALLLEDGERENTRIES.LIST><LEDGERNAME>HDFC Bank</LEDGERNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE><AMOUNT>300.00</AMOUNT></ALLLEDGERENTRIES.LIST>
</VOUCHER></TALLYMESSAGE>
</REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>"""


def test_gstr2b_reconciliation_takes_the_purchase_register_from_tally():
    from test_engagement_api import _engagement, _entity, _register, client

    headers = _register()
    entity_id = _entity(headers)
    engagement_id = _engagement(headers, entity_id)["id"]
    url = f"/engagements/{engagement_id}/reconciliations/import"
    gstr2b = b"gstin,invoice_number,invoice_date,invoice_value\n29ABCDE1234F1Z5,INV-77,28/06/2025,1180.00\n29ABCDE1234F1Z5,INV-99,02/07/2025,500.00\n"
    form = {"kind": "gst_2b_purchases", "books_from_tally": "true"}
    files = {"source_file": ("2b.csv", gstr2b, "text/csv")}

    nothing = client.post(url, headers=headers, data=form, files=files)
    assert nothing.status_code == 422 and "Tally" in nothing.json()["detail"]

    assert client.post(f"/entities/{entity_id}/upload", headers=headers, files={"file": ("books.xml", _PURCHASE_TALLY, "text/xml")}).status_code == 200
    response = client.post(url, headers=headers, data=form, files=files)
    assert response.status_code == 201, response.text
    body = response.json()
    # The payment to the supplier is not a purchase-register line; the purchase matches on the supplier invoice number.
    assert len(body["matches"]) == 1 and body["matches"][0]["journal_line_id"] is not None
    assert [(e["code"], e["source_amount"]) for e in body["exceptions"]] == [("MISSING", "500.00")]
    book = next(s for s in body["sources"] if s["source_role"] == "book")
    assert (book["original_filename"], book["row_count"]) == ("Purchase register (Tally).json", 1)

    not_2b = client.post(url, headers=headers, data={**form, "kind": "gstr1_sales"}, files=files)
    assert not_2b.status_code == 422
