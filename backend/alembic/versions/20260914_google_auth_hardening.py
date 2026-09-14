"""Store stable Google identities and email-verification state."""

from alembic import op
import sqlalchemy as sa


revision = "20260914_google_auth_hardening"
down_revision = "20260904_canonical_ledger_ingestion"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("users"):
        return

    columns = {column["name"] for column in inspector.get_columns("users")}
    missing_columns = []
    if "google_sub" not in columns:
        missing_columns.append(sa.Column("google_sub", sa.String(255), nullable=True))
    if "email_verified" not in columns:
        missing_columns.append(sa.Column("email_verified", sa.Boolean(), nullable=False, server_default=sa.false()))

    if missing_columns:
        with op.batch_alter_table("users") as batch:
            for column in missing_columns:
                batch.add_column(column)

    index_names = {index["name"] for index in sa.inspect(bind).get_indexes("users")}
    if "ix_users_google_sub" not in index_names:
        op.create_index("ix_users_google_sub", "users", ["google_sub"], unique=True)


def downgrade() -> None:
    raise NotImplementedError("Authentication hardening migrations are intentionally irreversible.")
