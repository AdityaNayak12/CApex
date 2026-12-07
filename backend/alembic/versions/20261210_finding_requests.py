"""Link evidence requests to the finding that raised them, by finding fingerprint."""

from alembic import op
import sqlalchemy as sa


revision = "20261210_finding_requests"
down_revision = "20261209_ais_runs"
branch_labels = None
depends_on = None


def _columns() -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {item["name"] for item in inspector.get_columns("evidence_requests")} if inspector.has_table("evidence_requests") else set()


def upgrade() -> None:
    if "finding_fingerprint" in _columns():  # the base migration already built it from the models
        return
    with op.batch_alter_table("evidence_requests") as batch:
        batch.add_column(sa.Column("finding_fingerprint", sa.String(length=64), nullable=True))
        batch.create_unique_constraint("uq_evidence_request_finding", ["engagement_id", "finding_fingerprint"])


def downgrade() -> None:
    if "finding_fingerprint" not in _columns():
        return
    with op.batch_alter_table("evidence_requests") as batch:
        batch.drop_constraint("uq_evidence_request_finding", type_="unique")
        batch.drop_column("finding_fingerprint")
