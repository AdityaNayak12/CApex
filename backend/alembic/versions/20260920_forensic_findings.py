"""Extend exceptions into deterministic forensic findings."""

from alembic import op
import sqlalchemy as sa


revision = "20260920_forensic_findings"
down_revision = "20260919_evidence_room"
branch_labels = None
depends_on = None


def _add_columns(table: str, columns: list[sa.Column], existing: set[str]) -> None:
    missing = [column for column in columns if column.name not in existing]
    if not missing:
        return
    with op.batch_alter_table(table) as batch:
        for column in missing:
            batch.add_column(column)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("entities"):
        from app.db.base import Base
        from app.db import models  # noqa: F401
        from app.audit import planning  # noqa: F401
        from app.audit import evidence  # noqa: F401
        Base.metadata.create_all(bind=bind)
        return

    entity_columns = {column["name"] for column in inspector.get_columns("entities")}
    _add_columns("entities", [sa.Column("forensic_settings", sa.JSON(), nullable=False, server_default="{}")], entity_columns)

    if not inspector.has_table("exceptions"):
        op.create_table(
            "exceptions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("scrutiny_run_id", sa.Integer(), sa.ForeignKey("scrutiny_runs.id", ondelete="CASCADE"), nullable=True),
            sa.Column("fingerprint", sa.String(64), nullable=True),
            sa.Column("rule_version", sa.String(50), nullable=False, server_default="1"),
            sa.Column("entity_id", sa.Integer(), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False),
            sa.Column("period_start", sa.Date(), nullable=False),
            sa.Column("period_end", sa.Date(), nullable=False),
            sa.Column("rule_name", sa.String(100), nullable=False),
            sa.Column("ledger_account_id", sa.Integer(), sa.ForeignKey("ledger_accounts.id", ondelete="CASCADE"), nullable=True),
            sa.Column("severity", sa.String(50), nullable=False),
            sa.Column("message", sa.String(1000), nullable=False),
            sa.Column("status", sa.String(50), nullable=False, server_default="PENDING"),
            sa.Column("auditor_notes", sa.String(2000), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_exceptions_fingerprint", "exceptions", ["fingerprint"])
        inspector = sa.inspect(bind)

    exception_columns = {column["name"] for column in inspector.get_columns("exceptions")}
    _add_columns(
        "exceptions",
        [
            sa.Column("rule_id", sa.String(100), nullable=True),
            sa.Column("explanation", sa.Text(), nullable=True),
            sa.Column("suggested_action", sa.Text(), nullable=True),
            sa.Column("professional_reference", sa.String(255), nullable=True),
            sa.Column("assignee_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL", name="fk_exceptions_assignee"), nullable=True),
            sa.Column("journal_entry_id", sa.Integer(), sa.ForeignKey("journal_entries.id", ondelete="SET NULL", name="fk_exceptions_journal_entry"), nullable=True),
            sa.Column("account_refs", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("journal_refs", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("source_reference", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("evidence_reference", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("materiality_behavior", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("apply_materiality", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("resolution_metadata", sa.JSON(), nullable=False, server_default="{}"),
        ],
        exception_columns,
    )
    if "assignee_id" not in {index["column_names"][0] for index in inspector.get_indexes("exceptions") if len(index["column_names"]) == 1}:
        op.create_index("ix_exceptions_assignee_id", "exceptions", ["assignee_id"])
    if "journal_entry_id" not in {index["column_names"][0] for index in inspector.get_indexes("exceptions") if len(index["column_names"]) == 1}:
        op.create_index("ix_exceptions_journal_entry_id", "exceptions", ["journal_entry_id"])
    if "rule_id" not in {index["column_names"][0] for index in inspector.get_indexes("exceptions") if len(index["column_names"]) == 1}:
        op.create_index("ix_exceptions_rule_id", "exceptions", ["rule_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("exceptions"):
        existing = {column["name"] for column in inspector.get_columns("exceptions")}
        with op.batch_alter_table("exceptions") as batch:
            for name in ("resolution_metadata", "apply_materiality", "materiality_behavior", "evidence_reference", "source_reference", "journal_refs", "account_refs", "journal_entry_id", "assignee_id", "professional_reference", "suggested_action", "explanation", "rule_id"):
                if name in existing:
                    batch.drop_column(name)
    if inspector.has_table("entities") and "forensic_settings" in {column["name"] for column in inspector.get_columns("entities")}:
        with op.batch_alter_table("entities") as batch:
            batch.drop_column("forensic_settings")
