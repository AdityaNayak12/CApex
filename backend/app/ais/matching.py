"""AIS-to-books matching passes (PRD §3D). Pure functions: no database, no clock.

The unit is (party or ledger key) x category x FY. Passes run in order and a group stops at the
first one it passes:

  AIS-M001  exact amount                                   matched
  AIS-M002  within the rounding tolerance                  matched + ROUNDING
  AIS-M003  AIS gross = books net + GST on the same vouchers matched + GST_COMPONENT
  AIS-M004  explained by entries in the cut-off windows     review + TIMING
  AIS-M009  anything else                                  exception

Inputs are already resolved (category mapping and party resolution happen before this):

  ais_rows:   {row_id, category, key, source_key, txn_date, quarter, reported_value, modified_value, status}
              key is the confirmed party/ledger key, or None when unresolved. category "UNMAPPED"
              marks an information code with no category.
  book_lines: {journal_line_id, category, key, posting_date, amount, gst_amount}
              amount is net of GST, positive in the category's natural direction. Lines up to
              cutoff_days either side of the FY may be passed; only in-FY lines count in totals.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from itertools import combinations
from pathlib import Path
from typing import Any, Iterable, Mapping

from app.ais import classify

CONFIG_FILE = Path(__file__).parent / "config" / "ais_config_v1.json"
_CENT = Decimal("0.01")


def load_config(overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Versioned defaults with engagement overrides applied."""
    config = json.loads(CONFIG_FILE.read_text())
    config.update(overrides or {})
    return {"version": config["version"], "rounding_tolerance": _money(config["rounding_tolerance"]), "cutoff_days": int(config["cutoff_days"])}


def _money(value: Any) -> Decimal:
    return Decimal(str(value if value not in (None, "") else "0")).quantize(_CENT)


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def config_hash(config: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical(config).encode()).hexdigest()


def _quarter(on: date, fy_start: date) -> str:
    return f"Q{(on.month - fy_start.month) % 12 // 3 + 1}"


def _ais_value(row: Mapping[str, Any]) -> Decimal:
    """The modified value where feedback changed it, else the reported value."""
    return _money(row["modified_value"] if row.get("modified_value") not in (None, "") else row.get("reported_value"))


def _timing_adjustment(delta: Decimal, lines: list[Mapping[str, Any]], fy_start: date, fy_end: date, days: int, tolerance: Decimal) -> Decimal | None:
    """The cut-off adjustment that explains delta (AIS minus books), or None.

    Four windows, each a signed adjustment to the books total:
      after FY end    booked next year, reported by AIS this year     +
      before FY end   booked this year, reported by AIS next year     -
      before FY start booked last year, reported by AIS this year     +
      after FY start  booked this year, reported by AIS last year     -
    Any combination of windows may explain the difference.
    """
    window = timedelta(days=days)
    sums = [
        sum((_money(l["amount"]) for l in lines if fy_end < l["posting_date"] <= fy_end + window), Decimal("0")),
        -sum((_money(l["amount"]) for l in lines if fy_end - window < l["posting_date"] <= fy_end), Decimal("0")),
        sum((_money(l["amount"]) for l in lines if fy_start - window <= l["posting_date"] < fy_start), Decimal("0")),
        -sum((_money(l["amount"]) for l in lines if fy_start <= l["posting_date"] < fy_start + window), Decimal("0")),
    ]
    for size in range(1, len(sums) + 1):
        for picked in combinations(sums, size):
            adjustment = sum(picked, Decimal("0"))
            if adjustment != 0 and abs(delta - adjustment) <= tolerance:
                return adjustment
    return None


def _group(category: str, key: Any, rows: list[Mapping[str, Any]], lines: list[Mapping[str, Any]], fy_start: date, fy_end: date, config: Mapping[str, Any]) -> dict[str, Any]:
    in_fy = [l for l in lines if fy_start <= l["posting_date"] <= fy_end]
    ais_total = sum((_ais_value(r) for r in rows), Decimal("0"))
    books_total = sum((_money(l["amount"]) for l in in_fy), Decimal("0"))
    books_gst = sum((_money(l.get("gst_amount")) for l in in_fy), Decimal("0"))
    delta = ais_total - books_total
    tolerance = config["rounding_tolerance"]
    timing = None
    if delta == 0:
        rule, status, code = "AIS-M001", "matched", None
    elif abs(delta) <= tolerance:
        rule, status, code = "AIS-M002", "matched", "ROUNDING"
    elif books_gst and abs(ais_total - books_total - books_gst) <= tolerance:
        rule, status, code = "AIS-M003", "matched", "GST_COMPONENT"
    elif (timing := _timing_adjustment(delta, lines, fy_start, fy_end, config["cutoff_days"], tolerance)) is not None:
        rule, status, code = "AIS-M004", "review", "TIMING"
    else:
        rule, status, code = "AIS-M009", "exception", classify.unexplained_code(ais_total, books_total)
    quarters: dict[str, dict[str, Decimal]] = {}
    if any(r.get("txn_date") or r.get("quarter") for r in rows):
        for r in rows:
            q = r.get("quarter") or (_quarter(r["txn_date"], fy_start) if r.get("txn_date") else "undated")
            quarters.setdefault(q, {"ais": Decimal("0"), "books": Decimal("0")})["ais"] += _ais_value(r)
        for l in in_fy:
            quarters.setdefault(_quarter(l["posting_date"], fy_start), {"ais": Decimal("0"), "books": Decimal("0")})["books"] += _money(l["amount"])
    return {
        "rule_id": rule, "status": status, "code": code, "category": category, "key": key,
        "ais_total": ais_total, "ais_reported_total": sum((_money(r.get("reported_value")) for r in rows), Decimal("0")),
        "books_total": books_total, "books_gst": books_gst, "delta": delta, "timing_adjustment": timing,
        "quarters": {q: quarters[q] for q in sorted(quarters)},
        "ais_row_ids": sorted(str(r["row_id"]) for r in rows),
        "journal_line_ids": sorted(l["journal_line_id"] for l in in_fy),
    }


def _exception(group: Mapping[str, Any]) -> dict[str, Any]:
    code = group["code"]
    amount = abs(group["delta"]) if code in {"AMOUNT_DIFF", "ROUNDING", "TIMING"} else group["ais_total"] if code in {"NOT_IN_BOOKS", "NEEDS_REVIEW"} else group["books_gst"] if code == "GST_COMPONENT" else group["books_total"]
    who = group["key"] if group["key"] is not None else f"unresolved {group['source_key'] or 'source'}"
    explanation = (f"{group['category']} / {who}: AIS {group['ais_total']} vs books {group['books_total']} "
                   f"(difference {group['delta']}). {classify.VARIANCE_CODES[code][1]}")
    return {
        "code": code, "owner": classify.owner(code), "state": classify.initial_state(code), "amount": amount,
        "rule_id": group["rule_id"], "category": group["category"], "key": group["key"], "explanation": explanation,
        "ais_row_ids": group["ais_row_ids"], "journal_line_ids": group["journal_line_ids"],
    }


def reconcile(ais_rows: Iterable[Mapping[str, Any]], book_lines: Iterable[Mapping[str, Any]], *, fy_start: date, fy_end: date, config: Mapping[str, Any]) -> dict[str, Any]:
    """Match every AIS row and every in-FY book line exactly once; same input and config give the same fingerprint."""
    resolved: dict[tuple[str, Any], list[Mapping[str, Any]]] = defaultdict(list)
    unresolved: dict[tuple[str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for row in ais_rows:
        if row.get("status", "Active") != "Active":
            continue  # the AIS itself marks superseded lines Inactive; they never count
        if row["category"] == "UNMAPPED" or row.get("key") is None:
            unresolved[(row["category"], str(row.get("source_key") or ""))].append(row)
        else:
            resolved[(row["category"], row["key"])].append(row)
    lines_by_group: dict[tuple[str, Any], list[Mapping[str, Any]]] = defaultdict(list)
    for line in book_lines:
        lines_by_group[(line["category"], line["key"])].append(line)

    groups = []
    for category, key in sorted(set(resolved) | set(lines_by_group), key=lambda k: (k[0], str(k[1]))):
        group = _group(category, key, resolved.get((category, key), []), lines_by_group.get((category, key), []), fy_start, fy_end, config)
        if group["ais_total"] == 0 and group["books_total"] == 0 and not group["ais_row_ids"]:
            continue  # only out-of-year lines; nothing to reconcile
        group["source_key"] = None
        groups.append(group)
    for category, source_key in sorted(unresolved):
        rows = unresolved[(category, source_key)]
        total = sum((_ais_value(r) for r in rows), Decimal("0"))
        groups.append({
            "rule_id": "AIS-M009", "status": "exception", "code": "NEEDS_REVIEW", "category": category, "key": None, "source_key": source_key or None,
            "ais_total": total, "ais_reported_total": sum((_money(r.get("reported_value")) for r in rows), Decimal("0")),
            "books_total": Decimal("0"), "books_gst": Decimal("0"), "delta": total, "timing_adjustment": None, "quarters": {},
            "ais_row_ids": sorted(str(r["row_id"]) for r in rows), "journal_line_ids": [],
        })

    exceptions = [_exception(g) for g in groups if g["code"] is not None]
    summary: dict[str, dict[str, Any]] = {}
    for g in groups:
        s = summary.setdefault(g["category"], {"groups": 0, "ais_total": Decimal("0"), "books_total": Decimal("0"), "matched_ais_value": Decimal("0"), "exceptions": 0})
        s["groups"] += 1
        s["ais_total"] += g["ais_total"]
        s["books_total"] += g["books_total"]
        if g["status"] == "matched":
            s["matched_ais_value"] += g["ais_total"]
        if g["code"] is not None and classify.initial_state(g["code"]) == "open":
            s["exceptions"] += 1
    result = {
        "rule_version": classify.RULE_VERSION, "config_hash": config_hash(config), "fy": [fy_start, fy_end],
        "matches": groups, "exceptions": exceptions, "summary": {k: summary[k] for k in sorted(summary)},
    }
    result["fingerprint"] = hashlib.sha256(_canonical(result).encode()).hexdigest()
    return result
