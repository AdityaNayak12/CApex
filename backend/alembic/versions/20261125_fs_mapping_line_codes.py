"""Give old free-text account mappings a format-pack line code where the label matches exactly."""

import sqlalchemy as sa
from alembic import op


revision = "20261125_fs_mapping_line_codes"
down_revision = "20261124_fs_draft_approvals"
branch_labels = None
depends_on = None


def _backfill(bind) -> None:
    # Imported here so the migration module loads without the app; the packs' labels are fixed for this release.
    from app.financials import formatpack

    labels: dict[str, dict[str, str]] = {}
    for pack in formatpack.all_packs():
        for constitution in pack.data.get("constitutions", ()):
            labels[constitution] = {item["label"]: code for code, item in pack.line_items.items()}
    mappings = sa.table("account_mappings", sa.column("id"), sa.column("entity_id"), sa.column("line_item"), sa.column("line_code"))
    entities = sa.table("entities", sa.column("id"), sa.column("constitution"))
    rows = bind.execute(
        sa.select(mappings.c.id, entities.c.constitution, mappings.c.line_item)
        .join(entities, entities.c.id == mappings.c.entity_id)
        .where(mappings.c.line_code.is_(None), mappings.c.line_item.is_not(None), entities.c.constitution.is_not(None))
    ).all()
    for mapping_id, constitution, line_item in rows:
        code = labels.get(constitution, {}).get(line_item.strip())
        if code:
            bind.execute(mappings.update().where(mappings.c.id == mapping_id).values(line_code=code))


def upgrade() -> None:
    _backfill(op.get_bind())


def downgrade() -> None:
    # Cannot tell backfilled rows from reviewed ones; the codes are harmless to keep.
    pass
