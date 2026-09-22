"""Add engagement evidence data room records."""

from alembic import op
import sqlalchemy as sa


revision = "20260919_evidence_room"
down_revision = "20260918_engagement_planning"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not _has_table("evidence_folders"):
        op.create_table(
            "evidence_folders",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
            sa.Column("parent_id", sa.Integer(), sa.ForeignKey("evidence_folders.id", ondelete="CASCADE"), nullable=True),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("engagement_id", "parent_id", "name", name="uq_evidence_folder_name"),
        )
        op.create_index("ix_evidence_folders_organization_id", "evidence_folders", ["organization_id"])
        op.create_index("ix_evidence_folders_engagement_id", "evidence_folders", ["engagement_id"])
        op.create_index("ix_evidence_folders_parent_id", "evidence_folders", ["parent_id"])

    if not _has_table("evidence_files"):
        op.create_table(
            "evidence_files",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
            sa.Column("folder_id", sa.Integer(), sa.ForeignKey("evidence_folders.id", ondelete="SET NULL"), nullable=True),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("description", sa.String(2000), nullable=True),
            sa.Column("tags", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("latest_version_id", sa.Integer(), nullable=True),
        )
        op.create_index("ix_evidence_files_organization_id", "evidence_files", ["organization_id"])
        op.create_index("ix_evidence_files_engagement_id", "evidence_files", ["engagement_id"])
        op.create_index("ix_evidence_files_folder_id", "evidence_files", ["folder_id"])

    if not _has_table("evidence_versions"):
        op.create_table(
            "evidence_versions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
            sa.Column("evidence_file_id", sa.Integer(), sa.ForeignKey("evidence_files.id", ondelete="CASCADE"), nullable=True),
            sa.Column("version_number", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("storage_key", sa.String(255), nullable=False, unique=True),
            sa.Column("content_sha256", sa.String(64), nullable=False),
            sa.Column("original_filename", sa.String(512), nullable=False),
            sa.Column("media_type", sa.String(150), nullable=False),
            sa.Column("byte_size", sa.Integer(), nullable=False),
            sa.Column("uploader_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("evidence_file_id", "version_number", name="uq_evidence_version_number"),
        )
        op.create_index("ix_evidence_versions_organization_id", "evidence_versions", ["organization_id"])
        op.create_index("ix_evidence_versions_engagement_id", "evidence_versions", ["engagement_id"])
        op.create_index("ix_evidence_versions_evidence_file_id", "evidence_versions", ["evidence_file_id"])
        op.create_index("ix_evidence_versions_content_sha256", "evidence_versions", ["content_sha256"])
        op.create_index("ix_evidence_versions_uploader_id", "evidence_versions", ["uploader_id"])

    if not _has_table("evidence_requests"):
        op.create_table(
            "evidence_requests",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
            sa.Column("folder_id", sa.Integer(), sa.ForeignKey("evidence_folders.id", ondelete="SET NULL"), nullable=True),
            sa.Column("evidence_file_id", sa.Integer(), sa.ForeignKey("evidence_files.id", ondelete="SET NULL"), nullable=True),
            sa.Column("rejected_version_id", sa.Integer(), sa.ForeignKey("evidence_versions.id", ondelete="SET NULL"), nullable=True),
            sa.Column("title", sa.String(255), nullable=False),
            sa.Column("description", sa.String(2000), nullable=True),
            sa.Column("status", sa.String(30), nullable=False, server_default="requested"),
            sa.Column("requested_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("assigned_to_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("due_date", sa.Date(), nullable=True),
            sa.Column("rejection_note", sa.String(2000), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.CheckConstraint("status IN ('requested', 'uploaded', 'under_review', 'accepted', 'rejected', 'resubmitted')", name="ck_evidence_request_status"),
        )
        op.create_index("ix_evidence_requests_organization_id", "evidence_requests", ["organization_id"])
        op.create_index("ix_evidence_requests_engagement_id", "evidence_requests", ["engagement_id"])
        op.create_index("ix_evidence_requests_folder_id", "evidence_requests", ["folder_id"])
        op.create_index("ix_evidence_requests_evidence_file_id", "evidence_requests", ["evidence_file_id"])
        op.create_index("ix_evidence_requests_rejected_version_id", "evidence_requests", ["rejected_version_id"])
        op.create_index("ix_evidence_requests_status", "evidence_requests", ["status"])

    if not _has_table("evidence_comments"):
        op.create_table(
            "evidence_comments",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
            sa.Column("evidence_file_id", sa.Integer(), sa.ForeignKey("evidence_files.id", ondelete="CASCADE"), nullable=True),
            sa.Column("evidence_request_id", sa.Integer(), sa.ForeignKey("evidence_requests.id", ondelete="CASCADE"), nullable=True),
            sa.Column("author_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("body", sa.String(4000), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_evidence_comments_organization_id", "evidence_comments", ["organization_id"])
        op.create_index("ix_evidence_comments_engagement_id", "evidence_comments", ["engagement_id"])
        op.create_index("ix_evidence_comments_evidence_file_id", "evidence_comments", ["evidence_file_id"])
        op.create_index("ix_evidence_comments_evidence_request_id", "evidence_comments", ["evidence_request_id"])

    if not _has_table("evidence_links"):
        op.create_table(
            "evidence_links",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
            sa.Column("evidence_file_id", sa.Integer(), sa.ForeignKey("evidence_files.id", ondelete="CASCADE"), nullable=False),
            sa.Column("target_type", sa.String(50), nullable=False),
            sa.Column("target_id", sa.Integer(), nullable=False),
            sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("evidence_file_id", "target_type", "target_id", name="uq_evidence_link_target"),
            sa.CheckConstraint("target_type IN ('engagement', 'evidence_request', 'audit_task', 'exception', 'journal_entry')", name="ck_evidence_link_target_type"),
        )
        op.create_index("ix_evidence_links_organization_id", "evidence_links", ["organization_id"])
        op.create_index("ix_evidence_links_engagement_id", "evidence_links", ["engagement_id"])
        op.create_index("ix_evidence_links_evidence_file_id", "evidence_links", ["evidence_file_id"])


def downgrade() -> None:
    raise NotImplementedError("Evidence storage is intentionally irreversible.")


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)
