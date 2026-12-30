"""Draft financial statements from the trial balance, audit adjustments and a format pack.

Pure functions over plain data, no database. Balances are debit-positive
throughout (closing = opening + debits - credits); a line is turned to its
presentation sign only when the statement is built. See
docs/financial-statements-prd.md.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from collections.abc import Iterable, Mapping
from typing import Any

from app.financials import captions, cash_flow
from app.financials.ageing import ageing_posting
from app.financials.formatpack import FormatPack, _canon, plain_group
from app.financials.notes import build_notes
from app.rules.account_groups import knows_reserved_names

ZERO = Decimal("0")
APPLIED_KINDS = {"agreed", "reclassification"}
BROAD_GROUPS = {"current assets", "current liabilities"}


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


def _group_line(chain: list[set[str]], pack: FormatPack, from_tally: bool) -> str | None:
    """Line of the closest group the pack knows, on the side of the topmost one: 'Bank' under Secured Loans is a lender."""
    rules = pack.group_rules
    known = [(depth, name) for depth, level in enumerate(chain) for name in sorted(map(plain_group, level)) if name in rules]
    if not known:
        return None

    def side(name: str) -> tuple[str, str]:
        line = pack.line(rules[name])
        return line["statement"], line["side"]

    depth, group = next(item for item in known if side(item[1]) == side(known[-1][1]))
    # Outside Tally, a client's own group under Current Assets may be its banks, debtors or stock: leave it to the reviewer.
    if depth and group in BROAD_GROUPS and not from_tally:
        return None
    return rules[group]


def suggest_line(account: Mapping[str, Any], pack: FormatPack, prior_code: str | None = None) -> tuple[str | None, str]:
    """Return (line code, source). Order: last year's reviewed mapping, ledger-name keyword, known group, group named like a caption."""
    if prior_code and prior_code in pack.line_items:
        return prior_code, "carry_forward"
    chain = _group_chain(account)
    in_chain = set().union(*chain)
    if chain and chain[-1] & {"expense", "expenses"}:  # Zoho's account type, or a trial balance's section heading
        in_chain.add("indirect expenses")
    name = _canon(account.get("name"))
    for code, groups, pattern in pack.keyword_matchers:
        if groups and not groups & in_chain:
            continue
        if pattern.search(name):
            return code, "keyword"
    code = _group_line(chain, pack, knows_reserved_names(account.get("group_path"))) or captions.match(pack, captions.group_path(account))
    return (code, "reserved_group") if code else (None, "none")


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


def _classify(
    balances: Mapping[str, Decimal],
    line_for: Mapping[str, str | None],
    pack: FormatPack,
    names: Mapping[str, str],
    switched_off: Mapping[tuple[str, str], str] | None = None,
    maturities: Mapping[str, Decimal] | None = None,
):
    """Place each balance on its line, applying the pack's reclassifications.

    Sign rules move a whole balance (a debit creditor becomes an advance). The
    current-maturity rule moves the part of a loan payable within a year, as
    entered in the borrowings form. A reviewer can switch either off for one
    ledger; it is then listed with its reason and not applied.
    """
    switched_off, maturities = switched_off or {}, maturities or {}
    lines: dict[str, list[dict[str, Any]]] = defaultdict(list)
    reclasses: list[dict[str, Any]] = []
    rules = {rule["from"]: rule for rule in pack.reclassifications}
    maturity = pack.current_maturity
    for key, amount in balances.items():
        code = line_for.get(key)
        if code is None or amount == 0:
            continue
        name = names.get(key, key)
        rule = rules.get(code)
        if rule and ((rule["when"] == "debit" and amount > 0) or (rule["when"] == "credit" and amount < 0)):
            entry = {"rule": rule["code"], "label": rule["label"], "key": key, "name": name, "from": code, "to": rule["to"], "amount": abs(amount)}
            if (rule["code"], key) in switched_off:
                entry.update(switched_off=True, reason=switched_off[(rule["code"], key)])
            else:
                code = rule["to"]
            reclasses.append(entry)
        due = maturities.get(key, ZERO)
        if maturity and code == maturity["from"] and due > 0:
            entry = {"rule": maturity["code"], "label": maturity["label"], "key": key, "name": name, "from": code, "to": maturity["to"], "amount": due}
            if (maturity["code"], key) in switched_off:
                entry.update(switched_off=True, reason=switched_off[(maturity["code"], key)])
            elif due > -amount:
                entry["error"] = "Current maturity is more than the loan balance"
            else:
                lines[maturity["to"]].append({"key": key, "name": f"{name} (current maturity)", "amount": -due})
                amount += due
            reclasses.append(entry)
        lines[code].append({"key": key, "name": name, "amount": amount})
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


def _year(balances: dict[str, Decimal], line_for: Mapping[str, str | None], pack: FormatPack, names: Mapping[str, str], **reclass_inputs: Any) -> dict[str, Any]:
    lines, reclasses = _classify(balances, line_for, pack, names, **reclass_inputs)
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


def _face_values(trees: Iterable[list[dict[str, Any]]], column: str) -> dict[str, tuple[str, Decimal]]:
    values = {}
    for tree in trees:
        for node in tree:
            for line in [*node["lines"], *(line for group in node["groups"] for line in group["lines"])]:
                values[line["code"]] = (line["label"], _d(line[column]))
    return values


def _comparatives(balance_sheet, profit_and_loss, prior_release: Mapping[str, Any] | None, disclosures: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]] | None:
    """Lines where this year's previous-year column differs from last year's released draft.

    Each difference needs a regrouping or restatement mark, with a reason, in the
    general form. None when there is no released draft to compare with.
    """
    if not prior_release:
        return None
    released = _face_values((prior_release["balance_sheet"], prior_release["profit_and_loss"]), "current")
    shown = _face_values((balance_sheet, profit_and_loss), "prior")
    entry = disclosures.get("general") or {}
    marks = {row["line_code"]: row for row in (entry.get("payload") or {}).get("comparative_marks") or ()}
    rows = []
    for code in sorted(set(released) | set(shown)):
        before, now = released.get(code, ("", ZERO))[1], shown.get(code, ("", ZERO))[1]
        if before != now:
            mark = marks.get(code)
            rows.append({"code": code, "label": (shown.get(code) or released[code])[0], "released": before, "shown": now, "difference": now - before, "mark": {"kind": mark["kind"], "reason": mark["reason"]} if mark else None})
    return rows


def _cash_flow(pack, current, prior, opening, line_for, names, disclosures, prior_release) -> dict[str, Any]:
    """This year's cash flow against last year's balance sheet, or this year's opening balances when there is none."""
    entry = disclosures.get("cash_flow_inputs") or {}
    inputs = entry.get("payload") if entry.get("status") != "not_applicable" else None
    base = prior["totals"] if prior else _year(dict(opening), line_for, pack, names)["totals"]
    ppe = disclosures.get("ppe_movement") or {}
    assets = (ppe.get("payload") or {}).get("assets") if ppe.get("status") != "not_applicable" else None
    additions = sum((_d(row.get("additions")) for row in assets), ZERO) if assets else None
    totals = dict(current["totals"])
    maturity = pack.current_maturity
    for item in current["reclassifications"]:
        # A current maturity is only a change of heading: put it back so repayment stays in financing, not working capital.
        if maturity and item["rule"] == maturity["code"] and not item.get("switched_off") and not item.get("error"):
            totals[item["from"]] = totals.get(item["from"], ZERO) - item["amount"]
            totals[item["to"]] = totals.get(item["to"], ZERO) + item["amount"]
    result = cash_flow.build(pack, totals, base, basis="prior_year" if prior else "opening_balances", inputs=inputs, ppe_additions=additions)
    released = (prior_release or {}).get("cash_flow")
    # Last year's figures come from last year's released draft; a trial balance cannot give the year before.
    result["prior"] = {"sections": released["sections"], "net_change": released["net_change"], "opening_cash": released["opening_cash"], "closing_cash": released["closing_cash"]} if released else None
    result["required"] = cash_flow.required(pack, inputs)
    return result


def _ageing_inputs(journals: Iterable[Mapping[str, Any]], period: tuple[date, date], ledgers: Mapping[str, Iterable[int]]) -> dict[str, Any]:
    """The year's lines per ledger, dated by due date where given, and the ledgers that give due dates.

    `ledgers` maps each ageing kind to the ledger ids to read: a year's lines are many and trade ledgers are few of them.
    """
    kinds = {ledger_id: kind for kind, ids in ledgers.items() for ledger_id in ids}
    postings: dict[int, list[tuple[str | None, date, Decimal]]] = defaultdict(list)
    due_dated: set[int] = set()
    seen = False
    for line in journals:
        seen = True
        ledger_id = int(line["ledger_account_id"])
        if ledger_id in kinds:
            due = line.get("due_date")
            postings[ledger_id].append(ageing_posting(kinds[ledger_id], line, due or line["posting_date"]))
            if due:
                due_dated.add(ledger_id)
    return {"postings": postings, "due_dated": due_dated, "as_of": period[1], "opening_date": period[0] - timedelta(days=1), "has_journals": seen}


def _maturities(pack: FormatPack, disclosures: Mapping[str, Mapping[str, Any]]) -> dict[str, Decimal]:
    """Amounts payable within a year per loan ledger, from the pack-named form column."""
    rule = pack.current_maturity
    entry = disclosures.get(rule["form"]) if rule else None
    if not entry or entry["status"] == "not_applicable" or not entry.get("payload"):
        return {}
    due: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for row in entry["payload"].get(rule["table"]) or ():
        if row.get(rule["ledger_column"]) is not None:
            due[f"ledger:{int(row[rule['ledger_column']])}"] += _d(row.get(rule["column"]))
    return dict(due)


def _eps(pack: FormatPack, disclosures: Mapping[str, Mapping[str, Any]], profit: Mapping[str, Decimal], prior_profit: Mapping[str, Decimal] | None) -> dict[str, Any] | None:
    """Basic and diluted earnings per equity share, in rupees, from the weighted share counts entered.

    Diluted falls back to basic when no different count is given (no dilutive shares).
    shortcut: profit is not reduced by preference dividends; add an input when a client has preference shares.
    """
    setup = pack.data.get("eps")
    if not setup:
        return None
    entry = disclosures.get(setup["form"]) or {}
    payload = (entry.get("payload") or {}) if entry.get("status") != "not_applicable" else {}

    def per_share(amount: Decimal | None, shares: Any) -> Decimal | None:
        return (amount / _d(shares)).quantize(Decimal("0.01"), ROUND_HALF_UP) if amount is not None and _d(shares) > 0 else None

    out = {}
    for suffix, source in (("", profit), ("_prior", prior_profit)):
        basic = payload.get(f"{setup['basic']}{suffix}")
        diluted = payload.get(f"{setup['diluted']}{suffix}") or basic
        amount = source["profit_for_the_year"] if source else None
        out[f"basic{suffix}"], out[f"diluted{suffix}"] = per_share(amount, basic), per_share(amount, diluted)
    return out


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
    reclass_overrides: Iterable[Mapping[str, Any]] = (),
    journals: Iterable[Mapping[str, Any]] = (),
    period: tuple[date, date] | None = None,
    prior_release: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the balance sheet, P&L, notes, adjusted TB and release checks.

    `mappings` holds only reviewed line codes, keyed by ledger id. `disclosures`
    maps form code to its saved {"status", "payload", "reason"}.
    `reclass_overrides` switch reclassifications off per ledger ({"rule",
    "ledger_account_id", "reason"}). `journals` are the year's journal lines
    ({"ledger_account_id", "posting_date", "side", "amount"}, and "customer",
    "supplier" and "due_date" where known) for ageing as at the end of `period`. `prior_release` is last year's released draft, which
    the comparatives must agree with.
    """
    disclosures = disclosures or {}
    journals = list(journals)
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
    switched_off = {(o["rule"], f"ledger:{int(o['ledger_account_id'])}"): o["reason"] for o in reclass_overrides}
    current = _year(adjusted, line_for, pack, names, switched_off=switched_off, maturities=_maturities(pack, disclosures))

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
    comparatives = _comparatives(balance_sheet, profit_and_loss, prior_release, disclosures)
    if comparatives is not None:
        open_rows = [row for row in comparatives if not row["mark"]]
        checks.append(_check("COMPARATIVES", "Previous-year figures agree with last year's released draft or signed statements", "fail" if open_rows else "pass", {"differences": comparatives, "unexplained": len(open_rows)}))
    bad_maturities = [r for r in current["reclassifications"] if r.get("error")]
    if any(r["rule"] == (pack.current_maturity or {}).get("code") for r in current["reclassifications"]):
        checks.append(_check("CURRENT_MATURITY", "Current maturities do not exceed the loan balance", "fail" if bad_maturities else "pass", {"errors": bad_maturities}))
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
    groups = {f"ledger:{i}": set().union(*_group_chain(a)) for i, a in accounts.items()}
    # The ledgers on each line as built, after reclassification, not as mapped.
    trade = {
        kind: [int(row["key"].split(":")[1]) for row in current["lines"].get(setup["line"], ()) if row["key"].startswith("ledger:")]
        for kind, setup in (pack.data.get("ageing") or {}).items()
    }
    notes, note_checks = build_notes(statements, pack, disclosures, _ageing_inputs(journals, period, trade) if period and trade else None, groups, opening)
    statements.update(notes)
    checks += note_checks
    statements["eps"] = _eps(pack, disclosures, current["profit"], prior["profit"] if prior else None)
    statements["period"] = {"start": period[0], "end": period[1]} if period else None
    general = disclosures.get("general") or {}
    # Signatories, place and date for the PDF; pinned with the draft.
    statements["presentation"] = (general.get("payload") or {}) if general.get("status") != "not_applicable" else {}
    statements["cash_flow"] = None
    if pack.cash_flow:
        statements["cash_flow"] = _cash_flow(pack, current, prior, opening, line_for, names, disclosures, prior_release)
        if statements["cash_flow"]["required"]:
            difference = statements["cash_flow"]["difference"]
            checks.append(_check("CASH_FLOW_TIE", "Cash flow statement agrees with the change in cash and cash equivalents", "pass" if difference == 0 else "fail", {"difference": difference}))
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
        "reclass_overrides": sorted((key, rule, reason) for (rule, key), reason in switched_off.items()),
        "journals": sorted((int(l["ledger_account_id"]), str(l["posting_date"]), str(l["side"]), str(l["amount"])) for l in journals),
        "period": period,
        "prior_release": prior_release.get("result_fingerprint") if prior_release else None,
    })
    statements["result_fingerprint"] = digest({k: statements[k] for k in ("balance_sheet", "profit_and_loss", "profit", "eps", "notes", "cash_flow", "rounding", "presentation", "checks")})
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
