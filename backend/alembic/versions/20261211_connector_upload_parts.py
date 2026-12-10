"""Stage multi-part Tally connector uploads until the whole set has arrived."""

from alembic import op
import sqlalchemy as sa


revision = "20261211_connector_upload_parts"
down_revision = "20261210_finding_requests"
branch_labels = None
depends_on = None

TABLE = "connector_upload_parts"


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(TABLE):  # the base migration already built it from the models
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("upload_id", sa.String(length=64), nullable=False),
        sa.Column("part_index", sa.Integer(), nullable=False),
        sa.Column("part_count", sa.Integer(), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("xml_sha256", sa.String(length=64), nullable=False),
        sa.Column("gz_bytes", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("entity_id", "upload_id", "part_index", name="uq_connector_upload_part"),
    )
    op.create_index("ix_connector_upload_parts_entity_id", TABLE, ["entity_id"])


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
