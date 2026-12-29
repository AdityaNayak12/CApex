from datetime import date
from decimal import Decimal

from app.db.models import LedgerAccount
from app.payroll import rulepack
from app.payroll.engine import compute, compute_esi
from app.payroll.ledgers import payroll_role
from app.payroll.parsers import parse_challans, parse_ecr, parse_esi_return, parse_register
from payroll_fixtures import challans_csv, ecr_text, esi_return_csv, register_csv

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
    assert [(e["code"], e["period"], e["amount"]) for e in result["exceptions"]] == [
        ("BOOKS_VS_RETURN", "2026-05", Decimal("100.00")), ("YEAR_END_PAYABLE", "year-end", Decimal("500.00")), ("BOOKS_EMPLOYER_COST", "year", Decimal("2375.00"))]
    assert "No employer PF expense was found" in result["exceptions"][-1]["explanation"]
    tied = result["summary"]["books"]
    assert (tied["ledgers"], tied["closing_payable"], tied["expected_payable"], tied["includes_charges"], tied["challans_checked"]) == (["PF Payable"], Decimal("500"), Decimal("0"), False, False)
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


def test_a_challan_above_the_dues_is_flagged():
    over = _one(("", 5175, 3350, 500, 1250, 75, 0))
    assert [(e["code"], e["amount"], e["lineage"]["trrns"]) for e in over["exceptions"]] == [("EXCESS_DEPOSIT", Decimal("1000.00"), ["T0"])]
    assert "A/c 1 is over by 1000." in over["exceptions"][0]["explanation"] and over["disallowances"] == []
    assert not next(g for g in over["summary"]["gates"] if g["key"] == "deposits")["passed"]
    assert [(e["code"], e["amount"]) for e in _one(("", 5175))["exceptions"]] == [("EXCESS_DEPOSIT", Decimal("1000.00"))]  # total only
    assert _one(("", 4177))["exceptions"] == []  # within the tolerance and the rounding of charges
    # An excess in one account and a shortfall in another are both raised, and so is an account with no dues.
    assert [(e["code"], e["amount"]) for e in _one(("", 4175, 2750, 500, 850, 75, 0))["exceptions"]] == [("NOT_DEPOSITED", Decimal("400.00")), ("EXCESS_DEPOSIT", Decimal("400.00"))]
    assert "A/c 22 is over by 200." in _one(("", 4375, 2350, 500, 1250, 75, 200))["exceptions"][0]["explanation"]
    # With no return or register the dues are not known, so nothing can be called an excess.
    assert {e["code"] for e in _from_books({}, [("2026-05", "T1", "15/06/2026", "", 5175)])["exceptions"]} == {"NO_RETURN", "BOOKS_VS_CHALLANS"}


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
    books = {"ledgers": ["PF Payable"], "months": {"2026-05": {"credits": Decimal("4175"), "debits": Decimal("4175"), "expense": Decimal("2375")}}, "closing_payable": Decimal("0")}
    args = (pack, parse_register(register_csv(ONE), "r.csv"), {"2026-05": parse_ecr(ecr_text(ONE_ECR["2026-05"]))})
    paid = compute(*args, challans, as_of=date(2027, 3, 31), books=books, period_end=date(2027, 3, 31))
    assert paid["exceptions"] == [] and paid["summary"]["books"]["includes_charges"] is True
    unpaid = compute(*args, challans, as_of=date(2027, 3, 31), books={**books, "closing_payable": Decimal("4175")}, period_end=date(2026, 5, 31))
    assert [e["code"] for e in unpaid["exceptions"]] == [] and unpaid["summary"]["books"]["expected_payable"] == Decimal("4175")


def _amounts(credits=0, debits=0, expense=0, salary=0):
    return {key: Decimal(value) for key, value in (("credits", credits), ("debits", debits), ("expense", expense), ("salary", salary))}


def _from_books(months, challans=(), *, ecrs=None, period_end=date(2027, 3, 31), **books):
    """A PF run with no payroll register."""
    paid = parse_challans(challans_csv(list(challans)), "c.csv") if challans else []
    books = {"ledgers": ["PF Payable"], "months": months, "payments": [c for c in paid if c["paid_on"] <= period_end], **books}
    return compute(rulepack.pack_for_date(date(2026, 4, 1)), [], {m: parse_ecr(ecr_text(rows)) for m, rows in (ecrs or {}).items()}, paid, as_of=period_end, books=books, period_end=period_end)


def test_without_a_register_the_payroll_comes_from_the_ecr():
    ecrs = {"2026-05": [(U2, "RAVI", 20000, 15000, 1800), (U1, "ASHA", 30000, 12000, 1440)]}  # Asha: half of 30,000 is 15,000
    result = compute(rulepack.pack_for_date(date(2026, 4, 1)), [], {m: parse_ecr(ecr_text(rows)) for m, rows in ecrs.items()},
                     parse_challans(challans_csv([("2026-05", "T1", "15/06/2026", 3240, 7115)]), "c.csv"), as_of=date(2027, 3, 31))
    assert [(e["code"], e["uan"], e["amount"], e["lineage"]["ecr_rows"], e["lineage"]["register_rows"]) for e in result["exceptions"]] == [("WAGE_50PCT_ADDBACK", U1, Decimal("360.00"), [2], [])]
    assert result["summary"]["has_register"] is False and result["summary"]["employees"] == 2
    assert result["liabilities"][0]["source"] == "return" and result["liabilities"][0]["employees"] == 2
    assert [g["key"] for g in result["summary"]["gates"]] == ["returns_loaded", "statutory_minimum", "deposits"]  # nothing to compare the ECR with


def test_without_a_register_or_return_the_payroll_comes_from_the_books():
    months = {"2026-05": _amounts(4175, 0, 2375, 20000), "2026-06": _amounts(4175, 4175, 0, 20000)}
    result = _from_books(months, [("2026-05", "T1", "15/06/2026", "", 4175)], closing_payable=Decimal("4175"))
    may, june = result["liabilities"]
    assert (may["source"], may["employee_share"], may["employer_share"], may["employee_share_estimated"]) == ("books", Decimal("1800"), Decimal("2375"), False)
    assert (june["employee_share"], june["employee_share_estimated"]) == (Decimal("2004"), True)  # no expense ledger: 12 of 25 parts
    assert _codes(result) == [("NOT_DEPOSITED", "2026-06", None), ("NO_RETURN", "2026-05", None), ("NO_RETURN", "2026-06", None)]
    assert next(e for e in result["exceptions"] if e["code"] == "NOT_DEPOSITED")["amount"] == Decimal("4175.00")
    assert [d["month"] for d in result["disallowances"]] == ["2026-06"]
    books = result["summary"]["books"]
    assert [(r["month"], r["salary"], r["credited"], r["paid"], r["challans"]) for r in books["months"]] == [
        ("2026-05", Decimal("20000"), Decimal("4175"), Decimal("0"), Decimal("0")), ("2026-06", Decimal("20000"), Decimal("4175"), Decimal("4175"), Decimal("4175"))]
    assert (books["total"]["credited"], books["total"]["paid"], books["total"]["challans"]) == (Decimal("8350"), Decimal("4175"), Decimal("4175"))


def test_book_payments_are_checked_against_challans():
    ecrs = {"2026-05": ONE_ECR["2026-05"]}
    split = ("2026-05", "T1", "15/06/2026", 1800, 4175, 2350, 500, 1250, 75, 0)

    def found(paid, **books):
        result = _from_books({"2026-05": _amounts(4175), **paid}, [split], ecrs=ecrs, **books)
        return [(e["period"], e["amount"], e["explanation"]) for e in result["exceptions"] if e["code"] == "BOOKS_VS_CHALLANS"]

    assert found({"2026-06": _amounts(debits=4175)}) == []
    assert found({"2026-06": _amounts(debits=3600)}) == []  # the ledger carries contributions only; charges went to expense
    [(period, amount, why)] = found({"2026-06": _amounts(debits=4000)})
    assert (period, amount) == ("2026-06", Decimal("175.00")) and "4,000.00 in 2026-06; challans paid then come to 4,175.00" in why
    dates = found({"2026-07": _amounts(debits=4175)})
    assert [d[0] for d in dates] == ["2026-06", "2026-07"] and all("difference in dates" in d[2] for d in dates)
    [(period, amount, why)] = found({"2026-04": _amounts(debits=900), "2026-06": _amounts(debits=4175)}, opening_payable=Decimal("900"))
    assert (period, amount) == ("2026-04", Decimal("900.00")) and "opened with 900.00 payable" in why
    none = _from_books({"2026-06": _amounts(debits=4175)})
    assert [(e["code"], e["period"]) for e in none["exceptions"]] == [("BOOKS_VS_CHALLANS", "year")] and "no challan paid then is loaded" in none["exceptions"][0]["explanation"]


def test_employer_cost_in_the_books_is_checked_against_the_return():
    split = ("2026-05", "T1", "15/06/2026", 1800, 4175, 2350, 500, 1250, 75, 0)

    def found(may, june, **books):
        result = _from_books({"2026-05": may, "2026-06": june}, [split], ecrs=ONE_ECR, closing_payable=Decimal("0"), **books)
        return [(e["code"], e["period"], e["amount"], e["explanation"]) for e in result["exceptions"]]

    assert found(_amounts(4175, 0, 2375), _amounts(0, 4175)) == []
    assert found(_amounts(3600, 0, 1800), _amounts(0, 3600, 575)) == []  # charges booked to expense when paid, a month later
    [(code, period, amount, why)] = found(_amounts(3600, 0, 1800), _amounts(0, 3600))
    assert (code, period, amount) == ("BOOKS_EMPLOYER_COST", "year", Decimal("575.00")) and "no PF ledger carries them" in why
    [(code, period, amount, why)] = found(_amounts(4175, 0, 3375), _amounts(0, 4175))
    assert (code, period, amount) == ("BOOKS_EMPLOYER_COST", "2026-05", Decimal("1000.00")) and "employee share of 800.00 in the books against 1,800.00 per the ECR" in why
    [(_, period, _, why)] = found(_amounts(3600, 0, 3375), _amounts(0, 3600))
    assert period == "year" and "employee share of 800.00 in the books against 1,800.00" in why
    # Opposite errors in two months do not cancel, and a cost in a month with no dues is raised.
    assert [f[:3] for f in found(_amounts(4175, 0, 2275), _amounts(0, 4175, 100))] == [("BOOKS_EMPLOYER_COST", "2026-05", Decimal("100.00")), ("BOOKS_EMPLOYER_COST", "2026-06", Decimal("100.00"))]


def test_refunds_of_advances_are_not_an_employer_cost():
    ecr = [{**member, "refund": Decimal("400")} for member in parse_ecr(ecr_text(ONE_ECR["2026-05"]))]
    challans = parse_challans(challans_csv([("2026-05", "T1", "15/06/2026", "", 4575, 2750, 500, 1250, 75, 0)]), "c.csv")
    books = {"ledgers": ["PF Payable"], "months": {"2026-05": _amounts(4575, 0, 2375), "2026-06": _amounts(0, 4575)}, "payments": challans, "closing_payable": Decimal("0")}
    result = compute(rulepack.pack_for_date(date(2026, 4, 1)), [], {"2026-05": ecr}, challans, as_of=date(2027, 3, 31), books=books, period_end=date(2027, 3, 31))
    assert "BOOKS_EMPLOYER_COST" not in {e["code"] for e in result["exceptions"]}


def test_imported_books_without_a_payable_ledger_are_raised():
    result = _from_books({"2026-05": _amounts(salary=20000)}, [("2026-05", "T1", "15/06/2026", 1800, 4175)], ecrs=ONE_ECR, ledgers=[])
    assert [(e["code"], e["period"]) for e in result["exceptions"]] == [("NO_PAYABLE_LEDGER", "year")] and result["summary"]["books"] is None
    assert [(g["key"], g["passed"]) for g in result["summary"]["gates"]][-1] == ("books", False)


def test_payable_ledgers_are_recognised_with_dots_and_spaces():
    def role(name):
        return payroll_role(LedgerAccount(name=name, group_name="Duties & Taxes"))

    assert {role(name) for name in ("PF Payable", "EPF Payable", "P.F. Payable", "E.P.F. Payable", "P F Payable", "EPFO Payable", "Provident Fund")} == {"pf_payable"}
    assert {role(name) for name in ("ESI Payable", "ESIC Payable", "E.S.I. Payable", "E.S.I.C. Payable", "E S I Payable")} == {"esi_payable"}
    assert {role(name) for name in ("PPF Account", "Step Fund", "TDS Payable", "Profession Tax", "UPF Dues", "Design Dues")} == {None}


def test_a_trial_balances_own_group_names_leave_the_ledger_name_to_decide():
    def role(name, *groups):
        return payroll_role(LedgerAccount(name=name, group_name=groups[0], group_path=[{"name": group} for group in groups]))

    assert role("PF Payable", "Statutory Dues", "Liabilities") == "pf_payable"
    assert role("PF Contribution", "Employee Cost", "Expenses") == "pf_expense"
    assert role("PF Deposit", "Deposits", "Current Assets") is None


def test_a_trial_balance_is_compared_for_the_year():
    challan = [("2027-03", "T1", "13/04/2027", 1800, 4175)]
    tb = {"basis": "trial_balance", "opening_payable": Decimal("4000"), "closing_payable": Decimal("4175"), "period_months": ["2027-02", "2027-03"]}
    ecrs = {"2027-03": ONE_ECR["2026-05"]}
    partly = _from_books({}, challan, ecrs=ecrs, totals=_amounts(8350, 8175, 4750, 40000), **tb)
    by_code = {e["code"]: e for e in partly["exceptions"]}
    assert set(by_code) == {"NO_RETURN", "BOOKS_VS_CHALLANS"}  # the closing payable is exactly March, paid in April
    assert "No ECR loaded for 2027-02;" in by_code["NO_RETURN"]["explanation"] and by_code["NO_RETURN"]["amount"] == Decimal("4175.00")
    assert by_code["BOOKS_VS_CHALLANS"]["amount"] == Decimal("8175.00")
    labels = {g["key"]: g["label"] for g in partly["summary"]["gates"]}
    assert labels["books"] == "Year-end payable agrees with the contributions not yet paid"  # not "agree with the returns": one is missing
    assert partly["summary"]["books"]["months"] == [] and partly["summary"]["books"]["total"]["employee_share"] == Decimal("3600")
    both = {**ecrs, "2027-02": ONE_ECR["2026-05"]}
    gap = _from_books({}, challan, ecrs=both, totals=_amounts(9000, 8175), **tb)
    assert [e["amount"] for e in gap["exceptions"] if e["code"] == "BOOKS_VS_RETURN"] == [Decimal("650.00")]
    cost = _from_books({}, challan, ecrs=both, totals=_amounts(8350, 8175, 5750), **tb)
    assert [(e["period"], e["amount"]) for e in cost["exceptions"] if e["code"] == "BOOKS_EMPLOYER_COST"] == [("year", Decimal("1000.00"))]
    unknown = _from_books({}, challan, ecrs=ecrs, totals=None, **tb)  # no Debit and Credit columns
    assert [e["code"] for e in unknown["exceptions"]] == ["NO_RETURN"] and unknown["summary"]["books"]["total"] is None
    assert "books_vs_challans" not in [g["key"] for g in unknown["summary"]["gates"]]


def test_provisional_challan_gives_the_employee_share_but_no_deposit():
    draft = {"trrn": "T1", "month": "2026-05", "paid_on": None, "employee_share": Decimal("1800"), "total": Decimal("4175"), "ac1": Decimal("2350"), "ac2": Decimal("500"), "ac10": Decimal("1250"),
             "ac21": Decimal("75"), "ac22": Decimal("0"), "penal": Decimal("0"), "source_row_number": 1}
    pack = rulepack.pack_for_date(date(2026, 4, 1))
    ecrs = {"2026-05": parse_ecr(ecr_text(ONE_ECR["2026-05"]))}
    unpaid = compute(pack, [], ecrs, [draft], as_of=date(2027, 3, 31))
    [missing] = [e for e in unpaid["exceptions"] if e["code"] == "NOT_DEPOSITED"]
    assert missing["amount"] == Decimal("4175.00") and "Provisional challan T1 was generated, but no payment receipt" in missing["explanation"]
    # A/c 1 is 50 short, so the employee share is proven only by what the provisional challan states.
    receipt = {**draft, "paid_on": date(2026, 6, 15), "employee_share": None, "ac1": Decimal("2300"), "total": Decimal("4125")}
    alone = compute(pack, [], ecrs, [receipt], as_of=date(2027, 3, 31))
    paired = compute(pack, [], ecrs, [draft, receipt], as_of=date(2027, 3, 31))
    assert [d["amount"] for d in alone["disallowances"]] == [Decimal("1800")] and paired["disallowances"] == []


def test_esi_without_a_register_uses_the_return_or_the_books():
    pack = rulepack.pack_for_date(date(2026, 4, 1), "esi")
    filed = {"2026-05": parse_esi_return(esi_return_csv([("1100000001", "Asha", 31, 26495, "")]), "mc.csv")}  # above the ceiling: covered since April
    books = {"ledgers": ["ESI Payable"], "months": {"2026-05": _amounts(1061, 0, 862), "2026-06": _amounts(400, 0, 325)}, "closing_payable": None}
    result = compute_esi(pack, [], filed, [], as_of=date(2027, 3, 31), books=books, period_end=date(2027, 3, 31))
    assert [(r["month"], r["source"], r["employees"], r["employee_share"], r["employer_share"]) for r in result["liabilities"]] == [
        ("2026-05", "return", 1, Decimal("199"), Decimal("862")), ("2026-06", "books", 0, Decimal("75"), Decimal("325"))]
    assert {e["code"] for e in result["exceptions"]} == {"NOT_DEPOSITED", "NO_RETURN"}
    assert [g["key"] for g in result["summary"]["gates"]] == ["returns_loaded", "deposits", "books"]
