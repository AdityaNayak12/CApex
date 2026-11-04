"""Add the entity constitution, which picks the financial statement format pack."""

from alembic import op
import sqlalchemy as sa


revision = "20261105_entity_constitution"
down_revision = "20261104_fs_disclosures"
branch_labels = None
depends_on = None


def _has_column() -> bool:
    return "constitution" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("entities")}


def upgrade() -> None:
    if not _has_column():
        op.add_column("entities", sa.Column("constitution", sa.String(length=20), nullable=True))


def downgrade() -> None:
    if _has_column():
        with op.batch_alter_table("entities") as batch:
            batch.drop_column("constitution")
