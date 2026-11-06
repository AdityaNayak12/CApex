"""What changed between two released drafts of the same engagement.

Pure function over the two pinned draft JSONs: face lines (this year's
column), profit, note totals and inputs, and check statuses.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Mapping


def _d(value: Any) -> Decimal:
    return Decimal(str(value)) if value not in (None, "") else Decimal("0")


def _lines(statements: Mapping[str, Any]) -> dict[str, tuple[str, str, Decimal]]:
    lines = {}
    for statement, tree in (("Balance sheet", statements["balance_sheet"]), ("Profit and loss", statements["profit_and_loss"])):
        for node in tree:
            for line in [*node["lines"], *(line for group in node["groups"] for line in group["lines"])]:
                lines[line["code"]] = (statement, line["label"], _d(line["current"]))
    return lines


def compare(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    old, new = _lines(before), _lines(after)
    lines = []
    for code in sorted(set(old) | set(new), key=lambda c: (c not in new, c)):
        was, now = old.get(code, (None, None, Decimal("0"))), new.get(code, (None, None, Decimal("0")))
        if was[2] != now[2]:
            lines.append({"code": code, "statement": now[0] or was[0], "label": now[1] or was[1], "before": was[2], "after": now[2], "difference": now[2] - was[2]})

    old_notes = {n["code"]: n for n in before.get("notes", ())}
    new_notes = {n["code"]: n for n in after.get("notes", ())}
    notes = []
    for code in [*new_notes, *(c for c in old_notes if c not in new_notes)]:
        was, now = old_notes.get(code), new_notes.get(code)
        changes = [
            change for change, differs in (
                ("added", was is None),
                ("removed", now is None),
                ("total", was is not None and now is not None and _d(was["total"]) != _d(now["total"])),
                ("inputs", was is not None and now is not None and (was.get("inputs") or None) != (now.get("inputs") or None)),
            ) if differs
        ]
        if changes:
            notes.append({"code": code, "title": (now or was)["title"], "changes": changes, "before": _d(was["total"]) if was else None, "after": _d(now["total"]) if now else None})

    old_checks = {c["code"]: c["status"] for c in before.get("checks", ())}
    checks = [
        {"code": c["code"], "label": c["label"], "before": old_checks.get(c["code"]), "after": c["status"]}
        for c in after.get("checks", ()) if old_checks.get(c["code"]) != c["status"]
    ]
    profit = {"before": _d(before["profit"]["profit_for_the_year"]), "after": _d(after["profit"]["profit_for_the_year"])}
    return {"lines": lines, "notes": notes, "checks": checks, "profit": profit, "same_figures": not lines and profit["before"] == profit["after"]}
