"""Add engagement controls, deficiencies, and review queue records."""

from alembic import op
import sqlalchemy as sa


revision = "20260924_controls_review"
down_revision = "20260923_workpapers"
branch_labels = None
depends_on = None


def _index(name: str, table: str, columns: list[str]) -> None:
    inspector = sa.inspect(op.get_bind())
    if name not in {item["name"] for item in inspector.get_indexes(table)}:
        op.create_index(name, table, columns)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("control_questionnaires"):
        op.create_table(
            "control_questionnaires",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
            sa.Column("title", sa.String(255), nullable=False),
            sa.Column("status", sa.String(30), nullable=False, server_default="draft"),
            sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
    for name, columns in (("ix_control_questionnaires_organization_id", ["organization_id"]), ("ix_control_questionnaires_engagement_id", ["engagement_id"]), ("ix_control_questionnaires_status", ["status"])):
        _index(name, "control_questionnaires", columns)

    if not inspector.has_table("controls"):
        op.create_table(
            "controls",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
            sa.Column("questionnaire_id", sa.Integer(), sa.ForeignKey("control_questionnaires.id", ondelete="CASCADE"), nullable=False),
            sa.Column("code", sa.String(80), nullable=False),
            sa.Column("title", sa.String(255), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("risk", sa.Text(), nullable=True),
            sa.Column("assertion", sa.String(100), nullable=True),
            sa.Column("frequency", sa.String(50), nullable=True),
            sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("status", sa.String(30), nullable=False, server_default="not_tested"),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.CheckConstraint("status IN ('not_tested', 'effective', 'deficient', 'not_applicable')", name="ck_controls_status"),
        )
    for name, columns in (("ix_controls_organization_id", ["organization_id"]), ("ix_controls_engagement_id", ["engagement_id"]), ("ix_controls_questionnaire_id", ["questionnaire_id"]), ("ix_controls_status", ["status"])):
        _index(name, "controls", columns)

    if not inspector.has_table("control_tests"):
        op.create_table(
            "control_tests",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
            sa.Column("control_id", sa.Integer(), sa.ForeignKey("controls.id", ondelete="CASCADE"), nullable=False),
            sa.Column("procedure", sa.Text(), nullable=False),
            sa.Column("result", sa.String(30), nullable=False, server_default="not_started"),
            sa.Column("sample_size", sa.Integer(), nullable=True),
            sa.Column("evidence_reference", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("tested_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("tested_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.CheckConstraint("result IN ('not_started', 'passed', 'failed', 'inconclusive')", name="ck_control_tests_result"),
        )
    for name, columns in (("ix_control_tests_organization_id", ["organization_id"]), ("ix_control_tests_engagement_id", ["engagement_id"]), ("ix_control_tests_control_id", ["control_id"])):
        _index(name, "control_tests", columns)

    if not inspector.has_table("control_deficiencies"):
        op.create_table(
            "control_deficiencies",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
            sa.Column("control_id", sa.Integer(), sa.ForeignKey("controls.id", ondelete="CASCADE"), nullable=False),
            sa.Column("title", sa.String(255), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("severity", sa.String(30), nullable=False, server_default="moderate"),
            sa.Column("status", sa.String(30), nullable=False, server_default="open"),
            sa.Column("remediation_plan", sa.Text(), nullable=True),
            sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("due_date", sa.Date(), nullable=True),
            sa.Column("resolved_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("resolved_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.CheckConstraint("status IN ('open', 'remediated', 'accepted', 'closed')", name="ck_control_deficiencies_status"),
        )
    for name, columns in (("ix_control_deficiencies_organization_id", ["organization_id"]), ("ix_control_deficiencies_engagement_id", ["engagement_id"]), ("ix_control_deficiencies_control_id", ["control_id"]), ("ix_control_deficiencies_status", ["status"])):
        _index(name, "control_deficiencies", columns)

    if not inspector.has_table("review_points"):
        op.create_table(
            "review_points",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
            sa.Column("source_type", sa.String(50), nullable=False, server_default="manual"),
            sa.Column("source_id", sa.Integer(), nullable=True),
            sa.Column("title", sa.String(255), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("priority", sa.String(30), nullable=False, server_default="normal"),
            sa.Column("blocking", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("status", sa.String(30), nullable=False, server_default="open"),
            sa.Column("assigned_to_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("resolution", sa.Text(), nullable=True),
            sa.Column("resolved_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("resolved_at", sa.DateTime(), nullable=True),
            sa.Column("reviewer_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("reviewer_decision", sa.String(50), nullable=True),
            sa.Column("reviewed_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.CheckConstraint("status IN ('open', 'in_progress', 'resolved', 'waived')", name="ck_review_points_status"),
        )
    for name, columns in (("ix_review_points_organization_id", ["organization_id"]), ("ix_review_points_engagement_id", ["engagement_id"]), ("ix_review_points_blocking", ["blocking"]), ("ix_review_points_status", ["status"])):
        _index(name, "review_points", columns)


def downgrade() -> None:
    op.drop_table("review_points")
    op.drop_table("control_deficiencies")
    op.drop_table("control_tests")
    op.drop_table("controls")
    op.drop_table("control_questionnaires")
