"""AIS run inputs (M4): AIS rows and books lines prepared from the confirmed mappings and party links.

Books lines come from the ledgers confirmed for each category. Their amount is in the category's
natural direction (credit categories count credits as positive) and net of GST. For party-level
categories each line is keyed by the party ledger on the same voucher; for category-level ones every
line shares one key. GST on the same voucher is shared across its category lines, for pass AIS-M003.

AIS rows are keyed the same way: by the confirmed party ledger, by "none:<id>" when someone confirmed
the party has no ledger, or left unresolved (key None) so matching reports NEEDS_REVIEW. A category
nobody has confirmed yet is unresolved too. Categories not reconciled in v1 are left out.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Iterable, Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ais import parties
from app.db.models import JournalEntry, JournalLine
from app.ingestion.datasets import resolve_active_dataset
from app.rules.account_groups import account_in_group

CATEGORY_KEY = "*"
UNCONFIRMED_CATEGORY = "mapping"
_GST_NAME = re.compile(r"\b(c|s|i|ut)?gst\b|\bcess\b")
_CENT = Decimal("0.01")


def gst_ledger_ids(ledgers: Iterable[Any]) -> set[int]:
    """Duties & Taxes ledgers that hold GST: Tally's tax type says so, or the name does."""
    out = set()
    for ledger in ledgers:
        details = parties._get(ledger, "tax_details") or {}
        name = parties._normalise_name(str(parties._get(ledger, "name") or ""))
        if account_in_group(ledger, "Duties & Taxes") and (str(details.get("tax_type") or "").upper() == "GST" or _GST_NAME.search(name)):
            out.add(parties._get(ledger, "id"))
    return out


def party_ledger_ids(ledgers: Iterable[Any]) -> set[int]:
    return {parties._get(l, "id") for l in ledgers if account_in_group(l, *parties.PARTY_GROUPS)}


def book_lines(entries: Iterable[Mapping[str, Any]], *, mappings: Mapping[str, Iterable[int]], party_ids: set[int], gst_ids: set[int]) -> list[dict[str, Any]]:
    """One books line per journal line on a mapped ledger, per category it is mapped to."""
    mapped = {category: set(ids) for category, ids in mappings.items()}
    out = []
    for entry in entries:
        lines = entry["lines"]
        party_lines = [l for l in lines if l["ledger_account_id"] in party_ids]
        # shortcut: a voucher with several party ledgers is put on the largest one; split by bill allocation if pilots need it.
        party = max(party_lines, key=lambda l: (abs(Decimal(l["amount"])), -l["ledger_account_id"]))["ledger_account_id"] if party_lines else None
        gst = sum((Decimal(l["amount"]) for l in lines if l["ledger_account_id"] in gst_ids), Decimal("0"))
        for category, ledger_ids in mapped.items():
            hits = [l for l in lines if l["ledger_account_id"] in ledger_ids]
            if not hits:
                continue
            spec = parties.category_spec(category)
            sign = Decimal(1) if spec["side"] == "debit" else Decimal(-1)
            amounts = [sign * Decimal(l["amount"]) for l in hits]
            base = sum(amounts, Decimal("0"))
            for line, amount in zip(hits, amounts):
                out.append({
                    "journal_line_id": line["id"], "category": category,
                    "key": (party if spec["grain"] == "party" else CATEGORY_KEY),
                    "posting_date": entry["posting_date"], "amount": amount,
                    "gst_amount": (sign * gst * amount / base).quantize(_CENT) if base else Decimal("0"),
                })
    return out


def party_keys(rows: list[Mapping[str, Any]], ledgers: list[Any], links: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Counterparty key -> matching key: the ledger id, "none:<id>" for a confirmed "no ledger", or None."""
    out: dict[str, Any] = {}
    for key, item in parties.counterparties(rows).items():
        resolution = parties.resolve(key, item["name"], ledgers, links)
        if not resolution["confirmed"]:
            out[key] = None
        else:
            out[key] = resolution["ledger_id"] if resolution["ledger_id"] is not None else f"none:{parties.counterparty_id(key)}"
    return out


def ais_rows(rows: list[Mapping[str, Any]], *, confirmed: set[str], keys: Mapping[str, Any]) -> list[dict[str, Any]]:
    """AIS rows in the matching engine's shape; row_id is the row's position in the stored source."""
    out = []
    for index, row in enumerate(rows):
        spec = parties.category_spec(row["category"])
        if row.get("status") != "Active" or not spec["reconcile"]:
            continue
        counterparty = parties.counterparty_key(row)
        if row["category"] not in confirmed:
            key, source_key = None, UNCONFIRMED_CATEGORY
        elif spec["grain"] == "category":
            key, source_key = CATEGORY_KEY, None
        else:
            key = keys.get(counterparty) if counterparty else None
            source_key = parties.counterparty_id(counterparty) if counterparty else f"name:{row.get('source_name') or ''}"
        out.append({
            "row_id": str(index), "category": row["category"], "key": key, "source_key": source_key, "status": "Active",
            "txn_date": date.fromisoformat(row["txn_date"][:10]) if row.get("txn_date") else None, "quarter": None,
            "reported_value": row.get("reported_value"), "modified_value": row.get("modified_value"),
        })
    return out


def party_label(key: Any, source_key: str | None, *, ledger_names: Mapping[int, str], ais_names: Mapping[str, str], grain: str) -> str:
    """Who an exception is about, in words; never a PAN."""
    if grain == "category":
        return "All ledgers mapped to the category" if source_key != UNCONFIRMED_CATEGORY else "Category mapping not confirmed"
    if isinstance(key, int):
        return ledger_names.get(key, f"Ledger {key}")
    if isinstance(key, str) and key.startswith("none:"):
        return f"{ais_names.get(key[5:], 'AIS party')} (confirmed: no ledger in the books)"
    if key is None and source_key is None:
        return "Vouchers with no party ledger"
    if source_key == UNCONFIRMED_CATEGORY:
        return "Category mapping not confirmed"
    if source_key and source_key.startswith("name:"):
        return f"{source_key[5:] or 'AIS party'} (no PAN or TAN in the AIS)"
    return f"{ais_names.get(source_key or '', 'AIS party')} (party link not confirmed)"


def load_entries(db: Session, entity_id: int, fy_start: date, fy_end: date, cutoff_days: int) -> list[dict[str, Any]]:
    """Journal entries of the active datasets for this FY and the years either side, inside the cut-off windows."""
    batch_ids: set[int] = set()
    for year_start in (fy_start.replace(year=fy_start.year - 1), fy_start, fy_start.replace(year=fy_start.year + 1)):
        resolution = resolve_active_dataset(db, entity_id, year_start)
        batch_ids |= set(resolution.get("active_batch_ids", ())) | set(resolution.get("baseline_batch_ids", ()))
    if not batch_ids:
        return []
    window = timedelta(days=cutoff_days)
    query = (
        select(JournalEntry.id, JournalEntry.posting_date, JournalLine.id, JournalLine.ledger_account_id, JournalLine.amount)
        .join(JournalLine, JournalLine.journal_entry_id == JournalEntry.id)
        .where(JournalEntry.entity_id == entity_id, JournalEntry.import_batch_id.in_(batch_ids),
               JournalEntry.posting_date >= fy_start - window, JournalEntry.posting_date <= fy_end + window)
        .order_by(JournalEntry.id, JournalLine.id)
    )
    entries: dict[int, dict[str, Any]] = {}
    for entry_id, posting_date, line_id, ledger_id, amount in db.execute(query):
        entries.setdefault(entry_id, {"id": entry_id, "posting_date": posting_date, "lines": []})["lines"].append({"id": line_id, "ledger_account_id": ledger_id, "amount": amount})
    return list(entries.values())


def ais_names(rows: list[Mapping[str, Any]]) -> dict[str, str]:
    """counterparty_id -> the name the AIS gives the reporting party."""
    return {parties.counterparty_id(key): item["name"] for key, item in parties.counterparties(rows).items()}


def group_key(key: Any, source_key: str | None) -> str:
    """Stable text id of a match group, to carry a disposition to the next run."""
    return f"src:{source_key}" if key is None and source_key else str(key)

