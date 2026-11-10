"""Pin the resolved rule pack on each engagement."""

from alembic import op
import sqlalchemy as sa


revision = "20261110_engagement_rule_pack"
down_revision = "20261109_user_token_version"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("engagements")}
    if "rule_pack_snapshot" not in columns:
        # Existing engagements stay NULL and keep running the entity's live pack.
        op.add_column("engagements", sa.Column("rule_pack_snapshot", sa.JSON(), nullable=True))


def downgrade() -> None:
    # Plain DROP COLUMN: a batch rebuild of engagements breaks the audit_packs triggers that reference it on SQLite.
    op.drop_column("engagements", "rule_pack_snapshot")
