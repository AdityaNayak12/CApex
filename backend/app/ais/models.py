"""Persistence for uploaded AIS files. Each upload is a new version; nothing is overwritten."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, LargeBinary, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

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
