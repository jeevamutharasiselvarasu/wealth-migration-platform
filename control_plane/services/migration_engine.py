"""Run approved rules on the source files and produce the target tables, with every problem reported.

A rule (see rule_proposals.KINDS) names target table and field, source file columns, and an ordered list of steps. This engine is the
deterministic half of the product: it never calls a model, it never evaluates text as code, and it runs only the step kinds listed
in rule_proposals.KINDS. The same rules and files always give the same output.

How a table is built
1. Row source: a UNION_FILES rule (rows of several files), a MATCH_MERGE rule (the same record in several files, matched and merged),
   or else the one file most of the table's rules read.
2. Table-level checks (SUM_CHECK) hold back whole groups of rows.
3. Each row: every field is the result of the rules that apply to it, in file-precedence order; the first non-blank result wins.
   A rule that rejects the row drops it and reports why (kind REJECTED, or HELD_BACK when the row only belongs to something not migrated).
4. Tables are built in dependency order, because a rule can look up an advisor or a migrated account in an earlier table.

Nothing is silently defaulted: a value that cannot be produced is blank and is reported (kind BLANKED).
"""
from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from control_plane.services import rule_proposals as rp

GLOBAL_KINDS = {"JOIN_LOOKUP", "PICK_FLAGGED", "VENDOR_ENRICH", "FILTER_BY_MIGRATED"}  # apply to every row, whatever file it came from
MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


class Reject(Exception):
    def __init__(self, reason: str, kind: str = "REJECTED"):
        super().__init__(reason)
        self.reason, self.kind = reason, kind


class Blank(Exception):
    """The value cannot be produced; leave the field blank and report it."""


# ------------------------------------------------------------------------------------------------------------ values
def text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v == int(v):
        return str(int(v))
    if isinstance(v, (datetime, date)):
        return v.date().isoformat() if isinstance(v, datetime) else v.isoformat()
    return str(v).strip()


def is_blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip()) or (isinstance(v, list) and not any(not is_blank(x) for x in v))


def first(v: Any) -> Any:
    """A single value from a scalar or from a list of inputs (the first that is not blank)."""
    if isinstance(v, list):
        return next((x for x in v if not is_blank(x)), None)
    return v


def parse_date(v: Any, formats: List[str]) -> str:
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    s = text(v)
    for fmt in formats:
        rx, order = "", []
        for tok in re.findall(r"YYYY|Mon|MM|DD|.", fmt):
            if tok == "YYYY":
                rx += r"(\d{4})"; order.append("y")
            elif tok == "MM":
                rx += r"(\d{1,2})"; order.append("m")
            elif tok == "DD":
                rx += r"(\d{1,2})"; order.append("d")
            elif tok == "Mon":
                rx += r"([A-Za-z]{3})"; order.append("b")
            else:
                rx += re.escape(tok)
        m = re.fullmatch(rx, s)
        if not m:
            continue
        parts = dict(zip(order, m.groups()))
        try:
            month = MONTHS[parts["b"].lower()] if "b" in parts else int(parts["m"])
            return date(int(parts["y"]), month, int(parts["d"])).isoformat()
        except (ValueError, KeyError):
            continue
    raise Blank(f"date {s!r} does not match {', '.join(formats)}")


def clean_number(v: Any, strip_chars: str = "$,", decimals: int = 2, parentheses_negative: bool = True) -> str:
    if isinstance(v, (int, float, Decimal)) and not isinstance(v, bool):
        d = Decimal(str(v))
    else:
        s, neg = text(v), False
        if parentheses_negative and s.startswith("(") and s.endswith(")"):
            neg, s = True, s[1:-1]
        for ch in strip_chars:
            s = s.replace(ch, "")
        try:
            d = Decimal(s.strip())
        except InvalidOperation:
            raise Blank(f"{text(v)!r} is not a number")
        d = -d if neg else d
    return str(d.quantize(Decimal(1).scaleb(-int(decimals))))


# ------------------------------------------------------------------------------------------------------------- files
def read_files(files: Dict[str, bytes]) -> Dict[str, List[Dict[str, Any]]]:
    """{'accounts.csv': [row dicts], 'crosswalks.xlsx::Offices': [...]}; a workbook's first sheet is also available under the plain file name."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    for name, content in files.items():
        base, suffix = Path(name).name, Path(name).suffix.lower()
        if suffix in (".csv", ".txt"):
            out[base] = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig", errors="replace"))))
        elif suffix in (".xlsx", ".xlsm"):
            from openpyxl import load_workbook
            wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            for i, ws in enumerate(wb.worksheets):
                rows = list(ws.iter_rows(values_only=True))
                header = [str(c).strip() if c is not None else "" for c in (rows[0] if rows else ())]
                recs = [{h: v for h, v in zip(header, r) if h} for r in rows[1:] if any(c is not None and str(c).strip() for c in r)]
                out[f"{base}::{ws.title}"] = recs
                if i == 0:
                    out[base] = recs
    return out


# ------------------------------------------------------------------------------------------------------------ engine
class Run:
    def __init__(self, rules: List[Dict[str, Any]], files: Dict[str, bytes], target_schema: Optional[Dict[str, Any]]):
        self.rules, self.data = rules, read_files(files)
        self.schema = {t["name"]: {c["name"]: c for c in t["columns"]} for t in (target_schema or {}).get("tables", [])}
        self.built: Dict[str, List[Dict[str, Any]]] = {}      # table -> output rows (each carries _src: {file: source row dict})
        self.exceptions: List[Dict[str, Any]] = []
        self.lineage: Dict[str, Dict[str, List[str]]] = {}
        self.stats: Dict[str, Dict[str, int]] = {}
        self.vendor_requests: Dict[str, Dict[str, Any]] = {}
        self.waiting: List[Dict[str, Any]] = []
        self._index: Dict[Tuple, Dict[str, Any]] = {}
        self.by_table: Dict[str, List[Dict[str, Any]]] = {}
        for r in rules:
            self.by_table.setdefault(r["target_table"], []).append(r)

    # ---- reporting
    def report(self, kind: str, table: str, rec: Optional[Dict[str, Any]], reason: str, field: str = "", rule: Optional[Dict[str, Any]] = None) -> None:
        key = rec["key"] if rec else ""
        self.exceptions.append({"kind": kind, "table": table, "field": field, "key": key, "file": rec["file"] if rec else "", "row": rec["row"] if rec else 0,
                                "reason": reason, "rule_id": rule["rule_id"] if rule else ""})

    def bump(self, rule: Dict[str, Any], what: str) -> None:
        s = self.stats.setdefault(rule["rule_id"], {"applied": 0, "blank": 0, "rejected": 0})
        s[what] += 1

    # ---- order
    def order(self) -> List[str]:
        deps: Dict[str, Set[str]] = {t: set() for t in self.by_table}
        for t, rs in self.by_table.items():
            for r in rs:
                for st in r["steps"]:
                    ent = st["params"].get("entity")
                    if st["kind"] in ("ENTITY_LOOKUP", "FILTER_BY_MIGRATED") and ent and ent != t:
                        deps[t].add(ent)
                        deps.setdefault(ent, set())
        done, out = set(), []
        while len(out) < len(deps):
            ready = sorted(t for t, d in deps.items() if t not in done and d <= done)
            if not ready:
                raise ValueError("Rules look up each other's tables in a circle: " + ", ".join(sorted(set(deps) - done)))
            for t in ready:
                done.add(t)
                out.append(t)
        return out

    # ---- row sources
    def records(self, table: str, rules: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[str]]:
        entity_rule = next((r for r in rules if r["steps"][0]["kind"] in ("UNION_FILES", "MATCH_MERGE") and r["target_field"] in ("*", "")), None)
        if entity_rule and entity_rule["steps"][0]["kind"] == "UNION_FILES":
            files = [Path(f).name for f in entity_rule["steps"][0]["params"]["files"]]
            return [self._rec(f, i, row) for f in files for i, row in enumerate(self.data.get(f, []))], files
        if entity_rule:
            p = entity_rule["steps"][0]["params"]
            return self._merge(p), [Path(f).name for f in p["precedence"]]
        counts: Dict[str, int] = {}
        for r in rules:
            if r["steps"][0]["kind"] in GLOBAL_KINDS or r["steps"][0]["kind"] in ("ENTITY_LOOKUP", "CROSSWALK"):
                continue
            for s in r["sources"]:
                counts[Path(s["file"]).name] = counts.get(Path(s["file"]).name, 0) + 1
        if not counts:
            return [], []
        base = max(counts, key=lambda f: counts[f])
        return [self._rec(base, i, row) for i, row in enumerate(self.data.get(base, []))], [base]

    @staticmethod
    def _rec(file: str, i: int, row: Dict[str, Any]) -> Dict[str, Any]:
        return {"files": {file: row}, "file": file, "row": i + 2, "key": text(next(iter(row.values()), ""))}

    def _name_tokens(self, row: Dict[str, Any], cols: List[str]) -> frozenset:
        return frozenset(w for c in cols for w in re.findall(r"[a-z]+", text(row.get(c)).lower()))

    def _merge(self, p: Dict[str, Any]) -> List[Dict[str, Any]]:
        order = [Path(f).name for f in p["precedence"]]
        spec: Dict[str, List[str]] = {}
        for m in p["match_on"]:
            for side in ("left", "right"):
                items = m[side] if isinstance(m[side], list) else [m[side]]
                for it in items:
                    spec.setdefault(Path(it["file"]).name, []).append(it["column"])
        recs: List[Dict[str, Any]] = []
        keys: Dict[frozenset, Dict[str, Any]] = {}
        for f in order:
            cols = spec.get(f, [])
            for i, row in enumerate(self.data.get(f, [])):
                tok = self._name_tokens(row, cols)
                hit = keys.get(tok) if tok else None
                if hit is not None and f not in hit["files"]:
                    hit["files"][f] = row
                    continue
                rec = self._rec(f, i, row)
                recs.append(rec)
                if tok:
                    keys[tok] = rec
        return recs

    # ---- evaluating one rule on one row
    def applicable(self, rule: Dict[str, Any], rec: Dict[str, Any]) -> bool:
        if rule["steps"][0]["kind"] in GLOBAL_KINDS or not rule["sources"]:
            return True
        return any(Path(s["file"]).name in rec["files"] for s in rule["sources"])

    def inputs(self, rule: Dict[str, Any], rec: Dict[str, Any]) -> List[Any]:
        out = []
        for s in rule["sources"]:
            f = Path(s["file"]).name
            if f in rec["files"]:
                out.append(rec["files"][f].get(s["column"]))
        return out

    def column_value(self, rec: Dict[str, Any], column: str) -> Any:
        for row in rec["files"].values():
            if column in row:
                return row[column]
        return None

    def lookup_index(self, kind: str, key: Tuple, build) -> Dict[str, Any]:
        if (kind,) + key not in self._index:
            self._index[(kind,) + key] = build()
        return self._index[(kind,) + key]

    def run_steps(self, rule: Dict[str, Any], rec: Dict[str, Any], row_out: Dict[str, Any], table: str) -> Any:
        value: Any = self.inputs(rule, rec)
        for st in rule["steps"]:
            value = self.step(st["kind"], st["params"], value, rule, rec, row_out, table)
        return first(value)

    def step(self, kind: str, p: Dict[str, Any], value: Any, rule: Dict[str, Any], rec: Dict[str, Any], row_out: Dict[str, Any], table: str) -> Any:
        v = first(value)
        field = rule["target_field"]
        if kind in ("UNION_FILES", "MATCH_MERGE", "SUM_CHECK"):
            return value  # handled when the rows are chosen
        if kind == "COPY":
            return v
        if kind == "CONSTANT":
            return p["value"]
        if kind == "DEFAULT_IF_BLANK":
            return p["default"] if is_blank(v) else v
        if is_blank(v) and kind not in ("CONCAT", "CONDITIONAL", "COALESCE_SOURCES", "TEMPLATE", "VENDOR_ENRICH", "PICK_FLAGGED", "JOIN_LOOKUP", "FILTER_BY_MIGRATED"):
            return ""
        if kind == "DATE_CONVERT":
            return parse_date(v, p["input_formats"])
        if kind == "NUMBER_CLEAN":
            return clean_number(v, p.get("strip_chars", "$,"), p.get("decimals", 2), p.get("parentheses_negative", True))
        if kind == "VALUE_MAP":
            ci = p.get("case_insensitive", False)
            m = {(k.lower() if ci else k): val for k, val in p["map"].items()}
            s = text(v)
            hit = m.get(s.lower() if ci else s)
            if hit is not None:
                return hit
            if p.get("strict"):
                raise Reject(f"{field}: value {s!r} is not in the approved list")
            return p["default"] if "default" in p else v
        if kind == "CROSSWALK":
            wb, sheet = Path(p["workbook"]).name, p["sheet"]
            rows = self.data.get(f"{wb}::{sheet}") or self.data.get(wb, [])
            idx = self.lookup_index("CROSSWALK", (wb, sheet, p["key_column"], p["value_column"]),
                                    lambda: {text(r.get(p["key_column"])): r.get(p["value_column"]) for r in rows})
            hit = idx.get(text(v))
            if hit is None:
                if p.get("strict"):
                    raise Reject(f"{field}: {text(v)!r} is not in {wb} / {sheet}")
                raise Blank(f"{text(v)!r} is not in {wb} / {sheet}")
            return hit
        if kind == "SPLIT_PART":
            parts = text(v).split(p["delimiter"])
            if int(p["index"]) >= len(parts):
                raise Blank(f"{text(v)!r} has no part {int(p['index']) + 1} when split on {p['delimiter']!r}")
            return parts[int(p["index"])].strip()
        if kind == "SPLIT_ALL":
            return [x.strip() for x in text(v).split(p["delimiter"])]
        if kind == "CONCAT":
            parts = [text(x) for x in (value if isinstance(value, list) else [value]) if not is_blank(x)]
            return str(p["separator"]).join(parts)
        if kind == "TEMPLATE":
            vals = [text(x) for x in value] if isinstance(value, list) else [text(value)]
            if all(is_blank(x) for x in vals):
                return ""
            try:
                return p["template"].format(*vals)
            except IndexError:
                raise Blank(f"template {p['template']!r} needs more values than the rule supplies")
        if kind == "CASE":
            s = text(v)
            return {"lower": s.lower(), "upper": s.upper(), "title": s.title()}.get(p["mode"], s)
        if kind == "FORMAT_DIGITS":
            digits = re.sub(r"\D", "", text(v))
            n = p["pattern"].count("X")
            if len(digits) != n:
                raise Blank(f"{text(v)!r} has {len(digits)} digits, the pattern needs {n}")
            it = iter(digits)
            return "".join(next(it) if ch == "X" else ch for ch in p["pattern"])
        if kind == "CONDITIONAL":
            conds = p["when"] if isinstance(p["when"], list) else [p["when"]]
            met = any(self._cond(c, rule, rec) for c in conds)
            return p["then"] if met else p.get("else", "")
        if kind == "COALESCE_SOURCES":
            for o in p["order"]:
                f = Path(o["file"]).name
                if f in rec["files"] and not is_blank(rec["files"][f].get(o["column"])):
                    return o.get("prefix", "") + text(rec["files"][f][o["column"]])
            raise Blank("none of the sources has a value")
        if kind == "JOIN_LOOKUP":
            f = Path(p["file"]).name
            idx = self.lookup_index("JOIN", (f, p["right_key"], p["return_column"]), lambda: {text(r.get(p["right_key"])): r.get(p["return_column"]) for r in self.data.get(f, [])})
            key = self.column_value(rec, p["left_key"])
            hit = idx.get(text(key if not is_blank(key) else v))
            if hit is None:
                raise Blank(f"no row in {f} where {p['right_key']} = {text(key if not is_blank(key) else v)!r}")
            return hit
        if kind == "PICK_FLAGGED":
            f = Path(p["file"]).name

            def build():
                out: Dict[str, Any] = {}
                for r in self.data.get(f, []):
                    if text(r.get(p["flag_column"])) == str(p["flag_value"]):
                        out.setdefault(text(r.get(p["group_column"])), r.get(p["return_column"]))
                return out
            idx = self.lookup_index("PICK", (f, p["group_column"], p["flag_column"], str(p["flag_value"]), p["return_column"]), build)
            group = text(self.column_value(rec, p["group_column"]))
            if group not in idx:
                raise Blank(f"no row flagged {p['flag_value']} for {group!r} in {f}")
            return idx[group]
        if kind == "ENTITY_LOOKUP":
            cols = [(Path(c["file"]).name, c["column"]) for c in p["match_columns"]]

            def build():
                out: Dict[str, Any] = {}
                for row in self.built.get(p["entity"], []):
                    for f, c in cols:
                        val = row["_src"].get(f, {}).get(c)
                        if not is_blank(val):
                            out.setdefault(text(val), row)
                return out
            idx = self.lookup_index("ENTITY", (p["entity"], tuple(cols)), build)
            row = idx.get(text(v))
            if row is None:
                raise Blank(f"{text(v)!r} matches no row of {p['entity']}")
            return row[p["return_field"]]
        if kind == "REQUIRE_REFERENCE":
            refs = [(Path(r["file"]).name, r["column"]) for r in p["references"]]
            known = self.lookup_index("REF", tuple(refs), lambda: {text(row.get(c)) for f, c in refs for row in self.data.get(f, [])})
            if text(v) not in known:
                names = " or ".join(f"{f}" for f, _ in refs)
                raise Reject(f"{field}: {text(v)!r} does not exist in {names}")
            return v
        if kind == "FILTER_BY_MIGRATED":
            keep = self.lookup_index("MIGRATED", (p["entity"], p["field"]), lambda: {text(r[p["field"]]) for r in self.built.get(p["entity"], [])})
            if text(v) not in keep:
                raise Reject(f"{text(v)!r} was not migrated into {p['entity']}", kind="HELD_BACK")
            return v
        if kind == "VENDOR_ENRICH":
            return self.vendor(p, rule, rec, row_out, table)
        raise ValueError(f"No engine implementation for step {kind}")

    def _cond(self, c: Dict[str, Any], rule: Dict[str, Any], rec: Dict[str, Any]) -> bool:
        val = self.column_value(rec, c["column"])
        op = c["op"]
        if op == "BLANK":
            return is_blank(val)
        if op == "NOT_BLANK":
            return not is_blank(val)
        if op == "EQUALS":
            return text(val) == str(c.get("value"))
        if op == "NOT_EQUALS":
            return text(val) != str(c.get("value"))
        raise ValueError(f"Unknown condition {op}")

    # ---- the vendor round trip
    def related_value(self, rec: Dict[str, Any], row_out: Dict[str, Any], table: str, file: str, column: str) -> Any:
        """A source column that is not in this row's file: reached through a table this one looks up (for example the account's advisor)."""
        for r in self.by_table.get(table, []):
            st = r["steps"][0]
            if st["kind"] != "ENTITY_LOOKUP":
                continue
            ent, key = st["params"]["entity"], row_out.get(r["target_field"])
            target = next((x for x in self.built.get(ent, []) if text(x.get(st["params"]["return_field"])) == text(key)), None)
            if target is None:
                continue
            for er in self.by_table.get(ent, []):  # prefer the target field that is a plain copy of this column
                if er["steps"][0]["kind"] == "COPY" and any(Path(s["file"]).name == file and s["column"] == column for s in er["sources"]):
                    return target.get(er["target_field"])
            return target["_src"].get(file, {}).get(column)
        return None

    def vendor(self, p: Dict[str, Any], rule: Dict[str, Any], rec: Dict[str, Any], row_out: Dict[str, Any], table: str) -> Any:
        sent = []
        for rc in p["request_columns"]:
            f = Path(rc["file"]).name
            val = rec["files"][f].get(rc["column"]) if f in rec["files"] else self.related_value(rec, row_out, table, f, rc["column"])
            sent.append(text(val))
        req = self.vendor_requests.setdefault(rule["rule_id"], {"vendor": p.get("vendor", "vendor"), "columns": [rc["column"] for rc in p["request_columns"]],
                                                                "rows": [], "return_file": p["return_file"], "return_column": p["return_column"]})
        if sent not in req["rows"]:
            req["rows"].append(sent)
        ret = Path(p["return_file"]).name
        if ret not in self.data:
            if not any(w["rule_id"] == rule["rule_id"] for w in self.waiting):
                self.waiting.append({"rule_id": rule["rule_id"], "vendor": p.get("vendor", "vendor"), "return_file": ret, "return_column": p["return_column"]})
            raise Blank("waiting for the vendor's file")
        pairs = []
        for m in p["match_on"]:
            idx = next(i for i, rc in enumerate(p["request_columns"]) if rc["file"] == m["request"]["file"] and rc["column"] == m["request"]["column"])
            pairs.append((idx, m["return_column"]))
        index = self.lookup_index("VENDOR", (ret, tuple(c for _, c in pairs), p["return_column"]),
                                  lambda: {tuple(text(r.get(c)) for _, c in pairs): r.get(p["return_column"]) for r in self.data[ret]})
        hit = index.get(tuple(sent[i] for i, _ in pairs))
        if is_blank(hit):
            raise Blank(f"the vendor returned nothing for {', '.join(sent)}")
        return hit

    # ---- one table
    def build_table(self, table: str) -> None:
        rules = self.by_table[table]
        recs, order = self.records(table, rules)
        field_rules: Dict[str, List[Dict[str, Any]]] = {}
        for r in rules:
            if r["target_field"] not in ("*", ""):
                field_rules.setdefault(r["target_field"], []).append(r)
        # a column the notes never mention is mapped one to one; a spelled-out rule for the same file replaces that mapping
        for f, rs in field_rules.items():
            ruled = {Path(s["file"]).name for r in rs if r.get("origin") != "mapping" for s in r["sources"]}
            field_rules[f] = [r for r in rs if r.get("origin") != "mapping" or not ({Path(s["file"]).name for s in r["sources"]} & ruled)]
        recs = self.table_checks(table, rules, recs)
        columns = list(self.schema.get(table, {})) or list(field_rules)
        priority = {"ENTITY_LOOKUP": 0, "VENDOR_ENRICH": 2}
        out_rows: List[Dict[str, Any]] = []
        self.lineage.setdefault(table, {})
        for rec in recs:
            row: Dict[str, Any] = {}
            dropped = False
            for fld in sorted(field_rules, key=lambda f: min(priority.get(r["steps"][0]["kind"], 1) for r in field_rules[f])):
                value: Any = ""
                cands = [r for r in field_rules[fld] if self.applicable(r, rec)]
                cands.sort(key=lambda r: min((order.index(Path(s["file"]).name) for s in r["sources"] if Path(s["file"]).name in order), default=99))
                for r in cands:
                    try:
                        got = self.run_steps(r, rec, row, table)
                    except Reject as rj:
                        self.report(rj.kind, table, rec, rj.reason, fld, r)
                        self.bump(r, "rejected")
                        dropped = True
                        break
                    except Blank as bl:
                        if str(bl) != "waiting for the vendor's file":
                            self.report("BLANKED", table, rec, str(bl), fld, r)
                        self.bump(r, "blank")
                        continue
                    self.bump(r, "applied")
                    self.lineage[table].setdefault(fld, [])
                    if r["rule_id"] not in self.lineage[table][fld]:
                        self.lineage[table][fld].append(r["rule_id"])
                    if not is_blank(got):
                        value = got
                        break
                if dropped:
                    break
                row[fld] = value
            if dropped:
                continue
            final = {c: self.finalize(table, c, row.get(c, ""), rec) for c in columns}
            final["_src"] = rec["files"]
            out_rows.append(final)
        self.built[table] = out_rows

    def table_checks(self, table: str, rules: List[Dict[str, Any]], recs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        for r in rules:
            for st in r["steps"]:
                if st["kind"] != "SUM_CHECK":
                    continue
                p = st["params"]
                gf, gc, vf, vc = Path(p["group_by"]["file"]).name, p["group_by"]["column"], Path(p["value"]["file"]).name, p["value"]["column"]
                sums: Dict[str, Decimal] = {}
                for rec in recs:
                    if gf in rec["files"] and vf in rec["files"]:
                        try:
                            sums[text(rec["files"][gf].get(gc))] = sums.get(text(rec["files"][gf].get(gc)), Decimal(0)) + Decimal(clean_number(rec["files"][vf].get(vc)))
                        except Blank:
                            pass
                bad = {g for g, s in sums.items() if abs(s - Decimal(str(p["expected"]))) > Decimal("0.005")}
                for g in sorted(bad):
                    self.exceptions.append({"kind": "GROUP_HELD", "table": table, "field": r["target_field"], "key": g, "file": gf, "row": 0, "rule_id": r["rule_id"],
                                            "reason": f"{vc} sums to {sums[g].normalize():f} for {g}, not {p['expected']}; the whole group is held back"})
                recs = [rec for rec in recs if not (gf in rec["files"] and text(rec["files"][gf].get(gc)) in bad)]
        return recs

    def finalize(self, table: str, column: str, value: Any, rec: Dict[str, Any]) -> str:
        typ = self.schema.get(table, {}).get(column, {}).get("type", "string")
        if is_blank(value):
            return ""
        try:
            if typ == "date":
                return parse_date(value, ["YYYY-MM-DD"])
            if typ == "decimal":
                return clean_number(value)
        except Blank as bl:
            self.exceptions.append({"kind": "BLANKED", "table": table, "field": column, "key": rec["key"], "file": rec["file"], "row": rec["row"], "reason": str(bl), "rule_id": ""})
            return ""
        return text(value)

    def execute(self) -> Dict[str, Any]:
        for table in self.order():
            self.build_table(table)
        tables = {t: [{k: v for k, v in row.items() if k != "_src"} for row in rows] for t, rows in self.built.items()}
        unmapped = {t: [c for c in cols if c not in {r["target_field"] for r in self.by_table.get(t, [])}] for t, cols in ((t, list(self.schema[t])) for t in self.schema)}
        return {"tables": tables, "exceptions": self.exceptions, "lineage": self.lineage, "stats": self.stats, "unmapped_fields": {t: c for t, c in unmapped.items() if c},
                "vendor_requests": list(self.vendor_requests.values()), "waiting_on_vendor": self.waiting,
                "counts": {t: len(rows) for t, rows in tables.items()}}


def run(rules: List[Dict[str, Any]], files: Dict[str, bytes], target_schema: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Execute rules (approved proposals and one-to-one mappings) on the files. Returns tables, exceptions, lineage, per-rule stats and any vendor request."""
    unknown = [st["kind"] for r in rules for st in r["steps"] if st["kind"] not in rp.KINDS]
    if unknown:
        raise ValueError("Unknown step kinds: " + ", ".join(sorted(set(unknown))))
    return Run(rules, files, target_schema).execute()
