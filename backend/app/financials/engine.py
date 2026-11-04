"""Draft financial statements from the trial balance, audit adjustments and a format pack.

Pure functions over plain data, no database. Balances are debit-positive
throughout (closing = opening + debits - credits); a line is turned to its
presentation sign only when the statement is built. See
docs/financial-statements-prd.md.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterable, Mapping

from app.financials.formatpack import FormatPack, _canon
from app.financials.notes import build_notes

ZERO = Decimal("0")
APPLIED_KINDS = {"agreed", "reclassification"}


def _d(value: Any) -> Decimal:
    return Decimal(str(value)) if value not in (None, "") else ZERO


def jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value.quantize(Decimal("0.01")), "f")
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(item) for item in value]
    return value


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(jsonable(value), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


# ---------------------------------------------------------------- mapping suggestions

def _group_chain(account: Mapping[str, Any]) -> list[set[str]]:
    """Leaf-first group levels; each level carries its display and reserved names."""
    path = account.get("group_path") or [{"name": account.get("group_name")}]
    levels = []
    for entry in path:
        entry = entry if isinstance(entry, Mapping) else {"name": entry}
        names = {_canon(entry.get("name")), _canon(entry.get("reserved_name"))} - {""}
        if names:
            levels.append(names)
    return levels


def suggest_line(account: Mapping[str, Any], pack: FormatPack, prior_code: str | None = None) -> tuple[str | None, str]:
    """Return (line code, source). Order: last year's reviewed mapping, ledger-name keyword, Tally group."""
    if prior_code and prior_code in pack.line_items:
        return prior_code, "carry_forward"
    chain = _group_chain(account)
    in_chain = set().union(*chain) if chain else set()
    name = _canon(account.get("name"))
    for rule in pack.keyword_rules:
        groups = {_canon(group) for group in rule.get("groups", ())}
        if groups and not groups & in_chain:
            continue
        if any(re.search(rf"(?<!\w){re.escape(_canon(word))}(?!\w)", name) for word in rule["contains"]):
            return rule["code"], "keyword"
    rules = pack.group_rules
    for level in chain:
        for group in sorted(level):
            if group in rules:
                return rules[group], "reserved_group"
    return None, "none"


# ---------------------------------------------------------------- statements

def _key(line: Mapping[str, Any]) -> str:
    return f"ledger:{line['ledger_account_id']}" if line.get("ledger_account_id") is not None else f"code:{line['line_code']}"


def adjustment_net(adjustment: Mapping[str, Any]) -> dict[str, Decimal]:
    net: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for line in adjustment["lines"]:
        net[_key(line)] += _d(line.get("debit")) - _d(line.get("credit"))
    return dict(net)


def validate_adjustment_lines(lines: list[Mapping[str, Any]], pack: FormatPack) -> None:
    if len(lines) < 2:
        raise ValueError("An adjustment needs at least two lines")
    for line in lines:
        if (line.get("ledger_account_id") is None) == (not line.get("line_code")):
            raise ValueError("Each adjustment line names either a ledger or a line code, not both")
        if line.get("line_code"):
            pack.line(line["line_code"])
        debit, credit = _d(line.get("debit")), _d(line.get("credit"))
        if debit < 0 or credit < 0 or (debit == 0) == (credit == 0):
            raise ValueError("Each adjustment line carries one positive debit or credit")
    if sum(_d(l.get("debit")) for l in lines) != sum(_d(l.get("credit")) for l in lines):
        raise ValueError("Adjustment debits and credits must be equal")


def _classify(balances: Mapping[str, Decimal], line_for: Mapping[str, str | None], pack: FormatPack, names: Mapping[str, str]):
    """Place each balance on its line, applying the pack's sign-based reclassifications."""
    lines: dict[str, list[dict[str, Any]]] = defaultdict(list)
    reclasses: list[dict[str, Any]] = []
    rules = {rule["from"]: rule for rule in pack.reclassifications}
    for key, amount in balances.items():
        code = line_for.get(key)
        if code is None or amount == 0:
            continue
        rule = rules.get(code)
        if rule and ((rule["when"] == "debit" and amount > 0) or (rule["when"] == "credit" and amount < 0)):
            reclasses.append({"rule": rule["code"], "label": rule["label"], "key": key, "name": names.get(key, key), "from": code, "to": rule["to"], "amount": abs(amount)})
            code = rule["to"]
        lines[code].append({"key": key, "name": names.get(key, key), "amount": amount})
    return lines, reclasses


def _present(code: str, amount: Decimal, pack: FormatPack) -> Decimal:
    return -amount if pack.line(code)["side"] == "credit" else amount


def _profit(totals: Mapping[str, Decimal], pack: FormatPack) -> dict[str, Decimal]:
    def section_total(section: str) -> Decimal:
        return sum((_present(code, amount, pack) for code, amount in totals.items() if pack.line(code)["section"] == section), ZERO)
    income, expenses, below = section_total("PL.IN"), section_total("PL.EX"), section_total("PL.BT")
    return {"total_income": income, "total_expenses": expenses, "profit_before_exceptional_and_tax": income - expenses, "profit_for_the_year": income - expenses - below}


def _totals(lines: Mapping[str, list[dict[str, Any]]]) -> dict[str, Decimal]:
    return {code: sum((item["amount"] for item in items), ZERO) for code, items in lines.items()}


def _ledgers(code: str, current: dict[str, Any], prior: dict[str, Any] | None, pack: FormatPack) -> list[dict[str, Any]]:
    """The ledgers behind a line, this year's first, each with both years' amounts."""
    rows: dict[str, dict[str, Any]] = {}
    for year, data in (("amount", current), ("prior", prior)):
        for ledger in (data["lines"].get(code, ()) if data else ()):
            row = rows.setdefault(ledger["key"], {"key": ledger["key"], "name": ledger["name"], "amount": ZERO, "prior": ZERO if prior else None})
            row[year] += _present(code, ledger["amount"], pack)
    return list(rows.values())


def _statement(statement: str, current: dict[str, Any], prior: dict[str, Any] | None, pack: FormatPack) -> list[dict[str, Any]]:
    tree = []
    for top in (s for s in pack.data["sections"] if not s.get("parent") and s["statement"] == statement):
        node = {"code": top["code"], "label": top["label"], "lines": [], "groups": [], "current": ZERO, "prior": ZERO if prior else None}
        children = [s for s in pack.data["sections"] if s.get("parent") == top["code"]]
        for holder, section in [(node, top), *(({"code": c["code"], "label": c["label"], "lines": [], "current": ZERO, "prior": ZERO if prior else None}, c) for c in children)]:
            for code, item in pack.line_items.items():
                if item["section"] != section["code"]:
                    continue
                cur = _present(code, current["totals"].get(code, ZERO), pack)
                pri = _present(code, prior["totals"].get(code, ZERO), pack) if prior else None
                if cur == 0 and not pri:
                    continue
                holder["lines"].append({"code": code, "label": item["label"], "current": cur, "prior": pri, "ledgers": _ledgers(code, current, prior, pack)})
                holder["current"] += cur
                if prior:
                    holder["prior"] += pri
            if holder is not node and holder["lines"]:
                node["groups"].append(holder)
                node["current"] += holder["current"]
                if prior:
                    node["prior"] += holder["prior"]
        tree.append(node)
    return tree


def _year(balances: dict[str, Decimal], line_for: Mapping[str, str | None], pack: FormatPack, names: Mapping[str, str]) -> dict[str, Any]:
    lines, reclasses = _classify(balances, line_for, pack, names)
    totals = _totals(lines)
    profit = _profit(totals, pack)
    # Profit for the year is carried to equity, so the balance sheet balances.
    carried = pack.profit_carried_to
    lines[carried].append({"key": "profit_for_the_year", "name": pack.profit_label, "amount": -profit["profit_for_the_year"]})
    totals[carried] = totals.get(carried, ZERO) - profit["profit_for_the_year"]
    return {"lines": lines, "totals": totals, "profit": profit, "reclassifications": reclasses}


def _rounded(current: dict[str, Any], prior: dict[str, Any] | None, pack: FormatPack, unit: str) -> dict[str, Any]:
    """The face of both statements in the chosen unit, to two decimals.

    Each line rounds on its own; the difference that leaves between the two
    sides of the balance sheet goes to the pack's plug line, so totals foot.
    """
    divisor = Decimal(pack.rounding["units"][unit])
    plug = pack.rounding["plug_line"]

    def year(data: dict[str, Any] | None) -> tuple[dict[str, Any] | None, Decimal]:
        if data is None:
            return None, ZERO
        totals = {code: (amount / divisor).quantize(Decimal("0.01"), ROUND_HALF_UP) for code, amount in data["totals"].items()}
        side = lambda top: sum((_present(c, a, pack) for c, a in totals.items() if pack.sections[pack.line(c)["section"]].get("parent", pack.line(c)["section"]) == top), ZERO)
        difference = side("BS.AS") - side("BS.EL")
        totals[plug] = totals.get(plug, ZERO) - difference  # debit-positive: a credit raises the liabilities side
        return {"totals": totals, "lines": {}}, difference

    cur, cur_diff = year(current)
    pri, pri_diff = year(prior)
    return {
        "unit": unit,
        "divisor": divisor,
        "balance_sheet": _statement("balance_sheet", cur, pri, pack),
        "profit_and_loss": _statement("profit_loss", cur, pri, pack),
        "profit": _profit(cur["totals"], pack),
        "prior_profit": _profit(pri["totals"], pack) if pri else None,
        "plug": {"line": plug, "current": cur_diff, "prior": pri_diff if pri else None},
    }


def _rounding_unit(pack: FormatPack, disclosures: Mapping[str, Mapping[str, Any]]) -> str:
    entry = disclosures.get("general") or {}
    return ((entry.get("payload") or {}).get("rounding_unit") if entry.get("status") != "not_applicable" else None) or "rupees"


def _rounding_check(pack: FormatPack, unit: str, total_income: Decimal) -> dict[str, Any]:
    label = "Rounding unit is allowed for the entity's total income"
    for band in pack.rounding["bands"]:
        if "below_total_income" not in band or total_income < Decimal(band["below_total_income"]):
            ok = unit in band["allowed"]
            return _check("ROUNDING_UNIT", label, "pass" if ok else "fail", {"unit": unit, "total_income": total_income, "allowed": band["allowed"]})
    raise AssertionError("pack validation guarantees an open-ended last band")


def _check(code: str, label: str, status: str, detail: Any = None) -> dict[str, Any]:
    return {"code": code, "label": label, "status": status, "detail": detail}


def build(
    *,
    accounts: Iterable[Mapping[str, Any]],
    snapshots: Iterable[Mapping[str, Any]],
    prior_snapshots: Iterable[Mapping[str, Any]] | None,
    mappings: Mapping[int, str],
    adjustments: Iterable[Mapping[str, Any]],
    pack: FormatPack,
    include_proposed: bool = False,
    disclosures: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the balance sheet, P&L, notes, adjusted TB and release checks.

    `mappings` holds only reviewed line codes, keyed by ledger id. `disclosures`
    maps form code to its saved {"status", "payload", "reason"}.
    """
    disclosures = disclosures or {}
    accounts = {int(a["id"]): a for a in accounts}
    names = {f"ledger:{i}": a["name"] for i, a in accounts.items()}
    names.update({f"code:{code}": f"Adjustment: {item['label']}" for code, item in pack.line_items.items()})
    unadjusted: dict[str, Decimal] = defaultdict(lambda: ZERO)
    opening: dict[str, Decimal] = defaultdict(lambda: ZERO)
    movement: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for snap in snapshots:
        key = f"ledger:{int(snap['ledger_account_id'])}"
        opening[key] += _d(snap.get("opening_balance"))
        movement[key] += _d(snap.get("total_debits")) - _d(snap.get("total_credits"))
        closing = snap.get("closing_balance")
        unadjusted[key] += _d(closing) if closing is not None else _d(snap.get("opening_balance")) + _d(snap.get("total_debits")) - _d(snap.get("total_credits"))

    adjustments = sorted(adjustments, key=lambda a: a["id"])
    applied = [a for a in adjustments if a["kind"] in APPLIED_KINDS or (include_proposed and a["kind"] == "proposed")]
    adjusted = dict(unadjusted)
    by_adjustment: dict[str, dict[int, Decimal]] = defaultdict(dict)
    for adjustment in applied:
        for key, amount in adjustment_net(adjustment).items():
            adjusted[key] = adjusted.get(key, ZERO) + amount
            by_adjustment[key][adjustment["id"]] = amount

    line_for: dict[str, str | None] = {f"ledger:{i}": code for i, code in mappings.items()}
    line_for.update({f"code:{code}": code for code in pack.line_items})
    current = _year(adjusted, line_for, pack, names)

    prior = None
    prior_closing: dict[str, Decimal] = {}
    if prior_snapshots:
        for snap in prior_snapshots:
            key = f"ledger:{int(snap['ledger_account_id'])}"
            closing = snap.get("closing_balance")
            prior_closing[key] = prior_closing.get(key, ZERO) + (_d(closing) if closing is not None else _d(snap.get("opening_balance")) + _d(snap.get("total_debits")) - _d(snap.get("total_credits")))
        # shortcut: comparatives are last year's books under this year's mapping; prior-year audit adjustments and signed-FS tie-out come in P2.
        prior = _year(prior_closing, line_for, pack, names)

    balance_sheet = _statement("balance_sheet", current, prior, pack)
    profit_and_loss = _statement("profit_loss", current, prior, pack)
    by_code = {node["code"]: node for node in balance_sheet}
    assets, equity_liabilities = by_code["BS.AS"]["current"], by_code["BS.EL"]["current"]

    unmapped = [
        {"ledger_account_id": i, "name": accounts.get(i, {}).get("name", str(i)), "closing": adjusted.get(f"ledger:{i}", ZERO)}
        for i in sorted(int(k.split(":")[1]) for k in set(adjusted) | set(opening) if k.startswith("ledger:"))
        if line_for.get(f"ledger:{i}") is None and (adjusted.get(f"ledger:{i}", ZERO) or opening.get(f"ledger:{i}", ZERO) or movement.get(f"ledger:{i}", ZERO))
    ]
    tb_net = sum(adjusted.values(), ZERO)
    checks = [
        _check("TB_BALANCED", "Adjusted trial balance nets to zero", "pass" if tb_net == 0 else "fail", {"difference": tb_net}),
        _check("BS_BALANCED", "Total assets equal equity and liabilities", "pass" if assets == equity_liabilities else "fail", {"assets": assets, "equity_and_liabilities": equity_liabilities, "difference": assets - equity_liabilities}),
        _check("ALL_MAPPED", "Every ledger with a balance or movement has a reviewed mapping", "pass" if not unmapped else "fail", {"unmapped": len(unmapped)}),
        _continuity_check(opening, prior_closing if prior_snapshots else None, line_for, pack, prior),
    ]
    tb_rows = [
        {
            "key": key,
            "ledger_account_id": int(key.split(":")[1]) if key.startswith("ledger:") else None,
            "name": names.get(key, key),
            "line_code": line_for.get(key),
            "unadjusted": unadjusted.get(key, ZERO),
            "adjustments": by_adjustment.get(key, {}),
            "adjusted": adjusted.get(key, ZERO),
        }
        for key in sorted(set(adjusted), key=lambda k: (k.startswith("code:"), names.get(k, k)))
    ]
    passed = [{"id": a["id"], "narration": a["narration"], "lines": a["lines"]} for a in adjustments if a["kind"] == "passed"]
    statements = {
        "pack": {"pack": pack.pack, "version": pack.version, "sha256": pack.sha256, "title": pack.title},
        "balance_sheet": balance_sheet,
        "profit_and_loss": profit_and_loss,
        "profit": current["profit"],
        "prior_profit": prior["profit"] if prior else None,
        "comparatives_source": "prior_year_books" if prior else None,
        "reclassifications": current["reclassifications"],
        "adjusted_trial_balance": tb_rows,
        "applied_adjustment_ids": [a["id"] for a in applied],
        "unadjusted_misstatements": passed,
        "unmapped": unmapped,
    }
    notes, note_checks = build_notes(statements, pack, disclosures)
    statements.update(notes)
    checks += note_checks
    statements["rounding"] = None
    if pack.rounding:
        unit = _rounding_unit(pack, disclosures)
        checks.append(_rounding_check(pack, unit, current["profit"]["total_income"]))
        if Decimal(pack.rounding["units"][unit]) != 1:
            statements["rounding"] = _rounded(current, prior, pack, unit)
    statements["checks"] = checks
    statements["ready"] = all(check["status"] != "fail" for check in checks)
    statements["input_fingerprint"] = digest({
        "pack": pack.sha256,
        "snapshots": sorted(((k, v) for k, v in unadjusted.items())),
        "prior": sorted(prior_closing.items()),
        "mappings": sorted(mappings.items()),
        "adjustments": [{"id": a["id"], "kind": a["kind"], "lines": a["lines"]} for a in adjustments],
        "include_proposed": include_proposed,
        "disclosures": sorted((code, entry.get("status"), entry.get("payload"), entry.get("reason")) for code, entry in disclosures.items()),
    })
    statements["result_fingerprint"] = digest({k: statements[k] for k in ("balance_sheet", "profit_and_loss", "profit", "notes", "rounding", "checks")})
    return statements


def _continuity_check(opening, prior_closing, line_for, pack: FormatPack, prior) -> dict[str, Any]:
    """Opening balances must equal last year's closing balances.

    Balance sheet ledgers only: P&L ledgers restart at zero. The one allowed gap is
    last year's profit, which Tally posts to the ledger on the profit-carried line.
    """
    label = "Opening balances equal last year's closing balances"
    if prior_closing is None:
        return _check("OPENING_CONTINUITY", label, "not_applicable", {"reason": "No prior-year trial balance loaded"})
    differences = []
    for key in sorted(set(opening) | set(prior_closing)):
        code = line_for.get(key)
        if code is not None and pack.line(code)["statement"] != "balance_sheet":
            continue
        gap = opening.get(key, ZERO) - prior_closing.get(key, ZERO)
        if gap:
            differences.append({"key": key, "line_code": code, "opening": opening.get(key, ZERO), "prior_closing": prior_closing.get(key, ZERO), "difference": gap})
    carried = sum((d["difference"] for d in differences if d["line_code"] == pack.profit_carried_to), ZERO)
    unexplained = [d for d in differences if d["line_code"] != pack.profit_carried_to]
    ok = not unexplained and carried == -prior["profit"]["profit_for_the_year"]
    return _check("OPENING_CONTINUITY", label, "pass" if ok else "fail", {"differences": differences, "prior_profit": prior["profit"]["profit_for_the_year"]})
