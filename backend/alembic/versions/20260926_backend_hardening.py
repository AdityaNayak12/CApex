"""Database-level scope and immutability guards for audit records."""

from alembic import op
import sqlalchemy as sa


revision = "20260926_backend_hardening"
down_revision = "20260925_audit_packs"
branch_labels = None
depends_on = None


_LOCKED_CHILD_TABLES = (
    "evidence_folders", "evidence_files", "evidence_versions", "evidence_requests",
    "evidence_comments", "evidence_links", "reconciliations", "control_questionnaires",
    "controls", "control_tests", "control_deficiencies", "review_points",
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("engagements"):
        columns = {item["name"] for item in inspector.get_columns("engagements")}
        if {"period_start", "period_end"}.issubset(columns):
            existing_checks = {item["name"] for item in inspector.get_check_constraints("engagements")}
            if bind.dialect.name != "sqlite" and "ck_engagement_period_order" not in existing_checks:
                op.create_check_constraint("ck_engagement_period_order", "engagements", "period_start IS NULL OR period_end IS NULL OR period_start <= period_end")

    existing = set(inspector.get_table_names()) if hasattr(inspector, "get_table_names") else set()
    if bind.dialect.name == "sqlite":
        if "engagements" in existing:
            op.execute(sa.text("""CREATE TRIGGER IF NOT EXISTS trg_engagements_locked_update BEFORE UPDATE ON engagements FOR EACH ROW WHEN OLD.status = 'locked' BEGIN SELECT RAISE(ABORT, 'locked engagement cannot be modified'); END"""))
            op.execute(sa.text("""CREATE TRIGGER IF NOT EXISTS trg_engagements_locked_delete BEFORE DELETE ON engagements FOR EACH ROW WHEN OLD.status = 'locked' BEGIN SELECT RAISE(ABORT, 'locked engagement cannot be modified'); END"""))
        if "audit_activities" in existing:
            op.execute(sa.text("""CREATE TRIGGER IF NOT EXISTS trg_audit_activities_no_update BEFORE UPDATE ON audit_activities BEGIN SELECT RAISE(ABORT, 'audit activity rows are immutable'); END"""))
            op.execute(sa.text("""CREATE TRIGGER IF NOT EXISTS trg_audit_activities_no_delete BEFORE DELETE ON audit_activities BEGIN SELECT RAISE(ABORT, 'audit activity rows are immutable'); END"""))
        for table in _LOCKED_CHILD_TABLES:
            if table not in existing:
                continue
            op.execute(sa.text(f"""CREATE TRIGGER IF NOT EXISTS trg_{table}_locked_update BEFORE UPDATE ON {table} FOR EACH ROW WHEN EXISTS (SELECT 1 FROM engagements e WHERE e.id = OLD.engagement_id AND e.status = 'locked') BEGIN SELECT RAISE(ABORT, 'locked engagement cannot be modified'); END"""))
            op.execute(sa.text(f"""CREATE TRIGGER IF NOT EXISTS trg_{table}_locked_delete BEFORE DELETE ON {table} FOR EACH ROW WHEN EXISTS (SELECT 1 FROM engagements e WHERE e.id = OLD.engagement_id AND e.status = 'locked') BEGIN SELECT RAISE(ABORT, 'locked engagement cannot be modified'); END"""))
            op.execute(sa.text(f"""CREATE TRIGGER IF NOT EXISTS trg_{table}_locked_insert BEFORE INSERT ON {table} FOR EACH ROW WHEN EXISTS (SELECT 1 FROM engagements e WHERE e.id = NEW.engagement_id AND e.status = 'locked') BEGIN SELECT RAISE(ABORT, 'locked engagement cannot be modified'); END"""))
    elif bind.dialect.name == "postgresql":
        op.execute(sa.text("""
            CREATE OR REPLACE FUNCTION locked_engagement_row_guard() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN IF OLD.status = 'locked' THEN RAISE EXCEPTION 'locked engagement cannot be modified'; END IF; RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END; END; $$
        """))
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_engagements_locked_update ON engagements"))
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_engagements_locked_delete ON engagements"))
        op.execute(sa.text("CREATE TRIGGER trg_engagements_locked_update BEFORE UPDATE ON engagements FOR EACH ROW EXECUTE FUNCTION locked_engagement_row_guard()"))
        op.execute(sa.text("CREATE TRIGGER trg_engagements_locked_delete BEFORE DELETE ON engagements FOR EACH ROW EXECUTE FUNCTION locked_engagement_row_guard()"))
        op.execute(sa.text("""
            CREATE OR REPLACE FUNCTION audit_activity_immutable_guard() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'audit activity rows are immutable'; END; $$
        """))
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_audit_activities_no_update ON audit_activities"))
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_audit_activities_no_delete ON audit_activities"))
        op.execute(sa.text("CREATE TRIGGER trg_audit_activities_no_update BEFORE UPDATE ON audit_activities FOR EACH ROW EXECUTE FUNCTION audit_activity_immutable_guard()"))
        op.execute(sa.text("CREATE TRIGGER trg_audit_activities_no_delete BEFORE DELETE ON audit_activities FOR EACH ROW EXECUTE FUNCTION audit_activity_immutable_guard()"))
        op.execute(sa.text("""
            CREATE OR REPLACE FUNCTION locked_engagement_child_guard() RETURNS trigger LANGUAGE plpgsql AS $$
            DECLARE scoped_engagement INTEGER;
            BEGIN
                scoped_engagement := CASE WHEN TG_OP = 'DELETE' THEN OLD.engagement_id ELSE NEW.engagement_id END;
                IF EXISTS (SELECT 1 FROM engagements e WHERE e.id = scoped_engagement AND e.status = 'locked') THEN
                    RAISE EXCEPTION 'locked engagement cannot be modified';
                END IF;
                RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
            END; $$
        """))
        for table in _LOCKED_CHILD_TABLES:
            op.execute(sa.text(f"DROP TRIGGER IF EXISTS trg_{table}_locked_guard ON {table}"))
            op.execute(sa.text(f"CREATE TRIGGER trg_{table}_locked_guard BEFORE INSERT OR UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION locked_engagement_child_guard()"))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_engagements_locked_update"))
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_engagements_locked_delete"))
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_audit_activities_no_update"))
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_audit_activities_no_delete"))
        for table in _LOCKED_CHILD_TABLES:
            for suffix in ("update", "delete", "insert"):
                op.execute(sa.text(f"DROP TRIGGER IF EXISTS trg_{table}_locked_{suffix}"))
    elif bind.dialect.name == "postgresql":
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_engagements_locked_update ON engagements"))
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_engagements_locked_delete ON engagements"))
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_audit_activities_no_update ON audit_activities"))
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_audit_activities_no_delete ON audit_activities"))
        for table in _LOCKED_CHILD_TABLES:
            op.execute(sa.text(f"DROP TRIGGER IF EXISTS trg_{table}_locked_guard ON {table}"))
        op.execute(sa.text("DROP FUNCTION IF EXISTS audit_activity_immutable_guard()"))
        op.execute(sa.text("DROP FUNCTION IF EXISTS locked_engagement_row_guard()"))
        op.execute(sa.text("DROP FUNCTION IF EXISTS locked_engagement_child_guard()"))
    if bind.dialect.name != "sqlite":
        op.drop_constraint("ck_engagement_period_order", "engagements", type_="check")
