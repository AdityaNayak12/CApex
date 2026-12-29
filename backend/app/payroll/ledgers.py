"""Which ledgers carry the payroll: PF and ESI payables, the employer's PF and ESI expense, and salaries, found by name
and group (a user mapping overrides this)."""

import re
from typing import Any

from app.rules.account_groups import TALLY_GROUPS_NORMAL_BALANCES, account_in_group, knows_reserved_names

LIABILITY_GROUPS = ("Current Liabilities", "Duties & Taxes", "Provisions")
EXPENSE_GROUPS = ("Direct Expenses", "Indirect Expenses")
SCHEME_NAMES = {
    # Written with or without dots and spaces: PF, P.F., E P F, EPFO.
    "pf": re.compile(r"\b((e[. ]*)?p[. ]*f|e[. ]*p[. ]*f[. ]*o|provident)\b", re.IGNORECASE),
    "esi": re.compile(r"\b(e[. ]*s[. ]*i([. ]*c)?|employees'? state insurance)\b", re.IGNORECASE),
}
SALARY = re.compile(r"\b(salar(y|ies)|wages?|stipend|bonus)\b", re.IGNORECASE)
NOT_SALARY = re.compile(r"\b(contract|tds|tax)\b", re.IGNORECASE)
NOT_EXPENSE = re.compile(r"\b(advances?|loans?|deposits?|recover(y|ies|able)|receivables?)\b", re.IGNORECASE)
PAYABLE = re.compile(r"\b(payables?|dues?|outstanding|liabilit(y|ies)|provision)\b", re.IGNORECASE)


def _side(account: Any) -> str | None:
    """'liability', 'expense' or None. A trial balance can carry the client's own group names; the ledger's name decides there."""
    if account_in_group(account, *LIABILITY_GROUPS):
        return "liability"
    if account_in_group(account, *EXPENSE_GROUPS):
        return "expense"
    if knows_reserved_names(account.group_path) or account_in_group(account, *TALLY_GROUPS_NORMAL_BALANCES):
        return None  # a known group that holds neither
    return "liability" if PAYABLE.search(f"{account.name or ''} {account.group_name or ''}") else "expense"


def payroll_role(account: Any) -> str | None:
    """'pf_payable', 'esi_payable', 'pf_expense', 'esi_expense', 'salary' or None."""
    name = account.name or ""
    scheme = next((scheme for scheme, pattern in SCHEME_NAMES.items() if pattern.search(name)), None)
    side = _side(account) if scheme or SALARY.search(name) else None
    if side == "liability":
        return f"{scheme}_payable" if scheme else None
    if side == "expense" and not NOT_EXPENSE.search(name):
        if SALARY.search(name):  # "Salaries and PF Contribution" is mostly salary
            return None if NOT_SALARY.search(name) else "salary"
        return f"{scheme}_expense"
    return None


def payable_role(account: Any) -> str | None:
    """'pf_payable', 'esi_payable' or None."""
    role = payroll_role(account)
    return role if role in ("pf_payable", "esi_payable") else None
