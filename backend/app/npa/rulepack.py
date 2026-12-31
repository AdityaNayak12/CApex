"""Versioned, effective-dated NPA rule packs (one per lender type per financial year).

Like app/payroll/rulepack.py: the RBI limits and rates live in JSON, and every run records the pack hash.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Any

PACK_DIR = Path(__file__).parent / "packs"
LENDERS = {"nbfc_base": "NBFC Base Layer", "nbfc_middle": "NBFC Middle Layer", "commercial_bank": "Commercial bank"}
REQUIRED = ("pack", "version", "effective_from", "effective_to", "npa_days", "sma_days", "substandard_months", "substandard_rate",
            "doubtful_rates", "unsecured_doubtful_rate", "loss_rate", "standard_rates", "security_fall")


class RulePackError(ValueError):
    pass


def _share(value: Any, label: str) -> Decimal:
    """A rate or a share of an amount, from 0 to 1. Text only: a JSON number passes through float."""
    try:
        result = Decimal(value) if isinstance(value, str) else None
    except InvalidOperation:
        result = None
    if result is None or not 0 <= result <= 1:
        raise RulePackError(f"{label} must be a decimal string from 0 to 1")
    return result


def _date(value: Any, label: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise RulePackError(f"{label} must be an ISO date") from exc


def _positive(value: Any, label: str) -> int:
    if type(value) is not int or value < 1:
        raise RulePackError(f"{label} must be a whole number above 0")
    return value


@dataclass(frozen=True)
class RulePack:
    pack: str
    version: str
    effective_from: date
    effective_to: date
    approved_by: str | None
    sha256: str
    npa_days: tuple[tuple[date, int], ...]  # (in force from, days overdue that make an NPA), oldest first
    sma_days: tuple[int, int]
    substandard_months: int
    substandard_rate: Decimal
    substandard_rate_unsecured: Decimal
    unsecured_up_to: Decimal  # security worth at most this share of the loan counts as none
    doubtful_rates: tuple[tuple[int | None, Decimal], ...]  # (up to months as doubtful, rate on the secured part)
    unsecured_doubtful_rate: Decimal
    loss_rate: Decimal
    standard_rates: dict[str, Decimal]  # by loan category; "other" is always there
    security_fall: tuple[Decimal, Decimal] | None  # doubtful below this share of the last assessed value, loss below this share of the loan

    @property
    def signed_off(self) -> bool:
        return bool(self.approved_by)


def validate(data: dict[str, Any], sha256: str) -> RulePack:
    for key in REQUIRED:
        if key not in data:
            raise RulePackError(f"rule pack is missing '{key}'")
    if data["pack"] not in LENDERS:
        raise RulePackError(f"pack '{data['pack']}' is not a registered lender type")
    start, end = _date(data["effective_from"], "effective_from"), _date(data["effective_to"], "effective_to")
    if end < start:
        raise RulePackError("effective_to is before effective_from")

    steps = data["npa_days"]
    if not steps or steps[0]["from"] is not None:
        raise RulePackError("npa_days must start with an open step (from null)")
    npa_days = tuple((date.min if i == 0 else _date(step["from"], "npa_days.from"), _positive(step["days"], "npa_days.days")) for i, step in enumerate(steps))
    if any(later[0] <= earlier[0] or later[1] >= earlier[1] for earlier, later in zip(npa_days, npa_days[1:])):
        raise RulePackError("npa_days steps must be in date order, each with fewer days than the one before")
    sma_days = tuple(_positive(days, "sma_days") for days in data["sma_days"])
    if len(sma_days) != 2 or not sma_days[0] < sma_days[1] < npa_days[-1][1]:
        raise RulePackError("sma_days must be two rising limits below the NPA limit")

    bands = data["doubtful_rates"]
    if not bands or bands[-1]["up_to_months"] is not None:
        raise RulePackError("doubtful_rates must end with an open band (up_to_months null)")
    doubtful_rates = tuple((None if i == len(bands) - 1 else _positive(band["up_to_months"], "doubtful_rates.up_to_months"), _share(band["rate"], "doubtful_rates.rate"))
                           for i, band in enumerate(bands))
    limits = [months for months, _ in doubtful_rates[:-1]]
    if limits != sorted(set(limits)):
        raise RulePackError("doubtful_rates bands must be in rising order")
    if "other" not in data["standard_rates"]:
        raise RulePackError("standard_rates must have an 'other' rate")
    substandard, fall = data["substandard_rate"], data["security_fall"]
    return RulePack(
        pack=data["pack"], version=data["version"], effective_from=start, effective_to=end, approved_by=data.get("approved_by") or None, sha256=sha256,
        npa_days=npa_days, sma_days=sma_days, substandard_months=_positive(data["substandard_months"], "substandard_months"),
        substandard_rate=_share(substandard.get("secured"), "substandard_rate.secured"),
        substandard_rate_unsecured=_share(substandard.get("unsecured"), "substandard_rate.unsecured"),
        unsecured_up_to=_share(substandard.get("unsecured_up_to"), "substandard_rate.unsecured_up_to"),
        doubtful_rates=doubtful_rates, unsecured_doubtful_rate=_share(data["unsecured_doubtful_rate"], "unsecured_doubtful_rate"),
        loss_rate=_share(data["loss_rate"], "loss_rate"),
        standard_rates={category: _share(rate, f"standard_rates.{category}") for category, rate in data["standard_rates"].items()},
        security_fall=fall and (_share(fall.get("doubtful_below"), "security_fall.doubtful_below"), _share(fall.get("loss_below"), "security_fall.loss_below")),
    )


def load_file(path: Path) -> RulePack:
    raw = path.read_bytes()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RulePackError(f"{path.name} is not valid JSON") from exc
    return validate(data, hashlib.sha256(raw).hexdigest())


def in_order(packs: list[RulePack]) -> tuple[RulePack, ...]:
    """Packs by lender and date; two packs of one lender may not cover the same day."""
    ordered = tuple(sorted(packs, key=lambda p: (p.pack, p.effective_from)))
    for earlier, later in zip(ordered, ordered[1:]):
        if earlier.pack == later.pack and later.effective_from <= earlier.effective_to:
            raise RulePackError(f"{earlier.pack} packs {earlier.version} and {later.version} overlap")
    return ordered


@lru_cache(maxsize=1)
def all_packs() -> tuple[RulePack, ...]:
    return in_order([load_file(path) for path in PACK_DIR.glob("*.json")])


def pack_for_date(on: date, pack: str) -> RulePack:
    for item in all_packs():
        if item.pack == pack and item.effective_from <= on <= item.effective_to:
            return item
    raise RulePackError(f"no NPA rule pack for {LENDERS.get(pack, pack)} covers {on.isoformat()}")
