"""Add connector tokens and Tally company binding on entities."""

from alembic import op
import sqlalchemy as sa


revision = "20261028_connector_tokens"
down_revision = "20261027_ledger_group_path"
branch_labels = None
depends_on = None

UNIQUE_NAME = "uq_entity_org_tally_company_guid"


def _unique_names(inspector) -> set:
    return {item["name"] for item in inspector.get_unique_constraints("entities")}


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())

    if not inspector.has_table("connector_tokens"):
        op.create_table(
            "connector_tokens",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.Column("token_prefix", sa.String(length=16), nullable=False),
            sa.Column("token_hash", sa.String(length=64), nullable=False),
            sa.Column("scopes", sa.String(length=100), nullable=False, server_default="ingest"),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("last_used_at", sa.DateTime(), nullable=True),
            sa.Column("revoked_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_connector_tokens_organization_id", "connector_tokens", ["organization_id"])
        op.create_index("ix_connector_tokens_token_hash", "connector_tokens", ["token_hash"], unique=True)

    if not inspector.has_table("entities"):
        return
    columns = {item["name"] for item in inspector.get_columns("entities")}
    if "tally_company_guid" not in columns:
        op.add_column("entities", sa.Column("tally_company_guid", sa.String(length=64), nullable=True))
    if "tally_company_name" not in columns:
        op.add_column("entities", sa.Column("tally_company_name", sa.String(length=255), nullable=True))
    if UNIQUE_NAME not in _unique_names(sa.inspect(op.get_bind())):
        with op.batch_alter_table("entities") as batch:
            batch.create_unique_constraint(UNIQUE_NAME, ["organization_id", "tally_company_guid"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())

    if inspector.has_table("entities"):
        columns = {item["name"] for item in inspector.get_columns("entities")}
        drop_unique = UNIQUE_NAME in _unique_names(inspector)
        drop_guid = "tally_company_guid" in columns
        drop_name = "tally_company_name" in columns
        if drop_unique or drop_guid or drop_name:
            with op.batch_alter_table("entities") as batch:
                if drop_unique:
                    batch.drop_constraint(UNIQUE_NAME, type_="unique")
                if drop_guid:
                    batch.drop_column("tally_company_guid")
                if drop_name:
                    batch.drop_column("tally_company_name")

    if inspector.has_table("connector_tokens"):
        existing = {item["name"] for item in inspector.get_indexes("connector_tokens")}
        for index_name in ("ix_connector_tokens_token_hash", "ix_connector_tokens_organization_id"):
            if index_name in existing:
                op.drop_index(index_name, table_name="connector_tokens")
        op.drop_table("connector_tokens")
