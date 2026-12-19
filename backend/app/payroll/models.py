"""Persistence for payroll statutory runs (PF and ESI): uploaded sources, ledger mappings, runs and exceptions."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, LargeBinary, Numeric, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.clock import utcnow
from app.db.base import Base


class PayrollSource(Base):
    __tablename__ = "payroll_sources"
    __table_args__ = (UniqueConstraint("engagement_id", "scheme", "kind", "wage_month", "content_sha256", name="uq_payroll_source_engagement_sha"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    scheme: Mapped[str] = mapped_column(String(10), nullable=False)  # pf | esi | payroll (the shared register)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # register | return | challan
    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    wage_month: Mapped[str] = mapped_column(String(7), nullable=False, default="", server_default="")  # a return's month; "" for registers and challans
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)  # a return's wage month
    raw_evidence: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    uploaded_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())


class PayrollLedgerMapping(Base):
    """User-confirmed role of a ledger for the books tie-out; entity-scoped so it carries to the next year."""

    __tablename__ = "payroll_ledger_mappings"
    __table_args__ = (UniqueConstraint("entity_id", "ledger_account_id", name="uq_payroll_ledger_mapping_ledger"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    ledger_account_id: Mapped[int] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)  # pf_payable | esi_payable | none
    rationale: Mapped[str] = mapped_column(String(2000), nullable=False)
    confirmed_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    confirmed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())


class PayrollRun(Base):
    __tablename__ = "payroll_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    scheme: Mapped[str] = mapped_column(String(10), nullable=False)
    pack_id: Mapped[str] = mapped_column(String(60), nullable=False)
    pack_version: Mapped[str] = mapped_column(String(40), nullable=False)
    pack_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    pack_signed_off: Mapped[bool] = mapped_column(nullable=False, default=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    input_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    result_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    liabilities: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    disallowances: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    created_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())

    exceptions: Mapped[list["PayrollException"]] = relationship("PayrollException", back_populates="run", cascade="all, delete-orphan", order_by="PayrollException.id")


class PayrollException(Base):
    __tablename__ = "payroll_exceptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("payroll_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    owner: Mapped[str] = mapped_column(String(20), nullable=False)
    employee_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    employee_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    uan: Mapped[Optional[str]] = mapped_column(String(12), nullable=True)
    period: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False, default=Decimal("0"))
    interest: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False, default=Decimal("0"))
    damages: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False, default=Decimal("0"))
    explanation: Mapped[str] = mapped_column(String(2000), nullable=False)
    lineage: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    state: Mapped[str] = mapped_column(String(20), nullable=False, default="open", server_default="open")
    rationale: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    updated_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    run: Mapped[PayrollRun] = relationship("PayrollRun", back_populates="exceptions")
