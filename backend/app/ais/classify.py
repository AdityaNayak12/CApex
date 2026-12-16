"""Variance codes for AIS differences: one primary code per exception, from a versioned enum.

Codes are never repurposed. A new meaning gets a new code and a new RULE_VERSION.
"""

from __future__ import annotations

from decimal import Decimal

# ais-v2: only AIS-reported groups, exact match only; ROUNDING, GST_COMPONENT, TIMING and NOT_IN_AIS stay for v1 runs.
RULE_VERSION = "ais-v2"

# code: (owner, what it means)
VARIANCE_CODES: dict[str, tuple[str, str]] = {
    "NOT_IN_BOOKS": ("client", "AIS reports an amount the books do not show (possible unrecorded income or asset)."),
    "NOT_IN_AIS": ("staff", "The books show an amount the counterparty did not report in AIS."),
    "AMOUNT_DIFF": ("staff", "Both AIS and the books have amounts, but they differ by more than the tolerance."),
    "TIMING": ("staff", "The difference is explained by entries inside the year-end cut-off window."),
    "GST_COMPONENT": ("system", "AIS reports the gross amount including GST; the books hold revenue net of GST."),
    "WRONG_PAN": ("client", "The AIS line belongs to another taxpayer."),
    "AIS_DUPLICATE": ("client", "The same transaction is reported twice in AIS."),
    "AIS_26AS_DIFF": ("staff", "The AIS TDS block differs from the uploaded 26AS for the same deductor and quarter."),
    "ROUNDING": ("manager", "The difference is within the rounding tolerance."),
    "NEEDS_REVIEW": ("staff", "Unmapped category or unresolved party; complete the mapping."),
}

# Auto-explained differences start resolved; everything else starts open.
_AUTO_RESOLVED = {"GST_COMPONENT"}


def owner(code: str) -> str:
    return VARIANCE_CODES[code][0]


def initial_state(code: str) -> str:
    return "resolved" if code in _AUTO_RESOLVED else "open"


def unexplained_code(ais_total: Decimal, books_total: Decimal) -> str:
    """Code for a group no matching pass explained (AIS-M009)."""
    if books_total == 0:
        return "NOT_IN_BOOKS"
    if ais_total == 0:
        return "NOT_IN_AIS"
    return "AMOUNT_DIFF"
