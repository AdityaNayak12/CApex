from datetime import date
from decimal import Decimal

from app.payroll import rulepack
from app.payroll.engine import compute_esi, contribution_period, esi_share
from app.payroll.parsers import parse_challans, parse_esi_return, parse_register
from payroll_fixtures import challans_csv, esi_return_csv, register_csv

IP1, IP3, IP4, IP5, IP9 = "1100000001", "1100000003", "1100000004", "1100000005", "1100000009"


def _run(pack_on, register, returns, challans, as_of):
    pack = rulepack.pack_for_date(pack_on, "esi")
    rows = [(e, n, "", m, g, g // 2, 0, ip, esi) for e, n, m, g, ip, esi in register]
    return compute_esi(pack, parse_register(register_csv(rows), "r.csv"),
                       {month: parse_esi_return(esi_return_csv([(ip, "X", 26, wages, 0) for ip, wages in members]), "mc.csv") for month, members in returns.items()},
                       parse_challans(challans_csv(challans), "c.csv") if challans else [], as_of=as_of)


def _codes(result):
    return sorted((e["code"], e["period"], e["employee_id"] or e["uan"]) for e in result["exceptions"])


def test_contribution_periods_and_rounding():
    assert [contribution_period(m) for m in ("2026-04", "2026-09", "2026-10", "2027-03")] == ["2026-04", "2026-04", "2026-10", "2026-10"]
    assert esi_share(Decimal("15000"), Decimal("0.0075")) == Decimal("113")  # 112.50 rounds up
    assert esi_share(Decimal("18000"), Decimal("0.0075")) == Decimal("135")


def test_fy2026_27_scenarios():
    result = _run(date(2026, 4, 1), [
        ("E1", "Asha", "2026-04", 18000, IP1, 135),   # covered
        ("E1", "Asha", "2026-07", 24000, IP1, 0),     # above the ceiling but still covered to September
        ("E1", "Asha", "2026-08", 24000, IP1, 180),   # no contribution file loaded
        ("E1", "Asha", "2026-10", 24000, IP1, 0),     # new period above the ceiling: not covered
        ("E2", "Ravi", "2026-04", 30000, "", 0),      # never covered
        ("E3", "Mohan", "2026-04", 15000, "", 0),     # covered, no IP number
        ("E4", "Neha", "2026-04", 19999, IP4, 150),   # deducted right; file shows other wages
        ("E5", "Kiran", "2026-04", 16000, IP5, 120),  # missing from the file
    ], {"2026-04": [(IP1, 18000), (IP4, 19000), (IP9, 5000)], "2026-07": [(IP1, 24000)]},
        [("2026-04", "ESIC-APR", "15/07/2026", "", 1681)], as_of=date(2027, 3, 31))

    assert _codes(result) == [
        ("LATE_DEPOSIT", "2026-04", None),
        ("NOT_DEPOSITED", "2026-07", None),
        ("NOT_DEPOSITED", "2026-08", None),
        ("NOT_ENROLLED", "2026-04", "E3"),
        ("NOT_IN_RETURN", "2026-04", "E5"),
        ("NO_RETURN", "2026-08", None),
        ("RETURN_VS_REGISTER", "2026-04", IP9),
        ("RETURN_VS_REGISTER", "2026-04", "E4"),
        ("UNDER_DEDUCTED", "2026-07", "E1"),
    ]
    by_code = {(e["code"], e["period"]): e for e in result["exceptions"]}
    assert by_code[("NOT_ENROLLED", "2026-04")]["amount"] == Decimal("113.00")
    assert by_code[("UNDER_DEDUCTED", "2026-07")]["amount"] == Decimal("180.00")
    assert "Covered since 2026-04" in by_code[("UNDER_DEDUCTED", "2026-07")]["explanation"]
    late = by_code[("LATE_DEPOSIT", "2026-04")]
    assert late["amount"] == Decimal("1681.00")  # 135 + 143 + 38 employee, 3.25% of 42,000 employer
    assert late["interest"] == Decimal("33.71")  # 1,681 x 12% x 61/365
    assert late["damages"] == Decimal("34.18")  # 1% a month for 61/30 months
    assert by_code[("NOT_DEPOSITED", "2026-07")]["amount"] == Decimal("960.00")

    months = {row["month"]: row for row in result["liabilities"]}
    assert (months["2026-04"]["employee_share"], months["2026-04"]["employer_share"]) == (Decimal("316"), Decimal("1365"))
    assert months["2026-10"]["employees"] == 0 and months["2026-10"]["due_total"] == 0
    assert [(d["month"], d["amount"]) for d in result["disallowances"]] == [("2026-07", Decimal("180")), ("2026-08", Decimal("180"))]
    assert {g["key"]: g["passed"] for g in result["summary"]["gates"]} == {"returns_loaded": False, "statutory_minimum": False, "returns_vs_register": False, "deposits": False}
    assert result["summary"]["gates"][0]["label"] == "Every wage month in the register has an ESI contribution file"


def test_fy2025_26_damages_are_capped_at_the_arrears():
    result = _run(date(2025, 4, 1), [("E1", "Asha", "2025-04", 20000, IP1, 150)], {"2025-04": [(IP1, 20000)]}, [], as_of=date(2030, 1, 1))
    unpaid = next(e for e in result["exceptions"] if e["code"] == "NOT_DEPOSITED")
    assert unpaid["amount"] == Decimal("800.00") and unpaid["damages"] == Decimal("800.00")  # 25% a year for 4+ years, capped
    assert result["disallowances"][0]["section"] == "36(1)(va)"


def test_employer_share_is_rounded_once_on_the_months_wages():
    # As on the ESIC report: 3.25% of 30,002 is 975.07, so 976 is due. Rounding up per person would ask for 978 and call the paid month short.
    staff = [("E1", "Asha", "2026-04", 10001, IP1, 76), ("E3", "Mohan", "2026-04", 10001, IP3, 76), ("E4", "Neha", "2026-04", 10000, IP4, 75)]
    for returns in ({"2026-04": [(ip, gross) for _, _, _, gross, ip, _ in staff]}, {}):
        result = _run(date(2026, 4, 1), staff, returns, [("2026-04", "ESIC-1", "10/05/2026", "", 1203)], as_of=date(2027, 3, 31))
        assert result["liabilities"][0]["employer_share"] == Decimal("976")
        assert "NOT_DEPOSITED" not in {e["code"] for e in result["exceptions"]} and result["disallowances"] == []


def test_clean_month_passes_every_gate():
    result = _run(date(2026, 4, 1), [("E1", "Asha", "2026-04", 18000, IP1, 135), ("E3", "Mohan", "2026-04", 20000, IP3, 150)],
                  {"2026-04": [(IP1, 18000), (IP3, 20000)]}, [("2026-04", "ESIC-1", "10/05/2026", "", 1520)], as_of=date(2027, 3, 31))
    assert result["exceptions"] == [] and result["disallowances"] == []
    assert all(g["passed"] for g in result["summary"]["gates"])
