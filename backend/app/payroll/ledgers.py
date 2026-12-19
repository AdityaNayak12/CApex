"""Which ledgers look like PF or ESI payables, by name and liability group (a user mapping overrides this)."""

import re
from typing import Any

from app.rules.account_groups import account_in_group

LIABILITY_GROUPS = ("Current Liabilities", "Duties & Taxes", "Provisions")
PAYABLE_NAMES = {
    "pf_payable": re.compile(r"\b(e?pf|provident)\b", re.IGNORECASE),
    "esi_payable": re.compile(r"\b(esic?|e\.s\.i\.?|employees'? state insurance)\b", re.IGNORECASE),
}


def payable_role(account: Any) -> str | None:
    """'pf_payable', 'esi_payable' or None."""
    if not account_in_group(account, *LIABILITY_GROUPS):
        return None
    return next((role for role, pattern in PAYABLE_NAMES.items() if pattern.search(account.name or "")), None)
