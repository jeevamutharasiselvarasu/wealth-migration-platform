import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

DB_PATH = Path("App_Data/controlplane.db")

try:  # PostgreSQL is optional: it is used only when DATABASE_URL is set.
    import psycopg
    IntegrityError = (sqlite3.IntegrityError, psycopg.errors.IntegrityError)
except ImportError:  # pragma: no cover
    IntegrityError = (sqlite3.IntegrityError,)


def database_url() -> str:
    return os.getenv("DATABASE_URL", "").strip()


def database_kind() -> str:
    """sqlite (no DATABASE_URL), mssql (Azure SQL: the Data Migration database, schema dm_app) or postgresql."""
    url = database_url()
    if not url:
        return "sqlite"
    return "mssql" if url.split(":", 1)[0].lower() in ("mssql", "sqlserver") else "postgresql"


def using_postgres() -> bool:
    """True when a server database holds the platform's data (PostgreSQL or Azure SQL): file bytes and artifacts are stored in it."""
    return bool(database_url())


def get_db_connection():
    """Connection to the control-plane database: PostgreSQL when DATABASE_URL is set, otherwise the local SQLite file.
    Both expose the same small API (execute, cursor, commit, rollback, close; rows readable by index or name)."""
    if database_kind() == "mssql":
        from control_plane import mssql_compat
        return mssql_compat.connect(database_url())
    if using_postgres():
        from control_plane import pg_compat
        return pg_compat.connect(database_url())
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _is_sqlite(conn) -> bool:
    return isinstance(conn, sqlite3.Connection)


def table_exists(conn, name: str) -> bool:
    if not _is_sqlite(conn):
        schema = "SCHEMA_NAME()" if database_kind() == "mssql" else "current_schema()"
        return conn.execute(f"SELECT 1 FROM information_schema.tables WHERE table_schema = {schema} AND table_name = ?", (name,)).fetchone() is not None
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def table_columns(conn, name: str) -> set:
    if not _is_sqlite(conn):
        schema = "SCHEMA_NAME()" if database_kind() == "mssql" else "current_schema()"
        return {r[0] for r in conn.execute(f"SELECT column_name FROM information_schema.columns WHERE table_schema = {schema} AND table_name = ?", (name,)).fetchall()}
    return {r[1] for r in conn.execute(f"PRAGMA table_info({name})").fetchall()}


def init_db() -> None:
    """Creates control-plane metadata tables using idempotent DDL."""
    conn = get_db_connection()
    cursor = conn.cursor()

    # Systems Inventory
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS systems (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            description TEXT,
            owner TEXT,
            created_utc TEXT NOT NULL
        );
    """)

    # Migrations Boundary
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS migrations (
            id TEXT PRIMARY KEY,
            name TEXT UNIQUE NOT NULL,
            category TEXT,
            description TEXT,
            source_system TEXT,
            target_system TEXT,
            entities_json TEXT,
            template_id TEXT,
            created_by TEXT,
            created_utc TEXT NOT NULL
        );
    """)

    # 1. Migration Run Execution Summaries
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS migration_runs (
            run_id TEXT PRIMARY KEY,
            migration_id TEXT NOT NULL,
            wave_id TEXT NOT NULL,
            entity_name TEXT NOT NULL,
            source_record_count INTEGER,
            mapped_record_count INTEGER,
            confidence_score REAL,
            status TEXT NOT NULL,
            executed_by TEXT NOT NULL,
            executed_utc TEXT NOT NULL
        );
    """)

    # 2. Source File Profiling Metadata
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS source_file_profiles (
            profile_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            entity_name TEXT NOT NULL,
            file_name TEXT NOT NULL,
            row_count INTEGER NOT NULL,
            column_count INTEGER NOT NULL,
            profile_summary_json TEXT NOT NULL,
            created_utc TEXT NOT NULL
        );
    """)

    # 3. Canonical Field Mapping Rules
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS canonical_mappings (
            mapping_id TEXT PRIMARY KEY,
            migration_id TEXT NOT NULL,
            entity_name TEXT NOT NULL,
            source_field TEXT NOT NULL,
            canonical_field TEXT NOT NULL,
            mapping_type TEXT NOT NULL,
            transformation_expression TEXT,
            confidence_score REAL NOT NULL,
            is_confirmed INTEGER DEFAULT 0,
            created_by TEXT NOT NULL,
            updated_utc TEXT NOT NULL
        );
    """)

    # Mapping proposals are persisted as unapproved until a reviewer explicitly approves them.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS mapping_suggestions (
            suggestion_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            migration_id TEXT NOT NULL,
            entity_name TEXT NOT NULL,
            source_field TEXT NOT NULL,
            canonical_field TEXT,
            proposed_rule TEXT,
            confidence_score REAL NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'PENDING',
            reviewer TEXT,
            review_comments TEXT,
            created_utc TEXT NOT NULL,
            reviewed_utc TEXT
        );
    """)

    # 4. Field Lineage Audit Trail
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS field_lineage_audit (
            lineage_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            entity_name TEXT NOT NULL,
            source_column TEXT NOT NULL,
            canonical_column TEXT,
            applied_rule TEXT,
            validation_status TEXT NOT NULL,
            actor TEXT NOT NULL,
            timestamp_utc TEXT NOT NULL
        );
    """)

    # Stage Approvals & Audit Trail
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS approvals (
            id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            artifact_id TEXT,
            stage TEXT NOT NULL,
            decision TEXT NOT NULL,
            reviewer TEXT NOT NULL,
            comments TEXT,
            created_utc TEXT NOT NULL
        );
    """)

    # MCL batch execution metadata; summaries only, never mapped source records.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS mcl_execution_runs (
            mcl_run_id TEXT PRIMARY KEY,
            migration_id TEXT NOT NULL,
            status TEXT NOT NULL,
            entity_summary_json TEXT NOT NULL,
            relationship_summary_json TEXT NOT NULL,
            execution_boundary_json TEXT NOT NULL,
            executed_utc TEXT NOT NULL
        );
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS validation_runs (
            run_id TEXT PRIMARY KEY,
            migration_id TEXT NOT NULL,
            status TEXT NOT NULL,
            results_json TEXT NOT NULL,
            executed_by TEXT NOT NULL,
            executed_utc TEXT NOT NULL
        );
    """)

    # Durable information requests; UI state is a projection of this table.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS mapping_information_requests (
            request_id TEXT PRIMARY KEY,
            migration_id TEXT NOT NULL,
            entity_name TEXT NOT NULL,
            canonical_field TEXT NOT NULL,
            source_file TEXT,
            status TEXT NOT NULL DEFAULT 'OPEN',
            question TEXT NOT NULL,
            requested_by TEXT,
            created_utc TEXT NOT NULL,
            resolved_utc TEXT,
            resolution TEXT,
            response TEXT NOT NULL DEFAULT '',
            UNIQUE (migration_id, entity_name, canonical_field)
        );
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS canonical_change_requests (
            request_id TEXT PRIMARY KEY,
            migration_id TEXT NOT NULL,
            entity_name TEXT NOT NULL,
            canonical_field TEXT NOT NULL,
            change_type TEXT NOT NULL,
            proposed_change TEXT NOT NULL,
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'OPEN',
            requested_by TEXT NOT NULL,
            created_utc TEXT NOT NULL,
            decided_by TEXT,
            decided_utc TEXT,
            decision_note TEXT NOT NULL DEFAULT ''
        );
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_mapping_information_requests_status
        ON mapping_information_requests (migration_id, status, entity_name)
    """)

    if "inference_basis" not in table_columns(conn, "mapping_suggestions"):
        cursor.execute("ALTER TABLE mapping_suggestions ADD COLUMN inference_basis TEXT")

    conn.commit()
    conn.close()