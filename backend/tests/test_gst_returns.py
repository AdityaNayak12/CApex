import io
from decimal import Decimal

from openpyxl import load_workbook

from app.ingestion.tally_parser import parse_tally_xml
from tests import gst_fixtures as fx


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
