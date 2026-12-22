"""Deterministic accounting analytics derived from canonical ledger records.

This module deliberately keeps report rows as small mapping-like objects.  They
can be consumed by Python callers (``row.closing_balance``) and serialized by
FastAPI without introducing a second accounting model.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from app.financials.ageing import fifo_parts


class AnalyticsRow(dict[str, Any]):
    """JSON-friendly report row with attribute access for service callers."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:  # pragma: no cover - normal Python attribute semantics
            raise AttributeError(name) from exc


class AnalyticsResult(AnalyticsRow):
    """Mapping result that also supports ``result.status`` in Python callers."""


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _decimal(value: Any, default: Decimal = Decimal("0")) -> Decimal:
    if value is None or value == "":
        return default
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return default


def _date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value:
        try:
            return date.fromisoformat(str(value)[:10])
        except ValueError:
            return None
    return None


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"))


def _as_rows(values: Any) -> list[Any]:
    if values is None:
        return []
    if isinstance(values, Mapping):
        return list(values.values())
    if isinstance(values, (str, bytes)):
        return []
    try:
        return list(values)
    except TypeError:
        return []


def _accounts(dataset: Any) -> tuple[dict[Any, Any], dict[str, Any]]:
    raw = _field(dataset, "accounts", ())
    rows = _as_rows(raw)
    by_id: dict[Any, Any] = {}
    by_key: dict[str, Any] = {}
    if isinstance(raw, Mapping):
        rows = []
        for key, value in raw.items():
            if isinstance(value, Mapping):
                value = {**value, "external_code": value.get("external_code", key)}
            rows.append(value)
    for account in rows:
        account_id = _field(account, "id", _field(account, "ledger_account_id"))
        code = _field(account, "external_code", _field(account, "code"))
        name = _field(account, "name", _field(account, "account_name"))
        if account_id is not None:
            by_id[account_id] = account
        for key in (code, name, account_id):
            if key is not None:
                by_key[str(key)] = account
    return by_id, by_key


def _snapshot_rows(dataset: Any) -> list[Any]:
    rows = _as_rows(_field(dataset, "snapshots", _field(dataset, "trial_balance_snapshots", ())))
    if not rows and not isinstance(dataset, Mapping):
        rows = _as_rows(dataset)
    if rows:
        return rows

    # The active dataset resolver exposes the same canonical balances as maps.
    opening = _field(dataset, "opening_balances", {}) or {}
    closing = _field(dataset, "closing_balances", {}) or {}
    movement = _field(dataset, "account_movements", {}) or {}
    turnover = _field(dataset, "account_turnover", {}) or {}  # gross debits and credits; only a trial balance carries them
    if not isinstance(opening, Mapping):
        return []
    return [
        {
            "ledger_account_id": key,
            "account_key": key,
            "opening_balance": opening.get(key),
            "total_debits": turnover[key]["debits"] if key in turnover else max(_decimal(movement.get(key)), Decimal("0")),
            "total_credits": turnover[key]["credits"] if key in turnover else max(-_decimal(movement.get(key)), Decimal("0")),
            "closing_balance": closing.get(key),
        }
        for key in sorted(opening, key=str)
    ]


def _account_for(snapshot: Any, by_id: dict[Any, Any], by_key: dict[str, Any]) -> Any:
    account_id = _field(snapshot, "ledger_account_id", _field(snapshot, "account_id"))
    account = by_id.get(account_id)
    if account is not None:
        return account
    for key in (
        _field(snapshot, "account_key"),
        _field(snapshot, "external_code"),
        _field(snapshot, "account_code"),
        account_id,
    ):
        if key is not None and str(key) in by_key:
            return by_key[str(key)]
    return None


def _numeric(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _mapping_lookup(dataset: Any, mappings: Any = None) -> Callable[[Any, Any], Any]:
    """A function choosing one mapping for an account in the current dataset scope.

    The precedence is deliberately narrow: reviewed or pending mappings from
    the engagement's current financial year win over global current-year
    mappings. A mapping must have the current financial year and either the
    current engagement or no engagement scope; yearless and foreign mappings
    never classify a current-period account.

    The mappings are indexed by ledger id and code once per build: scanning every
    mapping for every ledger took about 15 minutes per roll-forward on a 22k-ledger
    book with every ledger mapped.
    """
    raw = mappings if mappings is not None else _field(dataset, "mappings", _field(dataset, "account_mappings", ()))
    current_year = _numeric(_field(dataset, "financial_year"))
    engagement_id = _numeric(_field(dataset, "engagement_id"))
    if isinstance(raw, Mapping):
        def keyed(account: Any, account_id: Any) -> Any:
            candidate = raw.get(account_id) or raw.get(str(account_id))
            return _choose_mapping(account, account_id, [] if candidate is None else [candidate], current_year, engagement_id)
        return keyed
    # Index only the mappings the scan could accept; _choose_mapping re-checks each candidate.
    by_id: dict[Any, list[tuple[int, Any]]] = defaultdict(list)
    by_code: dict[str, list[tuple[int, Any]]] = defaultdict(list)
    if current_year is not None:
        for position, item in enumerate(_as_rows(raw)):
            if _numeric(_field(item, "financial_year")) != current_year or _numeric(_field(item, "engagement_id")) not in {None, engagement_id}:
                continue
            by_id[_field(item, "ledger_account_id", _field(item, "account_id"))].append((position, item))
            by_code[str(_field(item, "account_code", _field(item, "external_code")))].append((position, item))

    def indexed(account: Any, account_id: Any) -> Any:
        account_code = _field(account, "external_code")
        candidates = dict(by_id.get(account_id, ()))
        if account_code:
            candidates.update(by_code.get(str(account_code), ()))
        # Original order matters: the scan keeps the first of equally ranked mappings.
        return _choose_mapping(account, account_id, [candidates[position] for position in sorted(candidates)], current_year, engagement_id)
    return indexed


def _choose_mapping(account: Any, account_id: Any, items: list[Any], current_year: int | None, engagement_id: int | None) -> Any:
    candidates: list[Any] = []
    if current_year is None:
        return None
    account_code = _field(account, "external_code")
    for item in items:
        item_account_id = _field(item, "ledger_account_id", _field(item, "account_id"))
        item_code = _field(item, "account_code", _field(item, "external_code"))
        if item_account_id != account_id and not (account_code and str(item_code) == str(account_code)):
            continue
        item_year = _numeric(_field(item, "financial_year"))
        item_engagement_id = _numeric(_field(item, "engagement_id"))
        if item_year != current_year or item_engagement_id not in {None, engagement_id}:
            continue
        candidates.append(item)
    if not candidates:
        return None

    def scope(item: Any) -> tuple[int, int, int]:
        item_engagement_id = _numeric(_field(item, "engagement_id"))
        item_year = _numeric(_field(item, "financial_year"))
        # Exact engagement/current-year wins over global/current-year.
        if engagement_id is not None and item_engagement_id == engagement_id and item_year == current_year:
            rank = 3
        elif item_engagement_id is None and item_year == current_year:
            rank = 2
        else:
            rank = 0
        item_id = _field(item, "id", 0)
        try:
            item_id = int(item_id or 0)
        except (TypeError, ValueError):
            item_id = 0
        return rank, item_id, 0

    candidates.sort(key=scope, reverse=True)
    return candidates[0]


def _mapping_is_reviewed(mapping: Any) -> bool:
    return str(_field(mapping, "review_state", "")).strip().upper() in {"APPROVED", "REVIEWED"}


def _reviewed_mapping(mapping: Any) -> Any:
    if mapping is None or not _mapping_is_reviewed(mapping):
        return None
    return mapping


def _classification(account: Any, mapping: Any = None) -> tuple[str | None, str | None, str | None]:
    # Legacy account groups are descriptive source metadata only.  They must
    # not bypass the explicit AccountMapping review gate.
    mapping = _reviewed_mapping(mapping)
    if mapping is not None:
        statement = _field(mapping, "statement_section", _field(mapping, "statement"))
        line_item = _field(mapping, "line_item", _field(mapping, "schedule_line", _field(mapping, "schedule_line_item")))
        schedule = _field(mapping, "schedule", "Schedule III")
        if statement:
            statement_text = str(statement).lower().replace("&", "and")
            statement = "profit_loss" if statement_text in {"profit_loss", "profit_and_loss", "profit and loss", "p&l", "pnl"} else "balance_sheet"
        return str(statement) if statement else None, str(line_item) if line_item else None, str(schedule) if schedule else None
    return None, None, None


def _source_ref(snapshot: Any, dataset: Any) -> dict[str, Any]:
    reference: dict[str, Any] = {"kind": "trial_balance_snapshot"}
    for name in ("id", "import_batch_id", "ledger_account_id"):
        value = _field(snapshot, name)
        if value is not None:
            reference[name] = value
    fingerprint = _field(dataset, "dataset_fingerprint")
    if fingerprint:
        reference["dataset_fingerprint"] = fingerprint
    return reference


def build_account_rollforward(dataset: Any, *, mappings: Any = None) -> list[AnalyticsRow]:
    """Build account-level opening + movement = closing rows from snapshots."""
    by_id, by_key = _accounts(dataset)
    mapping_for = _mapping_lookup(dataset, mappings)
    rows: list[AnalyticsRow] = []
    for snapshot in _snapshot_rows(dataset):
        account_id = _field(snapshot, "ledger_account_id", _field(snapshot, "account_id"))
        account = _account_for(snapshot, by_id, by_key)
        mapping = mapping_for(account, account_id)
        opening = _decimal(_field(snapshot, "opening_balance"))
        debits = _decimal(_field(snapshot, "total_debits", _field(snapshot, "debits")))
        credits = _decimal(_field(snapshot, "total_credits", _field(snapshot, "credits")))
        movement = debits - credits
        source_closing = _field(snapshot, "closing_balance")
        closing = opening + movement if source_closing is None else _decimal(source_closing)
        statement, line_item, schedule = _classification(account, mapping)
        row = AnalyticsRow(
            account_id=account_id,
            account_code=_field(account, "external_code", _field(snapshot, "account_key", account_id)),
            account_name=_field(account, "name", _field(snapshot, "account_name", str(account_id))),
            group_name=_field(account, "group_name"),
            statement_section=statement,
            line_item=line_item,
            schedule=schedule,
            opening_balance=_money(opening),
            total_debits=_money(debits),
            total_credits=_money(credits),
            period_movement=_money(movement),
            closing_balance=_money(closing),
            identity_variance=_money(closing - opening - movement),
            source_refs=[_source_ref(snapshot, dataset)],
            mapping_review_state=_field(mapping, "review_state", "unmapped") if mapping is not None else "unmapped",
        )
        rows.append(row)
    return sorted(rows, key=lambda row: (str(row.account_code), str(row.account_name)))


def build_lead_schedule(dataset: Any, statement: str = "balance_sheet", *, mappings: Any = None, rollforward: list[AnalyticsRow] | None = None) -> list[AnalyticsRow]:
    """Aggregate canonical roll-forward rows by reviewed Schedule III line; pass `rollforward` when it is already built."""
    target = str(statement).lower().replace("&", "and")
    target = "profit_loss" if target in {"profit_loss", "profit_and_loss", "profit and loss", "p&l", "pnl"} else "balance_sheet"
    grouped: dict[str, AnalyticsRow] = {}
    for row in rollforward if rollforward is not None else build_account_rollforward(dataset, mappings=mappings):
        if row.statement_section != target or not row.line_item:
            continue
        key = str(row.line_item)
        aggregate = grouped.get(key)
        if aggregate is None:
            grouped[key] = AnalyticsRow(
                line_item=key,
                statement_section=target,
                schedule=row.schedule or "Schedule III",
                account_ids=[row.account_id],
                opening_balance=row.opening_balance,
                total_debits=row.total_debits,
                total_credits=row.total_credits,
                period_movement=row.period_movement,
                closing_balance=row.closing_balance,
                source_refs=list(row.source_refs),
            )
            continue
        aggregate["account_ids"].append(row.account_id)
        for field in ("opening_balance", "total_debits", "total_credits", "period_movement", "closing_balance"):
            aggregate[field] = _money(aggregate[field] + row[field])
        aggregate["source_refs"].extend(row.source_refs)
    return [grouped[key] for key in sorted(grouped)]


AGE_BUCKETS = ("0-30", "31-60", "61-90", "91-150", "151-365", "366+")


def _age_bucket(days: int) -> str:
    if days <= 30:
        return "0-30"
    if days <= 60:
        return "31-60"
    if days <= 90:
        return "61-90"
    if days <= 150:
        return "91-150"
    if days <= 365:
        return "151-365"
    return "366+"


def _canonical_journal_ageing_rows(source: Mapping[str, Any], kind: str) -> list[dict[str, Any]]:
    """Flatten active canonical JournalEntry/JournalLine payloads for ageing."""
    if "active_batch_ids" in source and not _as_rows(_field(source, "active_batch_ids")):
        return []
    entries = _as_rows(_field(source, "journal_entries", ()))
    rows: list[dict[str, Any]] = []
    for entry in entries:
        for line in _as_rows(_field(entry, "lines", ())):
            party = _field(line, "customer" if kind == "receivables" else "supplier")
            if not party:
                continue
            dimensions = _field(line, "dimensions", {}) or {}
            metadata = _field(line, "source_metadata", {}) or {}
            due_date = _field(line, "due_date")
            for values in (dimensions, metadata):
                if due_date is None and isinstance(values, Mapping):
                    due_date = values.get("due_date") or values.get("invoice_due_date") or values.get("payment_due_date")
            rows.append({
                **(line if isinstance(line, Mapping) else {}),
                "account": _field(line, "account_name", _field(line, "account", party)),
                "amount": _field(line, "amount"),
                "due_date": due_date,
                "source_ref": _field(line, "source_ref", _field(line, "id", _field(entry, "id"))),
            })
    return rows


def _ageing_rows(source: Any, kind: str = "receivables") -> list[Any]:
    if isinstance(source, Mapping):
        explicit = _field(source, f"{kind}_ageing_rows")
        if explicit is not None:
            source = explicit
        elif _field(source, "journal_entries") is not None:
            source = _canonical_journal_ageing_rows(source, kind)
        else:
            source = _field(source, "ageing_rows", _field(source, "journal_lines", source))
    rows = _as_rows(source)
    result: list[Any] = []
    for row in rows:
        dimensions = _field(row, "dimensions", {}) or {}
        due_date = _field(row, "due_date", dimensions.get("due_date") if isinstance(dimensions, Mapping) else None)
        if due_date is None and isinstance(dimensions, Mapping):
            due_date = dimensions.get("invoice_due_date") or dimensions.get("payment_due_date")
        amount = _field(row, "amount", _field(row, "balance"))
        side = str(_field(row, "side", "")).lower()
        value = _decimal(amount)
        if side == "credit":
            value = -abs(value)
        elif side == "debit":
            value = abs(value)
        result.append({
            "account": _field(row, "account", _field(row, "account_name", _field(row, "customer", ""))),
            "amount": value,
            "due_date": _date(due_date),
            "source_ref": _field(row, "source_ref", _field(row, "id")),
        })
    return result


_TRADE_LINE = {"receivables": "trade receivables", "payables": "trade payables"}


def _voucher_date_ageing(source: Any, kind: str, as_of: date, rollforward: Iterable[Any]) -> AnalyticsResult | None:
    """Age the balances of ledgers reviewed as trade receivables or payables from their voucher dates.

    Tally lines carry no party or due date, so each ledger's closing balance is made up of its newest
    invoice-side postings (see app.financials.ageing). Returns None when this basis cannot apply.
    """
    if not isinstance(source, Mapping):
        return None
    if "active_batch_ids" in source and not _as_rows(_field(source, "active_batch_ids")):
        return None
    entries = _as_rows(_field(source, "journal_entries", ()))
    start = _date(_field(source, "period_start"))
    parties = {row.account_id: row for row in rollforward if str(row.line_item or "").strip().lower() == _TRADE_LINE[kind]}
    if not entries or start is None or not parties:
        return None
    side = "debit" if kind == "receivables" else "credit"
    postings: dict[Any, list[tuple[date, Decimal]]] = defaultdict(list)
    for entry in entries:
        when = _date(_field(entry, "posting_date"))
        if when is None:
            continue
        for line in _as_rows(_field(entry, "lines", ())):
            account_id = _field(line, "ledger_account_id")
            if account_id in parties and str(_field(line, "side", "")).lower() == side:
                postings[account_id].append((when, abs(_decimal(_field(line, "amount")))))
    bucket_totals = {bucket: Decimal("0") for bucket in AGE_BUCKETS}
    output_rows: list[dict[str, Any]] = []
    opposite_side = Decimal("0")
    for account_id, row in parties.items():
        closing = _decimal(row.closing_balance)
        balance = closing if kind == "receivables" else -closing
        if balance <= 0:
            opposite_side += -balance
            continue
        for when, amount, from_opening in fifo_parts(balance, postings[account_id], start - timedelta(days=1)):
            age_days = max(0, (as_of - when).days)
            bucket = _age_bucket(age_days)
            bucket_totals[bucket] += amount
            output_rows.append({
                "account": row.account_name, "amount": _money(amount), "due_date": None, "voucher_date": when,
                "age_days": age_days, "bucket": bucket, "from_opening": from_opening,
                "source_ref": (row.source_refs or [None])[0],
            })
    return AnalyticsResult({
        "status": "ready",
        "kind": kind,
        "as_of": as_of,
        "basis": "voucher_date_fifo",
        "basis_note": "Aged from voucher dates, newest postings first, because the source has no due dates. Balances brought forward are aged from the opening date.",
        "missing_inputs": [],
        "unsupported": [],
        "buckets": {key: _money(value) for key, value in bucket_totals.items()},
        "rows": output_rows,
        "opposite_side_balances": _money(opposite_side),
        "total": _money(sum(bucket_totals.values(), Decimal("0"))),
    })


def build_ageing(
    source: Any,
    *,
    as_of: date | datetime | str | None = None,
    kind: str = "receivables",
    rollforward: Iterable[Any] | None = None,
) -> dict[str, Any]:
    """Build ageing from explicit due dates; with a reviewed `rollforward`, fall back to voucher dates."""
    rows = _ageing_rows(source, kind)
    as_of_date = _date(as_of) or date.today()
    if not rows and rollforward is not None:
        fallback = _voucher_date_ageing(source, kind, as_of_date, rollforward)
        if fallback is not None:
            return fallback
    missing = ["due_date"] if rows and any(row["due_date"] is None for row in rows) else []
    if not rows:
        missing = ["ageing_rows", "due_date"]
        if isinstance(source, Mapping) and "active_batch_ids" in source and not _as_rows(_field(source, "active_batch_ids")):
            missing.insert(0, "active_source_batches")
    if missing:
        return AnalyticsResult({
            "status": "unsupported",
            "kind": kind,
            "missing_inputs": missing,
            "unsupported": ["Source does not contain canonical due-date dimensions."],
            "buckets": {bucket: Decimal("0") for bucket in AGE_BUCKETS},
            "rows": [],
            "total": Decimal("0"),
        })
    bucket_totals = {bucket: Decimal("0") for bucket in AGE_BUCKETS}
    output_rows: list[dict[str, Any]] = []
    for row in rows:
        age_days = max(0, (as_of_date - row["due_date"]).days)
        bucket = _age_bucket(age_days)
        amount = abs(row["amount"])
        bucket_totals[bucket] += amount
        output_rows.append({**row, "age_days": age_days, "bucket": bucket, "amount": _money(amount)})
    return AnalyticsResult({
        "status": "ready",
        "kind": kind,
        "as_of": as_of_date,
        "missing_inputs": [],
        "unsupported": [],
        "buckets": {key: _money(value) for key, value in bucket_totals.items()},
        "rows": output_rows,
        "total": _money(sum(bucket_totals.values(), Decimal("0"))),
    })


def _unsupported(name: str, required: Iterable[str]) -> dict[str, Any]:
    return AnalyticsResult({
        "status": "unsupported",
        "report": name,
        "missing_inputs": list(required),
        "unsupported": [f"{name} requires source-backed {', '.join(required)}."],
        "rows": [],
    })


def _special_schedule(dataset: Any, name: str, keys: tuple[str, ...]) -> dict[str, Any]:
    rows = _field(dataset, name, None)
    if rows is None:
        rows = _field(dataset, f"{name}_rows", None)
    if rows is None:
        return _unsupported(name, keys)
    return AnalyticsResult({"status": "ready", "report": name, "missing_inputs": [], "unsupported": [], "rows": _as_rows(rows)})


def _prior_comparison(dataset: Any, current: list[AnalyticsRow], mappings: Any = None) -> dict[str, Any]:
    prior = _field(dataset, "prior_snapshots", None)
    if prior is None:
        return _unsupported("prior_period_comparison", ("prior_snapshots",))
    prior_dataset = {"accounts": _field(dataset, "accounts", ()), "snapshots": prior, "mappings": mappings}
    previous = {row.account_id: row for row in build_account_rollforward(prior_dataset, mappings=mappings)}
    rows: list[AnalyticsRow] = []
    continuity_exceptions: list[dict[str, Any]] = []
    fingerprint = _field(dataset, "dataset_fingerprint")
    for row in current:
        old = previous.get(row.account_id)
        if old is None:
            continue
        if row.opening_balance != old.closing_balance:
            continuity_exceptions.append({
                "rule_name": "opening_balance_continuity",
                "rule_id": "ANALYTICS-CONTINUITY",
                "severity": "error",
                "account_id": row.account_id,
                "ledger_account_id": row.account_id,
                "message": f"Account {row.account_name} opening balance ({row.opening_balance}) does not match prior period closing balance ({old.closing_balance}).",
                "source_reference": {"dataset_fingerprint": fingerprint, "source_refs": row.source_refs},
                "explanation": "Prior period closing balance does not roll forward to current period opening balance.",
                "suggested_action": "Post a prior period adjustment or fix the trial balance import.",
            })
        variance = _money(row.closing_balance - old.closing_balance)
        percentage = None if old.closing_balance == 0 else _money(variance / abs(old.closing_balance) * 100)
        rows.append(AnalyticsRow(
            account_id=row.account_id,
            account_name=row.account_name,
            current_opening=row.opening_balance,
            current_closing=row.closing_balance,
            prior_closing=old.closing_balance,
            variance=variance,
            variance_percentage=percentage,
            source_refs=row.source_refs + old.source_refs,
        ))
    return AnalyticsResult({
        "status": "ready",
        "report": "prior_period_comparison",
        "missing_inputs": [],
        "unsupported": [],
        "rows": rows,
        "continuity_exceptions": continuity_exceptions
    })


def _trends(dataset: Any, period: str) -> dict[str, Any]:
    entries = _as_rows(_field(dataset, "journal_entries", ()))
    if not entries:
        return _unsupported(f"{period}_trends", ("journal_entries", "posting_date"))
    totals: defaultdict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    missing_date = False
    for entry in entries:
        posting_date = _date(_field(entry, "posting_date"))
        if posting_date is None:
            missing_date = True
            continue
        key = posting_date.strftime("%Y-%m") if period == "monthly" else f"{posting_date.year}-Q{((posting_date.month - 1) // 3) + 1}"
        lines = _as_rows(_field(entry, "lines", ()))
        signed = Decimal("0")
        for line in lines:
            amount = _decimal(_field(line, "amount"))
            side = str(_field(line, "side", "")).lower()
            signed += -abs(amount) if side == "credit" else abs(amount)
        totals[key] += signed
    if missing_date:
        return _unsupported(f"{period}_trends", ("posting_date",))
    return AnalyticsResult({"status": "ready", "report": f"{period}_trends", "missing_inputs": [], "unsupported": [], "rows": [AnalyticsRow(period=k, net_movement=_money(totals[k])) for k in sorted(totals)]})


def _variance_findings(dataset: Any, comparison: dict[str, Any], threshold: Decimal) -> list[dict[str, Any]]:
    fingerprint = _field(dataset, "dataset_fingerprint")
    findings: list[dict[str, Any]] = []
    for row in comparison.get("rows", []):
        if abs(_decimal(row.get("variance"))) <= threshold:
            continue
        findings.append({
            "rule_name": "analytics_variance",
            "rule_id": "ANALYTICS-VARIANCE",
            "severity": "warning",
            "message": f"{row['account_name']} variance exceeds the configured threshold.",
            "ledger_account_id": row["account_id"],
            "account_refs": [row["account_id"]],
            "source_reference": {
                "report": "prior_period_comparison",
                "dataset_fingerprint": fingerprint,
                "source_refs": row.get("source_refs", []),
            },
            "explanation": f"Variance {row['variance']} exceeds threshold {threshold}.",
            "suggested_action": "Obtain reviewer support for the movement.",
        })
    return findings


def build_schedule_iii(
    dataset: Any,
    *,
    entity_id: int | None = None,
    mappings: Any = None,
    variance_threshold: Decimal | int | str | None = None,
) -> dict[str, Any]:
    """Return Schedule III and related analytics from one resolved dataset."""
    actual_entity = _field(dataset, "entity_id")
    if entity_id is not None and actual_entity is not None and int(actual_entity) != int(entity_id):
        raise ValueError("Analytics dataset does not belong to the requested entity")
    rollforward = build_account_rollforward(dataset, mappings=mappings)
    mapping_exceptions: list[dict[str, Any]] = []
    for row in rollforward:
        if row.line_item:
            continue
        mapping_exceptions.append({
            "rule_name": "analytics_mapping",
            "rule_id": "ANALYTICS-MAPPING",
            "severity": "warning",
            "account_id": row.account_id,
            "ledger_account_id": row.account_id,
            "message": f"Account {row.account_name} has no reviewed Schedule III mapping.",
            "source_reference": {"dataset_fingerprint": _field(dataset, "dataset_fingerprint"), "source_refs": row.source_refs},
        })

    comparison = _prior_comparison(dataset, rollforward, mappings=mappings)
    threshold = _decimal(variance_threshold if variance_threshold is not None else _field(dataset, "variance_threshold"))
    fixed_assets = _special_schedule(dataset, "fixed_assets", ("asset_class", "gross_cost", "accumulated_depreciation"))
    bank_reconciliation = _special_schedule(dataset, "bank_reconciliation", ("bank_statement", "book_balance"))
    related_party = _special_schedule(dataset, "related_party", ("related_party_dimension",))
    loans_advances = _special_schedule(dataset, "loans_advances", ("counterparty", "due_date"))
    contingent_liabilities = _special_schedule(dataset, "contingent_liabilities", ("contingency_register",))
    receivables_ageing = build_ageing(dataset, kind="receivables", as_of=_field(dataset, "period_end"), rollforward=rollforward)
    payables_ageing = build_ageing(dataset, kind="payables", as_of=_field(dataset, "period_end"), rollforward=rollforward)
    monthly_trends = _trends(dataset, "monthly")
    quarterly_trends = _trends(dataset, "quarterly")
    unsupported = list(comparison.get("unsupported", []))
    missing_inputs = (["account_mappings"] if mapping_exceptions else []) + comparison.get("missing_inputs", [])
    for child in (monthly_trends, quarterly_trends, receivables_ageing, payables_ageing, fixed_assets, bank_reconciliation, related_party, loans_advances, contingent_liabilities):
        unsupported.extend(child.get("unsupported", []))
        missing_inputs.extend(child.get("missing_inputs", []))
    balance_sheet = build_lead_schedule(dataset, statement="balance_sheet", rollforward=rollforward)
    profit_and_loss = build_lead_schedule(dataset, statement="profit_loss", rollforward=rollforward)
    report = AnalyticsResult({
        "status": "partial" if mapping_exceptions or comparison["status"] != "ready" or unsupported else "ready",
        "entity_id": actual_entity if actual_entity is not None else entity_id,
        "financial_year": _field(dataset, "financial_year"),
        "readiness": _field(dataset, "readiness"),
        "dataset_fingerprint": _field(dataset, "dataset_fingerprint"),
        "source_batch_ids": _field(dataset, "source_batch_ids", []),
        "missing_inputs": sorted(set(missing_inputs)),
        "unsupported": unsupported,
        "mapping_exceptions": mapping_exceptions,
        "rollforward": rollforward,
        "balance_sheet": balance_sheet,
        "profit_and_loss": profit_and_loss,
        "lead_schedules": {
            "balance_sheet": balance_sheet,
            "profit_and_loss": profit_and_loss,
        },
        "prior_period_comparison": comparison,
        "monthly_trends": monthly_trends,
        "quarterly_trends": quarterly_trends,
        "receivables_ageing": receivables_ageing,
        "payables_ageing": payables_ageing,
        "fixed_assets": fixed_assets,
        "bank_reconciliation": bank_reconciliation,
        "related_party": related_party,
        "loans_advances": loans_advances,
        "contingent_liabilities": contingent_liabilities,
    })
    report["variance_findings"] = _variance_findings(dataset, comparison, threshold)
    report["variance_commentary"] = [finding["explanation"] for finding in report["variance_findings"]]
    report["continuity_findings"] = comparison.get("continuity_exceptions", [])
    return report


def mapping_exception_rows(dataset: Any, *, mappings: Any = None) -> list[dict[str, Any]]:
    """Return mapping exceptions without mutating the canonical dataset."""
    return build_schedule_iii(dataset, mappings=mappings)["mapping_exceptions"]


__all__ = [
    "AnalyticsRow",
    "AnalyticsResult",
    "build_account_rollforward",
    "build_lead_schedule",
    "build_ageing",
    "build_schedule_iii",
    "mapping_exception_rows",
]
