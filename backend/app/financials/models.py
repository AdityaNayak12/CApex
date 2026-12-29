"""Persistence for audit adjustments, disclosure inputs and released financial statement drafts."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Optional

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.clock import utcnow

# proposed: applied only on request; agreed: always applied; reclassification: presentation only, always applied;
# passed: never applied, listed as an unadjusted misstatement.
ADJUSTMENT_KINDS = ("proposed", "agreed", "reclassification", "passed")


class Adjustment(Base):
    __tablename__ = "fs_adjustments"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    narration: Mapped[str] = mapped_column(String(1000), nullable=False)
    # [{"ledger_account_id": int | None, "line_code": str | None, "debit": "0.00", "credit": "0.00"}]
    lines: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    finding_id: Mapped[Optional[int]] = mapped_column(ForeignKey("exceptions.id", ondelete="SET NULL"), nullable=True)
    created_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())


class FinancialStatementDraft(Base):
    """A released draft: immutable, with every input pinned by hash."""

    __tablename__ = "fs_drafts"
    __table_args__ = (UniqueConstraint("engagement_id", "version", name="uq_fs_draft_engagement_version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    pack_id: Mapped[str] = mapped_column(String(60), nullable=False)
    pack_version: Mapped[str] = mapped_column(String(40), nullable=False)
    pack_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    input_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    result_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    statements: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    released_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())


# draft: saved, not yet confirmed for this year; confirmed: reviewed for this year;
# not_applicable: reviewed and left out, with a reason.
DISCLOSURE_STATUSES = ("draft", "confirmed", "not_applicable")


class Disclosure(Base):
    """One filled disclosure form (pack `forms`) for an engagement."""

    __tablename__ = "fs_disclosures"
    __table_args__ = (UniqueConstraint("engagement_id", "form_code", name="uq_fs_disclosure_engagement_form"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    form_code: Mapped[str] = mapped_column(String(60), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    payload: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    reason: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    updated_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    confirmed_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())


class ReclassOverride(Base):
    """A reviewer switched one engine reclassification off for one ledger, with a reason."""

    __tablename__ = "fs_reclass_overrides"
    __table_args__ = (UniqueConstraint("engagement_id", "rule", "ledger_account_id", name="uq_fs_reclass_override"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    rule: Mapped[str] = mapped_column(String(60), nullable=False)
    ledger_account_id: Mapped[int] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="CASCADE"), nullable=False)
    reason: Mapped[str] = mapped_column(String(2000), nullable=False)
    created_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())


# Who adopted a released draft: the company's board, the partners, or the proprietor.
APPROVAL_MEETINGS = ("board_meeting", "partners_meeting", "proprietor")


class DraftApproval(Base):
    """Management's approval of one released draft; until it exists the draft carries the draft banner."""

    __tablename__ = "fs_draft_approvals"
    __table_args__ = (UniqueConstraint("draft_id", name="uq_fs_draft_approval_draft"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    engagement_id: Mapped[int] = mapped_column(ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    draft_id: Mapped[int] = mapped_column(ForeignKey("fs_drafts.id", ondelete="CASCADE"), nullable=False)
    meeting: Mapped[str] = mapped_column(String(20), nullable=False)
    approved_on: Mapped[date] = mapped_column(Date, nullable=False)
    approvers: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    note: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    recorded_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, server_default=func.now())


class HeadSuggestion(Base):
    """The small model's answer for a ledger no rule covers (head_model.py)."""

    __tablename__ = "fs_head_suggestions"

    ledger_account_id: Mapped[int] = mapped_column(ForeignKey("ledger_accounts.id", ondelete="CASCADE"), primary_key=True)
    asked: Mapped[str] = mapped_column(String(64), nullable=False)  # digest of the format, name and groups: a ledger that moves is asked again
    line_code: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)  # null: the model was not sure
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())
