from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.db.models import Entity, JournalEntry, JournalLine, LedgerAccount, TrialBalanceSnapshot
from app.audit.findings import finding_fingerprint
from app.rules.engine import run_scrutiny
from app.rules.forensics import run_forensic_checks


START = date(2025, 4, 1)
END = date(2026, 3, 31)


def entry(number, when, *, amount="100", narration="Office supplies", kind="invoice", text=None,
          reference=None, document_date=None, account_name="Expense", account_group="Expenses",
          side="debit", user="alice", account_id=1):
    account = LedgerAccount(id=account_id, entity_id=1, name=account_name, group_name=account_group, normal_balance="debit")
    line = JournalLine(id=number, journal_entry_id=number, ledger_account_id=account_id,
                       source_row_number=1, amount=Decimal(amount), side=side, text=text,
                       reference=reference, ledger_account=account)
    return JournalEntry(id=number, entity_id=1, import_batch_id=1,
                        source_document_id=f"DOC-{number}", posting_date=when,
                        document_date=document_date, document_type=kind,
                        narration=narration, lines=[line])


@pytest.fixture
def entity():
    return Entity(id=1, name="Example", materiality_threshold=Decimal("100"))


def run_case(entity, entries, settings=None):
    return run_forensic_checks(entity, entries, START, END, settings or {})


@pytest.mark.parametrize(
    "fixture_name,rule_id",
    [
        ("duplicate", "FOR-DUPLICATE"),
        ("round", "FOR-ROUND"),
        ("manual", "FOR-MANUAL"),
        ("period_end", "FOR-PERIOD-END"),
        ("backdated", "FOR-BACKDATED"),
        ("weekend", "FOR-WEEKEND"),
        ("missing_text", "FOR-MISSING-TEXT"),
        ("reversal", "FOR-REVERSAL"),
    ],
)
def test_forensic_rule_is_reproducible(entity, fixture_name, rule_id):
    cases = {
        "duplicate": [entry(1, date(2025, 5, 1)), entry(2, date(2025, 5, 1))],
        "round": [entry(1, date(2025, 5, 1), amount="1000")],
        "manual": [entry(1, date(2025, 5, 1), kind="manual")],
        "period_end": [entry(1, END)],
        "backdated": [entry(1, date(2025, 5, 1), document_date=date(2025, 3, 1))],
        "weekend": [entry(1, date(2025, 5, 3))],
        "missing_text": [entry(1, date(2025, 5, 1), narration=None, text=None, reference=None)],
        "reversal": [entry(1, date(2025, 5, 1), kind="reversal")],
    }
    first = run_case(entity, cases[fixture_name], {"period_end_days": 3, "backdated_days": 30})
    second = run_case(entity, cases[fixture_name], {"period_end_days": 3, "backdated_days": 30})
    assert rule_id in {row.rule_name for row in first}
    assert [row.fingerprint for row in first] == [row.fingerprint for row in second]


def test_near_duplicate_requires_exactly_one_normalized_field_difference(entity):
    first = entry(1, date(2025, 5, 1), narration="Pay rent May")
    one_difference = entry(2, date(2025, 5, 1), narration="Pay rent June")
    two_differences = entry(3, date(2025, 5, 2), narration="Pay rent June", account_id=2)
    findings = run_case(entity, [first, one_difference, two_differences])
    assert sum(row.rule_name == "FOR-NEAR-DUPLICATE" for row in findings) == 1


def test_findings_carry_source_and_reproducibility_metadata(entity):
    finding = run_case(entity, [entry(1, date(2025, 5, 1), kind="manual")])[0]
    assert finding.rule_name.startswith("FOR-")
    assert finding.fingerprint and len(finding.fingerprint) == 64
    assert finding.entity_id == entity.id
    assert finding.journal_entry_id == 1
    assert finding.explanation
    assert finding.suggested_action
    assert finding.source_reference["source_document_id"] == "DOC-1"


def test_balanced_journal_amount_uses_one_side(entity):
    debit = entry(1, date(2025, 5, 1), amount="500", account_id=1)
    credit = entry(2, date(2025, 5, 1), amount="500", account_id=2, side="credit")
    debit.narration = credit.narration = "Balanced posting"
    debit.lines.append(credit.lines[0])
    debit.lines[1].journal_entry_id = debit.id
    findings = run_case(entity, [debit], {"round_value_min": "1000", "round_value_divisor": "1000"})
    assert "FOR-ROUND" not in {row.rule_name for row in findings}


def test_forensic_fingerprint_keeps_journal_identity(entity):
    first = run_case(entity, [entry(1, date(2025, 5, 1), kind="manual")])[0]
    second = run_case(entity, [entry(2, date(2025, 5, 1), kind="manual")])[0]
    first.fingerprint = finding_fingerprint(first)
    second.fingerprint = finding_fingerprint(second)
    assert first.fingerprint != second.fingerprint

    first.message = "Entry amount 200.00 is manual."
    second.message = "Entry amount 300.00 is manual."
    assert finding_fingerprint(first) != finding_fingerprint(second)


BALANCE_RULES = {"FOR-NEGATIVE-BALANCE", "FOR-ABNORMAL-BALANCE"}
TRIAL_BALANCE_RULES = {
    "normal_balance_check", "normal_side_unknown", "current_account_credit_balance", "creditor_debit_balance", "debtor_credit_balance",
}


def _balance_findings(findings):
    return [(f.rule_name, f.message) for f in findings if f.rule_name in BALANCE_RULES]


def test_signed_credit_line_drives_negative_debit_balance(entity):
    row = entry(1, date(2025, 5, 1), amount="200", side="credit")
    row.lines[0].amount = Decimal("-200")
    assert _balance_findings(run_case(entity, [row])) == [
        ("FOR-NEGATIVE-BALANCE", "Account 'Expense' has a credit balance of 200.00, but a debit balance is expected."),
    ]


def test_credit_balance_on_credit_normal_account_is_not_flagged(entity):
    row = entry(1, date(2025, 5, 1), amount="45000", side="credit", account_name="Sales Account")
    row.lines[0].ledger_account.normal_balance = "credit"
    assert _balance_findings(run_case(entity, [row])) == []


def test_debit_balance_on_credit_normal_account_is_flagged_once(entity):
    row = entry(1, date(2025, 5, 1), amount="45000", account_name="Sales Account")
    row.lines[0].ledger_account.normal_balance = "credit"
    assert _balance_findings(run_case(entity, [row])) == [
        ("FOR-ABNORMAL-BALANCE", "Account 'Sales Account' has a debit balance of 45000.00, but a credit balance is expected."),
    ]


def test_credit_balance_is_flagged_once_when_the_normal_side_is_unknown(entity):
    row = entry(1, date(2025, 5, 1), amount="2500", side="credit", account_name="Welfare fund")
    row.lines[0].ledger_account.normal_balance = None
    assert _balance_findings(run_case(entity, [row])) == [
        ("FOR-NEGATIVE-BALANCE", "Account 'Welfare fund' has a credit balance of 2500.00 and its normal side is not known."),
    ]


@pytest.mark.parametrize("name, flagged", [
    ("Input CGST", False), ("ITC IGST", False), ("SGST Input 9%", False), ("Input Tax Credit", False),
    ("Input Material Advance", False),  # is_input_tax decides, as in the trial balance rules
    ("Output CGST", True), ("GST Payable", True), ("CGST", True), ("Input TDS", True),
])
def test_an_input_gst_ledger_may_have_a_debit_balance(entity, name, flagged):
    row = entry(1, date(2025, 5, 1), amount="1800", account_name=name, account_group="Duties & Taxes")
    row.lines[0].ledger_account.normal_balance = "credit"
    assert bool(_balance_findings(run_case(entity, [row]))) is flagged


def test_an_input_gst_line_without_its_ledger_may_have_a_debit_balance(entity):
    row = entry(1, date(2025, 5, 1), amount="1800")
    [line] = row.lines
    line.ledger_account, line.account_name, line.account_group, line.normal_balance = None, "Input CGST", "Duties & Taxes", "credit"
    assert _balance_findings(run_case(entity, [row])) == []
    line.account_name = "Output CGST"
    assert len(_balance_findings(run_case(entity, [row]))) == 1


@pytest.mark.parametrize("closing", ["20000", "-5000"])
def test_a_ledger_in_the_trial_balance_is_left_to_the_trial_balance_rules(entity, closing):
    collected = entry(1, date(2025, 5, 1), amount="80000", side="credit", account_name="Debtor")
    findings = run_forensic_checks(entity, [collected], START, END, {}, closing_balances={1: Decimal(closing)})
    assert _balance_findings(findings) == []


@pytest.mark.parametrize("name, group, normal, closing, expected", [
    ("Rent", "Indirect Expenses", "debit", "-75000", "normal_balance_check"),
    ("Consulting income", "Indirect Incomes", "credit", "75000", "normal_balance_check"),
    ("Welfare fund", "Own group", None, "-75000", "normal_side_unknown"),
    ("Supplier A", "Sundry Creditors", "credit", "75000", "creditor_debit_balance"),
    ("Customer A", "Sundry Debtors", "debit", "-75000", "debtor_credit_balance"),
    ("Bank current account", "Bank Accounts", "debit", "-75000", "current_account_credit_balance"),
])
def test_one_wrong_side_balance_gives_one_finding_across_both_rule_sets(entity, name, group, normal, closing, expected):
    side = "credit" if closing.startswith("-") else "debit"
    row = entry(1, date(2025, 5, 1), amount="75000", side=side, account_name=name, account_group=group)
    account = row.lines[0].ledger_account
    account.normal_balance = normal
    snapshot = TrialBalanceSnapshot(
        entity_id=1, ledger_account_id=1, ledger_account=account, period_start=START, period_end=END, opening_balance=Decimal("0"),
        closing_balance=Decimal(closing), total_debits=Decimal("0"), total_credits=Decimal("0"),
    )
    judged = run_scrutiny(entity, [account], [snapshot], START, END, "forensic_v1", entries=[row], settings={})
    assert [f.rule_name for f in judged if f.rule_name in BALANCE_RULES | TRIAL_BALANCE_RULES] == [expected]
    no_row = run_scrutiny(entity, [account], [], START, END, "forensic_v1", entries=[row], settings={})
    assert len([f for f in no_row if f.rule_name in BALANCE_RULES | TRIAL_BALANCE_RULES]) == 1


def test_period_end_window_includes_configured_boundary(entity):
    row = entry(1, END - timedelta(days=3))
    rules = {finding.rule_name for finding in run_case(entity, [row], {"period_end_days": 3})}
    assert "FOR-PERIOD-END" in rules


def test_balanced_reversal_matches_inverted_side_multiset(entity):
    left = entry(1, date(2025, 5, 1), amount="100", narration="Original", account_id=1, side="debit")
    left_account = LedgerAccount(id=2, entity_id=1, name="Revenue", group_name="Income", normal_balance="credit")
    left.lines.append(JournalLine(id=11, journal_entry_id=1, ledger_account_id=2, source_row_number=2, amount=Decimal("100"), side="credit", ledger_account=left_account))
    right = entry(2, date(2025, 5, 2), amount="100", narration="Reversal", account_id=1, side="credit")
    right_account = LedgerAccount(id=2, entity_id=1, name="Revenue", group_name="Income", normal_balance="credit")
    right.lines.append(JournalLine(id=12, journal_entry_id=2, ledger_account_id=2, source_row_number=2, amount=Decimal("100"), side="debit", ledger_account=right_account))
    rules = {finding.rule_name for finding in run_case(entity, [left, right])}
    assert "FOR-REVERSAL" in rules


def test_reversal_rejects_same_totals_with_different_account_amounts(entity):
    left = entry(1, date(2025, 5, 1), amount="70", narration="Original", account_id=1, side="debit")
    left_account = LedgerAccount(id=2, entity_id=1, name="Revenue", group_name="Income", normal_balance="credit")
    left.lines.append(JournalLine(id=11, journal_entry_id=1, ledger_account_id=2, source_row_number=2, amount=Decimal("30"), side="credit", ledger_account=left_account))
    right = entry(2, date(2025, 5, 2), amount="30", narration="Counter-entry", account_id=1, side="credit")
    right_account = LedgerAccount(id=2, entity_id=1, name="Revenue", group_name="Income", normal_balance="credit")
    right.lines.append(JournalLine(id=12, journal_entry_id=2, ledger_account_id=2, source_row_number=2, amount=Decimal("70"), side="debit", ledger_account=right_account))
    rules = {finding.rule_name for finding in run_case(entity, [left, right])}
    assert "FOR-REVERSAL" not in rules


def test_account_concentration_uses_total_line_movement(entity):
    rows = []
    for number in range(1, 4):
        row = entry(number, date(2025, 5, number), amount="100", narration=f"Posting {number}", account_id=1, side="debit")
        counterpart = LedgerAccount(id=2, entity_id=1, name="Revenue", group_name="Income", normal_balance="credit")
        row.lines.append(JournalLine(id=number + 10, journal_entry_id=number, ledger_account_id=2, source_row_number=2, amount=Decimal("100"), side="credit", ledger_account=counterpart))
        rows.append(row)
    rules = {finding.rule_name for finding in run_case(entity, rows, {"account_concentration_share": "0.75"})}
    assert "FOR-ACCOUNT-CONCENTRATION" not in rules


def test_concentration_and_movement_name_the_ledger_not_its_id(entity):
    rows = [entry(number, date(2025, 5, number), amount="50000", account_name="Freight outward", account_id=5) for number in (1, 2, 6)]
    found = {f.rule_name: f for f in run_case(entity, rows)}
    for rule in ("FOR-ACCOUNT-CONCENTRATION", "FOR-UNUSUAL-MOVEMENT"):
        assert found[rule].message.startswith("Account 'Freight outward' ")
        assert str(found[rule].ledger_account_id) == "5"


def _near_duplicates(findings):
    return [row for row in findings if row.rule_name == "FOR-NEAR-DUPLICATE"]


def test_near_duplicate_ignores_entries_that_only_share_a_blank_narration(entity):
    # Same day and accounts, no narration, very different amounts: nothing matches except emptiness.
    rows = [entry(1, date(2025, 5, 1), amount="1200", narration=None),
            entry(2, date(2025, 5, 1), amount="78000", narration=None)]
    assert _near_duplicates(run_case(entity, rows)) == []


def test_near_duplicate_on_amount_needs_the_amounts_to_be_close(entity):
    close = [entry(1, date(2025, 5, 1), amount="1000.00"), entry(2, date(2025, 5, 1), amount="1005.00")]
    far = [entry(1, date(2025, 5, 1), amount="1000.00"), entry(2, date(2025, 5, 1), amount="1200.00")]
    assert len(_near_duplicates(run_case(entity, close))) == 1
    assert _near_duplicates(run_case(entity, far)) == []
    # The tolerance is a setting: 25% makes the 1000 / 1200 pair a near duplicate.
    assert len(_near_duplicates(run_case(entity, far, {"near_duplicate_amount_tolerance": "0.25"}))) == 1


def test_near_duplicate_blank_narration_against_text_still_counts(entity):
    rows = [entry(1, date(2025, 5, 1), narration=None), entry(2, date(2025, 5, 1), narration="Office supplies")]
    assert len(_near_duplicates(run_case(entity, rows))) == 1


def test_near_duplicate_on_date_or_accounts_is_unchanged_when_narration_exists(entity):
    later = [entry(1, date(2025, 5, 1)), entry(2, date(2025, 5, 2))]
    other_account = [entry(1, date(2025, 5, 1)), entry(2, date(2025, 5, 1), account_id=2)]
    assert len(_near_duplicates(run_case(entity, later))) == 1
    assert len(_near_duplicates(run_case(entity, other_account))) == 1


def _missing(findings):
    return [row for row in findings if row.rule_name == "FOR-MISSING-TEXT"]


def test_missing_text_is_one_summary_finding_with_the_full_count(entity):
    rows = [entry(n, date(2025, 5, 1) + timedelta(days=n), narration=None, amount=str(100 + n)) for n in range(1, 4)]
    rows.append(entry(4, date(2025, 5, 10), narration="Has text", amount="500"))
    found = _missing(run_case(entity, rows))
    assert len(found) == 1
    assert "3 of 4 entries" in found[0].message
    assert sorted(found[0].journal_refs) == [1, 2, 3]
    assert found[0].journal_entry_id == 1


def test_missing_text_single_entry_keeps_the_per_entry_message(entity):
    found = _missing(run_case(entity, [entry(1, date(2025, 5, 1), narration=None)]))
    assert [row.message for row in found] == ["Entry has no narration, line text, or source reference."]


def test_missing_text_summary_caps_linked_entries_and_keeps_a_stable_fingerprint(entity):
    many = [entry(n, date(2025, 5, 1), narration=None, amount=str(10 + n)) for n in range(1, 31)]
    few = many[:5]
    found_many = _missing(run_case(entity, many))
    found_few = _missing(run_case(entity, few))
    assert len(found_many) == 1 and "30 of 30" in found_many[0].message
    assert len(found_many[0].journal_refs) == 20
    # Same entity and period: the identity does not change with the number of affected entries.
    assert found_many[0].fingerprint == found_few[0].fingerprint
    assert found_many[0].fingerprint == _missing(run_case(entity, many))[0].fingerprint


def test_missing_text_ignores_entries_with_line_text_or_reference(entity):
    rows = [entry(1, date(2025, 5, 1), narration=None, text="Rent May"), entry(2, date(2025, 5, 2), narration=None, reference="INV-9")]
    assert _missing(run_case(entity, rows)) == []


def test_every_forensic_finding_explains_itself_beyond_its_message(entity):
    """The finding page shows the explanation next to the message, and the client's correction list shows it alone."""
    rows = [
        entry(1, date(2025, 5, 1)), entry(2, date(2025, 5, 1)), entry(3, date(2025, 5, 2)),
        entry(4, date(2025, 7, 1), amount="340", account_id=2, narration="Freight"),
        entry(5, date(2025, 7, 3), amount="340", account_id=2, narration="Freight back", side="credit"),
        entry(6, date(2025, 8, 5), amount="200000", kind="journal"), entry(7, date(2025, 8, 6), amount="200001"),
        entry(8, date(2025, 8, 7), amount="200002"), entry(9, date(2026, 3, 30), amount="77", kind="memo"),
        entry(10, date(2025, 9, 10), amount="81", document_date=date(2025, 3, 1)), entry(11, date(2026, 4, 6), amount="82"),
        entry(12, date(2025, 5, 3), amount="83"), entry(13, date(2025, 9, 11), amount="84", narration="Reversal of JV"),
        entry(14, date(2025, 9, 15), amount="86", account_id=3, account_name="Suspense"), entry(15, date(2025, 9, 16), amount="87", narration=None),
        entry(16, date(2025, 9, 17), amount="1500", account_id=4, account_name="Director loan", account_group="Related Party"),
        entry(17, date(2025, 9, 18), amount="913", account_id=5, account_name="Rent", side="credit"),
        entry(18, date(2025, 9, 19), amount="914", account_id=6, account_name="Capital"),
        entry(19, date(2025, 9, 22), amount="915", account_id=7, account_name="Welfare fund", side="credit"),
    ]
    rows[17].lines[0].ledger_account.normal_balance = "credit"
    rows[18].lines[0].ledger_account.normal_balance = None
    for row in rows[5:8]:
        row.lines[0].source_metadata = {"created_by": "asha"}
    findings = run_case(entity, rows)
    assert {f.rule_name for f in findings} == {
        "FOR-DUPLICATE", "FOR-NEAR-DUPLICATE", "FOR-REVERSAL", "FOR-ROUND", "FOR-MANUAL", "FOR-PERIOD-END", "FOR-BACKDATED", "FOR-WEEKEND",
        "FOR-VOUCHER-TYPE", "FOR-SUSPENSE", "FOR-MISSING-TEXT", "SA-550-RELATED-PARTY", "FOR-HIGH-VALUE", "FOR-USER-CONCENTRATION",
        "FOR-ACCOUNT-CONCENTRATION", "FOR-UNUSUAL-MOVEMENT", "FOR-NEGATIVE-BALANCE", "FOR-ABNORMAL-BALANCE",
    }
    for finding in findings:
        assert finding.message not in finding.explanation, finding.rule_name
        assert finding.suggested_action not in finding.explanation, finding.rule_name
        assert "signed" not in f"{finding.message} {finding.explanation} {finding.suggested_action}", finding.rule_name
    text = {(f.rule_name, f.journal_entry_id): f.explanation for f in findings}
    assert "document DOC-1 dated 1 May 2025" in text["FOR-DUPLICATE", 2]
    assert "within 3 days of the period end on 31 Mar 2026" in text["FOR-PERIOD-END", 9]
    assert "dated 1 Mar 2025, 193 days before the posting date" in text["FOR-BACKDATED", 10]
    assert "posted on 6 Apr 2026, after the period ends" in text["FOR-BACKDATED", 11]
    assert "Saturday, 3 May 2025" in text["FOR-WEEKEND", 12]
    assert "leaves out any opening balance" in text["FOR-NEGATIVE-BALANCE", 17]


def test_a_generated_document_id_is_not_shown_as_a_document_number(entity):
    rows = [entry(1, date(2025, 5, 1)), entry(2, date(2025, 5, 1))]
    rows[0].source_document_id = "generated:" + "0" * 64
    found = next(f for f in run_case(entity, rows) if f.rule_name == "FOR-DUPLICATE")
    assert "as the entry dated 1 May 2025." in found.explanation
    rows[0].lines[0].source_metadata = {"tally_voucher_number": "PUR/12"}
    found = next(f for f in run_case(entity, rows) if f.rule_name == "FOR-DUPLICATE")
    assert "as document PUR/12 dated 1 May 2025." in found.explanation
