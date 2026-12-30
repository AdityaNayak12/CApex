"""Schedule III ageing of trade receivables and trade payables.

Imported books carry no bill-wise allocations, so each party's closing balance
is aged first-in first-out: it is made up of the party's most recent invoices
(debits for receivables, credits for payables), counted back from the year
end, and any part older than this year's invoices is the balance brought
forward. In Tally a ledger is one party. In a GL dump one control account
holds many, told apart by the customer or supplier on each line. Age runs from
the due date where the line gives one, else from the voucher date, which
Schedule III allows where no due date is specified. A reviewer can instead
give the date of the oldest unpaid bill, which ages the whole balance from
that date.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any, Collection, Iterable, Mapping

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
NO_PARTY = "Party not identified"
VOUCHER_DATE = "voucher date"
DUE_DATE = "due date, or the voucher date where no due date is given"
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


def ageing_posting(kind: str, line: Mapping[str, Any], when: date) -> tuple[str | None, date, Decimal]:
    """A journal line as `party_parts` reads it. A line on a trade ledger that fills only the other party column still names its party."""
    first, second, invoice_side = ("customer", "supplier", "debit") if kind == "receivables" else ("supplier", "customer", "credit")
    amount = abs(Decimal(str(line.get("amount") or 0)))
    return line.get(first) or line.get(second), when, amount if str(line.get("side")).lower() == invoice_side else -amount


def party_parts(
    balance: Decimal, postings: Iterable[tuple[str | None, date, Decimal]], opening_date: date,
) -> tuple[list[tuple[str | None, date, Decimal, bool]], Decimal, Decimal]:
    """Age one ledger's closing balance party by party.

    `postings` are the year's lines as (party, date, amount), invoices positive and payments negative. A ledger that
    names no party, or only one, is that party's own account and is aged whole. In any other ledger each party's unpaid
    amount is its own newest invoices. The rest is the balance brought forward, which the books hold as one figure for
    all parties, and lines naming no party: it is aged by ledger, as NO_PARTY.

    Returns the (party, date, amount, from_opening) parts, how much could not be linked to a party, and the balances on
    the wrong side (advances). The parts less the wrong side add up to `balance`.
    """
    names: dict[str, str | None] = {}
    lines: dict[str, list[tuple[date, Decimal]]] = defaultdict(list)
    for party, when, amount in postings:
        key = " ".join(str(party or "").split()).casefold()
        names.setdefault(key, party if key else NO_PARTY)
        lines[key].append((when, amount))
    invoices = [line for group in lines.values() for line in group if line[1] > 0]
    if len(lines.keys() - {""}) <= 1:
        return [(None, *part) for part in fifo_parts(balance, invoices, opening_date)], ZERO, max(-balance, ZERO)

    unpaid = {key: sum((amount for _, amount in group), ZERO) for key, group in lines.items()}
    no_party = unpaid.get("", ZERO)
    parts = [
        (names[key], *part)
        for key, group in lines.items() if unpaid[key] > 0
        for part in fifo_parts(unpaid[key], [line for line in group if line[1] > 0], opening_date)
    ]
    rest = balance - sum((part[2] for part in parts), ZERO)
    if rest >= 0:
        unused: dict[date, Decimal] = defaultdict(lambda: ZERO)
        for when, amount in [*invoices, *((when, -amount) for _, when, amount, _ in parts)]:
            unused[when] += amount
        parts += [(NO_PARTY, *part) for part in fifo_parts(rest, [line for line in unused.items() if line[1] > 0], opening_date)]
        return parts, rest + max(no_party, ZERO), ZERO
    # Payments naming no party cannot be set against their own bills: like any payment, they clear the oldest first.
    unmatched = min(-rest, max(-no_party, ZERO))
    left, kept = unmatched, []
    for party, when, amount, from_opening in sorted(parts, key=lambda part: part[1]):
        cleared = min(amount, left)
        left -= cleared
        if amount > cleared:
            kept.append((party, when, amount - cleared, from_opening))
    return kept, unmatched + max(no_party, ZERO), sum((part[2] for part in kept), ZERO) - balance


def age(
    kind: str,
    buckets: list[dict[str, Any]],
    ledgers: Iterable[Mapping[str, Any]],
    postings: Mapping[int, list[tuple[str | None, date, Decimal]]],
    flags: Mapping[int, Mapping[str, Any]],
    *,
    as_of: date,
    opening_date: date,
    has_journals: bool,
    due_dated: Collection[int] = (),
) -> dict[str, Any]:
    """Age the ledgers behind one face line.

    `ledgers` are the line's ledgers with presentation amounts (positive on the
    line's normal side). `postings` holds each ledger's lines for the year as
    `party_parts` reads them, and `due_dated` the ledgers whose lines give due
    dates. Credit balances are shown, not aged, so the table still totals to
    the face line. A ledger that cannot be aged (no journals were imported and
    no oldest-bill date was given) is listed as unaged.
    """
    rows = {label: [ZERO] * len(buckets) for label in CATEGORIES[kind]}
    unbilled = {label: ZERO for label in CATEGORIES[kind]}
    detail, unaged = [], []
    credit_balances = unidentified = ZERO
    brought_forward = from_due_dates = False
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
            party_wise, no_party, wrong_side = party_parts(balance, postings.get(ledger_id, ()), opening_date)
            parts = [part[1:] for part in party_wise]
            unidentified += no_party
            credit_balances -= wrong_side
            brought_forward = brought_forward or any(part[2] for part in parts)
            from_due_dates = from_due_dates or ledger_id in due_dated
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
        "unidentified": unidentified,
        "dated_from": DUE_DATE if from_due_dates else VOUCHER_DATE,
        "ledgers": detail,
        "brought_forward_note": "Balances brought forward are aged from the opening date and may be older." if brought_forward else None,
    }
