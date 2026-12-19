"""Add payroll ledger mappings for the PF and ESI books tie-out."""

from alembic import op
import sqlalchemy as sa

revision = "20261219_payroll_ledgers"
down_revision = "20261219_payroll_pf"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("payroll_ledger_mappings"):
        op.create_table(
            "payroll_ledger_mappings",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("entity_id", sa.Integer(), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("ledger_account_id", sa.Integer(), sa.ForeignKey("ledger_accounts.id", ondelete="CASCADE"), nullable=False),
            sa.Column("role", sa.String(length=20), nullable=False),
            sa.Column("rationale", sa.String(length=2000), nullable=False),
            sa.Column("confirmed_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("confirmed_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("entity_id", "ledger_account_id", name="uq_payroll_ledger_mapping_ledger"),
        )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("payroll_ledger_mappings"):
        op.drop_table("payroll_ledger_mappings")
