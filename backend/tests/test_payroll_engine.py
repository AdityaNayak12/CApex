from datetime import date
from decimal import Decimal

from app.payroll import rulepack
from app.payroll.engine import compute
from app.payroll.parsers import parse_challans, parse_ecr, parse_register
from payroll_fixtures import challans_csv, ecr_text, register_csv

U1, U2, U5, U9 = "100000000001", "100000000002", "100000000005", "100000000009"


def _run(pack_on, register, ecrs, challans, as_of):
    pack = rulepack.pack_for_date(pack_on)
    return compute(pack, parse_register(register_csv(register), "r.csv"), {m: parse_ecr(ecr_text(rows)) for m, rows in ecrs.items()},
                   parse_challans(challans_csv(challans), "c.csv") if challans else [], as_of=as_of)


def _codes(result):
    return sorted((e["code"], e["period"], e["employee_id"] or e["uan"]) for e in result["exceptions"])


def test_fy2026_27_scenarios():
    result = _run(date(2026, 4, 1), [
        ("E1", "Asha", U1, "2026-04", 30000, 12000, 1440),   # PF on basic only; 50% rule lifts wages to 15,000
        ("E2", "Ravi", U2, "2026-04", 20000, 15000, 1800),   # correct
        ("E3", "Mohan", "", "2026-04", 12000, 8000, 0),      # under the ceiling, no UAN
        ("E4", "Neha", "", "2026-04", 60000, 40000, 0),      # above the ceiling, no UAN: excluded
        ("E5", "Kiran", U5, "2026-09", 40000, 30000, 1800),  # September uses the Rs 25,000 ceiling
    ], {"2026-04": [(U1, "ASHA", 30000, 12000, 1440), (U2, "RAVI", 20000, 15000, 1800), (U9, "STRAY", 5000, 5000, 600)]},
        [("2026-04", "1000000000001", "20/05/2026", 3840, 7680)], as_of=date(2026, 12, 31))

    assert _codes(result) == [
        ("LATE_DEPOSIT", "2026-04", None),
        ("NOT_DEPOSITED", "2026-09", None),
        ("NOT_ENROLLED", "2026-04", "E3"),
        ("NO_RETURN", "2026-09", None),
        ("RETURN_VS_REGISTER", "2026-04", U9),
        ("UNDER_DEDUCTED", "2026-09", "E5"),
        ("WAGE_50PCT_ADDBACK", "2026-04", "E1"),
    ]
    by_code = {e["code"]: e for e in result["exceptions"]}
    assert by_code["WAGE_50PCT_ADDBACK"]["amount"] == Decimal("360.00")
    assert by_code["NOT_ENROLLED"]["amount"] == Decimal("960.00")
    assert by_code["UNDER_DEDUCTED"]["amount"] == Decimal("1200.00")  # 12% of 25,000 = 3,000 due
    late = by_code["LATE_DEPOSIT"]
    assert late["amount"] == Decimal("7680.00")
    assert late["interest"] == Decimal("12.62")  # 7,680 x 12% x 5/365
    assert late["damages"] == Decimal("3.20")  # 0.25% a month for 5/30 of a month

    april, september = result["liabilities"]
    assert (april["employee_share"], april["employer_share"], april["due_date"]) == (Decimal("3840"), Decimal("3840"), date(2026, 5, 15))
    assert september["ceiling"] == Decimal("25000") and not september["has_return"]
    # s.29(1)(e): April was paid before the return due date, so only unpaid September is disallowed.
    assert [(d["month"], d["amount"], d["section"]) for d in result["disallowances"]] == [("2026-09", Decimal("1800"), "29(1)(e)")]
    gates = {g["key"]: g["passed"] for g in result["summary"]["gates"]}
    assert gates == {"returns_loaded": False, "statutory_minimum": False, "returns_vs_register": False, "deposits": False}


def test_fy2025_26_late_employee_share_is_disallowed_and_no_50pct_rule_before_november():
    result = _run(date(2025, 4, 1), [("E1", "Asha", U1, "2025-10", 30000, 12000, 1440)],
                  {"2025-10": [(U1, "ASHA", 30000, 12000, 1440)]},
                  [("2025-10", "1000000000002", "16/11/2025", 1440, 2880)], as_of=date(2026, 3, 31))
    assert [e["code"] for e in result["exceptions"]] == ["LATE_DEPOSIT"]
    assert result["exceptions"][0]["damages"] == Decimal("0.96")  # flat 1% a month for 1/30 of a month
    assert [(d["month"], d["amount"], d["section"], d["paid_on"]) for d in result["disallowances"]] == [("2025-10", Decimal("1440"), "36(1)(va)", date(2025, 11, 16))]


def test_clean_month_passes_every_gate():
    result = _run(date(2026, 4, 1), [("E2", "Ravi", U2, "2026-05", 20000, 15000, 1800)], {"2026-05": [(U2, "RAVI", 20000, 15000, 1800)]},
                  [("2026-05", "1000000000003", "15/06/2026", 1800, 3600)], as_of=date(2027, 3, 31))
    assert result["exceptions"] == [] and result["disallowances"] == []
    assert all(g["passed"] for g in result["summary"]["gates"])


def test_books_tie_out_flags_monthly_and_year_end_differences():
    pack = rulepack.pack_for_date(date(2026, 4, 1))
    register = parse_register(register_csv([("E2", "Ravi", U2, "2026-04", 20000, 15000, 1800)]), "r.csv")
    ecrs = {"2026-04": parse_ecr(ecr_text([(U2, "RAVI", 20000, 15000, 1800)]))}
    challans = parse_challans(challans_csv([("2026-04", "1000000000001", "10/05/2026", 1800, 3600)]), "c.csv")
    books = {"ledgers": ["PF Payable"], "months": {"2026-04": {"credits": Decimal("3600"), "debits": Decimal("3600")}, "2026-05": {"credits": Decimal("100"), "debits": Decimal("0")}},
             "closing_payable": Decimal("500")}
    result = compute(pack, register, ecrs, challans, as_of=date(2027, 3, 31), books=books, period_end=date(2027, 3, 31))
    assert _codes(result) == [("BOOKS_VS_RETURN", "2026-05", None), ("YEAR_END_PAYABLE", "year-end", None)]
    assert [e["amount"] for e in result["exceptions"]] == [Decimal("100.00"), Decimal("500.00")]
    assert result["summary"]["books"] == {"ledgers": ["PF Payable"], "closing_payable": Decimal("500"), "expected_payable": Decimal("0")}
    gates = {g["key"]: g["passed"] for g in result["summary"]["gates"]}
    assert gates["books"] is False and gates["deposits"] is True
