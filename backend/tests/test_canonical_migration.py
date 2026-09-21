import os
import sqlite3
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.audit import controls, evidence, packs, planning, reconciliations, workpapers  # noqa: F401
from app.db.base import Base
from app.db.models import AuditException, Entity, Organization


BACKEND_DIR = Path(__file__).resolve().parents[1]


def _create_legacy_schema(db_path: Path, canonical_table: str | None = None, populated: bool = False) -> None:
    connection = sqlite3.connect(db_path)
    connection.executescript(
        """
        CREATE TABLE organizations (id INTEGER PRIMARY KEY, name VARCHAR(255) NOT NULL);
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            organization_id INTEGER NOT NULL,
            email VARCHAR(255) NOT NULL,
            hashed_password VARCHAR(255),
            created_at DATETIME NOT NULL
        );
        CREATE TABLE entities (
            id INTEGER PRIMARY KEY,
            organization_id INTEGER NOT NULL,
            name VARCHAR(255) NOT NULL,
            materiality_threshold NUMERIC(15, 2) NOT NULL
        );
        CREATE TABLE financial_periods (
            id INTEGER PRIMARY KEY,
            entity_id INTEGER NOT NULL,
            period_start DATE NOT NULL,
            period_end DATE NOT NULL,
            source VARCHAR(50) NOT NULL
        );
        CREATE TABLE import_batches (
            id INTEGER PRIMARY KEY,
            entity_id INTEGER NOT NULL,
            financial_period_id INTEGER NOT NULL,
            uploaded_by_user_id INTEGER,
            source VARCHAR(50) NOT NULL,
            original_filename VARCHAR(512) NOT NULL,
            content_sha256 VARCHAR(64) NOT NULL,
            parser_version VARCHAR(50) NOT NULL,
            status VARCHAR(30) NOT NULL,
            validation_report JSON NOT NULL,
            created_at DATETIME NOT NULL
        );
        CREATE TABLE ledger_accounts (
            id INTEGER PRIMARY KEY,
            entity_id INTEGER NOT NULL,
            name VARCHAR(255) NOT NULL,
            group_name VARCHAR(255) NOT NULL,
            normal_balance VARCHAR(10) NOT NULL
        );
        CREATE TABLE scrutiny_runs (
            id INTEGER PRIMARY KEY,
            entity_id INTEGER NOT NULL,
            financial_period_id INTEGER NOT NULL,
            import_batch_id INTEGER,
            triggered_by_user_id INTEGER,
            rule_set_version VARCHAR(50) NOT NULL,
            status VARCHAR(30) NOT NULL,
            summary JSON NOT NULL,
            started_at DATETIME NOT NULL,
            completed_at DATETIME
        );
        CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY);
        INSERT INTO organizations VALUES (1, 'Test Org');
        INSERT INTO entities VALUES (1, 1, 'Test Entity', 100);
        INSERT INTO financial_periods VALUES (1, 1, '2025-04-01', '2026-03-31', 'gl_upload');
        INSERT INTO ledger_accounts VALUES (1, 1, 'Cash', 'Cash-in-hand', 'debit');
        INSERT INTO import_batches VALUES (
            1, 1, 1, NULL, 'gl_upload', 'legacy.xlsx',
            'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
            '1', 'ACTIVE', '{}', '2026-01-01 00:00:00'
        );
        INSERT INTO scrutiny_runs VALUES (
            1, 1, 1, 1, NULL, '1', 'COMPLETED', '{}', '2026-01-01 00:00:00', NULL
        );
        INSERT INTO alembic_version VALUES ('20260825_manufacturing_profile');
        """
    )

    if canonical_table:
        if canonical_table == "journal_entries":
            connection.execute("CREATE TABLE journal_entries (id INTEGER PRIMARY KEY)")
        elif canonical_table == "journal_lines":
            connection.execute("CREATE TABLE journal_lines (id INTEGER PRIMARY KEY)")
        elif canonical_table == "balance_checkpoints":
            connection.execute("CREATE TABLE balance_checkpoints (id INTEGER PRIMARY KEY)")
        else:
            raise AssertionError(f"Unknown canonical table: {canonical_table}")
        if populated:
            connection.execute(f"INSERT INTO {canonical_table} (id) VALUES (1)")

    connection.commit()
    connection.close()


def _create_populated_canonical_tables(db_path: Path) -> None:
    connection = sqlite3.connect(db_path)
    connection.executescript(
        """
        CREATE TABLE journal_entries (
            id INTEGER PRIMARY KEY,
            import_batch_id INTEGER NOT NULL,
            entity_id INTEGER NOT NULL,
            source_document_id VARCHAR(255) NOT NULL,
            posting_date DATE NOT NULL,
            document_date DATE,
            document_type VARCHAR(100),
            narration VARCHAR(1000)
        );
        CREATE TABLE journal_lines (
            id INTEGER PRIMARY KEY,
            journal_entry_id INTEGER NOT NULL,
            ledger_account_id INTEGER NOT NULL,
            source_row_number INTEGER NOT NULL,
            amount NUMERIC(20, 2) NOT NULL,
            side VARCHAR(10) NOT NULL,
            posting_key VARCHAR(20),
            quantity NUMERIC(20, 4),
            currency VARCHAR(10),
            reference VARCHAR(255),
            clearing_document VARCHAR(255),
            profit_center VARCHAR(255),
            cost_center VARCHAR(255),
            text VARCHAR(1000),
            supplier VARCHAR(255),
            wbs VARCHAR(255),
            purchasing_document VARCHAR(255),
            customer VARCHAR(255),
            dimensions JSON NOT NULL,
            source_metadata JSON NOT NULL
        );
        CREATE TABLE balance_checkpoints (
            id INTEGER PRIMARY KEY,
            import_batch_id INTEGER NOT NULL,
            entity_id INTEGER NOT NULL,
            ledger_account_id INTEGER NOT NULL,
            balance_date DATE NOT NULL,
            balance NUMERIC(20, 2) NOT NULL,
            currency VARCHAR(10),
            source_metadata JSON NOT NULL
        );
        INSERT INTO journal_entries VALUES (1, 1, 1, 'DOC-1', '2025-04-01', NULL, 'SA', 'Test');
        INSERT INTO journal_lines VALUES (1, 1, 1, 2, 100, 'debit', '40', NULL, 'INR', NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, '{}', '{}');
        INSERT INTO balance_checkpoints VALUES (1, 1, 1, 1, '2025-03-31', 100, 'INR', '{}');
        """
    )
    connection.commit()
    connection.close()


def _run_upgrade(db_path: Path) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["DATABASE_URL"] = f"sqlite:///{db_path}"
    environment["PYTHONPATH"] = str(BACKEND_DIR)
    return subprocess.run(
        [str(Path(sys.executable).with_name("alembic")), "upgrade", "head"],
        cwd=BACKEND_DIR,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )


def _create_current_schema_with_unscoped_exception(db_path: Path) -> int:
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        organization = Organization(name="Current Schema Firm")
        session.add(organization)
        session.flush()
        entity = Entity(organization_id=organization.id, name="Current Schema Client", materiality_threshold=100)
        session.add(entity)
        session.flush()
        engagement = planning.Engagement(organization_id=organization.id, entity_id=entity.id, name="FY25", period_start=date(2025, 4, 1), period_end=date(2026, 3, 31))
        session.add(engagement)
        session.flush()
        session.add(AuditException(entity_id=entity.id, engagement_id=None, period_start=engagement.period_start, period_end=engagement.period_end, rule_name="LEGACY", severity="warning", message="legacy"))
        session.commit()
        engagement_id = engagement.id
    engine.dispose()
    connection = sqlite3.connect(db_path)
    try:
        connection.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)")
        connection.execute("INSERT INTO alembic_version VALUES ('20260924_controls_review')")
        connection.commit()
    finally:
        connection.close()
    return engagement_id


def test_audit_pack_migration_backfills_preexisting_model_column(tmp_path: Path):
    db_path = tmp_path / "current-schema-backfill.db"
    engagement_id = _create_current_schema_with_unscoped_exception(db_path)

    result = _run_upgrade(db_path)

    assert result.returncode == 0, result.stdout + result.stderr
    connection = sqlite3.connect(db_path)
    try:
        assert connection.execute("SELECT engagement_id FROM exceptions").fetchone()[0] == engagement_id
        trigger_names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")}
        exception_indexes = {row[1] for row in connection.execute("PRAGMA index_list(exceptions)")}
        exception_foreign_keys = {(row[3], row[2], row[6]) for row in connection.execute("PRAGMA foreign_key_list(exceptions)")}
    finally:
        connection.close()
    assert "trg_audit_packs_update_guard" in trigger_names
    assert "ix_exceptions_engagement_id" in exception_indexes
    assert ("engagement_id", "engagements", "SET NULL") in exception_foreign_keys


def test_audit_pack_migration_leaves_ambiguous_preexisting_rows_unscoped(tmp_path: Path):
    db_path = tmp_path / "ambiguous-current-schema.db"
    _create_current_schema_with_unscoped_exception(db_path)
    connection = sqlite3.connect(db_path)
    try:
        connection.execute(
            "INSERT INTO engagements (organization_id, entity_id, name, period_start, period_end, scope, letter_metadata, status, partner_review_state, created_at, updated_at) "
            "VALUES (1, 1, 'FY25 duplicate', '2025-04-01', '2026-03-31', '{}', '{}', 'draft', 'not_started', '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
        )
        connection.commit()
    finally:
        connection.close()

    result = _run_upgrade(db_path)

    assert result.returncode == 0, result.stdout + result.stderr
    connection = sqlite3.connect(db_path)
    try:
        assert connection.execute("SELECT engagement_id FROM exceptions").fetchone()[0] is None
    finally:
        connection.close()


def test_audit_pack_database_guards_enforce_scope_and_sanctioned_transitions(tmp_path: Path):
    db_path = tmp_path / "audit-pack-guards.db"
    engagement_id = _create_current_schema_with_unscoped_exception(db_path)
    result = _run_upgrade(db_path)
    assert result.returncode == 0, result.stdout + result.stderr

    connection = sqlite3.connect(db_path)
    try:
        connection.execute("INSERT INTO organizations (id, name) VALUES (2, 'Other Org')")
        connection.execute("INSERT INTO entities (id, organization_id, name, materiality_threshold) VALUES (2, 2, 'Other Entity', 100)")
        with pytest.raises(sqlite3.IntegrityError, match="scope"):
            connection.execute(
                "INSERT INTO audit_packs (organization_id, engagement_id, entity_id, manifest_sha256) VALUES (2, ?, 2, ?)" ,
                (engagement_id, "0" * 64),
            )
        connection.execute(
            "INSERT INTO audit_packs (organization_id, engagement_id, entity_id, manifest_sha256) VALUES (1, ?, 1, ?)",
            (engagement_id, "0" * 64),
        )
        pack_id = connection.execute("SELECT id FROM audit_packs").fetchone()[0]
        with pytest.raises(sqlite3.IntegrityError, match="sanctioned"):
            connection.execute(
                "UPDATE audit_packs SET status='approved', partner_approved_by_user_id=1, partner_approved_at='2026-01-01 00:00:00' WHERE id=?",
                (pack_id,),
            )
        connection.execute(
            "INSERT INTO audit_pack_transition_tokens (pack_id, transition) VALUES (?, 'draft->approved')",
            (pack_id,),
        )
        connection.execute(
            "UPDATE audit_packs SET status='approved', partner_approved_by_user_id=1, partner_approved_at='2026-01-01 00:00:00' WHERE id=?",
            (pack_id,),
        )
        with pytest.raises(sqlite3.IntegrityError, match="immutable|sanctioned"):
            connection.execute("UPDATE audit_packs SET manifest_sha256=? WHERE id=?", ("f" * 64, pack_id))
    finally:
        connection.rollback()
        connection.close()


@pytest.mark.parametrize("canonical_table", ["journal_entries", "journal_lines", "balance_checkpoints"])
def test_migration_rejects_populated_partial_canonical_tables(tmp_path: Path, canonical_table: str):
    db_path = tmp_path / f"{canonical_table}.db"
    _create_legacy_schema(db_path, canonical_table=canonical_table, populated=True)

    result = _run_upgrade(db_path)

    assert result.returncode != 0
    assert f"Cannot add required column" in result.stderr
    assert canonical_table in result.stderr


def test_migration_repairs_foreign_keys_on_existing_canonical_tables(tmp_path: Path):
    db_path = tmp_path / "foreign-keys.db"
    _create_legacy_schema(db_path)
    _create_populated_canonical_tables(db_path)

    result = _run_upgrade(db_path)

    assert result.returncode == 0, result.stdout + result.stderr
    connection = sqlite3.connect(db_path)
    try:
        foreign_keys = {
            table: {(row[3], row[2], row[6]) for row in connection.execute(f"PRAGMA foreign_key_list({table})")}
            for table in ("journal_entries", "journal_lines", "balance_checkpoints")
        }
    finally:
        connection.close()

    assert foreign_keys["journal_entries"] == {
        ("import_batch_id", "import_batches", "CASCADE"),
        ("entity_id", "entities", "CASCADE"),
    }
    assert foreign_keys["journal_lines"] == {
        ("journal_entry_id", "journal_entries", "CASCADE"),
        ("ledger_account_id", "ledger_accounts", "RESTRICT"),
    }
    assert foreign_keys["balance_checkpoints"] == {
        ("import_batch_id", "import_batches", "CASCADE"),
        ("entity_id", "entities", "CASCADE"),
        ("ledger_account_id", "ledger_accounts", "RESTRICT"),
    }


def test_migration_adds_entity_scoped_import_hash_constraint(tmp_path: Path):
    db_path = tmp_path / "import-hash-constraint.db"
    _create_legacy_schema(db_path)

    result = _run_upgrade(db_path)

    assert result.returncode == 0, result.stdout + result.stderr
    connection = sqlite3.connect(db_path)
    try:
        unique_indexes = [
            row[1]
            for row in connection.execute("PRAGMA index_list(import_batches)")
            if row[2]
        ]
        unique_columns = [
            [column[2] for column in connection.execute(f"PRAGMA index_info('{index_name}')")]
            for index_name in unique_indexes
        ]
    finally:
        connection.close()

    assert ["entity_id", "content_sha256"] in unique_columns


def test_migration_adds_google_identity_columns(tmp_path: Path):
    db_path = tmp_path / "google-auth-hardening.db"
    _create_legacy_schema(db_path)

    result = _run_upgrade(db_path)

    assert result.returncode == 0, result.stdout + result.stderr
    connection = sqlite3.connect(db_path)
    try:
        user_columns = {row[1] for row in connection.execute("PRAGMA table_info(users)")}
        google_indexes = [
            row
            for row in connection.execute("PRAGMA index_list(users)")
            if row[1] == "ix_users_google_sub"
        ]
        google_index_columns = [
            row[2] for row in connection.execute("PRAGMA index_info('ix_users_google_sub')")
        ]
    finally:
        connection.close()

    assert {"google_sub", "email_verified"} <= user_columns
    assert google_indexes and google_indexes[0][2] == 1
    assert google_index_columns == ["google_sub"]


def test_migration_adds_constrained_user_roles(tmp_path: Path):
    db_path = tmp_path / "user-roles.db"
    _create_legacy_schema(db_path)

    result = _run_upgrade(db_path)

    assert result.returncode == 0, result.stdout + result.stderr
    connection = sqlite3.connect(db_path)
    try:
        user_columns = {row[1] for row in connection.execute("PRAGMA table_info(users)")}
        user_sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'users'"
        ).fetchone()[0]
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO users (id, organization_id, email, role, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (2, 1, "invalid@example.com", "auditor", "2026-01-01 00:00:00"),
            )
    finally:
        connection.close()

    assert "role" in user_columns
    assert "ck_users_role" in user_sql


def test_migration_preserves_duplicate_import_hashes_and_skips_constraint(tmp_path: Path):
    db_path = tmp_path / "duplicate-import-hashes.db"
    _create_legacy_schema(db_path)

    legacy_import_batch_columns = (
        "id",
        "entity_id",
        "financial_period_id",
        "uploaded_by_user_id",
        "source",
        "original_filename",
        "content_sha256",
        "parser_version",
        "status",
        "validation_report",
        "created_at",
    )
    legacy_import_batch_query = (
        f"SELECT {', '.join(legacy_import_batch_columns)} FROM import_batches ORDER BY id"
    )

    connection = sqlite3.connect(db_path)
    try:
        connection.execute(
            """
            INSERT INTO import_batches (
                id, entity_id, financial_period_id, uploaded_by_user_id, source,
                original_filename, content_sha256, parser_version, status,
                validation_report, created_at
            )
            SELECT 2, entity_id, financial_period_id, uploaded_by_user_id, source,
                   original_filename, content_sha256, parser_version, 'SUPERSEDED',
                   validation_report, created_at
            FROM import_batches
            WHERE id = 1
            """
        )
        connection.commit()
        legacy_import_batch_rows = connection.execute(legacy_import_batch_query).fetchall()
    finally:
        connection.close()

    result = _run_upgrade(db_path)

    assert result.returncode == 0, result.stdout + result.stderr
    connection = sqlite3.connect(db_path)
    try:
        import_batch_columns = {row[1] for row in connection.execute("PRAGMA table_info(import_batches)")}
        scrutiny_run_columns = {row[1] for row in connection.execute("PRAGMA table_info(scrutiny_runs)")}
        import_batch_rows = connection.execute(legacy_import_batch_query).fetchall()
        unique_indexes = [
            row[1]
            for row in connection.execute("PRAGMA index_list(import_batches)")
            if row[2]
        ]
        unique_columns = [
            [column[2] for column in connection.execute(f"PRAGMA index_info('{index_name}')")]
            for index_name in unique_indexes
        ]
    finally:
        connection.close()

    assert {
        "kind",
        "raw_source_bytes",
        "coverage_start",
        "coverage_end",
        "source_family",
        "source_metadata",
    } <= import_batch_columns
    assert {"dataset_fingerprint", "source_batch_ids"} <= scrutiny_run_columns
    assert import_batch_rows == legacy_import_batch_rows
    assert ["entity_id", "content_sha256"] not in unique_columns
