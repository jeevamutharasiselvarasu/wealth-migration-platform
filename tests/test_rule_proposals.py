"""Rule inference with citations: the checks around the model are what is tested; the model itself is faked from a reference answer."""
import json
import re
from pathlib import Path

import pytest

from control_plane.services import rule_proposals as rp

DEMO = Path(__file__).resolve().parents[1] / "demo_data"
NOTES = (DEMO / "reference" / "migration_notes.txt").read_text(encoding="utf-8")
GOLDEN = json.loads((DEMO / "expected" / "golden_rules.json").read_text(encoding="utf-8"))
SCHEMA = json.loads((DEMO / "target_schema.json").read_text(encoding="utf-8"))


def _catalog():
    files = {}
    for sub in ("source", "reference", "vendor"):
        for p in (DEMO / sub).iterdir():
            if p.suffix in (".csv", ".xlsx"):
                files[p.name] = p.read_bytes()
    return rp.catalog_from_files(files)


CATALOG = _catalog()


def fake_model(mutate=None):
    """Answers like a good model: for the section named in the prompt, the reference rules with segment ids looked up from the prompt."""
    def complete(system, user):
        section = re.search(r"^SECTION: (.*)$", user, re.M).group(1)
        ids = {m.group(2): m.group(1) for m in re.finditer(r"^\[(S\d+)\] (.*)$", user, re.M)}
        rules = []
        for g in GOLDEN.get(section, []):
            r = {k: v for k, v in g.items() if k != "evidence"}
            r["evidence"] = [{"segment": ids[e["segment_text"]], "quote": e["quote"]} for e in g["evidence"] if e["segment_text"] in ids]
            rules.append(r)
        if mutate:
            rules = mutate(section, rules)
        return "```json\n" + json.dumps({"rules": rules}) + "\n```"
    return complete


def test_the_notes_split_into_numbered_sentences_under_headings():
    segs = rp.segment_document(NOTES)
    sections = [s["text"] for s in segs if s["heading"]]
    assert [h.split(" - ")[0] for h in sections] == ["HOUSEHOLDS", "CLIENTS", "ADVISORS", "ACCOUNTS", "REP IDS", "MODELS", "TRANSACTIONS"]
    s = next(x for x in segs if "X_REF_CD" in x["text"])
    assert s["section"] == "REP IDS" and NOTES[s["start"]:s["end"]] == s["text"]  # offsets point back into the original document


def test_catalog_holds_column_names_only():
    assert CATALOG["accounts.csv"][:3] == ["ACCT_NO", "CLIENT_NO", "HH_ID"]
    assert CATALOG["crosswalks.xlsx::Offices"] == ["OFFICE_NM", "BRANCH_CD"]
    assert CATALOG["transactions_2025.xlsx"][:3] == ["Ref", "Account", "Trade Date"]
    assert "AC-100207" not in json.dumps(CATALOG)


def test_a_good_model_yields_every_reference_rule_verified_with_citations():
    out = rp.infer_rules(NOTES, CATALOG, SCHEMA, fake_model())
    assert out["mode"] == "model" and not out["errors"] and not out["rejected"], out["rejected"][:2]
    want = sum(len(v) for v in GOLDEN.values())
    assert len(out["rules"]) == want
    assert all(r["state"] == "VERIFIED" and r["evidence"] and not r["flags"] for r in out["rules"]), [r for r in out["rules"] if r["flags"]][:1]
    score = rp.score_against(out["rules"], [dict(g, steps=g["steps"]) for v in GOLDEN.values() for g in v])
    assert score["recall"] == 1.0 and score["precision"] == 1.0


def test_the_vendor_rule_cites_the_sentences_it_came_from():
    out = rp.infer_rules(NOTES, CATALOG, SCHEMA, fake_model())
    rep = next(r for r in out["rules"] if r["target_field"] == "REP_ID")
    step = rep["steps"][0]
    assert step["kind"] == "VENDOR_ENRICH" and step["params"]["return_column"] == "X_REF_CD"
    quotes = " ".join(e["quote"] for e in rep["evidence"])
    assert "send those two columns to the vendor" in quotes and "X_REF_CD" in quotes
    assert all(NOTES[e["start"]:e["end"]] == e["sentence"] and e["quote"].lower() in e["sentence"].lower() for e in rep["evidence"])


def test_uncovered_sentences_are_reported_not_ignored():
    out = rp.infer_rules(NOTES, CATALOG, SCHEMA, fake_model())
    texts = " ".join(u["text"] for u in out["uncovered"])
    assert "Status is a single letter in their system" in texts  # context sentence, no rule of its own
    assert out["coverage"]["cited"] + len(out["uncovered"]) == out["coverage"]["sentences"]
    assert out["coverage"]["percent"] > 70
    assert not any(u["section"] == "" for u in out["uncovered"])  # the opening lines are context, not rules


def _tamper(section, rules):
    if section == "HOUSEHOLDS":
        rules[0]["evidence"][0]["quote"] = "this sentence says nothing of the kind"          # hallucinated quote
        rules[1]["steps"] = [{"kind": "TELEPORT", "params": {}}]                               # unknown step kind
        rules[2]["steps"] = [{"kind": "DATE_CONVERT", "params": {}}]                           # missing parameter
        rules[3]["evidence"] = []                                                              # no citation
        rules[4]["sources"] = [{"file": "hh_members.csv", "column": "NOT_A_COLUMN"}]           # invented column
    return rules


def test_the_checks_reject_what_a_model_makes_up():
    out = rp.infer_rules(NOTES, CATALOG, SCHEMA, fake_model(_tamper))
    reasons = " | ".join(r["reason"] for r in out["rejected"])
    assert "does not appear in that sentence" in reasons and "unknown step kind" in reasons and "missing input_formats" in reasons and "no evidence" in reasons
    assert len(out["rejected"]) == 4
    flagged = next(r for r in out["rules"] if r["target_field"] == "PRIMARY_CLIENT_ID")
    assert flagged["state"] == "NEEDS_REVIEW" and any("NOT_A_COLUMN" in f for f in flagged["flags"]) and flagged["confidence"] <= 0.5
    household_rejected = [r for r in out["rejected"] if r["section"] == "HOUSEHOLDS"]
    assert len(household_rejected) == 4


def test_a_citation_from_another_section_is_refused():
    def cross(section, rules):
        if section == "MODELS":
            rules[0]["evidence"][0]["segment"] = "S1"  # an opening-context sentence, not part of this section's notes
        return rules
    out = rp.infer_rules(NOTES, CATALOG, SCHEMA, fake_model(cross))
    assert any("does not exist" in r["reason"] for r in out["rejected"])


def test_a_failing_section_does_not_stop_the_others():
    inner = fake_model()

    def flaky(system, user):
        if "SECTION: CLIENTS" in user:
            raise ValueError("model unavailable")
        if "SECTION: MODELS" in user:
            return "no json here"
        return inner(system, user)
    out = rp.infer_rules(NOTES, CATALOG, SCHEMA, flaky)
    assert {e["section"] for e in out["errors"]} == {"CLIENTS", "MODELS"}
    assert any(r["target_table"] == "TARGET_ACCOUNT" for r in out["rules"])


def test_prompt_sends_names_and_sentences_but_no_record_values():
    seen = []
    rp.infer_rules(NOTES, CATALOG, SCHEMA, lambda s, u: seen.append(u) or '{"rules": []}')
    blob = "\n".join(seen)
    assert "ACCT_NO" in blob and "TARGET_ACCOUNT" in blob and "X_REF_CD" in blob
    for value in ("AC-100207", "CL-1001", "advisory-demo.test", "REP-B200"):
        assert value not in blob


def test_offline_reader_recognises_some_sentences_and_marks_them_for_review():
    out = rp.infer_rules(NOTES, CATALOG, SCHEMA, None)
    assert out["mode"] == "offline"
    assert all(r["state"] == "NEEDS_REVIEW" and r["target_field"] == "?" for r in out["rules"])
    assert not any(r["steps"][0]["kind"] == "VENDOR_ENRICH" for r in out["rules"])  # prose like the vendor rule needs the model
    assert len(out["uncovered"]) > 40


def test_document_loader_reads_text_and_spreadsheets():
    assert "HOUSEHOLDS" in rp.load_document_text("n.txt", NOTES.encode())
    text = rp.load_document_text("crosswalks.xlsx", (DEMO / "reference" / "crosswalks.xlsx").read_bytes())
    assert "CUSTODIANS" in text and "C01 | Schwab" in text


@pytest.mark.parametrize("kind", sorted(rp.KINDS))
def test_every_kind_is_documented_in_the_prompt(kind):
    assert f"- {kind}:" in rp.SYSTEM


def _conn():
    import sqlite3
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    return c


def test_runs_are_saved_and_people_decide_each_proposal():
    c = _conn()
    out = rp.infer_rules(NOTES, CATALOG, SCHEMA, fake_model(_tamper))
    run = rp.save_run(c, "MIG-1", "migration_notes.txt", NOTES, out, "analyst@example.test")
    assert run == 1 and len(rp.list_proposals(c, "MIG-1")) == len(out["rules"])
    flagged = next(p for p in rp.list_proposals(c, "MIG-1") if p["state"] == "NEEDS_REVIEW")
    with pytest.raises(ValueError):
        rp.decide(c, "MIG-1", flagged["rule_id"], "APPROVED", "lead@example.test")      # needs a reason
    with pytest.raises(ValueError):
        rp.decide(c, "MIG-1", flagged["rule_id"], "REJECTED", "lead@example.test", " ")  # reject needs a note
    n = rp.approve_all_verified(c, "MIG-1", "lead@example.test")
    after = rp.list_proposals(c, "MIG-1")
    assert n == sum(1 for p in after if p["status"] == "APPROVED") and all(p["status"] == "PROPOSED" for p in after if p["state"] == "NEEDS_REVIEW")
    ok = rp.decide(c, "MIG-1", flagged["rule_id"], "APPROVED", "lead@example.test", "Column is named differently in the real file")
    assert ok["status"] == "APPROVED" and ok["decided_by"] == "lead@example.test"


def test_rerunning_inference_keeps_decisions_a_person_already_made():
    c = _conn()
    out = rp.infer_rules(NOTES, CATALOG, SCHEMA, fake_model())
    rp.save_run(c, "MIG-1", "n.txt", NOTES, out, "a@example.test")
    rp.approve_all_verified(c, "MIG-1", "lead@example.test")
    rp.save_run(c, "MIG-1", "n.txt", NOTES, rp.infer_rules(NOTES, CATALOG, SCHEMA, fake_model()), "a@example.test")
    assert all(p["status"] == "APPROVED" for p in rp.list_proposals(c, "MIG-1"))


def test_model_completer_uses_the_saved_connection():
    seen = {}

    class R:
        status_code = 200

        def json(self):
            return {"content": [{"type": "text", "text": '{"rules": []}'}]}

    def http(method, url, **kw):
        seen["url"] = url
        return R()
    import os
    from control_plane.services import ai_connection as ai
    c = _conn()
    os.environ["AI_ANTHROPIC_API_KEY"] = "test-key-not-real"
    try:
        ai.save(c, "admin@example.test", {"provider": "anthropic", "deployment": "claude-sonnet-5-5", "key_env_var": "AI_ANTHROPIC_API_KEY", "endpoint": "", "api_version": ""})
        c.execute("UPDATE ai_connection_config SET status = 'CONNECTED'")
        assert rp.model_completer(c, http)("sys", "user") == '{"rules": []}' and seen["url"].startswith("https://api.anthropic.com")
    finally:
        os.environ.pop("AI_ANTHROPIC_API_KEY", None)
