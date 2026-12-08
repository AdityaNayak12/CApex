"""Structured disclosure inputs for the notes to the financial statements.

A pack declares each form's fields as data. Validation, the cross-checks
between fields, and the totals a note ties to its face line are code, named
by the pack, so a typo in a pack fails on load instead of at release.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Iterable, Mapping

FIELD_TYPES = {"text", "longtext", "money", "number", "percent", "date", "bool", "enum", "ledger", "table"}
MAX_TEXT = 4000
MAX_ROWS = 500
ZERO = Decimal("0")


def _d(value: Any) -> Decimal:
    return Decimal(str(value)) if value not in (None, "") else ZERO


def _scalar(field: Mapping[str, Any], value: Any, ledger_ids: set[int], where: str, enforce: bool = True) -> Any:
    label = f"{where}{field.get('label', field['name'])}"
    if value is None or value == "":
        if field.get("required") and enforce:
            raise ValueError(f"Answer '{label}'" if label.endswith("?") else f"{label} is required")
        return None
    kind = field["type"]
    if kind in ("text", "longtext"):
        text = str(value).strip()
        if len(text) > MAX_TEXT:
            raise ValueError(f"{label} is longer than {MAX_TEXT} characters")
        if not text and field.get("required") and enforce:
            raise ValueError(f"{label} is required")
        return text or None
    if kind in ("money", "number", "percent"):
        try:
            number = Decimal(str(value).replace(",", ""))
        except InvalidOperation as exc:
            raise ValueError(f"{label} must be a number") from exc
        if not number.is_finite() or (kind == "percent" and not ZERO <= number <= 100):
            raise ValueError(f"{label} must be {'between 0 and 100' if kind == 'percent' else 'a number'}")
        return format(number, "f")
    if kind == "date":
        try:
            return date.fromisoformat(str(value)).isoformat()
        except ValueError as exc:
            raise ValueError(f"{label} must be a date (YYYY-MM-DD)") from exc
    if kind == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{label} must be true or false")
        return value
    if kind == "enum":
        if value not in field["options"]:
            raise ValueError(f"{label} must be one of: {', '.join(field['options'])}")
        return value
    if kind == "ledger":
        try:
            ledger_id = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{label} must be a ledger") from exc
        if ledger_id not in ledger_ids:
            raise ValueError(f"{label} is not a ledger of this entity")
        return ledger_id
    raise ValueError(f"{label} has unknown type {kind}")


def validate(form: Mapping[str, Any], payload: Mapping[str, Any], ledger_ids: Iterable[int], *, drafting: bool = False) -> dict[str, Any]:
    """Return the payload cleaned to the form's fields, or raise ValueError listing every problem.

    A draft may leave required answers blank and skip the completeness checks;
    types and the consistency checks always apply. Confirming enforces everything.
    """
    if not isinstance(payload, Mapping):
        raise ValueError("Disclosure payload must be an object")
    ledger_ids = set(ledger_ids)
    errors: list[str] = []
    cleaned: dict[str, Any] = {}
    for field in form["fields"]:
        value = payload.get(field["name"])
        if field["type"] != "table":
            try:
                cleaned[field["name"]] = _scalar(field, value, ledger_ids, "", not drafting)
            except ValueError as exc:
                errors.append(str(exc))
            continue
        rows = value or []
        if not isinstance(rows, list) or len(rows) > MAX_ROWS:
            errors.append(f"{field['label']} must be a list of at most {MAX_ROWS} rows")
            continue
        if field.get("required") and not rows and not drafting:
            errors.append(f"{field['label']} needs at least one row")
        table = []
        for number, row in enumerate(rows, start=1):
            if not isinstance(row, Mapping):
                errors.append(f"{field['label']} row {number} must be an object")
                continue
            clean_row = {}
            for column in field["columns"]:
                try:
                    clean_row[column["name"]] = _scalar(column, row.get(column["name"]), ledger_ids, f"{field['label']} row {number}: ", not drafting)
                except ValueError as exc:
                    errors.append(str(exc))
            table.append(clean_row)
        cleaned[field["name"]] = table
    if not errors and form["code"] in CROSS_CHECKS:
        errors += CROSS_CHECKS[form["code"]](cleaned)
    if not errors and not drafting and form["code"] in COMPLETENESS:
        errors += COMPLETENESS[form["code"]](cleaned)
    if errors:
        raise ValueError("; ".join(errors))
    return cleaned


# ---------------------------------------------------------------- cross-checks between fields

def _share_capital_errors(payload: Mapping[str, Any]) -> list[str]:
    issued: dict[str, Decimal] = {}
    for row in payload.get("issued") or ():
        issued[str(row.get("class_name") or "").casefold()] = issued.get(str(row.get("class_name") or "").casefold(), ZERO) + _d(row.get("number"))
    errors = []
    for table, label in (("holders_over_5", "Shareholder"), ("promoters", "Promoter")):
        for row in payload.get(table) or ():
            held, cls = _d(row.get("number")), str(row.get("class_name") or "")
            if held > issued.get(cls.casefold(), ZERO):
                errors.append(f"{label} {row.get('name')} holds {held} {cls} shares, more than the {issued.get(cls.casefold(), ZERO)} issued")
    return errors


def _related_party_errors(payload: Mapping[str, Any]) -> list[str]:
    names = {str(row.get("name") or "").casefold() for row in payload.get("parties") or ()}
    return [
        f"Transaction with {row.get('party')} names a party not in the related-party list"
        for row in payload.get("transactions") or ()
        if str(row.get("party") or "").casefold() not in names
    ]


def _partner_errors(payload: Mapping[str, Any]) -> list[str]:
    owners = payload.get("owners") or ()
    errors = []
    total = sum((_d(row.get("share")) for row in owners), ZERO)
    if owners and total != 100:
        errors.append(f"Profit shares total {total}%, not 100%")
    ledgers = [row.get(column) for row in owners for column in ("capital_ledger", "current_ledger") if row.get(column) is not None]
    if len(ledgers) != len(set(ledgers)):
        errors.append("Each capital or current account ledger belongs to one owner only")
    return errors


CROSS_CHECKS: dict[str, Callable[[Mapping[str, Any]], list[str]]] = {
    "share_capital": _share_capital_errors,
    "related_parties": _related_party_errors,
    "partners": _partner_errors,
}


def _regulatory_gaps(payload: Mapping[str, Any]) -> list[str]:
    """A "no" or a difference that Schedule III asks to be explained must come with its details."""
    gaps = []
    if payload.get("assets_realisable") == "no" and not payload.get("assets_shortfall"):
        gaps.append("Say which assets are worth less than stated on realisation, and by how much")
    if payload.get("title_deeds_in_company_name") == "no" and not payload.get("title_deeds"):
        gaps.append("List the properties whose title deeds are not in the company's name")
    for row in payload.get("quarterly_returns") or ():
        if _d(row.get("amount_per_books")) != _d(row.get("amount_per_return")) and not row.get("reason"):
            gaps.append(f"Explain the difference in the quarterly return for {row.get('quarter') or 'a quarter'}")
    if payload.get("csr_applicable") == "yes" and _d(payload.get("csr_spent")) < _d(payload.get("csr_required")) and not payload.get("csr_shortfall_reason"):
        gaps.append("Give the reason for the CSR shortfall")
    for question, details in REGULATORY_DETAILS.items():
        if payload.get(question) == "yes" and not payload.get(details):
            gaps.append(f"Give details for '{question.replace('_', ' ')}'")
    return gaps


# A "yes" to these needs its details field filled.
REGULATORY_DETAILS = {
    "benami_proceedings": "benami_details",
    "wilful_defaulter": "wilful_defaulter_details",
    "charges_pending": "charges_details",
    "funds_routed_through_intermediaries": "fund_utilisation_details",
    "undisclosed_income": "undisclosed_income_details",
    "crypto_held": "crypto_details",
}

COMPLETENESS: dict[str, Callable[[Mapping[str, Any]], list[str]]] = {
    "regulatory_information": _regulatory_gaps,
}


# ---------------------------------------------------------------- totals a note ties to its face line

def _paid_up(payload: Mapping[str, Any]) -> Decimal:
    return sum((_d(row.get("number")) * _d(row.get("paid_up_per_share")) for row in payload.get("issued") or ()), ZERO)


def _net_block(kind: str) -> Callable[[Mapping[str, Any]], Decimal]:
    def total(payload: Mapping[str, Any]) -> Decimal:
        return sum((
            _d(r.get("gross_opening")) + _d(r.get("additions")) - _d(r.get("disposals"))
            - (_d(r.get("dep_opening")) + _d(r.get("dep_for_year")) - _d(r.get("dep_on_disposals")))
            for r in payload.get("assets") or () if r.get("kind") == kind
        ), ZERO)
    return total


def _cwip_ageing(payload: Mapping[str, Any]) -> Decimal:
    return sum((_d(row.get(c)) for row in payload.get("projects") or () for c in ("less_than_1", "years_1_2", "years_2_3", "more_than_3")), ZERO)


def _auditor_payments(payload: Mapping[str, Any]) -> Decimal:
    return sum((_d(payload.get(name)) for name in ("as_auditor", "taxation", "company_law", "management", "other_services", "reimbursement")), ZERO)


TIES: dict[str, Callable[[Mapping[str, Any]], Decimal]] = {
    "auditor_payments_total": _auditor_payments,
    "cwip_ageing_total": _cwip_ageing,
    "share_capital_paid_up": _paid_up,
    "ppe_tangible_net_block": _net_block("tangible"),
    "ppe_intangible_net_block": _net_block("intangible"),
}
