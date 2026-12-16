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
from collections import defaultdict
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
from app.ingestion import gst_returns, limits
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
    exceptions: Mapped[list["ReconciliationException"]] = relationship("ReconciliationException", back_populates="reconciliation", cascade="all, delete-orphan")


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


def _dates(row: Mapping[str, Any], kind: str) -> tuple[date | None, date | None]:
    if kind in {ReconciliationKind.PF.value, ReconciliationKind.PT.value, ReconciliationKind.ESI.value}:
        return _parse_date(row.get("period_start") or row.get("period")), _parse_date(row.get("payment_date"))
    return _parse_date(row.get("invoice_date") or row.get("deduction_date") or row.get("transaction_date") or row.get("date")), _parse_date(row.get("payment_date"))


def _date_gap(source: Mapping[str, Any], target: Mapping[str, Any], kind: str) -> int | None:
    left, right = _dates(source, kind)[0], _dates(target, kind)[0]
    return abs((left - right).days) if left and right else None


def _same_gstin(source: Mapping[str, Any], targets: Sequence[Mapping[str, Any]], candidates: list[int], kind: str) -> list[int]:
    """Two suppliers can issue the same invoice number; on GST kinds the supplier GSTIN picks the right one."""
    gstin = _norm(source.get("gstin"))
    if not gstin or not kind.startswith("gst"):
        return candidates
    same = [i for i in candidates if _norm(targets[i].get("gstin")) == gstin]
    return same if len(same) == 1 else candidates


def _candidate_rows(source: Mapping[str, Any], targets: Sequence[Mapping[str, Any]], index: int, kind: str, amount_tolerance: Decimal, date_tolerance_days: int, consumed: set[int], target_identifiers: dict[str, list[int]] = None) -> list[int]:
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
        # An explicit statutory identity is authoritative; amount/date similarity
        # cannot silently relabel a different challan or payment reference.
        explicit = _norm(source.get("challan_number") or source.get("payment_reference") or source.get("transaction_id") or source.get("reference"))
        if explicit:
            return []
    available = [i for i in range(len(targets)) if i not in consumed]
    if not available:
        return []
    if not identifier and kind in {ReconciliationKind.PF.value, ReconciliationKind.PT.value, ReconciliationKind.ESI.value} and not _norm(source.get("employee_id")):
        return []
    # Unkeyed rows may only fall back to explicit date/amount tolerances.
    candidates = [
        i for i in available
        if abs(_amount(source, kind) - _amount(targets[i], kind)) <= amount_tolerance
        and (_date_gap(source, targets[i], kind) is None or _date_gap(source, targets[i], kind) <= date_tolerance_days)
    ]
    if candidates:
        return candidates
    # For statutory exports that omit row keys, preserve deterministic row-order pairing
    # so field-level PAN/employee/GSTIN discrepancies remain visible as exceptions.
    employee_only = kind in {ReconciliationKind.PF.value, ReconciliationKind.PT.value, ReconciliationKind.ESI.value} and _norm(source.get("employee_id")) and not _norm(source.get("challan_number") or source.get("payment_reference"))
    if (not identifier or employee_only) and index < len(targets) and index not in consumed:
        return [index]
    return []


def _compare(source: Mapping[str, Any], target: Mapping[str, Any], kind: str, *, amount_tolerance: Decimal, date_tolerance_days: int) -> list[tuple[str, str]]:
    differences: list[tuple[str, str]] = []
    if kind in {ReconciliationKind.GST_2B_PURCHASES.value, ReconciliationKind.GSTR1_SALES.value, ReconciliationKind.GSTR3B_BOOKS.value}:
        if source.get("gstin") and target.get("gstin") and _norm(source.get("gstin")) != _norm(target.get("gstin")):
            differences.append(("GSTIN_MISMATCH", "Normalized GSTIN differs between statutory and book rows."))
        if source.get("vendor") and target.get("vendor") and _norm(source.get("vendor")) != _norm(target.get("vendor")):
            differences.append(("VENDOR_MISMATCH", "Normalized vendor/customer differs between statutory and book rows."))
        for source_key, target_key, code, label in (
            ("taxable_amount", "taxable_amount", "TAXABLE_MISMATCH", "taxable amount"),
            ("tax_amount", "tax_amount", "TAX_MISMATCH", "tax amount"),
        ):
            if source.get(source_key) is not None and target.get(target_key) is not None and abs(_decimal(source.get(source_key)) - _decimal(target.get(target_key))) > amount_tolerance:
                differences.append((code, f"The {label} is outside the configured tolerance."))
        # Under reverse charge the books credit the supplier without tax and post the tax apart, so only taxable value compares.
        reverse_charge_books = _norm(source.get("reverse_charge")) in {"YES", "Y"} and target.get("tax_amount") in (None, "") and target.get("taxable_amount") not in (None, "")
        if not reverse_charge_books and abs(_amount(source, kind) - _amount(target, kind)) > amount_tolerance:
            differences.append(("AMOUNT_MISMATCH", "The selected GST amount basis is outside the configured tolerance."))
        gap = _date_gap(source, target, kind)
        if gap is not None and gap > date_tolerance_days:
            differences.append(("DATE_MISMATCH", "Invoice dates differ beyond the configured tolerance."))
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
        gap = _date_gap(source, target, kind)
        if gap is not None and gap > date_tolerance_days:
            differences.append(("TIMING_MISMATCH", "Deduction dates differ beyond the configured timing tolerance."))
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


def _reconcile(source_rows: Iterable[Mapping[str, Any]], target_rows: Iterable[Mapping[str, Any]], kind: str, *, amount_tolerance: Decimal = Decimal("0.01"), date_tolerance_days: int = 0, evidence_reference: Mapping[str, Any] | None = None) -> ReconciliationResult:
    source = tuple(_canonical_row(row, index, "source") for index, row in enumerate(source_rows))
    target = tuple(_canonical_row(row, index, "book") for index, row in enumerate(target_rows))
    for row in (*source, *target):
        _validate_numeric_fields(row)
        
    target_identifiers = defaultdict(list)
    for i, target_row in enumerate(target):
        identifier = _identifier(target_row, kind)
        if identifier:
            target_identifiers[identifier].append(i)
            
    consumed: set[int] = set()
    matches: list[MatchItem] = []
    exceptions: list[ExceptionItem] = []
    source_total = sum((_amount(row, kind) for row in source), Decimal("0"))
    matched_total = Decimal("0")
    exception_total = Decimal("0")
    for index, row in enumerate(source):
        amount = _amount(row, kind)
        candidates = _candidate_rows(row, target, index, kind, amount_tolerance, date_tolerance_days, consumed, target_identifiers)
        if len(candidates) > 1:
            exceptions.append(ExceptionItem("DUPLICATE", (row["row_id"],), tuple(target[i]["row_id"] for i in candidates), amount, "More than one target row has the same normalized identity." , dict(evidence_reference or {})))
            exception_total += amount
            continue
        if not candidates:
            exceptions.append(ExceptionItem("MISSING", (row["row_id"],), (), amount, "No target row matched the normalized identity within configured tolerances.", dict(evidence_reference or {})))
            exception_total += amount
            continue
        target_index = candidates[0]
        consumed.add(target_index)
        target_row = target[target_index]
        differences = _compare(row, target_row, kind, amount_tolerance=amount_tolerance, date_tolerance_days=date_tolerance_days)
        if differences:
            first = True
            for code, explanation in differences:
                exceptions.append(ExceptionItem(code, (row["row_id"],), (target_row["row_id"],), amount if first else Decimal("0"), explanation, dict(evidence_reference or {}), journal_line_id=_journal_line_id(target_row)))
                first = False
            exception_total += amount
            continue
        book_amount = _amount(target_row, kind)
        matches.append(MatchItem((row["row_id"],), (target_row["row_id"],), amount, book_amount, amount - book_amount, {"identity": _identifier(row, kind) or "row_order"}, journal_line_id=_journal_line_id(target_row)))
        matched_total += amount
    for index, row in enumerate(target):
        if index not in consumed:
            exceptions.append(ExceptionItem("EXTRA_BOOK_ROW", (), (row["row_id"],), Decimal("0"), "Book row has no corresponding statutory/source row.", dict(evidence_reference or {}), journal_line_id=_journal_line_id(row)))
    status = "exceptions" if exceptions else "matched"
    return ReconciliationResult(normalize_kind(kind), source_total, matched_total, exception_total, "source_row_amount", tuple(matches), tuple(exceptions), status)


def match_gst(source_rows: Iterable[Mapping[str, Any]] | None = None, book_rows: Iterable[Mapping[str, Any]] | None = None, *, purchases: Iterable[Mapping[str, Any]] | None = None, sales: Iterable[Mapping[str, Any]] | None = None, books: Iterable[Mapping[str, Any]] | None = None, statutory_rows: Iterable[Mapping[str, Any]] | None = None, kind: str | ReconciliationKind = ReconciliationKind.GST_2B_PURCHASES, amount_tolerance: Decimal | str = Decimal("0.01"), date_tolerance_days: int = 0, date_tolerance: int | None = None, tolerance: Decimal | str | None = None, evidence_reference: Mapping[str, Any] | None = None) -> ReconciliationResult:
    normalized_kind = normalize_kind(kind)
    left = source_rows if source_rows is not None else statutory_rows
    right = book_rows
    if left is None:
        left = purchases if normalized_kind == ReconciliationKind.GST_2B_PURCHASES.value else sales
    if right is None:
        right = books
    return _reconcile(left or (), right or (), normalized_kind, amount_tolerance=_decimal(tolerance if tolerance is not None else amount_tolerance), date_tolerance_days=date_tolerance if date_tolerance is not None else date_tolerance_days, evidence_reference=evidence_reference)


def match_tds(source_rows: Iterable[Mapping[str, Any]] | None = None, book_rows: Iterable[Mapping[str, Any]] | None = None, *, deductor_rows: Iterable[Mapping[str, Any]] | None = None, deductee_rows: Iterable[Mapping[str, Any]] | None = None, source: Iterable[Mapping[str, Any]] | None = None, books: Iterable[Mapping[str, Any]] | None = None, kind: str | ReconciliationKind = ReconciliationKind.TDS_26AS, amount_tolerance: Decimal | str = Decimal("0.01"), timing_tolerance_days: int = 0, timing_tolerance: int | None = None, date_tolerance_days: int | None = None, evidence_reference: Mapping[str, Any] | None = None) -> ReconciliationResult:
    normalized_kind = normalize_kind(kind)
    left = source_rows if source_rows is not None else (deductor_rows or source or ())
    right = book_rows if book_rows is not None else (deductee_rows or books or ())
    effective_timing = timing_tolerance if timing_tolerance is not None else (date_tolerance_days if date_tolerance_days is not None else timing_tolerance_days)
    return _reconcile(left, right, normalized_kind, amount_tolerance=_decimal(amount_tolerance), date_tolerance_days=effective_timing, evidence_reference=evidence_reference)


def match_payroll_challan(payroll_rows: Iterable[Mapping[str, Any]] | None = None, challan_rows: Iterable[Mapping[str, Any]] | None = None, *, source_rows: Iterable[Mapping[str, Any]] | None = None, book_rows: Iterable[Mapping[str, Any]] | None = None, kind: str | ReconciliationKind = ReconciliationKind.PF, amount_tolerance: Decimal | str = Decimal("0.01"), date_tolerance_days: int = 0, date_tolerance: int | None = None, evidence_reference: Mapping[str, Any] | None = None) -> ReconciliationResult:
    left = payroll_rows if payroll_rows is not None else (source_rows or ())
    right = challan_rows if challan_rows is not None else (book_rows or ())
    return _reconcile(left, right, normalize_kind(kind), amount_tolerance=_decimal(amount_tolerance), date_tolerance_days=date_tolerance if date_tolerance is not None else date_tolerance_days, evidence_reference=evidence_reference)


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


def match_bank(source_rows: Iterable[Mapping[str, Any]], book_rows: Iterable[Mapping[str, Any]], *, amount_tolerance: Decimal | str = Decimal("0.01"), date_tolerance_days: int = 0, evidence_reference: Mapping[str, Any] | None = None, **_: Any) -> ReconciliationResult:
    """Pair statement and bank-ledger rows by amount within tolerance and date within the window.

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
        candidates = [j for j, gap in gaps.items() if gap is None or gap <= date_tolerance_days]
        if not candidates:
            exceptions.append(ExceptionItem(BANK_ONLY, (row["row_id"],), (), flow, "In the bank statement but not in the books: bank charges, interest, or receipts and payments not yet recorded.", evidence))
            exception_total += flow
            continue
        cheque = _cheque(row)
        best = min(candidates, key=lambda j: (not (cheque and cheque == _cheque(books[j])), gaps[j] if gaps[j] is not None else date_tolerance_days + 1, j))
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
            if len({_norm(name) for name in headers}) != len(headers):
                raise ValueError("CSV headers must be unique")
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
                portal_rows, portal_metadata = gst_returns.parse_gstr2b_workbook(workbook)
                normalized = [_canonical_row(row, index, "source") for index, row in enumerate(portal_rows)]
                return normalized, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "validated", {"row_count": len(normalized), "content_sha256": digest, **portal_metadata}, content
            sheet = workbook.active
            if (sheet.max_row or 0) > limits.MAX_XLSX_ROWS or (sheet.max_column or 0) > limits.MAX_XLSX_COLUMNS or (sheet.max_row or 0) * (sheet.max_column or 0) > limits.MAX_XLSX_CELLS:
                raise ValueError("XLSX worksheet exceeds the maximum row, column, or cell limit")
            values = list(sheet.iter_rows(values_only=True))
        finally:
            workbook.close()
        if not values or not values[0] or any(value in (None, "") for value in values[0]):
            raise ValueError("XLSX must include a non-empty header row")
        headers = [str(value).strip() for value in values[0]]
        if len({_norm(name) for name in headers}) != len(headers):
            raise ValueError("XLSX headers must be unique")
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


def to_xlsx(reconciliation: Any) -> bytes:
    from openpyxl import Workbook

    rows_by_id = {(source.source_role, str(row.get("row_id"))): row for source in reconciliation.sources for row in (source.rows or [])}
    find = lambda role, ids: next((rows_by_id[(role, str(i))] for i in ids if (role, str(i)) in rows_by_id), None)
    tolerance = reconciliation.tolerance_config or {}
    book = Workbook()
    sheet = book.active
    sheet.title = "Summary"
    for label, value in (
        ("Reconciliation", f"RC-{reconciliation.id:02d}"),
        ("Kind", reconciliation.kind),
        ("Status", reconciliation.status),
        ("Amount tolerance", _number(tolerance.get("amount_tolerance"))),
        ("Day window", tolerance.get("date_tolerance_days")),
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

    sheet = book.create_sheet("Exceptions")
    _append(sheet, ("Code", "Reason", "Status", "Party", "Document", "Date", "Books amount", "Source amount", "Explanation", "Resolution"))
    for item in reconciliation.exceptions:
        source_row, book_row = find("statutory", item.source_row_ids), find("book", item.book_row_ids)
        ref_row = book_row or source_row
        if reconciliation.kind == ReconciliationKind.BANK.value:
            # One side only: a books-only item carries its signed books amount in source_amount.
            books_only = item.code == BOOKS_ONLY
            books_amount, source_amount = (_number(item.source_amount), None) if books_only else (None, _number(item.source_amount))
        else:
            # source_amount is the row's amount on its first exception only (0 on the rest, so totals add up): show each row's own amount.
            books_amount = _number(_amount(book_row, reconciliation.kind)) if book_row else None
            source_amount = _number(_amount(source_row, reconciliation.kind)) if source_row else _number(item.source_amount)
        _append(sheet, (
            item.code, item.rule_explanation, item.status,
            _pick(ref_row, _PARTY_KEYS), _pick(ref_row, _DOC_KEYS), _pick(ref_row, _DATE_KEYS),
            books_amount, source_amount,
            item.explanation, item.resolution,
        ))

    sheet = book.create_sheet("Matched")
    _append(sheet, ("Party", "Document", "Date", "Source amount", "Books amount", "Difference"))
    for match in reconciliation.matches:
        ref_row = find("statutory", match.source_row_ids) or find("book", match.book_row_ids)
        _append(sheet, (_pick(ref_row, _PARTY_KEYS), _pick(ref_row, _DOC_KEYS), _pick(ref_row, _DATE_KEYS), _number(match.source_amount), _number(match.book_amount), _number(match.amount_difference)))

    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
