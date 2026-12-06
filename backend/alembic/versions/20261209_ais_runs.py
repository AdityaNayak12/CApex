"""Add AIS matching runs and their exceptions."""

from alembic import op
import sqlalchemy as sa


revision = "20261209_ais_runs"
down_revision = "20261208_ais_mappings"
branch_labels = None
depends_on = None


def _scope():
    return [
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True),
    ]


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "ais_runs" not in tables:
        op.create_table(
            "ais_runs", *_scope(),
            sa.Column("source_id", sa.Integer(), sa.ForeignKey("ais_sources.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("rule_version", sa.String(length=20), nullable=False),
            sa.Column("config", sa.JSON(), nullable=False),
            sa.Column("config_hash", sa.String(length=64), nullable=False),
            sa.Column("input_fingerprint", sa.String(length=64), nullable=False, index=True),
            sa.Column("result_fingerprint", sa.String(length=64), nullable=False),
            sa.Column("summary", sa.JSON(), nullable=False),
            sa.Column("matches", sa.JSON(), nullable=False),
            sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
    if "ais_exceptions" not in tables:
        op.create_table(
            "ais_exceptions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("run_id", sa.Integer(), sa.ForeignKey("ais_runs.id", ondelete="CASCADE"), nullable=False, index=True),
            *_scope()[1:],
            sa.Column("code", sa.String(length=40), nullable=False, index=True),
            sa.Column("owner", sa.String(length=20), nullable=False),
            sa.Column("rule_id", sa.String(length=20), nullable=False),
            sa.Column("category", sa.String(length=40), nullable=False),
            sa.Column("group_key", sa.String(length=80), nullable=False),
            sa.Column("party", sa.String(length=255), nullable=False),
            sa.Column("party_account_id", sa.Integer(), nullable=True),
            sa.Column("amount", sa.Numeric(20, 2), nullable=False),
            sa.Column("ais_total", sa.Numeric(20, 2), nullable=False),
            sa.Column("books_total", sa.Numeric(20, 2), nullable=False),
            sa.Column("explanation", sa.String(length=2000), nullable=False),
            sa.Column("lineage", sa.JSON(), nullable=False),
            sa.Column("state", sa.String(length=20), nullable=False, server_default="open"),
            sa.Column("rationale", sa.String(length=2000), nullable=True),
            sa.Column("updated_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
        )


def downgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    for name in ("ais_exceptions", "ais_runs"):
        if name in tables:
            op.drop_table(name)
