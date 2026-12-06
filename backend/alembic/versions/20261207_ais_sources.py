"""Add uploaded AIS files (one row per upload version)."""

from alembic import op
import sqlalchemy as sa


revision = "20261207_ais_sources"
down_revision = "20261206_entity_pan"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("ais_sources"):
        return
    op.create_table(
        "ais_sources",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("fy", sa.String(length=7), nullable=False),
        sa.Column("as_of", sa.DateTime(), nullable=False),
        sa.Column("original_filename", sa.String(length=512), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("parser_version", sa.String(length=30), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rows", sa.JSON(), nullable=False),
        sa.Column("meta", sa.JSON(), nullable=False),
        sa.Column("raw_evidence", sa.LargeBinary(), nullable=True),
        sa.Column("uploaded_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("engagement_id", "content_sha256", name="uq_ais_source_engagement_sha"),
    )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("ais_sources"):
        op.drop_table("ais_sources")
