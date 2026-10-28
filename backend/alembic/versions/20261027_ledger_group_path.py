"""Store the Tally group hierarchy on ledger accounts."""

from alembic import op
import sqlalchemy as sa


revision = "20261027_ledger_group_path"
down_revision = "20260926_backend_hardening"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("ledger_accounts"):
        return
    columns = {item["name"] for item in inspector.get_columns("ledger_accounts")}
    if "group_path" not in columns:
        op.add_column("ledger_accounts", sa.Column("group_path", sa.JSON(), nullable=True))


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("ledger_accounts"):
        return
    columns = {item["name"] for item in inspector.get_columns("ledger_accounts")}
    if "group_path" in columns:
        with op.batch_alter_table("ledger_accounts") as batch:
            batch.drop_column("group_path")
