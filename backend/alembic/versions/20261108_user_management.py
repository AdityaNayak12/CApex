"""User deactivation, one-time invite/reset links, and an admin for every organization."""

from alembic import op
import sqlalchemy as sa


revision = "20261108_user_management"
down_revision = "20261107_lowercase_user_emails"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "is_active" not in {column["name"] for column in inspector.get_columns("users")}:
        op.add_column("users", sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()))

    if not inspector.has_table("user_invites"):
        op.create_table(
            "user_invites",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("kind", sa.String(length=20), nullable=False),
            sa.Column("email", sa.String(length=255), nullable=False, index=True),
            sa.Column("role", sa.String(length=20), nullable=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
            sa.Column("token_hash", sa.String(length=64), nullable=False, unique=True, index=True),
            sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("expires_at", sa.DateTime(), nullable=False),
            sa.Column("used_at", sa.DateTime(), nullable=True),
            sa.Column("revoked_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint("kind IN ('invite', 'password_reset')", name="ck_user_invites_kind"),
        )

    # Registration used to create every user as "preparer", so no organization has an admin and
    # nobody could invite teammates. Each organization was created by its first user: make them admin.
    op.execute(
        "UPDATE users SET role = 'admin' WHERE id IN ("
        " SELECT min(id) FROM users GROUP BY organization_id"
        " HAVING sum(CASE WHEN role = 'admin' THEN 1 ELSE 0 END) = 0)"
    )


def downgrade() -> None:
    op.drop_table("user_invites")
    with op.batch_alter_table("users") as batch:
        batch.drop_column("is_active")
