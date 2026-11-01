"""Versioned, effective-dated TDS rule packs.

Packs hold the law (rates, thresholds, due dates, section labels) as data.
The engine only knows the closed set of mechanism kinds below; a pack that
names any other kind is rejected, so packs can never carry code.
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

TRIGGER_KINDS = {"earlier_of_credit_or_payment"}
THRESHOLD_KINDS = {"single_or_aggregate", "aggregate_fy", "per_month", "none"}
FORMULA_KINDS = {"per_month_or_part"}
FEE_KINDS = {"per_day_capped"}
DUE_DATE_KINDS = {"day_of_next_month"}
INOPERATIVE_PAN_KINDS = {"max_of"}
MONTH_BASES = {"calendar_inclusive"}
DEDUCTEE_CLASSES = {"individual_huf", "company", "other"}


class RulePackError(ValueError):
    pass


def _decimal(value: Any, label: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise RulePackError(f"{label} must be a decimal string") from exc
    if result < 0:
        raise RulePackError(f"{label} must not be negative")
    return result


def _kind(block: dict[str, Any], allowed: set[str], label: str) -> str:
    kind = block.get("kind")
    if kind not in allowed:
        raise RulePackError(f"{label} kind '{kind}' is not a registered mechanism")
    return kind


def _norm_name(value: str) -> str:
    return " ".join(value.casefold().split())


@dataclass(frozen=True)
class RulePack:
    pack: str
    version: str
    law: str
    effective_from: date
    effective_to: date
    approved_by: str | None
    sha256: str
    data: dict[str, Any]

    @property
    def signed_off(self) -> bool:
        return bool(self.approved_by)

    @property
    def natures(self) -> dict[str, dict[str, Any]]:
        return self.data["natures"]

    @property
    def amount_tolerance(self) -> Decimal:
        return Decimal(self.data["tolerances"]["amount"])

    def nature_for_tally_name(self, tally_name: str | None) -> str | None:
        if not tally_name:
            return None
        wanted = _norm_name(tally_name)
        for code, nature in self.natures.items():
            if wanted in {_norm_name(name) for name in nature.get("tally_names", ())}:
                return code
        return None

    def rate(self, nature_code: str, deductee_class: str) -> Decimal:
        rates = self.natures[nature_code]["rates"]
        return Decimal(rates.get(deductee_class, rates["other"]))

    def inoperative_pan_rate(self, rate: Decimal) -> Decimal:
        rule = self.data["inoperative_pan"]
        return max(rate, Decimal(rule["rate"]), rate * Decimal(rule["multiplier"]))

    def deposit_due_date(self, deducted_on: date) -> date:
        rule = self.data["due_dates"]["deposit"]
        override = rule.get("exceptions", {}).get(str(deducted_on.month))
        if override:
            month, day = (int(part) for part in override.split("-"))
            year = deducted_on.year + (1 if month < deducted_on.month else 0)
            return date(year, month, day)
        year, month = (deducted_on.year + 1, 1) if deducted_on.month == 12 else (deducted_on.year, deducted_on.month + 1)
        return date(year, month, int(rule["day"]))

    def months(self, start: date, end: date) -> int:
        """Months or part thereof, counting both the start and end calendar months."""
        if end <= start:
            return 0
        return (end.year - start.year) * 12 + (end.month - start.month) + 1

    def interest_rate(self, kind: str) -> Decimal:
        return Decimal(self.data["interest"][kind]["rate"])

    def describe(self) -> dict[str, Any]:
        return {
            "pack": self.pack,
            "version": self.version,
            "law": self.law,
            "effective_from": self.effective_from.isoformat(),
            "effective_to": self.effective_to.isoformat(),
            "approved_by": self.approved_by,
            "signed_off": self.signed_off,
            "sha256": self.sha256,
            "natures": {code: {"section": nature["section"]} for code, nature in self.natures.items()},
        }


def validate(data: dict[str, Any], sha256: str) -> RulePack:
    for key in ("pack", "version", "law", "effective_from", "effective_to", "natures", "due_dates", "interest", "fees", "disallowance", "tolerances", "inoperative_pan", "month_basis"):
        if key not in data:
            raise RulePackError(f"rule pack is missing '{key}'")
    try:
        start, end = date.fromisoformat(data["effective_from"]), date.fromisoformat(data["effective_to"])
    except ValueError as exc:
        raise RulePackError("effective_from/effective_to must be ISO dates") from exc
    if end < start:
        raise RulePackError("effective_to is before effective_from")
    if data["month_basis"] not in MONTH_BASES:
        raise RulePackError(f"month_basis '{data['month_basis']}' is not registered")
    _kind(data["inoperative_pan"], INOPERATIVE_PAN_KINDS, "inoperative_pan")
    _decimal(data["inoperative_pan"]["rate"], "inoperative_pan.rate")
    _decimal(data["inoperative_pan"]["multiplier"], "inoperative_pan.multiplier")
    deposit = data["due_dates"].get("deposit") or {}
    _kind(deposit, DUE_DATE_KINDS, "due_dates.deposit")
    if not 1 <= int(deposit.get("day", 0)) <= 28:
        raise RulePackError("due_dates.deposit.day must be between 1 and 28")
    for name in ("late_deduction", "late_deposit"):
        block = data["interest"].get(name) or {}
        _kind(block, FORMULA_KINDS, f"interest.{name}")
        _decimal(block.get("rate"), f"interest.{name}.rate")
    _decimal(data["tolerances"].get("amount"), "tolerances.amount")
    late_filing = data["fees"].get("late_filing") or {}
    _kind(late_filing, FEE_KINDS, "fees.late_filing")
    _decimal(late_filing.get("amount"), "fees.late_filing.amount")
    if late_filing.get("cap") != "tds_amount":
        raise RulePackError("fees.late_filing.cap must be 'tds_amount'")
    _decimal(data["disallowance"].get("resident"), "disallowance.resident")
    if not data["natures"]:
        raise RulePackError("rule pack defines no natures")
    seen_names: dict[str, str] = {}
    for code, nature in data["natures"].items():
        label = f"natures.{code}"
        for key in ("section", "challan_codes", "trigger", "threshold", "rates"):
            if key not in nature:
                raise RulePackError(f"{label} is missing '{key}'")
        if nature["trigger"] not in TRIGGER_KINDS:
            raise RulePackError(f"{label}.trigger '{nature['trigger']}' is not a registered mechanism")
        threshold = nature["threshold"]
        kind = _kind(threshold, THRESHOLD_KINDS, f"{label}.threshold")
        for key in {"single_or_aggregate": ("single", "aggregate"), "aggregate_fy": ("aggregate",), "per_month": ("amount",), "none": ()}[kind]:
            _decimal(threshold.get(key), f"{label}.threshold.{key}")
        if "other" not in nature["rates"] or set(nature["rates"]) - DEDUCTEE_CLASSES:
            raise RulePackError(f"{label}.rates must use {sorted(DEDUCTEE_CLASSES)} and include 'other'")
        for cls, value in nature["rates"].items():
            _decimal(value, f"{label}.rates.{cls}")
        for name in nature.get("tally_names", ()):
            key = _norm_name(name)
            if key in seen_names and seen_names[key] != code:
                raise RulePackError(f"Tally nature '{name}' maps to both {seen_names[key]} and {code}")
            seen_names[key] = code
    return RulePack(
        pack=data["pack"],
        version=data["version"],
        law=data["law"],
        effective_from=start,
        effective_to=end,
        approved_by=data.get("approved_by") or None,
        sha256=sha256,
        data=data,
    )


def load_file(path: Path) -> RulePack:
    raw = path.read_bytes()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RulePackError(f"{path.name} is not valid JSON") from exc
    return validate(data, hashlib.sha256(raw).hexdigest())


@lru_cache(maxsize=1)
def all_packs() -> tuple[RulePack, ...]:
    packs = tuple(sorted((load_file(path) for path in PACK_DIR.glob("*.json")), key=lambda p: (p.law, p.effective_from)))
    for earlier, later in zip(packs, packs[1:]):
        if earlier.law == later.law and later.effective_from <= earlier.effective_to:
            raise RulePackError(f"packs {earlier.version} and {later.version} overlap")
    return packs


def pack_for_date(on: date) -> RulePack:
    for pack in all_packs():
        if pack.effective_from <= on <= pack.effective_to:
            return pack
    raise RulePackError(f"no TDS rule pack covers {on.isoformat()}")


def pack_by_version(pack: str, version: str) -> RulePack:
    for item in all_packs():
        if item.pack == pack and item.version == version:
            return item
    raise RulePackError(f"rule pack {pack} {version} is not installed")
