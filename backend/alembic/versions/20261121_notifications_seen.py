"""Per-user read mark for in-app notifications."""

from alembic import op
import sqlalchemy as sa


revision = "20261121_notifications_seen"
down_revision = "20261118_exceptions_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("users")}
    if "notifications_seen_at" not in columns:
        op.add_column("users", sa.Column("notifications_seen_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_column("notifications_seen_at")
