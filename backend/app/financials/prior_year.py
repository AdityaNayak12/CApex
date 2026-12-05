"""Last year's signed figures, for clients whose previous year was not drafted here.

The comparatives check (PRD check 6) compares this year's previous-year column
with last year's released draft. A client new to the platform has none, so the
CA uploads last year's signed balance sheet and P&L instead, one amount per
line code, from a template built from the format pack.
"""

from __future__ import annotations

import io
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from app.financials.formatpack import FormatPack

HEADER = ["Line code", "Statement", "Section", "Line item", "Amount (Rs., as signed)"]
STATEMENTS = {"balance_sheet": "Balance sheet", "profit_loss": "Profit and loss"}
MAX_ROWS = 500


def template(pack: FormatPack) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "Last year"
    sheet.append(HEADER)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for code, item in pack.line_items.items():
        sheet.append([code, STATEMENTS[item["statement"]], pack.sections[item["section"]]["label"], item["label"], None])
    for column, width in zip("ABCDE", (16, 16, 32, 60, 24)):
        sheet.column_dimensions[column].width = width
    notes = book.create_sheet("How to fill")
    for line in (
        "Enter last year's figures exactly as they appear in the signed balance sheet and statement of profit and loss, in rupees.",
        "Use positive amounts as printed; a negative figure may be written as -1200 or (1,200). Leave lines that were nil blank.",
        "Do not change the line codes. The balance sheet must balance, or the upload is refused.",
    ):
        notes.append([line])
    notes.column_dimensions["A"].width = 120
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _amount(value: Any) -> Decimal | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    text = str(value).strip().replace(",", "").replace("₹", "").replace("Rs.", "").strip()
    negative = bool(re.fullmatch(r"\(.*\)", text))
    try:
        number = Decimal(text.strip("()"))
    except InvalidOperation as exc:
        raise ValueError(f"'{value}' is not an amount") from exc
    return -number if negative else number


def parse(content: bytes, pack: FormatPack) -> dict[str, Decimal]:
    """Amounts by line code from a filled template; raises ValueError listing every problem."""
    try:
        sheet = load_workbook(io.BytesIO(content), read_only=True, data_only=True).worksheets[0]
    except Exception as exc:  # openpyxl raises several types for a file that is not a workbook
        raise ValueError("Upload the Excel template downloaded from this page") from exc
    rows = sheet.iter_rows(values_only=True)
    header = next(rows, None)
    if not header or str(header[0] or "").strip() != HEADER[0]:
        raise ValueError("The first column must be 'Line code'; upload the template downloaded from this page")
    figures: dict[str, Decimal] = {}
    errors: list[str] = []
    for number, row in enumerate(rows, start=2):
        if number > MAX_ROWS + 1:
            errors.append(f"More than {MAX_ROWS} rows")
            break
        code = str(row[0] or "").strip() if row else ""
        if not code:
            continue
        if code not in pack.line_items:
            errors.append(f"Row {number}: '{code}' is not a line in {pack.title}")
            continue
        if code in figures:
            errors.append(f"Row {number}: '{code}' appears twice")
            continue
        try:
            value = _amount(row[4] if len(row) > 4 else None)
        except ValueError as exc:
            errors.append(f"Row {number}: {exc}")
            continue
        if value:
            figures[code] = value
    if not errors:
        sides = {"debit": Decimal("0"), "credit": Decimal("0")}
        for code, value in figures.items():
            item = pack.line(code)
            if item["statement"] == "balance_sheet":
                sides[item["side"]] += value
        if sides["debit"] != sides["credit"]:
            errors.append(f"The balance sheet does not balance: assets {sides['debit']} against equity and liabilities {sides['credit']}")
    if errors:
        raise ValueError("; ".join(errors))
    if not figures:
        raise ValueError("The template has no amounts")
    return figures


def as_release(figures: Mapping[str, Any], pack: FormatPack, fingerprint: str) -> dict[str, Any]:
    """The uploaded figures in the shape of a released draft's faces, for the comparatives check."""
    def tree(statement: str) -> list[dict[str, Any]]:
        lines = [{"code": code, "label": item["label"], "current": str(figures[code])} for code, item in pack.line_items.items() if item["statement"] == statement and code in figures]
        return [{"code": statement, "label": STATEMENTS[statement], "lines": lines, "groups": []}]
    return {"balance_sheet": tree("balance_sheet"), "profit_and_loss": tree("profit_loss"), "result_fingerprint": fingerprint, "source": "signed_statements"}
