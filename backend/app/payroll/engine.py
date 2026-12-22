"""PF and ESI engines: per employee-month, compare what the law requires, what payroll deducted, what the return
(ECR or ESIC contribution file) shows and what the challans deposited; then deposit timing, interest, estimated
damages and the employee-share tax disallowance. Pure functions of their inputs and the rule pack, like app/tds/engine.py.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from typing import Any, Iterable, Mapping

from app.payroll.rulepack import RulePack

ZERO = Decimal("0")
DAYS_IN_YEAR = Decimal("365")
DAYS_IN_MONTH = Decimal("30")
OWNERS = {
    "NOT_ENROLLED": "client", "UNDER_DEDUCTED": "client", "WAGE_50PCT_ADDBACK": "client",
    "NO_RETURN": "client", "NOT_IN_RETURN": "client", "RETURN_VS_REGISTER": "client",
    "NOT_DEPOSITED": "client", "LATE_DEPOSIT": "client", "BOOKS_VS_RETURN": "client", "YEAR_END_PAYABLE": "client",
}
# scheme -> (name, authority, return)
LABELS = {"pf": ("PF", "EPFO", "ECR"), "esi": ("ESI", "ESIC", "ESI contribution file")}


def rupees(value: Decimal) -> Decimal:
    return value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def _paise(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _exception(code: str, *, explanation: str, period: str, amount: Decimal = ZERO, interest: Decimal = ZERO, damages: Decimal = ZERO,
               employee: Mapping[str, Any] | None = None, uan: str | None = None, register_rows: Iterable[int] = (), ecr_rows: Iterable[int] = (),
               trrns: Iterable[str] = ()) -> dict[str, Any]:
    return {
        "code": code, "owner": OWNERS[code],
        "employee_id": employee["employee_id"] if employee else None,
        "employee_name": employee.get("name") if employee else None,
        "uan": uan if uan is not None else (employee or {}).get("uan"),
        "period": period, "amount": _paise(amount), "interest": _paise(interest), "damages": _paise(damages),
        "explanation": explanation,
        "lineage": {"register_rows": sorted(set(register_rows)), "ecr_rows": sorted(set(ecr_rows)), "trrns": sorted(set(trrns))},
    }


def pf_wages(pack: RulePack, row: Mapping[str, Any]) -> Decimal:
    """Wages under the Code: basic + DA, raised to half of gross when allowances exceed 50% of total pay."""
    if pack.fifty_percent_rule(row["month"]):
        return max(row["basic_da"], row["gross"] / 2)
    return row["basic_da"]


def _late(pack: RulePack, amount: Decimal, due: date, paid: date) -> tuple[int, Decimal, Decimal]:
    days = (paid - due).days
    if days <= 0 or amount <= 0:
        return 0, ZERO, ZERO
    months = Decimal(days) / DAYS_IN_MONTH
    interest = amount * pack.interest_rate * Decimal(days) / DAYS_IN_YEAR
    damages = amount * pack.damages_rate(months) * months
    if pack.damages_capped:
        damages = min(damages, amount)
    return days, interest, damages


def compute(pack: RulePack, register: list[Mapping[str, Any]], ecrs: Mapping[str, list[Mapping[str, Any]]],
            challans: list[Mapping[str, Any]], *, as_of: date, books: Mapping[str, Any] | None = None, period_end: date | None = None) -> dict[str, Any]:
    """ecrs: wage month -> ECR member rows; books: see _books. Returns liabilities (one per wage month), exceptions, disallowances and summary."""
    tolerance = pack.tolerance
    ee_rate = pack.rate("employee")
    exceptions: list[dict[str, Any]] = []
    by_month: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in register:
        by_month[row["month"]].append(row)
    paid_by_month: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for challan in challans:
        paid_by_month[challan["month"]].append(challan)

    liabilities, disallowances = [], []
    for month in sorted(set(by_month) | set(ecrs) | set(paid_by_month)):
        rows, ecr, paid = by_month.get(month, []), ecrs.get(month), paid_by_month.get(month, [])
        ceiling = pack.ceiling(month)
        statutory = ZERO
        for row in rows:
            wages = pf_wages(pack, row)
            expected = rupees(min(wages, ceiling) * ee_rate)
            if not row["uan"]:
                if wages <= ceiling:
                    exceptions.append(_exception("NOT_ENROLLED", period=month, employee=row, amount=expected, register_rows=[row["source_row_number"]],
                                                 explanation=f"{row['employee_id']} has PF wages of {wages:,.2f} (ceiling {ceiling:,.0f}) but no UAN; PF of {expected} was due."))
                continue  # above the ceiling without a UAN: an excluded employee
            statutory += expected
            shortfall = expected - row["employee_pf"]
            if shortfall > tolerance:
                on_basic = rupees(min(row["basic_da"], ceiling) * ee_rate)
                addback = wages > row["basic_da"] and row["employee_pf"] + tolerance >= on_basic
                code = "WAGE_50PCT_ADDBACK" if addback else "UNDER_DEDUCTED"
                why = (f"PF was worked on basic + DA of {row['basic_da']:,.2f}; allowances exceed 50% of gross {row['gross']:,.2f}, so wages are {wages:,.2f}"
                       if addback else f"PF wages {min(wages, ceiling):,.2f} at {ee_rate * 100:g}%")
                exceptions.append(_exception(code, period=month, employee=row, amount=shortfall, register_rows=[row["source_row_number"]],
                                             explanation=f"{row['employee_id']}: employee PF deducted {row['employee_pf']} against {expected} due. {why}."))

        if ecr is None:
            if rows:
                exceptions.append(_exception("NO_RETURN", period=month, register_rows=[r["source_row_number"] for r in rows],
                                             explanation=f"No ECR loaded for wage month {month}; the register has {len(rows)} employees."))
        else:
            in_ecr = {member["uan"]: member for member in ecr}
            in_register = {row["uan"]: row for row in rows if row["uan"]}
            for uan, row in in_register.items():
                member = in_ecr.get(uan)
                if member is None:
                    exceptions.append(_exception("NOT_IN_RETURN", period=month, employee=row, amount=row["employee_pf"], register_rows=[row["source_row_number"]],
                                                 explanation=f"{row['employee_id']} (UAN {uan}) is in the register for {month} but not in the ECR."))
                elif abs(member["ee_share"] - row["employee_pf"]) > tolerance:
                    exceptions.append(_exception("RETURN_VS_REGISTER", period=month, employee=row, amount=abs(member["ee_share"] - row["employee_pf"]),
                                                 register_rows=[row["source_row_number"]], ecr_rows=[member["source_row_number"]],
                                                 explanation=f"{row['employee_id']} (UAN {uan}): ECR employee share {member['ee_share']} vs {row['employee_pf']} deducted in payroll."))
            for uan, member in in_ecr.items():
                if uan not in in_register:
                    exceptions.append(_exception("RETURN_VS_REGISTER", period=month, uan=uan, amount=member["ee_share"], ecr_rows=[member["source_row_number"]],
                                                 explanation=f"UAN {uan} ({member['name']}) is in the ECR for {month} but not in the payroll register."))

        employee_share = sum((m["ee_share"] for m in ecr), ZERO) if ecr is not None else sum((r["employee_pf"] for r in rows if r["uan"]), ZERO)
        employer_share = sum((m["eps_share"] + m["er_share"] for m in ecr), ZERO) if ecr is not None else employee_share  # 12% + 12%
        due_total = employee_share + employer_share
        dues, rounding = _pf_dues(pack, ecr, rows, ceiling, due_total)
        deposit = _deposits(pack, month, due_total=due_total, employee_share=employee_share, paid=paid, as_of=as_of,
                            exceptions=exceptions, disallowances=disallowances, dues=dues, rounding=rounding)
        liabilities.append({
            "month": month, "employees": len(rows), "ceiling": ceiling, "statutory_employee_share": statutory,
            "deducted": sum((r["employee_pf"] for r in rows), ZERO), "employee_share": employee_share, "employer_share": employer_share,
            "due_total": due_total, "has_return": ecr is not None, **deposit,
        })

    return _result(pack, register, liabilities, exceptions, disallowances, _books(pack, liabilities, challans, books, period_end, exceptions))


def _pf_dues(pack: RulePack, ecr: list[Mapping[str, Any]] | None, rows: list[Mapping[str, Any]], ceiling: Decimal,
             due_total: Decimal) -> tuple[dict[tuple[str, ...], Decimal], Decimal]:
    """What the month's PF challans should carry in each account, and the rounding allowance on the charges.
    Without an ECR the pension part is unknown, so A/c 1 and A/c 10 are checked together."""
    if ecr is None:
        wages = [min(pf_wages(pack, row), ceiling) for row in rows if row["uan"]]
        dues = {("ac1", "ac10"): due_total}
        epf_wages, edli_wages = sum(wages, ZERO), wages
    else:
        dues = {("ac1",): sum((m["ee_share"] + m["er_share"] + m["refund"] for m in ecr), ZERO), ("ac10",): sum((m["eps_share"] for m in ecr), ZERO)}
        epf_wages, edli_wages = sum((m["epf_wages"] for m in ecr), ZERO), [m["edli_wages"] for m in ecr]
    if epf_wages > 0:
        dues[("ac2",)] = max(rupees(epf_wages * pack.rate("admin")), pack.admin_minimum)
        dues[("ac21",)] = sum((rupees(wages * pack.rate("edli")) for wages in edli_wages), ZERO)  # rounded per member: EDLI Scheme 2026 para 5(3)
    # shortcut: how EPFO rounds admin charges is not published, so charges may differ by Rs 1 a member; tighten once pilot challans show the rule.
    return dues, Decimal(len(edli_wages))


def esi_share(wages: Decimal, rate: Decimal) -> Decimal:
    """ESI contributions are rounded up to the next rupee."""
    return (wages * rate).quantize(Decimal("1"), rounding=ROUND_CEILING)


def contribution_period(month: str) -> str:
    """Start month of the ESI contribution period (April-September or October-March) holding `month`."""
    year, number = (int(part) for part in month.split("-"))
    if 4 <= number <= 9:
        return f"{year:04d}-04"
    return f"{year if number >= 10 else year - 1:04d}-10"


def compute_esi(pack: RulePack, register: list[Mapping[str, Any]], returns: Mapping[str, list[Mapping[str, Any]]],
                challans: list[Mapping[str, Any]], *, as_of: date, books: Mapping[str, Any] | None = None, period_end: date | None = None) -> dict[str, Any]:
    """returns: wage month -> ESI contribution file rows. Same output shape as compute()."""
    tolerance = pack.tolerance
    ee_rate, er_rate = pack.rate("employee"), pack.rate("employer")
    # An employee is covered from the first month in a contribution period with gross wages within the ceiling to the
    # end of that period, even if wages later rise above it.
    covered_from: dict[tuple[str, str], str] = {}
    for row in sorted(register, key=lambda r: r["month"]):
        key = (row["employee_id"], contribution_period(row["month"]))
        if key not in covered_from and 0 < row["gross"] <= pack.ceiling(row["month"]):
            covered_from[key] = row["month"]

    exceptions: list[dict[str, Any]] = []
    by_month: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in register:
        by_month[row["month"]].append(row)
    paid_by_month: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for challan in challans:
        paid_by_month[challan["month"]].append(challan)

    liabilities, disallowances = [], []
    for month in sorted(set(by_month) | set(returns) | set(paid_by_month)):
        rows, filed, paid = by_month.get(month, []), returns.get(month), paid_by_month.get(month, [])
        ceiling = pack.ceiling(month)
        statutory = ZERO
        covered = []
        for row in rows:
            start = covered_from.get((row["employee_id"], contribution_period(month)))
            if start is None or month < start:
                continue  # wages above the ceiling: not covered this period
            # shortcut: the employee share is not waived for average daily wages up to Rs 176; needs days worked in the register.
            expected = esi_share(row["gross"], ee_rate)
            if not row["ip_number"]:
                exceptions.append(_exception("NOT_ENROLLED", period=month, employee=row, amount=expected, register_rows=[row["source_row_number"]],
                                             explanation=f"{row['employee_id']} is covered by ESI for {month} (gross {row['gross']:,.2f}, ceiling {ceiling:,.0f}) but has no IP number; ESI of {expected} was due."))
                continue
            covered.append(row)
            statutory += expected
            shortfall = expected - row["employee_esi"]
            if shortfall > tolerance:
                carried = f" Covered since {start} for the contribution period, although wages now exceed {ceiling:,.0f}." if row["gross"] > ceiling else ""
                exceptions.append(_exception("UNDER_DEDUCTED", period=month, employee=row, amount=shortfall, uan=row["ip_number"], register_rows=[row["source_row_number"]],
                                             explanation=f"{row['employee_id']}: employee ESI deducted {row['employee_esi']} against {expected} due on gross {row['gross']:,.2f} at {ee_rate * 100:g}%.{carried}"))

        if filed is None:
            if covered:
                exceptions.append(_exception("NO_RETURN", period=month, register_rows=[r["source_row_number"] for r in covered],
                                             explanation=f"No ESI contribution file loaded for wage month {month}; the register has {len(covered)} covered employees."))
        else:
            in_return = {member["ip_number"]: member for member in filed}
            in_register = {row["ip_number"]: row for row in covered}
            for ip_number, row in in_register.items():
                member = in_return.get(ip_number)
                if member is None:
                    exceptions.append(_exception("NOT_IN_RETURN", period=month, employee=row, uan=ip_number, amount=row["employee_esi"], register_rows=[row["source_row_number"]],
                                                 explanation=f"{row['employee_id']} (IP {ip_number}) is covered in the register for {month} but not in the ESI contribution file."))
                elif abs(member["wages"] - row["gross"]) > tolerance:
                    exceptions.append(_exception("RETURN_VS_REGISTER", period=month, employee=row, uan=ip_number, amount=abs(member["wages"] - row["gross"]),
                                                 register_rows=[row["source_row_number"]], ecr_rows=[member["source_row_number"]],
                                                 explanation=f"{row['employee_id']} (IP {ip_number}): wages {member['wages']:,.2f} in the ESI contribution file vs gross {row['gross']:,.2f} in payroll."))
            for ip_number, member in in_return.items():
                if ip_number not in in_register:
                    exceptions.append(_exception("RETURN_VS_REGISTER", period=month, uan=ip_number, amount=member["wages"], ecr_rows=[member["source_row_number"]],
                                                 explanation=f"IP {ip_number} ({member['name']}) is in the ESI contribution file for {month} but is not a covered employee in the payroll register."))

        if filed is not None:
            employee_share = sum((esi_share(m["wages"], ee_rate) for m in filed), ZERO)
            employer_share = sum((esi_share(m["wages"], er_rate) for m in filed), ZERO)
        else:
            employee_share = sum((r["employee_esi"] for r in covered), ZERO)
            employer_share = sum((esi_share(r["gross"], er_rate) for r in covered), ZERO)
        due_total = employee_share + employer_share
        deposit = _deposits(pack, month, due_total=due_total, employee_share=employee_share, paid=paid, as_of=as_of,
                            exceptions=exceptions, disallowances=disallowances)
        liabilities.append({
            "month": month, "employees": len(covered), "ceiling": ceiling, "statutory_employee_share": statutory,
            "deducted": sum((r["employee_esi"] for r in covered), ZERO), "employee_share": employee_share, "employer_share": employer_share,
            "due_total": due_total, "has_return": filed is not None, **deposit,
        })
    return _result(pack, register, liabilities, exceptions, disallowances, _books(pack, liabilities, challans, books, period_end, exceptions))


def _contributions(challan: Mapping[str, Any], due_total: Decimal, charges: Decimal) -> Decimal:
    """The contribution part of a challan: A/c 1 and A/c 10 when the listing has the accounts, else the total less its share of the charges due."""
    if not charges:
        return challan["total"]
    if challan.get("ac1") is not None:
        return challan["ac1"] + challan["ac10"]
    return _paise(challan["total"] * due_total / (due_total + charges))


def _deposits(pack: RulePack, month: str, *, due_total: Decimal, employee_share: Decimal, paid: list[Mapping[str, Any]], as_of: date,
              exceptions: list[dict[str, Any]], disallowances: list[dict[str, Any]], dues: Mapping[tuple[str, ...], Decimal] | None = None,
              rounding: Decimal = ZERO) -> dict[str, Any]:
    """Deposit checks, interest, estimated damages and the employee-share disallowance for one wage month.
    dues (PF): amount due by challan account, so that admin and EDLI charges cannot cover for unpaid contributions."""
    name, authority, _ = LABELS[pack.pack]
    tolerance = pack.tolerance
    dues = dues or {}
    charges = sum(dues.values(), ZERO) - due_total if dues else ZERO  # admin, EDLI and refunds of advances
    total = sum((c["total"] for c in paid), ZERO)
    deposited = sum((_contributions(c, due_total, charges) for c in paid), ZERO)
    due_on = pack.due_date(month)
    paid_on = max((c["paid_on"] for c in paid), default=None)
    trrns = [c["trrn"] for c in paid]

    split = bool(dues and paid) and all(c.get("ac1") is not None for c in paid)
    accounts = [{"accounts": [a.removeprefix("ac") for a in group], "due": due, "deposited": sum((c[a] for c in paid for a in group), ZERO) if split else None}
                for group, due in dues.items()]
    if split:
        gaps = {group: row["due"] - row["deposited"] for group, row in zip(dues, accounts)}
        gaps = {group: gap for group, gap in gaps.items() if gap > tolerance + (ZERO if "ac1" in group or "ac10" in group else rounding)}
        unpaid = sum(gaps.values(), ZERO)
        short = bool(gaps)
        contributions_paid = not any("ac1" in group or "ac10" in group for group in gaps)
        for group, row in zip(dues, accounts):
            row["short"] = group in gaps
    else:
        gaps = {}
        unpaid = due_total + charges - total
        short = not paid or unpaid > tolerance + rounding
        contributions_paid = not short

    if due_total > 0 and short:
        days, interest, damages = _late(pack, unpaid, due_on, as_of)
        parts = f" (contributions {due_total}, charges and refunds of advances {charges})" if charges else ""
        where = "".join(f" A/c {' and '.join(a.removeprefix('ac') for a in group)} is short by {gap}." for group, gap in gaps.items())
        if charges and paid and not split:
            where = " The challan listing has no account columns, so the shortfall cannot be placed in an account; the charges are worked out from wages."
        exceptions.append(_exception("NOT_DEPOSITED", period=month, amount=unpaid, interest=interest, damages=damages, trrns=trrns,
                                     explanation=f"{name} of {due_total + charges} for {month}{parts} was due by {due_on:%d %b %Y}; challans show {total}.{where} {days} days outstanding at {as_of:%d %b %Y}."))
    if paid_on and paid_on > due_on:
        late = min(total, due_total + charges)
        days, interest, damages = _late(pack, late, due_on, paid_on)
        exceptions.append(_exception("LATE_DEPOSIT", period=month, amount=late, interest=interest, damages=damages, trrns=trrns,
                                     explanation=f"{name} for {month} was paid on {paid_on:%d %b %Y}, {days} days after the {due_on:%d %b %Y} due date. Damages are an estimate; {authority} levies them after notice."))

    # The employee share is proven paid when all contributions are, when the challans state it, or when A/c 1 is full; else it is a pro rata estimate.
    stated = [c.get("employee_share") for c in paid]
    prorated = False
    if contributions_paid or (split and not any("ac1" in group for group in gaps)):
        share_in = employee_share
    elif dues and paid and None not in stated:
        share_in = min(employee_share, sum(stated, ZERO))
    else:
        prorated = True
        got, base = (accounts[0]["deposited"], accounts[0]["due"]) if split else (deposited, due_total)
        share_in = min(employee_share, _paise(got * employee_share / base)) if base else ZERO
    share_paid_on = paid_on if paid and not prorated and employee_share - share_in <= tolerance else None

    test = pack.share_test
    test_date = due_on if test["kind"] == "labour_due_date" else date.fromisoformat(test["date"])
    if employee_share > 0 and (share_paid_on is None or share_paid_on > test_date):
        disallowances.append({"month": month, "section": test["section"], "form": test["form"], "employee_share": employee_share,
                              "due_date": due_on, "test_date": test_date, "paid_on": share_paid_on, "amount": employee_share})
    return {"deposited": deposited, "due_date": due_on, "paid_on": paid_on, "trrns": trrns,
            "accounts": accounts, "charges_due": charges, "charges_rounding": rounding,
            "contributions_paid_on": paid_on if paid and contributions_paid else None,
            "employee_share_paid_on": share_paid_on, "employee_share_deposited": share_in, "employee_share_prorated": prorated and deposited > 0}


def _books(pack: RulePack, liabilities: list[dict[str, Any]], challans: list[Mapping[str, Any]], books: Mapping[str, Any] | None,
           period_end: date | None, exceptions: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Tie the scheme's payable ledgers to the returns: monthly credits against contributions due, and the year-end
    payable against contributions not yet paid. books: {"ledgers": [names], "months": {month: {"credits", "debits"}},
    "closing_payable": credit balance or None}."""
    if books is None:
        return None
    name, _, return_name = LABELS[pack.pack]
    tolerance = pack.tolerance
    # Clients book admin and EDLI charges either in the payable ledger or straight to expense: use the basis the year's credits are nearer to.
    credited = sum((amounts.get("credits", ZERO) for amounts in books["months"].values()), ZERO)
    contributions, charges = sum((row["due_total"] for row in liabilities), ZERO), sum((row["charges_due"] for row in liabilities), ZERO)
    with_charges = abs(credited - contributions - charges) < abs(credited - contributions)
    due = {row["month"]: row["due_total"] + (row["charges_due"] if with_charges else ZERO) for row in liabilities}
    rounding = {row["month"]: row["charges_rounding"] for row in liabilities}
    basis = " including admin and EDLI charges" if with_charges else ""
    for month in sorted(set(due) | set(books["months"])):
        booked = books["months"].get(month, {}).get("credits", ZERO)
        if abs(booked - due.get(month, ZERO)) > tolerance + (rounding.get(month, ZERO) if with_charges else ZERO):
            exceptions.append(_exception("BOOKS_VS_RETURN", period=month, amount=abs(booked - due.get(month, ZERO)),
                                         explanation=f"{name} payable ledgers were credited {booked:,.2f} for {month} against {due.get(month, ZERO):,.2f} due per the {return_name}{basis}."))
    closing, expected = books.get("closing_payable"), None
    if closing is not None and period_end is not None:
        expected, margin = ZERO, tolerance
        for row in liabilities:
            paid = [c for c in challans if c["month"] == row["month"] and c["paid_on"] <= period_end]
            left = due[row["month"]] - sum((c["total"] if with_charges else _contributions(c, row["due_total"], row["charges_due"]) for c in paid), ZERO)
            if abs(left) > row["charges_rounding"]:
                expected += left
                margin += row["charges_rounding"]
        if abs(closing - expected) > margin:
            exceptions.append(_exception("YEAR_END_PAYABLE", period="year-end", amount=abs(closing - expected),
                                         explanation=f"{name} payable is {closing:,.2f} in the books at {period_end:%d %b %Y}; contributions due{basis} less challans paid by then leave {expected:,.2f}."))
    return {"ledgers": list(books["ledgers"]), "closing_payable": closing, "expected_payable": expected, "includes_charges": with_charges}


def _result(pack: RulePack, register: list[Mapping[str, Any]], liabilities: list[dict[str, Any]], exceptions: list[dict[str, Any]],
            disallowances: list[dict[str, Any]], books: dict[str, Any] | None = None) -> dict[str, Any]:
    counts: dict[str, int] = defaultdict(int)
    for item in exceptions:
        counts[item["code"]] += 1
    summary = {
        "months": len(liabilities),
        "employees": len({row["employee_id"] for row in register}),
        "employee_share": sum((row["employee_share"] for row in liabilities), ZERO),
        "employer_share": sum((row["employer_share"] for row in liabilities), ZERO),
        "deposited": sum((row["deposited"] for row in liabilities), ZERO),
        "charges_due": sum((row["charges_due"] for row in liabilities), ZERO),
        "interest": sum((item["interest"] for item in exceptions), ZERO),
        "damages_estimate": sum((item["damages"] for item in exceptions), ZERO),
        "disallowed_employee_share": sum((row["amount"] for row in disallowances), ZERO),
        "exception_counts": dict(counts),
        "books": books,
        "gates": _gates(counts, LABELS[pack.pack][2], books_checked=books is not None),
    }
    return {"liabilities": liabilities, "exceptions": exceptions, "disallowances": disallowances, "summary": summary}


def _gates(counts: Mapping[str, int], return_name: str, *, books_checked: bool = False) -> list[dict[str, Any]]:
    def gate(key: str, label: str, codes: list[str], waivable: bool = True) -> dict[str, Any]:
        found = sum(counts.get(code, 0) for code in codes)
        return {"key": key, "label": label, "passed": not found, "detail": f"{found} exceptions" if found else "no exceptions", "codes": codes, "waivable": waivable}

    gates = [
        gate("returns_loaded", f"Every wage month in the register has an {return_name}", ["NO_RETURN"], waivable=False),
        gate("statutory_minimum", "Deductions meet the statutory minimum", ["NOT_ENROLLED", "UNDER_DEDUCTED", "WAGE_50PCT_ADDBACK"]),
        gate("returns_vs_register", f"{return_name[0].upper()}{return_name[1:]} agrees with the payroll register", ["NOT_IN_RETURN", "RETURN_VS_REGISTER"]),
        gate("deposits", "Every month deposited in full by the due date", ["NOT_DEPOSITED", "LATE_DEPOSIT"]),
    ]
    if books_checked:
        gates.append(gate("books", "Payable ledgers agree with the returns and the year-end payable", ["BOOKS_VS_RETURN", "YEAR_END_PAYABLE"]))
    return gates
