"""Deterministic TDS engine: books liability, deduction, and deposit.

Pure functions over plain dicts. The service layer loads data and persists the
result; nothing here touches the database, the clock, or the network.

Inputs:
- accounts: {id, name, is_party_group, is_cash_bank, tax_details, closing_balance?}
  where closing_balance is the signed year-end balance (None when the books have no opening balances).
- entries: {id, posting_date, source_document_id, lines: [{id, ledger_account_id, amount}]}
  where amount is signed (debit positive).
- nature_overrides: {account_id: nature_code | None}; None means "not applicable".
- challans: {cin, deposit_date, section_code, tax_amount}
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from difflib import SequenceMatcher
from typing import Any, Iterable, Mapping

from app.tds.rulepack import RulePack
from app.tds.statement import quarter_of, statement_due_date

ZERO = Decimal("0")

OWNERS = {
    "NOT_DEDUCTED": "client",
    "SHORT_DEDUCTION": "client",
    "EXCESS_DEDUCTION": "client",
    "LATE_DEDUCTION": "client",
    "NOT_DEPOSITED": "client",
    "LATE_DEPOSIT": "client",
    "UNCONSUMED_CHALLAN": "client",
    "PAYABLE_MISMATCH": "client",
    "PAN_INOPERATIVE": "client",
    "NOT_REPORTED": "client",
    "PAN_MISMATCH": "client",
    "SECTION_MISMATCH": "client",
    "QUARTER_ERROR": "client",
    "LATE_FILING": "client",
    "CREDIT_NOT_IN_26AS": "client",
    "CREDIT_NOT_IN_BOOKS": "staff",
    "TIMING": "system",
    "ROUNDING": "manager",
    "NEEDS_REVIEW": "staff",
}


def rupees(value: Decimal) -> Decimal:
    return value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)


# Tally fills unset statutory fields with these (after the &#4; control char is stripped).
NOT_APPLICABLE = {"", "not applicable", "any", "undefined"}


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
    entry_id: int | None = None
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
            nature_overrides: Mapping[int, str | None], challans: list[Mapping[str, Any]], *, as_of: date,
            statements: list[Mapping[str, Any]] = (), form26as: list[Mapping[str, Any]] = (), form26as_as_of: date | None = None,
            period_end: date | None = None) -> dict[str, Any]:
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
        elif str(tally_nature or "").strip().casefold() not in NOT_APPLICABLE:
            unmapped[account["id"]] = str(tally_nature)

    for account_id, tally_nature in sorted(unmapped.items()):
        exceptions.append(_exception("NEEDS_REVIEW", explanation=f"Ledger '{by_id[account_id]['name']}' has Tally nature of payment '{tally_nature}', which the rule pack does not map. Confirm its nature.", party=by_id[account_id]["name"], party_account_id=account_id))

    def is_party(account_id: int) -> bool:
        account = by_id.get(account_id) or {}
        details = account.get("tax_details") or {}
        if account_id in nature_of or account_id in tds_ledgers or account.get("is_cash_bank") or account.get("is_tds_receivable"):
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
            liability_events[(party, nature_of[line["ledger_account_id"]])].append(_Event(entry["posting_date"], Decimal(line["amount"]), line["id"], entry["id"]))
        for line in tds_lines:
            nature = tds_ledgers[line["ledger_account_id"]] or (voucher_natures[0] if len(voucher_natures) == 1 else None)
            if nature is None:
                known = sorted({key[1] for key in liability_events if key[0] == party})
                nature = known[0] if len(known) == 1 else None
            if nature is None:
                exceptions.append(_exception("NEEDS_REVIEW", explanation=f"TDS credited in voucher '{entry['source_document_id']}' cannot be tied to one nature of payment.", amount=-Decimal(line["amount"]), party=by_id[party]["name"], party_account_id=party, period=entry["posting_date"].isoformat(), line_ids=[line["id"]]))
                continue
            deductions[(party, nature)].append(_Event(entry["posting_date"], -Decimal(line["amount"]), line["id"], entry["id"]))

    liabilities: list[dict[str, Any]] = []
    deposit_events: list[tuple[str, _Event, str, int, Decimal]] = []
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

        # A deduction settles the bill in its own voucher first, then the oldest open liability (FIFO).
        late_interest = ZERO
        late_principal = ZERO
        excess = ZERO
        for deduction in deducted:
            remaining = deduction.amount
            for event in sorted((e for e in liable if e.open > 0), key=lambda e: (e.entry_id != deduction.entry_id, e.on, e.line_id)):
                if remaining <= 0:
                    break
                take = min(remaining, event.open)
                if event.due and deduction.on > event.due:
                    late_interest += take * pack.interest_rate("late_deduction") / 100 * pack.months(event.due, deduction.on)
                    late_principal += take
                event.open -= take
                remaining -= take
            excess += remaining
            deposit_events.append((nature_code, deduction, name, party, rate))

        required = sum((e.required for e in liable), ZERO)
        total_deducted = sum((d.amount for d in deducted), ZERO)
        short = sum((e.open for e in liable), ZERO)
        short_interest = sum((e.open * pack.interest_rate("late_deduction") / 100 * pack.months(e.due, as_of) for e in liable if e.open > 0 and e.due), ZERO)
        line_ids = [e.line_id for e in events] + [d.line_id for d in deducted]
        # Form 3CD Clause 34(a) columns 6-9 and the base for 40(a)(ia).
        full = [e for e in liable if e.open <= 0]
        lower = [e for e in liable if 0 < e.open < e.required]
        none = [e for e in liable if e.required > 0 and e.open >= e.required]
        liabilities.append({
            **common,
            "pan": details.get("pan"),
            "deductee_class": cls,
            "full_rate_base": sum((e.amount for e in full), ZERO),
            "full_rate_tax": sum((e.required for e in full), ZERO),
            "lower_rate_base": sum((e.amount for e in lower), ZERO),
            "lower_rate_tax": sum((e.required - e.open for e in lower), ZERO),
            "not_deducted_base": sum((e.amount for e in none), ZERO),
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
    payable_exceptions, year_end_payable = _year_end_payable(pack, accounts, challans, period_end=period_end, tolerance=tolerance)
    exceptions.extend(payable_exceptions)
    statement_exceptions, statement_totals = _statements(pack, deposit_events, by_id, statements, challans, tolerance=tolerance)
    exceptions.extend(statement_exceptions)
    receivable_exceptions, receivable = _receivable(pack, entries, by_id, is_party, form26as, form26as_as_of, tolerance=tolerance)
    exceptions.extend(receivable_exceptions)
    disallowances = _disallowances(pack, liabilities, exceptions)
    gates = _gates(liabilities, exceptions, statement_totals, disallowances, tolerance=tolerance)
    deducted_total = sum((event.amount for _, event, _, _, _ in deposit_events), ZERO)
    unpaid = sum((e["amount"] for e in exceptions if e["code"] == "NOT_DEPOSITED"), ZERO)
    summary = {
        "liable_amount": sum((row["liable_amount"] for row in liabilities), ZERO),
        "tds_required": sum((row["tds_required"] for row in liabilities), ZERO),
        "tds_deducted": deducted_total,
        "challan_total": sum((Decimal(c["tax_amount"]) for c in challans), ZERO),
        "deposit_match_rate": float(((deducted_total - unpaid) / deducted_total).quantize(Decimal("0.0001"))) if deducted_total else None,
        "exception_counts": {code: sum(1 for e in exceptions if e["code"] == code) for code in sorted({e["code"] for e in exceptions})},
        "interest_total": sum((e["interest"] for e in exceptions), ZERO),
        "statements": statement_totals,
        "receivable": receivable,
        "year_end_payable": year_end_payable,
        "gates": gates,
    }
    return {"liabilities": liabilities, "exceptions": exceptions, "summary": summary, "disallowances": disallowances}


def _challan_key(pack: RulePack, code: str) -> str:
    """Normalize a challan section code; the pack's first code for a nature is canonical."""
    text = "".join(str(code or "").upper().split())
    if text.startswith("19"):
        text = text[1:]
    for nature in pack.natures.values():
        if text in nature["challan_codes"]:
            return nature["challan_codes"][0]
    return text


def _deposits(pack: RulePack, deposit_events: list[tuple[str, _Event, str, int, Decimal]], challans: list[Mapping[str, Any]], *, as_of: date) -> list[dict[str, Any]]:
    """Allocate challans to deductions FIFO within each challan section code."""
    tolerance = pack.amount_tolerance
    rate = pack.interest_rate("late_deposit")
    exceptions: list[dict[str, Any]] = []
    by_code: dict[str, list[tuple[_Event, str, int, str, Decimal]]] = defaultdict(list)
    for nature_code, event, name, party, party_rate in deposit_events:
        by_code[pack.natures[nature_code]["challan_codes"][0]].append((event, name, party, nature_code, party_rate))
    pool: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for challan in sorted(challans, key=lambda c: (c["deposit_date"], c["cin"])):
        pool[_challan_key(pack, challan["section_code"])].append({**challan, "open": Decimal(challan["tax_amount"])})

    for code in sorted(set(by_code) | set(pool)):
        section = next((n["section"].split("(")[0] for n in pack.natures.values() if n["challan_codes"][0] == code), code)
        late: dict[str, dict[str, Any]] = {}
        unpaid: dict[tuple[str, int], dict[str, Any]] = {}
        for event, name, party, nature_code, party_rate in sorted(by_code.get(code, []), key=lambda item: (item[0].on, item[0].line_id)):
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
                bucket = unpaid.setdefault((month, party), {"amount": ZERO, "base": ZERO, "interest": ZERO, "lines": [], "name": name, "nature": nature_code})
                bucket["amount"] += remaining
                bucket["base"] += remaining * 100 / party_rate if party_rate else ZERO
                bucket["interest"] += remaining * rate / 100 * pack.months(event.on, as_of)
                bucket["lines"].append(event.line_id)
        for month, bucket in sorted(late.items()):
            exceptions.append(_exception("LATE_DEPOSIT", explanation=f"TDS deducted in {month} under {section} was deposited after the due date.", amount=bucket["amount"], interest=bucket["interest"], section=section, period=month, line_ids=bucket["lines"], cins=bucket["cins"]))
        for (month, party), bucket in sorted(unpaid.items(), key=lambda item: (item[0][0], bucket_name(item[1]))):
            code_name = "NOT_DEPOSITED" if bucket["amount"] > tolerance else "ROUNDING"
            exceptions.append(_exception(code_name, explanation=f"TDS of {rupees(bucket['amount'])} deducted from '{bucket['name']}' in {month} under {section} has no matching challan.", amount=bucket["amount"], base_amount=bucket["base"], interest=bucket["interest"] if code_name == "NOT_DEPOSITED" else ZERO, party=bucket["name"], party_account_id=party, nature_code=bucket["nature"], section=section, period=month, line_ids=bucket["lines"]))
        for challan in pool.get(code, []):
            if challan["open"] > tolerance:
                exceptions.append(_exception("UNCONSUMED_CHALLAN", explanation=f"Challan {challan['cin']} has {rupees(challan['open'])} not matched to any deduction in the books.", amount=challan["open"], section=section, period=challan["deposit_date"].strftime("%Y-%m"), cins=[challan["cin"]]))
    return exceptions


def _year_end_payable(pack: RulePack, accounts: list[Mapping[str, Any]], challans: list[Mapping[str, Any]], *,
                      period_end: date | None, tolerance: Decimal) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """TDS Payable at year end is the last month's TDS (plus any arrears), so it should equal the challans paid by that month's due date."""
    ledgers = [a for a in accounts if str((a.get("tax_details") or {}).get("tax_type") or "").strip().upper() == "TDS" and not a.get("is_tds_receivable")]
    if period_end is None or not ledgers:
        return [], None
    window = {"from": (period_end + timedelta(days=1)).isoformat(), "to": pack.deposit_due_date(period_end).isoformat(), "ledgers": sorted(a["name"] for a in ledgers)}
    missing = sorted(a["name"] for a in ledgers if a.get("closing_balance") is None)
    if missing:
        return [], {**window, "payable": None, "challans": None, "difference": None, "missing_balance": missing}
    payable = -sum((Decimal(a["closing_balance"]) for a in ledgers), ZERO)  # a credit balance is negative
    paid = sorted((c for c in challans if period_end < c["deposit_date"] <= pack.deposit_due_date(period_end)), key=lambda c: (c["deposit_date"], c["cin"]))
    challan_total = sum((Decimal(c["tax_amount"]) for c in paid), ZERO)
    difference = payable - challan_total
    summary = {**window, "payable": payable, "challans": challan_total, "difference": difference, "missing_balance": []}
    if abs(difference) <= tolerance:
        return [], summary
    more = "more than" if difference > 0 else "less than"
    explanation = (f"TDS Payable closing balance on {period_end.isoformat()} is {rupees(payable)}, {rupees(abs(difference))} {more} the {rupees(challan_total)} "
                   f"of challans paid {window['from']} to {window['to']} ({len(paid)} challans).")
    return [_exception("PAYABLE_MISMATCH", explanation=explanation, amount=abs(difference), period=period_end.strftime("%Y-%m"), cins=[c["cin"] for c in paid])], summary


def bucket_name(bucket: Mapping[str, Any]) -> str:
    return str(bucket.get("name") or "")


def _similar(left: str, right: str) -> float:
    normalize = lambda value: " ".join(sorted(re.sub(r"[^a-z0-9 ]", " ", value.casefold()).replace("private", "pvt").replace("limited", "ltd").split()))
    return SequenceMatcher(None, normalize(left), normalize(right)).ratio()


def _statements(pack: RulePack, deposit_events: list[tuple[str, _Event, str, int, Decimal]], by_id: Mapping[int, Mapping[str, Any]],
                statements: list[Mapping[str, Any]], challans: list[Mapping[str, Any]], *, tolerance: Decimal) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Books deduction vs 26Q deductee rows, statement challans vs uploaded challans, and 234E."""
    exceptions: list[dict[str, Any]] = []
    totals: list[dict[str, Any]] = []
    filed = {s["quarter"]: s for s in statements}
    books: dict[tuple[str, str, str], dict[str, Any]] = {}
    for nature_code, event, name, party, _ in deposit_events:
        pan = (by_id[party].get("tax_details") or {}).get("pan") or "PANNOTAVBL"
        key = (pan, pack.natures[nature_code]["challan_codes"][0], quarter_of(event.on))
        row = books.setdefault(key, {"amount": ZERO, "name": name, "party": party, "nature": nature_code, "lines": []})
        row["amount"] += event.amount
        row["lines"].append(event.line_id)
    # Missing quarters are flagged only once statements are in play; gates 3 and 4 cover "none uploaded".
    for quarter in sorted({key[2] for key in books} - set(filed)) if statements else ():
        amount = sum((row["amount"] for key, row in books.items() if key[2] == quarter), ZERO)
        exceptions.append(_exception("NEEDS_REVIEW", explanation=f"TDS of {rupees(amount)} was deducted in {quarter} but no 26Q statement for {quarter} is uploaded.", amount=amount, period=quarter))
    reported: dict[tuple[str, str, str], dict[str, Any]] = {}
    known_cins = {c["cin"] for c in challans}
    for statement in statements:
        quarter = statement["quarter"]
        stmt_tds = ZERO
        for row in statement["deductees"]:
            key = (row["pan"] or "PANNOTAVBL", _challan_key(pack, row["section_code"]), quarter)
            item = reported.setdefault(key, {"amount": ZERO, "name": row["name"], "lines": []})
            item["amount"] += Decimal(row["tds"])
            item["lines"].append(row["line"])
            stmt_tds += Decimal(row["tds"])
        challan_tax = sum((Decimal(c["tax_amount"]) for c in statement["challans"]), ZERO)
        missing = sorted(c["cin"] for c in statement["challans"] if c["cin"] and c["cin"] not in known_cins)
        for cin in missing:
            exceptions.append(_exception("NEEDS_REVIEW", explanation=f"26Q {quarter} quotes challan {cin}, which is not among the uploaded challans.", period=quarter, cins=[cin]))
        due, filed_on = statement["due_date"], statement.get("filed_on")
        if filed_on and filed_on > due:
            fee_rule = pack.data["fees"]["late_filing"]
            fee = min(Decimal(fee_rule["amount"]) * (filed_on - due).days, stmt_tds)
            fee_paid = sum((Decimal(c["fee"]) for c in statement["challans"]), ZERO)
            exceptions.append(_exception("LATE_FILING", explanation=f"26Q {quarter} was filed on {filed_on.isoformat()}, {(filed_on - due).days} days after {due.isoformat()}; 234E fee {rupees(fee)}, {rupees(fee_paid)} paid.", amount=max(fee - fee_paid, ZERO), base_amount=fee, period=quarter))
        paid_interest = [c for c in statement["challans"] if Decimal(c.get("interest") or 0) > 0]
        totals.append({"quarter": quarter, "tan": statement.get("tan"), "form": statement.get("form"), "due_date": due, "filed_on": filed_on, "statement_tds": stmt_tds,
                       "interest_paid": sum((Decimal(c["interest"]) for c in paid_interest), ZERO), "interest_paid_on": max((c["deposit_date"] for c in paid_interest if c.get("deposit_date")), default=None),
                       "books_tds": sum((row["amount"] for key, row in books.items() if key[2] == quarter), ZERO), "challan_tax": challan_tax, "challans_missing": missing})

    def emit(code: str, row: Mapping[str, Any], amount: Decimal, explanation: str, period: str, lines: Iterable[int] = ()) -> None:
        exceptions.append(_exception(code, explanation=explanation, amount=amount, party=row["name"], party_account_id=row.get("party"), nature_code=row.get("nature"),
                                     section=pack.natures[row["nature"]]["section"] if row.get("nature") else None, period=period, line_ids=[*row.get("lines", ()), *lines] if row.get("party") else ()))

    for key in sorted(books):
        row = books[key]
        if key[2] not in filed:
            # Unfiled quarter: only a row reported in another quarter's statement is checkable.
            match = next((k for k in sorted(reported) if k[0] == key[0] and k[1] == key[1]), None)
            if match:
                reported.pop(match)
                emit("QUARTER_ERROR", row, row["amount"], f"TDS deducted from '{row['name']}' in {key[2]} is reported in the {match[2]} statement.", key[2])
            continue
        if key in reported:
            got = reported.pop(key)["amount"]
            if row["amount"] - got > tolerance:
                emit("NOT_REPORTED", row, row["amount"] - got, f"{rupees(row['amount'])} deducted from '{row['name']}' in {key[2]} but {rupees(got)} reported in 26Q.", key[2])
            elif got - row["amount"] > tolerance:
                emit("NEEDS_REVIEW", row, got - row["amount"], f"26Q {key[2]} reports {rupees(got)} for '{row['name']}' but the books show {rupees(row['amount'])}.", key[2])
            continue
        pan, code, quarter = key
        match = next((k for k in sorted(reported) if k[0] == pan and k[2] == quarter), None)
        if match:
            reported.pop(match)
            emit("SECTION_MISMATCH", row, row["amount"], f"'{row['name']}' is reported under section code {match[1]} in 26Q {quarter}; the books deduction is under {code}.", quarter)
            continue
        match = next((k for k in sorted(reported) if k[0] == pan and k[1] == code), None)
        if match:
            reported.pop(match)
            emit("QUARTER_ERROR", row, row["amount"], f"TDS deducted from '{row['name']}' in {quarter} is reported in the {match[2]} statement.", quarter)
            continue
        candidates = [(k, _similar(row["name"], reported[k]["name"])) for k in sorted(reported) if k[1] == code and k[2] == quarter]
        best = max(candidates, key=lambda item: item[1], default=None)
        if best and best[1] >= 0.9:
            reported.pop(best[0])
            emit("PAN_MISMATCH", row, row["amount"], f"26Q {quarter} reports '{row['name']}' under PAN {best[0][0]} but the books carry {pan} (name match {best[1]:.2f}; review).", quarter)
            continue
        emit("NOT_REPORTED", row, row["amount"], f"TDS of {rupees(row['amount'])} deducted from '{row['name']}' in {quarter} is missing from the 26Q statement.", quarter)
    for key in sorted(reported):
        item = reported[key]
        emit("NEEDS_REVIEW", {"name": item["name"]}, item["amount"], f"26Q {key[2]} reports {rupees(item['amount'])} for '{item['name']}' (PAN {key[0]}, code {key[1]}) with no matching deduction in the books.", key[2])
    return exceptions, totals


def _disallowances(pack: RulePack, liabilities: list[Mapping[str, Any]], exceptions: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Clause 21(b): 40(a)(ia) disallowance on expense where TDS was not deducted or not deposited."""
    rate = Decimal(pack.data["disallowance"]["resident"])
    rows = [
        {"party": row["party"], "section": row["section"], "reason": "not_deducted", "base_amount": row["not_deducted_base"], "disallowance": rupees(row["not_deducted_base"] * rate / 100)}
        for row in liabilities if row["not_deducted_base"] > 0
    ]
    rows += [
        {"party": e["party"], "section": e["section"], "reason": "not_deposited", "base_amount": e["base_amount"], "disallowance": rupees(e["base_amount"] * rate / 100)}
        for e in exceptions if e["code"] == "NOT_DEPOSITED"
    ]
    return rows


def _gates(liabilities: list[Mapping[str, Any]], exceptions: list[Mapping[str, Any]], statements: list[Mapping[str, Any]],
           disallowances: list[Mapping[str, Any]], *, tolerance: Decimal) -> list[dict[str, Any]]:
    unmapped = [e for e in exceptions if e["code"] == "NEEDS_REVIEW" and "nature of payment" in e["explanation"]]
    arithmetic = [row["party"] for row in liabilities if row["liable_amount"] != row["full_rate_base"] + row["lower_rate_base"] + row["not_deducted_base"]]
    books_vs_returns = [s["quarter"] for s in statements if abs(s["books_tds"] - s["statement_tds"]) > tolerance]
    returns_vs_challans = [s["quarter"] for s in statements if abs(s["statement_tds"] - s["challan_tax"]) > tolerance or s["challans_missing"]]
    defaults = [e for e in exceptions if e["code"] in {"NOT_DEDUCTED", "NOT_DEPOSITED"}]
    uncovered = [e for e in defaults if not any(d["party"] == e["party"] and d["section"] == e["section"] for d in disallowances)]
    return [
        {"key": "books_population", "label": "Books population fully mapped to natures (Clause 34 col 4)", "passed": not unmapped, "detail": f"{len(unmapped)} ledgers with an unmapped nature", "codes": ["NEEDS_REVIEW"], "waivable": True},
        {"key": "clause34_arithmetic", "label": "Col 5 = Col 6 + Col 8 + amount not deducted", "passed": not arithmetic, "detail": ", ".join(arithmetic) or "all rows balance", "codes": [], "waivable": False},
        {"key": "books_vs_statements", "label": "TDS per books = TDS per 26Q statements", "passed": bool(statements) and not books_vs_returns, "detail": ("quarters differ: " + ", ".join(books_vs_returns)) if books_vs_returns else (f"{len(statements)} statements agree" if statements else "no statements uploaded"), "codes": ["NOT_REPORTED", "PAN_MISMATCH", "SECTION_MISMATCH", "QUARTER_ERROR", "NEEDS_REVIEW"], "waivable": bool(statements)},
        {"key": "statements_vs_challans", "label": "TDS per statements = challans consumed", "passed": bool(statements) and not returns_vs_challans, "detail": ("quarters differ: " + ", ".join(returns_vs_challans)) if returns_vs_challans else (f"{len(statements)} statements agree" if statements else "no statements uploaded"), "codes": ["NEEDS_REVIEW", "NOT_DEPOSITED", "UNCONSUMED_CHALLAN"], "waivable": bool(statements)},
        {"key": "defaults_disallowance", "label": "Every default carries a Clause 21(b) disallowance", "passed": not uncovered, "detail": f"{len(defaults)} defaults, {len(uncovered)} without a disallowance row", "codes": ["NOT_DEDUCTED", "NOT_DEPOSITED"], "waivable": True},
    ]


COUNTED_26AS_STATUS = {"F", "O", "P"}


def _receivable(pack: RulePack, entries: list[Mapping[str, Any]], by_id: Mapping[int, Mapping[str, Any]], is_party, form26as: list[Mapping[str, Any]],
                as_of: date | None, *, tolerance: Decimal) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Deductee side: TDS receivable booked against customers vs 26AS Part I credits, by deductor and quarter."""
    books: dict[tuple[str, str, int], dict[str, Any]] = {}
    exceptions: list[dict[str, Any]] = []
    for entry in entries:
        claimed = [line for line in entry["lines"] if (by_id.get(line["ledger_account_id"]) or {}).get("is_tds_receivable") and Decimal(line["amount"]) > 0]
        if not claimed:
            continue
        customers = sorted({line["ledger_account_id"] for line in entry["lines"] if is_party(line["ledger_account_id"])})
        amount = sum((Decimal(line["amount"]) for line in claimed), ZERO)
        if len(customers) != 1:
            exceptions.append(_exception("NEEDS_REVIEW", explanation=f"TDS receivable in voucher '{entry['source_document_id']}' cannot be tied to one customer.", amount=amount, period=entry["posting_date"].isoformat(), line_ids=[l["id"] for l in claimed]))
            continue
        name = by_id[customers[0]]["name"]
        row = books.setdefault((name, quarter_of(entry["posting_date"]), _fy(entry["posting_date"])), {"amount": ZERO, "lines": [], "party": customers[0]})
        row["amount"] += amount
        row["lines"].extend(l["id"] for l in claimed)
    if not form26as:
        return exceptions, ({"books": sum((r["amount"] for r in books.values()), ZERO), "form26as": None, "as_of": None} if books else None)
    credits: dict[tuple[str, str, str, int], dict[str, Any]] = {}
    not_final = ZERO
    for row in form26as:
        if row["status"] not in COUNTED_26AS_STATUS:
            not_final += Decimal(row["tax_deducted"])
            continue
        key = (row["deductor_name"], row["tan"], quarter_of(row["transaction_date"]), _fy(row["transaction_date"]))
        credits.setdefault(key, {"amount": ZERO})["amount"] += Decimal(row["tax_deducted"])
    for (name, quarter, fy), row in sorted(books.items()):
        candidates = [(k, _similar(name, k[0])) for k in sorted(credits) if k[2] == quarter and k[3] == fy]
        best = max(candidates, key=lambda item: item[1], default=None)
        got = ZERO
        if best and best[1] >= 0.85:
            got = credits.pop(best[0])["amount"]
        common = {"party": name, "party_account_id": row["party"], "period": f"FY{fy}-{quarter}", "line_ids": row["lines"]}
        if row["amount"] - got > tolerance:
            settle_by = statement_due_date(fy, quarter) + timedelta(days=15)
            if as_of and as_of < settle_by:
                exceptions.append(_exception("TIMING", explanation=f"26AS as of {as_of.isoformat()} predates {settle_by.isoformat()}, when {quarter} credits from '{name}' should appear; recheck after the next download.", amount=row["amount"] - got, **common))
            else:
                exceptions.append(_exception("CREDIT_NOT_IN_26AS", explanation=f"TDS receivable of {rupees(row['amount'])} from '{name}' in {quarter}; 26AS shows {rupees(got)}. Ask the customer to file or correct its statement.", amount=row["amount"] - got, **common))
        elif got - row["amount"] > tolerance:
            exceptions.append(_exception("CREDIT_NOT_IN_BOOKS", explanation=f"26AS shows {rupees(got)} from '{name}' in {quarter} but the books record {rupees(row['amount'])}.", amount=got - row["amount"], **common))
    for (name, tan, quarter, fy), row in sorted(credits.items()):
        exceptions.append(_exception("CREDIT_NOT_IN_BOOKS", explanation=f"26AS credit of {rupees(row['amount'])} from '{name}' ({tan}) in {quarter} has no TDS receivable in the books.", amount=row["amount"], party=name, period=f"FY{fy}-{quarter}"))
    return exceptions, {
        "books": sum((r["amount"] for r in books.values()), ZERO),
        "form26as": sum((Decimal(r["tax_deducted"]) for r in form26as if r["status"] in COUNTED_26AS_STATUS), ZERO),
        "not_final": not_final,
        "as_of": as_of,
    }


def _fy(on: date) -> int:
    return on.year if on.month >= 4 else on.year - 1
