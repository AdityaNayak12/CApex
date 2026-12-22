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
        [("2026-04", "1000000000001", "20/05/2026", 3840, 8340)], as_of=date(2026, 12, 31))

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
    assert late["amount"] == Decimal("8340.00")  # 7,680 contributions + 500 admin (the minimum) + 160 EDLI
    assert late["interest"] == Decimal("13.71")  # 8,340 x 12% x 5/365
    assert late["damages"] == Decimal("3.48")  # 0.25% a month for 5/30 of a month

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
                  [("2025-10", "1000000000002", "16/11/2025", 1440, 3440)], as_of=date(2026, 3, 31))
    assert [e["code"] for e in result["exceptions"]] == ["LATE_DEPOSIT"]
    assert result["exceptions"][0]["damages"] == Decimal("1.15")  # flat 1% a month for 1/30 of a month
    assert [(d["month"], d["amount"], d["section"], d["paid_on"]) for d in result["disallowances"]] == [("2025-10", Decimal("1440"), "36(1)(va)", date(2025, 11, 16))]


def test_clean_month_passes_every_gate():
    result = _run(date(2026, 4, 1), [("E2", "Ravi", U2, "2026-05", 20000, 15000, 1800)], {"2026-05": [(U2, "RAVI", 20000, 15000, 1800)]},
                  [("2026-05", "1000000000003", "15/06/2026", 1800, 4175)], as_of=date(2027, 3, 31))
    assert result["exceptions"] == [] and result["disallowances"] == []
    assert all(g["passed"] for g in result["summary"]["gates"])


def test_books_tie_out_flags_monthly_and_year_end_differences():
    pack = rulepack.pack_for_date(date(2026, 4, 1))
    register = parse_register(register_csv([("E2", "Ravi", U2, "2026-04", 20000, 15000, 1800)]), "r.csv")
    ecrs = {"2026-04": parse_ecr(ecr_text([(U2, "RAVI", 20000, 15000, 1800)]))}
    challans = parse_challans(challans_csv([("2026-04", "1000000000001", "10/05/2026", 1800, 4175)]), "c.csv")
    books = {"ledgers": ["PF Payable"], "months": {"2026-04": {"credits": Decimal("3600"), "debits": Decimal("3600")}, "2026-05": {"credits": Decimal("100"), "debits": Decimal("0")}},
             "closing_payable": Decimal("500")}
    result = compute(pack, register, ecrs, challans, as_of=date(2027, 3, 31), books=books, period_end=date(2027, 3, 31))
    assert _codes(result) == [("BOOKS_VS_RETURN", "2026-05", None), ("YEAR_END_PAYABLE", "year-end", None)]
    assert [e["amount"] for e in result["exceptions"]] == [Decimal("100.00"), Decimal("500.00")]
    assert result["summary"]["books"] == {"ledgers": ["PF Payable"], "closing_payable": Decimal("500"), "expected_payable": Decimal("0"), "includes_charges": False}
    gates = {g["key"]: g["passed"] for g in result["summary"]["gates"]}
    assert gates["books"] is False and gates["deposits"] is True


# One employee on 15,000: A/c 1 = 1,800 + 550, A/c 10 = 1,250, A/c 2 = 500 (the minimum), A/c 21 = 75; 4,175 in all.
ONE = [("E2", "Ravi", U2, "2026-05", 20000, 15000, 1800)]
ONE_ECR = {"2026-05": [(U2, "RAVI", 20000, 15000, 1800)]}


def _one(*challans):
    return _run(date(2026, 4, 1), ONE, ONE_ECR, [("2026-05", f"T{n}", "15/06/2026", *amounts) for n, amounts in enumerate(challans)], date(2027, 3, 31))


def test_charges_do_not_hide_a_contribution_shortfall():
    # 3,775 is more than the 3,600 of contributions, so the total alone used to pass; A/c 1 is 400 short.
    result = _one(("", 3775, 1950, 500, 1250, 75, 0))
    assert [(e["code"], e["amount"]) for e in result["exceptions"]] == [("NOT_DEPOSITED", Decimal("400.00"))]
    assert "A/c 1 is short by 400." in result["exceptions"][0]["explanation"]
    may = result["liabilities"][0]
    assert (may["deposited"], may["contributions_paid_on"], may["employee_share_paid_on"]) == (Decimal("3200"), None, None)
    assert [(row["accounts"], row["due"], row["deposited"]) for row in may["accounts"]] == [
        (["1"], Decimal("2350"), Decimal("1950")), (["10"], Decimal("1250"), Decimal("1250")), (["2"], Decimal("500"), Decimal("500")), (["21"], Decimal("75"), Decimal("75"))]
    assert [row["short"] for row in may["accounts"]] == [True, False, False, False]
    assert [d["amount"] for d in result["disallowances"]] == [Decimal("1800")]


def test_total_only_challan_is_compared_with_contributions_and_charges():
    result = _one(("", 3775))
    assert [(e["code"], e["amount"]) for e in result["exceptions"]] == [("NOT_DEPOSITED", Decimal("400.00"))]
    assert "no account columns" in result["exceptions"][0]["explanation"]
    assert _one(("", 4174))["exceptions"] == []  # within Rs 1 of rounding a member
    assert _one(("", 4175))["disallowances"] == []


def test_a_shortfall_outside_account_1_leaves_the_employee_share_paid():
    short_pension = _one(("", 3775, 2350, 500, 850, 75, 0))
    assert "A/c 10 is short by 400." in short_pension["exceptions"][0]["explanation"] and short_pension["disallowances"] == []
    assert short_pension["liabilities"][0]["contributions_paid_on"] is None  # the employer share is still unpaid for s.43B
    short_admin = _one(("", 4000, 2350, 325, 1250, 75, 0))
    assert [(e["code"], e["amount"]) for e in short_admin["exceptions"]] == [("NOT_DEPOSITED", Decimal("175.00"))]
    assert short_admin["liabilities"][0]["contributions_paid_on"] == date(2026, 6, 15) and short_admin["disallowances"] == []
    # An excess in one account does not cover another, and two challans for a month add up.
    assert "A/c 10 is short by 400." in _one(("", 4175, 2750, 500, 850, 75, 0))["exceptions"][0]["explanation"]
    assert _one(("", 2425, 2350, 0, 0, 75, 0), ("", 1750, 0, 500, 1250, 0, 0))["exceptions"] == []


def test_edli_is_rounded_for_each_member():
    # 0.5% of 10,100 is 50.50, so two members owe 51 + 51, not 101.
    rows = [("E1", "Asha", U1, "2026-05", 20200, 10100, 1212), ("E2", "Ravi", U2, "2026-05", 20200, 10100, 1212)]
    result = _run(date(2026, 4, 1), rows, {"2026-05": [(U1, "ASHA", 20200, 10100, 1212), (U2, "RAVI", 20200, 10100, 1212)]}, [], date(2026, 5, 31))
    assert {row["accounts"][0]: row["due"] for row in result["liabilities"][0]["accounts"]}["21"] == Decimal("102")


def test_refund_of_an_advance_does_not_cover_account_1():
    pack = rulepack.pack_for_date(date(2026, 4, 1))
    ecr = [{**member, "refund": Decimal("400")} for member in parse_ecr(ecr_text(ONE_ECR["2026-05"]))]
    challans = parse_challans(challans_csv([("2026-05", "T1", "15/06/2026", "", 4175, 2350, 500, 1250, 75, 0)]), "c.csv")
    result = compute(pack, parse_register(register_csv(ONE), "r.csv"), {"2026-05": ecr}, challans, as_of=date(2027, 3, 31))
    assert [(e["code"], e["amount"]) for e in result["exceptions"]] == [("NOT_DEPOSITED", Decimal("400.00"))]


def test_challans_stored_without_accounts_still_run():
    pack = rulepack.pack_for_date(date(2026, 4, 1))
    old = [{"trrn": "T1", "month": "2026-05", "paid_on": date(2026, 6, 15), "employee_share": None, "total": Decimal("4175"), "source_row_number": 2}]
    result = compute(pack, parse_register(register_csv(ONE), "r.csv"), {"2026-05": parse_ecr(ecr_text(ONE_ECR["2026-05"]))}, old, as_of=date(2027, 3, 31))
    assert result["exceptions"] == [] and result["liabilities"][0]["deposited"] == Decimal("3600.00")


def test_books_that_carry_the_charges_are_compared_with_charges():
    pack = rulepack.pack_for_date(date(2026, 4, 1))
    challans = parse_challans(challans_csv([("2026-05", "T1", "15/06/2026", "", 4175, 2350, 500, 1250, 75, 0)]), "c.csv")
    books = {"ledgers": ["PF Payable"], "months": {"2026-05": {"credits": Decimal("4175"), "debits": Decimal("4175")}}, "closing_payable": Decimal("0")}
    args = (pack, parse_register(register_csv(ONE), "r.csv"), {"2026-05": parse_ecr(ecr_text(ONE_ECR["2026-05"]))})
    paid = compute(*args, challans, as_of=date(2027, 3, 31), books=books, period_end=date(2027, 3, 31))
    assert paid["exceptions"] == [] and paid["summary"]["books"]["includes_charges"] is True
    unpaid = compute(*args, challans, as_of=date(2027, 3, 31), books={**books, "closing_payable": Decimal("4175")}, period_end=date(2026, 5, 31))
    assert [e["code"] for e in unpaid["exceptions"]] == [] and unpaid["summary"]["books"]["expected_payable"] == Decimal("4175")
