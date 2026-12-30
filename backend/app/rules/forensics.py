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


_MISSING_TEXT_SAMPLE = 20  # entries listed on the summary finding; the full count is in its message


def _entry_sort_key(entry: Any) -> tuple[str, str]:
    when = _date(_value(entry, "posting_date")) or date.min
    return when.isoformat(), str(_value(entry, "id", _value(entry, "source_document_id", "")))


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
    severity: str = "warning",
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
        explanation=message,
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
            for row in group[1:]:
                findings.append(_finding(entity, "FOR-DUPLICATE", row, period_start, period_end, "Journal entry duplicates another entry on normalized date, amount, account set, and narration.", action="Confirm the source document and remove or explain the duplicate.", key=("duplicate", _field_key(row)), related=(group[0],)))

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
                            findings.append(_finding(entity, "FOR-NEAR-DUPLICATE", right, period_start, period_end, "Journal entry matches another entry on three of four normalized fields and differs on exactly one field.", action="Compare source documents and obtain support for the differing field.", key=("near", left_key, right_key), related=(left,)))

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
                    and left_date and right_date and abs((right_date - left_date).days) <= 7):
                right_id = _value(right, "id")
                if right_id not in reversal_seen:
                    reversal_seen.add(right_id)
                    findings.append(_finding(entity, "FOR-REVERSAL", right, period_start, period_end, "Entry reverses an equal and opposite entry within the configured reversal window.", action="Confirm the original entry, reversal reason, and authorization.", key=("pair-reversal", _value(left, "id"), right_id), related=(left,)))

    missing_text: list[Any] = []
    round_min = _decimal(_setting(configured, "round_value_min"))
    divisor = _decimal(_setting(configured, "round_value_divisor"), Decimal("1"))
    for row in rows:
        amount = _amount(row)
        if amount >= round_min > 0 and divisor > 0 and amount % divisor == 0:
            findings.append(_finding(entity, "FOR-ROUND", row, period_start, period_end, f"Entry amount {amount:.2f} is an exact configured round value.", action="Inspect the underlying invoice, approval, and calculation for arbitrary rounding."))

        kind = str(_value(row, "document_type", "") or "").strip().lower()
        if kind in {str(value).lower() for value in _setting(configured, "manual_voucher_types")} or any(metadata.get("manual") is True for metadata in _metadata(row)):
            findings.append(_finding(entity, "FOR-MANUAL", row, period_start, period_end, "Entry is marked as a manual or adjustment voucher.", action="Inspect preparer, approval, and supporting documentation."))

        posting = _date(_value(row, "posting_date"))
        document = _date(_value(row, "document_date"))
        if posting and period_end - posting <= timedelta(days=int(_setting(configured, "period_end_days"))) and posting <= period_end:
            findings.append(_finding(entity, "FOR-PERIOD-END", row, period_start, period_end, "Entry was posted during the configured period-end window.", action="Verify cut-off, authorization, and supporting source date."))
        if posting and (posting < period_start or posting > period_end or (document and document < posting - timedelta(days=int(_setting(configured, "backdated_days"))))):
            findings.append(_finding(entity, "FOR-BACKDATED", row, period_start, period_end, "Document date and posting date indicate a backdated or post-close entry.", action="Reconcile document, posting, and period authorization dates."))
        holidays = {_date(value) for value in _setting(configured, "holidays")}
        if posting and (posting.weekday() >= 5 or posting in holidays):
            findings.append(_finding(entity, "FOR-WEEKEND", row, period_start, period_end, "Entry was posted on a weekend or configured holiday.", action="Confirm authorized out-of-hours processing and supporting evidence."))

        allowed = {str(value).lower() for value in _setting(configured, "allowed_voucher_types")}
        if kind and kind not in allowed:
            findings.append(_finding(entity, "FOR-VOUCHER-TYPE", row, period_start, period_end, f"Voucher type '{kind}' is not in the configured normal voucher types.", action="Confirm voucher classification and approval."))
        if (kind in {"reversal", "reverse", "reversal journal"} or "reversal" in str(_value(row, "narration", "") or "").lower() or "reversed" in str(_value(row, "narration", "") or "").lower()) and not any(
            finding.rule_name == "FOR-REVERSAL" and finding.journal_entry_id == _value(row, "id") for finding in findings
        ):
            findings.append(_finding(entity, "FOR-REVERSAL", row, period_start, period_end, "Entry is marked or narrated as a reversal.", action="Confirm the original entry, reason, and authorization for reversal."))

        if not _tokens(_value(row, "narration")) and not any(
            str(_value(line, "text") or _value(line, "reference") or "").strip() for line in _lines(row)
        ):
            missing_text.append(row)

        for line in _lines(row):
            name = f"{_account_name(line)} {_account_group(line)}".lower()
            if "suspense" in name:
                findings.append(_finding(entity, "FOR-SUSPENSE", row, period_start, period_end, "Entry moves an amount through a suspense account.", action="Clear suspense promptly and document the final account classification.", account_id=_account_id(line)))

    if missing_text:
        # One finding per run: a ledger without narrations would otherwise raise one finding per entry.
        count = len(missing_text)
        sample = missing_text[:_MISSING_TEXT_SAMPLE]
        message = "Entry has no narration, line text, or source reference." if count == 1 else (
            f"{count} of {len(rows)} entries have no narration, line text, or source reference "
            f"(first {len(sample)} are linked to this finding)."
        )
        summary = _finding(entity, "FOR-MISSING-TEXT", sample[0], period_start, period_end, message, action="Obtain a business purpose and source reference before concluding review.", related=sample[1:])
        summary.fingerprint = _fingerprint("FOR-MISSING-TEXT", _value(entity, "id"), (), ("summary", period_start.isoformat(), period_end.isoformat()))
        findings.append(summary)

    for row in rows:
        for line in _lines(row):
            group = _account_group(line).lower()
            if "related party" in group or "related parties" in group:
                line_amount = _decimal(_value(line, "amount")).copy_abs()
                if line_amount >= _decimal(_value(entity, "materiality_threshold")):
                    findings.append(_finding(entity, "SA-550-RELATED-PARTY", row, period_start, period_end, "Related party transaction exceeds materiality threshold.", action="Review terms for arm's length pricing and disclose under SA 550.", account_id=_account_id(line), professional_reference="SA 550 Related Parties"))

    high_threshold = configured.get("high_value_threshold")
    if high_threshold is None:
        high_threshold = _decimal(_value(entity, "materiality_threshold")) * _decimal(_setting(configured, "high_value_multiplier"))
    else:
        high_threshold = _decimal(high_threshold)
    for row in rows:
        if _amount(row) >= high_threshold > 0:
            findings.append(_finding(entity, "FOR-HIGH-VALUE", row, period_start, period_end, f"Entry amount {_amount(row):.2f} exceeds the configured high-value threshold of {high_threshold:.2f}.", action="Inspect approval, contract, invoice, and financial statement classification.", severity="error"))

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
                findings.append(_finding(entity, "FOR-USER-CONCENTRATION", user_rows[user][-1], period_start, period_end, f"User '{user}' accounts for {(amount / total_amount * 100):.2f}% of posted value.", action="Review user access, segregation of duties, and the concentrated entries.", key=("user", user)))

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
                findings.append(_finding(entity, "FOR-ACCOUNT-CONCENTRATION", row, period_start, period_end, f"Account '{account_names[account]}' contains {(amount / total_account_movement * 100):.2f}% of posted value.", action="Review the account population and unusual concentration drivers.", key=("account", account), account_id=account if str(account).isdigit() else None))

    movement_threshold = configured.get("account_movement_threshold")
    if movement_threshold is not None:
        movement_threshold = _decimal(movement_threshold)
        for account, amount in sorted(account_totals.items()):
            if amount >= movement_threshold and account_rows[account]:
                findings.append(_finding(entity, "FOR-UNUSUAL-MOVEMENT", account_rows[account][-1], period_start, period_end, f"Account '{account_names[account]}' movement of {amount:.2f} exceeds the configured movement threshold.", action="Compare movement to prior periods and investigate unusual drivers.", key=("movement", account), account_id=account if str(account).isdigit() else None))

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
        if balance < 0 and normal == "debit":
            findings.append(_finding(entity, "FOR-NEGATIVE-BALANCE", row, period_start, period_end, f"Account '{name}' has a credit balance of {-balance:.2f}, but a debit balance is expected.", action="Reconcile the credit balance and confirm whether the account classification is correct.", account_id=_account_id(line), key=("negative", account_id, str(balance))))
        elif balance < 0 and normal not in ("credit", "any"):
            findings.append(_finding(entity, "FOR-NEGATIVE-BALANCE", row, period_start, period_end, f"Account '{name}' has a credit balance of {-balance:.2f} and its normal side is not known.", action="Confirm that a credit balance is expected on this ledger; if not, reconcile it.", account_id=_account_id(line), key=("negative", account_id, str(balance))))
        elif balance > 0 and normal == "credit" and not _is_input_gst(name):
            findings.append(_finding(entity, "FOR-ABNORMAL-BALANCE", row, period_start, period_end, f"Account '{name}' has a debit balance of {balance:.2f}, but a credit balance is expected.", action="Reconcile account classification and supporting ledger entries.", account_id=_account_id(line), key=("balance", account_id, str(balance))))

    return findings
