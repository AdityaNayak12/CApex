"""Add ledger tax details and TDS reconciliation tables."""

from alembic import op
import sqlalchemy as sa


revision = "20261029_tds_reconciliation"
down_revision = "20261028_connector_tokens"
branch_labels = None
depends_on = None


def _scope_columns():
    return [
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True),
    ]


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("ledger_accounts"):
        columns = {item["name"] for item in inspector.get_columns("ledger_accounts")}
        if "tax_details" not in columns:
            op.add_column("ledger_accounts", sa.Column("tax_details", sa.JSON(), nullable=True))

    if not inspector.has_table("tds_sources"):
        op.create_table(
            "tds_sources",
            sa.Column("id", sa.Integer(), primary_key=True),
            *_scope_columns(),
            sa.Column("kind", sa.String(length=30), nullable=False),
            sa.Column("original_filename", sa.String(length=512), nullable=False),
            sa.Column("content_sha256", sa.String(length=64), nullable=False),
            sa.Column("row_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("rows", sa.JSON(), nullable=False),
            sa.Column("raw_evidence", sa.LargeBinary(), nullable=True),
            sa.Column("uploaded_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("engagement_id", "kind", "content_sha256", name="uq_tds_source_engagement_sha"),
        )

    if not inspector.has_table("tds_nature_mappings"):
        op.create_table(
            "tds_nature_mappings",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("entity_id", sa.Integer(), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("ledger_account_id", sa.Integer(), sa.ForeignKey("ledger_accounts.id", ondelete="CASCADE"), nullable=False),
            sa.Column("nature_code", sa.String(length=60), nullable=True),
            sa.Column("rationale", sa.String(length=2000), nullable=False),
            sa.Column("confirmed_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("confirmed_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("entity_id", "ledger_account_id", name="uq_tds_nature_mapping_ledger"),
        )

    if not inspector.has_table("tds_runs"):
        op.create_table(
            "tds_runs",
            sa.Column("id", sa.Integer(), primary_key=True),
            *_scope_columns(),
            sa.Column("pack_id", sa.String(length=60), nullable=False),
            sa.Column("pack_version", sa.String(length=40), nullable=False),
            sa.Column("pack_sha256", sa.String(length=64), nullable=False),
            sa.Column("pack_signed_off", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("config", sa.JSON(), nullable=False),
            sa.Column("input_fingerprint", sa.String(length=64), nullable=False, index=True),
            sa.Column("result_fingerprint", sa.String(length=64), nullable=False),
            sa.Column("summary", sa.JSON(), nullable=False),
            sa.Column("liabilities", sa.JSON(), nullable=False),
            sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )

    if not inspector.has_table("tds_exceptions"):
        op.create_table(
            "tds_exceptions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("run_id", sa.Integer(), sa.ForeignKey("tds_runs.id", ondelete="CASCADE"), nullable=False, index=True),
            *_scope_columns(),
            sa.Column("code", sa.String(length=40), nullable=False, index=True),
            sa.Column("owner", sa.String(length=20), nullable=False),
            sa.Column("party", sa.String(length=255), nullable=True),
            sa.Column("party_account_id", sa.Integer(), nullable=True),
            sa.Column("nature_code", sa.String(length=60), nullable=True),
            sa.Column("section", sa.String(length=20), nullable=True),
            sa.Column("period", sa.String(length=20), nullable=True),
            sa.Column("amount", sa.Numeric(20, 2), nullable=False, server_default="0"),
            sa.Column("base_amount", sa.Numeric(20, 2), nullable=False, server_default="0"),
            sa.Column("interest", sa.Numeric(20, 2), nullable=False, server_default="0"),
            sa.Column("explanation", sa.String(length=2000), nullable=False),
            sa.Column("lineage", sa.JSON(), nullable=False),
            sa.Column("state", sa.String(length=20), nullable=False, server_default="open"),
            sa.Column("rationale", sa.String(length=2000), nullable=True),
            sa.Column("updated_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    for table in ("tds_exceptions", "tds_runs", "tds_nature_mappings", "tds_sources"):
        if inspector.has_table(table):
            op.drop_table(table)
    if inspector.has_table("ledger_accounts"):
        columns = {item["name"] for item in inspector.get_columns("ledger_accounts")}
        if "tax_details" in columns:
            with op.batch_alter_table("ledger_accounts") as batch:
                batch.drop_column("tax_details")
