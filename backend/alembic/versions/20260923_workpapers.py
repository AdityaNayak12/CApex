"""Add source-backed workpaper records and relational lineage links."""

from alembic import op
import sqlalchemy as sa


revision = "20260923_workpapers"
down_revision = "20260922_reconciliations"
branch_labels = None
depends_on = None


def _index(name: str, table: str, columns: list[str]) -> None:
    inspector = sa.inspect(op.get_bind())
    existing = {item["name"] for item in inspector.get_indexes(table)}
    if name not in existing:
        op.create_index(name, table, columns)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("workpapers"):
        op.create_table(
            "workpapers",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
            sa.Column("entity_id", sa.Integer(), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False),
            sa.Column("workpaper_type", sa.String(80), nullable=False),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("commentary", sa.Text(), nullable=True),
            sa.Column("status", sa.String(30), nullable=False, server_default="draft"),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("prepared_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("reviewed_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("locked_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
    _index("ix_workpapers_organization_id", "workpapers", ["organization_id"])
    _index("ix_workpapers_engagement_id", "workpapers", ["engagement_id"])
    _index("ix_workpapers_entity_id", "workpapers", ["entity_id"])
    _index("ix_workpapers_workpaper_type", "workpapers", ["workpaper_type"])
    _index("ix_workpapers_status", "workpapers", ["status"])

    if not inspector.has_table("workpaper_versions"):
        op.create_table(
            "workpaper_versions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("workpaper_id", sa.Integer(), sa.ForeignKey("workpapers.id", ondelete="CASCADE"), nullable=False),
            sa.Column("version_number", sa.Integer(), nullable=False),
            sa.Column("status", sa.String(30), nullable=False, server_default="draft"),
            sa.Column("payload_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("source_dataset_fingerprint", sa.String(64), nullable=True),
            sa.Column("source_references", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("professional_references", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("prepared_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("reviewed_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("locked_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("workpaper_id", "version_number", name="uq_workpaper_version_number"),
        )
    _index("ix_workpaper_versions_workpaper_id", "workpaper_versions", ["workpaper_id"])
    _index("ix_workpaper_versions_source_dataset_fingerprint", "workpaper_versions", ["source_dataset_fingerprint"])

    if not inspector.has_table("workpaper_evidence_links"):
        op.create_table(
            "workpaper_evidence_links",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("workpaper_id", sa.Integer(), sa.ForeignKey("workpapers.id", ondelete="CASCADE"), nullable=False),
            sa.Column("version_id", sa.Integer(), sa.ForeignKey("workpaper_versions.id", ondelete="SET NULL"), nullable=True),
            sa.Column("evidence_file_id", sa.Integer(), sa.ForeignKey("evidence_files.id", ondelete="CASCADE"), nullable=True),
            sa.Column("evidence_version_id", sa.Integer(), sa.ForeignKey("evidence_versions.id", ondelete="CASCADE"), nullable=True),
            sa.Column("link_role", sa.String(50), nullable=False, server_default="supporting"),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
    _index("ix_workpaper_evidence_links_workpaper_id", "workpaper_evidence_links", ["workpaper_id"])
    _index("ix_workpaper_evidence_links_version_id", "workpaper_evidence_links", ["version_id"])
    _index("ix_workpaper_evidence_links_evidence_file_id", "workpaper_evidence_links", ["evidence_file_id"])
    _index("ix_workpaper_evidence_links_evidence_version_id", "workpaper_evidence_links", ["evidence_version_id"])

    if not inspector.has_table("workpaper_finding_links"):
        op.create_table(
            "workpaper_finding_links",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("workpaper_id", sa.Integer(), sa.ForeignKey("workpapers.id", ondelete="CASCADE"), nullable=False),
            sa.Column("version_id", sa.Integer(), sa.ForeignKey("workpaper_versions.id", ondelete="SET NULL"), nullable=True),
            sa.Column("exception_id", sa.Integer(), sa.ForeignKey("exceptions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("link_role", sa.String(50), nullable=False, server_default="addressed"),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
    _index("ix_workpaper_finding_links_workpaper_id", "workpaper_finding_links", ["workpaper_id"])
    _index("ix_workpaper_finding_links_version_id", "workpaper_finding_links", ["version_id"])
    _index("ix_workpaper_finding_links_exception_id", "workpaper_finding_links", ["exception_id"])

    if not inspector.has_table("workpaper_review_notes"):
        op.create_table(
            "workpaper_review_notes",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("workpaper_id", sa.Integer(), sa.ForeignKey("workpapers.id", ondelete="CASCADE"), nullable=False),
            sa.Column("version_id", sa.Integer(), sa.ForeignKey("workpaper_versions.id", ondelete="SET NULL"), nullable=True),
            sa.Column("author_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("body", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
    _index("ix_workpaper_review_notes_workpaper_id", "workpaper_review_notes", ["workpaper_id"])
    _index("ix_workpaper_review_notes_version_id", "workpaper_review_notes", ["version_id"])


def downgrade() -> None:
    op.drop_table("workpaper_review_notes")
    op.drop_table("workpaper_finding_links")
    op.drop_table("workpaper_evidence_links")
    op.drop_table("workpaper_versions")
    op.drop_table("workpapers")
