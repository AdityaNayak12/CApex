"""Versioned, effective-dated PF and ESI rule packs (one per scheme per financial year).

Like app/tds/rulepack.py: the law lives in JSON, the engine only knows the
closed set of mechanisms validated here, and every run records the pack hash.
"""

from __future__ import annotations

import calendar
import hashlib
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Any

PACK_DIR = Path(__file__).parent / "packs"
SHARE_TESTS = {"labour_due_date", "return_due_date"}
REQUIRED = ("pack", "version", "law", "effective_from", "effective_to", "wage_ceiling", "rates", "due_day", "interest_rate", "damages", "employee_share_test", "employer_share_test", "tolerances")
RATES = {"pf": ("employee", "employer", "employer_eps", "edli", "admin"), "esi": ("employee", "employer")}
DAMAGES_CAPS = {None, "arrears"}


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


def _date(value: Any, label: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise RulePackError(f"{label} must be an ISO date") from exc


def month_end(month: str) -> date:
    year, number = (int(part) for part in month.split("-"))
    return date(year, number, calendar.monthrange(year, number)[1])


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
    def tolerance(self) -> Decimal:
        return Decimal(self.data["tolerances"]["amount"])

    def rate(self, name: str) -> Decimal:
        return Decimal(self.data["rates"][name])

    @property
    def admin_minimum(self) -> Decimal:
        """Least EPF admin charge (A/c 2) for a month; PF packs only."""
        return Decimal(self.data["admin_minimum"])

    @property
    def interest_rate(self) -> Decimal:
        return Decimal(self.data["interest_rate"])

    def ceiling(self, month: str) -> Decimal:
        # shortcut: the ceiling in force on the last day of the wage month applies to the whole month
        # (so September 2026 uses Rs 25,000); switch to a day-weighted split if EPFO guidance says otherwise.
        on = month_end(month)
        amount = None
        for step in self.data["wage_ceiling"]:
            if date.fromisoformat(step["from"]) <= on:
                amount = Decimal(step["amount"])
        if amount is None:
            raise RulePackError(f"rule pack {self.version} has no wage ceiling for {month}")
        return amount

    def fifty_percent_rule(self, month: str) -> bool:
        start = self.data.get("wages_50pct_rule_from")
        return bool(start) and month_end(month) >= date.fromisoformat(start)

    def due_date(self, month: str) -> date:
        end = month_end(month)
        year, number = (end.year + 1, 1) if end.month == 12 else (end.year, end.month + 1)
        return date(year, number, int(self.data["due_day"]))

    @property
    def damages_capped(self) -> bool:
        """Damages may not exceed the arrears they are levied on."""
        return self.data["damages"].get("cap") == "arrears"

    def damages_rate(self, months_late: Decimal) -> Decimal:
        for band in self.data["damages"]["bands"]:
            if band["below_months"] is None or months_late < Decimal(band["below_months"]):
                return Decimal(band["rate"])
        raise RulePackError("damages bands must end with an open band")

    @property
    def share_test(self) -> dict[str, Any]:
        return self.data["employee_share_test"]

    @property
    def employer_test(self) -> dict[str, Any]:
        """Employer share is deductible if paid by the return due date (s.43B of the 1961 Act, s.37 of the 2025 Act)."""
        return self.data["employer_share_test"]

    def describe(self) -> dict[str, Any]:
        return {
            "pack": self.pack, "version": self.version, "law": self.law,
            "effective_from": self.effective_from.isoformat(), "effective_to": self.effective_to.isoformat(),
            "approved_by": self.approved_by, "signed_off": self.signed_off, "sha256": self.sha256,
            "notes": self.data.get("notes"), "sources": self.data.get("sources", []),
        }


def validate(data: dict[str, Any], sha256: str) -> RulePack:
    for key in REQUIRED:
        if key not in data:
            raise RulePackError(f"rule pack is missing '{key}'")
    start, end = _date(data["effective_from"], "effective_from"), _date(data["effective_to"], "effective_to")
    if end < start:
        raise RulePackError("effective_to is before effective_from")
    steps = data["wage_ceiling"]
    if not steps or _date(steps[0]["from"], "wage_ceiling.from") > start:
        raise RulePackError("wage_ceiling must start on or before effective_from")
    previous = None
    for step in steps:
        on = _date(step["from"], "wage_ceiling.from")
        if previous and on <= previous:
            raise RulePackError("wage_ceiling steps must be in date order")
        previous = on
        _decimal(step["amount"], "wage_ceiling.amount")
    if data["pack"] not in RATES:
        raise RulePackError(f"pack '{data['pack']}' is not a registered scheme")
    if data["pack"] == "pf":
        _date(data.get("wages_50pct_rule_from"), "wages_50pct_rule_from")
        _decimal(data.get("admin_minimum"), "admin_minimum")
    for name in RATES[data["pack"]]:
        _decimal(data["rates"].get(name), f"rates.{name}")
    if not 1 <= int(data["due_day"]) <= 28:
        raise RulePackError("due_day must be between 1 and 28")
    _decimal(data["interest_rate"], "interest_rate")
    if data["damages"].get("cap") not in DAMAGES_CAPS:
        raise RulePackError(f"damages cap '{data['damages'].get('cap')}' is not a registered mechanism")
    bands = data["damages"].get("bands") or []
    if not bands or bands[-1]["below_months"] is not None:
        raise RulePackError("damages bands must end with an open band (below_months null)")
    for band in bands:
        _decimal(band["rate"], "damages.rate")
        if band["below_months"] is not None:
            _decimal(band["below_months"], "damages.below_months")
    test = data["employee_share_test"]
    if test.get("kind") not in SHARE_TESTS:
        raise RulePackError(f"employee_share_test kind '{test.get('kind')}' is not a registered mechanism")
    if test["kind"] == "return_due_date":
        _date(test.get("date"), "employee_share_test.date")
    _date(data["employer_share_test"].get("date"), "employer_share_test.date")
    _decimal(data["tolerances"].get("amount"), "tolerances.amount")
    return RulePack(pack=data["pack"], version=data["version"], law=data["law"], effective_from=start, effective_to=end,
                    approved_by=data.get("approved_by") or None, sha256=sha256, data=data)


def load_file(path: Path) -> RulePack:
    raw = path.read_bytes()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RulePackError(f"{path.name} is not valid JSON") from exc
    return validate(data, hashlib.sha256(raw).hexdigest())


@lru_cache(maxsize=1)
def all_packs() -> tuple[RulePack, ...]:
    packs = tuple(sorted((load_file(path) for path in PACK_DIR.glob("*.json")), key=lambda p: (p.pack, p.effective_from)))
    for earlier, later in zip(packs, packs[1:]):
        if earlier.pack == later.pack and later.effective_from <= earlier.effective_to:
            raise RulePackError(f"packs {earlier.version} and {later.version} overlap")
    return packs


def pack_by_version(pack: str, version: str) -> RulePack:
    for item in all_packs():
        if item.pack == pack and item.version == version:
            return item
    raise RulePackError(f"{pack.upper()} rule pack {version} is not installed")


def pack_for_date(on: date, pack: str = "pf") -> RulePack:
    for item in all_packs():
        if item.pack == pack and item.effective_from <= on <= item.effective_to:
            return item
    raise RulePackError(f"no {pack.upper()} rule pack covers {on.isoformat()}")
