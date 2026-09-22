"""Add engagement-scoped statutory reconciliation records."""

from alembic import op
import sqlalchemy as sa


revision = "20260922_reconciliations"
down_revision = "20260921_account_mapping"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("reconciliations"):
        op.create_table(
            "reconciliations",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
            sa.Column("entity_id", sa.Integer(), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False),
            sa.Column("kind", sa.String(40), nullable=False),
            sa.Column("status", sa.String(20), nullable=False, server_default="not_started"),
            sa.Column("amount_basis", sa.String(80), nullable=False, server_default="source_row_amount"),
            sa.Column("source_total", sa.Numeric(20, 2), nullable=False, server_default="0"),
            sa.Column("matched_total", sa.Numeric(20, 2), nullable=False, server_default="0"),
            sa.Column("exception_total", sa.Numeric(20, 2), nullable=False, server_default="0"),
            sa.Column("tolerance_config", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("input_fingerprint", sa.String(64), nullable=True),
            sa.Column("idempotency_key", sa.String(255), nullable=True),
            sa.Column("reviewed_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("reviewed_at", sa.DateTime(), nullable=True),
            sa.Column("approved_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("approved_at", sa.DateTime(), nullable=True),
            sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("engagement_id", "kind", "idempotency_key", name="uq_reconciliation_idempotency"),
        )
        for name, columns in (
            ("ix_reconciliations_organization_id", ["organization_id"]),
            ("ix_reconciliations_engagement_id", ["engagement_id"]),
            ("ix_reconciliations_entity_id", ["entity_id"]),
            ("ix_reconciliations_kind", ["kind"]),
            ("ix_reconciliations_status", ["status"]),
            ("ix_reconciliations_input_fingerprint", ["input_fingerprint"]),
        ):
            op.create_index(name, "reconciliations", columns)

    if not inspector.has_table("reconciliation_sources"):
        op.create_table(
            "reconciliation_sources",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("reconciliation_id", sa.Integer(), sa.ForeignKey("reconciliations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("source_role", sa.String(30), nullable=False, server_default="statutory"),
            sa.Column("original_filename", sa.String(512), nullable=False),
            sa.Column("media_type", sa.String(120), nullable=False),
            sa.Column("content_sha256", sa.String(64), nullable=False),
            sa.Column("validation_status", sa.String(30), nullable=False, server_default="validated"),
            sa.Column("row_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("rows", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("evidence_reference", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("raw_evidence", sa.LargeBinary(), nullable=True),
            sa.Column("imported_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("reconciliation_id", "content_sha256", name="uq_reconciliation_source_hash"),
        )
        op.create_index("ix_reconciliation_sources_reconciliation_id", "reconciliation_sources", ["reconciliation_id"])
        op.create_index("ix_reconciliation_sources_content_sha256", "reconciliation_sources", ["content_sha256"])

    if not inspector.has_table("reconciliation_matches"):
        op.create_table(
            "reconciliation_matches",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("reconciliation_id", sa.Integer(), sa.ForeignKey("reconciliations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("source_row_ids", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("book_row_ids", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("journal_line_id", sa.Integer(), sa.ForeignKey("journal_lines.id", ondelete="SET NULL"), nullable=True),
            sa.Column("source_amount", sa.Numeric(20, 2), nullable=False, server_default="0"),
            sa.Column("book_amount", sa.Numeric(20, 2), nullable=False, server_default="0"),
            sa.Column("amount_difference", sa.Numeric(20, 2), nullable=False, server_default="0"),
            sa.Column("comparison", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_reconciliation_matches_reconciliation_id", "reconciliation_matches", ["reconciliation_id"])
        op.create_index("ix_reconciliation_matches_journal_line_id", "reconciliation_matches", ["journal_line_id"])

    if not inspector.has_table("reconciliation_exceptions"):
        op.create_table(
            "reconciliation_exceptions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("reconciliation_id", sa.Integer(), sa.ForeignKey("reconciliations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("code", sa.String(50), nullable=False),
            sa.Column("severity", sa.String(20), nullable=False, server_default="warning"),
            sa.Column("source_row_ids", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("book_row_ids", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("journal_line_id", sa.Integer(), sa.ForeignKey("journal_lines.id", ondelete="SET NULL"), nullable=True),
            sa.Column("evidence_reference", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("source_amount", sa.Numeric(20, 2), nullable=False, server_default="0"),
            sa.Column("rule_explanation", sa.Text(), nullable=False),
            sa.Column("explanation", sa.Text(), nullable=True),
            sa.Column("resolution", sa.Text(), nullable=True),
            sa.Column("reviewer_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("reviewed_at", sa.DateTime(), nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="open"),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_reconciliation_exceptions_reconciliation_id", "reconciliation_exceptions", ["reconciliation_id"])
        op.create_index("ix_reconciliation_exceptions_code", "reconciliation_exceptions", ["code"])
        op.create_index("ix_reconciliation_exceptions_journal_line_id", "reconciliation_exceptions", ["journal_line_id"])


def downgrade() -> None:
    op.drop_table("reconciliation_exceptions")
    op.drop_table("reconciliation_matches")
    op.drop_table("reconciliation_sources")
    op.drop_table("reconciliations")

