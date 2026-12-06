"""Category-to-ledger suggestions and AIS counterparty resolution (PRD §3B, §3C). Pure functions.

Ledgers are dicts or LedgerAccount objects with id, name, group_name, group_path, tax_details.

Party resolution, first rule wins:
  1. PAN on the AIS line = PAN on the ledger (tax_details.pan)        method "pan", automatic
  2. PAN on the AIS line = PAN inside the ledger's GSTIN               method "gstin", automatic
  3. a confirmed link from this or an earlier year (ais_party_links)  method of that link
  4. normalised name similarity >= 0.90                               method "name", review only
A PAN rule that finds more than one ledger is not automatic; the ledgers become candidates.
Tally ledgers carry no TAN, so a TAN-only counterparty resolves through rule 3 or 4.
"""

from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Mapping

from app.rules.account_groups import account_in_group
from app.tds.engine import _similar

CATEGORIES_FILE = Path(__file__).parent / "mappings" / "categories_v1.json"
NAME_THRESHOLD = 0.90
AUTOMATIC = {"pan", "gstin"}
# Same groups the TDS module treats as party ledgers (app/routers/tds.py).
PARTY_GROUPS = ("Sundry Creditors", "Sundry Debtors", "Capital Account", "Current Liabilities", "Loans (Liability)", "Unsecured Loans")


@lru_cache(maxsize=1)
def categories() -> dict[str, Any]:
    return json.loads(CATEGORIES_FILE.read_text(encoding="utf-8"))


def category_spec(category: str) -> dict[str, Any]:
    return categories()["categories"].get(category) or categories()["categories"]["UNMAPPED"]


def _get(ledger: Any, key: str) -> Any:
    return ledger.get(key) if isinstance(ledger, Mapping) else getattr(ledger, key, None)


def _normalise_name(name: str) -> str:
    """'Int. on FDR - SBI' -> 'int on fdr sbi', so patterns can match words, not punctuation."""
    return " ".join(re.sub(r"[^0-9a-z]+", " ", name.casefold()).split())


def suggest_ledgers(category: str, ledgers: Iterable[Any]) -> list[int]:
    """Ledger ids the category's versioned defaults point at, by group and name."""
    spec = category_spec(category)
    groups = spec.get("suggest_groups") or []
    names = [re.compile(n) for n in spec.get("names") or []]
    excluded = [re.compile(n) for n in spec.get("exclude_names") or []]
    picked = []
    for ledger in ledgers:
        name = _normalise_name(str(_get(ledger, "name") or ""))
        if groups and account_in_group(ledger, *groups) and (not names or any(n.search(name) for n in names)) and not any(n.search(name) for n in excluded):
            picked.append(_get(ledger, "id"))
    return sorted(picked)


def counterparty_key(row: Mapping[str, Any]) -> str | None:
    if row.get("source_pan"):
        return f"PAN:{row['source_pan']}"
    if row.get("source_tan"):
        return f"TAN:{row['source_tan']}"
    return None


def counterparty_id(key: str) -> str:
    """Opaque id for the API, so a PAN never travels in a URL or request body."""
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def counterparties(rows: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Active rows of party-grain categories, grouped by counterparty key."""
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.get("status") != "Active" or category_spec(row["category"])["grain"] != "party":
            continue
        key = counterparty_key(row)
        if key is None:
            continue
        item = out.setdefault(key, {"name": row.get("source_name") or "", "categories": set(), "rows": 0, "amount": Decimal("0")})
        item["categories"].add(row["category"])
        item["rows"] += 1
        item["amount"] += Decimal(str(row["modified_value"] if row.get("modified_value") not in (None, "") else row["reported_value"]))
    for item in out.values():
        item["categories"] = sorted(item["categories"])
    return out


def resolve(key: str, name: str, ledgers: list[Any], links: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """{ledger_id, method, confirmed, candidates}; confirmed False means a person must confirm."""
    kind, _, value = key.partition(":")
    if kind == "PAN":
        for method, field in (("pan", lambda l: (_get(l, "tax_details") or {}).get("pan")), ("gstin", lambda l: str((_get(l, "tax_details") or {}).get("gstin") or "")[2:12])):
            hits = sorted(_get(l, "id") for l in ledgers if field(l) == value)
            if len(hits) == 1:
                return {"ledger_id": hits[0], "method": method, "confirmed": True, "candidates": []}
            if hits:
                return {"ledger_id": None, "method": None, "confirmed": False, "candidates": [{"ledger_id": h, "score": None} for h in hits]}
    if key in links:
        link = links[key]
        return {"ledger_id": link["ledger_id"], "method": link["method"], "confirmed": True, "candidates": []}
    parties = [l for l in ledgers if account_in_group(l, *PARTY_GROUPS)]
    scored = sorted(((round(_similar(name, str(_get(l, "name") or "")), 4), _get(l, "id")) for l in parties), key=lambda s: (-s[0], s[1]))[:3]
    best = scored[0] if scored and scored[0][0] >= NAME_THRESHOLD else None
    return {
        "ledger_id": best[1] if best else None, "method": "name" if best else None, "confirmed": False,
        "candidates": [{"ledger_id": ledger_id, "score": score} for score, ledger_id in scored],
    }
