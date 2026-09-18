"""Add user roles and immutable audit activity."""

from alembic import op
import sqlalchemy as sa


revision = "20260918_audit_activity"
down_revision = "20260914_google_auth_hardening"
branch_labels = None
depends_on = None

ROLE_CHECK = "role IN ('admin', 'partner', 'manager', 'preparer', 'client')"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if inspector.has_table("users"):
        user_columns = {column["name"] for column in inspector.get_columns("users")}
        if "role" not in user_columns:
            with op.batch_alter_table("users") as batch:
                batch.add_column(sa.Column("role", sa.String(20), nullable=False, server_default="preparer"))
        check_constraints = {constraint["name"] for constraint in inspector.get_check_constraints("users")}
        if "ck_users_role" not in check_constraints:
            with op.batch_alter_table("users") as batch:
                batch.create_check_constraint("ck_users_role", ROLE_CHECK)

    if not inspector.has_table("audit_activities"):
        op.create_table(
            "audit_activities",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column(
                "organization_id",
                sa.Integer(),
                sa.ForeignKey("organizations.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "entity_id",
                sa.Integer(),
                sa.ForeignKey("entities.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("engagement_id", sa.Integer(), nullable=True),
            sa.Column("action", sa.String(100), nullable=False),
            sa.Column("object_type", sa.String(100), nullable=False),
            sa.Column("object_id", sa.Integer(), nullable=False),
            sa.Column("metadata_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_audit_activities_actor_id", "audit_activities", ["actor_id"])
        op.create_index("ix_audit_activities_organization_id", "audit_activities", ["organization_id"])
        op.create_index("ix_audit_activities_entity_id", "audit_activities", ["entity_id"])
        op.create_index("ix_audit_activities_engagement_id", "audit_activities", ["engagement_id"])


def downgrade() -> None:
    raise NotImplementedError("Audit activity history is intentionally irreversible.")
