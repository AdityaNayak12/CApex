import re
from datetime import date
from decimal import Decimal
from typing import List

from app.db.models import AuditException, Entity, LedgerAccount, TrialBalanceSnapshot
from app.rules.account_groups import account_group_names, account_in_group, plain_name


def tds_liability_check(entity: Entity, accounts: List[LedgerAccount], snapshots: List[TrialBalanceSnapshot], period_start: date, period_end: date) -> List[AuditException]:
    snapshots_by_account = {s.ledger_account_id: s for s in snapshots if s.entity_id == entity.id and s.period_start == period_start}

    total_creditor_balance = Decimal("0.00")
    has_tds_payable = False

    for account in accounts:
        snapshot = snapshots_by_account.get(account.id)
        if not snapshot:
            continue

        if account_in_group(account, "Sundry Creditors") and snapshot.closing_balance < 0:
            total_creditor_balance += abs(snapshot.closing_balance)

        if "tds" in account.name.lower() and account_in_group(account, "Duties & Taxes", "Current Liabilities") and snapshot.closing_balance < 0:
            has_tds_payable = True

    if total_creditor_balance >= entity.materiality_threshold and not has_tds_payable:
        exception = AuditException(
            entity_id=entity.id,
            period_start=period_start,
            period_end=period_end,
            rule_name="tds_liability_check",
            severity="warning",
            message=f"Total Sundry Creditors balance is {total_creditor_balance:.2f} (exceeds materiality), but no TDS liability account with a payable balance was found. Verify if TDS is applicable and has been deducted."
        )
        exception.variance = total_creditor_balance
        return [exception]

    return []


def sa_570_going_concern_check(entity: Entity, accounts: List[LedgerAccount], snapshots: List[TrialBalanceSnapshot], period_start: date, period_end: date) -> List[AuditException]:
    snapshots_by_account = {s.ledger_account_id: s for s in snapshots if s.entity_id == entity.id and s.period_start == period_start}

    current_assets = Decimal("0.00")
    current_liabilities = Decimal("0.00")

    for account in accounts:
        snapshot = snapshots_by_account.get(account.id)
        if not snapshot:
            continue
        
        # "Non-Current Assets" are not current; "current" and "asset" count only within one group's name
        groups = [re.sub(r"non ?current", "", plain_name(name)) for name in account_group_names(account)]
        group_lower = " ".join(groups)
        # simplified check based on common group names
        if any("asset" in name and "current" in name for name in groups):
            current_assets += snapshot.closing_balance
        elif "debtor" in group_lower or "bank" in group_lower or "cash" in group_lower:
            current_assets += snapshot.closing_balance
        
        if any("liabilit" in name and "current" in name for name in groups):
            # liabilities usually have negative closing balances in trial balance
            current_liabilities += abs(snapshot.closing_balance)
        elif "creditor" in group_lower or "payable" in group_lower:
            current_liabilities += abs(snapshot.closing_balance)

    working_capital = current_assets - current_liabilities

    if working_capital < 0 and abs(working_capital) > entity.materiality_threshold:
        exception = AuditException(
            entity_id=entity.id,
            period_start=period_start,
            period_end=period_end,
            rule_name="SA-570-GOING-CONCERN",
            severity="critical",
            message=f"Negative working capital of {working_capital:.2f} identified. SA 570 requires partner judgment on going concern.",
            professional_reference="SA 570 Going Concern",
            status="open"
        )
        return [exception]
    
    return []


def run_compliance_checks(
    entity: Entity,
    accounts: list[LedgerAccount],
    snapshots: list[TrialBalanceSnapshot],
    period_start: date,
    period_end: date,
) -> list[AuditException]:
    findings = []
    findings.extend(tds_liability_check(entity, accounts, snapshots, period_start, period_end))
    findings.extend(sa_570_going_concern_check(entity, accounts, snapshots, period_start, period_end))
    return findings
