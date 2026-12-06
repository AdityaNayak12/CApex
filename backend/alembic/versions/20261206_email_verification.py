"""Sign-up email verification: a new one-time link kind, and existing users count as verified."""

from alembic import op
import sqlalchemy as sa


revision = "20261206_email_verification"
down_revision = "20261203_reconciliation_discard"
branch_labels = None
depends_on = None


def _kind_check(kinds: str) -> None:
    # Batch mode so the check constraint can be swapped on SQLite too.
    with op.batch_alter_table("user_invites") as batch:
        batch.drop_constraint("ck_user_invites_kind", type_="check")
        batch.create_check_constraint("ck_user_invites_kind", f"kind IN ({kinds})")


def upgrade() -> None:
    _kind_check("'invite', 'password_reset', 'email_verification'")
    # Everyone signed up before verification existed: invited users followed a link sent to their address,
    # and the rest have been using their accounts. Locking them out now would help no one.
    op.execute(sa.text("UPDATE users SET email_verified = :yes WHERE email_verified = :no").bindparams(yes=True, no=False))


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM user_invites WHERE kind = 'email_verification'"))
    _kind_check("'invite', 'password_reset'")
