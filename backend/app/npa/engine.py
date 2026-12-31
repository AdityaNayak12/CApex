"""NPA engine for term loans: days overdue, NPA date and asset class, borrower by borrower, then the least provision RBI asks for.
Pure functions of the loan book and the rule pack, like app/payroll/engine.py.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Mapping, Sequence

from app.npa.rulepack import RulePack

CLASSES = ("standard", "sub-standard", "doubtful", "loss")  # light to heavy
STANDARD, SUBSTANDARD, DOUBTFUL, LOSS = range(4)
ZERO = Decimal("0")
# What a result could not settle from the file. The class then rests on the assumption stated here.
NOTES = {
    "DAY_COUNT": "The file gives days overdue and no due date, and the loan is exactly on the NPA limit. Taken as an NPA; the due date settles it.",
    "CLIENT_DATE_NOT_USED": "The client's NPA date was not used: the loan is shown as standard, or the date is after the balance sheet date.",
    "NO_NPA_DATE": "The client shows an NPA but no NPA date could be found, so its age was not checked.",
    "DOUBTFUL_START_UNKNOWN": "The date the loan became doubtful is not known. Taken as doubtful for less than a year.",
    "NO_SECURITY_VALUE": "The file gives no security value. Taken as unsecured.",
    "CATEGORY_UNKNOWN": "The kind of loan is not known. The rate for other loans was used.",
}


def add_months(on: date, months: int) -> date:
    """The same day of a later month, or that month's last day."""
    year, month = divmod(on.year * 12 + on.month - 1 + months, 12)
    return date(year, month + 1, min(on.day, calendar.monthrange(year, month + 1)[1]))


def npa_date(pack: RulePack, due: date) -> date:
    """The day-end at which a loan with this oldest unpaid due date becomes an NPA: due 31 March, NPA on 29 June.
    When the limit was cut (NBFC Base Layer), a loan already past the new limit became an NPA on the day of the cut."""
    ends = [start for start, _ in pack.npa_days[1:]] + [date.max]
    return next(reached for (start, days), end in zip(pack.npa_days, ends) if (reached := max(start, due + timedelta(days=days))) < end)


def _own_npa_date(pack: RulePack, loan: Mapping[str, Any], due: date | None, as_of: date, notes: list[str]) -> date | None:
    """The earlier of our date and the client's. After a part payment the oldest unpaid due date moves forward, but the
    loan stays an NPA until all arrears are paid, so the client's earlier date stands."""
    ours, client = npa_date(pack, due) if due else None, loan["client_npa_date"]
    if client and (client > as_of or loan["client_class"] == CLASSES[STANDARD]):
        notes.append("CLIENT_DATE_NOT_USED")
        client = None
    return min((on for on in (ours, client) if on and on <= as_of), default=None)


def _classify(pack: RulePack, loan: Mapping[str, Any], since: date | None, as_of: date) -> tuple[int, date | None]:
    """Class of an NPA by its age, or a heavier one from a fall in security or the client's own class; and the day it
    became doubtful by age."""
    doubtful_from = add_months(since, pack.substandard_months) if since else None
    if doubtful_from and doubtful_from >= as_of:
        doubtful_from = None
    rank = DOUBTFUL if doubtful_from else SUBSTANDARD
    outstanding, security, assessed = loan["outstanding"], loan["security_value"], loan["assessed_security_value"]
    doubtful_below, loss_below = pack.security_fall or (None, None)
    # A loan with next to no security from the start has not lost it.
    if pack.security_fall and security is not None and assessed and assessed > outstanding * loss_below:
        if security < outstanding * loss_below:
            rank = LOSS
        elif security < assessed * doubtful_below:
            rank = DOUBTFUL
    if loan["client_class"]:
        rank = max(rank, CLASSES.index(loan["client_class"]))
    return rank, doubtful_from


def _provision(pack: RulePack, loan: Mapping[str, Any], rank: int, doubtful_from: date | None, as_of: date, notes: list[str]) -> dict[str, Any]:
    """The least provision for one loan: one rate on the whole loan or, when doubtful, one rate on the part its security
    covers and another on the rest."""
    outstanding = max(loan["outstanding"], ZERO)  # a loan with a credit balance needs no provision
    covered, rest_rate = outstanding, ZERO
    if rank == STANDARD:
        rate = pack.standard_rates.get(loan["category"], pack.standard_rates["other"])
        if len(pack.standard_rates) > 1 and loan["category"] not in pack.standard_rates:
            notes.append("CATEGORY_UNKNOWN")
    elif rank == LOSS:
        rate = pack.loss_rate
    else:
        security = loan["security_value"] or ZERO
        if loan["security_value"] is None and (rank == DOUBTFUL or pack.substandard_rate != pack.substandard_rate_unsecured):
            notes.append("NO_SECURITY_VALUE")
        if rank == SUBSTANDARD:
            # Unsecured means from the start, so the value when last assessed comes before today's.
            unsecured = (loan["assessed_security_value"] or security) <= outstanding * pack.unsecured_up_to
            rate = pack.substandard_rate_unsecured if unsecured else pack.substandard_rate
        else:
            covered, rest_rate = min(security, outstanding), pack.unsecured_doubtful_rate
            rate = next(rate for months, rate in pack.doubtful_rates if months is None or as_of <= add_months(doubtful_from or as_of, months))
    provision = covered * rate + (outstanding - covered) * rest_rate
    return {"covered": covered, "rate": rate, "rest_rate": rest_rate, "provision": provision.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)}


def compute(pack: RulePack, loans: Sequence[Mapping[str, Any]], as_of: date) -> list[dict[str, Any]]:
    """One result per loan, in the order given. A loan has loan_id, borrower_id, outstanding, oldest_due, days_overdue,
    client_class (one of CLASSES), client_npa_date, security_value, assessed_security_value (its value when last assessed)
    and category (a key of the pack's standard_rates); all but loan_id and outstanding may be None. With no due date and
    no days overdue, nothing is overdue."""
    own, since, npa_borrowers = [], {}, set()
    for loan in loans:
        notes: list[str] = []
        due, days = loan["oldest_due"], loan["days_overdue"]
        if due is None and days:
            # shortcut: some systems count the due date as day 1, which puts this one day early; only the NPA limit itself is flagged.
            due = as_of - timedelta(days=days)
            if npa_date(pack, due) == as_of:
                notes.append("DAY_COUNT")
        on = _own_npa_date(pack, loan, due, as_of, notes)
        is_npa = on is not None or loan["client_class"] in CLASSES[SUBSTANDARD:]
        borrower = loan["borrower_id"] or ("loan", loan["loan_id"])  # a loan with no borrower stands alone
        own.append((borrower, due, is_npa, notes))
        if is_npa:
            npa_borrowers.add(borrower)
        if on:
            since[borrower] = min(on, since.get(borrower, on))

    results = []
    for loan, (borrower, due, own_npa, notes) in zip(loans, own):
        overdue = (as_of - due).days if due and due <= as_of else None
        rank, doubtful_from, started = STANDARD, None, None
        if borrower in npa_borrowers:
            started = since.get(borrower)
            rank, doubtful_from = _classify(pack, loan, started, as_of)
            if started is None:
                notes.append("NO_NPA_DATE")
            if rank == DOUBTFUL and doubtful_from is None:
                notes.append("DOUBTFUL_START_UNKNOWN")
        results.append({
            "loan_id": loan["loan_id"], "borrower_id": loan["borrower_id"], "outstanding": loan["outstanding"],
            "days_overdue": overdue, "sma": sum(overdue >= limit for limit in pack.sma_days) if rank == STANDARD and overdue is not None else None,
            "asset_class": CLASSES[rank], "npa_date": started, "doubtful_from": doubtful_from,
            "npa_through_borrower": rank != STANDARD and not own_npa, **_provision(pack, loan, rank, doubtful_from, as_of, notes), "notes": notes,
        })
    return results
