"""Add metadata (statement header, filing date, 26AS as-of date) to TDS sources."""

from alembic import op
import sqlalchemy as sa


revision = "20261101_tds_source_meta"
down_revision = "20261029_tds_reconciliation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("tds_sources") and "meta" not in {c["name"] for c in inspector.get_columns("tds_sources")}:
        op.add_column("tds_sources", sa.Column("meta", sa.JSON(), nullable=False, server_default="{}"))


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("tds_sources") and "meta" in {c["name"] for c in inspector.get_columns("tds_sources")}:
        with op.batch_alter_table("tds_sources") as batch:
            batch.drop_column("meta")
