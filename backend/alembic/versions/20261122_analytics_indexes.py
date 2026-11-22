"""Indexes for analytics: journal entries by entity and posting date, exceptions by engagement and fingerprint."""

from alembic import op
import sqlalchemy as sa


revision = "20261122_analytics_indexes"
down_revision = "20261121_notifications_seen"
branch_labels = None
depends_on = None

INDEXES = {
    "journal_entries": ("ix_journal_entries_entity_posting", ["entity_id", "posting_date"]),
    "exceptions": ("ix_exceptions_engagement_fingerprint", ["engagement_id", "fingerprint"]),
}


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    for table, (name, columns) in INDEXES.items():
        if not inspector.has_table(table):
            continue
        if name not in {index["name"] for index in inspector.get_indexes(table)}:  # a fresh database got them from create_all
            op.create_index(name, table, columns)


def downgrade() -> None:
    for table, (name, _) in INDEXES.items():
        op.drop_index(name, table_name=table)
