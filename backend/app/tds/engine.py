"""Deterministic TDS engine: books liability, deduction, and deposit.

Pure functions over plain dicts. The service layer loads data and persists the
result; nothing here touches the database, the clock, or the network.

Inputs:
- accounts: {id, name, is_party_group, is_cash_bank, tax_details}
- entries: {id, posting_date, source_document_id, lines: [{id, ledger_account_id, amount}]}
  where amount is signed (debit positive).
- nature_overrides: {account_id: nature_code | None}; None means "not applicable".
- challans: {cin, deposit_date, section_code, tax_amount}
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterable, Mapping

from app.tds.rulepack import RulePack

ZERO = Decimal("0")

OWNERS = {
    "NOT_DEDUCTED": "client",
    "SHORT_DEDUCTION": "client",
    "EXCESS_DEDUCTION": "client",
    "LATE_DEDUCTION": "client",
    "NOT_DEPOSITED": "client",
    "LATE_DEPOSIT": "client",
    "UNCONSUMED_CHALLAN": "client",
    "PAN_INOPERATIVE": "client",
    "ROUNDING": "manager",
    "NEEDS_REVIEW": "staff",
}


def rupees(value: Decimal) -> Decimal:
    return value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def _yes(value: Any) -> bool:
    return str(value or "").strip().casefold() in {"yes", "true", "1", "y"}


def deductee_class(tax_details: Mapping[str, Any]) -> str | None:
    """Map a Tally deductee type to a rate class; None means non-resident (out of v1 scope)."""
    text = " ".join(str(tax_details.get("deductee_type") or "").casefold().replace("-", " ").split())
    if "non resident" in text:
        return None
    if "individual" in text or "huf" in text:
        return "individual_huf"
    if "company" in text:
        return "company"
    return "other"


@dataclass
class _Event:
    on: date
    amount: Decimal
    line_id: int
    due: date | None = None
    rate: Decimal = ZERO
    required: Decimal = ZERO
    open: Decimal = ZERO
    deducted_late: list[tuple[Decimal, date]] = field(default_factory=list)


def _exception(code: str, *, explanation: str, amount: Decimal = ZERO, base_amount: Decimal = ZERO, interest: Decimal = ZERO,
               party: str | None = None, party_account_id: int | None = None, nature_code: str | None = None,
               section: str | None = None, period: str | None = None, line_ids: Iterable[int] = (), cins: Iterable[str] = ()) -> dict[str, Any]:
    return {
        "code": code,
        "owner": OWNERS[code],
        "party": party,
        "party_account_id": party_account_id,
        "nature_code": nature_code,
        "section": section,
        "period": period,
        "amount": rupees(amount),
        "base_amount": rupees(base_amount),
        "interest": rupees(interest),
        "explanation": explanation,
        "lineage": {"journal_line_ids": sorted(set(line_ids)), "challan_cins": sorted(set(cins))},
    }


def _apply_threshold(events: list[_Event], threshold: Mapping[str, Any]) -> list[_Event]:
    """Mark events liable and set their due date; return the liable ones in date order."""
    kind = threshold["kind"]
    if kind == "none":
        for event in events:
            event.due = event.on
        return events
    if kind == "per_month":
        limit = Decimal(threshold["amount"])
        by_month: dict[tuple[int, int], list[_Event]] = defaultdict(list)
        for event in events:
            by_month[(event.on.year, event.on.month)].append(event)
        liable: list[_Event] = []
        for month_events in by_month.values():
            running = ZERO
            for event in month_events:
                running += event.amount
                if running > limit:
                    crossed_on = event.on
                    for item in month_events:
                        item.due = max(item.on, crossed_on)
                    liable.extend(month_events)
                    break
        return sorted(liable, key=lambda e: (e.on, e.line_id))
    single = Decimal(threshold["single"]) if kind == "single_or_aggregate" else None
    aggregate = Decimal(threshold["aggregate"])
    running = ZERO
    crossed_on: date | None = None
    for event in events:
        running += event.amount
        if crossed_on is None and running > aggregate:
            crossed_on = event.on
        if single is not None and event.amount > single:
            event.due = event.on
    if crossed_on is not None:
        for event in events:
            event.due = event.on if event.on >= crossed_on else (event.due or crossed_on)
    return [event for event in events if event.due is not None]


def compute(pack: RulePack, accounts: list[Mapping[str, Any]], entries: list[Mapping[str, Any]],
            nature_overrides: Mapping[int, str | None], challans: list[Mapping[str, Any]], *, as_of: date) -> dict[str, Any]:
    tolerance = pack.amount_tolerance
    by_id = {account["id"]: account for account in accounts}
    exceptions: list[dict[str, Any]] = []

    nature_of: dict[int, str] = {}
    tds_ledgers: dict[int, str | None] = {}
    unmapped: dict[int, str] = {}
    for account in accounts:
        details = account.get("tax_details") or {}
        if str(details.get("tax_type") or "").strip().upper() == "TDS":
            tds_ledgers[account["id"]] = pack.nature_for_tally_name(details.get("nature_of_payment"))
            continue
        if account["id"] in nature_overrides:
            if nature_overrides[account["id"]]:
                nature_of[account["id"]] = nature_overrides[account["id"]]
            continue
        tally_nature = details.get("nature_of_payment")
        code = pack.nature_for_tally_name(tally_nature)
        if code:
            nature_of[account["id"]] = code
        elif tally_nature and str(tally_nature).strip().casefold() not in {"not applicable", "any", "undefined"}:
            unmapped[account["id"]] = str(tally_nature)

    for account_id, tally_nature in sorted(unmapped.items()):
        exceptions.append(_exception("NEEDS_REVIEW", explanation=f"Ledger '{by_id[account_id]['name']}' has Tally nature of payment '{tally_nature}', which the rule pack does not map. Confirm its nature.", party=by_id[account_id]["name"], party_account_id=account_id))

    def is_party(account_id: int) -> bool:
        account = by_id.get(account_id) or {}
        details = account.get("tax_details") or {}
        if account_id in nature_of or account_id in tds_ledgers or account.get("is_cash_bank"):
            return False
        return bool(details.get("pan") or _yes(details.get("is_tds_applicable")) or details.get("deductee_type") or account.get("is_party_group"))

    liability_events: dict[tuple[int, str], list[_Event]] = defaultdict(list)
    deductions: dict[tuple[int, str], list[_Event]] = defaultdict(list)
    for entry in sorted(entries, key=lambda e: (e["posting_date"], e["id"])):
        lines = entry["lines"]
        parties = sorted({line["ledger_account_id"] for line in lines if is_party(line["ledger_account_id"])})
        expense_lines = [line for line in lines if line["ledger_account_id"] in nature_of and Decimal(line["amount"]) > 0]
        tds_lines = [line for line in lines if line["ledger_account_id"] in tds_ledgers and Decimal(line["amount"]) < 0]
        if not expense_lines and not tds_lines:
            continue
        line_ids = [line["id"] for line in expense_lines + tds_lines]
        if len(parties) != 1:
            exceptions.append(_exception("NEEDS_REVIEW", explanation=f"Voucher '{entry['source_document_id']}' has TDS-relevant lines but {'no' if not parties else 'more than one'} identifiable deductee ledger.", amount=sum((Decimal(line['amount']) for line in expense_lines), ZERO), period=entry["posting_date"].isoformat(), line_ids=line_ids))
            continue
        party = parties[0]
        voucher_natures = sorted({nature_of[line["ledger_account_id"]] for line in expense_lines})
        for line in expense_lines:
            liability_events[(party, nature_of[line["ledger_account_id"]])].append(_Event(entry["posting_date"], Decimal(line["amount"]), line["id"]))
        for line in tds_lines:
            nature = tds_ledgers[line["ledger_account_id"]] or (voucher_natures[0] if len(voucher_natures) == 1 else None)
            if nature is None:
                known = sorted({key[1] for key in liability_events if key[0] == party})
                nature = known[0] if len(known) == 1 else None
            if nature is None:
                exceptions.append(_exception("NEEDS_REVIEW", explanation=f"TDS credited in voucher '{entry['source_document_id']}' cannot be tied to one nature of payment.", amount=-Decimal(line["amount"]), party=by_id[party]["name"], party_account_id=party, period=entry["posting_date"].isoformat(), line_ids=[line["id"]]))
                continue
            deductions[(party, nature)].append(_Event(entry["posting_date"], -Decimal(line["amount"]), line["id"]))

    liabilities: list[dict[str, Any]] = []
    deposit_events: list[tuple[str, _Event, str, int]] = []
    for key in sorted(set(liability_events) | set(deductions), key=lambda k: (by_id[k[0]]["name"], k[1])):
        party, nature_code = key
        nature = pack.natures[nature_code]
        details = by_id[party].get("tax_details") or {}
        name = by_id[party]["name"]
        cls = deductee_class(details)
        events = sorted(liability_events.get(key, []), key=lambda e: (e.on, e.line_id))
        deducted = sorted(deductions.get(key, []), key=lambda e: (e.on, e.line_id))
        common = {"party": name, "party_account_id": party, "nature_code": nature_code, "section": nature["section"]}
        if cls is None:
            exceptions.append(_exception("NEEDS_REVIEW", explanation=f"'{name}' is a non-resident deductee; section 195 liability is reviewed manually.", amount=sum((e.amount for e in events), ZERO), line_ids=[e.line_id for e in events], **common))
            continue
        rate = pack.rate(nature_code, cls)
        basis = "pack"
        if _yes(details.get("is_lower_rate")) and details.get("lower_rate") not in (None, ""):
            rate, basis = Decimal(str(details["lower_rate"])), "lower_deduction_certificate_unverified"
        if not details.get("pan"):
            rate, basis = pack.inoperative_pan_rate(rate), "206AA_no_pan"
        liable = _apply_threshold(events, nature["threshold"])
        for event in liable:
            event.rate = rate
            event.required = event.open = rupees(event.amount * rate / 100)

        # FIFO: each deduction settles the oldest open liability first.
        late_interest = ZERO
        late_principal = ZERO
        excess = ZERO
        queue = list(liable)
        for deduction in deducted:
            remaining = deduction.amount
            while remaining > 0 and queue:
                event = queue[0]
                take = min(remaining, event.open)
                if take > 0 and event.due and deduction.on > event.due:
                    months = pack.months(event.due, deduction.on)
                    late_interest += take * pack.interest_rate("late_deduction") / 100 * months
                    late_principal += take
                event.open -= take
                remaining -= take
                if event.open <= 0:
                    queue.pop(0)
            excess += remaining
            deposit_events.append((nature_code, deduction, name, party))

        required = sum((e.required for e in liable), ZERO)
        total_deducted = sum((d.amount for d in deducted), ZERO)
        short = sum((e.open for e in liable), ZERO)
        short_interest = sum((e.open * pack.interest_rate("late_deduction") / 100 * pack.months(e.due, as_of) for e in liable if e.open > 0 and e.due), ZERO)
        line_ids = [e.line_id for e in events] + [d.line_id for d in deducted]
        liabilities.append({
            **common,
            "deductee_class": cls,
            "rate": rate,
            "rate_basis": basis,
            "booked_amount": sum((e.amount for e in events), ZERO),
            "liable_amount": sum((e.amount for e in liable), ZERO),
            "tds_required": required,
            "tds_deducted": total_deducted,
            "journal_line_ids": sorted(line_ids),
        })
        if basis == "206AA_no_pan" and liable:
            exceptions.append(_exception("PAN_INOPERATIVE", explanation=f"No PAN for '{name}'; the higher 206AA rate of {rate}% applies.", amount=required, base_amount=sum((e.amount for e in liable), ZERO), line_ids=line_ids, **common))
        if short > tolerance:
            code = "NOT_DEDUCTED" if total_deducted == 0 else "SHORT_DEDUCTION"
            exceptions.append(_exception(code, explanation=f"TDS of {rupees(required)} was required at {rate}% but {rupees(total_deducted)} was deducted.", amount=short, base_amount=sum((e.amount for e in liable), ZERO), interest=short_interest, line_ids=line_ids, **common))
        elif short > 0:
            exceptions.append(_exception("ROUNDING", explanation=f"Short deduction of {short} is within the {tolerance} tolerance.", amount=short, line_ids=line_ids, **common))
        if excess > tolerance:
            exceptions.append(_exception("EXCESS_DEDUCTION", explanation=f"{rupees(excess)} was deducted above the required TDS.", amount=excess, line_ids=line_ids, **common))
        if late_principal > 0:
            exceptions.append(_exception("LATE_DEDUCTION", explanation=f"{rupees(late_principal)} of TDS was deducted after it became deductible.", amount=late_principal, interest=late_interest, line_ids=line_ids, **common))

    exceptions.extend(_deposits(pack, deposit_events, challans, as_of=as_of))
    deducted_total = sum((event.amount for _, event, _, _ in deposit_events), ZERO)
    unpaid = sum((e["amount"] for e in exceptions if e["code"] == "NOT_DEPOSITED"), ZERO)
    summary = {
        "liable_amount": sum((row["liable_amount"] for row in liabilities), ZERO),
        "tds_required": sum((row["tds_required"] for row in liabilities), ZERO),
        "tds_deducted": deducted_total,
        "challan_total": sum((Decimal(c["tax_amount"]) for c in challans), ZERO),
        "deposit_match_rate": float(((deducted_total - unpaid) / deducted_total).quantize(Decimal("0.0001"))) if deducted_total else None,
        "exception_counts": {code: sum(1 for e in exceptions if e["code"] == code) for code in sorted({e["code"] for e in exceptions})},
        "interest_total": sum((e["interest"] for e in exceptions), ZERO),
    }
    return {"liabilities": liabilities, "exceptions": exceptions, "summary": summary}


def _challan_key(pack: RulePack, code: str) -> str:
    """Normalize a challan section code; the pack's first code for a nature is canonical."""
    text = "".join(str(code or "").upper().split())
    if text.startswith("19"):
        text = text[1:]
    for nature in pack.natures.values():
        if text in nature["challan_codes"]:
            return nature["challan_codes"][0]
    return text


def _deposits(pack: RulePack, deposit_events: list[tuple[str, _Event, str, int]], challans: list[Mapping[str, Any]], *, as_of: date) -> list[dict[str, Any]]:
    """Allocate challans to deductions FIFO within each challan section code."""
    tolerance = pack.amount_tolerance
    rate = pack.interest_rate("late_deposit")
    exceptions: list[dict[str, Any]] = []
    by_code: dict[str, list[tuple[_Event, str, int, str]]] = defaultdict(list)
    for nature_code, event, name, party in deposit_events:
        by_code[pack.natures[nature_code]["challan_codes"][0]].append((event, name, party, nature_code))
    pool: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for challan in sorted(challans, key=lambda c: (c["deposit_date"], c["cin"])):
        pool[_challan_key(pack, challan["section_code"])].append({**challan, "open": Decimal(challan["tax_amount"])})

    for code in sorted(set(by_code) | set(pool)):
        section = next((n["section"].split("(")[0] for n in pack.natures.values() if n["challan_codes"][0] == code), code)
        late: dict[str, dict[str, Any]] = {}
        unpaid: dict[str, dict[str, Any]] = {}
        for event, name, party, nature_code in sorted(by_code.get(code, []), key=lambda item: (item[0].on, item[0].line_id)):
            due = pack.deposit_due_date(event.on)
            month = event.on.strftime("%Y-%m")
            remaining = event.amount
            for challan in pool.get(code, []):
                if remaining <= 0:
                    break
                if challan["open"] <= 0 or challan["deposit_date"] < event.on.replace(day=1):
                    continue
                take = min(remaining, challan["open"])
                challan["open"] -= take
                remaining -= take
                if challan["deposit_date"] > due:
                    bucket = late.setdefault(month, {"amount": ZERO, "interest": ZERO, "lines": [], "cins": []})
                    bucket["amount"] += take
                    bucket["interest"] += take * rate / 100 * pack.months(event.on, challan["deposit_date"])
                    bucket["lines"].append(event.line_id)
                    bucket["cins"].append(challan["cin"])
            if remaining > 0:
                bucket = unpaid.setdefault(month, {"amount": ZERO, "interest": ZERO, "lines": []})
                bucket["amount"] += remaining
                bucket["interest"] += remaining * rate / 100 * pack.months(event.on, as_of)
                bucket["lines"].append(event.line_id)
        for month, bucket in sorted(late.items()):
            exceptions.append(_exception("LATE_DEPOSIT", explanation=f"TDS deducted in {month} under {section} was deposited after the due date.", amount=bucket["amount"], interest=bucket["interest"], section=section, period=month, line_ids=bucket["lines"], cins=bucket["cins"]))
        for month, bucket in sorted(unpaid.items()):
            code_name = "NOT_DEPOSITED" if bucket["amount"] > tolerance else "ROUNDING"
            exceptions.append(_exception(code_name, explanation=f"TDS deducted in {month} under {section} has no matching challan for {rupees(bucket['amount'])}.", amount=bucket["amount"], interest=bucket["interest"] if code_name == "NOT_DEPOSITED" else ZERO, section=section, period=month, line_ids=bucket["lines"]))
        for challan in pool.get(code, []):
            if challan["open"] > tolerance:
                exceptions.append(_exception("UNCONSUMED_CHALLAN", explanation=f"Challan {challan['cin']} has {rupees(challan['open'])} not matched to any deduction in the books.", amount=challan["open"], section=section, period=challan["deposit_date"].strftime("%Y-%m"), cins=[challan["cin"]]))
    return exceptions
