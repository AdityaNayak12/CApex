"""Golden-set harness: draft each client in tests/golden/ and diff every face line to the rupee.

A client folder holds input.json (a trial balance with each ledger's reviewed line
code, optional agreed adjustments and disclosures) and expected.json (the signed
statements). With no folders the test is skipped. See tests/golden/README.md.
"""
import json
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest

from app.financials import engine, formatpack

GOLDEN = Path(__file__).parent / "golden"
CLIENTS = sorted(p for p in GOLDEN.glob("*") if (p / "input.json").is_file())
RUPEE = Decimal(1)


def _rupees(value):
    return None if value is None else Decimal(str(value)).quantize(RUPEE, ROUND_HALF_UP)


def _draft(spec):
    ledgers = [(i, row) for i, row in enumerate(spec["ledgers"], start=1)]
    snapshot = lambda i, opening, closing: {"ledger_account_id": i, "opening_balance": opening, "closing_balance": closing}
    prior = [snapshot(i, None, row["prior_closing"]) for i, row in ledgers if row.get("prior_closing") is not None]
    return engine.build(
        accounts=[{"id": i, "name": row["name"]} for i, row in ledgers],
        snapshots=[{**snapshot(i, row["opening"], row["closing"]), "total_debits": max(Decimal(row["closing"]) - Decimal(row["opening"]), 0), "total_credits": max(Decimal(row["opening"]) - Decimal(row["closing"]), 0)} for i, row in ledgers],
        prior_snapshots=prior or None,
        mappings={i: row["line_code"] for i, row in ledgers},
        adjustments=[{"id": n, **adjustment} for n, adjustment in enumerate(spec.get("adjustments", []), start=1)],
        disclosures=spec.get("disclosures"),
        pack=formatpack.load(spec["pack"]),
    )


def _face(statement):
    """Every top-level, group and line code on the face, with its rounded current and prior figure."""
    out = {}
    for node in statement:
        out[node["code"]] = node
        for group in node["groups"]:
            out[group["code"]] = group
        for line in [*node["lines"], *(l for g in node["groups"] for l in g["lines"])]:
            out[line["code"]] = line
    return {code: {"current": str(_rupees(n["current"])), "prior": None if n["prior"] is None else str(_rupees(n["prior"]))} for code, n in out.items()}


@pytest.mark.parametrize("client", CLIENTS, ids=lambda p: p.name)
def test_drafted_statements_match_the_signed_ones(client):
    statements = _draft(json.loads((client / "input.json").read_text()))
    checks = {c["code"]: c["status"] for c in statements["checks"]}
    assert {k: checks[k] for k in ("TB_BALANCED", "BS_BALANCED", "ALL_MAPPED")} == dict.fromkeys(("TB_BALANCED", "BS_BALANCED", "ALL_MAPPED"), "pass")
    expected = json.loads((client / "expected.json").read_text())
    for name, statement in (("balance_sheet", statements["balance_sheet"]), ("profit_and_loss", statements["profit_and_loss"])):
        # Whole-dict equality: a line the engine adds or drops fails as loudly as a wrong figure.
        want = {code: {k: None if v is None else str(_rupees(v)) for k, v in figures.items()} for code, figures in expected[name].items()}
        assert _face(statement) == want, name


def test_a_signed_off_pack_has_a_real_golden_set():
    """`approved_by` means a client's signed statements reproduce to the rupee; the made-up example does not count."""
    covered = {formatpack.load(json.loads((c / "input.json").read_text())["pack"]).pack for c in CLIENTS if not c.name.startswith("synthetic")}
    unproven = [pack.pack for pack in formatpack.all_packs() if pack.data.get("approved_by") and pack.pack not in covered]
    assert not unproven, f"signed off without a golden client: {unproven}"


@pytest.mark.parametrize("client", CLIENTS, ids=lambda p: p.name)
def test_notes_cash_flow_and_ratios_match_when_listed(client):
    """Optional expected.json sections. Only the listed notes, cash flow figures and ratios are compared."""
    expected = json.loads((client / "expected.json").read_text())
    statements = _draft(json.loads((client / "input.json").read_text()))
    notes = {n["code"]: n for n in statements["notes"]}
    want = expected.get("notes", {})
    assert {c: {k: str(_rupees(notes[c][k])) for k in f} for c, f in want.items()} == {c: {k: str(_rupees(v)) for k, v in f.items()} for c, f in want.items()}
    flow = statements["cash_flow"] or {}
    drafted = {**{s["code"]: s["total"] for s in flow.get("sections", ())}, **{k: flow.get(k) for k in ("net_change", "opening_cash", "closing_cash")}}
    want = expected.get("cash_flow", {})
    assert {k: str(_rupees(drafted[k])) for k in want} == {k: str(_rupees(v)) for k, v in want.items()}
    ratios = {r["code"]: r for r in next((n["ratios"] for n in statements["notes"] if n.get("ratios")), [])}
    want = expected.get("ratios", {})
    assert {c: {k: None if ratios[c][k] is None else str(ratios[c][k]) for k in f} for c, f in want.items()} == want
