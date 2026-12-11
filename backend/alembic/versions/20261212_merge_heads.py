"""Merge the client checklist and entity branches migrations, which both followed connector upload parts."""


revision = "20261212_merge_heads"
down_revision = ("20261212_client_checklist", "20261212_entity_branches")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
