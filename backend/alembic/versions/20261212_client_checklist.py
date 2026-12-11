"""Client document checklist on evidence requests: a stable checklist key, a not-to-be-received status, and drafts."""

from alembic import op
import sqlalchemy as sa


revision = "20261212_client_checklist"
down_revision = "20261211_connector_upload_parts"
branch_labels = None
depends_on = None

OLD_STATES = "'requested', 'uploaded', 'under_review', 'accepted', 'rejected', 'resubmitted'"
NEW_STATES = OLD_STATES + ", 'not_applicable'"


def _columns() -> set[str]:
    return {item["name"] for item in sa.inspect(op.get_bind()).get_columns("evidence_requests")}


def _status_check(states: str) -> None:
    # Batch mode so the check constraint can be swapped on SQLite too.
    with op.batch_alter_table("evidence_requests") as batch:
        batch.drop_constraint("ck_evidence_request_status", type_="check")
        batch.create_check_constraint("ck_evidence_request_status", f"status IN ({states})")


def upgrade() -> None:
    if "checklist_key" not in _columns():  # the base migration already built them from the models
        with op.batch_alter_table("evidence_requests") as batch:
            batch.add_column(sa.Column("checklist_key", sa.String(length=255), nullable=True))
            batch.add_column(sa.Column("na_reason", sa.String(length=2000), nullable=True))
            batch.add_column(sa.Column("published_at", sa.DateTime(), nullable=True))
            batch.create_unique_constraint("uq_evidence_request_checklist", ["engagement_id", "checklist_key"])
        # Every request raised so far was already visible to the client.
        op.execute(sa.text("UPDATE evidence_requests SET published_at = created_at"))
    _status_check(NEW_STATES)


def downgrade() -> None:
    op.execute(sa.text("UPDATE evidence_requests SET status = 'requested' WHERE status = 'not_applicable'"))
    _status_check(OLD_STATES)
    with op.batch_alter_table("evidence_requests") as batch:
        batch.drop_constraint("uq_evidence_request_checklist", type_="unique")
        batch.drop_column("published_at")
        batch.drop_column("na_reason")
        batch.drop_column("checklist_key")
