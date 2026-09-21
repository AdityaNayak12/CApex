"""Add versioned final audit pack snapshots."""

from alembic import op
import sqlalchemy as sa


revision = "20260925_audit_packs"
down_revision = "20260924_controls_review"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("exceptions") and "engagement_id" not in {column["name"] for column in inspector.get_columns("exceptions")}:
        with op.batch_alter_table("exceptions") as batch:
            batch.add_column(sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", name="fk_exceptions_engagement_id_engagements", ondelete="SET NULL"), nullable=True))
        op.execute(sa.text(
            "UPDATE exceptions SET engagement_id = ("
            "SELECT MIN(e.id) FROM engagements e "
            "WHERE e.entity_id = exceptions.entity_id "
            "AND e.period_start = exceptions.period_start "
            "AND e.period_end = exceptions.period_end"
            ") WHERE engagement_id IS NULL AND ("
            "SELECT COUNT(*) FROM engagements e "
            "WHERE e.entity_id = exceptions.entity_id "
            "AND e.period_start = exceptions.period_start "
            "AND e.period_end = exceptions.period_end"
            ") = 1"
        ))
        inspector = sa.inspect(bind)
    if inspector.has_table("exceptions") and "ix_exceptions_engagement_id" not in {item["name"] for item in inspector.get_indexes("exceptions")}:
        op.create_index("ix_exceptions_engagement_id", "exceptions", ["engagement_id"])
    if not sa.inspect(bind).has_table("audit_packs"):
        op.create_table(
            "audit_packs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False),
            sa.Column("entity_id", sa.Integer(), sa.ForeignKey("entities.id", ondelete="CASCADE"), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
            sa.Column("completeness_status", sa.String(20), nullable=False, server_default="incomplete"),
            sa.Column("missing_inputs_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("blocking_reasons_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("unresolved_items_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("evidence_index_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("source_dataset_fingerprint", sa.String(64), nullable=True),
            sa.Column("source_references_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("professional_references_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("audit_trail_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("review_status_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("signoff_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("sections_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("manifest_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("manifest_sha256", sa.String(64), nullable=False),
            sa.Column("opinion_type", sa.String(80), nullable=True),
            sa.Column("opinion_metadata_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("sa700_metadata_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("sa705_metadata_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("sa706_metadata_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("udin_metadata_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("partner_approved_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("partner_approved_at", sa.DateTime(), nullable=True),
            sa.Column("issued_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("issued_at", sa.DateTime(), nullable=True),
            sa.Column("locked_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("locked_at", sa.DateTime(), nullable=True),
            sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("engagement_id", "version", name="uq_audit_pack_engagement_version"),
        )
    inspector = sa.inspect(bind)
    indexes = {item["name"] for item in inspector.get_indexes("audit_packs")}
    for name, columns in (
        ("ix_audit_packs_organization_id", ["organization_id"]),
        ("ix_audit_packs_engagement_id", ["engagement_id"]),
        ("ix_audit_packs_entity_id", ["entity_id"]),
        ("ix_audit_packs_status", ["status"]),
        ("ix_audit_packs_completeness_status", ["completeness_status"]),
        ("ix_audit_packs_source_dataset_fingerprint", ["source_dataset_fingerprint"]),
        ("ix_audit_packs_manifest_sha256", ["manifest_sha256"]),
    ):
        if name not in indexes:
            op.create_index(name, "audit_packs", columns)


def downgrade() -> None:
    op.drop_table("audit_packs")
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("exceptions") and "engagement_id" in {column["name"] for column in inspector.get_columns("exceptions")}:
        if "ix_exceptions_engagement_id" in {item["name"] for item in inspector.get_indexes("exceptions")}:
            op.drop_index("ix_exceptions_engagement_id", table_name="exceptions")
        with op.batch_alter_table("exceptions") as batch:
            batch.drop_column("engagement_id")
