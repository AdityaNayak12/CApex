"""Schedule III ratios (Division I, Part I, para 6(xiv)) for both years, with change.

A pack defines each ratio's numerator and denominator as lists of terms over
the face of the statements and the `ratio_inputs` form. Terms:

- {"lines": [codes]}: sum of those face lines;
- {"section": code}: a section or group total (current assets, shareholders' funds);
- {"profit": key}: a figure from the profit summary;
- {"input": name}: a form input; the previous year reads `<name>_prior`.

A term may carry "negate": true, or "scale_input": <percent field> to take
only that share (credit sales out of revenue). With "average": true the
denominator averages opening and closing balances; the previous year has no
opening figure here, so its ratio uses the closing balance and says so.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Mapping

ZERO = Decimal("0")
HUNDRED = Decimal("100")
TERM_KINDS = {"lines", "section", "profit", "input"}


def _d(value: Any) -> Decimal | None:
    return None if value in (None, "") else Decimal(str(value))


def _faces(statements: Mapping[str, Any]) -> tuple[dict[str, Mapping[str, Any]], dict[str, Mapping[str, Any]]]:
    lines, sections = {}, {}
    for tree in (statements["balance_sheet"], statements["profit_and_loss"]):
        for node in tree:
            sections[node["code"]] = node
            for line in node["lines"]:
                lines[line["code"]] = line
            for group in node["groups"]:
                sections[group["code"]] = group
                for line in group["lines"]:
                    lines[line["code"]] = line
    return lines, sections


def compute(ratios: list[Mapping[str, Any]], statements: Mapping[str, Any], inputs: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    lines, sections = _faces(statements)
    inputs = inputs or {}
    has_prior = statements.get("prior_profit") is not None
    profits = {"current": statements["profit"], "prior": statements.get("prior_profit") or {}}
    reasons = {row["ratio"]: row["reason"] for row in inputs.get("explanations") or () if row.get("ratio")}

    def term(t: Mapping[str, Any], year: str, missing: list[str]) -> Decimal:
        if "lines" in t:
            value = sum((_d(lines[c][year]) or ZERO for c in t["lines"] if c in lines), ZERO)
        elif "section" in t:
            node = sections.get(t["section"])
            value = (_d(node[year]) or ZERO) if node else ZERO
        elif "profit" in t:
            value = _d(profits[year].get(t["profit"])) or ZERO
        else:
            name = t["input"] if year == "current" else f"{t['input']}_prior"
            value = _d(inputs.get(name))
            if value is None:
                missing.append(name)
                value = ZERO
        if "scale_input" in t:
            share = _d(inputs.get(t["scale_input"]))
            value = value * (HUNDRED if share is None else share) / HUNDRED
        return -value if t.get("negate") else value

    def side(terms: list[Mapping[str, Any]], year: str, missing: list[str]) -> Decimal:
        return sum((term(t, year, missing) for t in terms), ZERO)

    def value(spec: Mapping[str, Any], year: str) -> tuple[Decimal | None, str | None]:
        top_missing: list[str] = []
        bottom_missing: list[str] = []
        top = side(spec["numerator"], year, top_missing)
        bottom = side(spec["denominator"], year, bottom_missing)
        note = None
        if spec.get("average"):
            if year == "current" and has_prior:
                bottom = (bottom + side(spec["denominator"], "prior", bottom_missing)) / 2
            else:
                note = "closing balance used; no opening figure"
        # A zero base (no investments, no inventory) makes the ratio not applicable, whatever inputs are missing.
        if bottom_missing:
            return None, f"needs {', '.join(sorted(set(bottom_missing)))}"
        if bottom == 0:
            return None, "not applicable: base is zero"
        if top_missing:
            return None, f"needs {', '.join(sorted(set(top_missing)))}"
        result = top / bottom * (HUNDRED if spec["unit"] == "percent" else 1)
        return result.quantize(Decimal("0.01"), ROUND_HALF_UP), note

    rows = []
    for spec in ratios:
        current, current_note = value(spec, "current")
        prior, prior_note = value(spec, "prior") if has_prior else (None, None)
        change = ((current - prior) / abs(prior) * HUNDRED).quantize(Decimal("0.01"), ROUND_HALF_UP) if current is not None and prior else None
        needs_reason = change is not None and abs(change) > Decimal(str(spec.get("threshold", 25)))
        rows.append({
            "code": spec["code"],
            "label": spec["label"],
            "unit": spec["unit"],
            "current": current,
            "prior": prior,
            "change_percent": change,
            "needs_reason": needs_reason,
            "reason": reasons.get(spec["label"]),
            "note": current_note,
            "prior_note": prior_note,
        })
    return rows
