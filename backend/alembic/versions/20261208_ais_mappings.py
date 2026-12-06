"""Add AIS category-to-ledger mappings and confirmed party links (entity-scoped)."""

from alembic import op
import sqlalchemy as sa


revision = "20261208_ais_mappings"
down_revision = "20261207_ais_sources"
branch_labels = None
depends_on = None


def _scope():
    return [
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True),
    ]


def _confirmed():
    return [
        sa.Column("rationale", sa.String(length=2000), nullable=False),
        sa.Column("confirmed_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    ]


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "ais_category_mappings" not in tables:
        op.create_table(
            "ais_category_mappings", *_scope(),
            sa.Column("category", sa.String(length=40), nullable=False),
            sa.Column("ledger_account_ids", sa.JSON(), nullable=False),
            *_confirmed(),
            sa.UniqueConstraint("entity_id", "category", name="uq_ais_category_mapping"),
        )
    if "ais_party_links" not in tables:
        op.create_table(
            "ais_party_links", *_scope(),
            sa.Column("counterparty_key", sa.String(length=20), nullable=False),
            sa.Column("ledger_account_id", sa.Integer(), sa.ForeignKey("ledger_accounts.id", ondelete="CASCADE"), nullable=True),
            sa.Column("method", sa.String(length=20), nullable=False),
            *_confirmed(),
            sa.UniqueConstraint("entity_id", "counterparty_key", name="uq_ais_party_link"),
        )


def downgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    for name in ("ais_party_links", "ais_category_mappings"):
        if name in tables:
            op.drop_table(name)
