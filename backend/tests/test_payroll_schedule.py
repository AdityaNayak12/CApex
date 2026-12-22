import io
from datetime import date
from decimal import Decimal

from openpyxl import load_workbook

from app.payroll import rulepack, schedule
from app.payroll.engine import compute, compute_esi
from app.payroll.parsers import parse_challans, parse_ecr, parse_esi_return, parse_register
from app.routers.tds import _jsonable
from payroll_fixtures import challans_csv, ecr_text, esi_return_csv, register_csv

U1, IP1 = "100000000001", "1100000001"


def _payload(result):
    return _jsonable({"liabilities": result["liabilities"], "disallowances": result["disallowances"]})


def test_fy2025_26_clause_20b_and_26():
    on = date(2025, 4, 1)
    pf_pack, esi_pack = rulepack.pack_for_date(on, "pf"), rulepack.pack_for_date(on, "esi")
    register = parse_register(register_csv([
        ("E1", "Asha", U1, "2025-04", 20000, 15000, 1800, IP1, 150),
        ("E1", "Asha", U1, "2025-05", 20000, 15000, 1800, IP1, 150),
    ]), "r.csv")
    ecr = parse_ecr(ecr_text([(U1, "ASHA", 20000, 15000, 1800)]))
    pf = compute(pf_pack, register, {"2025-04": ecr, "2025-05": ecr}, parse_challans(challans_csv([("2025-04", "T1", "20/05/2025", "", 4175)]), "c.csv"), as_of=date(2026, 3, 31))
    mc = parse_esi_return(esi_return_csv([(IP1, "Asha", 26, 20000, 0)]), "mc.csv")
    esi = compute_esi(esi_pack, [r for r in register if r["month"] == "2025-04"], {"2025-04": mc},
                      parse_challans(challans_csv([("2025-04", "E1", "10/05/2025", "", 400)]), "e.csv"), as_of=date(2026, 3, 31))

    built = schedule.build({"pf": _payload(pf), "esi": _payload(esi)}, {"pf": pf_pack, "esi": esi_pack})
    assert (built["employee_form"], built["employer_form"]) == ("Form 3CD clause 20(b)", "Form 3CD clause 26")
    april_pf = next(r for r in built["employee"] if r["scheme"] == "pf" and r["month"] == "2025-04")
    assert (april_pf["sum_received"], april_pf["amount_paid"], april_pf["date_of_payment"], april_pf["disallowed"]) == (Decimal("1800.00"), Decimal("1800.00"), "2025-05-20", Decimal("1800.00"))
    esi_row = next(r for r in built["employee"] if r["scheme"] == "esi")
    assert (esi_row["amount_paid"], esi_row["disallowed"]) == (Decimal("75.00"), Decimal("150.00"))  # 400 of 800 paid, split pro rata
    assert built["totals"] == [
        {"fund": "Employees' State Insurance", "employee_disallowed": Decimal("150.00"), "employer_disallowed": Decimal("650.00")},
        {"fund": "Provident Fund", "employee_disallowed": Decimal("3600.00"), "employer_disallowed": Decimal("1800.00")},  # April paid by 31 Oct 2026
    ]
    assert any("pro rata" in note for note in built["notes"]) and any("not signed off" in note for note in built["notes"])

    book = load_workbook(io.BytesIO(schedule.to_xlsx(_jsonable(built))))
    assert book.sheetnames == ["Employee share", "Employer share", "Totals", "Notes"]
    assert [cell.value for cell in book["Totals"][3]] == ["Provident Fund", 3600.0, 1800.0]


def test_fy2026_27_uses_form_26_and_notes_a_missing_scheme():
    pack = rulepack.pack_for_date(date(2026, 4, 1), "pf")
    built = schedule.build({"pf": {"liabilities": [], "disallowances": []}}, {"pf": pack})
    assert (built["law"], built["employee_form"], built["employer_form"]) == ("itax2025", "Form 26 clause 27(b)", "Form 26 clause 32(a)")
    assert any("No ESI run yet" in note for note in built["notes"]) and any("unofficial copy" in note for note in built["notes"])


def test_account_split_separates_the_employee_and_employer_disallowance():
    pack = rulepack.pack_for_date(date(2025, 4, 1), "pf")
    register = parse_register(register_csv([("E1", "Asha", U1, "2025-04", 20000, 15000, 1800)]), "r.csv")
    # A/c 10 is 400 short: the employee share in A/c 1 was paid on time, the employer share was not paid in full.
    challans = parse_challans(challans_csv([("2025-04", "T1", "15/05/2025", "", 3775, 2350, 500, 850, 75, 0)]), "c.csv")
    result = compute(pack, register, {"2025-04": parse_ecr(ecr_text([(U1, "ASHA", 20000, 15000, 1800)]))}, challans, as_of=date(2026, 3, 31))
    built = schedule.build({"pf": _payload(result)}, {"pf": pack})
    assert (built["employee"][0]["amount_paid"], built["employee"][0]["disallowed"]) == (Decimal("1800.00"), Decimal("0.00"))
    assert (built["employer"][0]["date_of_payment"], built["employer"][0]["disallowed"]) == (None, Decimal("1800.00"))
    assert not any("pro rata" in note for note in built["notes"])
