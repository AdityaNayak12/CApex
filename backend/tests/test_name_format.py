"""Every check that knows a ledger or a group by its name compares it in one format (plain_name), whatever the spelling."""

from datetime import date
from decimal import Decimal
from itertools import combinations

import pytest
from test_forensic_rules import _balance_findings, entry, run_case
from test_rules_engine import _scrutinise

from app.ais.service import gst_ledger_ids, round_off_ledger_ids
from app.audit import tally_books
from app.db.models import Entity, LedgerAccount
from app.financials.notes import _sub_head
from app.ingestion.trial_balance import _heading_side
from app.payroll.ledgers import payroll_role
from app.rules.account_groups import (
    TALLY_GROUPS_NORMAL_BALANCES, _canonical_group, account_in_group, get_normal_balance, is_deposit_paid, is_input_tax, names_input_tax, plain_name,
)


def _ledger(name, group="Duties & Taxes"):
    return LedgerAccount(id=1, name=name, group_name=group, group_path=[{"name": group}])


def _forensics(name, group):
    """The forensic findings on one debit entry to a ledger whose group normally stands in credit."""
    row = entry(1, date(2025, 5, 1), amount="1800", account_name=name, account_group=group)
    row.lines[0].ledger_account.normal_balance = "credit"
    return run_case(Entity(id=1, name="Example", materiality_threshold=Decimal("100")), [row])


NOTE = {"rules": [{"head": "deposits", "contains": ["fixed deposit"]}, {"head": "taxes", "groups": ["Duties & Taxes"]}], "default": "other"}


# What each check answers for a name, and the spellings that must give that answer.
CHECKS = {
    "named as input tax": names_input_tax,
    "input tax": lambda name: is_input_tax(_ledger(name)),
    "trial balance accepts a debit": lambda name: not _scrutinise(name, ["Duties & Taxes"], "credit", "45000"),
    "forensics accept a debit": lambda name: not _balance_findings(_forensics(name, "Duties & Taxes")),
    "related party": lambda group: any(f.rule_name == "SA-550-RELATED-PARTY" for f in _forensics("Any", group)),
    "payroll, payable": lambda name: payroll_role(_ledger(name, "Current Liabilities")),
    "payroll, expense": lambda name: payroll_role(_ledger(name, "Indirect Expenses")),
    "payroll, own group": lambda name: payroll_role(_ledger(name, "Staff_Costs")),
    "deposit paid": lambda name: is_deposit_paid(_ledger(name, "Deposits (Asset)")),
    "side of a group": get_normal_balance,
    "side of a trial balance heading": _heading_side,
    "note sub-head, by name": lambda name: _sub_head(NOTE, {"key": "ledger:1", "name": name}, set(), set()),
    "note sub-head, by group": lambda group: _sub_head(NOTE, {"key": "ledger:1", "name": "Any"}, {group}, set()),
    "in Duties & Taxes": lambda group: account_in_group(_ledger("Any", group), "Duties & Taxes"),
    "in Sundry Creditors": lambda group: account_in_group(_ledger("Any", group), "Sundry Creditors"),
    "in Cash-in-hand": lambda group: account_in_group(_ledger("Any", group), "Cash-in-hand"),
    "GST ledger": lambda name: bool(gst_ledger_ids([_ledger(name)])),
    "input GST in the books": lambda name: bool(tally_books.classify([_ledger(name)]).gst_input),
    "round-off": lambda name: bool(round_off_ledger_ids([_ledger(name, "Indirect Expenses")])),
}
INPUT_TAX = ("Input CGST", "INPUT_CGST", "CGST_INPUT", "ITC_IGST", "InputCGST", "CGSTInput", "Input-SGST@9%", "InPut CGST")
OWED_TAX = ("OUTPUT_CGST", "OutPut CGST", "INPUT_CGST_PAYABLE", "InputCGSTPayable", "INPUT_TDS", "INPUT_TCS", "INPUT_OUTPUT_CGST", "CGST")
SPELLINGS = [
    ("named as input tax", True, INPUT_TAX),
    ("named as input tax", False, ("OUTPUT_CGST", "OutputCGST", "CGST_PAYABLE", "Inputs_Used")),
    ("input tax", True, INPUT_TAX),
    ("input tax", False, OWED_TAX),
    ("trial balance accepts a debit", True, INPUT_TAX),
    ("trial balance accepts a debit", False, OWED_TAX),
    ("forensics accept a debit", True, INPUT_TAX),
    ("forensics accept a debit", False, OWED_TAX),
    ("related party", True, ("Related Party Loans", "RELATED_PARTIES", "RelatedParty Loans", "Related-Party")),
    ("related party", False, ("Unrelated", "Parties")),
    ("payroll, payable", "pf_payable", ("PF Payable", "PF_PAYABLE", "PFPayable", "P.F. Payable", "E.P.F._PAYABLE", "EPFO_DUES", "PROVIDENT_FUND")),
    ("payroll, payable", "esi_payable", ("ESI Payable", "ESI_Payable", "ESIPayable", "E.S.I.C.", "Employees' State Insurance", "Employees’ State Insurance", "EMPLOYEES_STATE_INSURANCE")),
    ("payroll, payable", None, ("PPF_ACCOUNT", "Packing & Forwarding P&F", "TDS_PAYABLE", "Design_Dues", "SALARY_PAYABLE")),
    ("payroll, expense", "salary", ("Salary Expenses", "SALARY_EXPENSES", "SalaryExpenses", "STAFF_WAGES", "Bonus_Paid")),
    ("payroll, expense", "pf_expense", ("PF_CONTRIBUTION", "Employer's P.F.")),
    ("payroll, expense", None, ("CONTRACT_WAGES", "TDS_ON_SALARY", "PF_ADVANCE", "P&F Charges")),
    ("payroll, own group", "pf_payable", ("PF_PAYABLE", "PF_DUES")),
    ("payroll, own group", "salary", ("SALARY_EXPENSES",)),
    ("deposit paid", True, ("Rent Deposit", "RENT_DEPOSIT", "ElectricityDeposit")),
    ("deposit paid", False, ("Fixed Deposit SBI", "FIXED_DEPOSIT_SBI", "FixedDeposit SBI", "Fixed-Deposit", "FDR_SBI", "FDRs with SBI")),
    ("side of a group", "credit", ("Duties & Taxes", "Duties and Taxes", "Duties_&_Taxes", "DUTIES&TAXES", "Sundry_Creditors", "SundryCreditors")),
    ("side of a group", "debit", ("Cash in Hand", "CASH_IN_HAND", "SUNDRY_DEBTORS", "Loans and Advances (Asset)", "Deposits - Asset")),
    ("side of a trial balance heading", "credit", ("DUTIES_&_TAXES", "SUNDRY_CREDITORS")),
    ("side of a trial balance heading", "debit", ("BANK_ACCOUNTS", "CASH IN HAND")),
    ("note sub-head, by name", "deposits", ("Fixed Deposit SBI", "FIXED_DEPOSIT_SBI", "FixedDeposit SBI", "Fixed-Deposit")),
    ("note sub-head, by name", "other", ("FIXED_ASSETS", "Unfixed Deposits")),
    ("note sub-head, by group", "taxes", ("duties & taxes", "duties_&_taxes", "duties and taxes")),
    ("in Duties & Taxes", True, ("Duties & Taxes", "Duties and Taxes", "Duties_&_Taxes", "duties  &  taxes")),
    ("in Duties & Taxes", False, ("Duties", "Taxes", "Rates & Taxes", "Duties & Taxes Paid")),
    ("in Sundry Creditors", True, ("Sundry_Creditors", "SUNDRY-CREDITORS", "SunDry Creditors")),
    ("in Sundry Creditors", False, ("Sundry_Debtors", "Creditors")),
    ("in Cash-in-hand", True, ("Cash in Hand", "CASH_IN_HAND")),
    ("GST ledger", True, (*INPUT_TAX, "OUTPUT_CGST", "OutputSGST", "GST_CESS")),
    ("GST ledger", False, ("INPUT_TDS", "TDS_PAYABLE")),
    ("input GST in the books", True, INPUT_TAX),
    ("input GST in the books", False, ("OUTPUT_CGST", "OutputCGST", "CGST", "INPUT_TDS")),
    ("round-off", True, ("ROUND_OFF", "RoundOff", "Short & Excess", "SHORT_&_EXCESS")),
]


@pytest.mark.parametrize("check, expected, name", [(check, expected, name) for check, expected, names in SPELLINGS for name in names])
def test_a_name_is_recognised_in_every_spelling(check, expected, name):
    assert CHECKS[check](name) == expected


def test_two_tally_groups_never_become_the_same_name():
    aliases = {frozenset(pair) for pair in (("Suspense Account", "Suspense A/c"), ("Direct Income", "Direct Incomes"), ("Indirect Income", "Indirect Incomes"))}
    same = {frozenset(pair) for pair in combinations(TALLY_GROUPS_NORMAL_BALANCES, 2) if _canonical_group(pair[0]) == _canonical_group(pair[1])}
    assert same == aliases
    assert len({plain_name(group) for group in TALLY_GROUPS_NORMAL_BALANCES}) == len(TALLY_GROUPS_NORMAL_BALANCES)


def test_a_respelt_group_name_counts_only_without_tallys_reserved_names():
    renamed = LedgerAccount(name="Any", group_name="Sundry_Creditors", group_path=[{"name": "Sundry_Creditors", "reserved_name": "Current Assets"}])
    assert not account_in_group(renamed, "Sundry Creditors")
    assert account_in_group(renamed, "Current Assets")
    assert (renamed.group_name, renamed.group_path[0]["name"]) == ("Sundry_Creditors", "Sundry_Creditors")  # compared, never rewritten


def test_a_group_name_in_another_script_matches_no_tally_group():
    assert not account_in_group(_ledger("Any", "बैंक"), *TALLY_GROUPS_NORMAL_BALANCES)
