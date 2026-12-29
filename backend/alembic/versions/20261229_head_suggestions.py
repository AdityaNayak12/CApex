"""Statement heads suggested by the small model, and the background job that asks it."""

from alembic import op
import sqlalchemy as sa


revision = "20261229_head_suggestions"
down_revision = "20261227_connector_syncs"
branch_labels = None
depends_on = None

TABLE = "fs_head_suggestions"
STATUS = "status IN ('queued', 'running', 'succeeded', 'failed')"


def _kinds(kinds: str) -> None:
    sqlite = op.get_bind().dialect.name == "sqlite"
    with op.batch_alter_table("background_jobs") as batch:
        if sqlite:  # SQLite does not reflect CHECKs: the rebuilt table keeps neither, so add both back
            batch.create_check_constraint("ck_background_jobs_status", STATUS)
        else:
            batch.drop_constraint("ck_background_jobs_kind", type_="check")
        batch.create_check_constraint("ck_background_jobs_kind", f"kind IN ({kinds})")


def upgrade() -> None:
    _kinds("'tally_upload', 'gl_xlsx_confirm', 'scrutiny_run', 'tally_sync', 'head_suggestions'")
    if sa.inspect(op.get_bind()).has_table(TABLE):  # the base migration already built it from the models
        return
    op.create_table(
        TABLE,
        sa.Column("ledger_account_id", sa.Integer(), sa.ForeignKey("ledger_accounts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("asked", sa.String(length=64), nullable=False),
        sa.Column("line_code", sa.String(length=40), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
    op.execute("DELETE FROM background_jobs WHERE kind = 'head_suggestions'")
    _kinds("'tally_upload', 'gl_xlsx_confirm', 'scrutiny_run', 'tally_sync'")
