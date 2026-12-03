"""Record who discarded a reconciliation, when, and why (the row and its files are kept)."""

from alembic import op
import sqlalchemy as sa


revision = "20261203_reconciliation_discard"
down_revision = "20261125_fs_mapping_line_codes"
branch_labels = None
depends_on = None

COLUMNS = ("discarded_by_user_id", "discarded_at", "discard_reason")


def _existing() -> set[str]:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("reconciliations"):
        return set(COLUMNS)
    return {item["name"] for item in inspector.get_columns("reconciliations")}


def upgrade() -> None:
    existing = _existing()
    missing = [name for name in COLUMNS if name not in existing]
    if not missing:
        return
    # Batch mode so the user foreign key also works on SQLite.
    with op.batch_alter_table("reconciliations") as batch:
        if "discarded_by_user_id" in missing:
            batch.add_column(sa.Column("discarded_by_user_id", sa.Integer(), nullable=True))
            batch.create_foreign_key("fk_reconciliations_discarded_by_user_id", "users", ["discarded_by_user_id"], ["id"], ondelete="SET NULL")
        if "discarded_at" in missing:
            batch.add_column(sa.Column("discarded_at", sa.DateTime(), nullable=True))
        if "discard_reason" in missing:
            batch.add_column(sa.Column("discard_reason", sa.Text(), nullable=True))


def downgrade() -> None:
    existing = _existing()
    # Dropping the column drops its foreign key too (SQLite does not keep the constraint name).
    with op.batch_alter_table("reconciliations") as batch:
        for name in COLUMNS:
            if name in existing:
                batch.drop_column(name)
