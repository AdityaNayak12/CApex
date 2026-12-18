"""Synthetic GST portal downloads and matching Tally books for one fictional company and month.

Every file comes from the same invoice list below, so the returns and the books agree
except for the differences listed in PLANTED. The GSTR-2B workbook layout is
fixtures/gst/gstr2b_layout.json, taken from a real portal download with every client
value removed; the PDF text follows the line structure pypdf extracts from real
GSTR-3B and GSTR-1 downloads.

Run `python -m tests.gst_fixtures OUT_DIR` from backend/ to write the files for manual testing.
"""

from __future__ import annotations

import io
import json
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from xml.sax.saxutils import escape

from openpyxl import Workbook
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from app.gstin import check_char

LAYOUT = Path(__file__).parent / "fixtures" / "gst" / "gstr2b_layout.json"
CENT = Decimal("0.01")
COMPANY_STATE = "09"
FY, MONTH, MONTH_LABEL, PERIOD_TAG = "2025-26", "January", "2026-01", "Jan'26"


def gstin(state: str, pan: str) -> str:
    base = f"{state}{pan}1Z"
    return base + check_char(base)


COMPANY = {"name": "ZENITH TEST ADVISORY PRIVATE LIMITED", "gstin": gstin(COMPANY_STATE, "AAACZ9999Z")}
SUPPLIERS = {
    "S1": ("NORTHWIND CLOUD SERVICES PRIVATE LIMITED", "Northwind Cloud", gstin("27", "AABCN1111N")),
    "S2": ("LOTUS OFFICE SUPPLIES", "Lotus Office Supplies", gstin("09", "AAFFL2222L")),
    "S3": ("BLUEPEAK ADVERTISING LLP", "Bluepeak Ads", gstin("06", "AAFFB3333B")),
    "S4": ("RIVERSIDE FACILITY MANAGEMENT PRIVATE LIMITED", "Riverside FM", gstin("09", "AABCR4444R")),
    "S5": ("ORBIT LEGAL ASSOCIATES", "Orbit Legal", gstin("07", "AAFFO5555O")),
    "S6": ("KESTREL TELECOM LIMITED", "Kestrel Telecom", gstin("09", "AABCK6666K")),
}
CUSTOMERS = {
    "C1": ("Harbor Fintech", gstin("09", "AABCH7777H")),
    "C2": ("Meridian Capital", gstin("27", "AABCM8888M")),
}

# (key, supplier, invoice number, day, taxable, rate %, extra)
# extra: rcm, irn, credit_note, rejected (IMS-rejected, in 2B only), only_2b, only_books,
# book_taxable (books carry a different taxable value), book_day (books carry another date).
PURCHASES = (
    ("P01", "S1", "NW/25-26/0412", 3, "50000.00", 18, {}),
    ("P02", "S1", "NW/25-26/0418", 17, "12500.00", 18, {}),
    ("P03", "S2", "INV-001", 5, "8400.00", 12, {}),
    ("P04", "S4", "INV-001", 8, "30000.00", 18, {}),
    ("P05", "S3", "BPA-7781", 12, "75000.00", 18, {"irn": True}),
    ("P06", "S6", "KT-JAN-26-5521", 20, "4999.00", 18, {"irn": True}),
    ("P07", "S5", "OLA/112", 22, "40000.00", 18, {"rcm": True}),
    ("P08", "S4", "INV-002", 25, "15000.00", 18, {"book_taxable": "15500.00"}),
    ("P09", "S2", "INV-014", 28, "2600.00", 5, {"only_2b": True}),
    ("P10", "S6", "KT-JAN-26-5590", 29, "1299.00", 18, {"only_books": True}),
    ("P11", "S3", "BPA-CN-09", 26, "5000.00", 18, {"credit_note": True}),
    ("P12", "S1", "NW/25-26/0399", 2, "9000.00", 18, {"rejected": True, "only_2b": True}),
    ("P13", "S2", "INV-009", 10, "6000.00", 12, {"book_day": 11}),  # matches: dates only have to fall in the year
)
# What the 2B-vs-books reconciliation must report, by purchase key.
PLANTED = {
    "P08": {"TAXABLE_MISMATCH", "TAX_MISMATCH", "AMOUNT_MISMATCH"},
    "P09": {"MISSING"},
    "P12": {"MISSING"},
    "P10": {"EXTRA_BOOK_ROW"},
}
SALES_B2B = (("S-1001", "C1", 6, "120000.00", 18), ("S-1002", "C2", 19, "80000.00", 18))
SALES_B2CS = (("intra", "300000.00", 18), ("inter", "150000.00", 18))
SALES_EXEMPT = Decimal("2500000.00")
REVERSAL_SHARE = Decimal("0.5")  # rule 42/43 reversal for a mostly-exempt business


def _d(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def _taxes(taxable: Decimal, rate: int, counterparty_gstin: str | None, inter: bool | None = None) -> dict[str, Decimal]:
    inter = (counterparty_gstin or "")[:2] != COMPANY_STATE if inter is None else inter
    if inter:
        return {"igst": _d(taxable * rate / 100), "cgst": _d(0), "sgst": _d(0), "cess": _d(0)}
    half = _d(taxable * rate / 200)
    return {"igst": _d(0), "cgst": half, "sgst": half, "cess": _d(0)}


def _date(day: int) -> str:
    return f"{day:02d}/01/2026"


def purchase_rows() -> list[dict]:
    """One row per purchase document with both the 2B view and the books view."""
    rows = []
    for key, supplier, number, day, taxable, rate, extra in PURCHASES:
        legal, ledger, supplier_gstin = SUPPLIERS[supplier]
        amount = _d(taxable)
        taxes = _taxes(amount, rate, supplier_gstin)
        book_amount = _d(extra.get("book_taxable", taxable))
        book_taxes = _taxes(book_amount, rate, supplier_gstin)
        rows.append({
            **extra,
            "key": key, "supplier": supplier, "legal_name": legal, "ledger": ledger, "gstin": supplier_gstin,
            "number": number, "date": _date(day), "book_date": _date(extra.get("book_day", day)), "rate": rate,
            "taxable": amount, **taxes, "value": amount + sum(taxes.values()),
            "book_taxable": book_amount, "book_taxes": book_taxes, "book_value": book_amount + sum(book_taxes.values()),
        })
    return rows


def _sum(rows, field) -> Decimal:
    return sum((row[field] for row in rows), Decimal("0"))


def _heads(rows) -> dict[str, Decimal]:
    return {head: _sum(rows, head) for head in ("igst", "cgst", "sgst", "cess")}


def figures() -> dict:
    """The return-level numbers every file must agree on."""
    rows = purchase_rows()
    in_2b = [row for row in rows if not row.get("only_books")]
    invoices = [row for row in in_2b if not row.get("credit_note") and not row.get("rejected")]
    eligible = _heads([row for row in invoices if not row.get("rcm")])
    rcm_rows = [row for row in invoices if row.get("rcm")]
    rcm = _heads(rcm_rows)
    credit_notes = _heads([row for row in in_2b if row.get("credit_note")])
    all_other = {head: eligible[head] - credit_notes[head] for head in eligible}
    itc_total = {head: all_other[head] + rcm[head] for head in eligible}
    reversed_ = {head: _d(itc_total[head] * REVERSAL_SHARE) for head in eligible}

    b2b_sales = []
    for number, customer, day, taxable, rate in SALES_B2B:
        name, customer_gstin = CUSTOMERS[customer]
        amount = _d(taxable)
        b2b_sales.append({"number": number, "customer": name, "gstin": customer_gstin, "date": _date(day), "taxable": amount, **_taxes(amount, rate, customer_gstin)})
    b2cs = [{"kind": kind, "taxable": _d(taxable), **_taxes(_d(taxable), rate, None, inter=kind == "inter")} for kind, taxable, rate in SALES_B2CS]
    outward = {"taxable_value": _sum(b2b_sales, "taxable") + _sum(b2cs, "taxable"), **{h: _heads(b2b_sales)[h] + _heads(b2cs)[h] for h in eligible}}
    return {
        "itc_b2b_ims": eligible, "itc_rcm": rcm, "itc_credit_notes": credit_notes,
        "gstr3b": {
            "3.1(a)": outward,
            "3.1(c)": {"taxable_value": SALES_EXEMPT},
            "3.1(d)": {"taxable_value": _sum(rcm_rows, "taxable"), **rcm},
            "4A(3)": rcm, "4A(5)": all_other, "4B(1)": reversed_,
            "4C": {head: itc_total[head] - reversed_[head] for head in eligible},
        },
        "b2b_sales": b2b_sales, "b2cs": b2cs,
        "gstr1": {
            "4A": {"records": len(b2b_sales), "value": _sum(b2b_sales, "taxable"), **_heads(b2b_sales)},
            "7": {"records": len(b2cs), "value": _sum(b2cs, "taxable"), **_heads(b2cs)},
            "8": {"value": SALES_EXEMPT, "exempted": SALES_EXEMPT},
        },
    }


# GSTR-2B Excel -------------------------------------------------------------------

def _b2b_row(row) -> list:
    return [row["gstin"], row["legal_name"], row["number"], "Regular", row["date"], float(row["value"]), "Uttar Pradesh",
            "Yes" if row.get("rcm") else "No", float(row["taxable"]), float(row["igst"]), float(row["cgst"]), float(row["sgst"]),
            float(row["cess"]), PERIOD_TAG, "11/02/2026", "Yes", None, "100%",
            "E-Invoice" if row.get("irn") else None, ("ab" * 32) if row.get("irn") else None, row["date"] if row.get("irn") else None]


def _cdnr_row(row) -> list:
    return [row["gstin"], row["legal_name"], row["number"], "Credit Note", "Regular", row["date"], float(row["value"]), "Uttar Pradesh", "No",
            float(row["taxable"]), float(row["igst"]), float(row["cgst"]), float(row["sgst"]), float(row["cess"]),
            None, None, None, None, None, None, PERIOD_TAG, "11/02/2026", "Yes", None, "100%", None, None, None]


def _rejected_row(row) -> list:
    return [row["gstin"], row["legal_name"], row["number"], "Regular", row["date"], float(row["value"]), "Uttar Pradesh",
            float(row["taxable"]), float(row["igst"]), float(row["cgst"]), float(row["sgst"]), float(row["cess"]),
            "Goods or services not received", PERIOD_TAG, "11/02/2026", "100%", None, None, None]


def gstr2b_workbook() -> Workbook:
    spec = json.loads(LAYOUT.read_text())
    rows = [row for row in purchase_rows() if not row.get("only_books")]
    fig = figures()
    summary_values = {
        ("ITC Available", "b2binvoicesims"): fig["itc_b2b_ims"],
        ("ITC Available", "allotheritcsuppliesfromregisteredpersonsotherthanreversechargeims"): fig["itc_b2b_ims"],
        ("ITC Available", "b2binvoices"): fig["itc_rcm"],
        ("ITC Available", "inwardsuppliesliableforreversecharge"): fig["itc_rcm"],
        ("ITC Available", "b2bcreditnotesims"): fig["itc_credit_notes"],
        ("ITC Available", "others"): fig["itc_credit_notes"],
    }
    detail = {
        "B2B": [_b2b_row(r) for r in rows if not (r.get("credit_note") or r.get("rejected"))],
        "B2B-CDNR": [_cdnr_row(r) for r in rows if r.get("credit_note")],
        "B2B(Rejected)": [_rejected_row(r) for r in rows if r.get("rejected")],
    }
    read_me = {"Financial Year": FY, "Tax Period": MONTH, "GSTIN": COMPANY["gstin"], "Legal Name": COMPANY["name"], "Trade Name (if any)": COMPANY["name"]}

    workbook = Workbook()
    workbook.remove(workbook.active)
    for sheet_spec in spec:
        sheet = workbook.create_sheet(sheet_spec["title"])
        for r, values in enumerate(sheet_spec["header"], start=1):
            for c, value in enumerate(values, start=1):
                if value not in (None, ""):
                    sheet.cell(r, c, value)
            if sheet_spec["title"] == "Read me" and values and values[0] in read_me:
                sheet.cell(r, 3, read_me[values[0]])
        for merged in sheet_spec["merged"]:
            sheet.merge_cells(merged)
        for column, width in sheet_spec["widths"].items():
            sheet.column_dimensions[column].width = width
        start = len(sheet_spec["header"]) + 1
        for offset, values in enumerate(sheet_spec["summary_rows"]):
            if not values:
                continue
            values = list(values)
            if values[1] and not str(values[0] or "").startswith("Part"):
                key = "".join(ch for ch in str(values[1]).lower() if ch.isalnum())
                amounts = summary_values.get((sheet_spec["title"], key), {})
                values[3:7] = [float(amounts.get(head, 0)) for head in ("igst", "cgst", "sgst", "cess")]
            for c, value in enumerate(values, start=1):
                if value not in (None, ""):
                    sheet.cell(start + offset, c, value)
        for offset, values in enumerate(detail.get(sheet_spec["title"], [])):
            for c, value in enumerate(values, start=1):
                if value not in (None, ""):
                    sheet.cell(start + offset, c, value)
    return workbook


def gstr2b_xlsx() -> bytes:
    output = io.BytesIO()
    gstr2b_workbook().save(output)
    return output.getvalue()


# Books: purchase register and Tally XML -------------------------------------------

def purchase_register_xlsx() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    headers = ["voucher_number", "invoice_number", "invoice_date", "gstin", "vendor", "document_type", "taxable_amount", "igst", "cgst", "sgst", "cess", "tax_amount", "total_amount"]
    sheet.append(headers)
    for index, row in enumerate(r for r in purchase_rows() if not r.get("only_2b")):
        taxes = row["book_taxes"]
        sheet.append([f"PUR-{index + 1:04d}", row["number"], row["book_date"], row["gstin"], row["ledger"], "Credit Note" if row.get("credit_note") else "Invoice",
                      float(row["book_taxable"]), *(float(taxes[h]) for h in ("igst", "cgst", "sgst", "cess")), float(sum(taxes.values())), float(row["book_value"])])
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def _entry(ledger: str, debit: Decimal) -> str:
    # Tally convention: debits are negative with ISDEEMEDPOSITIVE Yes.
    positive = debit > 0
    return (f"<ALLLEDGERENTRIES.LIST><LEDGERNAME>{escape(ledger)}</LEDGERNAME><ISDEEMEDPOSITIVE>{'Yes' if positive else 'No'}</ISDEEMEDPOSITIVE>"
            f"<AMOUNT>{-debit:.2f}</AMOUNT></ALLLEDGERENTRIES.LIST>")


def _voucher(kind: str, day: str, number: str, narration: str, entries: list[tuple[str, Decimal]], party: tuple | None = None) -> str:
    assert sum(amount for _, amount in entries) == 0, number
    tally_date = "2026" + day[3:5] + day[:2]
    extra = ""
    if party:
        ledger, party_gstin, reference, reference_date = party
        extra = (f"<PARTYLEDGERNAME>{escape(ledger)}</PARTYLEDGERNAME><PARTYGSTIN>{party_gstin}</PARTYGSTIN>"
                 f"<REFERENCE>{escape(reference)}</REFERENCE><REFERENCEDATE>{'2026' + reference_date[3:5] + reference_date[:2]}</REFERENCEDATE>")
    body = "".join(_entry(ledger, amount) for ledger, amount in entries if amount)
    return (f'<TALLYMESSAGE><VOUCHER VCHTYPE="{kind}"><DATE>{tally_date}</DATE><VOUCHERNUMBER>{escape(number)}</VOUCHERNUMBER>'
            f"<NARRATION>{escape(narration)}</NARRATION>{extra}{body}</VOUCHER></TALLYMESSAGE>")


def _ledger(name: str, parent: str, closing: Decimal, party_gstin: str | None = None) -> str:
    # Opening is nil, so the closing balance (debit positive, as the upload reads it) is the month's net movement.
    gst = f"<PARTYGSTIN>{party_gstin}</PARTYGSTIN>" if party_gstin else ""
    return (f'<TALLYMESSAGE><LEDGER NAME="{escape(name)}"><PARENT>{escape(parent)}</PARENT><OPENINGBALANCE>0.00</OPENINGBALANCE>'
            f"<CLOSINGBALANCE>{closing:.2f}</CLOSINGBALANCE>{gst}</LEDGER></TALLYMESSAGE>")


INPUT = {"igst": "Input IGST", "cgst": "Input CGST", "sgst": "Input SGST"}
OUTPUT = {"igst": "Output IGST", "cgst": "Output CGST", "sgst": "Output SGST"}


def tally_xml() -> bytes:
    fig = figures()
    vouchers, balances = [], {}

    def add(*args, **kwargs) -> None:
        for ledger, amount in args[4]:
            balances[ledger] = balances.get(ledger, Decimal("0")) + amount
        vouchers.append(_voucher(*args, **kwargs))

    for index, row in enumerate(r for r in purchase_rows() if not r.get("only_2b")):
        taxes, number = row["book_taxes"], f"PUR-{index + 1:04d}"
        party = (row["ledger"], row["gstin"], row["number"], row["book_date"])
        tax_entries = [(INPUT[h], taxes[h]) for h in INPUT]
        if row.get("credit_note"):
            entries = [(row["ledger"], row["book_value"]), ("Professional and Service Charges", -row["book_taxable"]), *[(l, -a) for l, a in tax_entries]]
            add("Debit Note", row["book_date"], number, f"Credit note {row['number']} from {row['ledger']}", entries, party)
        elif row.get("rcm"):
            add("Purchase", row["book_date"], number, f"RCM purchase {row['number']}", [("Professional and Service Charges", row["book_taxable"]), (row["ledger"], -row["book_taxable"])], party)
            add("Journal", row["book_date"], number + "-RCM", "RCM liability and credit", [(INPUT["igst"], taxes["igst"]), ("RCM Payable IGST", -taxes["igst"])])
        else:
            entries = [("Professional and Service Charges", row["book_taxable"]), *tax_entries, (row["ledger"], -row["book_value"])]
            add("Purchase", row["book_date"], number, f"Purchase {row['number']} from {row['ledger']}", entries, party)
    for sale in fig["b2b_sales"]:
        total = sale["taxable"] + sum(sale[h] for h in OUTPUT)
        entries = [(sale["customer"], total), ("Advisory Fees - Taxable", -sale["taxable"]), *[(OUTPUT[h], -sale[h]) for h in OUTPUT]]
        add("Sales", sale["date"], sale["number"], f"Advisory fees to {sale['customer']}", entries, (sale["customer"], sale["gstin"], sale["number"], sale["date"]))
    for index, sale in enumerate(fig["b2cs"]):
        total = sale["taxable"] + sum(sale[h] for h in OUTPUT)
        entries = [("Cash Sales", total), ("Advisory Fees - Taxable", -sale["taxable"]), *[(OUTPUT[h], -sale[h]) for h in OUTPUT]]
        add("Sales", "31/01/2026", f"B2C-{index + 1:03d}", f"B2C {sale['kind']}-state summary", entries)
    add("Sales", "31/01/2026", "EX-001", "Exempt interest income", [("Cash Sales", SALES_EXEMPT), ("Interest Income - Exempt", -SALES_EXEMPT)])
    reversal = fig["gstr3b"]["4B(1)"]
    add("Journal", "31/01/2026", "JV-REV-01", "ITC reversal under rule 42",
        [("ITC Reversal - Rule 42", sum(reversal[h] for h in INPUT)), *[(INPUT[h], -reversal[h]) for h in INPUT]])
    bal = lambda name: balances.get(name, Decimal("0"))  # noqa: E731
    ledgers = [_ledger(ledger, "Sundry Creditors", bal(ledger), g) for _, ledger, g in SUPPLIERS.values()]
    ledgers += [_ledger(name, "Sundry Debtors", bal(name), g) for name, g in CUSTOMERS.values()]
    ledgers += [_ledger(name, "Duties & Taxes", bal(name)) for name in (*INPUT.values(), *OUTPUT.values(), "RCM Payable IGST")]
    ledgers += [_ledger(name, parent, bal(name)) for name, parent in (
        ("Professional and Service Charges", "Indirect Expenses"), ("ITC Reversal - Rule 42", "Indirect Expenses"),
        ("Advisory Fees - Taxable", "Sales Accounts"), ("Interest Income - Exempt", "Sales Accounts"),
        ("Cash Sales", "Sundry Debtors"), ("HDFC Bank", "Bank Accounts"))]
    declared = "".join(ledgers)
    assert all(f'NAME="{escape(name)}"' in declared for name in balances), "a voucher posts to an undeclared ledger"
    xml = ("<ENVELOPE><BODY><IMPORTDATA><REQUESTDESC><REPORTNAME>All Ledger Entries</REPORTNAME></REQUESTDESC><REQUESTDATA>"
           f"<COMPANY><RENAME>{escape(COMPANY['name'])}</RENAME><BOOKSFROM>20250401</BOOKSFROM><BOOKSTO>20260331</BOOKSTO></COMPANY>"
           + "".join(ledgers) + "".join(vouchers) + "</REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>")
    return xml.encode()


# GSTR-3B and GSTR-1 PDFs ------------------------------------------------------------

def _plain(value: Decimal | None) -> str:
    return "-" if value is None else f"{value:.2f}"


def _indian(value: Decimal) -> str:
    whole, fraction = f"{abs(value):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    text = ",".join([g for g in [head, *groups] if g] + [tail]) if head or groups else tail
    return ("-" if value < 0 else "") + text + "." + fraction


def _pdf(lines: list[str]) -> bytes:
    output = io.BytesIO()
    pdf = canvas.Canvas(output, pagesize=A4)
    y = 800
    for line in lines:
        if line == "<page>":
            pdf.showPage()
            y = 800
            continue
        pdf.setFont("Helvetica", 7)
        pdf.drawString(30, y, line)
        y -= 11
        if y < 40:
            pdf.showPage()
            y = 800
    pdf.save()
    return output.getvalue()


def _row4(values: dict) -> str:
    return " ".join(_plain(values.get(h, Decimal("0"))) for h in ("igst", "cgst", "sgst", "cess"))


def gstr3b_pdf() -> bytes:
    g = figures()["gstr3b"]
    zero = {h: Decimal("0") for h in ("igst", "cgst", "sgst", "cess")}
    a = g["3.1(a)"]
    d = g["3.1(d)"]
    lines = [
        "Form GSTR-3B", "[See rule 61(5)]", f"Year {FY}", f"Period {MONTH}", f"GSTIN of the supplier {COMPANY['gstin']}",
        f"2(a). Legal name of the registered person {COMPANY['name']}", f"2(b). Trade name, if any {COMPANY['name']}",
        "2(c). ARN AB0901260000001", "2(d). Date of ARN 18/02/2026", "(Amount in Rs. for all tables)",
        "3.1 Details of Outward supplies and inward supplies liable to reverse charge (other than those covered by Table 3.1.1)",
        "Nature of Supplies Total taxable ", "value", "Integrated ", "tax", "Central ", "tax", "State/UT ", "tax", "Cess",
        "(a) Outward taxable supplies (other than zero rated, nil rated and ", "exempted)",
        f"{_plain(a['taxable_value'])} {_row4(a)}",
        "(b) Outward taxable supplies (zero rated) 0.00 0.00 - - 0.00",
        f"(c ) Other outward supplies (nil rated, exempted) {_plain(g['3.1(c)']['taxable_value'])} - - - -",
        f"(d) Inward supplies (liable to reverse charge) {_plain(d['taxable_value'])} {_row4(d)}",
        "(e) Non-GST outward supplies 0.00 - - - -",
        "3.1.1 Details of Supplies notified under section 9(5) of the CGST Act, 2017 and corresponding provisions in IGST/UTGST/", "SGST Acts",
        "(i) Taxable supplies on which electronic commerce operator pays tax u/s 9(5) [to ", "be furnished by electronic commerce operator]",
        "0.00 0.00 0.00 0.00 0.00",
        "3.2 Out of supplies made in 3.1 (a) and 3.1.1 (i) above, details of inter-state supplies made",
        "<page>",
        "4.  Eligible ITC", "Details Integrated tax Central tax State/UT tax Cess", "A. ITC Available (whether in full or part)",
        f"(1) Import of goods {_row4(zero)}", f"(2) Import of services {_row4(zero)}",
        f"(3) Inward supplies liable to reverse charge (other than 1 & 2 above) {_row4(g['4A(3)'])}", "  FILED ",
        f"(4) Inward supplies from ISD {_row4(zero)}", f"(5) All other ITC {_row4(g['4A(5)'])}",
        "B. ITC Reversed", f"(1) As per rules 38,42 & 43 of CGST Rules and section 17(5) {_row4(g['4B(1)'])}", f"(2) Others {_row4(zero)}",
        f"C. Net ITC available (A-B) {_row4(g['4C'])}", f"(D) Other Details {_row4(zero)}",
        "(1) ITC reclaimed which was reversed under Table 4(B)(2) in earlier tax ", "period", _row4(zero),
        f"(2) Ineligible ITC under section 16(4) & ITC restricted due to PoS rules {_row4(zero)}",
        "5  Values of exempt, nil-rated and non-GST inward supplies", "Verification:", "Date: 18/02/2026 Name of Authorized Signatory", "TEST SIGNATORY", "  FILED ",
    ]
    return _pdf(lines)


def gstr1_pdf() -> bytes:
    fig = figures()["gstr1"]
    b2b, b2cs, exempt = fig["4A"], fig["7"], fig["8"]
    zero5 = "0.00 0.00 0.00 0.00 0.00"

    def five(section):
        return " ".join(_indian(section[k]) for k in ("value", "igst", "cgst", "sgst", "cess"))

    liability = {k: b2b[k] + b2cs[k] for k in ("value", "igst", "cgst", "sgst", "cess")}
    liability["value"] += exempt["value"]
    noise = ["IP Address: 192.0.2.10", "  FINAL  ", "Description No. of records Document Type Value (Rs.) Integrated Tax (Rs.) Central Tax (Rs.) State/UT Tax (Rs.) Cess (Rs.)"]
    lines = [
        "FORM GSTR-1", "[See rule 59(1)]", "Details of outward supplies of goods or services", f"Financial year {FY}", f"Tax period {MONTH}",
        f"1 GSTIN {COMPANY['gstin']}", f"2 (a) Legal name of the registered person {COMPANY['name']}", f"(b) Trade name if any {COMPANY['name']}",
        "(c) ARN AA0901260000002", "(d) ARN date 10/02/2026", noise[2],
        "4A - Taxable outward supplies made to registered persons (other than reverse charge supplies) including supplies made through e-commerce operator attracting TCS - B2B Regular",
        f"Total {b2b['records']} Invoice {five(b2b)}",
        "4B - Taxable outward supplies made to registered persons attracting tax on reverse charge - B2B Reverse charge", f"Total 0 Invoice {zero5}",
        "5 - Taxable outward inter-state supplies made to unregistered persons (where invoice value is more than Rs. 1 lakh) including supplies made through e-commerce operator, rate wise - B2CL (Large)",
        "Total 0 Invoice 0.00 0.00 0.00",
        "6A – Exports (with/without payment)", "Total 0 Invoice 0.00 0.00 0.00", "-  EXPWP 0 Invoice 0.00 0.00 0.00", "-  EXPWOP 0 Invoice 0.00",
        "6B - Supplies made to SEZ unit or SEZ developer - SEZWP/SEZWOP", "Total 0 Invoice 0.00 0.00 0.00", "-  SEZWP 0 Invoice 0.00 0.00 0.00", "-  SEZWOP 0 Invoice 0.00",
        "6C - Deemed Exports – DE", f"Total 0 Invoice {zero5}",
        "7- Taxable supplies (Net of debit and credit notes) to unregistered persons (other than the supplies covered in Table 5) including supplies made through e-commerce operator attracting TCS - B2CS (Others)",
        "<page>", *noise,
        f"Total {b2cs['records']} Net Value {five(b2cs)}",
        "8 - Nil rated, exempted and non GST outward supplies", f"Total {_indian(exempt['value'])}",
        "-  Nil 0.00", f"-  Exempted {_indian(exempt['exempted'])}", "-  Non-GST 0.00", " ",
        "9A - Amendment to taxable outward supplies made to registered person in returns of earlier tax periods in table 4 - B2B Regular",
        f"Amended amount - Total 0 Invoice {zero5}", f"Net differential amount (Amended - Original) {zero5}",
        "9B - Credit/Debit Notes (Registered) – CDNR", "<page>", *noise,
        f"Total - Net off debit/credit notes (Debit notes - Credit notes) 0 Note {zero5}",
        "Credit / Debit notes issued to registered person for taxable outward supplies in table 4 other than table 6 - B2B Regular",
        f"Net Total (Debit notes – Credit notes) 0 Note {zero5}",
        "9B - Credit/Debit Notes (Unregistered) – CDNUR", "Total - Net off debit/credit notes (Debit notes - Credit notes) 0 Note 0.00 0.00 0.00",
        "-  B2CL 0 Note 0.00 0.00 0.00",
        "12 - HSN-wise summary of outward supplies", f"Total 2 NA {five(liability)}",
        "13 - Documents issued", "Net issued documents 5 All Documents",
        f"Total Liability (Outward supplies other than Reverse charge) {five(liability)}",
        "Verification:", "Date: 10/02/2026", "Name of Authorized Signatory", "TEST SIGNATORY", *noise[:2],
    ]
    return _pdf(lines)


def write_all(out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "GSTR2B_synthetic_012026.xlsx": gstr2b_xlsx(),
        "GSTR3B_synthetic_012026.pdf": gstr3b_pdf(),
        "GSTR1_synthetic_012026.pdf": gstr1_pdf(),
        "purchase_register_synthetic_012026.xlsx": purchase_register_xlsx(),
        "tally_synthetic_012026.xml": tally_xml(),
    }
    paths = []
    for name, content in files.items():
        path = out_dir / name
        path.write_bytes(content)
        paths.append(path)
    return paths


if __name__ == "__main__":
    for written in write_all(Path(sys.argv[1] if len(sys.argv) > 1 else "gst_synthetic")):
        print(written)
