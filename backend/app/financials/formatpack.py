"""Versioned financial statement format packs.

A pack holds a statement format (line items, Tally group suggestions,
presentation reclassifications) as data, so a Schedule III amendment is a
pack change, not an engine change. Packs are validated on load.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

PACK_DIR = Path(__file__).parent / "packs"
SIDES = {"debit", "credit"}


class FormatPackError(ValueError):
    pass


def _canon(value: str | None) -> str:
    return " ".join(str(value or "").split()).casefold()


@dataclass(frozen=True)
class FormatPack:
    pack: str
    version: str
    title: str
    sha256: str
    data: dict[str, Any]
    sections: dict[str, dict[str, Any]]
    line_items: dict[str, dict[str, Any]]

    def line(self, code: str) -> dict[str, Any]:
        try:
            return self.line_items[code]
        except KeyError as exc:
            raise FormatPackError(f"'{code}' is not a line item in {self.pack} {self.version}") from exc

    @property
    def group_rules(self) -> dict[str, str]:
        return {_canon(name): code for name, code in self.data["group_rules"].items()}

    @property
    def keyword_rules(self) -> list[dict[str, Any]]:
        return self.data["keyword_rules"]

    @property
    def reclassifications(self) -> list[dict[str, Any]]:
        return self.data["reclassifications"]

    @property
    def profit_carried_to(self) -> str:
        return self.data["profit_carried_to"]

    def summary(self) -> dict[str, Any]:
        return {
            "pack": self.pack,
            "version": self.version,
            "title": self.title,
            "sha256": self.sha256,
            "signed_off": bool(self.data.get("approved_by")),
            "line_items": [{"code": code, **{k: v for k, v in item.items() if k != "code"}} for code, item in self.line_items.items()],
        }


def _build(raw: bytes) -> FormatPack:
    data = json.loads(raw)
    sections: dict[str, dict[str, Any]] = {}
    for section in data["sections"]:
        if section["code"] in sections:
            raise FormatPackError(f"duplicate section {section['code']}")
        parent = section.get("parent")
        if parent:
            if parent not in sections:
                raise FormatPackError(f"section {section['code']} names unknown parent {parent}")
            section = {**section, "statement": sections[parent]["statement"], "side": sections[parent]["side"]}
        if section.get("statement") not in {"balance_sheet", "profit_loss"} or section.get("side") not in SIDES:
            raise FormatPackError(f"section {section['code']} needs a statement and a side")
        sections[section["code"]] = section
    line_items: dict[str, dict[str, Any]] = {}
    for item in data["line_items"]:
        section = sections.get(item["section"])
        if section is None or item["code"] in line_items:
            raise FormatPackError(f"line item {item['code']} is duplicated or names an unknown section")
        line_items[item["code"]] = {**item, "statement": section["statement"], "side": section["side"]}
    referenced = [data["profit_carried_to"], *data["group_rules"].values(), *(rule["code"] for rule in data["keyword_rules"])]
    for rule in data["reclassifications"]:
        if rule["when"] not in SIDES:
            raise FormatPackError(f"reclassification {rule['code']} has an unknown side")
        referenced += [rule["from"], rule["to"]]
    for code in referenced:
        if code not in line_items:
            raise FormatPackError(f"pack references unknown line item {code}")
    if line_items[data["profit_carried_to"]]["statement"] != "balance_sheet":
        raise FormatPackError("profit must be carried to a balance sheet line")
    return FormatPack(data["pack"], data["version"], data["title"], hashlib.sha256(raw).hexdigest(), data, sections, line_items)


@lru_cache(maxsize=None)
def load(name: str) -> FormatPack:
    path = PACK_DIR / f"{name}.json"
    if not path.is_file():
        raise FormatPackError(f"unknown format pack '{name}'")
    return _build(path.read_bytes())


def all_packs() -> list[FormatPack]:
    return [load(path.stem) for path in sorted(PACK_DIR.glob("*.json"))]


DEFAULT_PACK = "schedule_iii_div1"
