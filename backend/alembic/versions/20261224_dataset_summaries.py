"""Store each entity and year's resolved dataset summary, so screens stop re-reading every voucher line."""

from alembic import op
import sqlalchemy as sa

revision = "20261224_dataset_summaries"
down_revision = "20261219_payroll_source_month"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("dataset_summaries"):
        return  # a fresh database got the current table from create_all
    op.create_table(
        "dataset_summaries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("financial_year", sa.Integer(), nullable=False),
        sa.Column("stamp", sa.String(length=64), nullable=False),
        sa.Column("summary", sa.JSON(), nullable=False),
        sa.UniqueConstraint("entity_id", "financial_year", name="uq_dataset_summary_entity_year"),
    )


def downgrade() -> None:
    op.drop_table("dataset_summaries")
