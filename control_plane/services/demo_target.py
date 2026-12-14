"""The demo target database (dm_demo): a separate database the approved run is loaded into, then checked.

It is its own database, apart from the app's database that keeps files, proposals and run logs. Locally it is a SQLite file; with
PostgreSQL it is a database named dm_demo on the same server (created if missing). A load replaces the tables: the target
always equals the last loaded run. Nothing here reads secrets; the server address comes from the app's own database setting.
"""
from __future__ import annotations

import os
import re
import sqlite3
from typing import Any, Dict, List
from urllib.parse import urlsplit, urlunsplit

from control_plane import db as cdb

DB_NAME = "dm_demo"
SQL_TYPES = {"string": "TEXT", "date": "DATE", "decimal": "NUMERIC(18,4)", "integer": "INTEGER"}
_IDENT = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,62}")


def _ident(name: str) -> str:
    if not _IDENT.fullmatch(name):
        raise ValueError(f"{name!r} is not a usable table or column name.")
    return name


def kind() -> str:
    k = cdb.database_kind()
    if k == "mssql":
        raise ValueError("The demo target supports the local file and PostgreSQL; this server uses Azure SQL.")
    return k


def _pg_url(create: bool = False) -> str:
    override = os.getenv("DM_DEMO_TARGET_URL", "").strip()
    if override:
        return override
    parts = urlsplit(cdb.database_url())
    return urlunsplit((parts.scheme, parts.netloc, "/" + DB_NAME, "", ""))


def _admin_url() -> str:
    parts = urlsplit(cdb.database_url())
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/postgres", "", ""))


def describe() -> str:
    """Where the target lives, without any login details."""
    if kind() == "sqlite":
        return str(cdb.DB_PATH.with_name(DB_NAME + ".db"))
    u = urlsplit(_pg_url())
    return f"PostgreSQL database {(u.path or '/').lstrip('/')} on {u.hostname}"


def _connect():
    if kind() == "sqlite":
        path = cdb.DB_PATH.with_name(DB_NAME + ".db")
        path.parent.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(path)
        c.row_factory = sqlite3.Row
        return c
    import psycopg
    from psycopg.rows import dict_row
    if not os.getenv("DM_DEMO_TARGET_URL", "").strip():
        with psycopg.connect(_admin_url(), autocommit=True) as admin:
            if not admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (DB_NAME,)).fetchone():
                admin.execute(f'CREATE DATABASE "{DB_NAME}"')
    return psycopg.connect(_pg_url(), row_factory=dict_row)


def _q(conn, sql: str, params: tuple = ()):
    if isinstance(conn, sqlite3.Connection):
        return conn.execute(sql, params)
    return conn.execute(sql.replace("?", "%s"), params)


def _vals(row) -> list:
    """A row's values in order, whether the driver gives a mapping (PostgreSQL) or a tuple-like row (SQLite)."""
    return list(row.values()) if isinstance(row, dict) else list(tuple(row))


def create_sql(schema: Dict[str, Any]) -> List[str]:
    out = []
    for t in schema["tables"]:
        cols = ", ".join(f'{_ident(c["name"])} {SQL_TYPES.get(c.get("type", "string"), "TEXT")}{" NOT NULL" if c.get("required") else ""}' for c in t["columns"])
        out.append(f"CREATE TABLE {_ident(t['name'])} ({cols})")
    return out


def _value(v: Any):
    return None if v is None or str(v).strip() == "" else v


def load(run: Dict[str, Any], schema: Dict[str, Any]) -> Dict[str, Any]:
    """Replace every target table with the run's rows, in one transaction. Returns counts per table."""
    kind()
    conn = _connect()
    try:
        for t in schema["tables"]:
            _q(conn, f"DROP TABLE IF EXISTS {_ident(t['name'])}")
        for ddl in create_sql(schema):
            _q(conn, ddl)
        loaded: Dict[str, int] = {}
        for t in schema["tables"]:
            cols = [_ident(c["name"]) for c in t["columns"]]
            rows = run["tables"].get(t["name"], [])
            sql = f"INSERT INTO {t['name']} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})"
            for r in rows:
                _q(conn, sql, tuple(_value(r.get(c)) for c in cols))
            loaded[t["name"]] = len(rows)
        conn.commit()
        return {"loaded": loaded, "where": describe()}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def placeholders(rules: List[Dict[str, Any]]) -> Dict[tuple, set]:
    """Values the rules write on purpose when there is nothing to point at (for example UNMANAGED for an account with no model)."""
    out: Dict[tuple, set] = {}
    for r in rules:
        for st in r.get("steps", []):
            v = st.get("params", {}).get("default" if st["kind"] == "DEFAULT_IF_BLANK" else "value") if st["kind"] in ("DEFAULT_IF_BLANK", "CONSTANT") else None
            if v not in (None, ""):
                out.setdefault((r["target_table"], r["target_field"]), set()).add(str(v))
    return out


def verify(run: Dict[str, Any], schema: Dict[str, Any], rules: List[Dict[str, Any]] = ()) -> Dict[str, Any]:
    """Read the database back, not the run: row counts, empty required columns, and values that point at a row that is not there."""
    kind()
    conn = _connect()
    checks: List[Dict[str, Any]] = []
    marks = placeholders(list(rules))
    try:
        tables = {t["name"]: t for t in schema["tables"]}
        keys = {}
        for n, t in tables.items():  # a table's first column is its key only when no value repeats there (a holding row repeats its model)
            k = t["columns"][0]["name"]
            try:
                total, distinct = (int(x) for x in _vals(_q(conn, f"SELECT COUNT({_ident(k)}) AS total, COUNT(DISTINCT {k}) AS uniq FROM {_ident(n)}").fetchone()))
            except Exception:
                conn.rollback()
                continue
            if total == distinct:
                keys[n] = k
        for name, t in tables.items():
            try:
                n = int(_vals(_q(conn, f"SELECT COUNT(*) AS n FROM {_ident(name)}").fetchone())[0])
            except Exception:
                conn.rollback()
                checks.append({"table": name, "check": "Rows", "expected": run["counts"].get(name, 0), "found": None, "ok": False, "detail": "Table not loaded yet."})
                continue
            want = run["counts"].get(name, 0)
            checks.append({"table": name, "check": "Rows", "expected": want, "found": n, "ok": n == want, "detail": ""})
            for c in t["columns"]:
                if c.get("required"):
                    bad = int(_vals(_q(conn, f"SELECT COUNT(*) AS n FROM {name} WHERE {_ident(c['name'])} IS NULL").fetchone())[0])
                    checks.append({"table": name, "check": f"{c['name']} filled", "expected": 0, "found": bad, "ok": bad == 0, "detail": "Required column"})
            for c in t["columns"][1:]:
                for other, key in keys.items():
                    if other != name and key == c["name"]:
                        skip = sorted(marks.get((name, c["name"]), set()))
                        extra = f" AND t.{c['name']} NOT IN ({', '.join('?' for _ in skip)})" if skip else ""
                        orphans = int(_vals(_q(conn, f"SELECT COUNT(*) AS n FROM {name} t WHERE t.{c['name']} IS NOT NULL{extra} AND NOT EXISTS "
                                                    f"(SELECT 1 FROM {other} o WHERE o.{key} = t.{c['name']})", tuple(skip)).fetchone())[0])
                        checks.append({"table": name, "check": f"{c['name']} exists in {other}", "expected": 0, "found": orphans, "ok": orphans == 0, "detail": "Every value must match a row in " + other})
        return {"checks": checks, "ok": all(c["ok"] for c in checks), "where": describe()}
    finally:
        conn.close()


def sample(table: str, schema: Dict[str, Any], limit: int = 5) -> List[Dict[str, Any]]:
    if table not in {t["name"] for t in schema["tables"]}:
        raise KeyError(table)
    conn = _connect()
    try:
        return [dict(r) for r in _q(conn, f"SELECT * FROM {_ident(table)} LIMIT {int(limit)}").fetchall()]
    finally:
        conn.close()
