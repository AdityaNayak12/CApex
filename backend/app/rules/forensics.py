"""Pure, deterministic forensic checks over canonical journal entries."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Iterable

from app.db.models import AuditException, Entity
from app.rules.account_groups import account_group_text


DEFAULT_FORENSIC_SETTINGS = {
    "round_value_min": Decimal("1000"),
    "round_value_divisor": Decimal("1000"),
    "period_end_days": 3,
    "backdated_days": 30,
    "high_value_multiplier": Decimal("10"),
    "high_value_threshold": None,
    "user_concentration_share": Decimal("0.50"),
    "account_concentration_share": Decimal("0.50"),
    "concentration_min_entries": 3,
    "account_movement_threshold": Decimal("100000"),
    "near_duplicate_amount_tolerance": Decimal("0.01"),
    "holidays": (),
    "manual_voucher_types": ("manual", "journal", "general journal", "adjustment", "je"),
    "allowed_voucher_types": (
        "invoice", "payment", "receipt", "journal", "manual", "general journal", "adjustment",
        "credit note", "debit note", "sales", "purchase", "bank", "cash", "contra", "reversal",
    ),
}


def _value(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(key, default)
    return getattr(value, key, default)


def _decimal(value: Any, default: Decimal = Decimal("0")) -> Decimal:
    try:
        return Decimal(str(value)) if value is not None else default
    except Exception:
        return default


def _date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)) if value else None
    except (TypeError, ValueError):
        return None


def _lines(entry: Any) -> list[Any]:
    return list(_value(entry, "lines", ()) or ())


def _account(line: Any) -> Any:
    return _value(line, "ledger_account")


def _account_id(line: Any) -> int | str | None:
    account = _account(line)
    return _value(line, "ledger_account_id", _value(account, "id"))


def _account_name(line: Any) -> str:
    account = _account(line)
    return str(_value(account, "name", _value(line, "account_name", "")) or "")


def _account_group(line: Any) -> str:
    account = _account(line)
    if account is not None and _value(account, "group_path", None):
        return account_group_text(account)
    return str(_value(account, "group_name", _value(line, "account_group", "")) or "")


def _is_input_gst(name: str) -> bool:
    """An input credit ledger sits under Duties & Taxes (credit side) but normally holds a debit balance."""
    text = name.lower()
    return bool(re.search(r"\bitc\b|\binput\b.*(gst|tax|cess)|(gst|tax|cess).*\binput\b", text)) and not re.search(r"output|payable", text)


def _amount(entry: Any) -> Decimal:
    lines = _lines(entry)
    if not lines:
        return _decimal(_value(entry, "amount")).copy_abs()
    debit = sum(
        (_decimal(_value(line, "amount")).copy_abs() for line in lines if str(_value(line, "side", "")).lower() == "debit"),
        Decimal("0"),
    )
    credit = sum(
        (_decimal(_value(line, "amount")).copy_abs() for line in lines if str(_value(line, "side", "")).lower() == "credit"),
        Decimal("0"),
    )
    return max(debit, credit) if debit or credit else sum(
        (_decimal(_value(line, "amount")).copy_abs() for line in lines), Decimal("0")
    )


def _tokens(value: Any) -> tuple[str, ...]:
    return tuple(sorted(set(re.findall(r"[a-z0-9]+", str(value or "").lower()))))


def _account_set(entry: Any) -> tuple[str, ...]:
    return tuple(sorted({str(item) for line in _lines(entry) if (item := (_account_id(line) or _account_name(line)))}, key=str))


def _line_multiset(entry: Any) -> tuple[tuple[str, str, str], ...]:
    return tuple(sorted(
        (
            str(_account_id(line) or _account_name(line)),
            str(_value(line, "side", "")).lower(),
            str(_decimal(_value(line, "amount")).copy_abs().quantize(Decimal("0.01"))),
        )
        for line in _lines(entry)
    ))


def _field_key(entry: Any) -> tuple[Any, ...]:
    return (
        _date(_value(entry, "posting_date")),
        _amount(entry).quantize(Decimal("0.01")),
        _account_set(entry),
        _tokens(_value(entry, "narration")),
    )


def _amounts_close(left: Decimal, right: Decimal, tolerance: Decimal) -> bool:
    larger = max(left, right)
    return larger > 0 and abs(left - right) / larger <= tolerance


_REVERSAL_DAYS = 7
_FIELD_NAMES = ("date", "amount", "ledgers", "narration")  # the order of _field_key
_MISSING_TEXT_SAMPLE = 20  # entries listed on the summary finding; the full count is in its message


def _entry_sort_key(entry: Any) -> tuple[str, str]:
    when = _date(_value(entry, "posting_date")) or date.min
    return when.isoformat(), str(_value(entry, "id", _value(entry, "source_document_id", "")))


def _day(value: date | None) -> str:
    return f"{value.day} {value:%b %Y}" if value else "no date"


def _percent(share: Decimal) -> str:
    return f"{(share * 100).normalize():f}%"


def _entry_label(entry: Any) -> str:
    """How a reader finds an entry: its document number, unless that is a long generated id, and its date."""
    number = next((metadata["tally_voucher_number"] for metadata in _metadata(entry) if metadata.get("tally_voucher_number")), None)
    number = str(number or _value(entry, "source_document_id") or "")
    name = f"document {number}" if 0 < len(number) <= 30 else "the entry"
    return f"{name} dated {_day(_date(_value(entry, 'posting_date')))}"


def _source(entry: Any) -> dict[str, Any]:
    metadata = _value(entry, "source_metadata", {}) or {}
    return {
        "source_document_id": _value(entry, "source_document_id"),
        "import_batch_id": _value(entry, "import_batch_id"),
        "source_row_numbers": sorted({int(_value(line, "source_row_number")) for line in _lines(entry) if _value(line, "source_row_number") is not None}),
        "metadata": metadata if isinstance(metadata, dict) else {},
    }


def _metadata(entry: Any) -> list[dict[str, Any]]:
    values: list[dict[str, Any]] = []
    entry_metadata = _value(entry, "source_metadata", {}) or {}
    if isinstance(entry_metadata, dict):
        values.append(entry_metadata)
    for line in _lines(entry):
        line_metadata = _value(line, "source_metadata", {}) or {}
        if isinstance(line_metadata, dict):
            values.append(line_metadata)
    return values


def _fingerprint(rule: str, entity_id: Any, refs: Iterable[Any], key: Any) -> str:
    raw = "|".join((rule, str(entity_id), ",".join(sorted(str(ref) for ref in refs)), repr(key)))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _finding(
    entity: Entity,
    rule: str,
    entry: Any,
    period_start: date,
    period_end: date,
    message: str,
    *,
    # The client correction request prints explanation and action without the message: keep them complete and neutral.
    severity: str = "warning",
    explanation: str,
    action: str,
    key: Any = None,
    related: Iterable[Any] = (),
    account_id: Any = None,
    professional_reference: str | None = None,
) -> AuditException:
    related = tuple(related)
    entry_id = _value(entry, "id")
    refs = [entry_id or _value(entry, "source_document_id"), *(_value(other, "id") or _value(other, "source_document_id") for other in related)]
    refs = [ref for ref in refs if ref is not None]
    account_ids = sorted({ref for line in _lines(entry) if (ref := _account_id(line)) is not None}, key=str)
    source = _source(entry)
    source["related_source_document_ids"] = [
        _value(other, "source_document_id") for other in related if _value(other, "source_document_id")
    ]
    finding = AuditException(
        entity_id=_value(entity, "id"),
        period_start=period_start,
        period_end=period_end,
        rule_name=rule,
        rule_id=rule,
        ledger_account_id=account_id if account_id is not None else (_account_id(_lines(entry)[0]) if _lines(entry) else None),
        severity=severity,
        message=message,
        explanation=explanation,
        suggested_action=action,
        professional_reference=professional_reference,
        journal_entry_id=entry_id,
        account_refs=account_ids,
        journal_refs=refs,
        source_reference=source,
        evidence_reference={},
        materiality_behavior={"apply": False, "reason": "forensic signal retained regardless of materiality"},
        apply_materiality=False,
        resolution_metadata={},
        status="open",
    )
    finding.fingerprint = _fingerprint(rule, _value(entity, "id"), refs, key if key is not None else _field_key(entry))
    return finding


def _setting(settings: dict[str, Any], key: str) -> Any:
    value = settings.get(key, DEFAULT_FORENSIC_SETTINGS[key])
    return DEFAULT_FORENSIC_SETTINGS[key] if value is None and key not in {"high_value_threshold", "account_movement_threshold"} else value


def run_forensic_checks(entity: Entity, entries: Iterable[Any], period_start: date, period_end: date, settings: dict[str, Any] | None = None, closing_balances: dict[Any, Decimal] | None = None) -> list[AuditException]:
    """Run the versioned forensic pack with explicit deterministic thresholds.

    closing_balances maps ledger account id to its trial balance closing. The core trial balance rules judge those
    balances, so the balance checks here only cover a ledger that is not in it.
    """
    configured = dict(DEFAULT_FORENSIC_SETTINGS)
    configured.update(getattr(entity, "forensic_settings", {}) or {})
    configured.update(settings or {})
    rows = sorted(list(entries), key=_entry_sort_key)
    findings: list[AuditException] = []

    signatures: dict[tuple[Any, ...], list[Any]] = defaultdict(list)
    for row in rows:
        signatures[_field_key(row)].append(row)
    for group in signatures.values():
        if len(group) > 1:
            original = _entry_label(group[0])
            for row in group[1:]:
                findings.append(_finding(entity, "FOR-DUPLICATE", row, period_start, period_end, "Journal entry duplicates another entry on normalized date, amount, account set, and narration.", explanation=(
                    f"Each document should be posted once. This entry has the same date, amount ({_amount(row):.2f}), ledgers and narration as {original}. "
                    "If both come from one document, the ledgers are overstated."
                ), action=f"Compare the source document of this entry with that of {original}. If it is the same document, reverse one entry.", key=("duplicate", _field_key(row)), related=(group[0],)))

    partial_keys = defaultdict(list)
    line_multisets = defaultdict(list)
    for row in rows:
        key = _field_key(row)
        for i in range(4):
            partial = tuple(key[j] if j != i else None for j in range(4))
            partial_keys[partial].append((key, row))
        line_multisets[_line_multiset(row)].append(row)

    # Near duplicates: exactly one of date, amount, accounts, narration differs. A blank narration is not a
    # matching field, and an amount difference only counts when the amounts are within the tolerance.
    amount_tolerance = _decimal(_setting(configured, "near_duplicate_amount_tolerance"))
    seen_near_dupes = set()
    for partial, group in partial_keys.items():
        if len(group) > 1:
            for i, (left_key, left) in enumerate(group):
                for right_key, right in group[i + 1:]:
                    differing = [n for n in range(4) if left_key[n] != right_key[n]]
                    if len(differing) == 1 and (differing[0] == 3 or left_key[3]) and (
                        differing[0] != 1 or _amounts_close(left_key[1], right_key[1], amount_tolerance)
                    ):
                        pair_key = frozenset([_value(left, "id", id(left)), _value(right, "id", id(right))])
                        if pair_key not in seen_near_dupes:
                            seen_near_dupes.add(pair_key)
                            differs, other = differing[0], _entry_label(left)
                            same = [name for n, name in enumerate(_FIELD_NAMES) if n != differs]
                            detail = {
                                0: f" ({_day(left_key[0])} against {_day(right_key[0])})",
                                1: f" ({left_key[1]:.2f} against {right_key[1]:.2f}, within the {_percent(amount_tolerance)} limit)",
                            }.get(differs, "")
                            findings.append(_finding(entity, "FOR-NEAR-DUPLICATE", right, period_start, period_end, "Journal entry matches another entry on three of four normalized fields and differs on exactly one field.", explanation=(
                                f"Each document should be posted once. This entry has the same {same[0]}, {same[1]} and {same[2]} as {other}, "
                                f"and only the {_FIELD_NAMES[differs]} differs{detail}. Two entries this close may be one document posted twice."
                            ), action=f"Compare the source documents of this entry and {other}. If it is the same document, reverse one entry; if not, note why the {_FIELD_NAMES[differs]} differs.", key=("near", left_key, right_key), related=(left,)))

    # Reversals
    reversal_seen = set()
    for left in rows:
        left_date = _date(_value(left, "posting_date"))
        left_multiset = _line_multiset(left)
        if not left_multiset:
            continue
        reversed_left_lines = tuple(sorted(
            (account, "credit" if side == "debit" else "debit", amount)
            for account, side, amount in left_multiset
        ))
        for right in line_multisets.get(reversed_left_lines, []):
            if _value(left, "id") == _value(right, "id"):
                continue
            # to preserve order logic (left before right in original iteration)
            if _entry_sort_key(left) >= _entry_sort_key(right):
                continue
            right_date = _date(_value(right, "posting_date"))
            if (_amount(left) == _amount(right) and _account_set(left) == _account_set(right)
                    and left_date and right_date and abs((right_date - left_date).days) <= _REVERSAL_DAYS):
                right_id = _value(right, "id")
                if right_id not in reversal_seen:
                    reversal_seen.add(right_id)
                    days = abs((right_date - left_date).days)
                    gap = f"{days} day{'s' if days > 1 else ''} later" if days else "on the same day"
                    findings.append(_finding(entity, "FOR-REVERSAL", right, period_start, period_end, "Entry reverses an equal and opposite entry within the configured reversal window.", explanation=(
                        f"A reversal should have a recorded reason and approval. This entry posts the same ledgers and amounts as {_entry_label(left)} with debit and credit swapped, {gap}. "
                        f"Pairs up to {_REVERSAL_DAYS} days apart are checked, because a pair may correct an error or undo a transaction that did take place."
                    ), action=f"Read this entry with {_entry_label(left)}. Confirm the reason and approval for the reversal, and whether a corrected entry was posted.", key=("pair-reversal", _value(left, "id"), right_id), related=(left,)))

    missing_text: list[Any] = []
    round_min = _decimal(_setting(configured, "round_value_min"))
    divisor = _decimal(_setting(configured, "round_value_divisor"), Decimal("1"))
    for row in rows:
        amount = _amount(row)
        if amount >= round_min > 0 and divisor > 0 and amount % divisor == 0:
            findings.append(_finding(entity, "FOR-ROUND", row, period_start, period_end, f"Entry amount {amount:.2f} is an exact configured round value.", explanation=(
                f"Amounts on invoices and in calculations are rarely exact multiples of {divisor:f}. This entry is for {amount:.2f}; entries of {round_min:f} or more are checked. "
                "A round figure may be an estimate that still needs support."
            ), action="Match the amount to the invoice, contract or calculation behind it. For an estimate or provision, check the working and the approval."))

        kind = str(_value(row, "document_type", "") or "").strip().lower()
        manual_type = kind in {str(value).lower() for value in _setting(configured, "manual_voucher_types")}
        if manual_type or any(metadata.get("manual") is True for metadata in _metadata(row)):
            reason = f"its voucher type is '{kind}'" if manual_type else "the imported data marks it as manual"
            findings.append(_finding(entity, "FOR-MANUAL", row, period_start, period_end, "Entry is marked as a manual or adjustment voucher.", explanation=(
                f"Most entries come from an invoice, a receipt or a payment. This one is a manual or adjustment entry: {reason}. "
                "Such an entry often has no outside document, so the reason for it must be shown separately."
            ), action="Read the voucher with its working or supporting document. Confirm who prepared it, who approved it and why it was needed."))

        posting = _date(_value(row, "posting_date"))
        document = _date(_value(row, "document_date"))
        window = int(_setting(configured, "period_end_days"))
        if posting and period_end - posting <= timedelta(days=window) and posting <= period_end:
            findings.append(_finding(entity, "FOR-PERIOD-END", row, period_start, period_end, "Entry was posted during the configured period-end window.", explanation=(
                f"Income and expenses should be recorded in the period they belong to. This entry was posted on {_day(posting)}, within {window} days of the period end on {_day(period_end)}. "
                "Entries this close to the period end are the most likely to belong to another period."
            ), action="Check the invoice, goods receipt or service date behind the entry and confirm that the amount belongs to this period."))
        backdated_days = int(_setting(configured, "backdated_days"))
        reasons = []
        if posting and posting < period_start:
            reasons.append(f"it was posted on {_day(posting)}, before the period starts")
        if posting and posting > period_end:
            reasons.append(f"it was posted on {_day(posting)}, after the period ends")
        if posting and document and document < posting - timedelta(days=backdated_days):
            reasons.append(f"its document is dated {_day(document)}, {(posting - document).days} days before the posting date of {_day(posting)}")
        if reasons:
            findings.append(_finding(entity, "FOR-BACKDATED", row, period_start, period_end, "Document date and posting date indicate a backdated or post-close entry.", explanation=(
                f"An entry should be posted inside the period {_day(period_start)} to {_day(period_end)}, and within {backdated_days} days of its document. "
                f"For this entry, {' and '.join(reasons)}. The amount may belong to another period."
            ), action="Compare the date on the source document with the posting date. Confirm the reason for the difference and the period the amount belongs to."))
        holidays = {_date(value) for value in _setting(configured, "holidays")}
        if posting and (posting.weekday() >= 5 or posting in holidays):
            findings.append(_finding(entity, "FOR-WEEKEND", row, period_start, period_end, "Entry was posted on a weekend or configured holiday.", explanation=(
                f"Entries are normally posted on working days. This entry was posted on {posting:%A}, {_day(posting)}{', which is on the holiday list' if posting in holidays else ''}. "
                "Saturdays, Sundays and listed holidays are checked, because work outside normal days may miss the usual approval."
            ), action="Confirm that the office worked on that day. If it did not, check the edit log for who entered the voucher, and check its supporting document."))

        allowed = [str(value).lower() for value in _setting(configured, "allowed_voucher_types")]
        if kind and kind not in allowed:
            findings.append(_finding(entity, "FOR-VOUCHER-TYPE", row, period_start, period_end, f"Voucher type '{kind}' is not in the configured normal voucher types.", explanation=(
                f"A voucher is expected to be one of these types: {', '.join(allowed)}. This one is '{kind}'. "
                "A type that is not listed may follow a different approval process."
            ), action=f"Open the voucher and confirm what the type '{kind}' is used for in these books and who approves it."))
        reversal_type = kind in {"reversal", "reverse", "reversal journal"}
        if (reversal_type or "reversal" in str(_value(row, "narration", "") or "").lower() or "reversed" in str(_value(row, "narration", "") or "").lower()) and not any(
            finding.rule_name == "FOR-REVERSAL" and finding.journal_entry_id == _value(row, "id") for finding in findings
        ):
            marked = f"The voucher type of this entry is '{kind}'" if reversal_type else "The narration of this entry mentions a reversal"
            findings.append(_finding(entity, "FOR-REVERSAL", row, period_start, period_end, "Entry is marked or narrated as a reversal.", explanation=(
                f"A reversal should follow an entry that was posted earlier. {marked}, "
                f"but no equal and opposite entry was found in the {_REVERSAL_DAYS} days before it. Without the original entry, the effect of the reversal cannot be checked."
            ), action="Find the original entry. Confirm that the amounts agree, why it was reversed and who approved it."))

        if not _tokens(_value(row, "narration")) and not any(
            str(_value(line, "text") or _value(line, "reference") or "").strip() for line in _lines(row)
        ):
            missing_text.append(row)

        for line in _lines(row):
            name = f"{_account_name(line)} {_account_group(line)}".lower()
            if "suspense" in name:
                findings.append(_finding(entity, "FOR-SUSPENSE", row, period_start, period_end, "Entry moves an amount through a suspense account.", explanation=(
                    f"A suspense ledger should hold an amount only until its correct ledger is known. This entry posts a {str(_value(line, 'side', '')).lower()} of "
                    f"{_decimal(_value(line, 'amount')).copy_abs():.2f} to '{_account_name(line)}'. While it stays there, the accounts do not show what the transaction was."
                ), action=f"Find the document behind this amount in '{_account_name(line)}'. Move the amount to its correct ledger, or identify the entry that already cleared it.", account_id=_account_id(line)))

    if missing_text:
        # One finding per run: a ledger without narrations would otherwise raise one finding per entry.
        count = len(missing_text)
        sample = missing_text[:_MISSING_TEXT_SAMPLE]
        message = "Entry has no narration, line text, or source reference." if count == 1 else (
            f"{count} of {len(rows)} entries have no narration, line text, or source reference "
            f"(first {len(sample)} are linked to this finding)."
        )
        summary = _finding(entity, "FOR-MISSING-TEXT", sample[0], period_start, period_end, message, explanation=(
            f"Every entry should say what it is for, in its narration, line text or reference. {count} of {len(rows)} entries {'has' if count == 1 else 'have'} none of these. "
            "Such an entry cannot be traced to its document or its purpose."
        ), action="Find the source document of each linked entry, and record its purpose and document number.", related=sample[1:])
        summary.fingerprint = _fingerprint("FOR-MISSING-TEXT", _value(entity, "id"), (), ("summary", period_start.isoformat(), period_end.isoformat()))
        findings.append(summary)

    for row in rows:
        for line in _lines(row):
            group = _account_group(line).lower()
            if "related party" in group or "related parties" in group:
                line_amount = _decimal(_value(line, "amount")).copy_abs()
                materiality = _decimal(_value(entity, "materiality_threshold"))
                if line_amount >= materiality:
                    findings.append(_finding(entity, "SA-550-RELATED-PARTY", row, period_start, period_end, "Related party transaction exceeds materiality threshold.", explanation=(
                        f"Each related party transaction at or above materiality ({materiality:.2f}) is checked. This entry posts {line_amount:.2f} to '{_account_name(line)}', which is in a related party group. "
                        "Its terms may differ from those with an outside party, and it may need to be disclosed."
                    ), action="Compare the price and terms in the agreement with those for an outside party, check the approval, and confirm that the amount is in the related party note.", account_id=_account_id(line), professional_reference="SA 550 Related Parties"))

    high_threshold = configured.get("high_value_threshold")
    if high_threshold is None:
        multiplier = _decimal(_setting(configured, "high_value_multiplier"))
        high_threshold = _decimal(_value(entity, "materiality_threshold")) * multiplier
        limit_basis = f"{multiplier:f} times materiality"
    else:
        high_threshold = _decimal(high_threshold)
        limit_basis = "the limit set for this entity"
    for row in rows:
        if _amount(row) >= high_threshold > 0:
            findings.append(_finding(entity, "FOR-HIGH-VALUE", row, period_start, period_end, f"Entry amount {_amount(row):.2f} exceeds the configured high-value threshold of {high_threshold:.2f}.", explanation=(
                f"Each entry of {high_threshold:.2f} or more ({limit_basis}) is checked on its own. This entry is for {_amount(row):.2f}. One error of this size can change the financial statements."
            ), action="Match the entry to its contract or invoice, its approval, and the bank payment or receipt. Confirm the ledgers it is posted to.", severity="error"))

    user_totals: dict[str, Decimal] = defaultdict(Decimal)
    user_rows: dict[str, list[Any]] = defaultdict(list)
    for row in rows:
        metadata = next(
            (metadata for metadata in _metadata(row) if metadata.get("created_by") or metadata.get("user") or metadata.get("user_id")),
            {},
        )
        user = str(metadata.get("created_by") or metadata.get("user") or metadata.get("user_id") or "")
        if user:
            user_totals[user] += _amount(row)
            user_rows[user].append(row)
    total_amount = sum((_amount(row) for row in rows), Decimal("0"))
    minimum = int(_setting(configured, "concentration_min_entries"))
    share_limit = _decimal(_setting(configured, "user_concentration_share"))
    if total_amount and len(rows) >= minimum:
        for user, amount in sorted(user_totals.items()):
            if amount / total_amount >= share_limit and len(user_rows[user]) >= minimum:
                findings.append(_finding(entity, "FOR-USER-CONCENTRATION", user_rows[user][-1], period_start, period_end, f"User '{user}' accounts for {(amount / total_amount * 100):.2f}% of posted value.", explanation=(
                    f"Posting work is normally shared, so that one person checks another's entries. '{user}' posted {amount:.2f} of {total_amount:.2f} in {len(user_rows[user])} entries, "
                    f"which is {_percent(share_limit)} or more of the value. When one person posts this much, an error is harder to notice."
                ), action=f"Check whether '{user}' can also approve vouchers or payments, and match their largest entries to the supporting documents.", key=("user", user)))

    account_totals: dict[str, Decimal] = defaultdict(Decimal)
    account_rows: dict[str, list[Any]] = defaultdict(list)
    account_names: dict[str, str] = {}
    for row in rows:
        for line in _lines(row):
            account = str(_account_id(line) or _account_name(line))
            account_totals[account] += _decimal(_value(line, "amount")).copy_abs()
            account_rows[account].append(row)
            account_names[account] = _account_name(line) or account
    account_limit = _decimal(_setting(configured, "account_concentration_share"))
    total_account_movement = sum(account_totals.values(), Decimal("0"))
    if total_account_movement and len(rows) >= minimum:
        for account, amount in sorted(account_totals.items()):
            if amount / total_account_movement >= account_limit and len(account_rows[account]) >= minimum:
                row = account_rows[account][-1]
                findings.append(_finding(entity, "FOR-ACCOUNT-CONCENTRATION", row, period_start, period_end, f"Account '{account_names[account]}' contains {(amount / total_account_movement * 100):.2f}% of posted value.", explanation=(
                    f"One ledger normally carries less than {_percent(account_limit)} of all debits and credits posted. '{account_names[account]}' carries {amount:.2f} of {total_account_movement:.2f} "
                    f"in {len(account_rows[account])} lines. This can be normal for a main bank or sales ledger, but it can also mean that entries are in the wrong ledger."
                ), action=f"Read the ledger '{account_names[account]}' for the period and confirm that its largest entries belong there.", key=("account", account), account_id=account if str(account).isdigit() else None))

    movement_threshold = configured.get("account_movement_threshold")
    if movement_threshold is not None:
        movement_threshold = _decimal(movement_threshold)
        for account, amount in sorted(account_totals.items()):
            if amount >= movement_threshold and account_rows[account]:
                findings.append(_finding(entity, "FOR-UNUSUAL-MOVEMENT", account_rows[account][-1], period_start, period_end, f"Account '{account_names[account]}' movement of {amount:.2f} exceeds the configured movement threshold.", explanation=(
                    f"Each ledger with total debits and credits of {movement_threshold:.2f} or more is reviewed, because errors in large ledgers affect the accounts most. "
                    f"'{account_names[account]}' has {amount:.2f} in this period. This check is on size only: it does not compare with last year."
                ), action=f"Compare '{account_names[account]}' with the same ledger last year, and match its largest entries to their documents.", key=("movement", account), account_id=account if str(account).isdigit() else None))

    balances: dict[str, Decimal] = defaultdict(Decimal)
    balance_rows: dict[str, Any] = {}
    for row in rows:
        for line in _lines(row):
            account = _account(line)
            account_id = str(_account_id(line) or _account_name(line))
            amount = _decimal(_value(line, "amount")).copy_abs()
            balances[account_id] += amount if str(_value(line, "side", "debit")).lower() == "debit" else -amount
            balance_rows[account_id] = (row, account, line)
    in_trial_balance = {str(key) for key in closing_balances or {}}
    for account_id, balance in sorted(balances.items()):
        if account_id in in_trial_balance:
            continue
        row, account, line = balance_rows[account_id]
        name = _account_name(line) or account_id
        normal = str(_value(account, "normal_balance", _value(line, "normal_balance", "")) or "").lower()
        found = (
            f"Its entries add up to a {'credit' if balance < 0 else 'debit'} balance of {abs(balance):.2f}. "
            "The ledger has no trial balance row, so this figure leaves out any opening balance."
        )
        if balance < 0 and normal == "debit":
            findings.append(_finding(entity, "FOR-NEGATIVE-BALANCE", row, period_start, period_end, f"Account '{name}' has a credit balance of {-balance:.2f}, but a debit balance is expected.", explanation=(
                f"A debit balance is expected on '{name}' because of its group. {found} A balance on the wrong side may come from a wrong posting or a wrong group."
            ), action=f"Check the opening balance of '{name}' first. If the ledger is still in credit, find the entries that caused it and correct the posting or the group.", account_id=_account_id(line), key=("negative", account_id, str(balance))))
        elif balance < 0 and normal not in ("credit", "any"):
            findings.append(_finding(entity, "FOR-NEGATIVE-BALANCE", row, period_start, period_end, f"Account '{name}' has a credit balance of {-balance:.2f} and its normal side is not known.", explanation=(
                f"The normal side of '{name}' is not known, so its balance could not be judged. {found} "
                "A credit balance is normal for income, a liability or capital, but not for an asset or an expense."
            ), action=f"Confirm what kind of ledger '{name}' is. If it is an asset or an expense, check its opening balance and find the entries that caused the credit.", account_id=_account_id(line), key=("negative", account_id, str(balance))))
        elif balance > 0 and normal == "credit" and not _is_input_gst(name):
            findings.append(_finding(entity, "FOR-ABNORMAL-BALANCE", row, period_start, period_end, f"Account '{name}' has a debit balance of {balance:.2f}, but a credit balance is expected.", explanation=(
                f"A credit balance is expected on '{name}' because of its group. {found} A balance on the wrong side may come from a wrong posting or a wrong group."
            ), action=f"Check the opening balance of '{name}' first. If the ledger is still in debit, find the entries that caused it and correct the posting or the group.", account_id=_account_id(line), key=("balance", account_id, str(balance))))

    return findings
