"""Lowercase stored user emails so one address maps to one account."""

from alembic import op
import sqlalchemy as sa


revision = "20261107_lowercase_user_emails"
down_revision = "20261106_fs_reclass_overrides"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    clashes = bind.execute(sa.text(
        "SELECT lower(email) AS email, count(*) AS n FROM users GROUP BY lower(email) HAVING count(*) > 1"
    )).fetchall()
    if clashes:
        # Never pick a winner silently: merging accounts moves audit data between people.
        listed = ", ".join(f"{row.email} ({row.n} accounts)" for row in clashes)
        raise RuntimeError(
            "Cannot lowercase user emails: these addresses differ only by case. "
            f"Merge or rename the accounts by hand, then rerun the migration: {listed}"
        )
    op.execute("UPDATE users SET email = lower(email) WHERE email <> lower(email)")


def downgrade() -> None:
    # Original casing is not kept; lowercase addresses stay valid on the old schema.
    pass
