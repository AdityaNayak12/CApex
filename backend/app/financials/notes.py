"""Notes to the financial statements, built from the statement lines and the disclosure inputs.

Pure functions over the engine's statements. A note shows its face lines and
the ledgers behind them, the form inputs that go with it, an optional split
of those ledgers by a form table (MSME creditors, secured loans), and an
optional tie of a form total to the face (paid-up capital, net block).
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Mapping

from app.financials.ageing import age
from app.financials.disclosures import TIES, ZERO
from app.financials.formatpack import SUB_HEAD_FORM, FormatPack, FormatPackError, load, sub_head_option
from app.financials.ratios import compute as compute_ratios
from app.rules.account_groups import plain_name

CENT = Decimal("0.01")
CHECKLIST_STATUS = {"confirmed": "filled", "not_applicable": "not_applicable", "draft": "draft"}


def _face_lines(statements: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    lines = {}
    for tree in (statements["balance_sheet"], statements["profit_and_loss"]):
        for node in tree:
            for line in [*node["lines"], *(line for group in node["groups"] for line in group["lines"])]:
                lines[line["code"]] = line
    return lines


def _ledger_columns(form: Mapping[str, Any]) -> list[tuple[str, str | None]]:
    """(field, column) pairs holding a ledger id; column is None for a top-level field."""
    pairs = []
    for field in form["fields"]:
        if field["type"] == "ledger":
            pairs.append((field["name"], None))
        pairs += [(field["name"], column["name"]) for column in field.get("columns", ()) if column["type"] == "ledger"]
    return pairs


def _ledger_ids(form: Mapping[str, Any], payload: Mapping[str, Any]) -> set[int]:
    ids = set()
    for field, column in _ledger_columns(form):
        values = [payload.get(field)] if column is None else [row.get(column) for row in payload.get(field) or ()]
        ids.update(int(value) for value in values if value is not None)
    return ids


def _allocate(payload: Mapping[str, Any], lines: list[dict[str, Any]], profit: Decimal) -> list[dict[str, Any]]:
    """Each owner's capital and current account from the books, plus their share of this year's profit.

    The last owner takes the paisa left by rounding, so the shares add up to the profit exactly.
    """
    amounts = {ledger["key"]: ledger["amount"] for line in lines for ledger in line["ledgers"]}
    owners = payload.get("owners") or []
    rows, given = [], ZERO
    for number, owner in enumerate(owners, start=1):
        share = profit - given if number == len(owners) else (profit * Decimal(owner["share"]) / 100).quantize(CENT, ROUND_HALF_UP)
        given += share
        capital = amounts.get(f"ledger:{owner['capital_ledger']}", ZERO)
        current = amounts.get(f"ledger:{owner['current_ledger']}", ZERO) if owner.get("current_ledger") is not None else ZERO
        rows.append({"name": owner["name"], "share_percent": Decimal(owner["share"]), "capital": capital, "current": current, "profit_share": share, "closing": capital + current + share})
    return rows


def _ageing_flags(disclosures: Mapping[str, Mapping[str, Any]]) -> dict[int, dict[str, Any]]:
    """Per-ledger MSME, disputed, doubtful and oldest-bill inputs for ageing."""
    def rows(code: str, table: str) -> list[Mapping[str, Any]]:
        entry = disclosures.get(code)
        return (entry.get("payload") or {}).get(table) or [] if entry and entry["status"] != "not_applicable" else []
    flags: dict[int, dict[str, Any]] = {}
    for row in rows("msme_parties", "parties"):
        flags.setdefault(int(row["ledger"]), {})["msme"] = True
    for row in rows("ageing_overrides", "parties"):
        flags.setdefault(int(row["ledger"]), {}).update({k: row.get(k) for k in ("disputed", "doubtful", "unbilled", "oldest_bill_date")})
    return flags


def _has_word(name: str, words: Any) -> bool:
    return any(f" {plain_name(word)} " in f" {name} " for word in words)


def _sub_head(setup: Mapping[str, Any], ledger: Mapping[str, Any], groups: set[str], reclassed: set[str]) -> str:
    """The first rule that matches the ledger's key, reclassification, Tally group or name; else the default head."""
    name = plain_name(ledger["name"])
    for rule in setup.get("rules", ()):
        if (ledger["key"] in rule.get("keys", ()) or reclassed & set(rule.get("reclass", ()))
                or {plain_name(group) for group in groups} & {plain_name(group) for group in rule.get("groups", ())} or _has_word(name, rule.get("contains", ()))):
            return rule["head"]
    return setup["default"]


def _classify_line(line: dict[str, Any], setup: Mapping[str, Any], overrides: Mapping[str, str], groups: Mapping[str, set[str]],
                   reclassed: Mapping[str, set[str]], has_prior: bool, thresholds: tuple[Decimal, Decimal | None] | None = None) -> list[dict[str, Any]]:
    """Tag each ledger with its sub-head and return the sub-heads that hold a ledger, in the pack's order.

    In a sub-head that clubs small items, a ledger over the materiality threshold in either year is marked to show on its own.
    """
    heads = {head["code"]: {**head, "itemise": bool(head.get("itemise")), "amount": ZERO, "prior": ZERO if has_prior else None} for head in setup["heads"]}
    used = set()
    for ledger in line["ledgers"]:
        code = overrides.get(ledger["key"]) or _sub_head(setup, ledger, groups.get(ledger["key"], set()), reclassed.get(ledger["key"], set()))
        ledger["sub_head"] = code
        used.add(code)
        if heads[code].get("club_small") and thresholds:
            ledger["separate"] = abs(ledger["amount"] or ZERO) > thresholds[0] or (thresholds[1] is not None and abs(ledger.get("prior") or ZERO) > thresholds[1])
        heads[code]["amount"] += ledger["amount"] or ZERO
        if has_prior:
            heads[code]["prior"] += ledger.get("prior") or ZERO
    return [head for code, head in heads.items() if code in used]


def _movement(line: Mapping[str, Any], openings: Mapping[str, Decimal], sign: int) -> list[dict[str, Any]]:
    """Opening, profit for the year, other movements and closing for each sub-head (reserves and surplus).

    shortcut: current year only; the previous year's column needs the year before's openings, add with prior-year snapshots.
    """
    rows = []
    for head in line["sub_heads"]:
        ledgers = [ledger for ledger in line["ledgers"] if ledger["sub_head"] == head["code"]]
        opening = sum((sign * openings.get(ledger["key"], ZERO) for ledger in ledgers), ZERO)
        profit = sum((ledger["amount"] for ledger in ledgers if ledger["key"] == "profit_for_the_year"), ZERO)
        rows.append({"label": head["label"], "opening": opening, "profit": profit, "other": head["amount"] - opening - profit, "closing": head["amount"]})
    return rows


def display_rows(line: Mapping[str, Any]) -> list[tuple[str, Decimal, Decimal | None, str | None]]:
    """(label, current, prior, sub-head code) rows a note prints under a line: each sub-head's total, or its ledgers
    where it is itemised ("specify nature"); the ledgers themselves when the line has no sub-heads.
    The sub-head code is set only on a sub-head's own total row."""
    ledger_row = lambda ledger: (ledger["name"], ledger["amount"], ledger.get("prior"), None)
    if not line.get("sub_heads"):
        return [ledger_row(ledger) for ledger in line["ledgers"]]
    rows = []
    for head in line["sub_heads"]:
        if head["itemise"]:
            ledgers = [ledger for ledger in line["ledgers"] if ledger["sub_head"] == head["code"]]
            # Schedule III 5(i)(c): items over the threshold show on their own; the rest are clubbed under the head.
            small = [ledger for ledger in ledgers if ledger.get("separate") is False]
            rows += [ledger_row(ledger) for ledger in ledgers if ledger.get("separate") is not False]
            if small:
                # Released drafts hold amounts as strings.
                total = lambda key: sum((Decimal(str(ledger.get(key) or 0)) for ledger in small), ZERO)
                rows.append((head["label"], total("amount"), None if head["prior"] is None else total("prior"), None))
        else:
            rows.append((head["label"], head["amount"], head["prior"], head["code"]))
    return rows


def full_face(statements: Mapping[str, Any], tree: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """A face tree with every section and line item of the pack, in its order: Schedule III prints nil items too.

    The engine keeps only lines with a balance; the lines it left out come back here at zero, with no ledgers.
    """
    try:
        pack = load(statements["pack"]["pack"])
    except (KeyError, TypeError, FormatPackError):
        return list(tree)
    if not tree or tree[0]["code"] not in pack.sections:
        return list(tree)
    nil = ZERO if any(node["prior"] is not None for node in tree) else None
    lines = {line["code"]: line for node in tree for line in [*node["lines"], *(l for group in node["groups"] for l in group["lines"])]}
    held = {section["code"]: section for node in tree for section in (node, *node["groups"])}
    statement = pack.sections[tree[0]["code"]]["statement"]

    def section(spec: Mapping[str, Any]) -> dict[str, Any]:
        found = held.get(spec["code"]) or {"code": spec["code"], "label": spec["label"], "current": ZERO, "prior": nil}
        items = [lines.get(code) or {"code": code, "label": item["label"], "current": ZERO, "prior": nil, "ledgers": []} for code, item in pack.line_items.items() if item["section"] == spec["code"]]
        return {**found, "lines": items}

    return [
        {**section(top), "groups": [section(child) for child in pack.data["sections"] if child.get("parent") == top["code"]]}
        for top in pack.data["sections"] if not top.get("parent") and top.get("statement") == statement
    ]


def tail_notes(notes: Any) -> list[tuple[str, Any]]:
    """The 'contingent liabilities', 'significant accounting policies' and 'notes 1-N' rows printed under each face."""
    numbers = {note["code"]: note["number"] for note in notes}
    rows = []
    contingencies = next((n["number"] for n in notes if n.get("form") == "contingencies"), None)
    if contingencies:
        rows.append(("Contingent Liabilities & Commitments", contingencies))
    if "N.POLICIES" in numbers:
        rows.append(("Significant Accounting Policies", numbers["N.POLICIES"]))
    if notes:
        rows.append((f"Notes forming part of financial statements from 1-{max(n['number'] for n in notes)}", None))
    return rows


def face_parts(statements: Mapping[str, Any], code: str) -> list[dict[str, Any]]:
    """The sub-heads a face line is shown in (tax expense: current and deferred tax), from its note; empty when it has none."""
    return next((line.get("sub_heads") or [] for note in statements.get("notes", ()) for line in note["lines"] if line["code"] == code), [])


def _check(code: str, label: str, status: str, detail: Any) -> dict[str, Any]:
    return {"code": code, "label": label, "status": status, "detail": detail}


def build_notes(
    statements: Mapping[str, Any],
    pack: FormatPack,
    disclosures: Mapping[str, Mapping[str, Any]],
    ageing_inputs: Mapping[str, Any] | None = None,
    groups: Mapping[str, set[str]] | None = None,
    openings: Mapping[str, Decimal] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return ({notes, note_refs, checklist}, [NOTES_TIE, CHECKLIST, AGEING_TIE checks]).

    `disclosures` maps form code to {"status", "payload", "reason"} for saved inputs only.
    `ageing_inputs` carries the year's lines per trade ledger and the ageing dates;
    without it, notes carry no ageing tables. `groups` holds each ledger key's
    Tally group names and `openings` its opening balance (debit-positive), for
    the pack's sub-heads and the reserves movement.
    """
    flags = _ageing_flags(disclosures) if ageing_inputs else {}
    face = _face_lines(statements)
    has_prior = statements.get("prior_profit") is not None
    balances = {row["ledger_account_id"]: row["adjusted"] for row in statements["adjusted_trial_balance"] if row["ledger_account_id"] is not None}
    forms = pack.forms
    sub_heads = pack.data.get("sub_heads") or {}
    reclassed: dict[str, set[str]] = {}
    for entry in statements.get("reclassifications", ()):
        if not entry.get("switched_off"):
            reclassed.setdefault(entry["key"], set()).add(entry["rule"])
    overrides: dict[str, dict[str, str]] = {}
    classification = disclosures.get(SUB_HEAD_FORM)
    if classification and classification["status"] != "not_applicable":
        by_option = {sub_head_option(pack.line(code)["label"], head["label"]): (code, head["code"]) for code, setup in sub_heads.items() for head in setup["heads"]}
        for row in (classification.get("payload") or {}).get("ledgers") or ():
            if row.get("ledger") is not None and row.get("sub_head") in by_option:
                code, head = by_option[row["sub_head"]]
                overrides.setdefault(code, {})[f"ledger:{int(row['ledger'])}"] = head
    thresholds = None
    materiality = pack.data.get("materiality")
    if materiality:
        revenue = face.get(materiality["line"]) or {"current": ZERO, "prior": ZERO if has_prior else None}
        limit = lambda amount: max(abs(amount) * Decimal(materiality["percent"]) / 100, Decimal(materiality["floor"]))
        thresholds = (limit(revenue["current"]), limit(revenue["prior"] or ZERO) if has_prior else None)
    notes: list[dict[str, Any]] = []
    refs: dict[str, int] = {}
    form_applies: dict[str, bool] = {}
    for spec in pack.notes:
        note_lines = [face[code] for code in spec.get("lines", ()) if code in face]
        visible = bool(note_lines) or not spec.get("lines")
        form_code = spec.get("form")
        if form_code:
            form_applies[form_code] = form_applies.get(form_code, False) or visible
        if not visible:
            continue
        entry = disclosures.get(form_code) if form_code else None
        payload = entry["payload"] if entry and entry["status"] != "not_applicable" else None
        number = len(notes) + 1
        refs.update({line["code"]: number for line in note_lines})
        lines = [{**line, "ledgers": [dict(ledger) for ledger in line["ledgers"]]} for line in note_lines]
        for line in lines:
            if line["code"] in sub_heads:
                line["sub_heads"] = _classify_line(line, sub_heads[line["code"]], overrides.get(line["code"], {}), groups or {}, reclassed, has_prior, thresholds)
        total = sum((line["current"] for line in lines), ZERO)
        note: dict[str, Any] = {
            "code": spec["code"],
            "number": number,
            "title": spec["title"],
            "form": form_code,
            "form_status": (entry["status"] if entry else "missing") if form_code else None,
            "not_applicable_reason": entry.get("reason") if entry and entry["status"] == "not_applicable" else None,
            "lines": lines,
            "total": total,
            "prior_total": sum((line["prior"] or ZERO for line in lines), ZERO) if has_prior else None,
            "inputs": payload,
            "ledger_balances": {i: balances.get(i, ZERO) for i in sorted(_ledger_ids(forms[form_code], payload))} if payload else {},
            "extra_forms": spec.get("extra_forms", []),
            "split": None,
            "face_split": bool(spec.get("face_split")),
            "allocation": None,
            "ageing": None,
            "ratios": compute_ratios(pack.data["ratios"], statements, payload) if spec.get("ratios") else None,
            "tie": None,
            "movement": next((_movement(line, openings or {}, -1 if pack.line(line["code"])["side"] == "credit" else 1) for line in lines if line.get("sub_heads") and sub_heads[line["code"]].get("movement")), None),
        }
        split = spec.get("split")
        if split and payload is not None:
            column = next(c["name"] for f in forms[form_code]["fields"] if f["name"] == split["table"] for c in f["columns"] if c["type"] == "ledger")
            members = {row[column] for row in payload.get(split["table"]) or () if row.get(column) is not None and (not split.get("field") or row.get(split["field"]))}
            sums = {"in": [ZERO, ZERO], "out": [ZERO, ZERO]}
            for line in lines:
                for ledger in line["ledgers"]:
                    side = "in" if ledger["key"].startswith("ledger:") and int(ledger["key"].split(":")[1]) in members else "out"
                    ledger["split"] = side
                    sums[side][0] += ledger["amount"] or ZERO
                    sums[side][1] += ledger.get("prior") or ZERO
            note["split"] = {
                "tag": split["tag"], "in_label": split["in"], "out_label": split["out"],
                "in_total": sums["in"][0], "out_total": sums["out"][0],
                "in_prior": sums["in"][1] if has_prior else None, "out_prior": sums["out"][1] if has_prior else None,
            }
        if spec.get("allocate") == "partners" and payload is not None:
            note["allocation"] = _allocate(payload, lines, statements["profit"]["profit_for_the_year"])
            allocated = sum((row["closing"] for row in note["allocation"]), ZERO)
            note["tie"] = {"name": "partners_allocation", "value": allocated, "face": total, "difference": allocated - total, "status": "pass" if allocated == total else "fail"}
        kind = spec.get("ageing")
        if kind and ageing_inputs:
            setup = pack.data["ageing"][kind]
            ledgers = next((line["ledgers"] for line in lines if line["code"] == setup["line"]), [])
            note["ageing"] = age(
                kind, setup["buckets"], ledgers, ageing_inputs["postings"], flags,
                as_of=ageing_inputs["as_of"], opening_date=ageing_inputs["opening_date"], has_journals=ageing_inputs["has_journals"],
                due_dated=ageing_inputs["due_dated"],
            )
        if spec.get("tie") and payload is not None:
            value = TIES[spec["tie"]](payload)
            # A tie to one sub-head (payments to the auditor) compares with that sub-head, not the whole note.
            face_value = next((h["amount"] for line in lines for h in line.get("sub_heads", ()) if h["code"] == spec["tie_head"]), ZERO) if spec.get("tie_head") else total
            note["tie"] = {"name": spec["tie"], "value": value, "face": face_value, "difference": value - face_value, "status": "pass" if value == face_value else "fail"}
        notes.append(note)

    checklist = []
    for code, applies in form_applies.items():
        if not applies:
            continue
        entry = disclosures.get(code)
        checklist.append({"form": code, "title": forms[code]["title"], "status": CHECKLIST_STATUS.get(entry["status"], "missing") if entry else "missing", "reason": entry.get("reason") if entry else None})

    tie_failures = [{"note": n["number"], "title": n["title"], "inputs_total": n["tie"]["value"], "face": n["tie"]["face"], "difference": n["tie"]["difference"]} for n in notes if n["tie"] and n["tie"]["status"] == "fail"]
    open_items = [item["title"] for item in checklist if item["status"] in ("missing", "draft")]
    checks = [
        _check("NOTES_TIE", "Note inputs agree with the face of the statements", "fail" if tie_failures else "pass", {"differences": tie_failures}),
        _check("CHECKLIST", "Every required disclosure is confirmed or marked not applicable", "fail" if open_items else "pass", {"open": open_items}),
    ]
    ratio_rows = [row for n in notes if n["ratios"] for row in n["ratios"]]
    if ratio_rows:
        unexplained = [row["label"] for row in ratio_rows if row["needs_reason"] and not row["reason"]]
        checks.append(_check("RATIO_EXPLANATIONS", "Every ratio that moved more than 25% has a reason", "fail" if unexplained else "pass", {"unexplained": unexplained}))
    aged = [n for n in notes if n["ageing"]]
    if aged:
        unaged = [{"note": n["number"], "title": n["title"], **u} for n in aged for u in n["ageing"]["unaged"]]
        checks.append(_check("AGEING_TIE", "Ageing tables agree with trade receivables and payables", "fail" if unaged else "pass", {"unaged": unaged}))
    return {"notes": notes, "note_refs": refs, "checklist": checklist}, checks
