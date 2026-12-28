"""Reconciliation books side taken from the imported Tally vouchers instead of an uploaded register."""
from datetime import date
from decimal import Decimal

from app.audit import tally_books
from tests import gst_fixtures as fx

HEADS = ("igst", "cgst", "sgst", "cess")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _zenith_with_books():
    from test_reconciliation_api import _register, client

    headers = _register()
    entity = client.post("/entities", headers=headers, json={"name": "Zenith", "materiality_threshold": "1000", "gstin": fx.COMPANY["gstin"]})
    assert entity.status_code == 201, entity.text
    assert client.post(f"/entities/{entity.json()['id']}/upload", headers=headers, files={"file": ("tally.xml", fx.tally_xml(), "application/xml")}).status_code == 200
    engagement = client.post("/engagements", headers=headers, json={"entity_id": entity.json()["id"], "name": "FY26", "period_start": "2025-04-01", "period_end": "2026-03-31"})
    assert engagement.status_code == 201, engagement.text
    return client, headers, f"/engagements/{engagement.json()['id']}/reconciliations/import"


def _import(client, headers, url, kind, name, content, media):
    response = client.post(url, headers=headers, data={"kind": kind, "books_from_tally": "true"}, files={"source_file": (name, content, media)})
    assert response.status_code == 201, response.text
    return response.json()


def _book_rows(body):
    book = next(s for s in body["sources"] if s["source_role"] == "book")
    return {row["reference"]: row for row in book["rows"]}


def test_2b_against_tally_books_reports_exactly_the_planted_differences():
    client, headers, url = _zenith_with_books()
    body = _import(client, headers, url, "gst_2b_purchases", "2b.xlsx", fx.gstr2b_xlsx(), XLSX)
    # Same result as the hand-made purchase register: credit note and reverse-charge purchase match too.
    assert len(body["matches"]) == 9
    assert {e["code"] for e in body["exceptions"]} == set().union(*fx.PLANTED.values())


def _export_exceptions(client, headers, url, body):
    import io

    from openpyxl import load_workbook

    export = client.get(f"{url.rsplit('/', 1)[0]}/{body['id']}/export", headers=headers)
    header, *rows = load_workbook(io.BytesIO(export.content))["Exceptions"].iter_rows(values_only=True)
    assert len(rows) == len(body["exceptions"])
    return [dict(zip(header, row)) for row in rows]


def test_2b_export_shows_the_return_month():
    client, headers, url = _zenith_with_books()
    body = _import(client, headers, url, "gst_2b_purchases", "2b.xlsx", fx.gstr2b_xlsx(), XLSX)
    # The 2B return period where the row is in the 2B, else the books date.
    assert {row["Month"] for row in _export_exceptions(client, headers, url, body)} == {"January 2026"}


def test_2b_book_rows_name_their_ledgers():
    client, headers, url = _zenith_with_books()
    body = _import(client, headers, url, "gst_2b_purchases", "2b.xlsx", fx.gstr2b_xlsx(), XLSX)
    books = {row["row_id"]: row for s in body["sources"] if s["source_role"] == "book" for row in s["rows"]}
    assert all("GST" in row["tax_ledger"] for row in books.values() if "tax_amount" in row)
    assert all(row["taxable_ledger"] and "GST" not in row["taxable_ledger"] and row["posting_date"] and row["voucher_number"] for row in books.values())

    ledger_key = {"TAXABLE_MISMATCH": "taxable_ledger", "TAX_MISMATCH": "tax_ledger"}
    for row, item in zip(_export_exceptions(client, headers, url, body), body["exceptions"]):
        book = books[item["book_row_ids"][0]] if item["book_row_ids"] else {}
        assert row["Books ledger"] == book.get(ledger_key.get(item["code"], "supplier"))
        assert row["Books voucher"] == book.get("voucher_number")


def test_gstr3b_pdf_gets_the_book_figures_beside_the_return():
    client, headers, url = _zenith_with_books()
    body = _import(client, headers, url, "gstr3b_books", "3b.pdf", fx.gstr3b_pdf(), "application/pdf")
    books = _book_rows(body)
    figures = fx.figures()["gstr3b"]
    assert {k: books["3.1(a)"][k] for k in ("taxable_value", *HEADS)} == {k: format(v, "f") for k, v in figures["3.1(a)"].items()}
    assert books["3.1(c)"]["taxable_value"] == format(fx.SALES_EXEMPT, "f")

    # Net ITC in the books: invoices less supplier credit notes, plus reverse-charge credit, less the rule 42 reversal.
    expected = dict.fromkeys(HEADS, Decimal("0"))
    for row in fx.purchase_rows():
        if row.get("only_2b"):
            continue
        if row.get("rcm"):
            expected["igst"] += row["book_taxes"]["igst"]
            continue
        for head in HEADS:
            expected[head] += -row["book_taxes"][head] if row.get("credit_note") else row["book_taxes"][head]
    for head in HEADS:
        expected[head] -= figures["4B(1)"][head]
    assert {k: books["4C"][k] for k in HEADS} == {k: format(v, "f") for k, v in expected.items()}


def test_gstr1_pdf_gets_the_book_figures_beside_the_return():
    client, headers, url = _zenith_with_books()
    body = _import(client, headers, url, "gstr1_sales", "1.pdf", fx.gstr1_pdf(), "application/pdf")
    books = _book_rows(body)
    figures = fx.figures()["gstr1"]
    assert {k: books["4A"][k] for k in ("value", *HEADS)} == {k: format(figures["4A"][k], "f") for k in ("value", *HEADS)}
    assert {k: books["B2C"][k] for k in ("value", *HEADS)} == {k: format(figures["7"][k], "f") for k in ("value", *HEADS)}
    assert books["8"]["value"] == format(fx.SALES_EXEMPT, "f")
    assert "9B-CDNR" not in books


def test_gstr1_export_matches_the_sales_register_from_tally():
    client, headers, url = _zenith_with_books()
    lines = ["gstin,invoice_number,invoice_date,invoice_value"]
    for sale in fx.figures()["b2b_sales"]:
        lines.append(f"{sale['gstin']},{sale['number']},{sale['date']},{sale['taxable'] + sum(sale[h] for h in HEADS)}")
    body = _import(client, headers, url, "gstr1_sales", "gstr1.csv", "\n".join(lines).encode(), "text/csv")
    assert len(body["matches"]) == 2
    # The fixture books its inter-state B2C sales as one ₹1.5 lakh voucher: over ₹1 lakh, so a B2C large invoice the export should list.
    extra = body["exceptions"]
    assert [e["code"] for e in extra] == ["EXTRA_BOOK_ROW"]
    book = next(s for s in body["sources"] if s["source_role"] == "book")
    assert next(r for r in book["rows"] if r["row_id"] == extra[0]["book_row_ids"][0])["invoice_number"] == "B2C-002"


def test_tally_books_are_only_for_kinds_the_books_hold():
    client, headers, url = _zenith_with_books()
    response = client.post(url, headers=headers, data={"kind": "pf", "books_from_tally": "true"}, files={"source_file": ("pf.csv", b"employee_id,amount\nE1,100\n", "text/csv")})
    assert response.status_code == 422


def _ledger(id_, name, group, **tax):
    return {"id": id_, "name": name, "group_name": group, "tax_details": tax}


def _entry(id_, day, *lines):
    return {"id": id_, "posting_date": date(2025, 7, day), "document_date": None, "source_document_id": f"V{id_}", "document_type": "Journal",
            "lines": [{"id": id_ * 10 + i, "ledger_account_id": ledger, "amount": Decimal(amount), "meta": {}} for i, (ledger, amount) in enumerate(lines)]}


def test_tds_rows_from_tally():
    ledgers = tally_books.classify([
        _ledger(1, "Customer Ltd", "Sundry Debtors"),
        _ledger(2, "TDS Receivable", "Loans & Advances (Asset)"),
        _ledger(3, "HDFC Bank", "Bank Accounts"),
        _ledger(4, "Consultant", "Sundry Creditors", pan="ABCDE1234F"),
        _ledger(5, "TDS on Professional", "Duties & Taxes", tax_type="TDS"),
        _ledger(6, "Professional Fees", "Indirect Expenses"),
    ])
    entries = [
        _entry(1, 5, (3, "9000"), (2, "1000"), (1, "-10000")),   # customer pays net of TDS
        _entry(2, 6, (6, "50000"), (4, "-45000"), (5, "-5000")),  # TDS deducted on a bill
        _entry(3, 7, (5, "5000"), (3, "-5000")),                  # TDS deposited: not a deduction
    ]
    receivable, _ = tally_books.tds_receivable(entries, ledgers)
    assert [(r["deductor_name"], r["tds_amount"], r["transaction_date"]) for r in receivable] == [("Customer Ltd", "1000.00", "2025-07-05")]
    deducted, _ = tally_books.tds_deductions(entries, ledgers)
    assert [(r["deductee_name"], r["pan"], r["tds_amount"]) for r in deducted] == [("Consultant", "ABCDE1234F", "5000.00")]


def test_gstr1_figures_are_per_month_and_skip_a_journal_that_takes_sales_back():
    ledgers = tally_books.classify([
        _ledger(1, "Customer Pvt Ltd", "Sundry Debtors", gstin="09AAKCR5540B1ZG"),
        _ledger(2, "Services @18%", "Sales Accounts"),
        _ledger(3, "Output IGST @18%", "Duties & Taxes", tax_type="GST"),
        _ledger(4, "Unbilled Revenue", "Current Assets"),
    ])
    july = _entry(1, 10, (1, "118000"), (2, "-100000"), (3, "-18000"))
    july["document_type"] = "Sales"
    march = {**_entry(2, 20, (1, "236000"), (2, "-200000"), (3, "-36000")), "posting_date": date(2026, 3, 20), "document_type": "Sales"}
    # Year end: the March invoice taken back to unbilled revenue. No credit note was issued, so GSTR-1 still shows the invoice.
    reversal = {**_entry(3, 31, (2, "200000"), (3, "36000"), (1, "-236000")), "posting_date": date(2026, 3, 31)}
    unbilled = {**_entry(4, 31, (4, "200000"), (2, "-200000")), "posting_date": date(2026, 3, 31)}
    rows, _, _ = tally_books.build("gstr1_sales", [july, march, reversal, unbilled], ledgers, summary=True)
    assert [(r["row_id"], r["month"], r["value"], r["igst"]) for r in rows] == [
        ("tally:2025-07:4A", "2025-07", "100000.00", "18000.00"),
        ("tally:2026-03:4A", "2026-03", "200000.00", "36000.00"),
    ]
    rows, _, _ = tally_books.build("gstr3b_books", [july, march, reversal, unbilled], ledgers, summary=True)
    assert [(r["row_id"], r["taxable_value"]) for r in rows] == [("tally:2025-07:3.1(a)", "100000.00"), ("tally:2026-03:3.1(a)", "200000.00")]
    assert {r["ledger"] for r in rows} == {"Services @18%, Output IGST @18%"}


def test_a_sale_is_b2b_when_only_the_voucher_carries_the_customer_gstin():
    ledgers = tally_books.classify([
        _ledger(1, "Customer Pvt Ltd", "Sundry Debtors"),
        _ledger(2, "Services @18%", "Sales Accounts"),
        _ledger(3, "Output IGST @18%", "Duties & Taxes", tax_type="GST"),
    ])
    sale = {**_entry(1, 10, (1, "118000"), (2, "-100000"), (3, "-18000")), "document_type": "Sales"}
    rows, _, _ = tally_books.build("gstr1_sales", [sale], ledgers, summary=True)
    assert [r["reference"] for r in rows] == ["B2C"]
    for line in sale["lines"]:
        line["meta"] = {"tally_party_gstin": "09AAKCR5540B1ZG"}
    rows, _, _ = tally_books.build("gstr1_sales", [sale], ledgers, summary=True)
    assert [r["reference"] for r in rows] == ["4A"]
    register, _ = tally_books.sales_register([sale], ledgers)
    assert register[0]["gstin"] == "09AAKCR5540B1ZG"


def _return_sheet(client, headers, url, body):
    import io

    from openpyxl import load_workbook

    export = client.get(f"{url.rsplit('/', 1)[0]}/{body['id']}/export", headers=headers)
    assert export.status_code == 200, export.text
    book = load_workbook(io.BytesIO(export.content))
    assert book.sheetnames == ["Summary", "Return vs books", "Exceptions", "Matched"]
    rows = [row for row in book["Return vs books"].iter_rows(values_only=True) if row and row[0]]
    assert any(row[0] == "Note" and row[1].startswith("Tables not read") for row in rows) == (body["kind"] == "gstr3b_books")
    header = next(row for row in rows if row[0] == "Table")
    return {row[0]: dict(zip(header, row)) for row in rows[rows.index(header) + 1:]}


def test_gstr1_pdf_export_lists_each_return_table_beside_the_tally_books():
    client, headers, url = _zenith_with_books()
    body = _import(client, headers, url, "gstr1_sales", "1.pdf", fx.gstr1_pdf(), "application/pdf")
    table = _return_sheet(client, headers, url, body)
    b2b = fx.figures()["gstr1"]["4A"]
    assert table["4A"]["Value (return)"] == table["4A"]["Value (books)"] == float(b2b["value"])
    assert table["4A"]["IGST difference"] == 0 and table["4A"]["Result"] == "Agrees"
    assert "Output" in table["4A"]["Books ledgers"]
    assert table["5 + 7"]["Result"] == "Agrees"


def test_gstr1_pdf_export_totals_an_uploaded_register_for_the_return_month():
    client, headers, url = _zenith_with_books()
    lines = ["Type,Supplier Invoice Date,Taxable Value,IGST Amount,CGST Amount,SGST Amount,Cess Amount"]
    for sale in fx.figures()["b2b_sales"]:
        lines.append(f"B2B,15-01-2026,{sale['taxable']},{sale['igst']},{sale['cgst']},{sale['sgst']},{sale['cess']}")
    lines.append("B2B,15-12-2025,999,0,0,0,0")  # another month: not in this return
    response = client.post(url, headers=headers, data={"kind": "gstr1_sales"}, files={"source_file": ("1.pdf", fx.gstr1_pdf(), "application/pdf"), "book_file": ("register.csv", "\n".join(lines).encode(), "text/csv")})
    assert response.status_code == 201, response.text
    table = _return_sheet(client, headers, url, response.json())
    assert table["4A"]["Result"] == "Agrees" and table["4A"]["Value (books)"] == float(fx.figures()["gstr1"]["4A"]["value"])
    # The register has no B2C rows in January: 0 in the books against the return's B2C figure.
    assert table["5 + 7"]["Value (books)"] == 0 and table["5 + 7"]["Result"] == "Differs"
