"""Key payroll sources on wage month too, so one ECR file can be loaded for two months with the same salaries."""

from alembic import op
import sqlalchemy as sa

revision = "20261219_payroll_source_month"
down_revision = "20261219_payroll_ledgers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "wage_month" in {column["name"] for column in sa.inspect(op.get_bind()).get_columns("payroll_sources")}:
        return  # a fresh database got the current table from create_all
    with op.batch_alter_table("payroll_sources") as batch:
        batch.add_column(sa.Column("wage_month", sa.String(length=7), nullable=False, server_default=""))
    sources = sa.table("payroll_sources", sa.column("id", sa.Integer), sa.column("meta", sa.JSON), sa.column("wage_month", sa.String))
    bind = op.get_bind()
    for source_id, meta in bind.execute(sa.select(sources.c.id, sources.c.meta)).all():
        if (meta or {}).get("wage_month"):
            bind.execute(sources.update().where(sources.c.id == source_id).values(wage_month=meta["wage_month"]))
    with op.batch_alter_table("payroll_sources") as batch:
        batch.drop_constraint("uq_payroll_source_engagement_sha", type_="unique")
        batch.create_unique_constraint("uq_payroll_source_engagement_sha", ["engagement_id", "scheme", "kind", "wage_month", "content_sha256"])


def downgrade() -> None:
    with op.batch_alter_table("payroll_sources") as batch:
        batch.drop_constraint("uq_payroll_source_engagement_sha", type_="unique")
        batch.create_unique_constraint("uq_payroll_source_engagement_sha", ["engagement_id", "scheme", "kind", "content_sha256"])
        batch.drop_column("wage_month")
