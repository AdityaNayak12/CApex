"""Excel export of a drafted statement set."""

from __future__ import annotations

import io
from decimal import Decimal
from typing import Any, Mapping

from openpyxl import Workbook
from openpyxl.styles import Font

BOLD = Font(bold=True)


def _n(value: Any) -> float | None:
    return None if value is None else float(Decimal(str(value)))


def _statement_sheet(book: Workbook, title: str, tree: list[Mapping[str, Any]], has_prior: bool) -> Any:
    sheet = book.create_sheet(title)
    sheet.append(["Particulars", "Line code", "Current year (₹)", *(["Previous year (₹)"] if has_prior else [])])
    for cell in sheet[1]:
        cell.font = BOLD

    def row(label: str, code: str, current: Any, prior: Any, bold: bool = False) -> None:
        sheet.append([label, code, _n(current), *([_n(prior)] if has_prior else [])])
        if bold:
            for cell in sheet[sheet.max_row]:
                cell.font = BOLD

    for node in tree:
        row(node["label"], node["code"], None, None, bold=True)
        for line in node["lines"]:
            row(f"  {line['label']}", line["code"], line["current"], line["prior"])
        for group in node["groups"]:
            row(f"  {group['label']}", group["code"], None, None, bold=True)
            for line in group["lines"]:
                row(f"    {line['label']}", line["code"], line["current"], line["prior"])
        row(f"Total {node['label'].lower()}", "", node["current"], node["prior"], bold=True)
    sheet.column_dimensions["A"].width = 70
    sheet.column_dimensions["C"].width = 18
    sheet.column_dimensions["D"].width = 18
    return sheet


def to_xlsx(statements: Mapping[str, Any]) -> bytes:
    book = Workbook()
    book.remove(book.active)
    has_prior = statements.get("prior_profit") is not None
    _statement_sheet(book, "Balance Sheet", statements["balance_sheet"], has_prior)
    pl = _statement_sheet(book, "Profit and Loss", statements["profit_and_loss"], has_prior)
    prior_profit = statements.get("prior_profit") or {}
    for key, label in (("profit_before_exceptional_and_tax", "Profit before exceptional and extraordinary items and tax"), ("profit_for_the_year", "Profit (loss) for the year")):
        pl.append([label, "", _n(statements["profit"][key]), *([_n(prior_profit.get(key))] if has_prior else [])])
        for cell in pl[pl.max_row]:
            cell.font = BOLD

    tb = book.create_sheet("Adjusted TB")
    ids = statements["applied_adjustment_ids"]
    tb.append(["Ledger", "Line code", "Unadjusted closing (Dr +)", *(f"Adj #{i}" for i in ids), "Adjusted closing (Dr +)"])
    for row in statements["adjusted_trial_balance"]:
        adjustments = {int(k): v for k, v in row["adjustments"].items()}
        tb.append([row["name"], row["line_code"] or "UNMAPPED", _n(row["unadjusted"]), *(_n(adjustments.get(i)) for i in ids), _n(row["adjusted"])])

    sheet = book.create_sheet("Reclassifications")
    sheet.append(["Rule", "Ledger", "From", "To", "Amount (₹)"])
    for item in statements["reclassifications"]:
        sheet.append([item["label"], item["name"], item["from"], item["to"], _n(item["amount"])])

    sheet = book.create_sheet("Checks")
    sheet.append(["Check", "Status"])
    for check in statements["checks"]:
        sheet.append([check["label"], check["status"]])
    sheet.append([])
    sheet.append(["Format pack", f"{statements['pack']['pack']} {statements['pack']['version']}"])
    sheet.append(["Input fingerprint", statements["input_fingerprint"]])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
