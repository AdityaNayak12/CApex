"""Scrutiny rule packs as data.

A pack names the checks it adds on top of the core rules. Each check names a
mechanism kind from the closed registry below; a pack that names any other
kind is rejected at load time, so packs can never carry code.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from app.rules.compliance import sa_570_going_concern_check
from app.rules.forensics import run_forensic_checks
from app.rules.manufacturing import manufacturing_gross_margin_shift, manufacturing_low_inventory_movement

PACK_DIR = Path(__file__).parent / "packs"
# Ids match the lowercased labels the setup screen has always stored, so existing entities need no migration.
SECTORS: tuple[dict[str, str], ...] = tuple(json.loads((Path(__file__).parent / "sectors.json").read_text())["sectors"])
SECTOR_IDS = frozenset(sector["id"] for sector in SECTORS)

# Each mechanism takes (tb, entries, settings); tb is (entity, accounts, snapshots, period_start, period_end).
MECHANISMS: dict[str, Callable[..., list]] = {
    "sa570_going_concern": lambda tb, entries, settings: sa_570_going_concern_check(*tb),
    "low_inventory_movement": lambda tb, entries, settings: manufacturing_low_inventory_movement(*tb),
    "gross_margin_shift": lambda tb, entries, settings: manufacturing_gross_margin_shift(*tb),
    "forensic_journals": lambda tb, entries, settings: (
        [] if entries is None else run_forensic_checks(
            tb[0], entries, tb[3], tb[4], settings,
            closing_balances={s.ledger_account_id: s.closing_balance for s in tb[2] if s.entity_id == tb[0].id and s.period_start == tb[3]},
        )
    ),
}
# Kinds that read journal entries, so the caller must load them.
JOURNAL_KINDS = {"forensic_journals"}


class RulePackError(ValueError):
    pass


@dataclass(frozen=True)
class RulePack:
    name: str
    version_tags: tuple[str, ...]
    sectors: tuple[str, ...]
    kinds: tuple[str, ...]

    @property
    def needs_entries(self) -> bool:
        return any(kind in JOURNAL_KINDS for kind in self.kinds)

    def snapshot(self) -> dict[str, Any]:
        return {"name": self.name, "version_tags": list(self.version_tags), "sectors": list(self.sectors), "kinds": list(self.kinds)}

    @classmethod
    def from_snapshot(cls, data: dict[str, Any]) -> "RulePack":
        unknown = set(data["kinds"]) - MECHANISMS.keys()
        if unknown:
            raise RulePackError(f"pinned rule pack '{data['name']}' uses removed check kind(s) {sorted(unknown)}")
        return cls(name=data["name"], version_tags=tuple(data["version_tags"]), sectors=tuple(data["sectors"]), kinds=tuple(data["kinds"]))


def _parse(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text())
    if data.get("pack") != path.stem:
        raise RulePackError(f"{path.name}: 'pack' must match the file name")
    if not isinstance(data.get("version"), str) or not data["version"]:
        raise RulePackError(f"{path.name}: 'version' is required")
    unknown = set(data.get("sectors", [])) - SECTOR_IDS
    if unknown:
        raise RulePackError(f"{path.name}: unknown sector(s) {sorted(unknown)}")
    for check in data.get("checks", []):
        if check.get("kind") not in MECHANISMS:
            raise RulePackError(f"{path.name}: check kind '{check.get('kind')}' is not a registered mechanism")
    return data


def _resolve(name: str, raw: dict[str, dict[str, Any]], seen: tuple[str, ...] = ()) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Version tags and check kinds of a pack, its includes first."""
    if name in seen:
        raise RulePackError(f"rule pack include cycle: {' -> '.join(seen + (name,))}")
    if name not in raw:
        raise RulePackError(f"rule pack '{seen[-1]}' includes unknown pack '{name}'")
    tags: tuple[str, ...] = ()
    kinds: tuple[str, ...] = ()
    for include in raw[name].get("includes", []):
        more_tags, more_kinds = _resolve(include, raw, seen + (name,))
        tags += more_tags
        kinds += more_kinds
    return tags + (raw[name]["version"],), kinds + tuple(check["kind"] for check in raw[name].get("checks", []))


def load_dir(directory: Path) -> dict[str, RulePack]:
    raw = {path.stem: _parse(path) for path in sorted(directory.glob("*.json"))}
    packs = {}
    for name, data in raw.items():
        tags, kinds = _resolve(name, raw)
        packs[name] = RulePack(name=name, version_tags=tags, sectors=tuple(data.get("sectors", [])), kinds=kinds)
    return packs


@lru_cache(maxsize=1)
def all_packs() -> dict[str, RulePack]:
    return load_dir(PACK_DIR)


def get_pack(name: "str | RulePack | None") -> RulePack | None:
    """The named pack, or None for no pack or a name no pack file defines (core rules only). A RulePack passes through."""
    if isinstance(name, RulePack):
        return name
    return all_packs().get(name) if name else None
