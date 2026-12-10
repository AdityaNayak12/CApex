import io
import json
from collections import defaultdict
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from app.audit.reconciliations import parse_reconciliation_file, result_for_kind
from app.ingestion import gst_returns
from app.ingestion.tally_parser import parse_tally_xml
from tests import gst_fixtures as fx

HEADS = ("igst", "cgst", "sgst", "cess")


def _parse_2b(workbook):
    output = io.BytesIO()
    workbook.save(output)
    return parse_reconciliation_file("2b.xlsx", output.getvalue())


def _money(value):
    return Decimal(str(value))


def test_gstr2b_portal_workbook_becomes_canonical_reconciliation_rows():
    rows, media, status, meta, _ = parse_reconciliation_file("2b.xlsx", fx.gstr2b_xlsx())

    assert status == "validated" and media.endswith("spreadsheetml.sheet")
    assert meta["source_family"] == "gstr2b_portal"
    assert (meta["gstin"], meta["tax_period"], meta["financial_year"]) == (fx.COMPANY["gstin"], "January", "2025-26")
    assert meta["sections"] == {"B2B": 10, "B2B-CDNR": 1, "B2B(Rejected)": 1}
    assert meta["itc_available_b2b"] == {h: format(v, "f") for h, v in fx.figures()["itc_b2b_ims"].items()}

    by_number = defaultdict(list)
    for row in rows:
        by_number[row["invoice_number"]].append(row)
    e_invoice = by_number["BPA-7781"][0]
    assert e_invoice["gstin"] == fx.SUPPLIERS["S3"][2]
    assert e_invoice["invoice_date"] == "12/01/2026"
    assert (_money(e_invoice["taxable_amount"]), _money(e_invoice["igst"]), _money(e_invoice["tax_amount"])) == (Decimal("75000"), Decimal("13500"), Decimal("13500"))
    assert e_invoice["supplier_irn"] == "ab" * 32 and "irn" not in e_invoice
    assert e_invoice["supplier_name"] == fx.SUPPLIERS["S3"][0] and "vendor" not in e_invoice
    assert by_number["OLA/112"][0]["reverse_charge"] == "Yes"
    assert by_number["BPA-CN-09"][0]["document_type"] == "Credit Note"
    assert by_number["NW/25-26/0399"][0]["ims_status"] == "Rejected"
    assert len(by_number["INV-001"]) == 2  # same number from two suppliers
    assert len({row["row_id"] for row in rows}) == len(rows)


def test_gstr2b_edited_amount_fails_the_portal_summary_tie_out():
    workbook = fx.gstr2b_workbook()
    workbook["B2B"]["J7"] = workbook["B2B"]["J7"].value + 100  # IGST of the first invoice

    with pytest.raises(ValueError, match="do not add up to the ITC Available summary"):
        _parse_2b(workbook)


def test_gstr2b_renamed_column_is_rejected_by_name():
    workbook = fx.gstr2b_workbook()
    workbook["B2B"]["I5"] = "Value before tax"

    with pytest.raises(ValueError, match="'B2B' is missing expected columns for: taxable_amount"):
        _parse_2b(workbook)


def test_gstr2b_unsupported_section_with_rows_is_rejected_not_skipped():
    workbook = fx.gstr2b_workbook()
    workbook["B2BA"]["A8"] = "INV-OLD-1"

    with pytest.raises(ValueError, match="sheet 'B2BA' has 1 row"):
        _parse_2b(workbook)


def test_gstr2b_reordered_columns_still_parse_by_label():
    workbook = fx.gstr2b_workbook()
    sheet = workbook["B2B"]
    # swap the "ITC Availability" (P) and "Reason" (Q) columns, headers included
    for row in (5, *range(7, sheet.max_row + 1)):  # row 6 is the merged lower half of these headers
        sheet.cell(row, 16).value, sheet.cell(row, 17).value = sheet.cell(row, 17).value, sheet.cell(row, 16).value

    rows, *_ = _parse_2b(workbook)
    assert {row["itc"] for row in rows if row["section"] == "B2B"} == {"Yes"}


def test_gstr2b_bad_date_names_the_row():
    workbook = fx.gstr2b_workbook()
    workbook["B2B"]["E8"] = "2026-01-17"

    with pytest.raises(ValueError, match="'B2B' row 8: document date"):
        _parse_2b(workbook)


def test_gstr2b_against_purchase_register_reports_exactly_the_planted_differences():
    source, *_ = parse_reconciliation_file("2b.xlsx", fx.gstr2b_xlsx())
    books, *_ = parse_reconciliation_file("register.xlsx", fx.purchase_register_xlsx())

    result = result_for_kind("gst_2b_purchases", source, books)

    numbers = {row["row_id"]: row["invoice_number"] for row in (*source, *books)}
    key_of = {row["number"]: row["key"] for row in fx.purchase_rows()}
    found = defaultdict(set)
    for item in result.exceptions:
        for row_id in (*item.source_row_ids, *item.book_row_ids):
            found[key_of[numbers[row_id]]].add(item.code)
    planted = {key: codes for key, codes in fx.PLANTED.items()}
    assert dict(found) == planted
    assert len(result.matches) == 8  # includes both "INV-001" invoices, told apart by supplier GSTIN
    assert result.source_total == result.matched_total + result.exception_total


def test_same_invoice_number_without_gstin_is_still_a_duplicate():
    result = result_for_kind(
        "gst_2b_purchases",
        [{"row_id": "s1", "invoice_number": "INV-001", "amount": "100"}],
        [{"row_id": "b1", "invoice_number": "INV-001", "amount": "100"}, {"row_id": "b2", "invoice_number": "INV-001", "amount": "100"}],
    )
    assert [item.code for item in result.exceptions][0] == "DUPLICATE"


def test_gstr3b_pdf_figures_are_extracted():
    summary = gst_returns.read_return_pdf(fx.gstr3b_pdf())
    expected = fx.figures()["gstr3b"]

    assert (summary["form"], summary["gstin"], summary["period"], summary["financial_year"]) == ("gstr3b", fx.COMPANY["gstin"], "January", "2025-26")
    for code, values in expected.items():
        for column, value in values.items():
            assert _money(summary["tables"][code][column]) == value, (code, column)
    assert summary["tables"]["3.1(c)"]["igst"] is None  # "-" on the form
    assert summary["tables"]["4B(2)"] == {h: "0.00" for h in HEADS}


def test_gstr1_pdf_figures_are_extracted_including_indian_digit_grouping():
    summary = gst_returns.read_return_pdf(fx.gstr1_pdf())
    expected = fx.figures()["gstr1"]

    assert (summary["form"], summary["gstin"], summary["period"]) == ("gstr1", fx.COMPANY["gstin"], "January")
    for code in ("4A", "7"):
        assert summary["tables"][code]["records"] == expected[code]["records"]
        for column in ("value", *HEADS):
            assert _money(summary["tables"][code][column]) == expected[code][column], (code, column)
    assert _money(summary["tables"]["8"]["exempted"]) == expected["8"]["exempted"]
    assert summary["tables"]["9B-CDNR"]["records"] == 0
    assert _money(summary["total_liability"]["value"]) == expected["4A"]["value"] + expected["7"]["value"] + expected["8"]["value"]


def test_returns_tie_to_each_other():
    """The same cross-checks an auditor runs: GSTR-1 against 3B outward, 2B against 3B ITC."""
    gstr1 = gst_returns.read_return_pdf(fx.gstr1_pdf())["tables"]
    gstr3b = gst_returns.read_return_pdf(fx.gstr3b_pdf())["tables"]
    _, _, _, meta_2b, _ = parse_reconciliation_file("2b.xlsx", fx.gstr2b_xlsx())

    outward = _money(gstr1["4A"]["value"]) + _money(gstr1["7"]["value"])
    assert outward == _money(gstr3b["3.1(a)"]["taxable_value"])
    assert _money(gstr1["8"]["value"]) == _money(gstr3b["3.1(c)"]["taxable_value"])
    credit_notes = fx.figures()["itc_credit_notes"]
    for head in HEADS:
        assert _money(meta_2b["itc_available_b2b"][head]) - credit_notes[head] == _money(gstr3b["4A(5)"][head])


def test_return_pdfs_are_kept_as_evidence_with_their_summary():
    _, media, status, meta, evidence = parse_reconciliation_file("3b.pdf", fx.gstr3b_pdf())
    assert (media, status, meta["extraction"]) == ("application/pdf", "evidence_only", "gstr3b")
    assert meta["return_summary"]["tables"]["4C"]
    assert evidence.startswith(b"%PDF-")


def test_unrecognised_or_changed_return_pdfs_stay_evidence():
    _, _, status, meta, _ = parse_reconciliation_file("other.pdf", b"%PDF-1.4\n%%EOF")
    assert (status, meta["extraction"]) == ("evidence_only", "not_performed")

    with pytest.raises(ValueError, match="table 3.1\\(a\\) not found"):
        gst_returns.parse_gstr3b_text("Form GSTR-3B\nYear 2025-26\nPeriod January\nGSTIN of the supplier X\n(a) Outward")
    broken = fx._pdf(["Form GSTR-3B", "Year 2025-26", "Period January", "GSTIN of the supplier 09AAACZ9999Z1ZX"])
    _, _, status, meta, _ = parse_reconciliation_file("3b.pdf", broken)
    assert (status, meta["extraction"]) == ("evidence_only", "failed")
    assert "not found" in meta["extraction_error"]


def test_synthetic_tally_books_parse_and_agree_with_the_purchase_register():
    parsed = parse_tally_xml(fx.tally_xml())
    vouchers = parsed["vouchers"]

    for voucher in vouchers:
        debit = sum(Decimal(str(e["amount"])) for e in voucher["entries"] if e["type"] == "debit")
        credit = sum(Decimal(str(e["amount"])) for e in voucher["entries"] if e["type"] == "credit")
        assert debit == credit, voucher["voucher_number"]

    register = load_workbook(io.BytesIO(fx.purchase_register_xlsx()), read_only=True).active
    rows = list(register.iter_rows(values_only=True))
    header = rows[0]
    register_rows = [dict(zip(header, row)) for row in rows[1:]]
    purchase_numbers = {v["voucher_number"] for v in vouchers if v["voucher_type"] in ("Purchase", "Debit Note")}
    assert purchase_numbers == {row["voucher_number"] for row in register_rows}

    def net_input(voucher_filter):
        total = Decimal("0")
        for voucher in vouchers:
            if voucher_filter(voucher):
                for entry in voucher["entries"]:
                    if entry["ledger_name"] in fx.INPUT.values():
                        amount = Decimal(str(entry["amount"]))
                        total += amount if entry["type"] == "debit" else -amount
        return total

    non_rcm = [row for row in register_rows if row["invoice_number"] != "OLA/112"]
    register_tax = sum(Decimal(str(row["tax_amount"])) * (-1 if row["document_type"] == "Credit Note" else 1) for row in non_rcm)
    assert net_input(lambda v: v["voucher_type"] in ("Purchase", "Debit Note")) == register_tax
    reversal = fx.figures()["gstr3b"]["4B(1)"]
    assert net_input(lambda v: v["voucher_number"] == "JV-REV-01") == -sum(reversal[h] for h in fx.INPUT)


def test_import_endpoint_reconciles_portal_2b_against_purchase_register():
    from test_reconciliation_api import _entity_and_engagement, _register, client

    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    response = client.post(
        f"/engagements/{engagement_id}/reconciliations/import",
        headers=headers,
        data={"kind": "gst_2b_purchases"},
        files={
            "file": ("GSTR2B_012026.xlsx", fx.gstr2b_xlsx(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            "book_file": ("purchase_register.xlsx", fx.purchase_register_xlsx(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "exceptions"
    assert len(body["matches"]) == 8
    assert {item["code"] for item in body["exceptions"]} == set().union(*fx.PLANTED.values())


@pytest.mark.parametrize("cell, field", [("F7", "invoice_value"), ("I7", "taxable_amount")])
def test_gstr2b_blank_document_value_is_rejected_not_read_as_zero(cell, field):
    workbook = fx.gstr2b_workbook()
    workbook["B2B"][cell] = None

    with pytest.raises(ValueError, match=f"'B2B' row 7: {field} is blank"):
        _parse_2b(workbook)


def test_gstr2b_blank_tax_cell_is_still_zero():
    workbook = fx.gstr2b_workbook()
    sheet = workbook["B2B"]
    row = next(r for r in range(7, sheet.max_row + 1) if sheet.cell(r, 13).value == 0)  # cess column
    sheet.cell(row, 13).value = None

    rows, *_ = _parse_2b(workbook)
    assert {row["cess"] for row in rows} == {"0"}


def test_gstr2b_supplier_gstin_column_need_not_be_first():
    workbook = fx.gstr2b_workbook()
    sheet = workbook["B2B"]
    for row in (5, *range(7, sheet.max_row + 1)):  # A and B: GSTIN and trade name swap places
        sheet.cell(row, 1).value, sheet.cell(row, 2).value = sheet.cell(row, 2).value, sheet.cell(row, 1).value

    rows, *_ = _parse_2b(workbook)
    assert all(row["gstin"][:2].isdigit() for row in rows if row["section"] == "B2B")


def test_gstr2b_summary_tax_columns_are_read_by_label():
    workbook = fx.gstr2b_workbook()
    sheet = workbook["ITC Available"]
    for row in range(6, sheet.max_row + 1):  # swap Integrated (D) and Central (E) tax columns
        left, right = sheet.cell(row, 4), sheet.cell(row, 5)
        if type(left).__name__ != "MergedCell" and type(right).__name__ != "MergedCell":
            left.value, right.value = right.value, left.value

    _, _, status, meta, _ = _parse_2b(workbook)
    assert status == "validated"
    assert meta["itc_available_b2b"] == {h: format(v, "f") for h, v in fx.figures()["itc_b2b_ims"].items()}

    sheet["G6"] = "Compensation"
    with pytest.raises(ValueError, match="missing tax columns for: cess"):
        _parse_2b(workbook)


def test_over_long_gst_return_records_the_page_limit_but_other_long_pdfs_do_not():
    long_return = fx._pdf(["Form GSTR-3B", *["<page>", "filler"] * gst_returns._MAX_PDF_PAGES])
    _, _, status, meta, _ = parse_reconciliation_file("3b.pdf", long_return)
    assert (status, meta["extraction"]) == ("evidence_only", "failed")
    assert "pages" in meta["extraction_error"]

    long_report = fx._pdf(["Annual report", *["<page>", "filler"] * gst_returns._MAX_PDF_PAGES])
    _, _, _, meta, _ = parse_reconciliation_file("report.pdf", long_report)
    assert meta["extraction"] == "not_performed"


def test_synthetic_tally_books_pass_the_upload_pipeline():
    # parse_tally_xml alone does not require closing balances; the upload route does.
    from test_reconciliation_api import _register, client

    headers = _register()
    entity = client.post("/entities", headers=headers, json={"name": "Zenith", "materiality_threshold": "1000", "gstin": fx.COMPANY["gstin"]})
    assert entity.status_code == 201, entity.text
    response = client.post(f"/entities/{entity.json()['id']}/upload", headers=headers, files={"file": ("tally.xml", fx.tally_xml(), "application/xml")})

    assert response.status_code == 200, response.text
    report = response.json()["validation_report"]
    assert report["skipped"] == 0 and report["accepted"] == report["input"]


def test_purchase_register_added_after_a_2b_only_reconciliation_gives_the_planted_differences():
    from test_reconciliation_api import _entity_and_engagement, _register, client

    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    rows = json.loads(json.dumps(_parse_2b(fx.gstr2b_workbook())[0], default=str))
    created = client.post(f"/engagements/{engagement_id}/reconciliations", headers=headers, json={"kind": "gst_2b_purchases", "source_rows": rows, "book_rows": []})
    assert created.status_code == 201, created.text
    assert {e["code"] for e in created.json()["exceptions"]} == {"MISSING"}

    added = client.post(
        f"/engagements/{engagement_id}/reconciliations/{created.json()['id']}/books",
        headers=headers,
        files={"book_file": ("purchase_register.xlsx", fx.purchase_register_xlsx(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )

    assert added.status_code == 200, added.text
    assert len(added.json()["matches"]) == 8
    assert {e["code"] for e in added.json()["exceptions"]} == set().union(*fx.PLANTED.values())


def _2b_xlsx(month=fx.MONTH, gstin=None):
    """The synthetic 2B with another tax period (or taxpayer GSTIN) on its Read me sheet."""
    workbook = load_workbook(io.BytesIO(fx.gstr2b_xlsx()))
    for row in workbook["Read me"].iter_rows():
        for cell in row:
            if cell.value == fx.MONTH:
                cell.value = month
            elif gstin and cell.value == fx.COMPANY["gstin"]:
                cell.value = gstin
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _import(headers, engagement_id, files):
    from test_reconciliation_api import client

    book = ("book_file", ("purchase_register.xlsx", fx.purchase_register_xlsx(), XLSX))
    return client.post(f"/engagements/{engagement_id}/reconciliations/import", headers=headers, data={"kind": "gst_2b_purchases"}, files=[*files, book])


def test_import_takes_one_2b_per_month_as_one_reconciliation():
    from test_reconciliation_api import _entity_and_engagement, _register

    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    jan, feb = _2b_xlsx(), _2b_xlsx("February")
    response = _import(headers, engagement_id, [("files", ("2B_jan.xlsx", jan, XLSX)), ("files", ("2B_feb.xlsx", feb, XLSX)), ("files", ("2B_jan_copy.xlsx", jan, XLSX))])
    assert response.status_code == 201, response.text
    body = response.json()
    statutory = [s for s in body["sources"] if s["source_role"] == "statutory"]
    assert [s["original_filename"] for s in statutory] == ["2B_jan.xlsx", "2B_feb.xlsx"]  # the copy is the same file
    ids = [row["row_id"] for s in statutory for row in s["rows"]]
    assert len(ids) == len(set(ids)) and statutory[0]["row_count"] == statutory[1]["row_count"] > 0
    assert all(i.startswith("F1:") for i in (r["row_id"] for r in statutory[0]["rows"]))
    # February repeats January's invoices, so every January match now has a second 2B line for the same invoice.
    assert len(body["matches"]) == 8 and body["exceptions"]

    rerun = client_post_run(headers, engagement_id, body["id"])
    assert rerun.status_code == 200 and len(rerun.json()["matches"]) == 8  # re-match reads both files


def client_post_run(headers, engagement_id, reconciliation_id):
    from test_reconciliation_api import client

    return client.post(f"/engagements/{engagement_id}/reconciliations/{reconciliation_id}/run", headers=headers)


def test_import_rejects_mixed_taxpayers_repeated_periods_and_pdf_with_exports():
    from test_reconciliation_api import _entity_and_engagement, _register

    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    jan = ("files", ("2B_jan.xlsx", _2b_xlsx(), XLSX))

    other = _import(headers, engagement_id, [jan, ("files", ("2B_other.xlsx", _2b_xlsx("February", fx.gstin("29", "AAACZ9999Z")), XLSX))])
    assert other.status_code == 422 and other.json()["detail"].startswith("2B_other.xlsx: GSTIN ")

    twice = _import(headers, engagement_id, [jan, ("files", ("2B_jan_edit.xlsx", _2b_xlsx(fx.MONTH + " "), XLSX))])  # other bytes, same period
    assert twice.status_code == 422 and twice.json()["detail"] == "2B_jan_edit.xlsx: gstr2b_portal 2025-26 January is already in 2B_jan.xlsx. Upload each return period once."

    mixed = _import(headers, engagement_id, [jan, ("files", ("GSTR3B_012026.pdf", fx.gstr3b_pdf(), "application/pdf"))])
    assert mixed.status_code == 422 and "separate reconciliations" in mixed.json()["detail"]

    bank = client_import_bank(headers, engagement_id)
    assert bank.status_code == 422 and bank.json()["detail"] == "Upload one file at a time for this reconciliation."


def client_import_bank(headers, engagement_id):
    from test_reconciliation_api import client

    statement = b"Date,Narration,Withdrawal Amt.,Deposit Amt.,Closing Balance\n01/04/2025,Opening,,100,100\n"
    return client.post(f"/engagements/{engagement_id}/reconciliations/import", headers=headers, data={"kind": "bank", "adapter": "bank_statement"}, files=[("files", ("a.csv", statement, "text/csv")), ("files", ("b.csv", statement + b"\n", "text/csv"))])


def test_import_takes_several_return_pdfs_as_evidence(monkeypatch):
    from test_reconciliation_api import _entity_and_engagement, _register, client

    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    jan = fx.gstr3b_pdf()
    monkeypatch.setattr(fx, "MONTH", "February")
    feb = fx.gstr3b_pdf()
    url = f"/engagements/{engagement_id}/reconciliations/import"
    response = client.post(url, headers=headers, data={"kind": "gstr3b_books"}, files=[("files", ("3B_jan.pdf", jan, "application/pdf")), ("files", ("3B_feb.pdf", feb, "application/pdf"))])
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "imported"
    assert [s["evidence_reference"]["return_summary"]["period"] for s in body["sources"]] == ["January", "February"]
    monkeypatch.setattr(fx, "MONTH", "January")
    again = client.post(url, headers=headers, data={"kind": "gstr3b_books"}, files=[("files", ("3B_jan.pdf", jan, "application/pdf")), ("files", ("3B_jan_2.pdf", fx.gstr3b_pdf() + b"\n", "application/pdf"))])
    assert again.status_code == 422 and "is already in 3B_jan.pdf" in again.json()["detail"]
