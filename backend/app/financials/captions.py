"""A client's own group names against the statement's captions.

"Loans and advances" under "Current assets" is short-term loans and advances in all but name. `match` gives that head when the
names leave no doubt; `near` gives the heads worth a hint to the suggestion model.
"""

import re
from typing import Any, Mapping, Sequence

from app.financials.formatpack import FormatPack, plain_group, words

ASSET, LIABILITY, INCOME, EXPENSE = ("balance_sheet", "debit"), ("balance_sheet", "credit"), ("profit_loss", "credit"), ("profit_loss", "debit")
# Section headings of a trial balance. The format's own groups and captions are read from the pack.
HEADING_SIDES = {
    "asset": ASSET, "assets": ASSET, "liability": LIABILITY, "liabilities": LIABILITY, "equity": LIABILITY,
    "income": INCOME, "revenue": INCOME, "expense": EXPENSE, "expenses": EXPENSE, "expenditure": EXPENSE,
}
# Words many captions share: a group need not repeat them, and they say nothing about the head.
GENERIC = frozenset({"expense", "income", "asset", "liability", "current", "non", "cost", "revenue", "term", "other"})
TERMS = frozenset({"long", "short"})
WEAK = frozenset({"tax", "operation"})  # needed for the caption, but no proof alone: rates and taxes are not the tax expense


def group_path(ledger: Mapping[str, Any]) -> list[str]:
    """Group names, closest first."""
    path = ledger.get("group_path") or ([{"name": ledger["group_name"]}] if ledger.get("group_name") else [])
    return [str(level["name"] if isinstance(level, Mapping) else level) for level in path]


def head_side(pack: FormatPack, code: str) -> tuple[str, str]:
    line = pack.line(code)
    return line["statement"], line["side"]


def group_side(pack: FormatPack, path: Sequence[str]) -> tuple[str, str] | None:
    """The statement and side of the topmost group that says one: a head elsewhere cannot be the ledger's."""
    for name in map(plain_group, reversed(path)):
        if name in HEADING_SIDES:
            return HEADING_SIDES[name]
        if name in pack.group_rules:
            return head_side(pack, pack.group_rules[name])
    return None


def _term(levels: Sequence[frozenset[str]]) -> str | None:
    """Long or short term, as the closest group that says so has it."""
    for level in levels:
        if "long" in level or {"non", "current"} <= level:
            return "long"
        if "short" in level or "current" in level:
            return "short"
    return None


def match(pack: FormatPack, path: Sequence[str]) -> str | None:
    """The head whose telling words are all in the group names. None when none is, when two fit equally, or when the
    group also names something else: "Provision for employee benefits" is not the employee expense, and "Accruals and
    provisions" is not all provisions."""
    side = group_side(pack, path)
    levels = [words(name) for name in path]
    term = _term(levels)
    # "Current liabilities and provisions" heads many captions: it gives the term, never the head.
    naming = [level if "current" not in level else frozenset() for level in levels]
    named = frozenset().union(*naming)
    possible = {code: caption for code, caption in pack.caption_words.items() if side in (None, head_side(pack, code))}
    any_telling = frozenset().union(*possible.values()) - GENERIC - TERMS - WEAK
    found = []
    for code, caption in possible.items():
        needed = caption - GENERIC - TERMS
        telling = needed - WEAK
        if not telling or not needed <= named or (caption & TERMS and term not in caption):
            continue
        if side is None and len(telling) < 2:  # "Vehicle finance" with nothing above it may be the lender
            continue
        depth = min(depth for depth, level in enumerate(naming) if level & telling)
        if naming[depth] & (any_telling - needed):
            continue
        parts = [words(part) for part in re.split(r"&|,|\band\b", path[depth].casefold())]
        if any(max(map(len, part), default=0) > 1 and not part & needed for part in parts):  # one letter: P&L, PP&E
            continue
        found.append((depth, -len(telling), code))
    found.sort()
    return found[0][2] if found and (len(found) == 1 or found[0][:2] < found[1][:2]) else None


def near(pack: FormatPack, path: Sequence[str], limit: int = 2) -> list[str]:
    """Heads whose caption shares at least half its words with the group names, the closest first."""
    side = group_side(pack, path)
    names = frozenset().union(*map(words, path))
    scored = []
    for code, caption in pack.caption_words.items():
        shared = caption & names
        if len(shared) * 2 < len(caption) or side not in (None, head_side(pack, code)):
            continue
        if not shared - GENERIC - TERMS and not ("other" in shared and shared == caption):
            continue
        section = words(pack.sections[pack.line(code)["section"]]["label"])
        scored.append((-len(shared) / len(caption) - len(section & names) / (4 * len(section)), code))
    return [code for _score, code in sorted(scored)[:limit]]
