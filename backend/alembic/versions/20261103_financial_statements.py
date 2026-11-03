"""Add financial statement adjustments, released drafts, and mapping line codes."""

from alembic import op
import sqlalchemy as sa


revision = "20261103_financial_statements"
down_revision = "20261101_tds_source_meta"
branch_labels = None
depends_on = None


def _scope_columns():
    return [
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True),
    ]


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("account_mappings") and "line_code" not in {c["name"] for c in inspector.get_columns("account_mappings")}:
        op.add_column("account_mappings", sa.Column("line_code", sa.String(length=40), nullable=True))

    if not inspector.has_table("fs_adjustments"):
        op.create_table(
            "fs_adjustments",
            sa.Column("id", sa.Integer(), primary_key=True),
            *_scope_columns(),
            sa.Column("kind", sa.String(length=20), nullable=False),
            sa.Column("narration", sa.String(length=1000), nullable=False),
            sa.Column("lines", sa.JSON(), nullable=False),
            sa.Column("finding_id", sa.Integer(), sa.ForeignKey("exceptions.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("approved_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )

    if not inspector.has_table("fs_drafts"):
        op.create_table(
            "fs_drafts",
            sa.Column("id", sa.Integer(), primary_key=True),
            *_scope_columns(),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("pack_id", sa.String(length=60), nullable=False),
            sa.Column("pack_version", sa.String(length=40), nullable=False),
            sa.Column("pack_sha256", sa.String(length=64), nullable=False),
            sa.Column("input_fingerprint", sa.String(length=64), nullable=False),
            sa.Column("result_fingerprint", sa.String(length=64), nullable=False),
            sa.Column("statements", sa.JSON(), nullable=False),
            sa.Column("released_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("engagement_id", "version", name="uq_fs_draft_engagement_version"),
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    for table in ("fs_drafts", "fs_adjustments"):
        if inspector.has_table(table):
            op.drop_table(table)
    if inspector.has_table("account_mappings") and "line_code" in {c["name"] for c in inspector.get_columns("account_mappings")}:
        with op.batch_alter_table("account_mappings") as batch:
            batch.drop_column("line_code")
