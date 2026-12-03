"""Read a target schema from a file, for when the target database cannot be reached from here.

Three formats, all catalog-only (table and column names, types, nullability; never row data):
- an INFORMATION_SCHEMA.COLUMNS export as CSV or JSON (columns TABLE_NAME, COLUMN_NAME, DATA_TYPE, IS_NULLABLE; TABLE_SCHEMA optional);
- a T-SQL DDL script of CREATE TABLE statements (.sql), parsed with sqlglot. Nothing in the script is executed.

The result has the shape sql_target.read_schema returns, so target inference treats an imported schema like a live one.
"""
import csv
import hashlib
import io
import json
import re
from typing import Any, Dict, List, Optional, Tuple

from control_plane.services import sql_target

MAX_BYTES = 2_000_000
MAX_TABLES = 500
MAX_COLUMNS = 20_000
_HEADERS = {"TABLE_SCHEMA": "schema", "SCHEMA_NAME": "schema", "TABLE_NAME": "table", "COLUMN_NAME": "column", "DATA_TYPE": "type",
            "IS_NULLABLE": "nullable", "COLUMN_DEFAULT": "default", "ORDINAL_POSITION": "ordinal"}
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#@ -]{0,127}$")


def _decode(raw: bytes) -> str:
    if len(raw) > MAX_BYTES:
        raise ValueError(f"The file is larger than {MAX_BYTES // 1_000_000} MB. Export only the columns catalog of the target schema.")
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            text = raw.decode(enc)
            if "\x00" not in text:
                return text
        except UnicodeError:
            continue
    raise ValueError("The file is not readable text (UTF-8 or UTF-16).")


def _nullable(value: Any) -> bool:
    return str(value).strip().upper() not in {"NO", "N", "0", "FALSE", "NOT NULL"}


def _norm_rows(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows = []
    for item in items:
        row: Dict[str, Any] = {}
        for k, v in (item or {}).items():
            key = _HEADERS.get(str(k).strip().strip("﻿").upper().replace(" ", "_"))
            if key:
                row[key] = v
        rows.append(row)
    if not rows or not all(r.get("table") and r.get("column") and r.get("type") not in (None, "") for r in rows):
        raise ValueError("Each row needs TABLE_NAME, COLUMN_NAME and DATA_TYPE (and IS_NULLABLE if you have it). "
                         "Run: SELECT TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, DATA_TYPE, IS_NULLABLE FROM INFORMATION_SCHEMA.COLUMNS, and export the result.")
    return rows


def _from_catalog(text: str, fmt: str) -> List[Dict[str, Any]]:
    if fmt == "json":
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ValueError(f"The JSON could not be read: {exc}")
        if isinstance(data, dict):
            data = data.get("rows") or data.get("columns") or data.get("value") or []
        if not isinstance(data, list):
            raise ValueError("The JSON must be a list of column rows.")
        return _norm_rows([r for r in data if isinstance(r, dict)])
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return _norm_rows(list(csv.DictReader(io.StringIO(text), dialect=dialect)))


def _from_ddl(text: str) -> List[Dict[str, Any]]:
    import sqlglot
    from sqlglot import exp
    try:
        statements = sqlglot.parse(text, read="tsql")
    except Exception as exc:
        raise ValueError(f"The script could not be parsed as T-SQL: {str(exc)[:200]}")
    rows: List[Dict[str, Any]] = []
    for st in statements:
        if not isinstance(st, exp.Create) or str(st.args.get("kind") or "").upper() != "TABLE":
            continue
        target = st.this
        table = target.this if isinstance(target, exp.Schema) else target
        if not isinstance(table, exp.Table):
            continue
        schema_name = table.args["db"].name if table.args.get("db") else ""
        for col in (target.expressions if isinstance(target, exp.Schema) else []):
            if not isinstance(col, exp.ColumnDef):
                continue
            kind = col.args.get("kind")
            notnull = any(isinstance(c.kind, exp.NotNullColumnConstraint) and c.kind.args.get("allow_null") is not True
                          or isinstance(c.kind, exp.PrimaryKeyColumnConstraint) for c in col.args.get("constraints") or [])
            rows.append({"schema": schema_name, "table": table.name, "column": col.name,
                         "type": (kind.this.name if kind is not None and hasattr(kind.this, "name") else str(kind or "varchar")).lower(),
                         "nullable": "NO" if notnull else "YES"})
    if not rows:
        raise ValueError("The script holds no CREATE TABLE statements with columns.")
    return rows


def detect_format(filename: str, text: str) -> str:
    name = str(filename or "").lower()
    if name.endswith(".json"):
        return "json"
    if name.endswith(".sql") or re.search(r"\bcreate\s+table\b", text[:20000], re.I):
        return "ddl"
    return "csv"


def parse(filename: str, raw: bytes, schema_name: Optional[str] = None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """(schema in the shape of sql_target.read_schema, info). schema_name keeps only that schema's tables when the file holds several;
    a file with no schema column is taken as already being the right schema. info: {format, sha256, tables, columns, schemas, skipped}."""
    text = _decode(raw)
    fmt = detect_format(filename, text)
    rows = _from_ddl(text) if fmt == "ddl" else _from_catalog(text, fmt)
    schemas = sorted({str(r.get("schema") or "") for r in rows if r.get("schema")})
    wanted = str(schema_name or "").strip().lower()
    if wanted and schemas:
        kept = [r for r in rows if str(r.get("schema") or "").lower() == wanted or not r.get("schema")]
        if not kept:
            raise ValueError(f"The file has no tables in schema '{schema_name}'. It holds: {', '.join(schemas)}.")
    else:
        kept = rows
    tables: Dict[str, Any] = {}
    for r in kept:
        name, col = str(r["table"]).strip(), str(r["column"]).strip()
        if not _IDENT.match(name) or not _IDENT.match(col):
            raise ValueError(f"'{name}.{col}' is not a valid table or column name.")
        t = tables.setdefault(name, {"name": name, "description": "", "columns": []})
        if any(c["name"] == col for c in t["columns"]):
            continue
        t["columns"].append({"name": col, "type": sql_target._GROUPS.get(str(r["type"]).strip().lower(), "string"),
                             "required": not _nullable(r.get("nullable", "YES")), "generated": False, "description": "", "code_list": None,
                             "source_type": str(r["type"]).strip().lower()})
    if len(tables) > MAX_TABLES or sum(len(t["columns"]) for t in tables.values()) > MAX_COLUMNS:
        raise ValueError("The file holds too many tables or columns. Limit it to the target schema.")
    ordered = sorted(tables.values(), key=lambda t: t["name"])
    digest = hashlib.sha256(raw).hexdigest()[:16]
    schema = {"system": f"Imported schema file {filename}", "version": "", "tables": ordered, "code_lists": {}}
    info = {"format": fmt, "sha256": digest, "tables": len(ordered), "columns": sum(len(t["columns"]) for t in ordered),
            "schemas": schemas, "skipped": len(rows) - len(kept)}
    return schema, info


def diff_with_live(imported: Dict[str, Any], live_columns: Dict[str, Dict[str, Dict[str, Any]]]) -> Dict[str, Any]:
    """Compare an imported schema with a live catalog read ({table: {column: {"type", "nullable"}}}): what the file got wrong or lacks."""
    mine = {t["name"].lower(): {c["name"].lower(): c for c in t["columns"]} for t in imported["tables"]}
    live = {t.lower(): {c.lower(): d for c, d in cols.items()} for t, cols in live_columns.items()}
    out: Dict[str, List[str]] = {"missing_in_live": [], "missing_in_file": [], "type_differs": [], "nullability_differs": []}
    for t, cols in mine.items():
        if t not in live:
            out["missing_in_live"].append(t)
            continue
        for c, d in cols.items():
            ld = live[t].get(c)
            if not ld:
                out["missing_in_live"].append(f"{t}.{c}")
                continue
            if sql_target._GROUPS.get(ld["type"], "string") != d["type"]:
                out["type_differs"].append(f"{t}.{c}: file {d.get('source_type', d['type'])}, live {ld['type']}")
            if d["required"] == bool(ld["nullable"]):
                out["nullability_differs"].append(f"{t}.{c}: file {'NOT NULL' if d['required'] else 'NULL'}, live {'NULL' if ld['nullable'] else 'NOT NULL'}")
    for t, cols in live.items():
        if t not in mine:
            out["missing_in_file"].append(t)
        else:
            out["missing_in_file"] += [f"{t}.{c}" for c in cols if c not in mine[t]]
    out["matches"] = not any(out[k] for k in ("missing_in_live", "missing_in_file", "type_differs", "nullability_differs"))
    return out
