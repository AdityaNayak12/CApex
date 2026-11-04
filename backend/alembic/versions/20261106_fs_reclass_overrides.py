"""Add reviewer switch-offs for engine reclassifications."""

from alembic import op
import sqlalchemy as sa


revision = "20261106_fs_reclass_overrides"
down_revision = "20261105_entity_constitution"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("fs_reclass_overrides"):
        return
    op.create_table(
        "fs_reclass_overrides",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("rule", sa.String(length=60), nullable=False),
        sa.Column("ledger_account_id", sa.Integer(), sa.ForeignKey("ledger_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("reason", sa.String(length=2000), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("engagement_id", "rule", "ledger_account_id", name="uq_fs_reclass_override"),
    )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("fs_reclass_overrides"):
        op.drop_table("fs_reclass_overrides")
