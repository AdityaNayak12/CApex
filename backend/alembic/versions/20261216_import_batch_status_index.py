"""Index import batches by entity, status and id for the active-batches lookup."""

from alembic import op
import sqlalchemy as sa


revision = "20261216_import_batch_status_index"
down_revision = "20261214_document_contacts"
branch_labels = None
depends_on = None

NAME = "ix_import_batches_entity_status_id"


def _exists() -> bool:
    return NAME in {item["name"] for item in sa.inspect(op.get_bind()).get_indexes("import_batches")}


def upgrade() -> None:
    if not _exists():  # the base migration may already have built it from the models
        op.create_index(NAME, "import_batches", ["entity_id", "status", "id"])


def downgrade() -> None:
    if _exists():
        op.drop_index(NAME, table_name="import_batches")
