"""Add engagement planning workflow records and link activity history."""

from alembic import op
import sqlalchemy as sa


revision = "20260918_engagement_planning"
down_revision = "20260918_audit_activity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not _has_table("engagements"):
        op.create_table(
            "engagements",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("entity_id", sa.Integer(), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False),
            sa.Column("financial_period_id", sa.Integer(), sa.ForeignKey("financial_periods.id", ondelete="SET NULL"), nullable=True),
            sa.Column("name", sa.String(255), nullable=False, server_default="Audit engagement"),
            sa.Column("period_start", sa.Date(), nullable=True),
            sa.Column("period_end", sa.Date(), nullable=True),
            sa.Column("scope", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("letter_metadata", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
            sa.Column("partner_review_state", sa.String(30), nullable=False, server_default="not_started"),
            sa.Column("rejection_note", sa.String(2000), nullable=True),
            sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("partner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("prepared_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("reviewed_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("approved_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("locked_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("organization_id", "entity_id", "name", "period_start", "period_end", name="uq_engagement_identity"),
        )
        op.create_index("ix_engagements_organization_id", "engagements", ["organization_id"])
        op.create_index("ix_engagements_entity_id", "engagements", ["entity_id"])
        op.create_index("ix_engagements_financial_period_id", "engagements", ["financial_period_id"])
        op.create_index("ix_engagements_status", "engagements", ["status"])

    _create_members()
    _ensure_member_role_check()
    _create_checklist()
    _create_risks()
    _create_materiality()
    _create_sampling()
    _create_tasks()
    _ensure_audit_foreign_key()


def downgrade() -> None:
    raise NotImplementedError("Engagement planning history is intentionally irreversible.")


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _create_members() -> None:
    if _has_table("engagement_members"):
        return
    op.create_table(
        "engagement_members",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.String(30), nullable=False, server_default="preparer"),
        sa.Column("member_role", sa.String(30), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("added_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("engagement_id", "user_id", name="uq_engagement_member_user"),
        sa.CheckConstraint(
            "role IN ('admin', 'partner', 'manager', 'preparer', 'client')",
            name="ck_engagement_members_role",
        ),
    )
    op.create_index("ix_engagement_members_engagement_id", "engagement_members", ["engagement_id"])
    op.create_index("ix_engagement_members_user_id", "engagement_members", ["user_id"])


def _ensure_member_role_check() -> None:
    constraints = {
        constraint["name"]
        for constraint in sa.inspect(op.get_bind()).get_check_constraints("engagement_members")
    }
    if "ck_engagement_members_role" in constraints:
        return
    with op.batch_alter_table("engagement_members", recreate="always") as batch:
        batch.create_check_constraint(
            "ck_engagement_members_role",
            "role IN ('admin', 'partner', 'manager', 'preparer', 'client')",
        )


def _create_checklist() -> None:
    if _has_table("planning_checklists"):
        return
    op.create_table(
        "planning_checklists",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("item_key", sa.String(100), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("is_complete", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("notes", sa.String(2000), nullable=True),
        sa.Column("completed_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("engagement_id", "item_key", name="uq_planning_checklist_item"),
    )
    op.create_index("ix_planning_checklists_engagement_id", "planning_checklists", ["engagement_id"])


def _create_risks() -> None:
    if _has_table("risk_assessments"):
        return
    op.create_table(
        "risk_assessments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("risk_area", sa.String(255), nullable=False),
        sa.Column("description", sa.String(2000), nullable=True),
        sa.Column("inherent_risk", sa.String(30), nullable=True),
        sa.Column("control_risk", sa.String(30), nullable=True),
        sa.Column("residual_risk", sa.String(30), nullable=True),
        sa.Column("risk_rating", sa.String(30), nullable=True),
        sa.Column("response", sa.String(2000), nullable=True),
        sa.Column("rationale", sa.String(2000), nullable=True),
        sa.Column("inputs_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("calculation_result", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("assessed_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_risk_assessments_engagement_id", "risk_assessments", ["engagement_id"])


def _create_materiality() -> None:
    if _has_table("materiality_assessments"):
        return
    op.create_table(
        "materiality_assessments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("benchmark", sa.String(100), nullable=False),
        sa.Column("benchmark_value", sa.Numeric(20, 2), nullable=True),
        sa.Column("percentage", sa.Numeric(8, 4), nullable=True),
        sa.Column("performance_percentage", sa.Numeric(8, 4), nullable=True),
        sa.Column("trivial_error_percentage", sa.Numeric(8, 4), nullable=True),
        sa.Column("overall_materiality", sa.Numeric(20, 2), nullable=True),
        sa.Column("performance_materiality", sa.Numeric(20, 2), nullable=True),
        sa.Column("trivial_error", sa.Numeric(20, 2), nullable=True),
        sa.Column("inputs_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("calculation_result", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("calculation_version", sa.String(30), nullable=False, server_default="1"),
        sa.Column("prepared_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_materiality_assessments_engagement_id", "materiality_assessments", ["engagement_id"])


def _create_sampling() -> None:
    if _has_table("sampling_plans"):
        return
    op.create_table(
        "sampling_plans",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("population_name", sa.String(255), nullable=False),
        sa.Column("population_size", sa.Integer(), nullable=False),
        sa.Column("method", sa.String(50), nullable=False, server_default="random"),
        sa.Column("sampling_method", sa.String(50), nullable=True),
        sa.Column("confidence_level", sa.Numeric(8, 4), nullable=False, server_default="95"),
        sa.Column("tolerable_error", sa.Numeric(8, 4), nullable=False, server_default="5"),
        sa.Column("expected_error", sa.Numeric(8, 4), nullable=False, server_default="0"),
        sa.Column("sample_size", sa.Integer(), nullable=False),
        sa.Column("random_seed", sa.String(255), nullable=True),
        sa.Column("inputs_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("calculation_result", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("calculation_version", sa.String(30), nullable=False, server_default="1"),
        sa.Column("prepared_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_sampling_plans_engagement_id", "sampling_plans", ["engagement_id"])


def _create_tasks() -> None:
    if _has_table("audit_tasks"):
        return
    op.create_table(
        "audit_tasks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("description", sa.String(2000), nullable=True),
        sa.Column("status", sa.String(30), nullable=False, server_default="todo"),
        sa.Column("priority", sa.String(20), nullable=False, server_default="normal"),
        sa.Column("assigned_to_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("reviewer_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("notes", sa.String(2000), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_audit_tasks_engagement_id", "audit_tasks", ["engagement_id"])


def _ensure_audit_foreign_key() -> None:
    if not _has_table("audit_activities"):
        return
    foreign_keys = sa.inspect(op.get_bind()).get_foreign_keys("audit_activities")
    if any(
        fk.get("referred_table") == "engagements" and fk.get("constrained_columns") == ["engagement_id"]
        for fk in foreign_keys
    ):
        return
    with op.batch_alter_table("audit_activities", recreate="always") as batch:
        batch.create_foreign_key(
            "fk_audit_activities_engagement_id",
            "engagements",
            ["engagement_id"],
            ["id"],
            ondelete="SET NULL",
        )
