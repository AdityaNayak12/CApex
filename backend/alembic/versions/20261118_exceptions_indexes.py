"""Indexes for the findings and exceptions lists, which filter on entity, period, run and engagement."""

from alembic import op
import sqlalchemy as sa


revision = "20261118_exceptions_indexes"
down_revision = "20261116_background_jobs"
branch_labels = None
depends_on = None

INDEXES = {
    "ix_exceptions_entity_period_run": ["entity_id", "period_start", "period_end", "scrutiny_run_id"],
    "ix_exceptions_engagement_status": ["engagement_id", "status"],
}


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("exceptions"):
        return
    existing = {index["name"] for index in inspector.get_indexes("exceptions")}  # a fresh database got them from create_all
    for name, columns in INDEXES.items():
        if name not in existing:
            op.create_index(name, "exceptions", columns)


def downgrade() -> None:
    for name in INDEXES:
        op.drop_index(name, table_name="exceptions")
