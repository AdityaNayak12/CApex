"""Form 3CD Clause 34(a)/(b)/(c) and Clause 21(b) schedules from a stored TDS run."""

from __future__ import annotations

import io
from collections import defaultdict
from decimal import Decimal
from typing import Any, Mapping

from openpyxl import Workbook

INTEREST_CODES = {"LATE_DEDUCTION", "LATE_DEPOSIT", "NOT_DEDUCTED", "SHORT_DEDUCTION", "NOT_DEPOSITED"}
REPORTING_CODES = {"NOT_REPORTED", "PAN_MISMATCH", "SECTION_MISMATCH", "QUARTER_ERROR"}
COLUMNS_34A = ["TAN", "Section", "Nature of payment", "(4) Total amount of payment", "(5) Amount on which tax was required to be deducted",
               "(6) Amount on which tax was deducted at specified rate", "(7) Tax deducted on (6)", "(8) Amount on which tax was deducted at less than specified rate",
               "(9) Tax deducted on (8)", "(10) Tax deducted but not deposited"]


def _d(value: Any) -> Decimal:
    return Decimal(str(value or "0"))


def build(run: Mapping[str, Any], *, law: str) -> dict[str, Any]:
    """`run` is the API run payload: liabilities, exceptions, summary (statements, disallowances)."""
    statements = run["summary"].get("statements") or []
    tan = next((s["tan"] for s in statements if s.get("tan")), None)
    rows: dict[tuple[str, str], dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for item in run["liabilities"]:
        row = rows[(item["section"], item["nature_code"])]
        for column, key in ((4, "booked_amount"), (5, "liable_amount"), (6, "full_rate_base"), (7, "full_rate_tax"), (8, "lower_rate_base"), (9, "lower_rate_tax")):
            row[column] += _d(item[key])
    for item in run["exceptions"]:
        if item["code"] == "NOT_DEPOSITED" and item.get("nature_code"):
            section = next((s for s, n in rows if n == item["nature_code"]), item["section"])
            rows[(section, item["nature_code"])][10] += _d(item["amount"])
    clause_34a = [
        {"tan": tan, "section": section, "nature": nature.replace("_", " ").capitalize(), **{f"col_{c}": rows[(section, nature)][c].quantize(Decimal("0.01")) for c in range(4, 11)}}
        for section, nature in sorted(rows)
    ]
    clause_34b = []
    for statement in statements:
        problems = [e["explanation"] for e in run["exceptions"] if e["code"] in REPORTING_CODES and e.get("period") == statement["quarter"]]
        clause_34b.append({"tan": statement.get("tan"), "form": statement.get("form") or "26Q", "quarter": statement["quarter"], "due_date": statement["due_date"],
                           "filed_on": statement.get("filed_on"), "all_transactions_reported": not problems, "missing_details": problems})
    interest_due = sum((_d(e["interest"]) for e in run["exceptions"] if e["code"] in INTEREST_CODES), Decimal("0"))
    paid = sum((_d(s.get("interest_paid")) for s in statements), Decimal("0"))
    paid_on = max((s["interest_paid_on"] for s in statements if s.get("interest_paid_on")), default=None)
    clause_34c = [{"tan": tan, "interest_payable_201_1a": interest_due.quantize(Decimal("0.01")), "interest_paid": paid.quantize(Decimal("0.01")), "date_of_payment": paid_on}] if interest_due or paid else []
    notes = []
    if law != "income_tax_act_1961":
        notes.append("Provisional: Form 3CD Clause 34 layout used until the audit form under the Income-tax Act 2025 is notified.")
    if not tan:
        notes.append("TAN is blank: upload a 26Q statement so the TAN comes from its batch header.")
    return {"clause_34a": clause_34a, "clause_34b": clause_34b, "clause_34c": clause_34c, "clause_21b": run["summary"].get("disallowances") or [], "notes": notes}


def to_xlsx(schedule: Mapping[str, Any]) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "34(a)"
    sheet.append(COLUMNS_34A)
    for row in schedule["clause_34a"]:
        sheet.append([row["tan"], row["section"], row["nature"], *(float(row[f"col_{c}"]) for c in range(4, 11))])
    sheet = book.create_sheet("34(b)")
    sheet.append(["TAN", "Form", "Quarter", "Due date", "Date of furnishing", "All transactions reported", "Missing details"])
    for row in schedule["clause_34b"]:
        sheet.append([row["tan"], row["form"], row["quarter"], str(row["due_date"]), str(row["filed_on"] or ""), "Yes" if row["all_transactions_reported"] else "No", "; ".join(row["missing_details"])])
    sheet = book.create_sheet("34(c)")
    sheet.append(["TAN", "Interest payable u/s 201(1A)", "Amount paid", "Date of payment"])
    for row in schedule["clause_34c"]:
        sheet.append([row["tan"], float(row["interest_payable_201_1a"]), float(row["interest_paid"]), str(row["date_of_payment"] or "")])
    sheet = book.create_sheet("21(b)")
    sheet.append(["Party", "Section", "Reason", "Expense amount", "Disallowance"])
    for row in schedule["clause_21b"]:
        sheet.append([row["party"], row["section"], row["reason"], float(_d(row["base_amount"])), float(_d(row["disallowance"]))])
    if schedule["notes"]:
        book.create_sheet("Notes").append(["Note"])
        for note in schedule["notes"]:
            book["Notes"].append([note])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
