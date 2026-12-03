import io
from collections import defaultdict
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from app.audit.reconciliations import parse_reconciliation_file
from app.ingestion.tally_parser import parse_tally_xml
from tests import gst_fixtures as fx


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
