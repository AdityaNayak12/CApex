"""The latest connector sync of each entity, so the import page can show its progress and error."""

from alembic import op
import sqlalchemy as sa


revision = "20261227_connector_syncs"
down_revision = "20261224_dataset_summaries"
branch_labels = None
depends_on = None

TABLE = "connector_syncs"


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(TABLE):  # the base migration already built it from the models
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="running"),
        sa.Column("percent", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("message", sa.Text(), nullable=False, server_default=""),
        sa.Column("job_id", sa.String(length=36), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('running', 'succeeded', 'failed')", name="ck_connector_syncs_status"),
    )
    op.create_index("ix_connector_syncs_entity_id", TABLE, ["entity_id"])


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
