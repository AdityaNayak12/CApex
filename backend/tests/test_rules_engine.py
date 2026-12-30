from datetime import date
from decimal import Decimal

import pytest

from app.audit.next_steps import next_steps
from app.db.models import Entity, LedgerAccount, TrialBalanceSnapshot
from app.rules import engine, rulepack
from app.rules.compliance import tds_liability_check as compliance_tds_liability_check
from app.rules.engine import rule_set_version, run_scrutiny, tds_liability_check


def test_static_rules_use_explicit_period_dates():
    period_start, period_end = date(2025, 4, 1), date(2026, 3, 31)
    entity = Entity(id=1, name="Test Company", materiality_threshold=Decimal("0.00"))
    accounts = [
        LedgerAccount(id=1, entity_id=1, name="Cash", group_name="Cash-in-hand", normal_balance="debit"),
        LedgerAccount(id=2, entity_id=1, name="Capital", group_name="Capital Account", normal_balance="credit"),
        LedgerAccount(id=3, entity_id=1, name="Suspense", group_name="Suspense Account", normal_balance="any"),
    ]
    snapshots = [
        TrialBalanceSnapshot(entity_id=1, ledger_account_id=1, period_start=period_start, period_end=period_end, opening_balance=Decimal("0"), total_debits=Decimal("0"), total_credits=Decimal("100"), closing_balance=Decimal("-100")),
        TrialBalanceSnapshot(entity_id=1, ledger_account_id=2, period_start=period_start, period_end=period_end, opening_balance=Decimal("0"), total_debits=Decimal("100"), total_credits=Decimal("0"), closing_balance=Decimal("100")),
        TrialBalanceSnapshot(entity_id=1, ledger_account_id=3, period_start=period_start, period_end=period_end, opening_balance=Decimal("0"), total_debits=Decimal("10"), total_credits=Decimal("0"), closing_balance=Decimal("10")),
    ]

    exceptions = run_scrutiny(entity, accounts, snapshots, period_start, period_end)

    assert {exception.rule_name for exception in exceptions} == {"normal_balance_check", "trial_balance_balances", "negative_cash_balance", "suspense_account_nonzero", "tds_liability_check"}
    assert all(exception.period_start == period_start and exception.period_end == period_end for exception in exceptions)


def test_ledgers_without_a_known_side_are_reported_once_per_group():
    start, end = date(2025, 4, 1), date(2026, 3, 31)
    entity = Entity(id=1, name="Test Company", materiality_threshold=Decimal("1000000"))
    ledgers = [
        ("Small", "Loans 1", None, "-10"), ("Large", "Loans 1", None, "2500"), ("Other", "Loans 2", None, "5"), ("Loose", None, None, "1"),
        ("Nil", "Loans 1", None, "0"), ("Known", "Statutory", "credit", "-7"), ("Suspense", "Suspense Account", "any", "3"),
    ]
    accounts = [LedgerAccount(id=i, entity_id=1, name=name, group_name=group, normal_balance=side) for i, (name, group, side, _) in enumerate(ledgers, 1)]
    snapshots = [
        TrialBalanceSnapshot(entity_id=1, ledger_account_id=i, period_start=start, period_end=end, opening_balance=Decimal(closing), total_debits=Decimal("0"), total_credits=Decimal("0"), closing_balance=Decimal(closing))
        for i, (*_, closing) in enumerate(ledgers, 1)
    ]

    found = [e for e in run_scrutiny(entity, accounts, snapshots, start, end) if e.rule_name == "normal_side_unknown"]

    assert [(e.message.split(" were ")[0], e.account_refs) for e in found] == [
        ("1 ledger(s) with no group", [4]), ("2 ledger(s) under 'Loans 1'", [2, 1]), ("1 ledger(s) under 'Loans 2'", [3]),
    ]
    assert found[1].explanation == "Not checked: Large 2,500.00 Dr; Small 10.00 Cr."
    assert len({e.fingerprint for e in found}) == 3  # groups that differ only by a number stay separate findings


def test_engine_reexports_tds_liability_check():
    assert tds_liability_check is engine.tds_liability_check
    assert tds_liability_check is compliance_tds_liability_check


@pytest.mark.parametrize("pack, version", [
    (None, "core-v1"),
    ("unknown", "core-v1"),
    ("compliance_v1", "core-v1+compliance-v1"),
    ("manufacturing_v1", "core-v1+compliance-v1+manufacturing-v1"),
    ("forensic_v1", "core-v1+forensics-v1"),
])
def test_pack_contract(pack, version):
    start, end = date(2025, 4, 1), date(2026, 3, 31)
    entity = Entity(id=1, name="Example",
                    materiality_threshold=Decimal("100"))
    account = LedgerAccount(id=1, entity_id=1, name="Supplier",
                            group_name="Sundry Creditors", normal_balance="credit")
    snapshot = TrialBalanceSnapshot(
        entity_id=1, ledger_account_id=1, period_start=start, period_end=end,
        opening_balance=Decimal("-100"), closing_balance=Decimal("-100"),
        total_debits=Decimal("0"), total_credits=Decimal("0"),
    )
    findings = run_scrutiny(entity, [account], [snapshot], start, end, pack)
    names = [finding.rule_name for finding in findings]
    assert names.count("tds_liability_check") == 1
    assert set(names) == {"tds_liability_check", "trial_balance_balances"}
    assert rule_set_version(pack) == version
    repeated = run_scrutiny(entity, [account], [snapshot], start, end, pack)
    signature = lambda f: (f.rule_name, f.severity, f.message, f.period_start,
                           f.period_end, getattr(f, "variance", None))
    assert list(map(signature, findings)) == list(map(signature, repeated))


@pytest.mark.parametrize("pack", [None, "unknown", "compliance_v1", "manufacturing_v1"])
@pytest.mark.parametrize("gstin", [None, "", "arbitrary-unvalidated-value"])
def test_clean_pack_does_not_depend_on_gst(pack, gstin):
    start, end = date(2025, 4, 1), date(2026, 3, 31)
    entity = Entity(id=1, name="Example", gstin=gstin,
                    materiality_threshold=Decimal("100"))
    assert run_scrutiny(entity, [], [], start, end, pack) == []
    assert entity.gstin == gstin


@pytest.mark.parametrize("pack, expected_calls", [
    (None, 0), ("unknown", 0), ("compliance_v1", 1), ("manufacturing_v1", 1),
])
def test_compliance_dispatch_is_explicit(monkeypatch, pack, expected_calls):
    calls = []
    def record(tb, entries, settings):
        calls.append(tb)
        return []
    monkeypatch.setitem(rulepack.MECHANISMS, "sa570_going_concern", record)
    entity = Entity(id=1, name="Example", rule_pack="compliance_v1",
                    materiality_threshold=Decimal("100"))
    start, end = date(2025, 4, 1), date(2026, 3, 31)
    engine.run_scrutiny(entity, [], [], start, end, pack)
    assert len(calls) == expected_calls
    if calls:
        assert calls[0] == (entity, [], [], start, end)

def test_opening_balance_continuity_mismatch():
    period_start, period_end = date(2025, 4, 1), date(2026, 3, 31)
    prior_start, prior_end = date(2024, 4, 1), date(2025, 3, 31)
    
    entity = Entity(id=1, name="Continuity Test Company", materiality_threshold=Decimal("0.00"))
    accounts = [
        LedgerAccount(id=1, entity_id=1, name="Bank A", group_name="Bank Accounts", normal_balance="debit"),
    ]
    snapshots = [
        TrialBalanceSnapshot(
            entity_id=1, ledger_account_id=1,
            period_start=prior_start, period_end=prior_end,
            opening_balance=Decimal("0"), total_debits=Decimal("100"), total_credits=Decimal("0"),
            closing_balance=Decimal("100") # Prior year closing is 100
        ),
        TrialBalanceSnapshot(
            entity_id=1, ledger_account_id=1,
            period_start=period_start, period_end=period_end,
            opening_balance=Decimal("90"), # Deliberate mismatch: Current year opening is 90
            total_debits=Decimal("50"), total_credits=Decimal("0"),
            closing_balance=Decimal("140")
        ),
    ]

    exceptions = engine.check_opening_balance_continuity(entity, accounts, snapshots, period_start, period_end)
    
    assert len(exceptions) == 1
    assert exceptions[0].rule_name == "opening_balance_continuity"
    assert "opening balance (90) does not match prior period closing balance (100)" in exceptions[0].message


def _tb(accounts, balances):
    start, end = date(2025, 4, 1), date(2026, 3, 31)
    entity = Entity(id=1, name="Example", materiality_threshold=Decimal("100"))
    snaps = [TrialBalanceSnapshot(entity_id=1, ledger_account_id=a.id, period_start=start, period_end=end,
                                  opening_balance=Decimal(o), closing_balance=Decimal(c))
             for a, (o, c) in zip(accounts, balances)]
    return engine.trial_balance_balances(entity, accounts, snaps, start, end)


def test_trial_balance_ignores_tallys_computed_profit_and_loss_closing():
    cash = LedgerAccount(id=1, entity_id=1, name="Cash", group_name="Cash-in-Hand")
    sales = LedgerAccount(id=2, entity_id=1, name="Sales", group_name="Sales Accounts")
    pnl = LedgerAccount(id=3, entity_id=1, name="Profit & Loss A/c", group_name="Primary")
    # books balance; the P&L ledger closing is just the year's profit
    assert _tb([cash, sales, pnl], [("0", "100"), ("0", "-100"), ("0", "-100")]) == []
    # a real imbalance is still caught, and so is an opening on the P&L ledger that the others do not offset
    assert len(_tb([cash, sales, pnl], [("0", "100"), ("0", "-90"), ("0", "-100")])) == 1
    assert len(_tb([cash, sales, pnl], [("0", "100"), ("0", "-100"), ("-50", "-150")])) == 1


def test_trial_balance_counts_other_accounts_in_a_group_named_primary_in_full():
    cash = LedgerAccount(id=1, entity_id=1, name="Cash", group_name="Cash-in-Hand")
    other = LedgerAccount(id=2, entity_id=1, name="Suspense Reserve", group_name="Primary")
    assert _tb([cash, other], [("0", "100"), ("0", "-100")]) == []  # balanced: the old Primary-only check saw 100 here
    assert len(_tb([cash, other], [("0", "100"), ("0", "-90")])) == 1


def _scrutinise(name, path, side, closing, **ledger):
    """The findings on one ledger with this closing balance (debit positive)."""
    start, end = date(2025, 4, 1), date(2026, 3, 31)
    entity = Entity(id=1, name="Example", materiality_threshold=Decimal("1000000"))
    account = LedgerAccount(id=7, entity_id=1, name=name, group_name=path[0], group_path=[{"name": group} for group in path], normal_balance=side, **ledger)
    snapshot = TrialBalanceSnapshot(entity_id=1, ledger_account_id=7, period_start=start, period_end=end, opening_balance=Decimal("0"),
                                    total_debits=Decimal("0"), total_credits=Decimal("0"), closing_balance=Decimal(closing))
    return [e for e in run_scrutiny(entity, [account], [snapshot], start, end) if e.ledger_account_id == 7]


DUTIES = ["Duties & Taxes", "Current Liabilities"]


@pytest.mark.parametrize("name", ["Input CGST", "ITC IGST @18%", "SGST Input", "INPUT_CGST"])
def test_input_tax_under_duties_and_taxes_is_expected_in_debit(name):
    # The stored side is the group's credit, as every ledger imported before this rule carries.
    assert _scrutinise(name, DUTIES, "credit", "45000") == []

    [finding] = _scrutinise(name, DUTIES, "credit", "-45000")
    assert (finding.rule_name, finding.severity) == ("normal_balance_check", "error")
    assert finding.message == f"Account '{name}' has normal balance 'debit' but has a credit closing balance of 45000."


@pytest.mark.parametrize("name", ["Output CGST", "CGST", "TDS on Input Services", "Input/Output CGST", "Input CGST RCM Payable"])
def test_other_tax_ledgers_stay_expected_in_credit(name):
    assert _scrutinise(name, DUTIES, "credit", "-45000") == []
    [finding] = _scrutinise(name, DUTIES, "credit", "45000")
    assert finding.message == f"Account '{name}' has normal balance 'credit' but has a debit closing balance of 45000."


def test_a_name_like_input_tax_outside_duties_and_taxes_keeps_its_group_side():
    [finding] = _scrutinise("ITC Reversal Income", ["Indirect Incomes"], "credit", "10")
    assert "normal balance 'credit'" in finding.message


@pytest.mark.parametrize("name, path", [
    ("Office Rent Deposit", ["Deposits (Asset)", "Current Assets"]),
    ("Electricity Board", ["Deposits (Asset)", "Current Assets"]),
    ("Security Deposit - Warehouse", ["Loans & Advances (Asset)", "Current Assets"]),
])
def test_a_deposit_in_credit_asks_whether_it_was_received(name, path):
    assert _scrutinise(name, path, "debit", "75000") == []

    [finding] = _scrutinise(name, path, "debit", "-75000")
    assert (finding.rule_name, finding.severity) == ("deposit_credit_balance", "warning")
    assert finding.message == (f"Deposit account '{name}' has a credit closing balance of 75000.00. "
                               "Was this deposit received from the other party, or was it paid and posted to the wrong side?")
    assert "75,000.00 in credit" in finding.explanation
    action, documents = next_steps(finding)
    assert "received or paid" in action
    assert documents == ["Rent agreement or other agreement for the deposit", "Deposit receipt or bank proof", "Confirmation of the deposit from the other party"]


@pytest.mark.parametrize("name, path", [
    ("Fixed Deposit 101", ["Deposits (Asset)", "Current Assets"]),  # placed with a bank: nobody else paid it in
    ("Staff Loan", ["Loans & Advances (Asset)", "Current Assets"]),
])
def test_other_advances_in_credit_stay_on_the_general_rule(name, path):
    [finding] = _scrutinise(name, path, "debit", "-75000")
    assert (finding.rule_name, finding.severity) == ("normal_balance_check", "error")


def test_cash_in_credit_is_reported_once_by_the_cash_rule():
    assert [e.rule_name for e in _scrutinise("Petty Cash", ["Cash-in-hand", "Current Assets"], "debit", "-100")] == ["negative_cash_balance"]


@pytest.mark.parametrize("name, path, side, closing, rule, reason, found", [
    ("Office Rent", ["Indirect Expenses"], "debit", "-1500", "normal_balance_check", "under 'Indirect Expenses' normally close in debit", "1,500.00 in credit"),
    ("Input CGST", DUTIES, "credit", "-1500", "normal_balance_check", "Input tax is a credit to claim", "1,500.00 in credit"),
    ("Petty Cash", ["Cash-in-hand"], "debit", "-1500", "negative_cash_balance", "normally closes in debit", "1,500.00 in credit"),
    ("Suspense", ["Suspense A/c"], "any", "1500000", "suspense_account_nonzero", "should close at nil", "1,500,000.00 in debit"),
    ("City Bank Current", ["Bank Accounts"], "debit", "-1500", "current_account_credit_balance", "under 'Bank Accounts' it normally closes in debit", "1,500.00 in credit"),
    ("Supplier", ["Sundry Creditors"], "credit", "1500", "creditor_debit_balance", "under 'Sundry Creditors' normally close in credit", "1,500.00 in debit"),
    ("Customer", ["Sundry Debtors"], "debit", "-1500", "debtor_credit_balance", "under 'Sundry Debtors' normally close in debit", "1,500.00 in credit"),
])
def test_balance_rules_explain_the_expected_side_the_balance_and_what_to_check(name, path, side, closing, rule, reason, found):
    [finding] = _scrutinise(name, path, side, closing)
    assert finding.rule_name == rule
    assert reason in finding.explanation and f"'{name}' closes {found}. Check " in finding.explanation
    assert finding.explanation != finding.message
