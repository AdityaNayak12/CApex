"""Add the entity's PAN, filled from the PAN inside its GSTIN where one is set."""

from alembic import op
import sqlalchemy as sa


revision = "20261206_entity_pan"
down_revision = "20261203_reconciliation_discard"
branch_labels = None
depends_on = None


def _columns() -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {item["name"] for item in inspector.get_columns("entities")} if inspector.has_table("entities") else set()


def upgrade() -> None:
    columns = _columns()
    if "pan" not in columns:
        with op.batch_alter_table("entities") as batch:
            batch.add_column(sa.Column("pan", sa.String(length=10), nullable=True))
    # Backfill even when the base migration already built the column from the models. A regular GSTIN carries the PAN in characters 3-12.
    if "gstin" in columns:
        op.execute("UPDATE entities SET pan = substr(gstin, 3, 10) WHERE pan IS NULL AND gstin IS NOT NULL AND length(gstin) = 15")


def downgrade() -> None:
    if "pan" not in _columns():
        return
    with op.batch_alter_table("entities") as batch:
        batch.drop_column("pan")
