import re
from functools import lru_cache


class UnrecognizedAccountGroupError(ValueError):
    """Raised when an unrecognized account group name is encountered."""
    pass


# Where a capital starts a new word: 'InputCGST', 'CGSTInput'. Not in 'InPut', 'INPut' or 'FDRs', which are one word.
_JOINED_WORDS = re.compile(r"(?<=[a-z]{3})(?=[A-Z][A-Za-z])|(?<=[A-Z]{2})(?=[A-Z][a-z]{3})")


@lru_cache(maxsize=1 << 15)
def plain_name(name: str | None) -> str:
    """The one format in which checks compare ledger and group names: 'INPUT_CGST', 'Input-CGST' and 'InputCGST' are all
    'input cgst'. Only for comparing: never store it, show it or put it in a fingerprint."""
    text = _JOINED_WORDS.sub(" ", str(name or "")).casefold().replace("&", " and ")
    return " ".join(re.sub(r"[^0-9a-z]+", " ", text).split())


# Mapping of Tally's default chart of accounts group names to their expected normal balance side
TALLY_GROUPS_NORMAL_BALANCES = {
    "Capital Account": "credit",
    "Fixed Assets": "debit",
    "Sundry Debtors": "debit",
    "Sundry Creditors": "credit",
    "Sales Accounts": "credit",
    "Purchase Accounts": "debit",
    "Direct Expenses": "debit",
    "Indirect Expenses": "debit",
    "Direct Income": "credit",
    "Indirect Income": "credit",
    "Current Assets": "debit",
    "Current Liabilities": "credit",
    "Bank Accounts": "debit",
    "Cash-in-hand": "debit",
    "Loans (Liability)": "credit",
    "Duties & Taxes": "credit",
    "Provisions": "credit",
    "Investments": "debit",
    "Stock-in-hand": "debit",
    "Suspense Account": "any",
    # Reserved TallyPrime group names as they appear in real exports
    "Direct Incomes": "credit",
    "Indirect Incomes": "credit",
    "Suspense A/c": "any",
    "Branch / Divisions": "any",
    "Misc. Expenses (ASSET)": "debit",
    "Bank OD A/c": "credit",
    "Deposits (Asset)": "debit",
    "Loans & Advances (Asset)": "debit",
    "Reserves & Surplus": "credit",
    "Secured Loans": "credit",
    "Unsecured Loans": "credit",
}

# Tally's root pseudo-group. Only reserved ledgers such as "Profit & Loss A/c" sit here.
TALLY_ROOT_GROUP = "Primary"
TALLY_PNL_LEDGER = "Profit & Loss A/c"

_SIDE_BY_PLAIN_NAME = {plain_name(name): side for name, side in TALLY_GROUPS_NORMAL_BALANCES.items()}


def get_normal_balance(group_name: str) -> str:
    """
    Get the expected normal balance side ('debit' or 'credit') for a given ledger group name.
    Supports exact Tally groups, compared by plain_name.
    """
    if not str(group_name).strip():
        raise UnrecognizedAccountGroupError("Account group cannot be blank or empty.")

    side = _lookup(group_name)
    if side:
        return side

    raise UnrecognizedAccountGroupError(
        f"Unrecognized ledger account group: '{group_name}'. "
        f"Allowed groups are: {', '.join(sorted(TALLY_GROUPS_NORMAL_BALANCES.keys()))}"
    )


def _lookup(group_name: str | None) -> str | None:
    return _SIDE_BY_PLAIN_NAME.get(plain_name(group_name))


def resolve_normal_balance(hierarchy: list[dict] | list[str], group_name: str | None = None) -> str:
    """
    Resolve the normal balance side for a ledger from its group hierarchy (leaf first).

    Order: Tally reserved names anywhere in the chain (they survive user renames), then
    the top group's ISDEEMEDPOSITIVE flag (custom primary groups), then plain names.
    """
    records = [
        item if isinstance(item, dict) else {"name": item}
        for item in (hierarchy or [])
    ] or [{"name": group_name}]
    names = [str(item.get("name") or "").strip() for item in records]
    chain = [item for item, name in zip(records, names) if name and name != TALLY_ROOT_GROUP]
    if not chain:
        if TALLY_ROOT_GROUP in names:
            return "any"
        raise UnrecognizedAccountGroupError("Account group cannot be blank or empty.")

    for item in chain:
        side = _lookup(item.get("reserved_name"))
        if side:
            return side
    top_flag = chain[-1].get("is_deemed_positive")
    if top_flag is not None:
        return "debit" if top_flag else "credit"
    for item in chain:
        side = _lookup(item.get("name"))
        if side:
            return side
    return get_normal_balance(chain[0]["name"])


# Spellings that refer to the same reserved Tally group, by plain_name.
_GROUP_ALIASES = {
    "suspense a c": "suspense account",
    "direct incomes": "direct income",
    "indirect incomes": "indirect income",
}


def _canonical_group(name: str | None) -> str:
    clean = plain_name(name)
    return _GROUP_ALIASES.get(clean, clean)


def account_group_path(hierarchy_records: list[dict] | list[str] | None) -> list[dict] | None:
    """Leaf-first group chain for storage on a ledger account, without Tally's root group."""
    path = []
    for item in hierarchy_records or []:
        record = item if isinstance(item, dict) else {"name": item}
        name = str(record.get("name") or "").strip()
        if not name or name == TALLY_ROOT_GROUP:
            continue
        entry = {"name": name}
        if "reserved_name" in record:
            entry["reserved_name"] = str(record.get("reserved_name") or "").strip()
        path.append(entry)
    return path or None


def knows_reserved_names(path: list | None) -> bool:
    """True for a hierarchy read from Tally, which names the reserved group behind a renamed one. A trial balance's cannot."""
    return any(isinstance(item, dict) and "reserved_name" in item for item in path or [])


def account_in_group(account, *groups: str) -> bool:
    """
    True when the account sits in any of the given groups at any level of its hierarchy.

    When the source supplied Tally reserved names, only those count, so a user-created
    group that happens to be called "Provisions" is not mistaken for the reserved one.
    Accounts without a stored hierarchy fall back to their direct group name.
    """
    wanted = {_canonical_group(group) for group in groups}
    getter = account.get if isinstance(account, dict) else lambda key, default=None: getattr(account, key, default)
    path = getter("group_path", None) or []
    if path:
        knows_reserved = knows_reserved_names(path)
        for item in path:
            record = item if isinstance(item, dict) else {"name": item}
            candidate = record.get("reserved_name") if knows_reserved else record.get("name")
            if candidate and _canonical_group(candidate) in wanted:
                return True
        if knows_reserved:
            return False
    return _canonical_group(getter("group_name", None)) in wanted


_INPUT_TAX_NAME = re.compile(r"\binput\b|\bitc\b")
_TAX_OWED_NAME = re.compile(r"\b(output|payable|tds|tcs)\b")


def names_input_tax(name: str | None) -> bool:
    """A ledger named for input tax: "Input CGST", "ITC IGST"."""
    return bool(_INPUT_TAX_NAME.search(plain_name(name)))


def is_input_tax(account) -> bool:
    """Input tax filed under Duties & Taxes: a credit to claim, so a receivable inside a payable group.

    A name that also says output, payable, TDS or TCS is not clearly a receivable and stays with its group.
    """
    getter = account.get if isinstance(account, dict) else lambda key, default=None: getattr(account, key, default)
    name = getter("name", None)
    return account_in_group(account, "Duties & Taxes") and names_input_tax(name) and not _TAX_OWED_NAME.search(plain_name(name))


def account_group_names(account) -> list[str]:
    """Direct group plus every group name in the chain, for substring heuristics."""
    getter = account.get if isinstance(account, dict) else lambda key, default=None: getattr(account, key, default)
    parts = [str(getter("group_name", None) or "")]
    for item in getter("group_path", None) or []:
        record = item if isinstance(item, dict) else {"name": item}
        parts += [str(record.get("name") or ""), str(record.get("reserved_name") or "")]
    return [part for part in parts if part]


def account_group_text(account) -> str:
    return " ".join(account_group_names(account))


_BANK_DEPOSIT = re.compile(r"\b(fixed|term|recurring) deposits?\b|\bfdr?s?\b")


def is_deposit_paid(account) -> bool:
    """A deposit filed as an asset, such as rent or electricity. Money placed with a bank is not one: nobody else can have paid it in."""
    if not account_in_group(account, "Deposits (Asset)", "Loans & Advances (Asset)"):
        return False
    text = plain_name(f"{account.name} {account_group_text(account)}")
    return "deposit" in text and not _BANK_DEPOSIT.search(text)
