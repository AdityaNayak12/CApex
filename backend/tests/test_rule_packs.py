import json
from datetime import date
from decimal import Decimal

import pytest

from app.db.models import Entity, LedgerAccount, TrialBalanceSnapshot
from app.rules import engine
from app.rules.compliance import run_compliance_checks, tds_liability_check
from app.rules.forensics import run_forensic_checks
from app.rules.manufacturing import manufacturing_gross_margin_shift, manufacturing_low_inventory_movement
from app.rules.rulepack import RulePack, RulePackError, all_packs, get_pack, load_dir

START, END = date(2025, 4, 1), date(2026, 3, 31)
PRIOR_START, PRIOR_END = date(2024, 4, 1), date(2025, 3, 31)


def _legacy_run_scrutiny(entity, accounts, snapshots, period_start, period_end, rule_pack=None, *, entries=None, settings=None):
    """The hard-coded dispatch the JSON packs replaced, kept as the oracle."""
    tb = (entity, accounts, snapshots, period_start, period_end)
    exceptions = (
        engine.check_normal_balance(*tb) + engine.current_account_credit_balance(*tb)
        + engine.creditor_debit_balance(*tb) + engine.debtor_credit_balance(*tb)
        + (run_compliance_checks(*tb) if rule_pack in {"compliance_v1", "manufacturing_v1"} else tds_liability_check(*tb))
        + engine.check_opening_balance_continuity(*tb) + engine.trial_balance_balances(*tb)
        + engine.negative_cash_balance(*tb) + engine.suspense_account_nonzero(*tb)
    )
    if rule_pack == "manufacturing_v1":
        exceptions += manufacturing_low_inventory_movement(*tb) + manufacturing_gross_margin_shift(*tb)
    if entries is not None and rule_pack == "forensic_v1":
        exceptions += run_forensic_checks(entity, entries, period_start, period_end, settings)
    return engine.filter_by_materiality(entity, exceptions)


def _fixture():
    """A trial balance that trips core, compliance and manufacturing rules at once."""
    accounts = [
        LedgerAccount(id=1, entity_id=1, name="Sales", group_name="Sales Accounts", normal_balance="credit"),
        LedgerAccount(id=2, entity_id=1, name="Purchases", group_name="Purchase Accounts", normal_balance="debit"),
        LedgerAccount(id=3, entity_id=1, name="Raw Materials", group_name="Stock-in-hand", normal_balance="debit"),
        LedgerAccount(id=4, entity_id=1, name="Big Supplier", group_name="Sundry Creditors", normal_balance="credit"),
        LedgerAccount(id=5, entity_id=1, name="Cash", group_name="Cash-in-hand", normal_balance="debit"),
        LedgerAccount(id=6, entity_id=1, name="Suspense", group_name="Suspense Account", normal_balance="any"),
    ]
    rows = [
        (1, START, END, "0", "-15000000"), (2, START, END, "0", "14500000"), (3, START, END, "1600000", "1600000"),
        (4, START, END, "-900000", "-5000000"), (5, START, END, "0", "-25000"), (6, START, END, "0", "1000"),
        (1, PRIOR_START, PRIOR_END, "0", "-12000000"), (2, PRIOR_START, PRIOR_END, "0", "8000000"),
        (3, PRIOR_START, PRIOR_END, "1000000", "1600000"), (4, PRIOR_START, PRIOR_END, "0", "-900000"),
    ]
    by_id = {account.id: account for account in accounts}
    snapshots = [
        TrialBalanceSnapshot(entity_id=1, ledger_account_id=aid, ledger_account=by_id[aid], period_start=s, period_end=e,
                             opening_balance=Decimal(o), closing_balance=Decimal(c), total_debits=Decimal("0"), total_credits=Decimal("0"))
        for aid, s, e, o, c in rows
    ]
    return Entity(id=1, name="Manufacturer", materiality_threshold=Decimal("100")), accounts, snapshots


def _signature(finding):
    return (finding.rule_name, finding.severity, finding.message, finding.ledger_account_id, str(getattr(finding, "variance", None)))


@pytest.mark.parametrize("pack", [None, "unknown", "compliance_v1", "manufacturing_v1", "forensic_v1"])
@pytest.mark.parametrize("entries", [None, []])
def test_json_packs_match_legacy_dispatch(pack, entries):
    entity, accounts, snapshots = _fixture()
    new = engine.run_scrutiny(entity, accounts, snapshots, START, END, pack, entries=entries)
    old = _legacy_run_scrutiny(entity, accounts, snapshots, START, END, pack, entries=entries)
    assert sorted(map(_signature, new)) == sorted(map(_signature, old))


def test_fixture_exercises_every_pack_rule():
    entity, accounts, snapshots = _fixture()
    names = {f.rule_name for f in engine.run_scrutiny(entity, accounts, snapshots, START, END, "manufacturing_v1")}
    assert {"tds_liability_check", "SA-570-GOING-CONCERN", "manufacturing_low_inventory_movement", "manufacturing_gross_margin_shift"} <= names


def test_shipped_packs():
    packs = all_packs()
    assert set(packs) == {"compliance_v1", "manufacturing_v1", "forensic_v1"}
    assert packs["manufacturing_v1"].sectors == ("manufacturing",)
    assert [name for name, pack in packs.items() if pack.needs_entries] == ["forensic_v1"]


def _write(directory, **packs):
    for name, data in packs.items():
        (directory / f"{name}.json").write_text(json.dumps({"pack": name, "version": name, **data}))


@pytest.mark.parametrize("packs, error", [
    ({"a": {"checks": [{"kind": "os_system"}]}}, "not a registered mechanism"),
    ({"a": {"includes": ["missing"]}}, "unknown pack"),
    ({"a": {"includes": ["b"]}, "b": {"includes": ["a"]}}, "cycle"),
    ({"a": {"sectors": ["aerospace"]}}, "unknown sector"),
])
def test_loader_rejects_bad_packs(tmp_path, packs, error):
    _write(tmp_path, **packs)
    with pytest.raises(RulePackError, match=error):
        load_dir(tmp_path)


def test_loader_rejects_name_mismatch(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps({"pack": "b", "version": "x"}))
    with pytest.raises(RulePackError, match="file name"):
        load_dir(tmp_path)


def test_snapshot_round_trip_and_removed_kind():
    pack = get_pack("manufacturing_v1")
    assert RulePack.from_snapshot(pack.snapshot()) == pack
    assert get_pack(pack) is pack
    with pytest.raises(RulePackError, match="removed check kind"):
        RulePack.from_snapshot({**pack.snapshot(), "kinds": ["gone"]})
