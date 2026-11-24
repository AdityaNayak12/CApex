"""Schedule III ageing of trade receivables and trade payables.

Tally imports carry no bill-wise allocations or due dates, so each party's
closing balance is aged first-in first-out: it is made up of the party's most
recent invoices (debits for receivables, credits for payables), counted back
from the year end, and any part older than this year's invoices is the
balance brought forward. Age runs from the voucher date, which Schedule III
allows where no due date is specified. A reviewer can instead give the date of
the oldest unpaid bill, which ages the whole balance from that date.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Iterable, Mapping

ZERO = Decimal("0")

CATEGORIES = {
    "receivables": [
        "Undisputed trade receivables – considered good",
        "Undisputed trade receivables – considered doubtful",
        "Disputed trade receivables – considered good",
        "Disputed trade receivables – considered doubtful",
        "Unbilled revenue",
    ],
    "payables": ["MSME", "Others", "Disputed dues – MSME", "Disputed dues – Others", "Unbilled dues"],
}
UNBILLED = "Unbilled"  # first column; a party flagged unbilled goes whole to the last row, not into an age band


def _category(kind: str, flags: Mapping[str, Any]) -> str:
    labels = CATEGORIES[kind][:4]
    if kind == "receivables":
        return labels[2 * bool(flags.get("disputed")) + bool(flags.get("doubtful"))]
    return labels[2 * bool(flags.get("disputed")) + (0 if flags.get("msme") else 1)]


def _bucket(buckets: list[dict[str, Any]], as_of: date, when: date) -> int:
    days = (as_of - when).days
    for index, bucket in enumerate(buckets):
        if "max_days" not in bucket or days <= bucket["max_days"]:
            return index
    return len(buckets) - 1


def fifo_parts(balance: Decimal, postings: Iterable[tuple[date, Decimal]], opening_date: date) -> list[tuple[date, Decimal, bool]]:
    """Make a closing balance up of the newest postings first; any rest is brought forward from `opening_date`.

    Returns (date, amount, from_opening) parts that sum to `balance`.
    """
    parts: list[tuple[date, Decimal, bool]] = []
    left = balance
    for when, amount in sorted(postings, key=lambda item: item[0], reverse=True):
        if left <= 0:
            break
        take = min(amount, left)
        parts.append((when, take, False))
        left -= take
    if left > 0:
        parts.append((opening_date, left, True))
    return parts


def age(
    kind: str,
    buckets: list[dict[str, Any]],
    ledgers: Iterable[Mapping[str, Any]],
    invoices: Mapping[int, list[tuple[date, Decimal]]],
    flags: Mapping[int, Mapping[str, Any]],
    *,
    as_of: date,
    opening_date: date,
    has_journals: bool,
) -> dict[str, Any]:
    """Age the ledgers behind one face line.

    `ledgers` are the line's ledgers with presentation amounts (positive on the
    line's normal side). `invoices` holds each ledger's invoice-side postings
    for the year. Credit balances are shown, not aged, so the table still
    totals to the face line. A ledger that cannot be aged (no journals were
    imported and no oldest-bill date was given) is listed as unaged.
    """
    rows = {label: [ZERO] * len(buckets) for label in CATEGORIES[kind]}
    unbilled = {label: ZERO for label in CATEGORIES[kind]}
    detail, unaged = [], []
    credit_balances = ZERO
    brought_forward = False
    for ledger in ledgers:
        balance = ledger["amount"]
        ledger_id = int(ledger["key"].split(":")[1]) if ledger["key"].startswith("ledger:") else None
        ledger_flags = flags.get(ledger_id, {}) if ledger_id is not None else {}
        if balance <= 0:
            credit_balances += balance
            continue
        if ledger_flags.get("unbilled"):
            category = CATEGORIES[kind][4]
            unbilled[category] += balance
            detail.append({"name": ledger["name"], "category": category, "amounts": [balance, *([ZERO] * len(buckets))], "from_opening": False})
            continue
        oldest = ledger_flags.get("oldest_bill_date")
        if oldest:
            parts = [(date.fromisoformat(oldest) if isinstance(oldest, str) else oldest, balance, False)]
        elif ledger_id is None or not has_journals:
            unaged.append({"name": ledger["name"], "amount": balance})
            continue
        else:
            parts = fifo_parts(balance, invoices.get(ledger_id, ()), opening_date)
            brought_forward = brought_forward or any(part[2] for part in parts)
        amounts = [ZERO] * len(buckets)
        for when, amount, _ in parts:
            amounts[_bucket(buckets, as_of, when)] += amount
        category = _category(kind, ledger_flags)
        rows[category] = [a + b for a, b in zip(rows[category], amounts)]
        detail.append({"name": ledger["name"], "category": category, "amounts": [ZERO, *amounts], "from_opening": any(p[2] for p in parts)})
    table = [{"category": label, "amounts": [unbilled[label], *amounts], "total": unbilled[label] + sum(amounts, ZERO)} for label, amounts in rows.items()]
    return {
        "kind": kind,
        "as_of": as_of,
        "buckets": [UNBILLED, *(bucket["label"] for bucket in buckets)],
        "rows": table,
        "credit_balances": credit_balances,
        "total": sum((row["total"] for row in table), ZERO) + credit_balances,
        "unaged": unaged,
        "ledgers": detail,
        "brought_forward_note": "Balances brought forward are aged from the opening date and may be older." if brought_forward else None,
    }
