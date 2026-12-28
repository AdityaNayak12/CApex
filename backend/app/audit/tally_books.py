"""Books side of a reconciliation built from the imported Tally vouchers, so no register file is needed.

Entries are dicts: {id, posting_date, document_date, source_document_id, document_type,
lines: [{id, ledger_account_id, amount, meta}]}, with amount signed (debit positive).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Iterable, Mapping

from app.ais.service import gst_ledger_ids, party_ledger_ids
from app.rules.account_groups import account_in_group

ZERO = Decimal("0")
CENT = Decimal("0.01")
CASH_BANK_GROUPS = ("Bank Accounts", "Cash-in-hand", "Bank OD A/c")
REVENUE_GROUPS = ("Sales Accounts", "Direct Incomes", "Indirect Incomes")
RECEIVABLE_GROUPS = ("Loans & Advances (Asset)", "Current Assets", "Deposits (Asset)")
HEADS = ("igst", "cgst", "sgst", "cess")
_HEAD_NAMES = (("igst", "igst"), ("cgst", "cgst"), ("sgst", "sgst"), ("sgst", "utgst"), ("cess", "cess"))

# Kinds whose books side can come from Tally, and the file name the books source is stored under.
BOOK_NAMES = {
    "gst_2b_purchases": "Purchase register (Tally).json",
    "gstr1_sales": "Sales register (Tally).json",
    "gstr3b_books": "GST figures (Tally).json",
    "tds_26as": "TDS receivable (Tally).json",
    "tds_deductor_deductee": "TDS deductions (Tally).json",
}
SUMMARY_NAMES = {"gstr1_sales": "GSTR-1 figures (Tally).json", "gstr3b_books": "GSTR-3B figures (Tally).json"}
EMPTY = {
    "gst_2b_purchases": "No purchase vouchers with input GST",
    "gstr1_sales": "No sales vouchers with output GST",
    "gstr3b_books": "No vouchers with GST",
    "tds_26as": "No TDS receivable entries",
    "tds_deductor_deductee": "No TDS deducted on parties",
}


def _get(item: Any, key: str) -> Any:
    return item.get(key) if isinstance(item, dict) else getattr(item, key, None)


def _head(name: str) -> str:
    """GST head from a ledger name ("Input CGST @9%" -> cgst); a plain "GST" ledger has no head."""
    text = name.lower()
    return next((head for head, word in _HEAD_NAMES if word in text), "gst")


def is_tds_receivable(account: Any) -> bool:
    """Customer-deducted TDS sits in an asset ledger named for TDS; the TDS payable duty ledger is excluded."""
    details = _get(account, "tax_details") or {}
    return "tds" in str(_get(account, "name")).casefold() and str(details.get("tax_type") or "").upper() != "TDS" and account_in_group(account, *RECEIVABLE_GROUPS)


@dataclass
class Ledgers:
    by_id: dict[int, Any]
    gst_head: dict[int, str] = field(default_factory=dict)
    party: set[int] = field(default_factory=set)
    cash_bank: set[int] = field(default_factory=set)
    revenue: set[int] = field(default_factory=set)
    sales: set[int] = field(default_factory=set)
    gst_input: set[int] = field(default_factory=set)
    tds_payable: set[int] = field(default_factory=set)
    tds_receivable: set[int] = field(default_factory=set)

    def name(self, ledger_id: int) -> str:
        return str(_get(self.by_id[ledger_id], "name"))

    def tax(self, ledger_id: int) -> Mapping[str, Any]:
        return _get(self.by_id[ledger_id], "tax_details") or {}

    def trigger_ids(self, kind: str) -> set[int]:
        """Ledgers a voucher must touch to matter for this kind."""
        if kind == "tds_26as":
            return self.tds_receivable
        if kind == "tds_deductor_deductee":
            return self.tds_payable
        if kind == "gst_2b_purchases":  # reverse-charge purchases carry no GST line, only a registered supplier
            return set(self.gst_head) | {i for i in self.party if self.tax(i).get("gstin")}
        if kind in ("gstr1_sales", "gstr3b_books"):
            return set(self.gst_head) | self.sales  # sales without GST count too
        return set(self.gst_head)


def classify(ledgers: Iterable[Any]) -> Ledgers:
    ledgers = list(ledgers)
    out = Ledgers(by_id={_get(l, "id"): l for l in ledgers})
    out.gst_head = {i: _head(out.name(i)) for i in gst_ledger_ids(ledgers)}
    out.party = party_ledger_ids(ledgers)
    # Input ledgers by name ("Input CGST", "ITC IGST"); without them input and output share one ledger per head.
    out.gst_input = {i for i in out.gst_head if re.search(r"\binput\b|\bitc\b", out.name(i).lower())}
    for ledger in ledgers:
        ledger_id = _get(ledger, "id")
        if account_in_group(ledger, *CASH_BANK_GROUPS):
            out.cash_bank.add(ledger_id)
        if account_in_group(ledger, *REVENUE_GROUPS):
            out.revenue.add(ledger_id)
        if account_in_group(ledger, "Sales Accounts"):
            out.sales.add(ledger_id)
        if str((_get(ledger, "tax_details") or {}).get("tax_type") or "").upper() == "TDS":
            out.tds_payable.add(ledger_id)
        if is_tds_receivable(ledger):
            out.tds_receivable.add(ledger_id)
    return out


def _money(value: Decimal) -> str:
    return format(value.quantize(CENT), "f")


def _sum(lines: Iterable[Mapping[str, Any]], ids: set[int] | Mapping[int, Any]) -> Decimal:
    return sum((Decimal(l["amount"]) for l in lines if l["ledger_account_id"] in ids), ZERO)


def _names(ledger_ids: Iterable[int], c: Ledgers) -> str:
    """Ledger names for the reviewer to open in Tally, GST ledgers last."""
    return ", ".join(c.name(i) for i in sorted(set(ledger_ids), key=lambda i: (i in c.gst_head, c.name(i))))


def _party(lines: list[Mapping[str, Any]], c: Ledgers, sign: int = 0) -> Mapping[str, Any] | None:
    """The largest party line; sign 1 = debits only, -1 = credits only, 0 = either."""
    hits = [l for l in lines if l["ledger_account_id"] in c.party and l["ledger_account_id"] not in c.tds_receivable and (sign == 0 or Decimal(l["amount"]) * sign > 0)]
    return max(hits, key=lambda l: (abs(Decimal(l["amount"])), -l["id"]), default=None)


def _gstin(line: Mapping[str, Any], c: Ledgers) -> str:
    """The party's GSTIN: its ledger's, else the one Tally stored on the voucher."""
    return c.tax(line["ledger_account_id"]).get("gstin") or (line.get("meta") or {}).get("tally_party_gstin") or ""


def _voucher_number(entry: Mapping[str, Any]) -> str:
    return next((l["meta"]["tally_voucher_number"] for l in entry["lines"] if (l.get("meta") or {}).get("tally_voucher_number")), None) or entry["source_document_id"]


def _gst_lines(entry: Mapping[str, Any], c: Ledgers) -> list[Mapping[str, Any]]:
    return [l for l in entry["lines"] if l["ledger_account_id"] in c.gst_head]


def _is_outward(entry: Mapping[str, Any], c: Ledgers) -> bool:
    return bool(_gst_lines(entry, c)) and any(l["ledger_account_id"] in c.revenue for l in entry["lines"])


def _is_inward(entry: Mapping[str, Any], c: Ledgers) -> bool:
    # A GST payment (GST vs bank) or set-off (GST vs GST) touches nothing else, so it is not input tax.
    return bool(_gst_lines(entry, c)) and not _is_outward(entry, c) and any(
        l["ledger_account_id"] not in c.gst_head and l["ledger_account_id"] not in c.cash_bank for l in entry["lines"]
    )


def _heads(lines: list[Mapping[str, Any]], c: Ledgers, sign: int) -> dict[str, Decimal]:
    out = {head: ZERO for head in (*HEADS, "gst")}
    for line in lines:
        out[c.gst_head[line["ledger_account_id"]]] += sign * Decimal(line["amount"])
    return out


def _goods(entry: Mapping[str, Any], c: Ledgers) -> list[Mapping[str, Any]]:
    """Purchase, expense or asset lines: not tax, party, cash/bank, TDS or round-off."""
    skip = c.gst_head.keys() | c.party | c.cash_bank | c.tds_payable | c.tds_receivable
    return [l for l in entry["lines"] if l["ledger_account_id"] not in skip and "round" not in c.name(l["ledger_account_id"]).lower()]


def _purchase_document(entry: Mapping[str, Any], c: Ledgers) -> tuple[Mapping[str, Any], int, Decimal] | None:
    """(supplier line, 1 for an invoice or -1 for a supplier credit note, signed GST) or None."""
    if _is_outward(entry, c):
        return None
    tax = _sum(entry["lines"], c.gst_head)
    goods = _goods(entry, c)
    supplier = _party(entry["lines"], c, -1)
    # No GST in the voucher but a registered supplier: reverse charge or an exempt supply, both in 2B.
    if supplier and any(Decimal(l["amount"]) > 0 for l in goods) and (tax > 0 or _gstin(supplier, c)):
        return supplier, 1, tax
    supplier = _party(entry["lines"], c, 1)
    if supplier and any(Decimal(l["amount"]) < 0 for l in goods) and tax < 0:
        return supplier, -1, tax
    return None


def purchase_register(entries: Iterable[Mapping[str, Any]], c: Ledgers) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """One row per supplier invoice or supplier credit note booked in Tally, in 2B terms (credit notes positive)."""
    rows, no_reference = [], 0
    for entry in entries:
        found = _purchase_document(entry, c)
        if found is None:
            continue
        supplier, sign, tax = found
        invoice = (supplier.get("meta") or {}).get("tally_reference")
        if not invoice:
            no_reference += 1
            invoice = _voucher_number(entry)
        # TDS deducted in the same voucher reduces the supplier credit, not the invoice value.
        tds = -_sum([l for l in entry["lines"] if Decimal(l["amount"]) < 0], c.tds_payable)
        row = {
            "row_id": f"voucher:{entry['id']}",
            "journal_line_id": supplier["id"],
            "gstin": _gstin(supplier, c),
            "supplier": c.name(supplier["ledger_account_id"]),
            "invoice_number": invoice,
            "document_type": "Invoice" if sign > 0 else "Credit Note",
            # Tally's reference date is the supplier's invoice date; the posting date would raise false date differences.
            "invoice_date": entry["document_date"].isoformat() if entry.get("document_date") else "",
            "posting_date": entry["posting_date"].isoformat(),
            "invoice_value": _money(-sign * Decimal(supplier["amount"]) + tds),
            "taxable_amount": _money(sign * _sum(_goods(entry, c), c.by_id)),
            "taxable_ledger": _names((l["ledger_account_id"] for l in _goods(entry, c)), c),
            "tax_ledger": _names((l["ledger_account_id"] for l in _gst_lines(entry, c)), c),
            "voucher": entry["source_document_id"],
            "voucher_number": _voucher_number(entry),
            "voucher_type": entry.get("document_type"),
        }
        if tax:  # without GST in the voucher (reverse charge) the tax is not known here
            row["tax_amount"] = _money(sign * tax)
        rows.append(row)
    return rows, {"rows_without_supplier_invoice_no": no_reference}


B2CL_LIMIT = Decimal("100000")  # inter-state B2C invoices above this are reported one by one (table 5) since Aug 2024


def sales_register(entries: Iterable[Mapping[str, Any]], c: Ledgers) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """One row per sales invoice GSTR-1 lists one by one: B2B, and B2C large. Small B2C is a summary there; credit notes are left out."""
    rows = []
    for entry in entries:
        if not _is_outward(entry, c) or -_sum(entry["lines"], c.revenue) <= 0:
            continue
        party = _party(entry["lines"], c, 1)
        if party is None:
            continue
        igst = -_sum([l for l in _gst_lines(entry, c) if c.gst_head[l["ledger_account_id"]] == "igst"], c.gst_head)
        if not _gstin(party, c) and not (igst > 0 and Decimal(party["amount"]) > B2CL_LIMIT):
            continue
        rows.append({
            "row_id": f"voucher:{entry['id']}",
            "journal_line_id": party["id"],
            "gstin": _gstin(party, c),
            "customer": c.name(party["ledger_account_id"]),
            "invoice_number": _voucher_number(entry),
            "invoice_date": entry["posting_date"].isoformat(),
            "posting_date": entry["posting_date"].isoformat(),
            "invoice_value": _money(Decimal(party["amount"])),
            "voucher": entry["source_document_id"],
            "voucher_number": _voucher_number(entry),
            "voucher_type": entry.get("document_type"),
        })
    return rows, {}


def _summary_row(code: str, label: str, value_key: str, taxable: Decimal | None, heads: Mapping[str, Decimal] | None, vouchers: int, ledger: str) -> dict[str, Any]:
    """value_key: the PDF parser's name for the taxable column (3B: taxable_value, GSTR-1: value). ledger: the ledgers the figure adds up."""
    row: dict[str, Any] = {"row_id": f"tally:{code}", "reference": code, "label": label, "vouchers": vouchers, "ledger": ledger}
    if taxable is not None:
        row[value_key] = _money(taxable)
    if heads is not None:
        for head in HEADS:
            row[head] = _money(heads[head])
        if heads["gst"]:
            row["gst_unsplit"] = _money(heads["gst"])  # a ledger named only "GST": counted in the total, not in a head
    row["total_amount"] = _money(sum((heads or {}).values(), ZERO))
    return row


def _is_journal(entry: Mapping[str, Any]) -> bool:
    # shortcut: by voucher type name, so a custom journal type not named "Journal" still counts; read the base type once the connector pulls it.
    return "journal" in str(entry.get("document_type") or "").lower()


def _journal_reversal(entry: Mapping[str, Any], c: Ledgers) -> bool:
    """A Journal that takes income back (a year-end move to unbilled revenue): no credit note was issued, and Tally books those as their own voucher type."""
    return _is_journal(entry) and _sum(entry["lines"], c.revenue) > 0


def _no_gst_sale(entry: Mapping[str, Any], c: Ledgers) -> Decimal:
    """Taxable value of a sales voucher that charges no GST (nil, exempt, non-GST or an export under LUT), else 0. A Journal is no sale."""
    if _gst_lines(entry, c) or _is_journal(entry):
        return ZERO
    return -_sum(entry["lines"], c.sales)


def _touched(entry: Mapping[str, Any], ids: set[int]) -> set[int]:
    return {l["ledger_account_id"] for l in entry["lines"]} & ids


def _itc(entry: Mapping[str, Any], c: Ledgers) -> dict[str, Decimal] | None:
    """Net ITC a voucher books, or None. Reversals and supplier credit notes count negative."""
    if _is_outward(entry, c):
        return None
    if not c.gst_input:  # one GST ledger per head for input and output: read the voucher's shape instead
        return _heads(_gst_lines(entry, c), c, 1) if _is_inward(entry, c) else None
    taken = [l for l in entry["lines"] if l["ledger_account_id"] in c.gst_input]
    if not taken:
        return None
    heads = _heads(taken, c, 1)
    others_are_tax_or_cash = all(l["ledger_account_id"] in c.gst_head or l["ledger_account_id"] in c.cash_bank for l in entry["lines"] if l["ledger_account_id"] not in c.gst_input)
    if others_are_tax_or_cash and sum(heads.values(), ZERO) < 0:
        return None  # credit used against output tax, or a refund: not a change in ITC available
    return heads


def gstr3b_figures(entries: Iterable[Mapping[str, Any]], c: Ledgers) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """3.1(a) outward taxable supplies, 3.1(c) sales without GST, and 4C net ITC (books net reversals, credit notes and RCM credit)."""
    outward, outward_heads, n_out = ZERO, _heads([], c, 1), 0
    no_gst, n_no_gst = ZERO, 0
    itc_heads, n_itc = _heads([], c, 1), 0
    out_ledgers, no_gst_ledgers, itc_ledgers = set(), set(), set()
    for entry in entries:
        if _is_outward(entry, c):
            if _journal_reversal(entry, c):
                continue
            outward -= _sum(entry["lines"], c.revenue)
            for head, value in _heads(_gst_lines(entry, c), c, -1).items():
                outward_heads[head] += value
            out_ledgers |= _touched(entry, c.revenue | c.gst_head.keys())
            n_out += 1
        elif value := _no_gst_sale(entry, c):
            no_gst += value
            no_gst_ledgers |= _touched(entry, c.sales)
            n_no_gst += 1
        if (heads := _itc(entry, c)) is not None:
            for head, value in heads.items():
                itc_heads[head] += value
            itc_ledgers |= _touched(entry, c.gst_input or set(c.gst_head))
            n_itc += 1
    rows = []
    if n_out:
        rows.append(_summary_row("3.1(a)", "Outward taxable supplies", "taxable_value", outward, outward_heads, n_out, _names(out_ledgers, c)))
    if n_no_gst:
        rows.append(_summary_row("3.1(c)", "Sales with no GST charged (nil, exempt, non-GST or LUT exports)", "taxable_value", no_gst, None, n_no_gst, _names(no_gst_ledgers, c)))
    if n_itc:
        rows.append(_summary_row("4C", "Net ITC available", "taxable_value", None, itc_heads, n_itc, _names(itc_ledgers, c)))
    return rows, {}


def gstr1_figures(entries: Iterable[Mapping[str, Any]], c: Ledgers) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """GSTR-1 totals: 4A B2B invoices, 9B credit notes to registered parties, B2C (tables 5 + 7) net of notes, 8 no-GST sales."""
    buckets = {code: {"taxable": ZERO, "heads": _heads([], c, 1), "n": 0, "ledgers": set()} for code in ("4A", "9B-CDNR", "B2C", "8")}
    for entry in entries:
        if not _is_outward(entry, c):
            if value := _no_gst_sale(entry, c):
                buckets["8"]["taxable"] += value
                buckets["8"]["n"] += 1
                buckets["8"]["ledgers"] |= _touched(entry, c.sales)
            continue
        if _journal_reversal(entry, c):
            continue
        taxable = -_sum(entry["lines"], c.revenue)
        heads = _heads(_gst_lines(entry, c), c, -1)
        party = _party(entry["lines"], c)
        sign = 1
        if not (party and _gstin(party, c)):
            code = "B2C"
        elif taxable >= 0:
            code = "4A"
        else:
            code, sign = "9B-CDNR", -1  # the return shows a credit note as a positive figure
        bucket = buckets[code]
        bucket["taxable"] += sign * taxable
        for head, value in heads.items():
            bucket["heads"][head] += sign * value
        bucket["n"] += 1
        bucket["ledgers"] |= _touched(entry, c.revenue | c.gst_head.keys())
    labels = {"4A": "B2B supplies", "9B-CDNR": "Credit / debit notes (registered)", "B2C": "B2C supplies (tables 5 + 7)", "8": "Sales with no GST charged"}
    return [_summary_row(code, labels[code], "value", b["taxable"], None if code == "8" else b["heads"], b["n"], _names(b["ledgers"], c)) for code, b in buckets.items() if b["n"]], {}


def tds_receivable(entries: Iterable[Mapping[str, Any]], c: Ledgers) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """One row per voucher that debits a TDS receivable ledger: TDS a customer deducted, to tie to 26AS."""
    rows, untied = [], 0
    for entry in entries:
        claimed = [l for l in entry["lines"] if l["ledger_account_id"] in c.tds_receivable and Decimal(l["amount"]) > 0]
        if not claimed:
            continue
        party = _party(entry["lines"], c)
        untied += party is None
        rows.append({
            "row_id": f"voucher:{entry['id']}",
            "journal_line_id": claimed[0]["id"],
            "deductor_name": c.name(party["ledger_account_id"]) if party else "",
            "transaction_date": entry["posting_date"].isoformat(),
            "tds_amount": _money(_sum(claimed, {l["ledger_account_id"] for l in claimed})),
            "voucher": entry["source_document_id"],
        })
    return rows, {"rows_without_customer": untied}


def tds_deductions(entries: Iterable[Mapping[str, Any]], c: Ledgers) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """One row per voucher that credits a TDS payable ledger: TDS this entity deducted from a party."""
    rows, untied = [], 0
    for entry in entries:
        credited = [l for l in entry["lines"] if l["ledger_account_id"] in c.tds_payable and Decimal(l["amount"]) < 0]
        if not credited:
            continue
        party = _party(entry["lines"], c)
        untied += party is None
        rows.append({
            "row_id": f"voucher:{entry['id']}",
            "journal_line_id": credited[0]["id"],
            "deductee_name": c.name(party["ledger_account_id"]) if party else "",
            "pan": (c.tax(party["ledger_account_id"]).get("pan") or "") if party else "",
            "deduction_date": entry["posting_date"].isoformat(),
            "tds_amount": _money(-sum((Decimal(l["amount"]) for l in credited), ZERO)),
            "voucher": entry["source_document_id"],
        })
    return rows, {"rows_without_deductee": untied}


_LINE_BUILDERS = {
    "gst_2b_purchases": purchase_register,
    "gstr1_sales": sales_register,
    "gstr3b_books": gstr3b_figures,
    "tds_26as": tds_receivable,
    "tds_deductor_deductee": tds_deductions,
}
_SUMMARY_BUILDERS = {"gstr1_sales": gstr1_figures, "gstr3b_books": gstr3b_figures}


def _monthly(builder: Any, entries: list[Mapping[str, Any]], c: Ledgers) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Summary figures per posting month, so each monthly return is set beside its own month, not the whole period."""
    months: dict[str, list[Mapping[str, Any]]] = {}
    for entry in entries:
        months.setdefault(entry["posting_date"].strftime("%Y-%m"), []).append(entry)
    rows = [{**row, "row_id": f"tally:{month}:{row['reference']}", "month": month} for month in sorted(months) for row in builder(months[month], c)[0]]
    return rows, {}


def build(kind: str, entries: list[Mapping[str, Any]], c: Ledgers, *, summary: bool) -> tuple[list[dict[str, Any]], dict[str, Any], str]:
    """Rows, metadata and file name. summary: the source is a PDF return, so give its table totals per month instead of lines."""
    summary_builder = _SUMMARY_BUILDERS.get(kind) if summary else None
    rows, extra = _monthly(summary_builder, entries, c) if summary_builder else _LINE_BUILDERS[kind](entries, c)
    name = (SUMMARY_NAMES.get(kind) if summary else None) or BOOK_NAMES[kind]
    return rows, {"validation_status": "validated", "row_count": len(rows), "source_family": "tally", **extra}, name
