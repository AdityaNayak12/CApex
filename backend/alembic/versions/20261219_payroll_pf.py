"""Add payroll statutory (PF) sources, runs and exceptions."""

from alembic import op
import sqlalchemy as sa


revision = "20261219_payroll_pf"
down_revision = "20261218_tally_sync_job_kind"
branch_labels = None
depends_on = None


def _scope_columns():
    return [
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True),
    ]


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("payroll_sources"):
        op.create_table(
            "payroll_sources",
            sa.Column("id", sa.Integer(), primary_key=True),
            *_scope_columns(),
            sa.Column("scheme", sa.String(length=10), nullable=False),
            sa.Column("kind", sa.String(length=20), nullable=False),
            sa.Column("original_filename", sa.String(length=512), nullable=False),
            sa.Column("content_sha256", sa.String(length=64), nullable=False),
            sa.Column("row_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("rows", sa.JSON(), nullable=False),
            sa.Column("meta", sa.JSON(), nullable=False),
            sa.Column("raw_evidence", sa.LargeBinary(), nullable=True),
            sa.Column("uploaded_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("engagement_id", "scheme", "kind", "content_sha256", name="uq_payroll_source_engagement_sha"),
        )
    if not inspector.has_table("payroll_runs"):
        op.create_table(
            "payroll_runs",
            sa.Column("id", sa.Integer(), primary_key=True),
            *_scope_columns(),
            sa.Column("scheme", sa.String(length=10), nullable=False),
            sa.Column("pack_id", sa.String(length=60), nullable=False),
            sa.Column("pack_version", sa.String(length=40), nullable=False),
            sa.Column("pack_sha256", sa.String(length=64), nullable=False),
            sa.Column("pack_signed_off", sa.Boolean(), nullable=False),
            sa.Column("config", sa.JSON(), nullable=False),
            sa.Column("input_fingerprint", sa.String(length=64), nullable=False, index=True),
            sa.Column("result_fingerprint", sa.String(length=64), nullable=False),
            sa.Column("summary", sa.JSON(), nullable=False),
            sa.Column("liabilities", sa.JSON(), nullable=False),
            sa.Column("disallowances", sa.JSON(), nullable=False),
            sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
    if not inspector.has_table("payroll_exceptions"):
        op.create_table(
            "payroll_exceptions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("run_id", sa.Integer(), sa.ForeignKey("payroll_runs.id", ondelete="CASCADE"), nullable=False, index=True),
            *_scope_columns(),
            sa.Column("code", sa.String(length=40), nullable=False, index=True),
            sa.Column("owner", sa.String(length=20), nullable=False),
            sa.Column("employee_id", sa.String(length=64), nullable=True),
            sa.Column("employee_name", sa.String(length=255), nullable=True),
            sa.Column("uan", sa.String(length=12), nullable=True),
            sa.Column("period", sa.String(length=20), nullable=True),
            sa.Column("amount", sa.Numeric(20, 2), nullable=False),
            sa.Column("interest", sa.Numeric(20, 2), nullable=False),
            sa.Column("damages", sa.Numeric(20, 2), nullable=False),
            sa.Column("explanation", sa.String(length=2000), nullable=False),
            sa.Column("lineage", sa.JSON(), nullable=False),
            sa.Column("state", sa.String(length=20), nullable=False, server_default="open"),
            sa.Column("rationale", sa.String(length=2000), nullable=True),
            sa.Column("updated_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    for table in ("payroll_exceptions", "payroll_runs", "payroll_sources"):
        if inspector.has_table(table):
            op.drop_table(table)
