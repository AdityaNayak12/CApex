"""Deterministic statutory reconciliation services and persistence models.

Imports are deliberately boring: CSV/XLSX rows are validated and retained,
while PDFs are retained as evidence only.  Nothing in this module scrapes a
portal or guesses values from a PDF.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import Enum
from pathlib import PurePath
from typing import Any, Iterable, Mapping, Optional, Sequence

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, LargeBinary, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.audit.planning import Engagement
from app.db.base import Base
from app.db.models import Entity, JournalLine, User
from app.ingestion import gst_returns, limits, sap_gst
from app.clock import utcnow


class ReconciliationKind(str, Enum):
    GST_2B_PURCHASES = "gst_2b_purchases"
    GSTR1_SALES = "gstr1_sales"
    GSTR3B_BOOKS = "gstr3b_books"
    TDS_26AS = "tds_26as"
    TDS_DEDUCTOR_DEDUCTEE = "tds_deductor_deductee"
    PF = "pf"
    PT = "pt"
    ESI = "esi"
    BANK = "bank"


RECONCILIATION_KINDS = tuple(item.value for item in ReconciliationKind)
RECONCILIATION_STATES = ("not_started", "imported", "matched", "exceptions", "reviewed", "approved", "discarded")
# A reconciliation may be discarded only before anyone has signed it off.
DISCARDABLE_STATES = ("not_started", "imported", "matched", "exceptions")
_KIND_ALIASES = {
    "gst": ReconciliationKind.GST_2B_PURCHASES.value,
    "gst_2b": ReconciliationKind.GST_2B_PURCHASES.value,
    "gst_2b_purchases": ReconciliationKind.GST_2B_PURCHASES.value,
    "gstr1": ReconciliationKind.GSTR1_SALES.value,
    "gstr1_sales": ReconciliationKind.GSTR1_SALES.value,
    "gstr3b": ReconciliationKind.GSTR3B_BOOKS.value,
    "gstr3b_books": ReconciliationKind.GSTR3B_BOOKS.value,
    "tds": ReconciliationKind.TDS_26AS.value,
    "tds_26as": ReconciliationKind.TDS_26AS.value,
    "tds_deductor_deductee": ReconciliationKind.TDS_DEDUCTOR_DEDUCTEE.value,
    "pf": ReconciliationKind.PF.value,
    "pt": ReconciliationKind.PT.value,
    "esi": ReconciliationKind.ESI.value,
    "bank": ReconciliationKind.BANK.value,
    "bank_reconciliation": ReconciliationKind.BANK.value,
    "brs": ReconciliationKind.BANK.value,
}

_NUMERIC_FIELDS = (
    "amount",
    "total_amount",
    "invoice_value",
    "taxable_amount",
    "tax_amount",
    "igst",
    "cgst",
    "sgst",
    "cess",
    "tax_rate",
    "tds_amount",
    "tds_rate",
    "base",
    "liability",
    "payment",
)


def normalize_kind(value: str | ReconciliationKind) -> str:
    key = value.value if isinstance(value, ReconciliationKind) else str(value).strip().lower()
    try:
        return _KIND_ALIASES[key]
    except KeyError as exc:
        raise ValueError(f"Unsupported reconciliation kind: {value}") from exc


class Reconciliation(Base):
    """One organization and engagement-scoped statutory reconciliation."""

    __tablename__ = "reconciliations"
    __table_args__ = (
        UniqueConstraint("engagement_id", "kind", "idempotency_key", name="uq_reconciliation_idempotency"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="not_started", server_default="not_started", index=True)
    amount_basis: Mapped[str] = mapped_column(String(80), nullable=False, default="source_row_amount", server_default="source_row_amount")
    source_total: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False, default=Decimal("0"), server_default="0")
    matched_total: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False, default=Decimal("0"), server_default="0")
    exception_total: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False, default=Decimal("0"), server_default="0")
    tolerance_config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    input_fingerprint: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    reviewed_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    approved_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    discarded_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    discarded_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    discard_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())

    engagement: Mapped[Engagement] = relationship("Engagement")
    entity: Mapped[Entity] = relationship("Entity")
    sources: Mapped[list["ReconciliationSource"]] = relationship("ReconciliationSource", back_populates="reconciliation", cascade="all, delete-orphan")
    matches: Mapped[list["ReconciliationMatch"]] = relationship("ReconciliationMatch", back_populates="reconciliation", cascade="all, delete-orphan")
    exceptions: Mapped[list["ReconciliationException"]] = relationship("ReconciliationException", back_populates="reconciliation", cascade="all, delete-orphan", order_by="ReconciliationException.id")


class ReconciliationSource(Base):
    """A validated tabular import or retained PDF evidence file."""

    __tablename__ = "reconciliation_sources"
    __table_args__ = (UniqueConstraint("reconciliation_id", "content_sha256", name="uq_reconciliation_source_hash"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    reconciliation_id: Mapped[int] = mapped_column(ForeignKey("reconciliations.id", ondelete="CASCADE"), nullable=False, index=True)
    source_role: Mapped[str] = mapped_column(String(30), nullable=False, default="statutory", server_default="statutory")
    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    media_type: Mapped[str] = mapped_column(String(120), nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    validation_status: Mapped[str] = mapped_column(String(30), nullable=False, default="validated", server_default="validated")
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    rows: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    evidence_reference: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    # Deferred: the retained evidence file; source lookups must not load it.
    raw_evidence: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True, deferred=True)
    imported_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())

    reconciliation: Mapped[Reconciliation] = relationship("Reconciliation", back_populates="sources")


class ReconciliationMatch(Base):
    """A deterministic source-to-book match with lineage and comparison data."""

    __tablename__ = "reconciliation_matches"

    id: Mapped[int] = mapped_column(primary_key=True)
    reconciliation_id: Mapped[int] = mapped_column(ForeignKey("reconciliations.id", ondelete="CASCADE"), nullable=False, index=True)
    source_row_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    book_row_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    journal_line_id: Mapped[Optional[int]] = mapped_column(ForeignKey("journal_lines.id", ondelete="SET NULL"), nullable=True, index=True)
    source_amount: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False, default=Decimal("0"), server_default="0")
    book_amount: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False, default=Decimal("0"), server_default="0")
    amount_difference: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False, default=Decimal("0"), server_default="0")
    comparison: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())

    reconciliation: Mapped[Reconciliation] = relationship("Reconciliation", back_populates="matches")
    journal_line: Mapped[Optional[JournalLine]] = relationship("JournalLine")


class ReconciliationException(Base):
    """A source-row exception retaining complete reviewer and evidence lineage."""

    __tablename__ = "reconciliation_exceptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    reconciliation_id: Mapped[int] = mapped_column(ForeignKey("reconciliations.id", ondelete="CASCADE"), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(20), nullable=False, default="warning", server_default="warning")
    source_row_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    book_row_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    journal_line_id: Mapped[Optional[int]] = mapped_column(ForeignKey("journal_lines.id", ondelete="SET NULL"), nullable=True, index=True)
    evidence_reference: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    source_amount: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False, default=Decimal("0"), server_default="0")
    rule_explanation: Mapped[str] = mapped_column(Text, nullable=False)
    explanation: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    resolution: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reviewer_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="open", server_default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())

    reconciliation: Mapped[Reconciliation] = relationship("Reconciliation", back_populates="exceptions")
    journal_line: Mapped[Optional[JournalLine]] = relationship("JournalLine")
    reviewer: Mapped[Optional[User]] = relationship("User")


@dataclass(frozen=True)
class MatchItem:
    source_row_ids: tuple[str, ...]
    book_row_ids: tuple[str, ...]
    source_amount: Decimal
    book_amount: Decimal
    amount_difference: Decimal
    comparison: dict[str, Any] = field(default_factory=dict)
    journal_line_id: int | None = None


@dataclass(frozen=True)
class ExceptionItem:
    code: str
    source_row_ids: tuple[str, ...]
    book_row_ids: tuple[str, ...]
    source_amount: Decimal
    rule_explanation: str
    evidence_reference: dict[str, Any] = field(default_factory=dict)
    journal_line_id: int | None = None
    severity: str = "warning"


@dataclass(frozen=True)
class ReconciliationResult:
    kind: str
    source_total: Decimal
    matched_total: Decimal
    exception_total: Decimal
    amount_basis: str
    matches: tuple[MatchItem, ...] = ()
    exceptions: tuple[ExceptionItem, ...] = ()
    status: str = "matched"

    @property
    def conservation_ok(self) -> bool:
        return self.source_total == self.matched_total + self.exception_total

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "status": self.status,
            "amount_basis": self.amount_basis,
            "source_total": format(self.source_total, "f"),
            "matched_total": format(self.matched_total, "f"),
            "exception_total": format(self.exception_total, "f"),
            "conservation_ok": self.conservation_ok,
            "matches": [
                {
                    "source_row_ids": list(row.source_row_ids),
                    "book_row_ids": list(row.book_row_ids),
                    "source_amount": format(row.source_amount, "f"),
                    "book_amount": format(row.book_amount, "f"),
                    "amount_difference": format(row.amount_difference, "f"),
                    "comparison": row.comparison,
                }
                for row in self.matches
            ],
            "exceptions": [
                {
                    "code": row.code,
                    "source_row_ids": list(row.source_row_ids),
                    "book_row_ids": list(row.book_row_ids),
                    "source_amount": format(row.source_amount, "f"),
                    "rule_explanation": row.rule_explanation,
                    "evidence_reference": row.evidence_reference,
                    "journal_line_id": row.journal_line_id,
                    "severity": row.severity,
                }
                for row in self.exceptions
            ],
        }


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _norm(value: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", _text(value).upper())


def _decimal(value: Any, default: Decimal = Decimal("0")) -> Decimal:
    if value is None or value == "":
        return default
    try:
        text = str(value).strip().replace(",", "")
        if text.startswith("(") and text.endswith(")"):
            text = "-" + text[1:-1]
        parsed = Decimal(text)
        if not parsed.is_finite():
            raise ValueError(f"Invalid numeric value: {value!r}")
        return parsed
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid numeric value: {value!r}") from exc


def _validate_numeric_fields(row: Mapping[str, Any]) -> None:
    for key in _NUMERIC_FIELDS:
        if row.get(key) not in (None, ""):
            _decimal(row[key])


def _parse_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _text(value)
    if not text:
        return None
    for pattern in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%d/%m/%y", "%d-%m-%y", "%d-%b-%Y", "%d %b %Y", "%d-%b-%y", "%d %b %y"):
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    return None


def _row_id(row: Mapping[str, Any], index: int, role: str) -> str:
    for key in ("row_id", "source_row_id", "id", "reference", "invoice_number", "invoice_no", "document_no"):
        value = _text(row.get(key))
        if value:
            return value
    return f"{role}-{index + 1}"


def _journal_line_id(row: Mapping[str, Any]) -> int | None:
    try:
        value = row.get("journal_line_id")
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _canonical_row(row: Mapping[str, Any], index: int, role: str) -> dict[str, Any]:
    def json_value(value: Any) -> Any:
        if isinstance(value, (datetime, date)):
            return value.isoformat()
        if isinstance(value, Decimal):
            return format(value, "f")
        if isinstance(value, (list, tuple)):
            return [json_value(item) for item in value]
        if isinstance(value, dict):
            return {str(key): json_value(item) for key, item in value.items()}
        return value

    result = {str(key).strip().lower(): json_value(value) for key, value in row.items()}
    result["row_id"] = _row_id(result, index, role)
    payload = json.dumps(result, sort_keys=True, default=str, separators=(",", ":"))
    result["row_hash"] = hashlib.sha256(payload.encode()).hexdigest()
    return result


def _amount(row: Mapping[str, Any], kind: str) -> Decimal:
    keys = {
        ReconciliationKind.GST_2B_PURCHASES.value: ("total_amount", "invoice_value", "amount"),
        ReconciliationKind.GSTR1_SALES.value: ("total_amount", "invoice_value", "amount"),
        ReconciliationKind.GSTR3B_BOOKS.value: ("total_amount", "amount"),
        ReconciliationKind.TDS_26AS.value: ("tds_amount", "tax_amount", "amount"),
        ReconciliationKind.TDS_DEDUCTOR_DEDUCTEE.value: ("tds_amount", "tax_amount", "amount"),
    }.get(kind, ("payment", "liability", "amount"))
    for key in keys:
        if row.get(key) not in (None, ""):
            return _decimal(row.get(key))
    taxable = _decimal(row.get("taxable_amount"))
    taxes = sum((_decimal(row.get(key)) for key in ("tax_amount", "igst", "cgst", "sgst", "cess")), Decimal("0"))
    return taxable + taxes


def _identifier(row: Mapping[str, Any], kind: str) -> str:
    if kind in {ReconciliationKind.PF.value, ReconciliationKind.PT.value, ReconciliationKind.ESI.value}:
        employee = _norm(row.get("employee_id"))
        if employee:
            return employee
    preferred = ("invoice_number", "invoice_no", "document_no", "transaction_id", "certificate_no", "deduction_id", "reference")
    for key in preferred:
        value = _norm(row.get(key))
        if value:
            return value
    if kind in {ReconciliationKind.PF.value, ReconciliationKind.PT.value, ReconciliationKind.ESI.value}:
        return _norm(row.get("challan_number") or row.get("payment_reference"))
    if kind in {ReconciliationKind.TDS_26AS.value, ReconciliationKind.TDS_DEDUCTOR_DEDUCTEE.value}:
        return _norm(row.get("deductor_tan") or row.get("deductee_name"))
    return ""


def _same_gstin(source: Mapping[str, Any], targets: Sequence[Mapping[str, Any]], candidates: list[int], kind: str) -> list[int]:
    """Two suppliers can issue the same invoice number; on GST kinds the supplier GSTIN picks the right one."""
    gstin = _norm(source.get("gstin"))
    if not gstin or not kind.startswith("gst"):
        return candidates
    same = [i for i in candidates if _norm(targets[i].get("gstin")) == gstin]
    return same if len(same) == 1 else candidates


def _candidate_rows(source: Mapping[str, Any], targets: Sequence[Mapping[str, Any]], index: int, kind: str, amount_tolerance: Decimal, consumed: set[int], target_identifiers: dict[str, list[int]] = None) -> list[int]:
    identifier = _identifier(source, kind)
    if identifier:
        if target_identifiers is not None:
            exact = [i for i in target_identifiers.get(identifier, []) if i not in consumed]
            if len(exact) > 1:
                exact = _same_gstin(source, targets, exact, kind)
            if exact:
                return exact
            if identifier in target_identifiers:
                return []
        else:
            exact = [i for i, target in enumerate(targets) if i not in consumed and _identifier(target, kind) == identifier]
            if len(exact) > 1:
                exact = _same_gstin(source, targets, exact, kind)
            if exact:
                return exact
            if any(_identifier(target, kind) == identifier for target in targets):
                return []
        # An explicit statutory identity is authoritative; amount similarity
        # cannot silently relabel a different challan or payment reference.
        explicit = _norm(source.get("challan_number") or source.get("payment_reference") or source.get("transaction_id") or source.get("reference"))
        if explicit:
            return []
    available = [i for i in range(len(targets)) if i not in consumed]
    if not available:
        return []
    if not identifier and kind in {ReconciliationKind.PF.value, ReconciliationKind.PT.value, ReconciliationKind.ESI.value} and not _norm(source.get("employee_id")):
        return []
    # Unkeyed rows fall back to the amount tolerance. Dates do not matter: the balance only has to agree over the year.
    candidates = [i for i in available if abs(_amount(source, kind) - _amount(targets[i], kind)) <= amount_tolerance]
    if candidates:
        return candidates
    # For statutory exports that omit row keys, preserve deterministic row-order pairing
    # so field-level PAN/employee/GSTIN discrepancies remain visible as exceptions.
    employee_only = kind in {ReconciliationKind.PF.value, ReconciliationKind.PT.value, ReconciliationKind.ESI.value} and _norm(source.get("employee_id")) and not _norm(source.get("challan_number") or source.get("payment_reference"))
    if (not identifier or employee_only) and index < len(targets) and index not in consumed:
        return [index]
    return []


def _loose_number(row: Mapping[str, Any]) -> str:
    """Invoice number without leading zeros: books often hold "1" for the supplier's "001"."""
    return _norm(re.sub(r"(?<!\d)0+(?=\d)", "", _text(row.get("invoice_number") or row.get("invoice_no"))))


def _gst_key(row: Mapping[str, Any], kind: str) -> tuple[str, str]:
    return _norm(row.get("gstin")), _identifier(row, kind)


def _gst_candidates(source: Mapping[str, Any], targets: Sequence[Mapping[str, Any]], candidates: list[int], kind: str, amount_tolerance: Decimal, source_keys: set[tuple[str, str]], loose: Mapping[tuple[str, str], list[int]], consumed: set[int]) -> list[int]:
    """Many suppliers use numbers like "12", so number or amount alone does not pair two GST rows.

    A book row that is another source row's own supplier and number is left for that row.
    """
    gstin, number = key = _gst_key(source, kind)

    def may_pair(index: int) -> bool:
        target = targets[index]
        other_gstin, other_number = other = _gst_key(target, kind)
        if other == key:
            return True
        if other in source_keys:
            return False
        if not gstin or not other_gstin:  # one side has no GSTIN: _pair_without_gstin decides, once every GSTIN is matched
            return gstin == other_gstin
        if gstin[2:12] == other_gstin[2:12]:  # same PAN: the supplier's GSTIN in another state
            return True
        return number == other_number and abs(_amount(source, kind) - _amount(target, kind)) <= amount_tolerance

    kept = [i for i in candidates if may_pair(i)]
    if any(_gst_key(targets[i], kind)[1] == number for i in kept):
        return kept
    unzeroed = [i for i in loose.get((gstin, _loose_number(source)), ()) if i not in consumed and may_pair(i)] if gstin else []
    return unzeroed or kept


def _party_name(row: Mapping[str, Any]) -> str:
    name = _text(_pick(row, ("supplier_name", "supplier", "customer", "vendor"))).upper()
    return _norm(re.sub(r"\b(M/S|MESSRS|PVT|PRIVATE|LTD|LIMITED)\b", " ", name))


def _pair_without_gstin(source: Sequence[Mapping[str, Any]], target: Sequence[Mapping[str, Any]], found: list[list[int]], consumed: set[int], kind: str, amount_tolerance: Decimal) -> None:
    """Fill found for rows where one side has no GSTIN: the party's name first, then the invoice number, then an amount left over on both sides.

    Many suppliers use numbers like "12", so without the name a number counts only when the amount agrees too.
    """
    near = max(amount_tolerance, Decimal("1"))  # books are often in whole rupees
    amounts = [_amount(row, kind) for row in target]
    names, numbers = defaultdict(list), defaultdict(list)
    for index, row in enumerate(target):
        names[_party_name(row)].append(index)
        numbers[_loose_number(row)].append(index)

    def free(row: Mapping[str, Any], indexes: Iterable[int]) -> list[int]:
        return [i for i in indexes if i not in consumed and bool(_norm(row.get("gstin"))) != bool(_norm(target[i].get("gstin")))]

    def close(row: Mapping[str, Any], indexes: Iterable[int]) -> list[int]:
        return [i for i in indexes if abs(_amount(row, kind) - amounts[i]) <= near]

    def by_name_and_number(row: Mapping[str, Any]) -> list[int]:
        number = _loose_number(row)
        return [i for i in names.get(_party_name(row), ()) if number and _loose_number(target[i]) == number]

    steps = (
        (_party_name, by_name_and_number),
        (_party_name, lambda row: close(row, names.get(_party_name(row), ()))),
        (_loose_number, lambda row: close(row, numbers.get(_loose_number(row), ()))),
    )
    for present, candidates in steps:
        for index, row in enumerate(source):
            if found[index] or not present(row):
                continue
            found[index] = free(row, candidates(row))
            if len(found[index]) == 1:
                consumed.add(found[index][0])

    # The amount alone: only where it is the one such amount left on each side, and the taxable value and tax agree as well.
    left = sorted((amounts[i], i) for i in range(len(target)) if i not in consumed and amounts[i] and not _norm(target[i].get("gstin")))
    fits: dict[int, list[int]] = {}
    for index, row in enumerate(source):
        amount = _amount(row, kind)
        if found[index] or not amount or not _norm(row.get("gstin")):
            continue
        fits[index] = [i for _, i in left[bisect_left(left, (amount - amount_tolerance, -1)):bisect_right(left, (amount + amount_tolerance, len(target)))]]
    wanted = Counter(i for hits in fits.values() for i in hits)
    for index, hits in fits.items():
        if len(hits) == 1 and wanted[hits[0]] == 1 and not _compare(source[index], target[hits[0]], kind, amount_tolerance=amount_tolerance):
            found[index] = hits
            consumed.add(hits[0])


def _pair_same_supplier(source: Sequence[Mapping[str, Any]], target: Sequence[Mapping[str, Any]], found: list[list[int]], consumed: set[int], kind: str, amount_tolerance: Decimal) -> None:
    """Fill found for rows left over on both sides with the same GSTIN and the same amounts, where only the invoice number differs."""
    def is_note(row: Mapping[str, Any]) -> bool:
        return "NOTE" in _text(row.get("document_type")).upper()

    left = defaultdict(list)
    for index, row in enumerate(target):
        if index not in consumed and _norm(row.get("gstin")):
            left[_norm(row.get("gstin")), is_note(row)].append(index)
    fits = {
        index: [i for i in left.get((_norm(row.get("gstin")), is_note(row)), ()) if not _compare(row, target[i], kind, amount_tolerance=amount_tolerance)]
        for index, row in enumerate(source) if not found[index] and _amount(row, kind)
    }
    wanted = Counter(i for hits in fits.values() for i in hits)
    for index, hits in fits.items():
        if len(hits) == 1 and wanted[hits[0]] == 1:
            found[index] = hits
            consumed.add(hits[0])


def _amount_only_note(source: Mapping[str, Any], target: Mapping[str, Any]) -> dict[str, str]:
    """A note for a pair that rests on the amount: the invoice number differs, and so does the name where a GSTIN is missing."""
    same_supplier = _norm(source.get("gstin")) and _norm(target.get("gstin"))
    if _loose_number(source) == _loose_number(target) or not same_supplier and _party_name(source) and _party_name(source) == _party_name(target):
        return {}

    def label(row: Mapping[str, Any]) -> str:
        name = _pick(row, ("supplier_name", "supplier", "customer", "vendor", "gstin")) or "an unnamed party"
        voucher = _text(row.get("voucher_number"))
        return f"{name}, invoice {_pick(row, ('invoice_number', 'invoice_no')) or 'without a number'}{f', voucher {voucher}' if voucher else ''}"

    return {"note": f"{label(source)} was matched to {label(target)} in the books on {'the GSTIN and the amount' if same_supplier else 'the amount only'}."}


def _gst_amount_differences(source: Mapping[str, Any], target: Mapping[str, Any], kind: str, amount_tolerance: Decimal) -> list[tuple[str, str]]:
    """Tax and taxable value each have their own line. Either one makes the total wrong too, so the total is compared only when both agree."""
    rounding = target["rounding"] if isinstance(target.get("rounding"), dict) else {}  # what whole-rupee books may be off by

    def difference(field: str) -> Decimal:
        if source.get(field) is None or target.get(field) is None:
            return Decimal("0")
        return abs(_decimal(source.get(field)) - _decimal(target.get(field)))

    total_not_compared = "The total was not compared, because a difference in tax or taxable amount changes it too."
    differences = [
        (code, f"The {name} is outside the configured tolerance. {total_not_compared}")
        for code, name, field in (("TAX_MISMATCH", "tax amount", "tax_amount"), ("TAXABLE_MISMATCH", "taxable amount", "taxable_amount"))
        if difference(field) > max(amount_tolerance, _decimal(rounding.get(field)))
    ]
    if differences:
        return differences
    total = abs(_amount(source, kind) - _amount(target, kind))
    if _norm(source.get("reverse_charge")) in {"YES", "Y"}:
        # Under reverse charge the books credit the supplier without tax and post the tax apart, so only taxable value compares.
        if target.get("tax_amount") in (None, "") and target.get("taxable_amount") not in (None, ""):
            return []
        total = min(total, abs(total - abs(_decimal(source.get("tax_amount")))))  # some suppliers add that tax to the invoice value, some do not
    if total > max(amount_tolerance, sum(map(_decimal, rounding.values()), Decimal("0"))):
        return [("AMOUNT_MISMATCH", "The invoice total is outside the configured tolerance, while the taxable amount and the tax agree.")]
    return []


def _compare(source: Mapping[str, Any], target: Mapping[str, Any], kind: str, *, amount_tolerance: Decimal) -> list[tuple[str, str]]:
    differences: list[tuple[str, str]] = []
    if kind in {ReconciliationKind.GST_2B_PURCHASES.value, ReconciliationKind.GSTR1_SALES.value, ReconciliationKind.GSTR3B_BOOKS.value}:
        if source.get("gstin") and target.get("gstin") and _norm(source.get("gstin")) != _norm(target.get("gstin")):
            differences.append(("GSTIN_MISMATCH", "Normalized GSTIN differs between statutory and book rows."))
        if source.get("vendor") and target.get("vendor") and _norm(source.get("vendor")) != _norm(target.get("vendor")):
            differences.append(("VENDOR_MISMATCH", "Normalized vendor/customer differs between statutory and book rows."))
        differences += _gst_amount_differences(source, target, kind, amount_tolerance)
        if source.get("tax_rate") is not None and target.get("tax_rate") is not None and _decimal(source.get("tax_rate")) != _decimal(target.get("tax_rate")):
            differences.append(("RATE_MISMATCH", "Tax rate differs; exact normalized rate comparison failed."))
        if source.get("itc") is not None and target.get("itc") is not None and _norm(source.get("itc")) != _norm(target.get("itc")):
            differences.append(("ITC_MISMATCH", "Input tax credit eligibility differs between source rows."))
        source_irn, target_irn = _text(source.get("irn")), _text(target.get("irn"))
        if source_irn or target_irn:
            if source_irn and len(source_irn) != 64:
                differences.append(("IRN_INVALID", "e-Invoice IRN is missing or malformed."))
            elif target_irn and len(target_irn) != 64:
                differences.append(("IRN_INVALID", "e-Invoice IRN is missing or malformed."))
            elif source_irn and target_irn and source_irn != target_irn:
                differences.append(("IRN_MISMATCH", "e-Invoice IRN differs between statutory and book rows."))
            elif (source_irn and not target_irn) or (target_irn and not source_irn):
                differences.append(("IRN_MISSING", "e-Invoice IRN is missing on one of the rows."))
    elif kind in {ReconciliationKind.TDS_26AS.value, ReconciliationKind.TDS_DEDUCTOR_DEDUCTEE.value}:
        if source.get("pan") and target.get("pan") and _norm(source.get("pan")) != _norm(target.get("pan")):
            differences.append(("PAN_MISMATCH", "Normalized PAN differs between deductor and deductee rows."))
        if source.get("section") and target.get("section") and _norm(source.get("section")) != _norm(target.get("section")):
            differences.append(("SECTION_MISMATCH", "TDS section differs between source rows."))
        if source.get("tds_rate") is not None and target.get("tds_rate") is not None and _decimal(source.get("tds_rate")) != _decimal(target.get("tds_rate")):
            differences.append(("RATE_MISMATCH", "TDS rate differs; exact rate comparison failed."))
        if abs(_amount(source, kind) - _amount(target, kind)) > amount_tolerance:
            differences.append(("PAYABLE_MISMATCH", "TDS payable differs beyond the configured amount tolerance."))
    else:
        if source.get("employee_id") and target.get("employee_id") and _norm(source.get("employee_id")) != _norm(target.get("employee_id")):
            differences.append(("EMPLOYEE_MISMATCH", "Employee identity differs between payroll and challan rows."))
        if source.get("employee_name") and target.get("employee_name") and _norm(source.get("employee_name")) != _norm(target.get("employee_name")):
            differences.append(("EMPLOYEE_MISMATCH", "Employee name differs between payroll and challan rows."))
        if source.get("base") is not None and target.get("base") is not None and abs(_decimal(source.get("base")) - _decimal(target.get("base"))) > amount_tolerance:
            differences.append(("BASE_MISMATCH", "Payroll base differs beyond the configured amount tolerance."))
        if source.get("period") and target.get("period") and _norm(source.get("period")) != _norm(target.get("period")):
            differences.append(("PERIOD_MISMATCH", "Payroll period differs between liability and challan rows."))
        if abs(_amount(source, kind) - _amount(target, kind)) > amount_tolerance:
            differences.append(("LIABILITY_MISMATCH", "Payroll liability/payment differs beyond the configured amount tolerance."))
        payment_date = _parse_date(target.get("payment_date"))
        due_date = _parse_date(target.get("due_date") or source.get("due_date"))
        if payment_date and due_date and payment_date > due_date:
            differences.append(("LATE_PAYMENT", "Challan payment date is after the stated due date."))
    return differences


# GSTR-2B rows that are reported for review instead of being matched to the books.
_REPORT_ONLY = {
    "ITC_REVERSAL": "GSTR-2B lists this document for ITC reversal under Rule 37A (supplier's GSTR-3B not filed). Check that the credit was reversed.",
    "AMENDMENT_REJECTED": "This amendment was rejected on the IMS dashboard, so it was not matched to the books.",
    "BOE_GSTIN_AMENDED": "The GSTIN on this bill of entry was amended. Check whether the credit moved to or away from this GSTIN.",
}


NOT_IN_2B = "NOT_IN_GSTR2B"


def _never_in_2b(row: Mapping[str, Any], kind: str) -> bool:
    return kind == ReconciliationKind.GST_2B_PURCHASES.value and not _norm(row.get("gstin")) and _norm(row.get("reverse_charge")) in {"YES", "Y"}


def _reconcile(source_rows: Iterable[Mapping[str, Any]], target_rows: Iterable[Mapping[str, Any]], kind: str, *, amount_tolerance: Decimal = Decimal("0.01"), evidence_reference: Mapping[str, Any] | None = None) -> ReconciliationResult:
    listed = [_canonical_row(row, index, "source") for index, row in enumerate(source_rows) if not row.get("superseded_by_row")]
    source = tuple(row for row in listed if row.get("report_as") not in _REPORT_ONLY)
    target = tuple(_canonical_row(row, index, "book") for index, row in enumerate(target_rows))
    for row in (*source, *target):
        _validate_numeric_fields(row)
        
    target_identifiers = defaultdict(list)
    for i, target_row in enumerate(target):
        identifier = _identifier(target_row, kind)
        if identifier:
            target_identifiers[identifier].append(i)
            
    is_gst = kind.startswith("gst")
    source_keys = {_gst_key(row, kind) for row in source} if is_gst else set()
    loose: defaultdict[tuple[str, str], list[int]] = defaultdict(list)
    if is_gst:
        for i, target_row in enumerate(target):
            loose[_norm(target_row.get("gstin")), _loose_number(target_row)].append(i)
    consumed: set[int] = set()
    matches: list[MatchItem] = []
    exceptions: list[ExceptionItem] = []
    source_total = sum((_amount(row, kind) for row in source), Decimal("0"))
    matched_total = Decimal("0")
    exception_total = Decimal("0")
    found: list[list[int]] = []
    for index, row in enumerate(source):
        candidates = _candidate_rows(row, target, index, kind, amount_tolerance, consumed, target_identifiers)
        if is_gst:
            candidates = _gst_candidates(row, target, candidates, kind, amount_tolerance, source_keys, loose, consumed)
        if len(candidates) == 1:
            consumed.add(candidates[0])
        found.append(candidates)
    if is_gst:
        _pair_without_gstin(source, target, found, consumed, kind, amount_tolerance)
        _pair_same_supplier(source, target, found, consumed, kind, amount_tolerance)
    for row, candidates in zip(source, found):
        amount = _amount(row, kind)
        if len(candidates) > 1:
            exceptions.append(ExceptionItem("DUPLICATE", (row["row_id"],), tuple(target[i]["row_id"] for i in candidates), amount, "More than one target row has the same normalized identity." , dict(evidence_reference or {})))
            exception_total += amount
            continue
        if not candidates:
            exceptions.append(ExceptionItem("MISSING", (row["row_id"],), (), amount, "No target row matched the normalized identity within configured tolerances.", dict(evidence_reference or {})))
            exception_total += amount
            continue
        target_row = target[candidates[0]]
        differences = _compare(row, target_row, kind, amount_tolerance=amount_tolerance)
        if differences:
            first = True
            for code, explanation in differences:
                exceptions.append(ExceptionItem(code, (row["row_id"],), (target_row["row_id"],), amount if first else Decimal("0"), explanation, dict(evidence_reference or {}), journal_line_id=_journal_line_id(target_row)))
                first = False
            exception_total += amount
            continue
        book_amount = _amount(target_row, kind)
        matches.append(MatchItem((row["row_id"],), (target_row["row_id"],), amount, book_amount, amount - book_amount, {"identity": _identifier(row, kind) or "row_order", **(_amount_only_note(row, target_row) if is_gst else {})}, journal_line_id=_journal_line_id(target_row)))
        matched_total += amount
    never_listed = [index for index, row in enumerate(target) if index not in consumed and _never_in_2b(row, kind)]
    if never_listed:
        exceptions.append(ExceptionItem(NOT_IN_2B, (), tuple(target[i]["row_id"] for i in never_listed), Decimal("0"), "Reverse charge purchases without a supplier GSTIN: a GSTR-2B lists only what registered suppliers file. Check the self-invoices and the reverse charge tax in GSTR-3B. The Excel export lists them.", dict(evidence_reference or {})))
        consumed.update(never_listed)
    for index, row in enumerate(target):
        if index not in consumed:
            exceptions.append(ExceptionItem("EXTRA_BOOK_ROW", (), (row["row_id"],), Decimal("0"), "Book row has no corresponding statutory/source row.", dict(evidence_reference or {}), journal_line_id=_journal_line_id(row)))
    for row in listed:
        if row.get("report_as") in _REPORT_ONLY:
            exceptions.append(ExceptionItem(row["report_as"], (row["row_id"],), (), Decimal("0"), _REPORT_ONLY[row["report_as"]], dict(evidence_reference or {})))
    status = "exceptions" if exceptions else "matched"
    return ReconciliationResult(normalize_kind(kind), source_total, matched_total, exception_total, "source_row_amount", tuple(matches), tuple(exceptions), status)


def match_gst(source_rows: Iterable[Mapping[str, Any]] | None = None, book_rows: Iterable[Mapping[str, Any]] | None = None, *, purchases: Iterable[Mapping[str, Any]] | None = None, sales: Iterable[Mapping[str, Any]] | None = None, books: Iterable[Mapping[str, Any]] | None = None, statutory_rows: Iterable[Mapping[str, Any]] | None = None, kind: str | ReconciliationKind = ReconciliationKind.GST_2B_PURCHASES, amount_tolerance: Decimal | str = Decimal("0.01"), tolerance: Decimal | str | None = None, evidence_reference: Mapping[str, Any] | None = None) -> ReconciliationResult:
    normalized_kind = normalize_kind(kind)
    left = source_rows if source_rows is not None else statutory_rows
    right = book_rows
    if left is None:
        left = purchases if normalized_kind == ReconciliationKind.GST_2B_PURCHASES.value else sales
    if right is None:
        right = books
    return _reconcile(left or (), right or (), normalized_kind, amount_tolerance=_decimal(tolerance if tolerance is not None else amount_tolerance), evidence_reference=evidence_reference)


def match_tds(source_rows: Iterable[Mapping[str, Any]] | None = None, book_rows: Iterable[Mapping[str, Any]] | None = None, *, deductor_rows: Iterable[Mapping[str, Any]] | None = None, deductee_rows: Iterable[Mapping[str, Any]] | None = None, source: Iterable[Mapping[str, Any]] | None = None, books: Iterable[Mapping[str, Any]] | None = None, kind: str | ReconciliationKind = ReconciliationKind.TDS_26AS, amount_tolerance: Decimal | str = Decimal("0.01"), evidence_reference: Mapping[str, Any] | None = None) -> ReconciliationResult:
    normalized_kind = normalize_kind(kind)
    left = source_rows if source_rows is not None else (deductor_rows or source or ())
    right = book_rows if book_rows is not None else (deductee_rows or books or ())
    return _reconcile(left, right, normalized_kind, amount_tolerance=_decimal(amount_tolerance), evidence_reference=evidence_reference)


def match_payroll_challan(payroll_rows: Iterable[Mapping[str, Any]] | None = None, challan_rows: Iterable[Mapping[str, Any]] | None = None, *, source_rows: Iterable[Mapping[str, Any]] | None = None, book_rows: Iterable[Mapping[str, Any]] | None = None, kind: str | ReconciliationKind = ReconciliationKind.PF, amount_tolerance: Decimal | str = Decimal("0.01"), evidence_reference: Mapping[str, Any] | None = None) -> ReconciliationResult:
    left = payroll_rows if payroll_rows is not None else (source_rows or ())
    right = challan_rows if challan_rows is not None else (book_rows or ())
    return _reconcile(left, right, normalize_kind(kind), amount_tolerance=_decimal(amount_tolerance), evidence_reference=evidence_reference)


BANK_ONLY = "BANK_ONLY"
BOOKS_ONLY = "BOOKS_ONLY"


def _bank_flow(row: Mapping[str, Any], role: str) -> Decimal:
    """Money into the account is positive: a statement credit, or a debit to the bank ledger in the books."""
    if role == "source" and row.get("amount") not in (None, ""):
        return -_decimal(row["amount"])  # the bank adapter's amount is debit (withdrawal) positive
    if row.get("debit") not in (None, "") or row.get("credit") not in (None, ""):
        books_flow = _decimal(row.get("debit")) - _decimal(row.get("credit"))
        return -books_flow if role == "source" else books_flow
    return _decimal(row.get("amount"))  # a books file's signed amount: receipts positive


def _bank_date(row: Mapping[str, Any]) -> date | None:
    # The bank adapter writes "date" as ISO; "transaction_date" keeps the export's own text.
    return _parse_date(row.get("date") or row.get("transaction_date") or row.get("value_date") or row.get("posting_date"))


def _cheque(row: Mapping[str, Any]) -> str:
    return _norm(row.get("cheque_number") or row.get("cheque_no") or row.get("reference"))


def match_bank(source_rows: Iterable[Mapping[str, Any]], book_rows: Iterable[Mapping[str, Any]], *, amount_tolerance: Decimal | str = Decimal("0.01"), evidence_reference: Mapping[str, Any] | None = None, **_: Any) -> ReconciliationResult:
    """Pair statement and bank-ledger rows by amount within tolerance, at any date in the year.

    Same-amount rows are common (charges, EMIs), so ties go to the same cheque number, then the nearest date;
    they are not duplicates. Rows never pair by position. Totals are net flows into the account.
    """
    tolerance = _decimal(amount_tolerance)
    statement = [_canonical_row(row, index, "source") for index, row in enumerate(source_rows)]
    books = [_canonical_row(row, index, "book") for index, row in enumerate(book_rows)]
    for row in (*statement, *books):
        _validate_numeric_fields(row)
    book_flows = [_bank_flow(row, "book") for row in books]
    book_dates = [_bank_date(row) for row in books]
    evidence = dict(evidence_reference or {})
    consumed: set[int] = set()
    matches: list[MatchItem] = []
    exceptions: list[ExceptionItem] = []
    source_total = matched_total = exception_total = Decimal("0")
    for row in statement:
        flow = _bank_flow(row, "source")
        when = _bank_date(row)
        source_total += flow
        gaps = {j: (abs((when - book_dates[j]).days) if when and book_dates[j] else None) for j in range(len(books)) if j not in consumed and abs(flow - book_flows[j]) <= tolerance}
        candidates = list(gaps)
        if not candidates:
            exceptions.append(ExceptionItem(BANK_ONLY, (row["row_id"],), (), flow, "In the bank statement but not in the books: bank charges, interest, or receipts and payments not yet recorded.", evidence))
            exception_total += flow
            continue
        cheque = _cheque(row)
        best = min(candidates, key=lambda j: (not (cheque and cheque == _cheque(books[j])), gaps[j] if gaps[j] is not None else float("inf"), j))
        consumed.add(best)
        matches.append(MatchItem((row["row_id"],), (books[best]["row_id"],), flow, book_flows[best], flow - book_flows[best], {"identity": "cheque" if cheque and cheque == _cheque(books[best]) else "amount_date", "date_gap_days": gaps[best]}, journal_line_id=_journal_line_id(books[best])))
        matched_total += flow
    for index, row in enumerate(books):
        if index not in consumed:
            # source_amount carries the signed books amount for the reconciliation statement; it is not part of exception_total.
            exceptions.append(ExceptionItem(BOOKS_ONLY, (), (row["row_id"],), book_flows[index], "In the books but not in the bank statement: cheques issued not yet presented, or deposits not yet credited.", evidence, journal_line_id=_journal_line_id(row)))
    return ReconciliationResult(ReconciliationKind.BANK.value, source_total, matched_total, exception_total, "net_flow_into_account", tuple(matches), tuple(exceptions), "exceptions" if exceptions else "matched")


def _balance(value: Any) -> Decimal | None:
    """A running balance as banks print it: 1,09,882.00, or with a Cr/Dr suffix (Dr is overdrawn)."""
    text = _text(value).upper().replace(" ", "")
    if not text:
        return None
    sign = Decimal("-1") if text.endswith("DR") else Decimal("1")
    try:
        return _decimal(text.removesuffix("CR").removesuffix("DR")) * sign
    except ValueError:
        return None


def _money_text(value: Decimal | None) -> str | None:
    return None if value is None else format(value.quantize(Decimal("0.01")), "f")


def bank_summary(reconciliation: Any) -> dict[str, Any]:
    """Bank reconciliation statement from a bank reconciliation's stored rows and open items.

    Balance per bank = balance per books - items only in the books + items only in the bank. What is left
    against the statement's closing balance is unexplained; it includes items open at the start of the period.
    """
    statement = [row for source in reconciliation.sources if source.source_role == "statutory" for row in source.rows]
    book_source = next((source for source in reconciliation.sources if source.source_role == "book"), None)
    meta = (book_source.evidence_reference or {}) if book_source is not None else {}
    book_closing = _decimal(meta["book_closing_balance"]) if meta.get("book_closing_balance") not in (None, "") else None
    with_balance = [row for row in statement if _balance(row.get("balance")) is not None and _bank_date(row) is not None]
    statement_closing = None
    if with_balance:
        # Some banks list newest first: then the closing balance is on the first row, not the last.
        newest_first = _bank_date(with_balance[0]) > _bank_date(with_balance[-1])
        statement_closing = _balance((with_balance[0] if newest_first else with_balance[-1]).get("balance"))

    def total(code: str, positive: bool) -> Decimal:
        return sum((item.source_amount for item in reconciliation.exceptions if item.code == code and (item.source_amount > 0) == positive), Decimal("0"))

    books_only = total(BOOKS_ONLY, True) + total(BOOKS_ONLY, False)
    bank_only = total(BANK_ONLY, True) + total(BANK_ONLY, False)
    expected = None if book_closing is None else book_closing - books_only + bank_only
    return {
        "ledger_account_id": meta.get("ledger_account_id"),
        "ledger_name": meta.get("ledger_name"),
        "book_closing_balance": _money_text(book_closing),
        "cheques_not_presented": _money_text(-total(BOOKS_ONLY, False)),
        "deposits_not_credited": _money_text(total(BOOKS_ONLY, True)),
        "bank_credits_not_in_books": _money_text(total(BANK_ONLY, True)),
        "bank_debits_not_in_books": _money_text(-total(BANK_ONLY, False)),
        "expected_bank_balance": _money_text(expected),
        "statement_closing_balance": _money_text(statement_closing),
        "difference": _money_text(statement_closing - expected) if statement_closing is not None and expected is not None else None,
    }


def _check_unique_headers(file_type: str, headers: Sequence[str]) -> None:
    seen: dict[str, str] = {}
    for name in headers:
        if _norm(name) in seen:
            raise ValueError(f"{file_type} headers must be unique: '{seen[_norm(name)]}' and '{name}' read as the same column. Rename or delete one of them.")
        seen[_norm(name)] = name


def parse_reconciliation_file(filename: str, content: bytes) -> tuple[list[dict[str, Any]], str, str, dict[str, Any], bytes | None]:
    """Validate CSV/XLSX rows; retain PDFs as opaque evidence only."""
    suffix = PurePath(filename).suffix.lower()
    digest = hashlib.sha256(content).hexdigest()
    if suffix == ".pdf":
        if not content.lstrip().startswith(b"%PDF-"):
            raise ValueError("PDF evidence has an invalid file signature")
        try:
            summary = gst_returns.read_return_pdf(content)
        except ValueError as exc:
            # A recognised GST return whose layout has changed stays evidence, with the reason recorded.
            return [], "application/pdf", "evidence_only", {"extraction": "failed", "extraction_error": str(exc), "content_sha256": digest}, content
        if summary is None:
            return [], "application/pdf", "evidence_only", {"extraction": "not_performed", "content_sha256": digest}, content
        return [], "application/pdf", "evidence_only", {"extraction": summary["form"], "return_summary": summary, "content_sha256": digest}, content
    if suffix == ".csv":
        try:
            text = content.decode("utf-8-sig")
            reader = csv.reader(io.StringIO(text), strict=True)
            headers = next(reader)
            if not headers or any(not _text(name) for name in headers):
                raise ValueError("CSV must include a non-empty header row")
            if len(headers) > limits.MAX_CSV_COLUMNS:
                raise ValueError("CSV exceeds the maximum column limit")
            _check_unique_headers("CSV", headers)
            rows = []
            for row_number, values in enumerate(reader, start=2):
                if not any(_text(value) for value in values):
                    continue
                if row_number > limits.MAX_CSV_ROWS + 1:
                    raise ValueError("CSV exceeds the maximum row limit")
                if len(values) != len(headers):
                    raise ValueError("CSV rows must have a consistent field count")
                if any(len(value.encode("utf-8")) > limits.MAX_CSV_FIELD_BYTES for value in values):
                    raise ValueError("CSV field exceeds the maximum field size")
                rows.append(dict(zip(headers, values)))
            if len(content) > limits.MAX_CSV_AGGREGATE_BYTES:
                raise ValueError("CSV exceeds the maximum aggregate size")
        except csv.Error as exc:
            raise ValueError("CSV has malformed quoting or field structure") from exc
        except UnicodeDecodeError as exc:
            raise ValueError("CSV must be UTF-8 encoded") from exc
        media_type = "text/csv"
    elif suffix == ".xlsx":
        from openpyxl import load_workbook

        try:
            limits.validate_xlsx_zip(content)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        try:
            workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception as exc:
            raise ValueError("XLSX file could not be opened or is corrupt") from exc
        try:
            if gst_returns.is_gstr2b_workbook(workbook):
                portal_rows, portal_metadata = gst_returns.parse_gstr2b_workbook(workbook, filename)
                normalized = [_canonical_row(row, index, "source") for index, row in enumerate(portal_rows)]
                return normalized, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "validated", {"row_count": len(normalized), "content_sha256": digest, **portal_metadata}, content
            sheet = workbook.active
            if (sheet.max_row or 0) > limits.MAX_XLSX_ROWS or (sheet.max_column or 0) > limits.MAX_XLSX_COLUMNS or (sheet.max_row or 0) * (sheet.max_column or 0) > limits.MAX_XLSX_CELLS:
                raise ValueError("XLSX worksheet exceeds the maximum row, column, or cell limit")
            values = list(sheet.iter_rows(values_only=True))
        finally:
            workbook.close()
        for find_header, parse_register in ((sap_gst.header_row, sap_gst.parse_purchase_register), (sap_gst.sales_header_row, sap_gst.parse_sales_register)):
            sap_header = find_header(values)
            if sap_header is None:
                continue
            rows, sap_metadata = parse_register(values, sap_header)
            normalized = [_canonical_row(row, index, "source") for index, row in enumerate(rows)]
            return normalized, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "validated", {"row_count": len(normalized), "content_sha256": digest, **sap_metadata}, content
        if not values or not values[0] or any(value in (None, "") for value in values[0]):
            raise ValueError("XLSX must include a non-empty header row")
        headers = [str(value).strip() for value in values[0]]
        _check_unique_headers("XLSX", headers)
        rows = []
        for row in values[1:]:
            if not any(value not in (None, "") for value in row):
                continue
            if len(row) != len(headers):
                raise ValueError("XLSX rows must have a consistent field count")
            rows.append(dict(zip(headers, row)))
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    elif suffix == ".xlsm":
        raise ValueError("Only CSV, XLSX, and PDF evidence files are supported")
    else:
        raise ValueError("Only CSV, XLSX, and PDF evidence files are supported")
    normalized = [_canonical_row(row, index, "source") for index, row in enumerate(rows)]
    return normalized, media_type, "validated", {"row_count": len(normalized), "content_sha256": digest}, content


def mark_amended_invoices(files: Sequence[tuple[Mapping[str, Any], list[dict[str, Any]]]]) -> None:
    """Point each GSTR-2B document at the row that amends it, across all (metadata, rows) files of one import.

    Both rows hold full values, so matching skips the original; it stays in the stored source rows.
    """
    live: dict[tuple[str, ...], dict[str, Any]] = {}
    portal = [item for item in files if item[0].get("source_family") == "gstr2b_portal"]
    for _, rows in sorted(portal, key=lambda item: _return_month(item[0].get("tax_period"), item[0].get("financial_year")) or ""):
        documents = [(row["section"].removesuffix("(Rejected)"), row) for row in rows if not row.get("report_as")]
        for section, row in sorted(documents, key=lambda item: item[0].endswith("A")):  # a month's own documents before its amendments
            # Sheet names pair up: B2B and B2BA, ISD and ISDA, IMPG and IMPGA.
            family = (section.removesuffix("A"), _norm(row.get("gstin")), _norm(row.get("port_code")))
            revised = (*family, _norm(row["invoice_number"]), row["invoice_date"])
            if section.endswith("A"):
                # An amended bill of entry keeps its number and date.
                original = (*family, _norm(row["original_invoice_number"]), row["original_invoice_date"]) if "original_invoice_number" in row else revised
                if original in live:
                    live[original]["superseded_by_row"] = row["row_id"]
                live[original] = row  # a later amendment may name either the first or the revised number
            live[revised] = row


def result_for_kind(kind: str, source_rows: Iterable[Mapping[str, Any]], book_rows: Iterable[Mapping[str, Any]], **options: Any) -> ReconciliationResult:
    normalized = normalize_kind(kind)
    if normalized == ReconciliationKind.BANK.value:
        return match_bank(source_rows, book_rows, **options)
    if normalized.startswith("gst") or normalized.startswith("gstr"):
        return match_gst(source_rows, book_rows, kind=normalized, **options)
    if normalized.startswith("tds"):
        return match_tds(source_rows, book_rows, kind=normalized, **options)
    return match_payroll_challan(source_rows, book_rows, kind=normalized, **options)


# --- XLSX export: the working a CA files or sends to the client. ---

_PARTY_KEYS = ("gstin", "supplier_gstin", "customer_gstin", "tan", "deductor_tan", "pan", "employee_id", "deductee_name")
_DOC_KEYS = ("invoice_number", "invoice_no", "document_no", "challan_number", "certificate_no", "deduction_id", "cheque_number", "reference", "voucher", "narration")
_DATE_KEYS = ("invoice_date", "date", "posting_date", "txn_date", "transaction_date", "deduction_date", "deposit_date", "payment_date", "period")


def _pick(row: Mapping[str, Any] | None, keys: Sequence[str]) -> Any:
    for key in keys:
        value = (row or {}).get(key)
        if value not in (None, ""):
            return value
    return None


def _number(value: Any) -> float | None:
    try:
        return float(Decimal(str(value))) if value not in (None, "") else None
    except (InvalidOperation, ValueError):
        return None


def _append(sheet: Any, values: Sequence[Any]) -> None:
    sheet.append(list(values))
    for cell in sheet[sheet.max_row]:
        # Client file text is data: a value starting with "=" must not become a live formula.
        if isinstance(cell.value, str) and cell.value.startswith("="):
            cell.data_type = "s"


# --- PDF return: its table figures beside the books. Same rules as returnSummaries in frontend/src/lib/live/reconciliations.ts. ---

_RETURN_TABLE_LABELS = {
    "3.1(a)": "Outward taxable supplies", "3.1(b)": "Outward zero-rated supplies", "3.1(c)": "Nil-rated and exempted supplies",
    "3.1(d)": "Inward supplies under reverse charge", "3.1(e)": "Non-GST outward supplies",
    "4A(1)": "ITC: import of goods", "4A(2)": "ITC: import of services", "4A(3)": "ITC: reverse charge (other)",
    "4A(4)": "ITC: inward supplies from ISD", "4A(5)": "ITC: all other",
    "4B(1)": "ITC reversed: rules 38, 42, 43 and s.17(5)", "4B(2)": "ITC reversed: others", "4C": "Net ITC available",
    "4A": "B2B supplies", "4B": "B2B supplies under reverse charge", "5": "B2C large invoices", "6A": "Exports",
    "6B": "Supplies to SEZ", "6C": "Deemed exports", "7": "B2C others", "8": "Nil-rated, exempted and non-GST",
    "9B-CDNR": "Credit / debit notes (registered)", "9B-CDNUR": "Credit / debit notes (unregistered)", "5 + 7": "B2C supplies",
    "3.1.1(i)": "E-commerce supplies taxed on the operator, s.9(5)",
    "3.1.1(ii)": "Supplies through an e-commerce operator, s.9(5)",
    "4D(1)": "ITC reclaimed after earlier reversal",
    "4D(2)": "Ineligible ITC: s.16(4) and place of supply",
    "9A": "Amended invoices: change in value and tax",
    "9C": "Amended credit / debit notes: change in value and tax",
    "10": "Amended B2C others: change in value and tax",
    "11A": "Advances received, amended: change in value and tax",
    "11B": "Advances adjusted, amended: change in value and tax",
}
_RETURN_COLUMNS = (("taxable_value", "Taxable value"), ("value", "Value"), ("igst", "IGST"), ("cgst", "CGST"), ("sgst", "SGST"), ("cess", "Cess"), ("nil", "Nil"), ("exempted", "Exempted"), ("non_gst", "Non-GST"))
_MONTH_NAMES = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_REGISTER_CODES = {"4A", "4B", "5 + 7", "6A", "6B", "6C", "8", "9B-CDNR", "9B-CDNUR"}


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value != "" else None


def _col(row: Mapping[str, Any], *names: str) -> Any:
    """Column lookup ignoring case, spaces and punctuation: "IGST Amount" and "igst_amount" are the same column."""
    for key, value in row.items():
        if re.sub(r"[^a-z0-9]", "", str(key).lower()) in names and value not in (None, ""):
            return value
    return None


def _num(value: Any) -> Decimal:
    try:
        parsed = Decimal(str(value).replace(",", "")) if value not in (None, "") else Decimal("0")
    except InvalidOperation:
        return Decimal("0")
    return parsed if parsed.is_finite() else Decimal("0")


def _month_label(ym: str) -> str:
    return f"{_MONTH_NAMES[int(ym[5:]) - 1].capitalize()} {ym[:4]}"


def _return_month(period: str | None, financial_year: str | None) -> str | None:
    """Period "April" in financial year "2026-27" is 2026-04; January to March fall in the later year."""
    name = (period or "").strip().lower()
    start = re.match(r"(\d{4})", financial_year or "")
    if name not in _MONTH_NAMES or not start:
        return None
    month = _MONTH_NAMES.index(name) + 1
    return f"{int(start[1]) + (0 if month >= 4 else 1)}-{month:02d}"


def _date_month(value: Any) -> str | None:
    text = "" if value is None else str(value)
    if iso := re.match(r"(\d{4})-(\d{2})", text):
        return f"{iso[1]}-{iso[2]}"
    if dmy := re.match(r"\d{1,2}[-/.](0?[1-9]|1[0-2])[-/.](\d{4})", text):
        return f"{dmy[2]}-{int(dmy[1]):02d}"
    parsed = _parse_date(text)  # "15-Apr-2026" and the other formats the matcher accepts
    return parsed.strftime("%Y-%m") if parsed else None


def _register_table(row: Mapping[str, Any]) -> str | None:
    # shortcut: column names are those of the SAP GSTR-1 register export (ZGST-01), as in the frontend; add another export's names in both.
    kind = str(_col(row, "type", "gstr1type", "section") or "").upper()
    if kind == "B2B":
        invoice_type = str(_col(row, "invoicetype") or "").upper()
        if invoice_type in ("SEWP", "SEWOP"):
            return "6B"
        if invoice_type == "DE":
            return "6C"
        return "4B" if str(_col(row, "reversecharge") or "").upper().startswith("Y") else "4A"
    return {"B2CL": "5 + 7", "B2CS": "5 + 7", "EXP": "6A", "NIL": "8", "CDNR": "9B-CDNR", "CDNUR": "9B-CDNUR"}.get(kind)


def _register_totals(rows: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, dict[str, str]]] | None:
    """A GSTR-1 register (a row per invoice or note with a GSTR-1 type column) totalled into the return's tables, by month.
    A credit note counts negative; a note falls in the month of its own date, not the invoice's."""
    typed = [(row, table) for row in rows if (table := _register_table(row)) is not None]
    if not typed:
        return None
    months: dict[str, dict[str, dict[str, Decimal]]] = {}
    for row, table in typed:
        note = table.startswith("9B")
        when = (_col(row, "creditdebitnotedate", "notedate") or _col(row, "supplierinvoicedate", "invoicedate")) if note else _col(row, "supplierinvoicedate", "invoicedate", "documentdate")
        month = _date_month(when)
        if not month:
            continue
        sign = -1 if note and str(_col(row, "creditdebitnotetype", "notetype") or "C").upper().startswith("C") else 1
        nil, exempted, non_gst = _num(_col(row, "totalnilratedoutwardsupplies", "nilrated")), _num(_col(row, "totalexemptedoutwardsupplies", "exempted")), _num(_col(row, "totalnongstoutwardsupplies", "nongst"))
        add = {
            "value": nil + exempted + non_gst if table == "8" else _num(_col(row, "taxablevalueofgoodsorservice", "taxablevalue", "taxableamount")),
            "igst": _num(_col(row, "igstamount", "igst")),
            "cgst": _num(_col(row, "cgstamount", "cgst")),
            "sgst": _num(_col(row, "sgstamount", "sgst")) + _num(_col(row, "utgstamount", "utgst")),
            "cess": _num(_col(row, "cessamount", "cess")),
            **({"nil": nil, "exempted": exempted, "non_gst": non_gst} if table == "8" else {}),
        }
        sums = months.setdefault(month, {}).setdefault(table, {})
        for key, value in add.items():
            sums[key] = sums.get(key, Decimal("0")) + sign * value
    return {month: {code: {key: format(value.quantize(Decimal("0.01")), "f") for key, value in sums.items()} for code, sums in tables.items()} for month, tables in months.items()}


def return_summaries(reconciliation: Any) -> list[dict[str, Any]]:
    """What was read from each PDF return, table by table, with the books figure beside it where the books give one."""
    book_sources = [source for source in reconciliation.sources if source.source_role == "book"]
    book_rows = [row for source in book_sources for row in (source.rows or [])]
    books: dict[str, Mapping[str, Any]] = {}
    # Tally figures carry their month; older reconciliations hold one row per table for the whole period.
    tally_months: dict[str, dict[str, Mapping[str, Any]]] = {}
    tally_codes: set[str] = set()
    for row in book_rows:
        if not isinstance(row.get("reference"), str):
            continue
        code = "5 + 7" if row["reference"] == "B2C" else row["reference"]
        if isinstance(row.get("month"), str):
            tally_codes.add(code)
            tally_months.setdefault(row["month"], {})[code] = row
        else:
            books[code] = row
    register = _register_totals(book_rows) if reconciliation.kind == ReconciliationKind.GSTR1_SALES.value and not books and not tally_codes else None
    tolerance = max(_num((reconciliation.tolerance_config or {}).get("amount_tolerance")) or Decimal("0.01"), Decimal("0.01"))
    register_name = book_sources[0].original_filename if book_sources else "the books register"
    out = []
    for source in reconciliation.sources:
        if source.source_role != "statutory" or source.validation_status != "evidence_only":
            continue
        ref = source.evidence_reference or {}
        summary = ref.get("return_summary") or None
        tables: Mapping[str, Mapping[str, Any]] = (summary or {}).get("tables") or {}
        present = {key for values in tables.values() for key in values}
        columns = [(key, label) for key, label in _RETURN_COLUMNS if key in present]
        rows = [{"code": code, "values": {key: _str(values.get(key)) for key, _ in columns}} for code, values in tables.items()]
        # GSTR-1 splits B2C into tables 5 and 7; the books cannot tell large from small inter-state B2C, so they are compared together.
        b2c = [row for row in rows if row["code"] in ("5", "7")]
        if b2c:
            def b2c_sum(key: str) -> str | None:
                found = [_num(row["values"][key]) for row in b2c if row["values"][key] is not None]
                return format(sum(found, Decimal("0")).quantize(Decimal("0.01")), "f") if found else None
            rows.append({"code": "5 + 7", "values": {key: b2c_sum(key) for key, _ in columns}})
        month = _return_month(_str((summary or {}).get("period")), _str((summary or {}).get("financial_year")))
        month_totals = register.get(month) if register and month else None
        for row in rows:
            # The register (or the Tally vouchers) cover every month, so a table with nothing in this month is 0 in the books.
            register_sums = month_totals.get(row["code"], {}) if month_totals is not None and row["code"] in _REGISTER_CODES else None
            tally_sums = tally_months.get(month, {}).get(row["code"], {}) if month and row["code"] in tally_codes else None
            sums = register_sums if register_sums is not None else tally_sums
            book = sums if sums is not None else books.get(row["code"])
            row["label"] = _RETURN_TABLE_LABELS.get(row["code"], row["code"])
            row["books"], row["differs"], row["ledger"] = None, [], None
            if book is None:
                continue
            row["ledger"] = _str(book.get("ledger"))
            row["books"] = {key: (None if row["values"][key] is None else _str(sums.get(key)) or "0.00") if sums is not None else _str(book.get(key)) for key, _ in columns}
            row["differs"] = [key for key, _ in columns if row["books"][key] is not None and abs(_num(row["values"][key]) - _num(row["books"][key])) > tolerance]
        if ref.get("extraction") == "failed":
            error = f"Figures could not be read: {_str(ref.get('extraction_error')) or 'unknown layout'}"
        else:
            error = None if summary else "Not a GSTR-3B or GSTR-1 PDF: kept as evidence only."
        if register:
            books_from = f"totals of {register_name} for {_month_label(month) if month else 'this month'}"
        else:
            books_from = f"worked out from the imported Tally vouchers{f' for {_month_label(month)}' if tally_codes and month else ''}"
        books_note = None
        if register and summary and month_totals is None:
            covered = ", ".join(_month_label(m) for m in sorted(register))
            books_note = f"{register_name} has no rows for {_month_label(month) if month else _str(summary.get('period')) or 'this period'}; its rows are dated {covered}. Upload the register for this month to compare."
        form = str(summary.get("form") or "").upper().replace("GSTR", "GSTR-") if summary else None
        out.append({"file": source.original_filename, "form": form, "period": _str((summary or {}).get("period")), "gstin": _str((summary or {}).get("gstin")), "error": error, "columns": columns, "rows": rows, "has_books": any(row["books"] is not None for row in rows), "books_from": books_from, "books_note": books_note, "not_read": f"Tables not read from this PDF: {', '.join(summary['not_read'])}. Check them on the return itself." if summary and summary.get("not_read") else None})
    return out


def _return_sheet(book: Any, summaries: list[dict[str, Any]]) -> None:
    sheet = book.create_sheet("Return vs books")
    for index, item in enumerate(summaries):
        if index:
            _append(sheet, ())
        _append(sheet, ("Return file", item["file"]))
        for label, value in (("Form", item["form"]), ("Period", item["period"]), ("GSTIN", item["gstin"])):
            if value:
                _append(sheet, (label, value))
        if item["error"]:
            _append(sheet, ("Note", item["error"]))
            continue
        _append(sheet, ("Books figures", item["books_from"] if item["has_books"] else "none: add the books to compare"))
        for note in (item["books_note"], item["not_read"]):
            if note:
                _append(sheet, ("Note", note))
        _append(sheet, ())
        header = ["Table", "Description"]
        for _, label in item["columns"]:
            header += [f"{label} (return)", f"{label} (books)", f"{label} difference"]
        _append(sheet, (*header, "Result", "Books ledgers"))
        for row in item["rows"]:
            cells: list[Any] = [row["code"], row["label"]]
            for key, _ in item["columns"]:
                ret, bk = _number(row["values"][key]), _number((row["books"] or {}).get(key))
                cells += [ret, bk, None if bk is None else round((ret or 0) - bk, 2)]
            result = "No books figure" if row["books"] is None else ("Differs" if row["differs"] else "Agrees")
            _append(sheet, (*cells, result, row["ledger"]))


# The books ledger holding the compared figure; the invoice value sits in the party's ledger.
_COMPARED_LEDGERS = {"TAXABLE_MISMATCH": "taxable_ledger", "TAX_MISMATCH": "tax_ledger"}
_PARTY_LEDGER_KEYS = ("supplier", "customer", "vendor")


def _books_ledger(book_row: Mapping[str, Any] | None, code: str) -> str | None:
    return _pick(book_row, (_COMPARED_LEDGERS.get(code, ""), *_PARTY_LEDGER_KEYS))


def _row_month(*rows: Mapping[str, Any] | None) -> str | None:
    return next((month for row in rows if row for key in _DATE_KEYS if (month := _date_month(row.get(key)))), None)


# --- GST kinds: both sides of every invoice, so a line can be found again in the return and in the books file. ---

# kind -> (the return, who the other party is, where the row keeps that party's GSTIN)
_GST_SHEETS = {
    ReconciliationKind.GST_2B_PURCHASES.value: ("GSTR-2B", "Supplier", ("gstin", "supplier_gstin")),
    ReconciliationKind.GSTR1_SALES.value: ("GSTR-1", "Customer", ("gstin", "customer_gstin")),  # supplier_gstin is the company itself
    ReconciliationKind.GSTR3B_BOOKS.value: ("GSTR-3B", "Party", ("gstin", "supplier_gstin", "customer_gstin")),
}
_NAME_KEYS = ("supplier_name", "supplier", "customer_name", "customer", "vendor")
_NUMBER_KEYS = ("invoice_number", "invoice_no", "document_no", "reference")


def _date_cell(value: Any) -> date | str | None:
    """A real date, whichever way the file wrote it. Text that is not a date stays as it is."""
    text = _text(value)
    return _parse_date(text) or _parse_date(text[:10]) or text or None  # [:10]: a date with a time


def _row_spans(numbers: Iterable[int]) -> str | None:
    """Sheet rows 5, 6, 7 and 9 as "5-7, 9"."""
    spans: list[list[int]] = []
    for number in numbers:
        if spans and number == spans[-1][1] + 1:
            spans[-1][1] = number
        else:
            spans.append([number, number])
    return ", ".join(str(first) if first == last else f"{first}-{last}" for first, last in spans) or None


def _taxable(row: Mapping[str, Any]) -> float | None:
    return float(_decimal(row["taxable_amount"])) if row.get("taxable_amount") not in (None, "") else None


def _tax(row: Mapping[str, Any]) -> float | None:
    """The row's tax; the sum of its heads where the file gives only those; None where it gives neither."""
    keys = ("tax_amount",) if row.get("tax_amount") not in (None, "") else gst_returns.TAX_HEADS
    given = [row[key] for key in keys if row.get(key) not in (None, "")]
    return float(sum(map(_decimal, given), Decimal("0"))) if given else None


def _gst_header(kind: str) -> tuple[str, ...]:
    form, party, _ = _GST_SHEETS[kind]
    amounts = (name for field in ("taxable value", "tax", "invoice value") for name in (f"{form} {field}", f"Books {field}", f"{field.capitalize()}: {form} less books"))
    return (party, "GSTIN", "Books GSTIN", "Month", f"{form} invoice number", f"{form} invoice date", "Books invoice number", "Books invoice date", "Posting date", "Books voucher", "Books file rows", *amounts)


def _gst_cells(source: Mapping[str, Any] | None, books: Sequence[Mapping[str, Any]], month: str | None, kind: str) -> tuple[Any, ...]:
    """The cells under _gst_header. Where several books rows could be the invoice, their names and numbers are listed, and a date or amount only if they share it."""
    gstin_keys = _GST_SHEETS[kind][2]

    def listed(keys: Sequence[str], rows: Sequence[Mapping[str, Any]] = books) -> str | None:
        return ", ".join(dict.fromkeys(str(value) for row in rows if (value := _pick(row, keys)) is not None)) or None  # str: an invoice number is no amount

    def shared(value: Any) -> Any:
        found = {value(row) for row in books}
        return found.pop() if len(found) == 1 else None

    amounts: list[float | None] = []
    for value in (_taxable, _tax, lambda row: float(_amount(row, kind))):
        in_return, in_books = value(source) if source else None, shared(value)
        amounts += [in_return, in_books, None if in_return is None or in_books is None else round(in_return - in_books, 2)]
    return_rows = [source] if source else []
    return (
        listed(_NAME_KEYS, return_rows) or listed(_NAME_KEYS), listed(gstin_keys, return_rows) or listed(gstin_keys), listed(gstin_keys), _month_label(month) if month else None,
        listed(_NUMBER_KEYS, return_rows), _date_cell(_pick(source, ("invoice_date", "date"))),
        listed(_NUMBER_KEYS), shared(lambda row: _date_cell(_pick(row, ("invoice_date", "date")))), shared(lambda row: _date_cell(row.get("posting_date"))),
        listed(("voucher_number",)), _row_spans(number for row in books if isinstance(row.get("sheet_rows"), list) for number in row["sheet_rows"] if isinstance(number, int)),
        *amounts,
    )


# The exception about each group of three amount columns that end _gst_header, in their order.
_AMOUNT_CODES = ("TAXABLE_MISMATCH", "TAX_MISMATCH", "AMOUNT_MISMATCH")


def _amounts_once(cells: tuple[Any, ...], code: str, codes: Sequence[str]) -> tuple[Any, ...]:
    """Where an invoice has several exceptions, each amount goes on the line about it, else on the first line, so that a column's sum counts the invoice once."""
    start = len(cells) - 3 * len(_AMOUNT_CODES)
    shown_on = [about if about in codes else codes[0] for about in _AMOUNT_CODES for _ in range(3)]
    return (*cells[:start], *(cell if cell is None or on == code else "See other line" for cell, on in zip(cells[start:], shown_on)))


def _gst_table(book: Any, title: str, header: Sequence[str], rows: Sequence[Sequence[Any]], frozen: str) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    sheet = book.create_sheet(title)
    widths = [max(map(len, name.split())) + 4 for name in header]  # a heading wraps between words, beside its filter button
    for number, values in enumerate((header, *rows), 1):
        for column, value in enumerate(values, 1):
            if value in (None, ""):
                continue
            cell = sheet.cell(number, column, value)
            if number == 1:
                cell.font, cell.fill, cell.alignment = Font(bold=True), PatternFill("solid", start_color="E2E8F0"), Alignment(wrap_text=True, vertical="top")
                continue
            if isinstance(value, str):
                cell.data_type = "s"  # client file text is data: a value starting with "=" must not become a live formula
                length = len(value)
            elif isinstance(value, float):
                cell.number_format = "#,##0.00"
                length = len(f"{value:,.2f}")
            else:
                cell.number_format = "dd-mmm-yyyy"
                length = 11
            widths[column - 1] = max(widths[column - 1], length + 3)
    for column, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(column)].width = min(width, 45)
    sheet.row_dimensions[1].height = 48
    sheet.freeze_panes = frozen
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(header))}{len(rows) + 1}"


def _gst_sheets(book: Any, reconciliation: Any, rows_by_id: Mapping[tuple[str, str], Mapping[str, Any]]) -> None:
    kind = reconciliation.kind
    # A GSTR-2B row names its return period; the financial year is on the file it came from.
    filed = {str(row.get("row_id")): _return_month(_str(row.get("return_period")), _str((source.evidence_reference or {}).get("financial_year"))) for source in reconciliation.sources if source.source_role == "statutory" for row in (source.rows or [])}

    def both_sides(item: Any, books_amount: Any = None) -> tuple[Mapping[str, Any] | None, list[Mapping[str, Any]], str | None]:
        """The return row, the books rows and the month of a match or an exception; the stored amount where a row is gone."""
        source = next((rows_by_id[("statutory", str(i))] for i in item.source_row_ids if ("statutory", str(i)) in rows_by_id), None) or ({"total_amount": item.source_amount} if item.source_row_ids else None)
        books = [rows_by_id[("book", str(i))] for i in item.book_row_ids if ("book", str(i)) in rows_by_id] or ([{"total_amount": books_amount}] if item.book_row_ids and books_amount is not None else [])
        month = next((filed[i] for i in map(str, item.source_row_ids) if filed.get(i)), None) or _row_month(*books[:1], source)
        return source, books, month

    def pair(item: Any) -> tuple[tuple[str, ...], tuple[str, ...]]:
        return tuple(map(str, item.source_row_ids)), tuple(map(str, item.book_row_ids))

    codes: defaultdict[Any, list[str]] = defaultdict(list)
    for item in reconciliation.exceptions:
        codes[pair(item)].append(item.code)
    never_listed: list[Mapping[str, Any]] = []
    rows: list[tuple[Any, ...]] = []
    for item in reconciliation.exceptions:
        source, books, month = both_sides(item)
        if item.code == NOT_IN_2B:  # one line for all of them; their own sheet lists each
            never_listed += books
            month = None
            books = [{"invoice_number": f"{len(books)} purchase{'' if len(books) == 1 else 's'}", "invoice_value": sum((_amount(row, kind) for row in books), Decimal("0")), **{field: sum((_num(row.get(field)) for row in books), Decimal("0")) for field in ("taxable_amount", "tax_amount")}}]
        rows.append((item.code, item.status, *_amounts_once(_gst_cells(source, books, month, kind), item.code, codes[pair(item)]), _books_ledger(books[0] if books else None, item.code), item.rule_explanation, item.explanation, item.resolution))
    _gst_table(book, "Exceptions", ("Code", "Status", *_gst_header(kind), "Books ledger", "Reason", "Explanation", "Resolution"), rows, "D2")

    if never_listed:
        columns = ("Supplier", "Books invoice number", "Books invoice date", "Posting date", "Books voucher", "Books file rows", "Books taxable value", "Books tax", "Books invoice value")
        rows = []
        for row in never_listed:
            cells = dict(zip(_gst_header(kind), _gst_cells(None, [row], None, kind)))
            rows.append((*(cells[name] for name in columns), _pick(row, ("taxable_ledger",))))
        _gst_table(book, "Not in GSTR-2B", (*columns, "Books ledger"), rows, "B2")

    rows = []
    for match in reconciliation.matches:
        source, books, month = both_sides(match, match.book_amount)
        rows.append((*_gst_cells(source, books, month, kind), (match.comparison or {}).get("note")))
    _gst_table(book, "Matched", (*_gst_header(kind), "Note"), rows, "B2")


def _plain_sheets(book: Any, reconciliation: Any, find: Any) -> None:
    """The bank, TDS and payroll kinds."""
    sheet = book.create_sheet("Exceptions")
    _append(sheet, ("Code", "Reason", "Status", "Party", "Document", "Date", "Books amount", "Source amount", "Explanation", "Resolution", "Month"))
    for item in reconciliation.exceptions:
        source_row, book_row = find("statutory", item.source_row_ids), find("book", item.book_row_ids)
        ref_row = book_row or source_row
        if reconciliation.kind == ReconciliationKind.BANK.value:
            # One side only: a books-only item carries its signed books amount in source_amount.
            books_only = item.code == BOOKS_ONLY
            books_amount, source_amount = (_number(item.source_amount), None) if books_only else (None, _number(item.source_amount))
        elif item.code == "BASE_MISMATCH":  # it compares the base: showing the total there reads as a zero difference
            books_amount, source_amount = _number((book_row or {}).get("base")), _number((source_row or {}).get("base"))
        else:
            # source_amount is the row's amount on its first exception only (0 on the rest, so totals add up): show each row's own amount.
            books_amount = _number(_amount(book_row, reconciliation.kind)) if book_row else None
            source_amount = _number(_amount(source_row, reconciliation.kind)) if source_row else _number(item.source_amount)
        month = _row_month(book_row, source_row)
        _append(sheet, (
            item.code, item.rule_explanation, item.status,
            _pick(ref_row, _PARTY_KEYS), _pick(ref_row, _DOC_KEYS), _pick(ref_row, _DATE_KEYS),
            books_amount, source_amount,
            item.explanation, item.resolution, _month_label(month) if month else None,
        ))

    sheet = book.create_sheet("Matched")
    _append(sheet, ("Party", "Document", "Date", "Source amount", "Books amount", "Difference", "Note"))
    for match in reconciliation.matches:
        ref_row = find("statutory", match.source_row_ids) or find("book", match.book_row_ids)
        _append(sheet, (_pick(ref_row, _PARTY_KEYS), _pick(ref_row, _DOC_KEYS), _pick(ref_row, _DATE_KEYS), _number(match.source_amount), _number(match.book_amount), _number(match.amount_difference), (match.comparison or {}).get("note")))


def to_xlsx(reconciliation: Any) -> bytes:
    from openpyxl import Workbook

    rows_by_id = {(source.source_role, str(row.get("row_id"))): row for source in reconciliation.sources for row in (source.rows or [])}
    find = lambda role, ids: next((rows_by_id[(role, str(i))] for i in ids if (role, str(i)) in rows_by_id), None)
    is_gst = reconciliation.kind in _GST_SHEETS
    tolerance = reconciliation.tolerance_config or {}
    book = Workbook()
    sheet = book.active
    sheet.title = "Summary"
    for label, value in (
        ("Reconciliation", f"RC-{reconciliation.id:02d}"),
        ("Kind", reconciliation.kind),
        ("Status", reconciliation.status),
        ("Amount tolerance", _number(tolerance.get("amount_tolerance"))),
        ("Source total", _number(reconciliation.source_total)),
        ("Matched total", _number(reconciliation.matched_total)),
        ("Exception total", _number(reconciliation.exception_total)),
        ("Matched pairs", len(reconciliation.matches)),
        ("Exceptions", len(reconciliation.exceptions)),
        ("Open exceptions", sum(1 for item in reconciliation.exceptions if item.status == "open")),
    ):
        _append(sheet, (label, value))
    _append(sheet, ())
    _append(sheet, ("Input files", "Side", "Rows", "Status"))
    for source in reconciliation.sources:
        _append(sheet, (source.original_filename, "Books" if source.source_role == "book" else "Source", source.row_count, source.validation_status))
    if is_gst and (notes := [(source.original_filename, note) for source in reconciliation.sources for note in (source.evidence_reference or {}).get("notes") or ()]):
        _append(sheet, ())
        _append(sheet, ("Notes on the files",))
        for name_and_note in notes:
            _append(sheet, name_and_note)
    # A PDF return has no rows to match: its comparison is table figures against the books.
    if summaries := return_summaries(reconciliation):
        _return_sheet(book, summaries)

    if is_gst:
        _gst_sheets(book, reconciliation, rows_by_id)
    else:
        _plain_sheets(book, reconciliation, find)

    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
