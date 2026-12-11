"""Group and branch entities: a branch points at its group; each branch can carry its own TAN."""

from alembic import op
import sqlalchemy as sa


revision = "20261212_entity_branches"
down_revision = "20261211_connector_upload_parts"
branch_labels = None
depends_on = None


def _columns() -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns("entities")}


def upgrade() -> None:
    columns = _columns()
    with op.batch_alter_table("entities") as batch:
        if "parent_entity_id" not in columns:
            batch.add_column(sa.Column("parent_entity_id", sa.Integer(), nullable=True))
            batch.create_foreign_key("fk_entities_parent_entity_id_entities", "entities", ["parent_entity_id"], ["id"], ondelete="SET NULL")
            batch.create_index("ix_entities_parent_entity_id", ["parent_entity_id"])
        if "tan" not in columns:
            batch.add_column(sa.Column("tan", sa.String(length=10), nullable=True))


def downgrade() -> None:
    columns = _columns()
    with op.batch_alter_table("entities") as batch:
        if "parent_entity_id" in columns:
            batch.drop_index("ix_entities_parent_entity_id")
            batch.drop_constraint("fk_entities_parent_entity_id_entities", type_="foreignkey")
            batch.drop_column("parent_entity_id")
        if "tan" in columns:
            batch.drop_column("tan")
