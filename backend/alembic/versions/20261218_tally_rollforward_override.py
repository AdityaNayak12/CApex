"""A connector sync refused for ledgers that do not roll forward, and an approver's leave to import the next one."""

from alembic import op
import sqlalchemy as sa


revision = "20261218_tally_rollforward_override"
down_revision = "20261216_import_batch_status_index"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    return {item["name"] for item in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if "tally_rollforward_rejection" not in _columns("entities"):  # the base migration already built them
        with op.batch_alter_table("entities") as batch:
            batch.add_column(sa.Column("tally_rollforward_rejection", sa.JSON(), nullable=True))
            batch.add_column(sa.Column("tally_rollforward_override", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("entities") as batch:
        batch.drop_column("tally_rollforward_override")
        batch.drop_column("tally_rollforward_rejection")
