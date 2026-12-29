import io
import json
from collections import defaultdict
from decimal import Decimal

import pytest
from openpyxl import Workbook, load_workbook

from app.audit.reconciliations import mark_amended_invoices, parse_reconciliation_file, result_for_kind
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
    assert meta["sections"] == {name: {"B2B": 10, "B2B-CDNR": 1, "B2B(Rejected)": 1}.get(name, 0) for name in gst_returns._REQUIRED}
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
    workbook["B2B-DNRA"]["A8"] = "DN-OLD-1"

    with pytest.raises(ValueError, match="sheet 'B2B-DNRA' has 1 row"):
        _parse_2b(workbook)


def _amend(workbook, original=("INV-014", "28/01/2026"), revised=("INV-014", "28/01/2026"), taxable=2000, cgst=50, summary_cgst=-15):
    """Add a B2BA row for supplier S2; the summary line holds the change in tax, as the portal reports it."""
    name, _, gstin = fx.SUPPLIERS["S2"]
    sheet = workbook["B2BA"]
    values = [*original, gstin, name, revised[0], "Regular", revised[1], taxable + 2 * cgst, "Uttar Pradesh", "No", taxable, 0, cgst, cgst, 0,
              "NA", "NA", "NA", "NA", "NA", None, "Jan'26", "11/03/2026", "Yes", None, "100%"]
    for column, value in enumerate(values, start=1):
        sheet.cell(8, column).value = value
    summary = next(row for row in workbook["ITC Available"].iter_rows() if row[1].value == "B2B - Invoices (Amendment) (IMS)")
    summary[4].value = summary[5].value = summary_cgst
    return workbook


def test_gstr2b_amended_invoice_uses_revised_values_and_keeps_the_original_reference():
    rows, _, _, meta, _ = _parse_2b(_amend(fx.gstr2b_workbook(), revised=("INV-014A", "29/01/2026")))

    [row] = [row for row in rows if row["section"] == "B2BA"]
    assert (row["invoice_number"], row["invoice_date"]) == ("INV-014A", "29/01/2026")
    assert (row["original_invoice_number"], row["original_invoice_date"]) == ("INV-014", "28/01/2026")
    assert (row["gstin"], row["document_type"], row["itc"]) == (fx.SUPPLIERS["S2"][2], "Invoice", "Yes")
    assert [_money(row[f]) for f in ("invoice_value", "taxable_amount", "igst", "cgst", "sgst", "tax_amount")] == [2100, 2000, 0, 50, 50, 100]
    assert meta["sections"]["B2BA"] == 1
    assert meta["itc_available_b2ba"]["cgst"] == "-15.00"


@pytest.mark.parametrize("summary_cgst, accepted", [(50, True), (0, True), (-15, True), (50.02, False)])
def test_gstr2b_amendment_summary_may_be_below_the_full_values_but_not_above(summary_cgst, accepted):
    workbook = _amend(fx.gstr2b_workbook(), summary_cgst=summary_cgst)
    if accepted:
        _parse_2b(workbook)
    else:
        with pytest.raises(ValueError, match="B2BA invoices .* do not add up"):
            _parse_2b(workbook)


def test_gstr2b_deleted_amendment_rows_are_rejected():
    workbook = _amend(fx.gstr2b_workbook(), summary_cgst=50)
    for cell in workbook["B2BA"][8]:
        cell.value = None

    with pytest.raises(ValueError, match="B2BA invoices .* do not add up"):
        _parse_2b(workbook)


@pytest.mark.parametrize("cell, message", [("A8", "original invoice number is required"), ("B8", "original document date"), ("G8", "document date")])
def test_gstr2b_amendment_without_its_references_names_the_row(cell, message):
    workbook = _amend(fx.gstr2b_workbook())
    workbook["B2BA"][cell] = None

    with pytest.raises(ValueError, match=f"'B2BA' row 8: {message}"):
        _parse_2b(workbook)


# Column numbers (1-based) in the portal layout: GSTIN, document number, date, document value, taxable value, first tax column
# (IGST), original number, plus the document type or type of amendment to write.
SHEETS = {
    "B2B-CDNRA": (4, 6, 9, 10, 13, 14, 2, {1: "Credit Note", 3: "01/12/2025", 7: "Credit Note", 12: "No", 26: "Yes"}),
    "ECO": (1, 3, 5, 6, 8, 9, None, {4: "Invoice", 15: "Yes"}),
    "ECOA": (3, 5, 7, 8, 10, 11, 1, {2: "01/12/2025", 6: "Invoice", 23: "Yes"}),
    "ISD": (1, 4, 5, None, None, 8, None, {3: "ISD Invoice", 14: "Yes"}),
    "ISDA": (4, 7, 8, None, None, 11, 2, {1: "ISD Invoice", 3: "01/12/2025", 6: "ISD Invoice", 17: "Yes"}),
    "IMPG": (None, 3, 4, None, 5, 6, None, {1: "02/01/2026", 2: "INDEL4"}),
    "IMPGA": (None, 3, 4, None, 5, 6, None, {1: "02/01/2026", 2: "INDEL4", 8: "Value"}),
    "IMPGSEZ": (1, 5, 6, None, 7, 8, None, {3: "02/01/2026", 4: "INDEL4"}),
    "IMPGSEZA": (1, 5, 6, None, 7, 8, None, {3: "02/01/2026", 4: "INDEL4", 10: "GSTIN"}),
    "B2B (ITC Reversal)": (1, 3, 5, 6, 9, 10, None, {8: "No"}),
    "B2BA (ITC Reversal)": (3, 5, 7, 8, 11, 12, 1, {2: "01/12/2025", 10: "No"}),
    "B2B-DNR": (1, 3, 6, 7, 10, 11, None, {4: "Debit Note", 9: "No"}),
    "B2BA(Rejected)": (3, 5, 7, 8, 10, 11, 1, {2: "01/12/2025"}),
    "B2B-CDNR(Rejected)": (1, 3, 6, 7, 9, 10, None, {4: "Credit Note"}),
    "B2B-CDNRA(Rejected)": (4, 6, 9, 10, 12, 13, 2, {1: "Credit Note", 3: "01/12/2025", 7: "Credit Note"}),
    "ECO(Rejected)": (1, 3, 5, 6, 8, 9, None, {4: "Invoice"}),
    "ECOA(Rejected)": (3, 5, 7, 8, 10, 11, 1, {2: "01/12/2025", 6: "Invoice"}),
    "ISD(Rejected)": (1, 4, 5, None, None, 8, None, {3: "ISD Invoice"}),
    "ISDA(Rejected)": (4, 7, 8, None, None, 11, 2, {1: "ISD Invoice", 3: "01/12/2025", 6: "ISD Invoice"}),
}
REPORTED = {"B2B (ITC Reversal)": "ITC_REVERSAL", "B2BA (ITC Reversal)": "ITC_REVERSAL", "B2B-DNR": "ITC_REVERSAL", "IMPGSEZA": "BOE_GSTIN_AMENDED",
            "B2BA(Rejected)": "AMENDMENT_REJECTED", "B2B-CDNRA(Rejected)": "AMENDMENT_REJECTED", "ECOA(Rejected)": "AMENDMENT_REJECTED", "ISDA(Rejected)": "AMENDMENT_REJECTED"}


def _add_row(workbook, name, number="DOC-1"):
    """One document of taxable value 1000 with IGST 180 (cess 7 on every sheet)."""
    gstin, number_col, date, value, taxable, tax, original, extra = SHEETS[name]
    imports = name.startswith("IMPG")
    cells = {gstin: fx.SUPPLIERS["S3"][2], number_col: number, date: "05/01/2026", value: 1187, taxable: 1000, tax: 180, tax + (1 if imports else 3): 7, original: "OLD-1", **extra}
    sheet = workbook[name]
    row = 8 if sheet["A5"].value == "Original Details" else 7
    for column, cell in cells.items():
        if column:
            sheet.cell(row, column).value = cell
    return workbook


def test_every_detail_sheet_but_one_is_covered():
    layout = {sheet["title"] for sheet in json.loads(fx.LAYOUT.read_text())} - gst_returns._SUMMARY_SHEETS
    assert layout - set(gst_returns._REQUIRED) == {"B2B-DNRA"}
    assert set(SHEETS) | {"B2B", "B2BA", "B2B-CDNR", "B2B(Rejected)"} == set(gst_returns._REQUIRED)


@pytest.mark.parametrize("name", SHEETS)
def test_gstr2b_reads_each_remaining_sheet(name):
    rows, _, _, meta, _ = _parse_2b(_add_row(fx.gstr2b_workbook(), name))

    [row] = [row for row in rows if row["section"] == name]
    gstin, _, _, _, taxable, _, original, _ = SHEETS[name]
    assert (row["invoice_number"], row["invoice_date"]) == ("DOC-1", "05/01/2026")
    assert [_money(row[f]) for f in ("igst", "cgst", "sgst", "cess", "tax_amount")] == [180, 0, 0, 7, 187]
    assert _money(row["invoice_value"]) == (1187 if taxable else 187)
    assert ("taxable_amount" in row) == bool(taxable)
    assert row.get("gstin") == (fx.SUPPLIERS["S3"][2] if gstin else None)
    assert row.get("original_invoice_number") == ("OLD-1" if original else None)
    assert row.get("report_as") == REPORTED.get(name)
    assert row.get("ims_status") == ("Rejected" if name.endswith("(Rejected)") else None)
    assert meta["sections"][name] == 1


@pytest.mark.parametrize("name", REPORTED)
def test_reversals_and_rejected_amendments_are_reported_and_leave_the_book_row_alone(name):
    source, *_ = _parse_2b(_add_row(fx.gstr2b_workbook(), name, number="BPA-7781"))  # an invoice that is in B2B and in the books
    books, *_ = parse_reconciliation_file("register.xlsx", fx.purchase_register_xlsx())

    result = result_for_kind("gst_2b_purchases", source, books)

    assert len(result.matches) == 9
    [reported] = [item for item in result.exceptions if item.code == REPORTED[name]]
    assert reported.source_row_ids[0].startswith(f"2B:{name}:") and reported.source_amount == 0
    assert result.source_total == result.matched_total + result.exception_total


def test_gstr2b_from_before_ims_with_one_row_per_rate():
    workbook = fx.gstr2b_workbook()
    for row in workbook["ITC Available"].iter_rows():
        for cell in row:
            if isinstance(cell.value, str):
                cell.value = cell.value.replace(" (IMS)", "")
    sheet = workbook["B2B"]
    sheet["T5"] = "Rate(%)"  # stands in for the IRN column, which older files lack
    first = [cell.value for cell in sheet[7]]
    last = sheet.max_row + 1
    for column, value in enumerate(first, start=1):
        sheet.cell(last, column).value = value
    for column in (9, 10):  # split taxable value and IGST of the first invoice over two rate rows
        sheet.cell(7, column).value = first[column - 1] / 4
        sheet.cell(last, column).value = first[column - 1] * 3 / 4

    rows, _, _, meta, _ = _parse_2b(workbook)

    [invoice] = [row for row in rows if row["invoice_number"] == first[2]]
    assert (_money(invoice["taxable_amount"]), _money(invoice["igst"]), _money(invoice["invoice_value"])) == (Decimal(str(first[8])), Decimal(str(first[9])), Decimal(str(first[5])))
    assert meta["sections"]["B2B"] == 10


def test_a_changed_header_on_an_empty_sheet_does_not_block_the_file():
    workbook = fx.gstr2b_workbook()
    workbook["ISD"]["A5"] = "Something else"
    _parse_2b(workbook)

    _add_row(workbook, "ISD")
    with pytest.raises(ValueError, match="'ISD' is missing expected columns for: gstin"):
        _parse_2b(workbook)


def test_amended_notes_and_bills_of_entry_replace_their_originals():
    def row(row_id, section, number, **extra):
        return {"row_id": row_id, "section": section, "gstin": "G1", "invoice_number": number, "invoice_date": "01/01/2026", **extra}

    january = [row("i", "B2B", "7"), row("n", "B2B-CDNR", "7"), row("b", "IMPG", "7", port_code="INDEL4"), row("p", "IMPG", "7", port_code="INBOM4"), row("r", "B2B-CDNR(Rejected)", "8")]
    february = [
        row("na", "B2B-CDNRA", "7A", original_invoice_number="7", original_invoice_date="01/01/2026"),
        row("ba", "IMPGA", "7", port_code="INDEL4"),
        row("ra", "B2BA(Rejected)", "7B", original_invoice_number="7", original_invoice_date="01/01/2026", report_as="AMENDMENT_REJECTED"),
        row("rn", "B2B-CDNRA", "8", original_invoice_number="8", original_invoice_date="01/01/2026"),
    ]
    mark_amended_invoices([({"source_family": "gstr2b_portal", "tax_period": month, "financial_year": "2025-26"}, rows) for month, rows in (("January", january), ("February", february))])

    # Invoice 7 stays: its amendment was rejected, and note 7 and the other port's bill of entry only share its number.
    assert {r["row_id"]: r["superseded_by_row"] for r in (*january, *february) if "superseded_by_row" in r} == {"n": "na", "b": "ba", "r": "rn"}


def test_a_later_amendment_replaces_the_invoice_and_any_earlier_amendment():
    def row(row_id, section, number, original=None, gstin="G1", document_type="Invoice"):
        extra = {"original_invoice_number": original, "original_invoice_date": "01/01/2026"} if original else {}
        return {"row_id": row_id, "section": section, "gstin": gstin, "document_type": document_type, "invoice_number": number, "invoice_date": "01/01/2026", **extra}

    def month(name, *rows):
        return {"source_family": "gstr2b_portal", "tax_period": name, "financial_year": "2025-26"}, list(rows)

    dec = month("December", row("d1", "B2B", "A"), row("d2", "B2B", "A", gstin="G2"), row("d3", "B2B-CDNR", "A", document_type="Credit Note"))
    jan = month("January", row("j1", "B2BA", "B", original="A"))
    feb = month("February", row("f1", "B2BA", "C", original="A"))
    mark_amended_invoices([feb, jan, dec])  # upload order must not matter

    assert {r["row_id"]: r["superseded_by_row"] for _, rows in (dec, jan, feb) for r in rows if "superseded_by_row" in r} == {"d1": "j1", "j1": "f1"}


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
    assert len(result.matches) == 9  # includes both "INV-001" invoices, told apart by supplier GSTIN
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


def _pdf_text(content):
    from pypdf import PdfReader

    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(content)).pages)


def test_gstr3b_ecommerce_and_other_itc_tables_are_read_when_the_form_has_them():
    text = _pdf_text(fx.gstr3b_pdf())
    summary = gst_returns.parse_gstr3b_text(text)
    assert summary["tables"]["3.1.1(i)"] == {"taxable_value": "0.00", **{h: "0.00" for h in HEADS}}
    assert summary["tables"]["4D(1)"] == summary["tables"]["4D(2)"] == {h: "0.00" for h in HEADS}
    assert summary["not_read"] == ["3.1.1(ii)", "3.2", "5", "5.1", "6.1"]

    seller = "(ii) Taxable supplies made by registered person through electronic commerce operator, on which electronic commerce operator is required to pay tax u/s 9(5) [to be furnished by the registered person making supplies through electronic commerce operator] 5,000.00 - - - -"
    filled = gst_returns.parse_gstr3b_text(text.replace("3.2 Out of", seller + "\n3.2 Out of"))
    assert filled["tables"]["3.1.1(ii)"] == {"taxable_value": "5000.00", **dict.fromkeys(HEADS)}
    assert filled["not_read"] == ["3.2", "5", "5.1", "6.1"]


def test_gstr1_amendment_tables_are_added_up_and_unread_tables_with_amounts_are_named():
    text = _pdf_text(fx.gstr1_pdf())
    plain = gst_returns.parse_gstr1_text(text)
    assert plain["tables"]["9A"] == {"value": "0.00", **{h: "0.00" for h in HEADS}} and plain["not_read"] == []

    extra = """9A - Amendment to inter-state supplies made to unregistered person in returns of earlier tax periods in table 5 - B2CL (Large)
Amended amount - Total 1 Invoice 9,000.00 1,620.00 0.00
Net differential amount (Amended - Original) -1,000.00 -180.00 0.00
11A(1), 11A(2) - Advances received for which invoice has not been issued
Total 1 Net Value 700.00 126.00 0.00 0.00 0.00
9B - Credit/Debit Notes (Registered)"""
    changed = text.replace("Net differential amount (Amended - Original) 0.00 0.00 0.00 0.00 0.00", "Net differential amount (Amended - Original) 5,000.00 0.00 450.00 450.00 0.00").replace("9B - Credit/Debit Notes (Registered)", extra)
    assert changed.count("Net differential amount") == 2
    summary = gst_returns.parse_gstr1_text(changed)

    assert summary["tables"]["9A"] == {"value": "4000.00", "igst": "-180.00", "cgst": "450.00", "sgst": "450.00", "cess": "0.00"}
    assert summary["not_read"] == ["11A"]
    assert {code: values for code, values in summary["tables"].items() if code != "9A"} == {code: values for code, values in plain["tables"].items() if code != "9A"}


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
    assert len(body["matches"]) == 9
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
    assert len(added.json()["matches"]) == 9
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
    assert len(body["matches"]) == 9 and body["exceptions"]

    rerun = client_post_run(headers, engagement_id, body["id"])
    assert rerun.status_code == 200 and len(rerun.json()["matches"]) == 9  # re-match reads both files


def test_import_matches_the_amendment_and_not_the_original_from_an_earlier_month():
    from test_reconciliation_api import _entity_and_engagement, _register

    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    # February amends January's INV-009 (books: 6000 + 12%) without changing its value, and has no other invoices.
    february = _amend(load_workbook(io.BytesIO(_2b_xlsx("February"))), original=("INV-009", "10/01/2026"), revised=("INV-009", "10/01/2026"), taxable=6000, cgst=360, summary_cgst=0)
    for name in ("B2B", "B2B-CDNR", "B2B(Rejected)"):
        for row in february[name].iter_rows(min_row=7):
            for cell in row:
                cell.value = None
    for row in february["ITC Available"].iter_rows(min_row=7, min_col=4, max_col=7):
        for cell in row:
            if type(cell).__name__ != "MergedCell":
                cell.value = 0
    output = io.BytesIO()
    february.save(output)

    response = _import(headers, engagement_id, [("files", ("2B_feb.xlsx", output.getvalue(), XLSX)), ("files", ("2B_jan.xlsx", _2b_xlsx(), XLSX))])
    assert response.status_code == 201, response.text
    body = response.json()
    rerun = client_post_run(headers, engagement_id, body["id"])
    assert rerun.status_code == 200, rerun.text
    for result in (body, rerun.json()):
        assert len(result["matches"]) == 9
        assert "F1:2B:B2BA:8" in {i for match in result["matches"] for i in match["source_row_ids"]}
        assert {e["code"] for e in result["exceptions"]} == set().union(*fx.PLANTED.values())  # the replaced original is not MISSING
    original = [r for s in body["sources"] if s["source_role"] == "statutory" for r in s["rows"] if r.get("superseded_by_row")]
    assert [(r["row_id"][:3], r["invoice_number"], r["superseded_by_row"]) for r in original] == [("F2:", "INV-009", "F1:2B:B2BA:8")]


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


PORTAL_NAME = f"012026_{fx.COMPANY['gstin']}_GSTR2B_14022026_1.xlsx"


def _2b_without_summaries(total_igst=None):
    workbook = load_workbook(io.BytesIO(fx.gstr2b_xlsx()))
    for name in ("Read me", "ITC Available", "ITC not available", "ITC Reversal", "ITC Rejected"):
        if name in workbook.sheetnames:
            del workbook[name]
    sheet = workbook["B2B"]
    column = next(cell.column for cell in sheet[6] if str(cell.value or "").startswith("Integrated Tax"))
    total = sum(float(sheet.cell(row, column).value or 0) for row in range(7, sheet.max_row + 1))
    sheet.cell(sheet.max_row + 1, column, total if total_igst is None else total_igst)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def test_2b_without_its_summary_sheets_is_read_and_says_what_was_not_checked():
    full, _, _, full_metadata, _ = parse_reconciliation_file("2b.xlsx", fx.gstr2b_xlsx())
    rows, _, _, metadata, _ = parse_reconciliation_file(PORTAL_NAME, _2b_without_summaries())
    assert [row["row_id"] for row in rows] == [row["row_id"] for row in full]
    assert {key: metadata[key] for key in ("financial_year", "tax_period", "gstin")} == {key: full_metadata[key] for key in ("financial_year", "tax_period", "gstin")}
    assert "not checked" in metadata["notes"][0] and "is a total added" in metadata["notes"][1]
    assert "notes" not in full_metadata


def test_2b_without_summary_sheets_needs_the_portal_file_name():
    with pytest.raises(ValueError, match="file name does not give the month and GSTIN"):
        parse_reconciliation_file("april.xlsx", _2b_without_summaries())


def test_an_added_total_that_does_not_agree_is_an_error():
    with pytest.raises(ValueError, match="sheet 'B2B' row"):
        parse_reconciliation_file(PORTAL_NAME, _2b_without_summaries(total_igst=1))


@pytest.mark.parametrize("headings", [("Doc Type", "DOCTYPE"), ("amount", "amount")])
def test_clashing_headings_are_named(headings):
    workbook, output = Workbook(), io.BytesIO()
    workbook.active.append(headings)
    workbook.active.append((1, 2))
    workbook.save(output)
    message = f"headers must be unique: '{headings[0]}' and '{headings[1]}' read as the same column"
    for name, content in (("other.xlsx", output.getvalue()), ("other.csv", (",".join(headings) + "\n1,2\n").encode())):
        with pytest.raises(ValueError, match=message):
            parse_reconciliation_file(name, content)
