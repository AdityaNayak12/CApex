"""PF and ESI engines: per employee-month, compare what the law requires, what payroll deducted, what the return
(ECR or ESIC contribution file) shows and what the challans deposited; then deposit timing, interest, estimated
damages and the employee-share tax disallowance. Without a payroll register the payroll is built from the ECR, and for
months with no return from the imported books. Pure functions of their inputs and the rule pack, like app/tds/engine.py.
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
    "BOOKS_VS_CHALLANS": "client", "EXCESS_DEPOSIT": "client", "BOOKS_EMPLOYER_COST": "client", "NO_PAYABLE_LEDGER": "client",
}
CHALLAN_ACCOUNTS = ("ac1", "ac2", "ac10", "ac21", "ac22")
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


def _paid(challans: Iterable[Mapping[str, Any]]) -> tuple[dict[str, list[Mapping[str, Any]]], dict[str, list[str]]]:
    """Paid challans by wage month, and the TRRNs of provisional challans with no payment. A provisional challan has no
    payment date and proves no deposit, but it states the employee share for the payment receipt with the same TRRN."""
    drafts = {c["trrn"]: c for c in challans if c["paid_on"] is None}
    paid: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for challan in challans:
        if challan["paid_on"] is not None:
            draft = drafts.pop(challan["trrn"], None)
            stated = challan["employee_share"] if draft is None or challan["employee_share"] is not None else draft["employee_share"]
            paid[challan["month"]].append({**challan, "employee_share": stated})
    unpaid: dict[str, list[str]] = defaultdict(list)
    for draft in drafts.values():
        unpaid[draft["month"]].append(draft["trrn"])
    return paid, unpaid


def _booked(books: Mapping[str, Any] | None) -> dict[str, Mapping[str, Any]]:
    """The months in which the books credited the scheme's payable ledgers."""
    return {month: amounts for month, amounts in books["months"].items() if amounts["credits"] > 0} if books else {}


def _book_shares(pack: RulePack, amounts: Mapping[str, Any]) -> tuple[Decimal, Decimal, bool]:
    """Employee and employer share of what the books credited, and whether the split is only an estimate. What was not
    charged to the employer's expense was deducted from pay.
    shortcut: charges booked to that expense but never credited to the payable lower the employee share; the ECR settles it."""
    credited, expense = amounts["credits"], amounts.get("expense", ZERO)
    if ZERO < expense < credited:
        return credited - expense, expense, False
    rates = [pack.rate(name) for name in (("employee", "employer", "admin", "edli") if pack.pack == "pf" else ("employee", "employer"))]
    employee = rupees(credited * rates[0] / sum(rates))
    return employee, credited - employee, True


def _no_return(pack: RulePack, month: str, amounts: Mapping[str, Any] | None, exceptions: list[dict[str, Any]]) -> tuple[Decimal, Decimal, bool]:
    """A month known only from the books or a challan: ask for the return, and take what the books credited as due."""
    name, _, return_name = LABELS[pack.pack]
    seen = f"the books credit {amounts['credits']:,.2f} to {name} payable" if amounts else "there is a challan"
    exceptions.append(_exception("NO_RETURN", period=month, amount=amounts["credits"] if amounts else ZERO, explanation=f"No {return_name} loaded for wage month {month}; {seen}."))
    return _book_shares(pack, amounts) if amounts else (ZERO, ZERO, False)


def compute(pack: RulePack, register: list[Mapping[str, Any]], ecrs: Mapping[str, list[Mapping[str, Any]]],
            challans: list[Mapping[str, Any]], *, as_of: date, books: Mapping[str, Any] | None = None, period_end: date | None = None) -> dict[str, Any]:
    """ecrs: wage month -> ECR member rows; books: see _books. Returns liabilities (one per wage month), exceptions, disallowances and summary."""
    tolerance = pack.tolerance
    ee_rate = pack.rate("employee")
    exceptions: list[dict[str, Any]] = []
    has_register = bool(register)
    if not has_register:
        register = [{"employee_id": m["uan"], "name": m["name"], "uan": m["uan"], "month": month, "gross": m["gross_wages"], "basic_da": m["epf_wages"],
                     "employee_pf": m["ee_share"], "source_row_number": m["source_row_number"]} for month, ecr in ecrs.items() for m in ecr]
    booked = {} if has_register else _booked(books)
    by_month: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in register:
        by_month[row["month"]].append(row)
    paid_by_month, provisional = _paid(challans)

    liabilities, disallowances = [], []
    for month in sorted(set(by_month) | set(ecrs) | set(paid_by_month) | set(provisional) | set(booked)):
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
                exceptions.append(_exception(code, period=month, employee=row, amount=shortfall, **{"register_rows" if has_register else "ecr_rows": [row["source_row_number"]]},
                                             explanation=f"{row['employee_id']}: employee PF deducted {row['employee_pf']} against {expected} due. {why}."))

        from_books, estimated = (ZERO, ZERO), False
        if ecr is None:
            if not has_register:
                *from_books, estimated = _no_return(pack, month, booked.get(month), exceptions)
            elif rows:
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

        if ecr is None and not has_register:
            employee_share, employer_share = from_books  # the credits include any admin and EDLI charges booked with them
        else:
            employee_share = sum((m["ee_share"] for m in ecr), ZERO) if ecr is not None else sum((r["employee_pf"] for r in rows if r["uan"]), ZERO)
            employer_share = sum((m["eps_share"] + m["er_share"] for m in ecr), ZERO) if ecr is not None else employee_share  # 12% + 12%
        due_total = employee_share + employer_share
        dues, rounding = _pf_dues(pack, ecr, rows, ceiling, due_total) if ecr is not None or has_register else ({}, ZERO)
        deposit = _deposits(pack, month, due_total=due_total, employee_share=employee_share, paid=paid, as_of=as_of,
                            exceptions=exceptions, disallowances=disallowances, dues=dues, rounding=rounding, provisional=provisional.get(month, ()),
                            dues_known=ecr is not None or has_register)
        liabilities.append({
            "month": month, "employees": len(rows), "ceiling": ceiling, "statutory_employee_share": statutory,
            "deducted": sum((r["employee_pf"] for r in rows), ZERO), "employee_share": employee_share, "employer_share": employer_share,
            "due_total": due_total, "has_return": ecr is not None, "source": _source(ecr, rows, booked.get(month)), "employee_share_estimated": estimated, **deposit,
        })

    return _result(pack, register, liabilities, exceptions, disallowances, _books(pack, liabilities, paid_by_month, books, period_end, exceptions), has_register=has_register)


def _source(filed: Any, rows: Any, amounts: Any) -> str:
    """Where a month's contributions due come from."""
    return "return" if filed is not None else "register" if rows else "books" if amounts else "challan"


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
    """ESI contributions are rounded up to the next rupee: the employee share per person, the employer share once on the month's total wages, as the ESIC portal does."""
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
    has_register = bool(register)
    booked = {} if has_register else _booked(books)
    by_month: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in register:
        by_month[row["month"]].append(row)
    paid_by_month, provisional = _paid(challans)

    liabilities, disallowances = [], []
    for month in sorted(set(by_month) | set(returns) | set(paid_by_month) | set(provisional) | set(booked)):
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

        from_books, estimated = (ZERO, ZERO), False
        if filed is None:
            if not has_register:
                *from_books, estimated = _no_return(pack, month, booked.get(month), exceptions)
            elif covered:
                exceptions.append(_exception("NO_RETURN", period=month, register_rows=[r["source_row_number"] for r in covered],
                                             explanation=f"No ESI contribution file loaded for wage month {month}; the register has {len(covered)} covered employees."))
        elif has_register:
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
            employer_share = esi_share(sum((m["wages"] for m in filed), ZERO), er_rate)
        elif not has_register:
            employee_share, employer_share = from_books
        else:
            employee_share = sum((r["employee_esi"] for r in covered), ZERO)
            employer_share = esi_share(sum((r["gross"] for r in covered), ZERO), er_rate)
        due_total = employee_share + employer_share
        deposit = _deposits(pack, month, due_total=due_total, employee_share=employee_share, paid=paid, as_of=as_of,
                            exceptions=exceptions, disallowances=disallowances, provisional=provisional.get(month, ()), dues_known=filed is not None or has_register)
        liabilities.append({
            "month": month, "employees": len(covered) if has_register else len(filed or ()), "ceiling": ceiling, "statutory_employee_share": statutory,
            "deducted": sum((r["employee_esi"] for r in covered), ZERO), "employee_share": employee_share, "employer_share": employer_share,
            "due_total": due_total, "has_return": filed is not None, "source": _source(filed, covered, booked.get(month)), "employee_share_estimated": estimated, **deposit,
        })
    people = register or [{"employee_id": member["ip_number"]} for filed in returns.values() for member in filed]
    return _result(pack, people, liabilities, exceptions, disallowances, _books(pack, liabilities, paid_by_month, books, period_end, exceptions), has_register=has_register)


def _contributions(challan: Mapping[str, Any], due_total: Decimal, charges: Decimal) -> Decimal:
    """The contribution part of a challan: A/c 1 and A/c 10 when the listing has the accounts, else the total less its share of the charges due."""
    if not charges:
        return challan["total"]
    if challan.get("ac1") is not None:
        return challan["ac1"] + challan["ac10"]
    return _paise(challan["total"] * due_total / (due_total + charges))


def _deposits(pack: RulePack, month: str, *, due_total: Decimal, employee_share: Decimal, paid: list[Mapping[str, Any]], as_of: date,
              exceptions: list[dict[str, Any]], disallowances: list[dict[str, Any]], dues: Mapping[tuple[str, ...], Decimal] | None = None,
              rounding: Decimal = ZERO, provisional: Iterable[str] = (), dues_known: bool = True) -> dict[str, Any]:
    """Deposit checks, interest, estimated damages and the employee-share disallowance for one wage month.
    dues (PF): amount due by challan account, so that admin and EDLI charges cannot cover for unpaid contributions.
    dues_known: False when no return or register gives the dues, so an excess cannot be told."""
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
        where += "".join(f" Provisional challan {trrn} was generated, but no payment receipt for it is loaded." for trrn in provisional)
        exceptions.append(_exception("NOT_DEPOSITED", period=month, amount=unpaid, interest=interest, damages=damages, trrns=trrns,
                                     explanation=f"{name} of {due_total + charges} for {month}{parts} was due by {due_on:%d %b %Y}; challans show {total}.{where} {days} days outstanding at {as_of:%d %b %Y}."))
    if paid and dues_known:
        if split:
            over = {group: row["deposited"] - row["due"] for group, row in zip(dues, accounts)}
            over |= {(account,): sum((c.get(account) or ZERO for c in paid), ZERO) for account in CHALLAN_ACCOUNTS if not any(account in group for group in dues)}
            over = {group: extra for group, extra in over.items() if extra > tolerance + (ZERO if "ac1" in group or "ac10" in group else rounding)}
            excess = sum(over.values(), ZERO)
        else:
            over, excess = {}, total - due_total - charges
        if over or excess > tolerance + rounding:
            where = "".join(f" A/c {' and '.join(a.removeprefix('ac') for a in group)} is over by {extra}." for group, extra in over.items())
            exceptions.append(_exception("EXCESS_DEPOSIT", period=month, amount=excess, trrns=trrns,
                                         explanation=f"Challans for {month} show {total} against {name} of {due_total + charges} due.{where} It may be interest, damages, arrears of another month or an overpayment."))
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


def _books(pack: RulePack, liabilities: list[dict[str, Any]], paid_by_month: Mapping[str, list[Mapping[str, Any]]], books: Mapping[str, Any] | None,
           period_end: date | None, exceptions: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Tie the scheme's payable ledgers to the returns (credits against contributions due), to the challans (debits
    against payments in the period) and, at year end, the payable to contributions not yet paid. books:
      ledgers, expense_ledgers, salary_ledgers: names; opening_payable, closing_payable: credit balances or None
      months: {month: {"credits", "debits", "expense", "salary"}}; empty for a trial balance, which has no months
      totals: the same amounts for the period, or None when a trial balance has no turnover columns
      payments: challans paid in the period for any wage month, or None to leave the payments unchecked
      period_months: every wage month of the period."""
    if books is None:
        return None
    name, _, return_name = LABELS[pack.pack]
    if not books["ledgers"]:
        exceptions.append(_exception("NO_PAYABLE_LEDGER", period="year", explanation=f"The imported books have no ledger recognised as {name} payable, so the {return_name} and the challans are not compared "
                                                                                     "with the books. Find the ledger under Payroll ledgers and set its role, then run again."))
        return None
    tolerance = pack.tolerance
    by_month = books["months"]
    monthly = books.get("basis") != "trial_balance"
    keys = ("credits", "debits", "expense", "salary")
    totals = {key: sum((amounts.get(key, ZERO) for amounts in by_month.values()), ZERO) for key in keys} if monthly else books.get("totals")
    # Clients book admin and EDLI charges either in the payable ledger or straight to expense: use the basis the year's credits are nearer to.
    credited = totals["credits"] if totals else ZERO
    contributions, charges = sum((row["due_total"] for row in liabilities), ZERO), sum((row["charges_due"] for row in liabilities), ZERO)
    with_charges = abs(credited - contributions - charges) < abs(credited - contributions) if totals else True
    due = {row["month"]: row["due_total"] + (row["charges_due"] if with_charges else ZERO) for row in liabilities}
    rounding = {row["month"]: row["charges_rounding"] if with_charges else ZERO for row in liabilities}
    basis = " including admin and EDLI charges" if with_charges and charges else ""
    credits_checked = True
    if monthly:
        for month in sorted(set(due) | set(by_month)):
            booked = by_month.get(month, {}).get("credits", ZERO)
            if abs(booked - due.get(month, ZERO)) > tolerance + rounding.get(month, ZERO):
                exceptions.append(_exception("BOOKS_VS_RETURN", period=month, amount=abs(booked - due.get(month, ZERO)),
                                             explanation=f"{name} payable ledgers were credited {booked:,.2f} for {month} against {due.get(month, ZERO):,.2f} due per the {return_name}{basis}."))
    else:
        # A trial balance has no months, so only the year can be compared, and a gap may be a return that is not loaded.
        returned = {row["month"] for row in liabilities if row["source"] in ("return", "register")}
        gap = abs(credited - sum(due.values(), ZERO)) if totals else None
        if gap is None or gap > tolerance * max(len(returned), 1) + sum(rounding.values(), ZERO):
            missing = sorted(set(books.get("period_months", ())) - returned)
            compared = (f"{name} payable was credited {credited:,.2f} in the year against {sum(due.values(), ZERO):,.2f} due{basis} for {len(returned)} wage month(s)" if totals
                        else f"the trial balance has no Debit and Credit columns, so the {name} credited in the year is not known")
            credits_checked = not missing and totals is not None
            if missing:
                exceptions.append(_exception("NO_RETURN", period="year", amount=gap or ZERO, explanation=f"No {return_name} loaded for {', '.join(missing)}; {compared}."))
            elif totals:
                exceptions.append(_exception("BOOKS_VS_RETURN", period="year", amount=gap, explanation=f"{compared[0].upper()}{compared[1:]}. The books are a trial balance, so the difference cannot be placed in a month."))

    closing, expected = books.get("closing_payable"), None
    if closing is not None and period_end is not None and any(row["source"] != "challan" for row in liabilities):
        expected, margin = ZERO, tolerance
        for row in liabilities:
            if row["source"] == "challan":
                continue  # what was due is unknown, so nothing can be said to remain
            paid = [c for c in paid_by_month.get(row["month"], ()) if c["paid_on"] <= period_end]
            left = due[row["month"]] - sum((c["total"] if with_charges else _contributions(c, row["due_total"], row["charges_due"]) for c in paid), ZERO)
            if abs(left) > row["charges_rounding"]:
                expected += left
                margin += row["charges_rounding"]
        if abs(closing - expected) > margin:
            exceptions.append(_exception("YEAR_END_PAYABLE", period="year-end", amount=abs(closing - expected),
                                         explanation=f"{name} payable is {closing:,.2f} in the books at {period_end:%d %b %Y}; contributions due{basis} less challans paid by then leave {expected:,.2f}."))
    if totals and credits_checked:
        _employer_cost(pack, liabilities, by_month if monthly else None, totals, with_charges, exceptions)
    paid_rows = _books_vs_challans(pack, books, by_month if monthly else None, totals, contributions, charges, exceptions)
    return {
        "ledgers": list(books["ledgers"]), "expense_ledgers": list(books.get("expense_ledgers", ())), "salary_ledgers": list(books.get("salary_ledgers", ())),
        "basis": "vouchers" if monthly else "trial_balance", "opening_payable": books.get("opening_payable"), "closing_payable": closing, "expected_payable": expected,
        "includes_charges": with_charges, "credits_checked": credits_checked, "challans_checked": paid_rows is not None,
        "months": [_payroll_row(pack, month, by_month.get(month, {}), (paid_rows or {}).get(month, ZERO)) for month in sorted(set(by_month) | set(paid_rows or {}))] if monthly else [],
        "total": _payroll_row(pack, "Total", totals, sum((paid_rows or {}).values(), ZERO)) if totals else None,
    }


def _employer_cost(pack: RulePack, liabilities: list[dict[str, Any]], by_month: Mapping[str, Any] | None, totals: Mapping[str, Any], with_charges: bool,
                   exceptions: list[dict[str, Any]]) -> None:
    """The employer's expense in the books against the employer share plus admin and EDLI charges due. With the credits tied to
    the return, this shows charges that no ledger carries and an employee share that differs from the return."""
    name, _, return_name = LABELS[pack.pack]
    known = [row for row in liabilities if row["source"] in ("return", "register")]
    if not known:
        return

    def differ(period: str, amounts: Mapping[str, Any], rows: list[dict[str, Any]]) -> None:
        employer, employee, rounding = (sum((row[key] for row in rows), ZERO) for key in ("employer_share", "employee_share", "charges_rounding"))
        charges = sum((account["due"] for row in rows for account in row["accounts"] if account["accounts"][0] in ("2", "21")), ZERO)  # refunds of advances are no expense
        booked, expected, margin = amounts.get("expense", ZERO), employer + charges, pack.tolerance * max(len(rows), 1) + rounding
        gap = expected - booked
        if abs(gap) <= margin:
            return
        if booked <= 0:
            why = f"No employer {name} expense was found in the books, so the employer share and the charges are not traced. If another ledger carries them, set its role under Payroll ledgers."
        elif charges and abs(gap - charges) <= margin:
            why = f"The gap is the admin and EDLI charges: no {name} ledger carries them."
        else:
            implied = amounts.get("credits", ZERO) - booked + (ZERO if with_charges else charges)
            why = f"That leaves an employee share of {implied:,.2f} in the books against {employee:,.2f} per the {return_name}."
        parts = f" and admin and EDLI charges {charges:,.2f}" if charges else ""
        exceptions.append(_exception("BOOKS_EMPLOYER_COST", period=period, amount=abs(gap),
                                     explanation=f"The books charge {booked:,.2f} to the employer's {name} expense against {expected:,.2f} due (employer share {employer:,.2f}{parts}). {why}"))

    # shortcut: charges booked straight to expense are often booked when paid, a month later, so then only the year is compared and opposite
    # errors in two months cancel; compare by month once the charges can be told apart from the employer share.
    charges_in_expense = not with_charges and any(row["charges_due"] for row in known)
    if by_month is None or totals.get("expense", ZERO) <= 0 or charges_in_expense:
        if len(known) == len(liabilities) or totals.get("expense", ZERO) <= 0:  # else NO_RETURN is raised, and the year has no figure to compare
            differ("year", totals, known)
        return
    unknown = {row["month"] for row in liabilities} - {row["month"] for row in known}
    due = {row["month"]: row for row in known}
    for month in sorted((set(by_month) | set(due)) - unknown):
        differ(month, by_month.get(month, {}), [due[month]] if month in due else [])


def _payroll_row(pack: RulePack, label: str, amounts: Mapping[str, Any], challans: Decimal) -> dict[str, Any]:
    """The payroll as the books show it for a month or the year: salaries, contributions credited and paid, and the challans to match."""
    amounts = {key: amounts.get(key, ZERO) for key in ("credits", "debits", "expense", "salary")}
    employee, employer, estimated = _book_shares(pack, amounts)
    return {"month": label, "salary": amounts["salary"], "credited": amounts["credits"], "employee_share": employee, "employer_share": employer,
            "estimated": estimated and amounts["credits"] > 0, "paid": amounts["debits"], "challans": challans}


def _books_vs_challans(pack: RulePack, books: Mapping[str, Any], by_month: Mapping[str, Any] | None, totals: Mapping[str, Any] | None,
                       contributions: Decimal, charges: Decimal, exceptions: list[dict[str, Any]]) -> dict[str, Decimal] | None:
    """Payments in the payable ledgers against the challans paid in the period; by_month is None for a trial balance.
    Returns the challan amounts by month of payment, or None when there was nothing to compare."""
    payments = books.get("payments")
    if payments is None or totals is None:
        return None
    name, tolerance = LABELS[pack.pack][0], pack.tolerance
    paid = totals["debits"]
    # The ledger may carry the whole challan, the challan with interest and damages, or only the contributions: use the reading nearest to the books.
    readings = (lambda c: c["total"], lambda c: c["total"] + (c.get("penal") or ZERO),
                lambda c: c["ac1"] + c["ac10"] if c.get("ac1") is not None else _contributions(c, contributions, charges))
    reading = min(readings, key=lambda read: abs(paid - sum(map(read, payments), ZERO)))
    deposited: dict[str, Decimal] = defaultdict(lambda: ZERO)
    trrns: dict[str, list[str]] = defaultdict(list)
    for challan in payments:
        month = f"{challan['paid_on']:%Y-%m}"
        deposited[month] += reading(challan)
        trrns[month].append(challan["trrn"])
    total, opening = sum(deposited.values(), ZERO), books.get("opening_payable") or ZERO
    opened = f" The books opened with {opening:,.2f} payable: if that was paid in this period, load its challan as well." if opening > 0 else ""

    def differ(period: str, booked: Decimal, challans: Decimal, numbers: list[str], note: str) -> None:
        found = f"challans paid then come to {challans:,.2f}" if numbers else "no challan paid then is loaded"
        exceptions.append(_exception("BOOKS_VS_CHALLANS", period=period, amount=abs(booked - challans), trrns=numbers,
                                     explanation=f"The books show {name} payments of {booked:,.2f} in {'the period' if period == 'year' else period}; {found}.{note}"))

    if by_month is None or not payments:
        if abs(paid - total) > tolerance:
            differ("year", paid, total, [c["trrn"] for c in payments], opened if paid > total else "")
        return deposited
    agrees = abs(paid - total) <= tolerance
    for month in sorted(set(by_month) | set(deposited)):
        booked, challans = by_month.get(month, {}).get("debits", ZERO), deposited.get(month, ZERO)
        if abs(booked - challans) > tolerance:
            note = " The year's totals agree, so this is a difference in dates." if agrees else opened if abs(booked - challans - opening) <= tolerance else ""
            differ(month, booked, challans, trrns.get(month, []), note)
    return deposited


def _result(pack: RulePack, register: list[Mapping[str, Any]], liabilities: list[dict[str, Any]], exceptions: list[dict[str, Any]],
            disallowances: list[dict[str, Any]], books: dict[str, Any] | None = None, *, has_register: bool = True) -> dict[str, Any]:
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
        "has_register": has_register,
        "gates": _gates(counts, pack.pack, books=books, has_register=has_register),
    }
    return {"liabilities": liabilities, "exceptions": exceptions, "disallowances": disallowances, "summary": summary}


def _gates(counts: Mapping[str, int], scheme: str, *, books: Mapping[str, Any] | None = None, has_register: bool = True) -> list[dict[str, Any]]:
    """Only the checks that were made: without a register a return has nothing to agree with, and ESI deductions cannot be tested."""
    return_name = LABELS[scheme][2]

    def gate(key: str, label: str, codes: list[str], waivable: bool = True) -> dict[str, Any]:
        found = sum(counts.get(code, 0) for code in codes)
        return {"key": key, "label": label, "passed": not found, "detail": f"{found} exceptions" if found else "no exceptions", "codes": codes, "waivable": waivable}

    known = "register" if has_register else "books or challans"
    gates = [gate("returns_loaded", f"Every wage month in the {known} has an {return_name}", ["NO_RETURN"], waivable=False)]
    if has_register or scheme == "pf":
        tested = "" if has_register else ", tested on the ECR"
        gates.append(gate("statutory_minimum", f"Deductions meet the statutory minimum{tested}", ["NOT_ENROLLED", "UNDER_DEDUCTED", "WAGE_50PCT_ADDBACK"]))
    if has_register:
        gates.append(gate("returns_vs_register", f"{return_name[0].upper()}{return_name[1:]} agrees with the payroll register", ["NOT_IN_RETURN", "RETURN_VS_REGISTER"]))
    gates.append(gate("deposits", "Every month deposited in full by the due date, with nothing above the dues", ["NOT_DEPOSITED", "LATE_DEPOSIT", "EXCESS_DEPOSIT"]))
    if counts.get("NO_PAYABLE_LEDGER"):
        gates.append(gate("books", f"The books have a {LABELS[scheme][0]} payable ledger to compare", ["NO_PAYABLE_LEDGER"]))
    if books is not None:
        if books["credits_checked"]:
            gates.append(gate("books", "Payable and employer expense ledgers agree with the returns and the year-end payable", ["BOOKS_VS_RETURN", "BOOKS_EMPLOYER_COST", "YEAR_END_PAYABLE"]))
        elif books["expected_payable"] is not None:  # returns are missing, so only the closing balance could be compared
            gates.append(gate("books", "Year-end payable agrees with the contributions not yet paid", ["YEAR_END_PAYABLE"]))
        if books["challans_checked"]:
            gates.append(gate("books_vs_challans", "Payments in the books agree with the challans", ["BOOKS_VS_CHALLANS"]))
    return gates
