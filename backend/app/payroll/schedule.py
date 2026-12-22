"""Tax-audit schedule for PF and ESI from stored runs, by law.

Up to FY 2025-26: Form 3CD clause 20(b) (employee share, month-wise) and clause 26 (employer share, s.43B).
From tax year 2026-27: Form 26 clause 27(b) (employee share disallowed under s.29(1)(e), total per fund,
with the month-wise working) and clause 32(a) (employer share, s.37).
"""

from __future__ import annotations

import io
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any, Mapping

from openpyxl import Workbook

from app.payroll.rulepack import RulePack

FUNDS = {"pf": "Provident Fund", "esi": "Employees' State Insurance"}
CENT = Decimal("0.01")


def _d(value: Any) -> Decimal:
    return Decimal(str(value or "0"))


def build(runs: Mapping[str, Mapping[str, Any]], packs: Mapping[str, RulePack]) -> dict[str, Any]:
    """`runs`: scheme -> API run payload (liabilities, disallowances); `packs`: scheme -> the pack each run used."""
    employee, employer = [], []
    totals: dict[str, dict[str, Decimal]] = defaultdict(lambda: {"employee": Decimal("0"), "employer": Decimal("0")})
    notes = []
    for scheme in sorted(runs):
        run, pack = runs[scheme], packs[scheme]
        fund = FUNDS[scheme]
        disallowed = {row["month"]: _d(row["amount"]) for row in run["disallowances"]}
        test_date = date.fromisoformat(pack.employer_test["date"])
        partial = False
        for item in run["liabilities"]:
            month, share, due, deposited = item["month"], _d(item["employee_share"]), _d(item["due_total"]), _d(item["deposited"])
            paid_in_full = item.get("employee_share_paid_on")
            if paid_in_full or not due:
                paid = share if paid_in_full else Decimal("0")
            else:
                stated = item.get("employee_share_deposited")  # missing in runs stored before challans carried accounts
                paid = _d(stated) if stated is not None else min(share, deposited * share / due)
                partial = partial or item.get("employee_share_prorated", deposited > 0)
            employee.append({
                "fund": fund, "scheme": scheme, "month": month, "sum_received": share.quantize(CENT), "due_date": item["due_date"],
                "amount_paid": paid.quantize(CENT), "date_of_payment": item.get("paid_on"), "disallowed": disallowed.get(month, Decimal("0")).quantize(CENT),
            })
            totals[fund]["employee"] += disallowed.get(month, Decimal("0"))
            share_er = _d(item["employer_share"])
            all_paid_on = item.get("contributions_paid_on", paid_in_full)
            late = share_er > 0 and (not all_paid_on or date.fromisoformat(all_paid_on) > test_date)
            employer.append({
                "fund": fund, "scheme": scheme, "month": month, "employer_share": share_er.quantize(CENT), "test_date": test_date.isoformat(),
                "date_of_payment": all_paid_on, "disallowed": (share_er if late else Decimal("0")).quantize(CENT),
            })
            totals[fund]["employer"] += share_er if late else Decimal("0")
        if partial:
            notes.append(f"{fund}: part payments are split between employee and employer shares pro rata.")
        from_books = [item["month"] for item in run["liabilities"] if item.get("source") == "books"]
        if from_books:
            notes.append(f"{fund}: no return is loaded for {', '.join(from_books)}, so those shares are taken from the books. Load the returns before relying on them.")
        if not pack.signed_off:
            notes.append(f"{fund}: rule pack {pack.version} is not signed off.")
    first = packs[sorted(runs)[0]]
    for scheme in sorted(set(FUNDS) - set(runs)):
        notes.append(f"No {scheme.upper()} run yet: {FUNDS[scheme]} is left out.")
    if first.law == "itax2025":
        notes.append("Form 26 clause numbers are from an unofficial copy of the form; check them against the Income-tax Rules 2026 as notified.")
    return {
        "law": first.law,
        "employee_form": first.share_test["form"], "employee_section": first.share_test["section"],
        "employer_form": first.employer_test["form"], "employer_section": first.employer_test["section"],
        "employee": employee, "employer": employer,
        "totals": [{"fund": fund, "employee_disallowed": values["employee"].quantize(CENT), "employer_disallowed": values["employer"].quantize(CENT)} for fund, values in sorted(totals.items())],
        "notes": notes,
    }


def to_xlsx(schedule: Mapping[str, Any]) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "Employee share"
    sheet.append([f"{schedule['employee_form']} (s.{schedule['employee_section']})"])
    sheet.append(["Nature of fund", "Wage month", "Sum received from employees", "Due date for payment", "Actual amount paid", "Actual date of payment", "Disallowed"])
    for row in schedule["employee"]:
        sheet.append([row["fund"], row["month"], float(row["sum_received"]), str(row["due_date"]), float(row["amount_paid"]), str(row["date_of_payment"] or ""), float(row["disallowed"])])
    sheet = book.create_sheet("Employer share")
    sheet.append([f"{schedule['employer_form']} (s.{schedule['employer_section']})"])
    sheet.append(["Nature of fund", "Wage month", "Employer contribution", "Pay by", "Date paid in full", "Disallowed"])
    for row in schedule["employer"]:
        sheet.append([row["fund"], row["month"], float(row["employer_share"]), row["test_date"], str(row["date_of_payment"] or ""), float(row["disallowed"])])
    sheet = book.create_sheet("Totals")
    sheet.append(["Nature of fund", "Employee share disallowed", "Employer share disallowed"])
    for row in schedule["totals"]:
        sheet.append([row["fund"], float(row["employee_disallowed"]), float(row["employer_disallowed"])])
    if schedule["notes"]:
        sheet = book.create_sheet("Notes")
        sheet.append(["Note"])
        for note in schedule["notes"]:
            sheet.append([note])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
