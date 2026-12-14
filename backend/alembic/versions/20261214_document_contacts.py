"""Where document requests go: the firm's official email, and the client's contact name, email and phone."""

from alembic import op
import sqlalchemy as sa


revision = "20261214_document_contacts"
down_revision = "20261212_merge_heads"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    return {item["name"] for item in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if "email" not in _columns("organizations"):  # the base migration already built them from the models
        with op.batch_alter_table("organizations") as batch:
            batch.add_column(sa.Column("email", sa.String(length=255), nullable=True))
    if "contact_email" not in _columns("entities"):
        with op.batch_alter_table("entities") as batch:
            batch.add_column(sa.Column("contact_name", sa.String(length=255), nullable=True))
            batch.add_column(sa.Column("contact_email", sa.String(length=255), nullable=True))
            batch.add_column(sa.Column("contact_phone", sa.String(length=20), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("entities") as batch:
        batch.drop_column("contact_phone")
        batch.drop_column("contact_email")
        batch.drop_column("contact_name")
    with op.batch_alter_table("organizations") as batch:
        batch.drop_column("email")
