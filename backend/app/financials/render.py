"""Excel export of a drafted statement set.

Each note gets its own sheet with the ledgers behind every line and a
subtotal per line. The face of the balance sheet and the statement of profit
and loss points at those subtotals with formulas, and totals are SUM
formulas, so a CA can still edit the workbook after export. Figures are in
rupees; the chosen rounding unit applies to the PDF only.
"""

from __future__ import annotations

import io
from decimal import Decimal
from typing import Any, Mapping

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

BOLD = Font(bold=True)
MONEY = "#,##0.00"


def _n(value: Any) -> float | None:
    return None if value is None else float(Decimal(str(value)))


def _bold_last(sheet: Any) -> None:
    for cell in sheet[sheet.max_row]:
        cell.font = BOLD


def _money_columns(sheet: Any, first: int, last: int) -> None:
    for row in sheet.iter_rows(min_row=2, min_col=first, max_col=last):
        for cell in row:
            cell.number_format = MONEY


def _note_sheet(book: Workbook, note: Mapping[str, Any], has_prior: bool) -> dict[str, tuple[str, str | None]]:
    """Write one note; return each face line's subtotal cells (current, prior) as sheet references."""
    title = f"Note {note['number']}"
    sheet = book.create_sheet(title)
    sheet.append([f"Note {note['number']}: {note['title']}"])
    _bold_last(sheet)
    refs: dict[str, tuple[str, str | None]] = {}
    if note["lines"]:
        sheet.append(["Particulars", "Current year (₹)", *(["Previous year (₹)"] if has_prior else [])])
        _bold_last(sheet)
        subtotals = []
        for line in note["lines"]:
            sheet.append([line["label"]])
            _bold_last(sheet)
            first = sheet.max_row + 1
            for ledger in line["ledgers"]:
                sheet.append([f"  {ledger['name']}", _n(ledger["amount"]), *([_n(ledger.get("prior"))] if has_prior else [])])
            last = sheet.max_row
            sheet.append([f"Total {line['label'].lower()}", f"=SUM(B{first}:B{last})", *([f"=SUM(C{first}:C{last})"] if has_prior else [])])
            _bold_last(sheet)
            row = sheet.max_row
            subtotals.append(row)
            refs[line["code"]] = (f"'{title}'!B{row}", f"'{title}'!C{row}" if has_prior else None)
        sheet.append(["Total", "=" + "+".join(f"B{r}" for r in subtotals), *(["=" + "+".join(f"C{r}" for r in subtotals)] if has_prior else [])])
        _bold_last(sheet)
    split = note.get("split")
    if split:
        sheet.append([])
        sheet.append([split["in_label"], _n(split["in_total"]), *([_n(split["in_prior"])] if has_prior else [])])
        sheet.append([split["out_label"], _n(split["out_total"]), *([_n(split["out_prior"])] if has_prior else [])])
    if note.get("allocation"):
        sheet.append([])
        sheet.append(["Owner", "Share %", "Capital (books)", "Current (books)", "Share of profit", "Closing"])
        _bold_last(sheet)
        for row in note["allocation"]:
            sheet.append([row["name"], _n(row["share_percent"]), _n(row["capital"]), _n(row["current"]), _n(row["profit_share"]), _n(row["closing"])])
    if note.get("ratios"):
        sheet.append(["Ratio", "Current year", *(["Previous year", "Change %"] if has_prior else []), "Reason for a change over 25%"])
        _bold_last(sheet)
        for row in note["ratios"]:
            sheet.append([f"{row['label']} ({'%' if row['unit'] == 'percent' else 'times'})", _n(row["current"]) if row["current"] is not None else row["note"],
                          *([_n(row["prior"]) if row["prior"] is not None else row["prior_note"], _n(row["change_percent"])] if has_prior else []),
                          row["reason"] or ("Reason required" if row["needs_reason"] else None)])
    ageing = note.get("ageing")
    if ageing:
        sheet.append([])
        sheet.append([f"Ageing as at {ageing['as_of']} (from voucher date)", *ageing["buckets"], "Total"])
        _bold_last(sheet)
        for row in ageing["rows"]:
            sheet.append([row["category"], *(_n(a) for a in row["amounts"]), _n(row["total"])])
        if Decimal(str(ageing["credit_balances"])):
            sheet.append(["Credit balances (not aged)", *([None] * len(ageing["buckets"])), _n(ageing["credit_balances"])])
    if note.get("inputs"):
        sheet.append([])
        _inputs(sheet, note["inputs"])
    if note.get("not_applicable_reason"):
        sheet.append([f"Not applicable: {note['not_applicable_reason']}"])
    sheet.column_dimensions["A"].width = 60
    for column in range(2, 8):
        sheet.column_dimensions[get_column_letter(column)].width = 18
    _money_columns(sheet, 2, 7)
    return refs


def _inputs(sheet: Any, payload: Mapping[str, Any]) -> None:
    """Form inputs as plain rows: scalars as label and value, tables with their column names."""
    for name, value in payload.items():
        if isinstance(value, list):
            if not value:
                continue
            sheet.append([name.replace("_", " ").capitalize()])
            _bold_last(sheet)
            columns = list(value[0])
            sheet.append([c.replace("_", " ") for c in columns])
            for row in value:
                sheet.append([row.get(c) for c in columns])
        elif value not in (None, ""):
            sheet.append([name.replace("_", " ").capitalize(), value])


def _statement_sheet(book: Workbook, title: str, tree: list[Mapping[str, Any]], has_prior: bool, refs: Mapping[str, tuple[str, str | None]], note_refs: Mapping[str, int]) -> dict[str, int]:
    """Write a face; return the row of each top section's total, for the profit rows below it."""
    sheet = book.create_sheet(title)
    sheet.append(["Particulars", "Note", "Current year (₹)", *(["Previous year (₹)"] if has_prior else [])])
    _bold_last(sheet)
    totals: dict[str, int] = {}

    def cell(code: str, current: Any, prior: Any) -> list[Any]:
        ref = refs.get(code)
        return [f"={ref[0]}" if ref else _n(current), *([f"={ref[1]}" if ref and ref[1] else _n(prior)] if has_prior else [])]

    def total(label: str, rows: list[int]) -> int:
        sum_of = lambda col: "=" + ("+".join(f"{col}{r}" for r in rows) if rows else "0")
        sheet.append([label, None, sum_of("C"), *([sum_of("D")] if has_prior else [])])
        _bold_last(sheet)
        return sheet.max_row

    for node in tree:
        sheet.append([node["label"]])
        _bold_last(sheet)
        parts: list[int] = []
        for line in node["lines"]:
            sheet.append([f"  {line['label']}", note_refs.get(line["code"]), *cell(line["code"], line["current"], line["prior"])])
            parts.append(sheet.max_row)
        for group in node["groups"]:
            sheet.append([f"  {group['label']}"])
            _bold_last(sheet)
            rows = []
            for line in group["lines"]:
                sheet.append([f"    {line['label']}", note_refs.get(line["code"]), *cell(line["code"], line["current"], line["prior"])])
                rows.append(sheet.max_row)
            parts.append(total(f"  Total {group['label'].lower()}", rows))
        totals[node["code"]] = total(f"Total {node['label'].lower()}", parts)
    sheet.column_dimensions["A"].width = 70
    sheet.column_dimensions["C"].width = 18
    sheet.column_dimensions["D"].width = 18
    _money_columns(sheet, 3, 4)
    return totals


def to_xlsx(statements: Mapping[str, Any]) -> bytes:
    book = Workbook()
    book.remove(book.active)
    has_prior = statements.get("prior_profit") is not None
    notes = statements.get("notes", ())
    refs: dict[str, tuple[str, str | None]] = {}
    for note in notes:
        refs.update(_note_sheet(book, note, has_prior))
    note_refs = statements.get("note_refs", {})
    _statement_sheet(book, "Balance Sheet", statements["balance_sheet"], has_prior, refs, note_refs)
    totals = _statement_sheet(book, "Profit and Loss", statements["profit_and_loss"], has_prior, refs, note_refs)
    # The faces were written after the notes they point at; show them first.
    book.move_sheet("Balance Sheet", offset=-len(notes))
    book.move_sheet("Profit and Loss", offset=-len(notes))
    pl = book["Profit and Loss"]
    columns = ["C", "D"] if has_prior else ["C"]
    pl.append(["Profit before exceptional and extraordinary items and tax", None, *(f"={c}{totals['PL.IN']}-{c}{totals['PL.EX']}" for c in columns)])
    before_tax = pl.max_row
    pl.append(["Profit (loss) for the year", None, *(f"={c}{before_tax}-{c}{totals['PL.BT']}" for c in columns)])
    for row in (before_tax, pl.max_row):
        for c in columns:
            pl[f"{c}{row}"].font = BOLD
            pl[f"{c}{row}"].number_format = MONEY

    flow = statements.get("cash_flow")
    if flow and flow.get("required"):
        sheet = book.create_sheet("Cash Flow", index=2)
        sheet.append(["Particulars", "Current year (₹)"])
        _bold_last(sheet)
        for section in flow["sections"]:
            sheet.append([section["label"]])
            _bold_last(sheet)
            first = sheet.max_row + 1
            for row in section["rows"]:
                sheet.append([f"  {row['label']}", _n(row["amount"])])
            sheet.append([f"Net cash from {section['code']} activities", f"=SUM(B{first}:B{sheet.max_row})"])
            _bold_last(sheet)
        for text, key in (("Net increase / (decrease) in cash and cash equivalents", "net_change"), ("Cash and cash equivalents at the beginning of the year", "opening_cash"), ("Cash and cash equivalents at the end of the year", "closing_cash")):
            sheet.append([text, _n(flow[key])])
            _bold_last(sheet)
        sheet.column_dimensions["A"].width = 70
        sheet.column_dimensions["B"].width = 18
        _money_columns(sheet, 2, 2)

    tb = book.create_sheet("Adjusted TB")
    ids = statements["applied_adjustment_ids"]
    tb.append(["Ledger", "Line code", "Unadjusted closing (Dr +)", *(f"Adj #{i}" for i in ids), "Adjusted closing (Dr +)"])
    for row in statements["adjusted_trial_balance"]:
        adjustments = {int(k): v for k, v in row["adjustments"].items()}
        tb.append([row["name"], row["line_code"] or "UNMAPPED", _n(row["unadjusted"]), *(_n(adjustments.get(i)) for i in ids), _n(row["adjusted"])])

    sheet = book.create_sheet("Reclassifications")
    sheet.append(["Rule", "Ledger", "From", "To", "Amount (₹)", "Status"])
    for item in statements["reclassifications"]:
        status = f"Switched off: {item['reason']}" if item.get("switched_off") else item.get("error") or "Applied"
        sheet.append([item["label"], item["name"], item["from"], item["to"], _n(item["amount"]), status])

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
