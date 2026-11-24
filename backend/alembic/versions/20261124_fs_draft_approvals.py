"""Add management approval of released financial statement drafts."""

from alembic import op
import sqlalchemy as sa


revision = "20261124_fs_draft_approvals"
down_revision = "20261122_analytics_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("fs_draft_approvals"):
        return
    op.create_table(
        "fs_draft_approvals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("draft_id", sa.Integer(), sa.ForeignKey("fs_drafts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("meeting", sa.String(length=20), nullable=False),
        sa.Column("approved_on", sa.Date(), nullable=False),
        sa.Column("approvers", sa.JSON(), nullable=False),
        sa.Column("note", sa.String(length=1000), nullable=True),
        sa.Column("recorded_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("draft_id", name="uq_fs_draft_approval_draft"),
    )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("fs_draft_approvals"):
        op.drop_table("fs_draft_approvals")
