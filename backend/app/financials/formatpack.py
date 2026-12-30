"""Versioned financial statement format packs.

A pack holds a statement format (line items, Tally group suggestions,
presentation reclassifications) as data, so a Schedule III amendment is a
pack change, not an engine change. Packs are validated on load.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Any

from app.financials.disclosures import FIELD_TYPES, TIES

PACK_DIR = Path(__file__).parent / "packs"
SIDES = {"debit", "credit"}
CONSTITUTIONS = ("company", "partnership", "proprietorship", "llp", "trust", "aop")


class FormatPackError(ValueError):
    pass


def _canon(value: str | None) -> str:
    return " ".join(str(value or "").split()).casefold()


# Zoho Books gives an account's type as its group. Income, Expense, Equity and the 'Other' asset and liability types are
# left out: each holds ledgers of several heads (Interest Income can be of type Income).
ZOHO_ACCOUNT_TYPES = {
    "Accounts Receivable": "BS.CA.TR", "Cash": "BS.CA.CCE", "Bank": "BS.CA.CCE", "Stock": "BS.CA.INV", "Other Current Asset": "BS.CA.OCA",
    "Fixed Asset": "BS.NCA.PPE", "Deferred Tax Asset": "BS.NCA.DTA", "Accounts Payable": "BS.CL.TP", "Other Current Liability": "BS.CL.OCL",
    "Long Term Liability": "BS.NCL.LTB", "Deferred Tax Liability": "BS.NCL.DTL", "Cost Of Goods Sold": "PL.EX.PUR",
}


def plain_group(value: str | None) -> str:
    """A group name without the ways a statement caption is respelt: 'Property, Plant & Equipment', 'Long term borrowings'."""
    return _canon(re.sub(r"\(net\)|[-,]", " ", _canon(value).replace("&", " and ")))


FILLERS = frozenset("a and by for from given held in net of on or s the to under year".split())


@lru_cache(maxsize=4096)
def words(value: str) -> frozenset[str]:
    """The words of a name in the singular, without fillers: 'Reserves & Surplus' and 'RESERVE AND SURPLUS' are the same."""
    singular = (re.sub(r"(?<=[a-z]{3})s$", "", re.sub(r"ies$", "y", word)) for word in re.findall(r"[a-z]+", value.casefold()))
    return frozenset(singular) - FILLERS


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

    @cached_property
    def caption_words(self) -> dict[str, frozenset[str]]:
        return {code: words(item["label"]) for code, item in self.line_items.items()}

    @cached_property
    def group_rules(self) -> dict[str, str]:
        """Line code by plain_group: the pack's Tally groups, then the statement's own captions, then Zoho's account types."""
        captions = {item["label"]: code for code, item in self.line_items.items()}
        return {plain_group(name): code for names in (ZOHO_ACCOUNT_TYPES, captions, self.data["group_rules"]) for name, code in names.items()}

    @property
    def keyword_rules(self) -> list[dict[str, Any]]:
        return self.data["keyword_rules"]

    @cached_property
    def keyword_matchers(self) -> list[tuple[str, set[str], re.Pattern[str]]]:
        """keyword_rules as (line code, groups it is limited to, whole-word pattern), compiled once for all ledgers."""
        return [
            (rule["code"], {_canon(group) for group in rule.get("groups", ())}, re.compile(rf"(?<!\w)(?:{'|'.join(re.escape(_canon(word)) for word in rule['contains'])})(?!\w)"))
            for rule in self.keyword_rules if rule["contains"]
        ]

    @property
    def reclassifications(self) -> list[dict[str, Any]]:
        return self.data["reclassifications"]

    @property
    def profit_carried_to(self) -> str:
        return self.data["profit_carried_to"]

    @property
    def forms(self) -> dict[str, dict[str, Any]]:
        return {form["code"]: form for form in self.data.get("forms", ())}

    @property
    def notes(self) -> list[dict[str, Any]]:
        return self.data.get("notes", [])

    @property
    def cash_flow(self) -> dict[str, Any] | None:
        return self.data.get("cash_flow")

    @property
    def current_maturity(self) -> dict[str, Any] | None:
        return self.data.get("current_maturity")

    @property
    def rounding(self) -> dict[str, Any] | None:
        return self.data.get("rounding")

    @property
    def profit_label(self) -> str:
        return self.data.get("profit_label", "Surplus: profit for the year")

    def summary(self) -> dict[str, Any]:
        return {
            "pack": self.pack,
            "version": self.version,
            "title": self.title,
            "sha256": self.sha256,
            "signed_off": bool(self.data.get("approved_by")),
            "constitutions": self.data.get("constitutions", []),
            "rounding_units": list((self.rounding or {}).get("units", {})),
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
    referenced = [data["profit_carried_to"], *data["group_rules"].values(), *ZOHO_ACCOUNT_TYPES.values(), *(rule["code"] for rule in data["keyword_rules"])]
    for rule in data["reclassifications"]:
        if rule["when"] not in SIDES:
            raise FormatPackError(f"reclassification {rule['code']} has an unknown side")
        referenced += [rule["from"], rule["to"]]
    maturity = data.get("current_maturity")
    if maturity:
        referenced += [maturity["from"], maturity["to"]]
    for code in referenced:
        if code not in line_items:
            raise FormatPackError(f"pack references unknown line item {code}")
    if line_items[data["profit_carried_to"]]["statement"] != "balance_sheet":
        raise FormatPackError("profit must be carried to a balance sheet line")
    _add_sub_heads(data, line_items)
    _check_notes(data, line_items)
    _check_rounding(data, line_items)
    _check_eps(data)
    _check_cash_flow(data, line_items)
    if not set(data.get("constitutions", ())) <= set(CONSTITUTIONS):
        raise FormatPackError("pack names an unknown constitution")
    return FormatPack(data["pack"], data["version"], data["title"], hashlib.sha256(raw).hexdigest(), data, sections, line_items)


def _check_fields(form: dict[str, Any]) -> dict[str, dict[str, Any]]:
    fields = {}
    for field in form["fields"]:
        for item in [field, *field.get("columns", ())]:
            if item["type"] not in FIELD_TYPES or (item["type"] == "enum" and not item.get("options")):
                raise FormatPackError(f"form {form['code']} field {item['name']} has a bad type")
            if item is not field and item["type"] == "table":
                raise FormatPackError(f"form {form['code']} nests a table in {field['name']}")
        fields[field["name"]] = field
    return fields


def _check_notes(data: dict[str, Any], line_items: dict[str, dict[str, Any]]) -> None:
    """Every line item sits in exactly one note, in face order; every form, tie and split a note names exists."""
    forms = {form["code"]: _check_fields(form) for form in data.get("forms", ())}
    if not data.get("notes"):
        return
    placed: dict[str, str] = {}
    for note in data["notes"]:
        for code in note.get("lines", ()):
            if code not in line_items or code in placed:
                raise FormatPackError(f"note {note['code']} names unknown or already-placed line {code}")
            placed[code] = note["code"]
        if note.get("form") and note["form"] not in forms:
            raise FormatPackError(f"note {note['code']} names unknown form {note['form']}")
        if note.get("tie") and (note["tie"] not in TIES or not note.get("form")):
            raise FormatPackError(f"note {note['code']} names unknown tie {note['tie']} or has no form")
        if note.get("tie_head") and not any(note["tie_head"] in {h["code"] for h in data.get("sub_heads", {}).get(code, {}).get("heads", ())} for code in note.get("lines", ())):
            raise FormatPackError(f"note {note['code']} ties to unknown sub-head {note['tie_head']}")
        if note.get("allocate") and (note["allocate"] != "partners" or note.get("form") != "partners"):
            raise FormatPackError(f"note {note['code']} allocates without the partners form")
        if not set(note.get("extra_forms", ())) <= set(forms):
            raise FormatPackError(f"note {note['code']} names an unknown extra form")
        if note.get("ageing"):
            setup = data.get("ageing", {}).get(note["ageing"])
            if setup is None or setup["line"] not in note.get("lines", ()) or "max_days" in setup["buckets"][-1]:
                raise FormatPackError(f"note {note['code']} ages {note['ageing']} without a matching open-ended bucket set")
        split = note.get("split")
        if split:
            table = forms.get(note.get("form"), {}).get(split["table"])
            columns = {c["name"]: c["type"] for c in (table or {}).get("columns", ())}
            if table is None or "ledger" not in columns.values() or (split.get("field") and columns.get(split["field"]) != "bool"):
                raise FormatPackError(f"note {note['code']} splits on a table without a ledger column or bool field")
    _check_ratios(data, line_items, forms)
    maturity = data.get("current_maturity")
    if maturity:
        table = forms.get(maturity["form"], {}).get(maturity["table"])
        columns = {c["name"]: c["type"] for c in (table or {}).get("columns", ())}
        if columns.get(maturity["ledger_column"]) != "ledger" or columns.get(maturity["column"]) != "money":
            raise FormatPackError("current_maturity names a form column that is missing or of the wrong type")
    missing = sorted(set(line_items) - set(placed))
    if missing:
        raise FormatPackError(f"line items not in any note: {', '.join(missing)}")
    # Notes are numbered in pack order, so they must follow the face, or note numbers jump about.
    if list(placed) != [code for code in line_items if code in placed]:
        raise FormatPackError("notes must list line items in the order they appear on the face")


SUB_HEAD_FORM = "note_classification"


def sub_head_option(line_label: str, head_label: str) -> str:
    return f"{line_label}: {head_label}"


def _add_sub_heads(data: dict[str, Any], line_items: dict[str, dict[str, Any]]) -> None:
    """Check the Schedule III sub-heads each note line splits into, and add the form that moves a ledger between them.

    The form and its place on the notes are built here, so its options cannot drift from the sub-heads.
    """
    sub_heads = data.get("sub_heads")
    if not sub_heads:
        return
    reclass_codes = {rule["code"] for rule in data["reclassifications"]}
    options = []
    for code, setup in sub_heads.items():
        heads = [head["code"] for head in setup.get("heads", ())]
        if code not in line_items or not heads or len(heads) != len(set(heads)) or setup.get("default") not in heads:
            raise FormatPackError(f"sub_heads for {code} need a known line, unique heads and a default head")
        for rule in setup.get("rules", ()):
            if rule.get("head") not in heads or not (rule.keys() & {"groups", "contains", "keys", "reclass"}) or not set(rule.get("reclass", ())) <= reclass_codes:
                raise FormatPackError(f"sub_heads for {code} have a bad rule {rule}")
        if any(head.get("club_small") and not (head.get("itemise") and data.get("materiality")) for head in setup["heads"]):
            raise FormatPackError(f"sub_heads for {code} club small items without itemising or a materiality setting")
        options += [sub_head_option(line_items[code]["label"], head["label"]) for head in setup["heads"]]
    if len(options) != len(set(options)):
        raise FormatPackError("sub-head labels must be unique within a line")
    data.setdefault("forms", []).append({
        "code": SUB_HEAD_FORM,
        "title": "Classification of ledgers within notes",
        "fields": [{"name": "ledgers", "label": "Ledgers to move to another sub-head", "type": "table", "columns": [
            {"name": "ledger", "label": "Ledger", "type": "ledger", "required": True},
            {"name": "sub_head", "label": "Show under", "type": "enum", "required": True, "options": options},
        ]}],
    })
    for note in data.get("notes", ()):
        if set(note.get("lines", ())) & set(sub_heads):
            note["extra_forms"] = [*note.get("extra_forms", ()), SUB_HEAD_FORM]


def _check_ratios(data: dict[str, Any], line_items: dict[str, dict[str, Any]], forms: dict[str, dict[str, dict[str, Any]]]) -> None:
    """Ratio terms name real lines, sections and ratio_inputs fields; explanation options are the ratio labels."""
    ratios = data.get("ratios")
    if not ratios:
        return
    fields = forms.get("ratio_inputs")
    if fields is None or not any(note.get("ratios") for note in data.get("notes", ())):
        raise FormatPackError("ratios need the ratio_inputs form and a note with ratios: true")
    sections = {section["code"] for section in data["sections"]}
    for ratio in ratios:
        if ratio.get("unit") not in ("times", "percent"):
            raise FormatPackError(f"ratio {ratio['code']} has no unit")
        for term in [*ratio["numerator"], *ratio["denominator"]]:
            known = {"lines": lambda v: set(v) <= set(line_items), "section": lambda v: v in sections, "profit": lambda v: True, "input": lambda v: v in fields and f"{v}_prior" in fields}
            kind = next((k for k in known if k in term), None)
            if kind is None or not known[kind](term[kind]) or ("scale_input" in term and term["scale_input"] not in fields):
                raise FormatPackError(f"ratio {ratio['code']} has a bad term {term}")
    options = next(c["options"] for c in fields["explanations"]["columns"] if c["name"] == "ratio")
    if options != [ratio["label"] for ratio in ratios]:
        raise FormatPackError("ratio explanation options must list the ratio labels in order")


def _check_rounding(data: dict[str, Any], line_items: dict[str, dict[str, Any]]) -> None:
    rounding = data.get("rounding")
    if not rounding:
        return
    units = rounding["units"]
    plug = line_items.get(rounding["plug_line"])
    # The engine adds the rounding difference on the equity-and-liabilities side.
    if plug is None or plug["statement"] != "balance_sheet" or plug["side"] != "credit":
        raise FormatPackError("rounding plug_line must be a balance sheet line on the credit side")
    if not rounding["bands"] or "below_total_income" in rounding["bands"][-1]:
        raise FormatPackError("the last rounding band must be open-ended")
    for band in rounding["bands"]:
        if not band["allowed"] or not set(band["allowed"]) <= set(units):
            raise FormatPackError("rounding band allows an unknown unit")
    general = next((f for f in data.get("forms", ()) if f["code"] == "general"), None)
    unit_field = next((f for f in (general or {}).get("fields", ()) if f["name"] == "rounding_unit"), None)
    if unit_field is None or set(unit_field["options"]) != set(units):
        raise FormatPackError("the general form's rounding_unit options must match the rounding units")


def _check_eps(data: dict[str, Any]) -> None:
    """EPS reads the weighted share counts, this year's and last year's, from number fields on one form."""
    eps = data.get("eps")
    if not eps:
        return
    form = next((f for f in data.get("forms", ()) if f["code"] == eps["form"]), None)
    types = {field["name"]: field["type"] for field in (form or {}).get("fields", ())}
    names = [eps["basic"], eps["diluted"], f"{eps['basic']}_prior", f"{eps['diluted']}_prior"]
    if any(types.get(name) != "number" for name in names):
        raise FormatPackError(f"eps needs number fields {', '.join(names)} on form {eps['form']}")


def _check_cash_flow(data: dict[str, Any], line_items: dict[str, dict[str, Any]]) -> None:
    """Every balance sheet line has exactly one cash flow role, or the statement cannot tie."""
    roles = data.get("cash_flow")
    if not roles:
        return
    placed = [code for role in ("cash", "working_capital", "deferred_tax", "fixed_assets", "investments", "borrowings", "equity") for code in roles[role]]
    balance_sheet = {code for code, item in line_items.items() if item["statement"] == "balance_sheet"}
    if sorted(placed) != sorted(balance_sheet) or len(placed) != len(set(placed)):
        raise FormatPackError(f"cash_flow roles must cover each balance sheet line once: {sorted(set(placed) ^ balance_sheet)}")
    if not {f["code"] for f in data.get("forms", ())} >= {"cash_flow_inputs", "ppe_movement"}:
        raise FormatPackError("cash_flow needs the cash_flow_inputs and ppe_movement forms")


@lru_cache(maxsize=None)
def load(name: str) -> FormatPack:
    path = PACK_DIR / f"{name}.json"
    if not path.is_file():
        raise FormatPackError(f"unknown format pack '{name}'")
    return _build(path.read_bytes())


def all_packs() -> list[FormatPack]:
    return [load(path.stem) for path in sorted(PACK_DIR.glob("*.json"))]


def pack_for(constitution: str | None) -> FormatPack:
    """The format pack for an entity's constitution."""
    if constitution is None:
        raise FormatPackError("Set the entity's constitution (company, partnership, ...) to choose a statement format")
    for pack in all_packs():
        if constitution in pack.data.get("constitutions", ()):
            return pack
    raise FormatPackError(f"No statement format for a {constitution} yet")
