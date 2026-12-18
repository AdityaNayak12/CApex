"""Background jobs of kind tally_sync: a connector sync set imported after its last part arrives."""

from alembic import op


revision = "20261218_tally_sync_job_kind"
down_revision = "20261218_tally_rollforward_override"
branch_labels = None
depends_on = None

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
    _kinds("'tally_upload', 'gl_xlsx_confirm', 'scrutiny_run', 'tally_sync'")


def downgrade() -> None:
    op.execute("DELETE FROM background_jobs WHERE kind = 'tally_sync'")
    _kinds("'tally_upload', 'gl_xlsx_confirm', 'scrutiny_run'")
