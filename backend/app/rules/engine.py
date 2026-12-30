import hashlib
import logging
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import List

from app.audit.findings import finding_fingerprint
from app.db.models import AuditException, Entity, LedgerAccount, TrialBalanceSnapshot
from app.rules.account_groups import TALLY_PNL_LEDGER, TALLY_ROOT_GROUP, account_in_group, is_deposit_paid, is_input_tax
from app.rules.compliance import tds_liability_check
from app.rules.rulepack import MECHANISMS, RulePack, get_pack

logger = logging.getLogger(__name__)

CORE_RULE_SET_VERSION = "core-v1"
_LISTED_LEDGERS = 50
_ROUNDING = Decimal("1.00")


def rule_set_version(rule_pack: str | RulePack | None) -> str:
    pack = get_pack(rule_pack)
    return "+".join((CORE_RULE_SET_VERSION,) + (pack.version_tags if pack else ()))


def _wrong_side_message(account: LedgerAccount, expected: str, closing: Decimal) -> str:
    return f"Account '{account.name}' has normal balance '{expected}' but has a {'credit' if closing < 0 else 'debit'} closing balance of {abs(closing)}."


def _closes(account: LedgerAccount, closing: Decimal) -> str:
    return f"'{account.name}' closes {abs(closing):,.2f} in {'credit' if closing < 0 else 'debit'}."


def _normal_side_explanation(account: LedgerAccount, expected: str, closing: Decimal) -> str:
    if is_input_tax(account):
        why = "Input tax is a credit to claim, so it normally closes in debit even though it sits under 'Duties & Taxes'."
        verify = "Check for credit used or reversed beyond what was booked, or output tax posted to this ledger."
    else:
        why = f"Ledgers under '{account.group_name}' normally close in {expected}." if account.group_name else f"This ledger normally closes in {expected}."
        verify = "Check for an entry posted to the wrong side, or a ledger filed under the wrong group."
    return f"{why} {_closes(account, closing)} {verify}"


def check_normal_balance(entity: Entity, accounts: List[LedgerAccount], snapshots: List[TrialBalanceSnapshot], period_start: date, period_end: date) -> List[AuditException]:
    snapshots_by_account = {s.ledger_account_id: s for s in snapshots if s.entity_id == entity.id and s.period_start == period_start}
    exceptions = []
    for account in accounts:
        snapshot = snapshots_by_account.get(account.id)
        if not snapshot:
            continue
        if not account.normal_balance:
            logger.warning("Skipping normal balance check for account %s: no normal balance recorded", account.id)
            continue
        if account.normal_balance.lower() == "any":
            continue
            
        if account_in_group(account, "Sundry Creditors"):
            continue
        if account_in_group(account, "Sundry Debtors"):
            continue
        if account_in_group(account, "Bank Accounts") and "current" in account.name.lower():
            continue
        # negative_cash_balance and deposit_credit_balance raise exactly these.
        if snapshot.closing_balance < 0 and (account_in_group(account, "Cash-in-hand") or is_deposit_paid(account)):
            continue

        # Decided here and not only at import: ledgers already imported carry the credit side of Duties & Taxes.
        expected = "debit" if is_input_tax(account) else account.normal_balance.lower()
        if (expected == "debit" and snapshot.closing_balance < 0) or (expected == "credit" and snapshot.closing_balance > 0):
            variance = abs(snapshot.closing_balance)
            exception = AuditException(entity_id=entity.id, period_start=period_start, period_end=period_end, rule_name="normal_balance_check", ledger_account_id=account.id, severity="error", message=_wrong_side_message(account, expected, snapshot.closing_balance), explanation=_normal_side_explanation(account, expected, snapshot.closing_balance))
            exception.variance = variance
            exceptions.append(exception)
    return exceptions


def normal_side_unknown(entity: Entity, accounts: List[LedgerAccount], snapshots: List[TrialBalanceSnapshot], period_start: date, period_end: date) -> List[AuditException]:
    """One finding per group of ledgers check_normal_balance had to skip, so a skipped check is never silent."""
    closing = {s.ledger_account_id: s.closing_balance for s in snapshots if s.entity_id == entity.id and s.period_start == period_start}
    skipped = defaultdict(list)
    for account in accounts:
        if closing.get(account.id) and not account.normal_balance:
            skipped[account.group_name or ""].append(account)
    exceptions = []
    for group, members in sorted(skipped.items()):
        members.sort(key=lambda account: -abs(closing[account.id]))
        listed = "; ".join(f"{account.name} {abs(closing[account.id]):,.2f} {'Cr' if closing[account.id] < 0 else 'Dr'}" for account in members[:_LISTED_LEDGERS])
        more = f"; and {len(members) - _LISTED_LEDGERS} more" if len(members) > _LISTED_LEDGERS else ""
        place = f"under '{group}'" if group else "with no group"
        exceptions.append(AuditException(
            entity_id=entity.id, period_start=period_start, period_end=period_end, rule_name="normal_side_unknown", severity="warning",
            message=f"{len(members)} ledger(s) {place} were not checked for a balance on the wrong side, because their normal side is not known.",
            explanation=f"Not checked: {listed}{more}.",
            account_refs=[account.id for account in members],
            # The default fingerprint drops digits, which would merge 'Loans 1' with 'Loans 2'.
            fingerprint=hashlib.sha256(f"normal_side_unknown|{entity.id}|{group}".encode()).hexdigest(),
        ))
    return exceptions


def check_opening_balance_continuity(entity: Entity, accounts: List[LedgerAccount], snapshots: List[TrialBalanceSnapshot], period_start: date, period_end: date) -> List[AuditException]:
    balance_sheet_groups = {"Capital Account", "Fixed Assets", "Investments", "Current Assets", "Sundry Debtors", "Cash-in-hand", "Bank Accounts", "Stock-in-hand", "Loans & Advances (Asset)", "Current Liabilities", "Sundry Creditors", "Duties & Taxes", "Provisions", "Secured Loans", "Unsecured Loans", "Loans (Liability)", "Reserves & Surplus"}
    account_names = {account.id: account.name for account in accounts}
    current, prior = {}, {}
    for snapshot in snapshots:
        name = snapshot.ledger_account.name if snapshot.ledger_account else account_names.get(snapshot.ledger_account_id)
        if not name:
            continue
        if snapshot.period_start == period_start:
            current[name] = snapshot
        elif snapshot.period_end <= period_start and (name not in prior or snapshot.period_end > prior[name].period_end):
            prior[name] = snapshot
    exceptions = []
    for account in accounts:
        if not account_in_group(account, *balance_sheet_groups) or account.name not in current or account.name not in prior:
            continue
        opening, closing = current[account.name].opening_balance, prior[account.name].closing_balance
        if opening != closing:
            variance = abs(opening - closing)
            exception = AuditException(entity_id=entity.id, period_start=period_start, period_end=period_end, rule_name="opening_balance_continuity", ledger_account_id=account.id, severity="error", message=f"Account '{account.name}' opening balance ({opening}) does not match prior period closing balance ({closing}). Variance: {variance}.")
            exception.variance = variance
            exception.apply_materiality = True
            exceptions.append(exception)
    return exceptions


def trial_balance_balances(entity: Entity, accounts: List[LedgerAccount], snapshots: List[TrialBalanceSnapshot], period_start: date, period_end: date) -> List[AuditException]:
    current = [s for s in snapshots if s.entity_id == entity.id and s.period_start == period_start]
    # Tally computes the closing of its reserved "Profit & Loss A/c" from current-year profit and no voucher
    # posts it, so only its opening belongs in the sum. Any other account, even one in a group named Primary, counts in full.
    root_ids = {a.id for a in accounts if a.group_name == TALLY_ROOT_GROUP and a.name == TALLY_PNL_LEDGER}
    variance = abs(sum((s.opening_balance if s.ledger_account_id in root_ids else s.closing_balance for s in current), Decimal("0.00")))
    if not current or not variance:
        return []
    exception = AuditException(entity_id=entity.id, period_start=period_start, period_end=period_end, rule_name="trial_balance_balances", severity="error", message=f"Trial balance does not balance: net variance of {variance:.2f} across {len(current)} accounts.")
    exception.variance = variance
    exception.apply_materiality = True
    return [exception]


def _excess(total: Decimal) -> str:
    return f"{'debits' if total > 0 else 'credits'} are higher by {abs(total):,.2f}" if total else "debits and credits agree"


def uploaded_trial_balance_balances(entity: Entity, snapshots: List[TrialBalanceSnapshot], period_start: date, period_end: date, left_out: str = "") -> List[AuditException]:
    """The difference an uploaded trial balance was imported with, raised whatever the materiality.

    left_out names the rows of the file that carry a balance and were not imported: they have no snapshot to look at here.
    """
    current = [s for s in snapshots if s.entity_id == entity.id and s.period_start == period_start]
    opening = sum((s.opening_balance for s in current), Decimal("0.00"))
    closing = sum((s.closing_balance for s in current), Decimal("0.00"))
    subject, variance = ("Trial balance does", abs(closing)) if abs(closing) > _ROUNDING else ("Opening balances do", abs(opening))
    if variance <= _ROUNDING:
        return []
    return [AuditException(
        entity_id=entity.id, period_start=period_start, period_end=period_end, rule_name="trial_balance_balances", severity="error",
        message=f"{subject} not balance: net variance of {variance:.2f} across {len(current)} accounts.",
        explanation=f"Opening balances: {_excess(opening)}. Closing balances: {_excess(closing)}. {left_out}".strip(),
    )]


def negative_cash_balance(entity: Entity, accounts: List[LedgerAccount], snapshots: List[TrialBalanceSnapshot], period_start: date, period_end: date) -> List[AuditException]:
    snapshots_by_account = {s.ledger_account_id: s for s in snapshots if s.entity_id == entity.id and s.period_start == period_start}
    exceptions = []
    for account in accounts:
        snapshot = snapshots_by_account.get(account.id)
        if account_in_group(account, "Cash-in-hand") and snapshot and snapshot.closing_balance < 0:
            variance = abs(snapshot.closing_balance)
            exception = AuditException(entity_id=entity.id, period_start=period_start, period_end=period_end, rule_name="negative_cash_balance", ledger_account_id=account.id, severity="error", message=f"Account '{account.name}' has negative cash balance ({variance:.2f} credit). Cash balance cannot be negative.")
            exception.explanation = f"Cash in hand is money the business holds, so it normally closes in debit and can never go below nil. {_closes(account, snapshot.closing_balance)} Check for a receipt not recorded, or a payment posted to cash by mistake."
            exception.variance = variance
            exceptions.append(exception)
    return exceptions


def suspense_account_nonzero(entity: Entity, accounts: List[LedgerAccount], snapshots: List[TrialBalanceSnapshot], period_start: date, period_end: date) -> List[AuditException]:
    snapshots_by_account = {s.ledger_account_id: s for s in snapshots if s.entity_id == entity.id and s.period_start == period_start}
    exceptions = []
    for account in accounts:
        snapshot = snapshots_by_account.get(account.id)
        if snapshot and ("suspense" in account.name.lower() or account_in_group(account, "Suspense Account")) and snapshot.closing_balance:
            variance = abs(snapshot.closing_balance)
            exception = AuditException(entity_id=entity.id, period_start=period_start, period_end=period_end, rule_name="suspense_account_nonzero", ledger_account_id=account.id, severity="error", message=f"Suspense account '{account.name}' has non-zero closing balance ({snapshot.closing_balance:.2f}).")
            exception.explanation = f"A suspense ledger holds entries waiting for their correct ledger, so it should close at nil. {_closes(account, snapshot.closing_balance)} Check what each entry is for and move it to its own ledger."
            exception.variance = variance
            exception.apply_materiality = True
            exceptions.append(exception)
    return exceptions



def current_account_credit_balance(entity: Entity, accounts: List[LedgerAccount], snapshots: List[TrialBalanceSnapshot], period_start: date, period_end: date) -> List[AuditException]:
    snapshots_by_account = {s.ledger_account_id: s for s in snapshots if s.entity_id == entity.id and s.period_start == period_start}
    exceptions = []
    for account in accounts:
        snapshot = snapshots_by_account.get(account.id)
        if snapshot and account_in_group(account, "Bank Accounts") and "current" in account.name.lower() and snapshot.closing_balance < 0:
            variance = abs(snapshot.closing_balance)
            exception = AuditException(entity_id=entity.id, period_start=period_start, period_end=period_end, rule_name="current_account_credit_balance", ledger_account_id=account.id, severity="error", message=f"Current bank account '{account.name}' has a credit (negative) closing balance of {variance:.2f}. Balance cannot be negative unless it is an overdraft account.")
            exception.explanation = f"A current account is the business's money in the bank, so under 'Bank Accounts' it normally closes in debit. {_closes(account, snapshot.closing_balance)} Check the year-end bank statement, and whether this is an overdraft or cash credit account."
            exception.variance = variance
            exceptions.append(exception)
    return exceptions

def creditor_debit_balance(entity: Entity, accounts: List[LedgerAccount], snapshots: List[TrialBalanceSnapshot], period_start: date, period_end: date) -> List[AuditException]:
    snapshots_by_account = {s.ledger_account_id: s for s in snapshots if s.entity_id == entity.id and s.period_start == period_start}
    exceptions = []
    for account in accounts:
        snapshot = snapshots_by_account.get(account.id)
        if snapshot and account_in_group(account, "Sundry Creditors") and snapshot.closing_balance > 0:
            variance = abs(snapshot.closing_balance)
            exception = AuditException(entity_id=entity.id, period_start=period_start, period_end=period_end, rule_name="creditor_debit_balance", ledger_account_id=account.id, severity="error", message=f"Creditor account '{account.name}' has a debit closing balance of {variance:.2f}. This indicates an advance given to the supplier or an excess payment made.")
            exception.explanation = f"The business owes money to its suppliers, so ledgers under 'Sundry Creditors' normally close in credit. {_closes(account, snapshot.closing_balance)} Check for an advance, an excess payment, or a bill not yet booked."
            exception.variance = variance
            exceptions.append(exception)
    return exceptions

def debtor_credit_balance(entity: Entity, accounts: List[LedgerAccount], snapshots: List[TrialBalanceSnapshot], period_start: date, period_end: date) -> List[AuditException]:
    snapshots_by_account = {s.ledger_account_id: s for s in snapshots if s.entity_id == entity.id and s.period_start == period_start}
    exceptions = []
    for account in accounts:
        snapshot = snapshots_by_account.get(account.id)
        if snapshot and account_in_group(account, "Sundry Debtors") and snapshot.closing_balance < 0:
            variance = abs(snapshot.closing_balance)
            exception = AuditException(entity_id=entity.id, period_start=period_start, period_end=period_end, rule_name="debtor_credit_balance", ledger_account_id=account.id, severity="error", message=f"Debtor account '{account.name}' has a credit closing balance of {variance:.2f}. This indicates an advance received from the customer.")
            exception.explanation = f"Customers owe money to the business, so ledgers under 'Sundry Debtors' normally close in debit. {_closes(account, snapshot.closing_balance)} Check for an advance, an excess receipt, or a sale not yet booked."
            exception.variance = variance
            exceptions.append(exception)
    return exceptions


def deposit_credit_balance(entity: Entity, accounts: List[LedgerAccount], snapshots: List[TrialBalanceSnapshot], period_start: date, period_end: date) -> List[AuditException]:
    """A deposit filed as an asset but closing in credit: the books cannot say whether it was received or posted to the wrong side, so ask."""
    snapshots_by_account = {s.ledger_account_id: s for s in snapshots if s.entity_id == entity.id and s.period_start == period_start}
    exceptions = []
    for account in accounts:
        snapshot = snapshots_by_account.get(account.id)
        if snapshot and snapshot.closing_balance < 0 and is_deposit_paid(account):
            variance = abs(snapshot.closing_balance)
            # normal_balance_check raised this before, so it keeps that identity and a re-run keeps the reviewer's status and notes.
            earlier = AuditException(rule_name="normal_balance_check", ledger_account_id=account.id, message=_wrong_side_message(account, "debit", snapshot.closing_balance))
            exception = AuditException(
                entity_id=entity.id, period_start=period_start, period_end=period_end, rule_name="deposit_credit_balance", ledger_account_id=account.id, severity="warning",
                message=f"Deposit account '{account.name}' has a credit closing balance of {variance:.2f}. Was this deposit received from the other party, or was it paid and posted to the wrong side?",
                explanation=f"A deposit filed under assets is money the business has paid, so it normally closes in debit. {_closes(account, snapshot.closing_balance)} That can be right if the business received the deposit: it is then a liability. If the business paid it, the entry is on the wrong side. Check the agreement, the receipt or bank proof, and the other party's confirmation.",
                fingerprint=finding_fingerprint(earlier),
            )
            exception.variance = variance
            exceptions.append(exception)
    return exceptions


def filter_by_materiality(entity: Entity, exceptions: List[AuditException]) -> List[AuditException]:
    return [exception for exception in exceptions if exception.severity == "critical" or not getattr(exception, "apply_materiality", False) or getattr(exception, "variance", Decimal("0.00")) >= entity.materiality_threshold]


class _EntityView:
    """The entity as the rules see it, with this run's materiality; the ORM row itself is never written."""

    def __init__(self, entity: Entity, materiality: Decimal):
        self._entity = entity
        self.materiality_threshold = materiality

    def __getattr__(self, name):
        return getattr(self._entity, name)


def run_scrutiny(
    entity: Entity,
    accounts: List[LedgerAccount],
    snapshots: List[TrialBalanceSnapshot],
    period_start: date,
    period_end: date,
    rule_pack: str | RulePack | None = None,
    *,
    entries: list | None = None,
    settings: dict | None = None,
    materiality: Decimal | None = None,
) -> List[AuditException]:
    """materiality, when given, replaces entity.materiality_threshold for every rule in this run."""
    if materiality is not None:
        entity = _EntityView(entity, materiality)
    tb = (entity, accounts, snapshots, period_start, period_end)
    exceptions = (
        check_normal_balance(*tb)
        + normal_side_unknown(*tb)
        + current_account_credit_balance(*tb)
        + creditor_debit_balance(*tb)
        + debtor_credit_balance(*tb)
        + deposit_credit_balance(*tb)
        + tds_liability_check(*tb)
        + check_opening_balance_continuity(*tb)
        + trial_balance_balances(*tb)
        + negative_cash_balance(*tb)
        + suspense_account_nonzero(*tb)
    )
    pack = get_pack(rule_pack)
    for kind in pack.kinds if pack else ():
        exceptions += MECHANISMS[kind](tb, entries, settings)
    return filter_by_materiality(entity, exceptions)
