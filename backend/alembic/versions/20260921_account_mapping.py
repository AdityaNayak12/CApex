"""Add reviewer-owned Schedule III account mappings."""

from alembic import op
import sqlalchemy as sa


revision = "20260921_account_mapping"
down_revision = "20260920_forensic_findings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("account_mappings"):
        return
    op.create_table(
        "account_mappings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ledger_account_id", sa.Integer(), sa.ForeignKey("ledger_accounts.id", ondelete="CASCADE"), nullable=False),
        # Engagement is intentionally a scalar here; the planning module is
        # loaded separately from the canonical model registry.
        sa.Column("engagement_id", sa.Integer(), nullable=True),
        sa.Column("financial_year", sa.Integer(), nullable=True),
        sa.Column("statement_section", sa.String(50), nullable=True),
        sa.Column("schedule", sa.String(100), nullable=False, server_default="Schedule III"),
        sa.Column("line_item", sa.String(255), nullable=True),
        sa.Column("review_state", sa.String(30), nullable=False, server_default="PENDING"),
        sa.Column("mapping_source", sa.String(50), nullable=True),
        sa.Column("confidence", sa.Numeric(8, 4), nullable=True),
        sa.Column("reviewer_notes", sa.String(2000), nullable=True),
        sa.Column("reviewed_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("source_reference", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint(
            "entity_id", "ledger_account_id", "engagement_id", "financial_year",
            name="uq_account_mapping_scope",
        ),
    )
    op.create_index("ix_account_mappings_entity_id", "account_mappings", ["entity_id"])
    op.create_index("ix_account_mappings_ledger_account_id", "account_mappings", ["ledger_account_id"])
    op.create_index("ix_account_mappings_engagement_id", "account_mappings", ["engagement_id"])
    op.create_index("ix_account_mappings_financial_year", "account_mappings", ["financial_year"])


def downgrade() -> None:
    op.drop_table("account_mappings")
