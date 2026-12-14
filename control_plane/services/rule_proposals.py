"""Infer transformation rules from a business-rules document, with a citation for every rule.

The document can be plain English, a PDF, a Word file or a spreadsheet. It is split into numbered sentences (segments). A language
model reads one section at a time, together with the column NAMES of the files and the target schema (never record values), and
proposes rules as JSON. Each proposed rule must cite the segment it came from and quote the words it relied on. Nothing the model
says is trusted:

* the rule must use a known step kind with the parameters that kind needs;
* each cited quote must really appear in the cited segment, otherwise the rule is rejected;
* source files, columns and the target field must exist in the catalog and target schema, otherwise the rule is flagged for review;
* sentences that no rule cites are returned as uncovered, so nothing is silently ignored.

A proposal is only a proposal: a person approves it. When no model is connected, a deterministic reader (the older sentence-pattern
inference) produces what it can and marks it as needing assignment.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

# kind -> required params, optional params, one line of help. A rule is an ordered list of steps; the first step reads the rule's
# sources, each later step reads the result of the one before. Multi-file steps (UNION_FILES, MATCH_MERGE, VENDOR_ENRICH, ...) stand alone.
KINDS: Dict[str, Dict[str, Any]] = {
    "COPY": {"req": [], "opt": [], "help": "Use the source value unchanged."},
    "CONSTANT": {"req": ["value"], "opt": [], "help": "Always write this value."},
    "DEFAULT_IF_BLANK": {"req": ["default"], "opt": [], "help": "Use a default only when the value is blank."},
    "DATE_CONVERT": {"req": ["input_formats"], "opt": [], "help": "Read dates in the listed layouts (MM/DD/YYYY, DD-Mon-YYYY, YYYYMMDD, YYYY-MM-DD) and write YYYY-MM-DD."},
    "NUMBER_CLEAN": {"req": [], "opt": ["strip_chars", "decimals", "parentheses_negative"], "help": "Strip $ and commas, treat (x) as negative, round."},
    "VALUE_MAP": {"req": ["map"], "opt": ["case_insensitive", "strict", "default"], "help": "Replace coded values; strict rejects the row for any other value, default fills them."},
    "CROSSWALK": {"req": ["workbook", "sheet", "key_column", "value_column"], "opt": ["strict"], "help": "Look the value up in a sheet of a reference workbook or file."},
    "SPLIT_PART": {"req": ["delimiter", "index"], "opt": [], "help": "Split on a delimiter and keep one part (0 is the first)."},
    "SPLIT_ALL": {"req": ["delimiter"], "opt": [], "help": "Split on a delimiter into a list of parts that a later TEMPLATE step can place by position ({0}, {1})."},
    "CONCAT": {"req": ["separator"], "opt": [], "help": "Join several source columns."},
    "TEMPLATE": {"req": ["template"], "opt": [], "help": "Fill {0} {1} ... from the sources or the previous step, for example '{0} Family'."},
    "CASE": {"req": ["mode"], "opt": [], "help": "lower, upper or title case."},
    "FORMAT_DIGITS": {"req": ["pattern"], "opt": [], "help": "Keep the digits and lay them out in a pattern such as XXX-XXX-XXXX."},
    "CONDITIONAL": {"req": ["when", "then"], "opt": ["else"], "help": "when is {column, op: BLANK|NOT_BLANK|EQUALS|NOT_EQUALS, value}, or a list of those (any one is enough); then/else are values."},
    "JOIN_LOOKUP": {"req": ["file", "left_key", "right_key", "return_column"], "opt": [], "help": "Fetch a column from another file by matching keys."},
    "PICK_FLAGGED": {"req": ["file", "group_column", "flag_column", "flag_value", "return_column"], "opt": [], "help": "From the flagged row of each group, return a column."},
    "ENTITY_LOOKUP": {"req": ["entity", "match_columns", "return_field"], "opt": [], "help": "Find a row of an already-built target entity by any of several source columns and return one of its fields."},
    "COALESCE_SOURCES": {"req": ["order"], "opt": [], "help": "First available of several sources; each entry {file, column, prefix?}."},
    "UNION_FILES": {"req": ["files"], "opt": ["note"], "help": "Rows of several files together form one entity."},
    "MATCH_MERGE": {"req": ["files", "match_on", "precedence"], "opt": ["note"], "help": "The same real-world record in several files is matched and merged; match_on entries are {left: {file, column}, right: {file, column} or a list of them}, compared as sets of name words; the earlier file in precedence wins."},
    "VENDOR_ENRICH": {"req": ["request_columns", "return_file", "return_column", "match_on"], "opt": ["vendor", "on_missing"], "help": "Send columns to a vendor, read the vendor's returned file and take one column from it."},
    "REQUIRE_REFERENCE": {"req": ["references"], "opt": ["on_fail"], "help": "The value must exist in a column of another file (any listed); otherwise reject the row and report it."},
    "FILTER_BY_MIGRATED": {"req": ["entity", "field"], "opt": [], "help": "Only keep rows whose key belongs to a row that was migrated into another entity."},
    "SUM_CHECK": {"req": ["group_by", "value", "expected", "on_fail"], "opt": [], "help": "The sum of value per group must equal expected; on_fail HOLD_GROUP or REPORT."},
}
MAX_STEPS = 6
MIN_QUOTE = 6


# -------------------------------------------------------------------------------------------------- reading the document
def load_document_text(name: str, content: bytes) -> str:
    """Plain text from .txt/.md/.csv, .docx, .pdf, .pptx or .xlsx (each row of a sheet becomes one line)."""
    suffix = Path(name).suffix.lower()
    if suffix in (".docx", ".pptx", ".pdf"):
        from control_plane.services import document_text
        return document_text.extract(suffix, content)
    if suffix in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        lines: List[str] = []
        for ws in wb.worksheets:
            lines.append(ws.title.upper())
            for row in ws.iter_rows(values_only=True):
                cells = [str(c).strip() for c in row if c is not None and str(c).strip()]
                if cells:
                    lines.append(" | ".join(cells) if len(cells) > 1 else cells[0])
        return "\n".join(lines)
    return content.decode("utf-8-sig", errors="replace")


_HEADING = re.compile(r"^[A-Z][A-Z0-9 &/,'\-]{2,59}$")
_SENT_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")


def segment_document(text: str) -> List[Dict[str, Any]]:
    """Numbered sentences. Each has id (S1...), line, section (the heading above it), text and char offsets into the original text."""
    segments: List[Dict[str, Any]] = []
    section, pos, n = "", 0, 0
    for line_no, raw in enumerate(text.splitlines(keepends=True), start=1):
        line = raw.strip()
        start_of_line = pos + (len(raw) - len(raw.lstrip()))
        pos += len(raw)
        if not line:
            continue
        head = re.split(r"\s+-\s+| - ", line)[0].strip()
        if _HEADING.match(line) or (_HEADING.match(head) and len(head) < len(line) and line.upper().startswith(head) and head.isupper()):
            section = head if _HEADING.match(head) else line
            segments.append({"id": f"H{line_no}", "line": line_no, "section": section, "text": line, "start": start_of_line,
                             "end": start_of_line + len(line), "heading": True})
            continue
        cursor = 0
        for part in _SENT_END.split(line):
            idx = line.find(part, cursor)
            cursor = idx + len(part)
            if not part.strip():
                continue
            n += 1
            segments.append({"id": f"S{n}", "line": line_no, "section": section, "text": part, "start": start_of_line + idx,
                             "end": start_of_line + idx + len(part), "heading": False})
    return segments


# ----------------------------------------------------------------------------------------------------------- the catalog
def catalog_from_files(files: Dict[str, bytes]) -> Dict[str, List[str]]:
    """{'accounts.csv': [columns], 'crosswalks.xlsx::Offices': [columns]} from header rows only. No record values are read into the catalog."""
    out: Dict[str, List[str]] = {}
    for name, content in files.items():
        suffix = Path(name).suffix.lower()
        base = Path(name).name
        if suffix in (".csv", ".txt"):
            first = next(csv.reader(io.StringIO(content.decode("utf-8-sig", errors="replace"))), [])
            out[base] = [c.strip() for c in first]
        elif suffix in (".xlsx", ".xlsm"):
            from openpyxl import load_workbook
            wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            for ws in wb.worksheets:
                header = next(ws.iter_rows(values_only=True, max_row=1), ())
                out[f"{base}::{ws.title}" if len(wb.worksheets) > 1 else base] = [str(c).strip() for c in header if c is not None]
    return out


def target_columns(schema: Optional[Dict[str, Any]]) -> Dict[str, List[str]]:
    return {t["name"]: [c["name"] for c in t.get("columns", [])] for t in (schema or {}).get("tables", [])}


# ------------------------------------------------------------------------------------------------------------ the prompt
def _kinds_text() -> str:
    lines = []
    for k, v in KINDS.items():
        lines.append(f"- {k}: params {{{', '.join(v['req'] + [o + '?' for o in v['opt']])}}}. {v['help']}")
    return "\n".join(lines)


SYSTEM = f"""You turn a migration team's plain-English notes into transformation rules for a data migration tool.
Reply with JSON only: {{"rules": [...]}}. No prose, no code fences.

Each rule: {{"target_table": "...", "target_field": "...", "sources": [{{"file": "...", "column": "..."}}],
"steps": [{{"kind": "...", "params": {{...}}}}], "explanation": "one plain sentence",
"confidence": 0.0-1.0, "evidence": [{{"segment": "S12", "quote": "exact words copied from that segment"}}], "assumptions": ["..."]}}

Rules of the game:
- Use only these step kinds. Steps run in order; the first reads the sources, each later one reads the previous result.
{_kinds_text()}
- target_table and target_field must be exactly as listed in TARGET. For a step that builds a whole entity (UNION_FILES, MATCH_MERGE) use target_field "*".
- sources must use the exact file names and column names listed in FILES. Never invent a column. If the notes need a column that is not listed, still write the rule, put the best-guess name in sources, and say so in assumptions.
- Every rule must cite the segment(s) it came from, and each quote must be copied word for word from that segment. A sentence can produce several rules; several sentences can produce one.
- One rule per target field per source file. Do not write a rule for something the notes do not say.
- You are given column names only, never data. Do not guess values that the notes do not state.
- Files whose name starts with 'vendor' are what the vendor sends back; the notes may say which column of it to use.
"""


def build_user_prompt(section: str, segments: List[Dict[str, Any]], catalog: Dict[str, List[str]], target: Dict[str, List[str]]) -> str:
    files = "\n".join(f"- {name}: {', '.join(cols)}" for name, cols in catalog.items())
    tgt = "\n".join(f"- {t}: {', '.join(cols)}" for t, cols in target.items())
    body = "\n".join(f"[{s['id']}] {s['text']}" for s in segments)
    return f"FILES (column names only):\n{files}\n\nTARGET:\n{tgt}\n\nSECTION: {section or '(no heading)'}\nNOTES:\n{body}\n\nReturn the JSON now."


def parse_model_json(reply: str) -> Dict[str, Any]:
    s = (reply or "").strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s)
    a, b = s.find("{"), s.rfind("}")
    if a < 0 or b < a:
        raise ValueError("The model's reply contained no JSON object.")
    data = json.loads(s[a:b + 1])
    if not isinstance(data, dict) or not isinstance(data.get("rules", []), list):
        raise ValueError("The model's reply is not in the expected shape.")
    return data


# ------------------------------------------------------------------------------------------------------------ validation
def _norm(s: str) -> str:
    s = str(s).replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
    return re.sub(r"\s+", " ", s).strip().lower()


def _check_step(step: Any) -> Tuple[Optional[Dict[str, Any]], str]:
    if not isinstance(step, dict) or step.get("kind") not in KINDS:
        return None, f"unknown step kind {step.get('kind') if isinstance(step, dict) else step!r}"
    spec, params = KINDS[step["kind"]], step.get("params") or {}
    if not isinstance(params, dict):
        return None, f"{step['kind']}: params must be an object"
    missing = [p for p in spec["req"] if p not in params]
    if missing:
        return None, f"{step['kind']} is missing {', '.join(missing)}"
    extra = [p for p in params if p not in spec["req"] and p not in spec["opt"]]
    if extra:
        return None, f"{step['kind']} does not take {', '.join(extra)}"
    return {"kind": step["kind"], "params": params}, ""


def _source_problems(rule_sources: List[Dict[str, str]], steps: List[Dict[str, Any]], catalog: Dict[str, List[str]]) -> List[str]:
    """Every (file, column) the rule names, wherever it names it, must exist in the catalog."""
    refs: List[Tuple[str, str]] = [(s.get("file", ""), s.get("column", "")) for s in rule_sources]

    def walk(v: Any) -> None:
        if isinstance(v, dict):
            if "file" in v and "column" in v:
                refs.append((str(v["file"]), str(v["column"])))
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    for st in steps:
        walk(st["params"])
    by_base = {}
    for name, cols in catalog.items():
        by_base.setdefault(name.split("::")[0], []).extend(cols)
    problems = []
    for f, c in refs:
        known = catalog.get(f) or by_base.get(f)
        if known is None:
            problems.append(f"file {f!r} is not among the supplied files")
        elif c and c not in known:
            problems.append(f"{f} has no column {c!r}")
    return list(dict.fromkeys(problems))


def rule_id(entity: str, field: str, steps: List[Dict[str, Any]], sources: List[Dict[str, str]]) -> str:
    raw = json.dumps([entity, field, steps, sources], sort_keys=True, default=str)
    return "R-" + hashlib.sha1(raw.encode()).hexdigest()[:8].upper()


def validate_rule(raw: Any, seg_by_id: Dict[str, Dict[str, Any]], catalog: Dict[str, List[str]], target: Dict[str, List[str]]) -> Tuple[Optional[Dict[str, Any]], str]:
    """(rule, '') or (None, reason). The reason is shown to the reviewer; a rejected rule never reaches the approval list."""
    if not isinstance(raw, dict):
        return None, "not an object"
    steps_in = raw.get("steps")
    if not isinstance(steps_in, list) or not 1 <= len(steps_in) <= MAX_STEPS:
        return None, f"a rule needs between 1 and {MAX_STEPS} steps"
    steps = []
    for st in steps_in:
        ok, why = _check_step(st)
        if not ok:
            return None, why
        steps.append(ok)
    evidence_in = raw.get("evidence")
    if not isinstance(evidence_in, list) or not evidence_in:
        return None, "no evidence: every rule must cite the sentence it came from"
    evidence = []
    for ev in evidence_in:
        seg = seg_by_id.get(str(ev.get("segment", ""))) if isinstance(ev, dict) else None
        if not seg or seg.get("heading"):
            return None, f"cited segment {ev.get('segment') if isinstance(ev, dict) else ev!r} does not exist"
        quote = str(ev.get("quote", "")).strip()
        if len(quote) < MIN_QUOTE or _norm(quote) not in _norm(seg["text"]):
            return None, f"the quote for {seg['id']} does not appear in that sentence"
        evidence.append({"segment": seg["id"], "line": seg["line"], "quote": quote, "start": seg["start"], "end": seg["end"], "sentence": seg["text"]})
    sources = [{"file": str(s.get("file", "")), "column": str(s.get("column", ""))} for s in raw.get("sources") or [] if isinstance(s, dict)]
    table, field = str(raw.get("target_table", "")), str(raw.get("target_field", ""))
    if not table or not field:
        return None, "no target table or field"
    try:
        conf = max(0.0, min(1.0, float(raw.get("confidence", 0.5))))
    except (TypeError, ValueError):
        conf = 0.5
    flags = _source_problems(sources, steps, catalog)
    if target:
        if table not in target:
            flags.append(f"target table {table!r} is not in the target schema")
        elif field != "*" and field not in target[table]:
            flags.append(f"{table} has no column {field!r}")
    if flags:
        conf = min(conf, 0.5)
    rule = {"rule_id": rule_id(table, field, steps, sources), "target_table": table, "target_field": field, "sources": sources, "steps": steps,
            "explanation": str(raw.get("explanation", ""))[:400], "confidence": round(conf, 2), "evidence": evidence,
            "assumptions": [str(a) for a in raw.get("assumptions") or []][:6], "flags": flags,
            "state": "NEEDS_REVIEW" if flags or conf < 0.6 else "VERIFIED"}
    return rule, ""


# ----------------------------------------------------------------------------------------------------- offline reader
_FALLBACK_KIND = {"VALUE_MAP": "VALUE_MAP", "DATE_FORMAT": "DATE_CONVERT", "NUMBER_CLEAN": "NUMBER_CLEAN", "CONCAT": "CONCAT", "SPLIT_PART": "SPLIT_PART",
                  "DEFAULT_IF_BLANK": "DEFAULT_IF_BLANK", "COPY": "COPY"}


def offline_rules(segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """What the older sentence-pattern reader can recognise on its own. Entity and field are unknown, so every result needs assignment."""
    from control_plane.services import rule_inference
    out = []
    for seg in segments:
        if seg.get("heading"):
            continue
        for r in rule_inference.infer(seg["text"]):
            kind = _FALLBACK_KIND.get(r.get("rule_type", ""))
            if not r.get("recognised") or not kind:
                continue
            params = dict(r["params"])
            if kind == "DATE_CONVERT":
                params = {"input_formats": params.get("input_formats", [])}
            params = {k: v for k, v in params.items() if k in KINDS[kind]["req"] + KINDS[kind]["opt"]}
            out.append({"rule_id": rule_id(seg["section"], "?", [{"kind": kind, "params": params}], []), "target_table": seg["section"], "target_field": "?", "sources": [],
                        "steps": [{"kind": kind, "params": params}], "explanation": r.get("meaning", ""), "confidence": 0.4,
                        "evidence": [{"segment": seg["id"], "line": seg["line"], "quote": seg["text"], "start": seg["start"], "end": seg["end"], "sentence": seg["text"]}],
                        "assumptions": ["Read by sentence pattern, without a model. Choose the target field."], "flags": ["target field not assigned"], "state": "NEEDS_REVIEW"})
    return out


# ------------------------------------------------------------------------------------------------------------ the engine
def infer_rules(text: str, catalog: Dict[str, List[str]], target_schema: Optional[Dict[str, Any]] = None,
                complete: Optional[Callable[[str, str], str]] = None) -> Dict[str, Any]:
    """Segment the document, ask the model section by section, verify, and report coverage.

    complete(system, user) -> reply text; pass None to use the offline reader. Returns rules, rejected (with reasons), uncovered sentences,
    per-section errors, coverage and the mode used."""
    segments = segment_document(text)
    has_headings = any(s["heading"] for s in segments)
    sentences = [s for s in segments if not s["heading"] and (s["section"] or not has_headings)]  # opening context lines are not rules
    seg_by_id = {s["id"]: s for s in segments}
    target = target_columns(target_schema)
    rules: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []
    mode = "model" if complete else "offline"
    if complete:
        sections: Dict[str, List[Dict[str, Any]]] = {}
        for s in sentences:
            sections.setdefault(s["section"], []).append(s)
        for name, segs in sections.items():
            try:
                reply = complete(SYSTEM, build_user_prompt(name, segs, catalog, target))
                data = parse_model_json(reply)
            except Exception as exc:  # a failed section is reported and the others continue
                errors.append({"section": name, "error": str(exc)[:300]})
                continue
            allowed = {s["id"] for s in segs}
            for raw in data.get("rules", []):
                rule, why = validate_rule(raw, {i: seg_by_id[i] for i in allowed}, catalog, target)
                if rule:
                    rules.append(rule)
                else:
                    rejected.append({"section": name, "reason": why, "proposal": raw if isinstance(raw, dict) else {"raw": str(raw)[:200]}})
    else:
        rules = offline_rules(segments)
    seen, unique = set(), []
    for r in rules:
        if r["rule_id"] not in seen:
            seen.add(r["rule_id"])
            unique.append(r)
    cited = {e["segment"] for r in unique for e in r["evidence"]}
    uncovered = [{"segment": s["id"], "line": s["line"], "section": s["section"], "text": s["text"]} for s in sentences if s["id"] not in cited]
    return {"mode": mode, "rules": unique, "rejected": rejected, "uncovered": uncovered, "errors": errors, "segments": segments,
            "coverage": {"sentences": len(sentences), "cited": len(sentences) - len(uncovered),
                         "percent": round(100 * (len(sentences) - len(uncovered)) / len(sentences), 1) if sentences else 0.0}}


def score_against(rules: List[Dict[str, Any]], golden: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compare proposed rules with a reference list on (table, field, first step kind). Returns precision, recall and the misses."""
    def key(r: Dict[str, Any]) -> Tuple[str, str, str]:
        return r["target_table"], r["target_field"], r["steps"][0]["kind"] if r.get("steps") else ""
    got, want = {key(r) for r in rules}, {key(r) for r in golden}
    hit = got & want
    return {"precision": round(len(hit) / len(got), 3) if got else 0.0, "recall": round(len(hit) / len(want), 3) if want else 0.0,
            "missing": sorted(want - got), "extra": sorted(got - want)}


# ------------------------------------------------------------------------------------------------- model + persistence
def model_completer(conn, http: Optional[Callable[..., Any]] = None) -> Callable[[str, str], str]:
    """complete(system, user) backed by the saved AI connection (Azure AI Foundry or the Anthropic API)."""
    from control_plane.services import ai_connection
    kw = {"http": http} if http else {}
    return lambda system, user: ai_connection.complete(conn, system, user, max_tokens=4096, **kw)


_DDL = [
    """CREATE TABLE IF NOT EXISTS rule_proposal_runs (
        run_id INTEGER NOT NULL, migration_id TEXT NOT NULL, document_name TEXT NOT NULL, document_sha1 TEXT NOT NULL,
        mode TEXT NOT NULL, rule_count INTEGER NOT NULL, rejected_count INTEGER NOT NULL, coverage_percent REAL NOT NULL,
        created_by TEXT NOT NULL, created_utc TEXT NOT NULL, result_json TEXT NOT NULL, PRIMARY KEY (migration_id, run_id))""",
    """CREATE TABLE IF NOT EXISTS rule_proposals (
        migration_id TEXT NOT NULL, rule_id TEXT NOT NULL, run_id INTEGER NOT NULL, target_table TEXT NOT NULL, target_field TEXT NOT NULL,
        rule_json TEXT NOT NULL, state TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'PROPOSED', decided_by TEXT, decided_utc TEXT, decision_note TEXT,
        PRIMARY KEY (migration_id, rule_id))""",
]


def ensure_tables(conn) -> None:
    for ddl in _DDL:
        conn.execute(ddl)


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def save_run(conn, migration_id: str, document_name: str, document_text: str, result: Dict[str, Any], actor: str) -> int:
    """Store a run and its proposals. A rule already approved or rejected by a person keeps its decision; everything else is replaced by this run's version."""
    ensure_tables(conn)
    slim = {k: result[k] for k in ("mode", "rejected", "uncovered", "errors", "coverage")}
    run_id = int(conn.execute("SELECT COALESCE(MAX(run_id), 0) + 1 AS n FROM rule_proposal_runs WHERE migration_id = ?", (migration_id,)).fetchone()["n"])
    conn.execute(
        "INSERT INTO rule_proposal_runs (run_id, migration_id, document_name, document_sha1, mode, rule_count, rejected_count, coverage_percent, created_by, created_utc, result_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (run_id, migration_id, document_name, hashlib.sha1(document_text.encode()).hexdigest(), result["mode"], len(result["rules"]), len(result["rejected"]),
         result["coverage"]["percent"], actor, _now(), json.dumps(slim)))
    for r in result["rules"]:
        decided = conn.execute("SELECT status FROM rule_proposals WHERE migration_id = ? AND rule_id = ?", (migration_id, r["rule_id"])).fetchone()
        if decided and decided["status"] != "PROPOSED":
            continue
        conn.execute("DELETE FROM rule_proposals WHERE migration_id = ? AND rule_id = ?", (migration_id, r["rule_id"]))
        conn.execute("INSERT INTO rule_proposals (migration_id, rule_id, run_id, target_table, target_field, rule_json, state) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (migration_id, r["rule_id"], run_id, r["target_table"], r["target_field"], json.dumps(r), r["state"]))
    return int(run_id)


def list_proposals(conn, migration_id: str) -> List[Dict[str, Any]]:
    ensure_tables(conn)
    rows = conn.execute("SELECT * FROM rule_proposals WHERE migration_id = ? ORDER BY target_table, target_field, rule_id", (migration_id,)).fetchall()
    return [{**json.loads(r["rule_json"]), "status": r["status"], "decided_by": r["decided_by"], "decision_note": r["decision_note"]} for r in rows]


def decide(conn, migration_id: str, rule_id_: str, decision: str, actor: str, note: str = "") -> Dict[str, Any]:
    """A person approves or rejects one proposal. A rule that needs review cannot be approved without a note saying why it is acceptable."""
    ensure_tables(conn)
    if decision not in ("APPROVED", "REJECTED"):
        raise ValueError("Decision must be APPROVED or REJECTED.")
    row = conn.execute("SELECT * FROM rule_proposals WHERE migration_id = ? AND rule_id = ?", (migration_id, rule_id_)).fetchone()
    if not row:
        raise ValueError("No such proposal.")
    if decision == "REJECTED" and not note.strip():
        raise ValueError("A note is required to reject a rule.")
    if decision == "APPROVED" and row["state"] == "NEEDS_REVIEW" and not note.strip():
        raise ValueError("This rule needs review: say why it is acceptable.")
    conn.execute("UPDATE rule_proposals SET status = ?, decided_by = ?, decided_utc = ?, decision_note = ? WHERE migration_id = ? AND rule_id = ?",
                 (decision, actor, _now(), note.strip(), migration_id, rule_id_))
    return next(p for p in list_proposals(conn, migration_id) if p["rule_id"] == rule_id_)


def approve_all_verified(conn, migration_id: str, actor: str) -> int:
    """One click for the rules that passed every check. Rules that need review are left for a person to look at."""
    ensure_tables(conn)
    cur = conn.execute("UPDATE rule_proposals SET status = 'APPROVED', decided_by = ?, decided_utc = ?, decision_note = 'Approved in bulk: all checks passed' "
                       "WHERE migration_id = ? AND state = 'VERIFIED' AND status = 'PROPOSED'", (actor, _now(), migration_id))
    return cur.rowcount
