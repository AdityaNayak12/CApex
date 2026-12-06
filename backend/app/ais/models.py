"""Persistence for uploaded AIS files. Each upload is a new version; nothing is overwritten."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from decimal import Decimal

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, LargeBinary, Numeric, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.clock import utcnow
from app.db.base import Base


class AisSource(Base):
    __tablename__ = "ais_sources"
    __table_args__ = (UniqueConstraint("engagement_id", "content_sha256", name="uq_ais_source_engagement_sha"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    fy: Mapped[str] = mapped_column(String(7), nullable=False)
    # When the portal generated the file, as printed on it.
    as_of: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    parser_version: Mapped[str] = mapped_column(String(30), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # shortcut: counterparty PANs sit in plain JSON like ledger tax_details and are masked in API output; encrypt at rest before production use.
    rows: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    # The file exactly as uploaded (still password-protected; the password is never stored).
    raw_evidence: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    uploaded_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())


class AisCategoryMapping(Base):
    """User-confirmed books ledgers for an AIS category; entity-scoped so it carries to the next year."""

    __tablename__ = "ais_category_mappings"
    __table_args__ = (UniqueConstraint("entity_id", "category", name="uq_ais_category_mapping"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    # An empty list is a confirmed "no ledger in the books for this category".
    ledger_account_ids: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)
    rationale: Mapped[str] = mapped_column(String(2000), nullable=False)
    confirmed_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    confirmed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())


class AisPartyLink(Base):
    """A confirmed link from an AIS counterparty (PAN or TAN) to a party ledger; carries to the next year."""

    __tablename__ = "ais_party_links"
    __table_args__ = (UniqueConstraint("entity_id", "counterparty_key", name="uq_ais_party_link"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    # "PAN:<pan>" or "TAN:<tan>"; never sent to the browser (the API uses a hash of it).
    counterparty_key: Mapped[str] = mapped_column(String(20), nullable=False)
    # None is a confirmed "no ledger in the books for this counterparty".
    ledger_account_id: Mapped[Optional[int]] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="CASCADE"), nullable=True)
    method: Mapped[str] = mapped_column(String(20), nullable=False)
    rationale: Mapped[str] = mapped_column(String(2000), nullable=False)
    confirmed_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    confirmed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())


class AisRun(Base):
    """One matching run of an AIS version against the books; immutable once written."""

    __tablename__ = "ais_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("ais_sources.id", ondelete="CASCADE"), nullable=False, index=True)
    rule_version: Mapped[str] = mapped_column(String(20), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # Same AIS, mappings, links, books and config give the same input fingerprint, and the run is reused.
    input_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    result_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    matches: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    created_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())

    exceptions: Mapped[list["AisException"]] = relationship("AisException", back_populates="run", cascade="all, delete-orphan", order_by="AisException.id")


class AisException(Base):
    __tablename__ = "ais_exceptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("ais_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    owner: Mapped[str] = mapped_column(String(20), nullable=False)
    rule_id: Mapped[str] = mapped_column(String(20), nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    # Text id of the match group (ledger id, "none:<hash>", "src:<hash>" or "*"); never a PAN.
    group_key: Mapped[str] = mapped_column(String(80), nullable=False)
    party: Mapped[str] = mapped_column(String(255), nullable=False)
    party_account_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False, default=Decimal("0"))
    ais_total: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False, default=Decimal("0"))
    books_total: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False, default=Decimal("0"))
    explanation: Mapped[str] = mapped_column(String(2000), nullable=False)
    lineage: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    state: Mapped[str] = mapped_column(String(20), nullable=False, default="open", server_default="open")
    rationale: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    updated_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    run: Mapped[AisRun] = relationship("AisRun", back_populates="exceptions")
