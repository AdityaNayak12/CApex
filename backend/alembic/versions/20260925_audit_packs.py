"""Add versioned final audit pack snapshots."""

from alembic import op
import sqlalchemy as sa


revision = "20260925_audit_packs"
down_revision = "20260924_controls_review"
branch_labels = None
depends_on = None


def _create_pack_guards(bind) -> None:
    if bind.dialect.name == "sqlite":
        op.execute(sa.text("CREATE TABLE IF NOT EXISTS audit_pack_transition_tokens (pack_id INTEGER PRIMARY KEY, transition VARCHAR(32) NOT NULL)"))
        op.execute(sa.text("""
            CREATE TRIGGER IF NOT EXISTS trg_audit_packs_insert_scope
            BEFORE INSERT ON audit_packs
            FOR EACH ROW
            WHEN NOT EXISTS (
                SELECT 1 FROM engagements e
                WHERE e.id = NEW.engagement_id
                AND e.organization_id = NEW.organization_id
                AND e.entity_id = NEW.entity_id
            )
            BEGIN
                SELECT RAISE(ABORT, 'audit pack is outside the engagement scope');
            END
        """))
        op.execute(sa.text("""
            CREATE TRIGGER IF NOT EXISTS trg_audit_packs_insert_guard
            BEFORE INSERT ON audit_packs
            FOR EACH ROW
            WHEN NEW.status IN ('approved', 'issued', 'locked')
            BEGIN
                SELECT RAISE(ABORT, 'protected audit packs must be created through the draft service flow');
            END
        """))
        op.execute(sa.text("""
            CREATE TRIGGER IF NOT EXISTS trg_audit_packs_delete_guard
            BEFORE DELETE ON audit_packs
            FOR EACH ROW
            WHEN OLD.status IN ('approved', 'issued', 'locked')
            BEGIN
                SELECT RAISE(ABORT, 'approved, issued, or locked audit packs are immutable');
            END
        """))
        op.execute(sa.text("""
            CREATE TRIGGER IF NOT EXISTS trg_audit_packs_update_scope
            BEFORE UPDATE ON audit_packs
            FOR EACH ROW
            WHEN NOT EXISTS (
                SELECT 1 FROM engagements e
                WHERE e.id = NEW.engagement_id
                AND e.organization_id = NEW.organization_id
                AND e.entity_id = NEW.entity_id
            )
            BEGIN
                SELECT RAISE(ABORT, 'audit pack is outside the engagement scope');
            END
        """))
        op.execute(sa.text("""
            CREATE TRIGGER IF NOT EXISTS trg_audit_packs_update_guard
            BEFORE UPDATE ON audit_packs
            FOR EACH ROW
            WHEN (
                OLD.status IN ('approved', 'issued', 'locked')
                OR (OLD.status = 'draft' AND NEW.status <> 'draft')
            ) AND NOT EXISTS (
                SELECT 1 FROM audit_pack_transition_tokens t
                WHERE t.pack_id = OLD.id
                AND t.transition = OLD.status || '->' || NEW.status
            )
            BEGIN
                SELECT RAISE(ABORT, 'audit pack transition is not sanctioned');
            END
        """))
        op.execute(sa.text("""
            CREATE TRIGGER IF NOT EXISTS trg_audit_packs_transition_token
            AFTER UPDATE ON audit_packs
            FOR EACH ROW
            WHEN EXISTS (
                SELECT 1 FROM audit_pack_transition_tokens t
                WHERE t.pack_id = OLD.id
                AND t.transition = OLD.status || '->' || NEW.status
            )
            BEGIN
                DELETE FROM audit_pack_transition_tokens WHERE pack_id = OLD.id;
            END
        """))
    elif bind.dialect.name == "postgresql":
        op.execute(sa.text("CREATE TABLE IF NOT EXISTS audit_pack_transition_tokens (pack_id INTEGER PRIMARY KEY, transition VARCHAR(32) NOT NULL)"))
        op.execute(sa.text("""
            CREATE OR REPLACE FUNCTION audit_pack_immutability_guard() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN
                IF TG_OP = 'INSERT' THEN
                    IF NOT EXISTS (SELECT 1 FROM engagements e WHERE e.id = NEW.engagement_id AND e.organization_id = NEW.organization_id AND e.entity_id = NEW.entity_id) THEN
                        RAISE EXCEPTION 'audit pack is outside the engagement scope';
                    END IF;
                    IF NEW.status IN ('approved', 'issued', 'locked') THEN
                        RAISE EXCEPTION 'protected audit packs must be created through the draft service flow';
                    END IF;
                    RETURN NEW;
                END IF;
                IF TG_OP = 'DELETE' THEN
                    IF OLD.status IN ('approved', 'issued', 'locked') THEN
                        RAISE EXCEPTION 'approved, issued, or locked audit packs are immutable';
                    END IF;
                    RETURN OLD;
                END IF;
                IF TG_OP = 'UPDATE' AND NOT EXISTS (SELECT 1 FROM engagements e WHERE e.id = NEW.engagement_id AND e.organization_id = NEW.organization_id AND e.entity_id = NEW.entity_id) THEN
                    RAISE EXCEPTION 'audit pack is outside the engagement scope';
                END IF;
                IF TG_OP = 'UPDATE' AND (OLD.status IN ('approved', 'issued', 'locked') OR (OLD.status = 'draft' AND NEW.status <> 'draft')) AND NOT EXISTS (
                    SELECT 1 FROM audit_pack_transition_tokens t WHERE t.pack_id = OLD.id AND t.transition = OLD.status || '->' || NEW.status
                ) THEN
                    RAISE EXCEPTION 'audit pack transition is not sanctioned';
                END IF;
                IF TG_OP = 'UPDATE' AND EXISTS (
                    SELECT 1 FROM audit_pack_transition_tokens t WHERE t.pack_id = OLD.id AND t.transition = OLD.status || '->' || NEW.status
                ) THEN
                    DELETE FROM audit_pack_transition_tokens WHERE pack_id = OLD.id;
                END IF;
                RETURN NEW;
            END;
            $$
        """))
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_audit_packs_guard ON audit_packs"))
        op.execute(sa.text("""
            CREATE TRIGGER trg_audit_packs_guard
            BEFORE INSERT OR UPDATE OR DELETE ON audit_packs
            FOR EACH ROW EXECUTE FUNCTION audit_pack_immutability_guard()
        """))


def _drop_pack_guards(bind) -> None:
    if bind.dialect.name == "sqlite":
        for name in ("trg_audit_packs_insert_scope", "trg_audit_packs_insert_guard", "trg_audit_packs_delete_guard", "trg_audit_packs_update_scope", "trg_audit_packs_update_guard", "trg_audit_packs_transition_token"):
            op.execute(sa.text(f"DROP TRIGGER IF EXISTS {name}"))
        op.execute(sa.text("DROP TABLE IF EXISTS audit_pack_transition_tokens"))
    elif bind.dialect.name == "postgresql":
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_audit_packs_guard ON audit_packs"))
        op.execute(sa.text("DROP TABLE IF EXISTS audit_pack_transition_tokens"))
        op.execute(sa.text("DROP FUNCTION IF EXISTS audit_pack_immutability_guard()"))


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("exceptions") and "engagement_id" not in {column["name"] for column in inspector.get_columns("exceptions")}:
        with op.batch_alter_table("exceptions") as batch:
            batch.add_column(sa.Column("engagement_id", sa.Integer(), sa.ForeignKey("engagements.id", name="fk_exceptions_engagement_id_engagements", ondelete="SET NULL"), nullable=True))
    inspector = sa.inspect(bind)
    if inspector.has_table("exceptions") and "engagement_id" in {column["name"] for column in inspector.get_columns("exceptions")}:
        op.execute(sa.text(
            "UPDATE exceptions SET engagement_id = ("
            "SELECT MIN(e.id) FROM engagements e "
            "WHERE e.entity_id = exceptions.entity_id "
            "AND (e.period_start = exceptions.period_start OR (e.period_start IS NULL AND exceptions.period_start IS NULL)) "
            "AND (e.period_end = exceptions.period_end OR (e.period_end IS NULL AND exceptions.period_end IS NULL))"
            ") WHERE engagement_id IS NULL AND ("
            "SELECT COUNT(*) FROM engagements e "
            "WHERE e.entity_id = exceptions.entity_id "
            "AND (e.period_start = exceptions.period_start OR (e.period_start IS NULL AND exceptions.period_start IS NULL)) "
            "AND (e.period_end = exceptions.period_end OR (e.period_end IS NULL AND exceptions.period_end IS NULL))"
            ") = 1"
        ))
        inspector = sa.inspect(bind)
    if inspector.has_table("exceptions") and "engagement_id" in {column["name"] for column in inspector.get_columns("exceptions") }:
        foreign_keys = inspector.get_foreign_keys("exceptions")
        has_engagement_fk = any(
            fk.get("referred_table") == "engagements" and fk.get("constrained_columns") == ["engagement_id"]
            for fk in foreign_keys
        )
        if not has_engagement_fk:
            if bind.dialect.name == "sqlite":
                with op.batch_alter_table("exceptions", recreate="always") as batch:
                    batch.create_foreign_key("fk_exceptions_engagement_id_engagements", "engagements", ["engagement_id"], ["id"], ondelete="SET NULL")
            else:
                op.create_foreign_key("fk_exceptions_engagement_id_engagements", "exceptions", "engagements", ["engagement_id"], ["id"], ondelete="SET NULL")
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
    _create_pack_guards(bind)


def downgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("audit_packs"):
        _drop_pack_guards(bind)
        op.drop_table("audit_packs")
    inspector = sa.inspect(bind)
    if inspector.has_table("exceptions") and "engagement_id" in {column["name"] for column in inspector.get_columns("exceptions")}:
        if "ix_exceptions_engagement_id" in {item["name"] for item in inspector.get_indexes("exceptions")}:
            op.drop_index("ix_exceptions_engagement_id", table_name="exceptions")
        with op.batch_alter_table("exceptions") as batch:
            batch.drop_column("engagement_id")
