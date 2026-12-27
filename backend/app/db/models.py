import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Optional
from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, JSON, LargeBinary, Numeric, String, Text, UniqueConstraint, event, false, func, true
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base
from app.clock import utcnow

if TYPE_CHECKING:
    from app.audit.planning import Engagement  # defined there; resolved by name at runtime

VALID_ROLES = frozenset({"admin", "partner", "manager", "preparer", "client"})


class Organization(Base):
    """
    Represents a CA firm / accounting organization.
    """
    __tablename__ = "organizations"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # The firm's official address: document requests to clients open as Gmail drafts in this account.
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), default=utcnow
    )

    # Relationships
    users: Mapped[list["User"]] = relationship("User", back_populates="organization", cascade="all, delete-orphan")
    entities: Mapped[list["Entity"]] = relationship("Entity", back_populates="organization", cascade="all, delete-orphan")


class User(Base):
    """
    Represents an auditor / user belonging to an Organization.
    """
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "role IN ('admin', 'partner', 'manager', 'preparer', 'client')",
            name="ck_users_role",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    hashed_password: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    google_sub: Mapped[Optional[str]] = mapped_column(String(255), unique=True, nullable=True, index=True)
    email_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="preparer", server_default="preparer")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    # Stamped into every access token; bumping it signs the user out everywhere.
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # Notifications at or before this time are read; null means none have been.
    notifications_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), default=utcnow
    )

    # Relationships
    organization: Mapped["Organization"] = relationship("Organization", back_populates="users")

    @validates("role")
    def validate_role(self, key: str, value: str) -> str:
        if value not in VALID_ROLES:
            raise ValueError(f"Invalid user role: {value}")
        return value

    @validates("email")
    def normalize_email(self, key: str, value: str) -> str:
        # One account per address regardless of case; lookups lowercase too.
        return value.strip().lower()


class UserInvite(Base):
    """One-time link: an invite to join an organization, a password reset, or a sign-up email verification.

    Only the sha256 of the token is stored; the plaintext is shown once to the admin.
    """
    __tablename__ = "user_invites"
    __table_args__ = (
        CheckConstraint("kind IN ('invite', 'password_reset', 'email_verification')", name="ck_user_invites_kind"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    role: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    created_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), default=utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    @validates("email")
    def normalize_email(self, key: str, value: str) -> str:
        return value.strip().lower()


class Entity(Base):
    """
    Represents a client business entity belonging to an Organization.
    """
    __tablename__ = "entities"
    __table_args__ = (
        UniqueConstraint("organization_id", "tally_company_guid", name="uq_entity_org_tally_company_guid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    materiality_threshold: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    gstin: Mapped[Optional[str]] = mapped_column(String(15), nullable=True)
    # Checked against the PAN on statutory statements (AIS); defaults to the PAN inside the GSTIN.
    pan: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    sector: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    rule_pack: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    # company | partnership | proprietorship | llp | trust | aop; picks the financial statement format pack.
    constitution: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    forensic_settings: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    tally_company_guid: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    tally_company_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # Set on a branch (head office included): the group entity whose books are read together with it.
    parent_entity_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("entities.id", name="fk_entities_parent_entity_id_entities", ondelete="SET NULL"), nullable=True, index=True
    )
    tan: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    # Who document requests go to, by email or WhatsApp; the client need not have a CAPEX account.
    contact_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    contact_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    contact_phone: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    # The last connector sync refused because ledgers did not roll forward: when, which year, which ledgers.
    tally_rollforward_rejection: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    # An approver's leave for the next connector sync to import despite that; used up by the import.
    tally_rollforward_override: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

    # Relationships
    organization: Mapped["Organization"] = relationship("Organization", back_populates="entities")
    accounts: Mapped[list["LedgerAccount"]] = relationship(
        "LedgerAccount", back_populates="entity", cascade="all, delete-orphan"
    )
    transactions: Mapped[list["Transaction"]] = relationship(
        "Transaction", back_populates="entity", cascade="all, delete-orphan"
    )
    snapshots: Mapped[list["TrialBalanceSnapshot"]] = relationship(
        "TrialBalanceSnapshot", back_populates="entity", cascade="all, delete-orphan"
    )
    journal_entries: Mapped[list["JournalEntry"]] = relationship(
        "JournalEntry", back_populates="entity", cascade="all, delete-orphan"
    )
    balance_checkpoints: Mapped[list["BalanceCheckpoint"]] = relationship(
        "BalanceCheckpoint", back_populates="entity", cascade="all, delete-orphan"
    )
    exceptions: Mapped[list["AuditException"]] = relationship(
        "AuditException", back_populates="entity", cascade="all, delete-orphan"
    )
    account_mappings: Mapped[list["AccountMapping"]] = relationship(
        "AccountMapping", back_populates="entity", cascade="all, delete-orphan"
    )

class ConnectorToken(Base):
    """
    Long-lived bearer credential for the Tally desktop connector. Only the
    sha256 hash is stored; the plaintext is shown once at mint time.
    """
    __tablename__ = "connector_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_by_user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    token_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    scopes: Mapped[str] = mapped_column(String(100), nullable=False, default="ingest", server_default="ingest")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), default=utcnow
    )
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    created_by: Mapped[Optional["User"]] = relationship("User", foreign_keys=[created_by_user_id])


class ConnectorUploadPart(Base):
    """
    One gzip part of a Tally export too large for a single connector upload.
    Parts wait here until the whole set has arrived, then ingest as one batch.
    """
    __tablename__ = "connector_upload_parts"
    __table_args__ = (
        UniqueConstraint("entity_id", "upload_id", "part_index", name="uq_connector_upload_part"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    upload_id: Mapped[str] = mapped_column(String(64), nullable=False)
    part_index: Mapped[int] = mapped_column(Integer, nullable=False)
    part_count: Mapped[int] = mapped_column(Integer, nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    xml_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    gz_bytes: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now(), default=utcnow)


class ConnectorSync(Base):
    """
    The latest connector sync of an entity, as the connector reports it: the import page shows its progress and error.
    Once the last part is in, `job_id` names the import and the job's own state counts instead.
    """
    __tablename__ = "connector_syncs"
    __table_args__ = (
        CheckConstraint("status IN ('running', 'succeeded', 'failed')", name="ck_connector_syncs_status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running", server_default="running")
    percent: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    message: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    job_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now(), default=utcnow)


class FinancialPeriod(Base):
    """
    Represents a financial period for an entity and its data source.
    """
    __tablename__ = "financial_periods"
    __table_args__ = (
        UniqueConstraint("entity_id", "period_start", "period_end", name="uq_financial_period_entity_dates"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    source: Mapped[str] = mapped_column(String(50), nullable=False) # e.g. "tally_xml", "xlsx_trial_balance", "sap_gl_dump"

    # Relationships
    entity: Mapped["Entity"] = relationship("Entity")
    import_batches: Mapped[list["ImportBatch"]] = relationship(
        "ImportBatch", back_populates="financial_period", cascade="all, delete-orphan"
    )


class ImportBatch(Base):
    """Immutable record of one source-file ingestion attempt."""
    __tablename__ = "import_batches"
    __table_args__ = (
        UniqueConstraint(
            "entity_id",
            "content_sha256",
            name="uq_import_batch_entity_content_sha256",
        ),
        # Hot path: active batches of an entity, ordered by id.
        Index("ix_import_batches_entity_status_id", "entity_id", "status", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    financial_period_id: Mapped[int] = mapped_column(ForeignKey("financial_periods.id", ondelete="CASCADE"), nullable=False, index=True)
    uploaded_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    source: Mapped[str] = mapped_column(String(50), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    parser_version: Mapped[str] = mapped_column(String(50), nullable=False, default="1")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="ACTIVE")
    kind: Mapped[str] = mapped_column(String(30), nullable=False, default="journal", server_default="journal")
    # Deferred: the whole uploaded file; batch lookups must not load it.
    raw_source_bytes: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True, deferred=True)
    coverage_start: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    coverage_end: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    source_family: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    source_metadata: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    validation_report: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    entity: Mapped["Entity"] = relationship("Entity")
    financial_period: Mapped["FinancialPeriod"] = relationship("FinancialPeriod", back_populates="import_batches")
    snapshots: Mapped[list["TrialBalanceSnapshot"]] = relationship("TrialBalanceSnapshot", back_populates="import_batch")
    transactions: Mapped[list["Transaction"]] = relationship("Transaction", back_populates="import_batch")
    scrutiny_runs: Mapped[list["ScrutinyRun"]] = relationship("ScrutinyRun", back_populates="import_batch")
    journal_entries: Mapped[list["JournalEntry"]] = relationship(
        "JournalEntry", back_populates="import_batch", cascade="all, delete-orphan"
    )
    balance_checkpoints: Mapped[list["BalanceCheckpoint"]] = relationship(
        "BalanceCheckpoint", back_populates="import_batch", cascade="all, delete-orphan"
    )


class DatasetSummary(Base):
    """The resolved dataset of one entity and year without its per-ledger balances (see dataset_summary)."""
    __tablename__ = "dataset_summaries"
    __table_args__ = (UniqueConstraint("entity_id", "financial_year", name="uq_dataset_summary_entity_year"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False)
    financial_year: Mapped[int] = mapped_column(Integer, nullable=False)
    stamp: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[dict] = mapped_column(JSON, nullable=False)


class LedgerAccount(Base):
    """
    Represents an individual ledger account belonging to an entity.
    """
    __tablename__ = "ledger_accounts"
    __table_args__ = (
        UniqueConstraint("entity_id", "name", name="uq_ledger_account_entity_name"),
        UniqueConstraint("entity_id", "external_code", name="uq_ledger_account_entity_external_code"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False)
    external_code: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    group_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # Tally group chain, leaf first, without "Primary": [{"name": ..., "reserved_name": ...}]
    group_path: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    # Canonical statutory details (PAN, TDS deductee type, nature of payment); see app/tds.
    # shortcut: PAN is stored in plain JSON and only masked in API output; encrypt at rest before production use.
    tax_details: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    normal_balance: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)  # 'debit' or 'credit'

    # Relationships
    entity: Mapped["Entity"] = relationship("Entity", back_populates="accounts")
    debit_transactions: Mapped[list["Transaction"]] = relationship(
        "Transaction", foreign_keys="[Transaction.debit_account_id]", back_populates="debit_account"
    )
    credit_transactions: Mapped[list["Transaction"]] = relationship(
        "Transaction", foreign_keys="[Transaction.credit_account_id]", back_populates="credit_account"
    )
    snapshots: Mapped[list["TrialBalanceSnapshot"]] = relationship(
        "TrialBalanceSnapshot", back_populates="ledger_account", cascade="all, delete-orphan"
    )
    exceptions: Mapped[list["AuditException"]] = relationship(
        "AuditException", back_populates="ledger_account"
    )
    journal_lines: Mapped[list["JournalLine"]] = relationship(
        "JournalLine", back_populates="ledger_account"
    )
    balance_checkpoints: Mapped[list["BalanceCheckpoint"]] = relationship(
        "BalanceCheckpoint", back_populates="ledger_account", cascade="all, delete-orphan"
    )
    account_mappings: Mapped[list["AccountMapping"]] = relationship(
        "AccountMapping", back_populates="ledger_account", cascade="all, delete-orphan"
    )


class AccountMapping(Base):
    """Reviewer-owned Schedule III classification for an existing ledger account."""

    __tablename__ = "account_mappings"
    __table_args__ = (
        UniqueConstraint(
            "entity_id", "ledger_account_id", "engagement_id", "financial_year",
            name="uq_account_mapping_scope",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    ledger_account_id: Mapped[int] = mapped_column(
        ForeignKey("ledger_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Engagements are phase-owned records; keeping the identity as a scalar
    # avoids importing the planning module into the canonical model registry.
    engagement_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    financial_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    statement_section: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    schedule: Mapped[str] = mapped_column(String(100), nullable=False, default="Schedule III", server_default="Schedule III")
    line_item: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # Format-pack line code (app/financials/packs); line_item then holds its label.
    line_code: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    review_state: Mapped[str] = mapped_column(String(30), nullable=False, default="PENDING", server_default="PENDING")
    mapping_source: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    confidence: Mapped[Optional[Decimal]] = mapped_column(Numeric(8, 4), nullable=True)
    reviewer_notes: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    reviewed_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    source_reference: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow,
        onupdate=utcnow, server_default=func.now()
    )

    entity: Mapped["Entity"] = relationship("Entity", back_populates="account_mappings")
    ledger_account: Mapped["LedgerAccount"] = relationship("LedgerAccount", back_populates="account_mappings")
    reviewer: Mapped[Optional["User"]] = relationship("User", foreign_keys=[reviewed_by_user_id])


class JournalEntry(Base):
    """One source document in the canonical journal representation."""
    __tablename__ = "journal_entries"
    __table_args__ = (
        UniqueConstraint("import_batch_id", "source_document_id", name="uq_journal_entry_batch_document"),
        Index("ix_journal_entries_entity_posting", "entity_id", "posting_date"),  # analytics reads one entity's entries by period
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    import_batch_id: Mapped[int] = mapped_column(
        ForeignKey("import_batches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    source_document_id: Mapped[str] = mapped_column(String(255), nullable=False)
    posting_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    document_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    document_type: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    narration: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)

    import_batch: Mapped["ImportBatch"] = relationship("ImportBatch", back_populates="journal_entries")
    entity: Mapped["Entity"] = relationship("Entity", back_populates="journal_entries")
    lines: Mapped[list["JournalLine"]] = relationship(
        "JournalLine", back_populates="journal_entry", cascade="all, delete-orphan"
    )


class JournalLine(Base):
    """One source row in a canonical journal entry."""
    __tablename__ = "journal_lines"
    __table_args__ = (
        UniqueConstraint("journal_entry_id", "source_row_number", name="uq_journal_line_entry_row"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    journal_entry_id: Mapped[int] = mapped_column(
        ForeignKey("journal_entries.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ledger_account_id: Mapped[int] = mapped_column(
        ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    source_row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False)
    side: Mapped[str] = mapped_column(String(10), nullable=False)
    posting_key: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    quantity: Mapped[Optional[Decimal]] = mapped_column(Numeric(20, 4), nullable=True)
    currency: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    reference: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    clearing_document: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    profit_center: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    cost_center: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    text: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    supplier: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    wbs: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    purchasing_document: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    customer: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    dimensions: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    source_metadata: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    journal_entry: Mapped["JournalEntry"] = relationship("JournalEntry", back_populates="lines")
    ledger_account: Mapped["LedgerAccount"] = relationship("LedgerAccount", back_populates="journal_lines")


class BalanceCheckpoint(Base):
    """One signed account balance at a source-provided balance date."""
    __tablename__ = "balance_checkpoints"
    __table_args__ = (
        UniqueConstraint(
            "import_batch_id", "ledger_account_id", "balance_date", name="uq_balance_checkpoint_batch_account_date"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    import_batch_id: Mapped[int] = mapped_column(
        ForeignKey("import_batches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    ledger_account_id: Mapped[int] = mapped_column(
        ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    balance_date: Mapped[date] = mapped_column(Date, nullable=False)
    balance: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False)
    currency: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    source_metadata: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    import_batch: Mapped["ImportBatch"] = relationship("ImportBatch", back_populates="balance_checkpoints")
    entity: Mapped["Entity"] = relationship("Entity", back_populates="balance_checkpoints")
    ledger_account: Mapped["LedgerAccount"] = relationship(
        "LedgerAccount", back_populates="balance_checkpoints"
    )


class Transaction(Base):
    """
    Represents a double-entry transaction record.
    """
    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(primary_key=True)
    import_batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("import_batches.id", ondelete="CASCADE"), nullable=True, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    debit_account_id: Mapped[int] = mapped_column(
        ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False
    )
    credit_account_id: Mapped[int] = mapped_column(
        ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    narration: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    voucher_type: Mapped[str] = mapped_column(String(100), nullable=False)
    source_voucher_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    # Relationships
    entity: Mapped["Entity"] = relationship("Entity", back_populates="transactions")
    debit_account: Mapped["LedgerAccount"] = relationship(
        "LedgerAccount", foreign_keys=[debit_account_id], back_populates="debit_transactions"
    )
    credit_account: Mapped["LedgerAccount"] = relationship(
        "LedgerAccount", foreign_keys=[credit_account_id], back_populates="credit_transactions"
    )
    import_batch: Mapped[Optional["ImportBatch"]] = relationship("ImportBatch", back_populates="transactions")


class TrialBalanceSnapshot(Base):
    """
    Materialized effective-period trial balance for a ready accounting dataset.

    GL snapshots are derived from canonical journal lines plus the signed
    BalanceCheckpoint baseline; the checkpoint remains the source audit trail.
    """
    __tablename__ = "trial_balance_snapshots"
    __table_args__ = (UniqueConstraint("import_batch_id", "ledger_account_id", name="uq_snapshot_batch_account"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    import_batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("import_batches.id", ondelete="CASCADE"), nullable=True, index=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False)
    ledger_account_id: Mapped[int] = mapped_column(
        ForeignKey("ledger_accounts.id", ondelete="CASCADE"), nullable=False
    )
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    opening_balance: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    total_debits: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    total_credits: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    closing_balance: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False)

    # Relationships
    entity: Mapped["Entity"] = relationship("Entity", back_populates="snapshots")
    ledger_account: Mapped["LedgerAccount"] = relationship("LedgerAccount", back_populates="snapshots")
    import_batch: Mapped[Optional["ImportBatch"]] = relationship("ImportBatch", back_populates="snapshots")


class ScrutinyRun(Base):
    """An immutable execution record for a versioned rule set over one import batch."""
    __tablename__ = "scrutiny_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    financial_period_id: Mapped[int] = mapped_column(ForeignKey("financial_periods.id", ondelete="CASCADE"), nullable=False)
    import_batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("import_batches.id", ondelete="SET NULL"), nullable=True)
    triggered_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    rule_set_version: Mapped[str] = mapped_column(String(50), nullable=False, default="1")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="COMPLETED")
    summary: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    dataset_fingerprint: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    source_batch_ids: Mapped[Optional[list[int]]] = mapped_column(JSON, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    import_batch: Mapped[Optional["ImportBatch"]] = relationship("ImportBatch", back_populates="scrutiny_runs")
    findings: Mapped[list["AuditException"]] = relationship("AuditException", back_populates="scrutiny_run")


class AuditException(Base):
    """
    Represents a scrutiny exception found during audit rules execution.
    """
    __tablename__ = "exceptions"
    # Findings and exceptions lists filter on entity + period, then on run or engagement.
    __table_args__ = (
        Index("ix_exceptions_entity_period_run", "entity_id", "period_start", "period_end", "scrutiny_run_id"),
        Index("ix_exceptions_engagement_status", "engagement_id", "status"),
        Index("ix_exceptions_engagement_fingerprint", "engagement_id", "fingerprint"),  # analytics dedupes findings by fingerprint
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    scrutiny_run_id: Mapped[Optional[int]] = mapped_column(ForeignKey("scrutiny_runs.id", ondelete="CASCADE"), nullable=True, index=True)
    engagement_id: Mapped[Optional[int]] = mapped_column(ForeignKey("engagements.id", ondelete="SET NULL"), nullable=True, index=True)
    fingerprint: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    rule_version: Mapped[str] = mapped_column(String(50), nullable=False, default="1")
    entity_id: Mapped[int] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    rule_name: Mapped[str] = mapped_column(String(100), nullable=False)
    rule_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, index=True)
    ledger_account_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("ledger_accounts.id", ondelete="CASCADE"), nullable=True
    )
    severity: Mapped[str] = mapped_column(String(50), nullable=False)  # 'error', 'warning', etc.
    message: Mapped[str] = mapped_column(String(1000), nullable=False)
    status: Mapped[str] = mapped_column(String(50), nullable=False, server_default="PENDING", default="PENDING")
    auditor_notes: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    explanation: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    suggested_action: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    professional_reference: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    assignee_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    journal_entry_id: Mapped[Optional[int]] = mapped_column(ForeignKey("journal_entries.id", ondelete="SET NULL"), nullable=True, index=True)
    account_refs: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    journal_refs: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    source_reference: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    evidence_reference: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    materiality_behavior: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    apply_materiality: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    resolution_metadata: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), default=utcnow
    )

    # Relationships
    entity: Mapped["Entity"] = relationship("Entity", back_populates="exceptions")
    ledger_account: Mapped[Optional["LedgerAccount"]] = relationship("LedgerAccount", back_populates="exceptions")
    scrutiny_run: Mapped[Optional["ScrutinyRun"]] = relationship("ScrutinyRun", back_populates="findings")
    engagement: Mapped[Optional["Engagement"]] = relationship("Engagement")
    assignee: Mapped[Optional["User"]] = relationship("User", foreign_keys=[assignee_id])
    journal_entry: Mapped[Optional["JournalEntry"]] = relationship("JournalEntry", foreign_keys=[journal_entry_id])
    review_actions: Mapped[list["ReviewAction"]] = relationship("ReviewAction", back_populates="exception", cascade="all, delete-orphan")


class ReviewAction(Base):
    """Append-only reviewer decision history for a scrutiny finding."""
    __tablename__ = "review_actions"

    id: Mapped[int] = mapped_column(primary_key=True)
    exception_id: Mapped[int] = mapped_column(ForeignKey("exceptions.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    auditor_notes: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    exception: Mapped["AuditException"] = relationship("AuditException", back_populates="review_actions")


class AuditActivity(Base):
    """Immutable audit/security activity entry."""

    __tablename__ = "audit_activities"

    id: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entity_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("entities.id", ondelete="SET NULL"), nullable=True, index=True
    )
    engagement_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("engagements.id", ondelete="SET NULL"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    object_type: Mapped[str] = mapped_column(String(100), nullable=False)
    object_id: Mapped[int] = mapped_column(Integer, nullable=False)
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


@event.listens_for(AuditActivity, "before_update")
def _prevent_audit_activity_update(mapper, connection, target) -> None:
    raise ValueError("AuditActivity rows are immutable")


@event.listens_for(AuditActivity, "before_delete")
def _prevent_audit_activity_delete(mapper, connection, target) -> None:
    raise ValueError("AuditActivity rows are immutable")
