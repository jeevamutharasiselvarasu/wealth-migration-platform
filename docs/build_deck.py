"""Build the presentation deck for the Data Migration Workbench (about 13 minutes, nine slides, speaker notes on each).

Usage: python docs/build_deck.py [--out PATH]
Screens come from docs/screens/. Requires python-pptx and Pillow.
"""
import argparse
import os

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

from build_onepager import (ACCENT, GREY, INK, LINE, TINT, WHITE, add_picture_fit, box, text)

HERE = os.path.dirname(os.path.abspath(__file__))
SCREENS = os.path.join(HERE, "screens")
DEFAULT_OUT = os.path.join(HERE, "Data_Migration_Workbench_Deck.pptx")
W, H = 13.333, 7.5
AMBER = None


def new_slide(prs, title, kicker, notes):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    text(s, 0.6, 0.35, 12.1, 0.3, [[(kicker.upper(), 12, True, ACCENT)]], name="Kicker")
    text(s, 0.6, 0.65, 12.1, 0.9, [[(title, 28, True, INK)]], name="Title")
    s.notes_slide.notes_text_frame.text = notes
    return s


def footer(s, n, total):
    text(s, 0.6, 7.08, 9.0, 0.25, [[("Data Migration Workbench", 10, False, GREY)]], name="Footer")
    text(s, 11.7, 7.08, 1.0, 0.25, [{"runs": [(f"{n} / {total}", 10, False, GREY)], "align": PP_ALIGN.RIGHT}], name="Page")


def card(s, x, y, w, h, head, body, size=13, fill=TINT):
    box(s, x, y, w, h, fill=fill)
    paras = [{"runs": [(head, 15, True, ACCENT)], "after": 4}]
    for b in (body if isinstance(body, list) else [body]):
        paras.append({"runs": [(b, size, False, INK)], "after": 3})
    text(s, x + 0.18, y + 0.12, w - 0.36, h - 0.2, paras, name=head)


def arrow(s, x, y, w=0.4):
    a = s.shapes.add_shape(MSO_SHAPE.RIGHT_ARROW, Inches(x), Inches(y), Inches(w), Inches(0.3))
    a.fill.solid()
    a.fill.fore_color.rgb = LINE
    a.line.fill.background()
    a.shadow.inherit = False


def stat(s, x, y, w, big, small):
    box(s, x, y, w, 1.15, fill=ACCENT)
    text(s, x, y + 0.08, w, 0.65, [{"runs": [(big, 32, True, WHITE)], "align": PP_ALIGN.CENTER}])
    text(s, x, y + 0.72, w, 0.35, [{"runs": [(small, 13, False, WHITE)], "align": PP_ALIGN.CENTER}])


def build(out):
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(W), Inches(H)
    TOTAL = 9

    # 1 ── title and at a glance
    s = prs.slides.add_slide(prs.slide_layouts[6])
    s.notes_slide.notes_text_frame.text = (
        "About 1 minute. One sentence on purpose: when a firm acquires another firm's book, the rules for moving the data live in "
        "documents and people's heads. This platform reads those documents, proposes the rules with the exact sentence each came from, "
        "lets people approve them, runs them, and proves the result. Everything today is demonstrated on fictional data.")
    box(s, 0, 0, W, 3.9, fill=ACCENT)
    text(s, 0.8, 0.7, 11.7, 0.35, [[("Data Migration", 36, True, WHITE), ("  Workbench", 20, False, WHITE)]])
    text(s, 0.8, 1.55, 11.7, 0.7, [[("Rules read from documents, approved by people, run with proof.", 22, True, WHITE)]])
    text(s, 0.8, 2.95, 11.7, 0.7, [[("How an acquiring firm moves another firm's advisory book into its own systems, with every rule traceable to the line it came from.", 17, False, WHITE)]])
    for i, (b, t) in enumerate([("59", "rules proposed"), ("121", "accounts loaded"), ("38", "problems caught, with reasons"), ("25 / 25", "read-back checks passed")]):
        x = 0.8 + i * 3.0
        box(s, x, 4.5, 2.75, 1.4, fill=TINT)
        text(s, x, 4.6, 2.75, 0.7, [{"runs": [(b, 34, True, ACCENT)], "align": PP_ALIGN.CENTER}])
        text(s, x, 5.3, 2.75, 0.5, [{"runs": [(t, 13, False, INK)], "align": PP_ALIGN.CENTER}])
    text(s, 0.8, 6.2, 11.7, 0.6, [[("Demonstrated on a fictional acquired firm: 6 entities, 12 messy files, 1 page of plain-English notes, 1 vendor step, 8 target tables.", 14, False, GREY)]])
    footer(s, 1, TOTAL)

    # 2 ── purpose
    s = new_slide(prs, "The problem: the rules for moving a book live in documents and heads", "Why this exists",
                  "About 2 minutes. Walk the left column as a story: a typical deal delivers many files from several systems, with different column names, date formats and code spellings, "
                  "plus a page of rules somebody wrote in an email. Then the right column: a pipeline or dataflow tool is excellent at running steps, but someone has to translate the "
                  "document into steps by hand, and later nobody can say why a field looks the way it does. Here the document is the source of the logic.")
    card(s, 0.6, 1.7, 5.9, 4.9, "What arrives in a real acquisition", [
        "Many files per entity, from more than one system: two advisor systems, accounts split from their owners, transactions as CSV and Excel.",
        "Different column names, date formats and spellings of the same code.",
        "A page of rules in plain English: which codes are allowed, which accounts to hold back, which advisor system wins.",
        "A third party in the loop: send account number and branch code to a vendor, and use the column it returns as the rep ID.",
        "A deadline, and a regulator-facing need to explain every number."], size=16)
    box(s, 6.9, 1.7, 5.85, 4.9, fill=None, line=LINE)
    text(s, 7.1, 1.8, 5.5, 0.4, [[("Pipeline tool versus this platform", 15, True, ACCENT)]])
    rows = [("", "Pipeline or dataflow", "This platform"),
            ("Where logic lives", "Hand-built steps", "A document, inferred into rules"),
            ("Why a field looks like it does", "Ask the builder", "Click: the sentence it came from"),
            ("Change a rule", "Edit and retest steps", "Edit the sentence, read again"),
            ("Bad rows", "Fail or vanish", "Set aside with file, row and reason"),
            ("Sign-off", "Outside the tool", "Approval per rule, audited")]
    for i, r in enumerate(rows):
        y = 2.3 + i * 0.7
        if i == 0:
            box(s, 7.1, y, 5.45, 0.5, fill=TINT)
        for j, (cell, cx, cw) in enumerate(zip(r, (7.15, 9.05, 11.0), (1.9, 1.9, 1.6))):
            text(s, cx, y + 0.05, cw - 0.05, 0.6, [[(cell, 11 if j else 11, i == 0 or j == 0, INK if j != 2 or i == 0 else ACCENT)]])
    footer(s, 2, TOTAL)

    # 3 ── what it is: five steps + screen
    s = new_slide(prs, "What it is: one guided page, five steps, approval before any run", "The platform",
                  "About 2 minutes. This is the page people actually use. Add files, read the notes, confirm, run, load and check. "
                  "The screenshot is the review board: for the account type field you can see the source column, a plain-words explanation, and the quoted lines of the notes that produced it, with a confidence and the approver. "
                  "Make the point that most rules are approved in one click, and the two weaker name-based guesses needed a written reason.")
    steps = [("1  Add files", "Data files, the notes (txt, Word, PDF, Excel), the target schema."),
             ("2  Read the notes", "Rules proposed. Only column names and sentence text are read, never records."),
             ("3  Confirm", "Every rule shows its source line. Approve all that passed checks, or decide one by one."),
             ("4  Run", "Only approved rules run. A vendor step is handled in the page."),
             ("5  Load and check", "Into a separate target database, then read back and verified.")]
    for i, (h, b) in enumerate(steps):
        y = 1.7 + i * 1.02
        box(s, 0.6, y, 4.6, 0.92, fill=TINT)
        text(s, 0.75, y + 0.06, 4.35, 0.85, [{"runs": [(h, 14, True, ACCENT)], "after": 1}, {"runs": [(b, 12, False, INK)]}])
    add_picture_fit(s, os.path.join(SCREENS, "review_board_crop.png"), 5.5, 1.7, 7.25, 4.9)
    text(s, 5.5, 6.65, 7.25, 0.3, [[("Review board: each rule with the line of the notes it came from.", 11, False, GREY)]])
    footer(s, 3, TOTAL)

    # 4 ── inference example
    s = new_slide(prs, "How a sentence becomes a rule: the vendor rep ID example", "Rule inference with citations",
                  "About 2 minutes. This is the differentiator, so slow down. Left: the sentences exactly as the business wrote them. Middle: the structured rule the platform proposes: which columns go to the vendor, which returned column becomes the rep ID, how rows are matched, and what happens when the vendor returns nothing. "
                  "Right: what happened when it ran, including the three accounts the vendor did not know, which were loaded with a blank rep ID and reported rather than guessed. "
                  "Mention checks before a rule is shown: the step type must be known, columns must exist, and the quoted text must really appear in the document.")
    box(s, 0.6, 1.7, 3.9, 4.6, fill=TINT)
    text(s, 0.8, 1.8, 3.5, 4.4, [
        {"runs": [("What the business wrote", 14, True, ACCENT)], "after": 6},
        {"runs": [("“We take the account number from the accounts file and the branch code of that account's advisor, and send those two columns to the vendor.”", 16, False, INK)], "after": 8},
        {"runs": [("“In that file there is a column called X_REF_CD, and that is what we use as the rep ID for the account.”", 16, False, INK)], "after": 8},
        {"runs": [("“Match the vendor's rows on both the account number and the branch.”", 16, False, INK)]}], name="Document text")
    arrow(s, 4.6, 3.75)
    box(s, 5.1, 1.7, 3.9, 4.6, fill=None, line=ACCENT)
    text(s, 5.3, 1.8, 3.5, 4.4, [
        {"runs": [("The rule it proposes", 14, True, ACCENT)], "after": 6},
        {"runs": [("TARGET_ACCOUNT.REP_ID", 16, True, INK)], "after": 4},
        {"runs": [("Step: VENDOR_ENRICH", 16, False, INK)], "after": 3},
        {"runs": [("Sends: ACCT_NO and the advisor's BRANCH_CD", 16, False, INK)], "after": 3},
        {"runs": [("Takes back: X_REF_CD", 16, False, INK)], "after": 3},
        {"runs": [("Matches on: account and branch", 16, False, INK)], "after": 3},
        {"runs": [("If missing: blank it and report", 16, False, INK)], "after": 8},
        {"runs": [("Confidence 90%, all quotes verified, four sentences cited.", 14, False, GREY)]}], name="Rule")
    arrow(s, 9.1, 3.75)
    box(s, 9.6, 1.7, 3.15, 4.6, fill=TINT)
    text(s, 9.8, 1.8, 2.8, 4.4, [
        {"runs": [("What happened", 14, True, ACCENT)], "after": 6},
        {"runs": [("Run 1: waiting on the vendor; the request file is ready to send.", 16, False, INK)], "after": 6},
        {"runs": [("Run 2: vendor file added; 118 accounts got a rep ID.", 16, False, INK)], "after": 6},
        {"runs": [("3 accounts the vendor did not know: loaded blank and reported with file and row.", 16, False, INK)]}], name="Outcome")
    text(s, 0.6, 6.4, 12.1, 0.5, [[("Checked before a rule is shown: known step type, columns that exist, quoted text that really appears in the notes. Rules that fail are dropped and listed.", 14, False, GREY)]])
    footer(s, 4, TOTAL)

    # 5 ── architecture
    s = new_slide(prs, "How it is built: a model proposes, a deterministic engine executes", "Architecture",
                  "About 2 minutes. Follow the top row left to right. Files and notes go in. The notes are split into numbered sentences and sent, with column names and the target schema only, to a language model or, for the bundled demo, a saved response, or the older sentence-pattern reader as a fallback. "
                  "What comes back is validated and stored as proposals. People approve. Then the engine, which is ordinary code with 24 step types and no model and no code evaluation, applies approved rules and writes the target. "
                  "Stress the split: the model never sees records and never touches data; the engine never guesses. Bottom: the stack, and that the guided page needs no cloud account.")
    cols = [("Inputs", ["Source files (csv, xlsx)", "Business notes (txt, Word, PDF, Excel)", "Target schema (json)", "Vendor return file"]),
            ("Read the notes", ["Split into numbered sentences", "Model drafts rules from column names and sentences only", "Offline sentence reader as fallback", "Validate: step type, columns, quoted text"]),
            ("Review", ["Proposals stored with source line, confidence, assumptions", "Name-based mappings for plain copies", "Approve or reject; notes required", "Audit log"]),
            ("Execute", ["Deterministic engine, 24 step types", "Row sources: union, name-matched merge", "Vendor round trip", "Problems set aside with file and row"]),
            ("Target", ["Separate dm_demo database", "Read back: row counts, required columns, references", "Load log in the app database"])]
    cw, gap = 2.3, 0.15
    for i, (h, items) in enumerate(cols):
        x = 0.6 + i * (cw + gap)
        box(s, x, 1.75, cw, 3.65, fill=TINT if i != 3 else ACCENT)
        c_head = INK if i != 3 else WHITE
        text(s, x + 0.12, 1.82, cw - 0.24, 3.5, [{"runs": [(h, 15, True, ACCENT if i != 3 else WHITE)], "after": 5}] + [{"runs": [("• " + t, 14, False, c_head)], "after": 6} for t in items], name=h)
    box(s, 0.6, 5.6, 12.1, 1.3, fill=None, line=LINE)
    text(s, 0.8, 5.68, 11.7, 1.2, [
        {"runs": [("Stack and hosting", 14, True, ACCENT)], "after": 3},
        {"runs": [("FastAPI web app with server-rendered pages. PostgreSQL (or a local SQLite file) for files, proposals, runs and logs; a separate database for the target. "
                   "Runs with Docker Compose and no cloud account for the guided page. Azure Blob and Data Factory remain optional in the older pipeline. "
                   "Role-gated routes, audit events, 856 automated tests, a generated dataset with an answer key.", 12, False, INK)]}], name="Stack")
    footer(s, 5, TOTAL)

    # 6 ── controls
    s = new_slide(prs, "Why a firm can trust it: models propose, people decide", "Controls",
                  "About 1.5 minutes. These are the answers to the questions compliance and the client's technology team will ask. Pick two to say aloud: records never leave to a model; and nothing runs until a person approves, with a reason required for any rejection or weak match.")
    items = [("Records stay home", "Only column names and the notes' sentences are read by a model. Never rows or values."),
             ("A person approves", "Only approved rules run. Weak matches need a written reason; rejections always do."),
             ("Every rule is traceable", "The exact sentence, its line number and a confidence travel with each rule."),
             ("Nothing is guessed", "The engine applies fixed step types. No generated code is ever executed."),
             ("Problems are reported", "Every held, rejected or blanked row is listed with file, row and why. Downloadable."),
             ("Roles and audit", "Analyst and IMO Lead run; approvers decide; admin cannot see migration data. Actions are logged."),
             ("Safe downloads", "Spreadsheet formulas are neutralised in every CSV export."),
             ("Checked after loading", "The target is read back, so a bad load is caught and a reload repairs it.")]
    for i, (h, b) in enumerate(items):
        x = 0.6 + (i % 4) * 3.05
        y = 1.75 + (i // 4) * 2.55
        card(s, x, y, 2.9, 2.35, h, b, size=15)
    footer(s, 6, TOTAL)

    # 7 ── results
    s = new_slide(prs, "Proof on the demo: every table matches the answer key", "Results",
                  "About 2 minutes. The demo data was generated with deliberate problems and an answer key, so we can say exactly what a correct migration must load and must report. "
                  "Read the right-hand list: bad account type codes rejected, orphan clients rejected, accounts without a vendor match loaded blank and reported, one model whose weights add to 99 held whole, and the transactions and owners of held-back accounts held with them. "
                  "The screenshot is the results page; the last column says identical for all eight tables.")
    add_picture_fit(s, os.path.join(SCREENS, "results_crop.png"), 0.6, 1.7, 6.4, 4.0)
    for i, (b, t) in enumerate([("12", "advisors"), ("81", "clients"), ("40", "households"), ("121", "accounts"), ("663", "transactions")]):
        x = 0.6 + i * 1.3
        box(s, x, 5.85, 1.2, 1.0, fill=TINT)
        text(s, x, 5.9, 1.2, 0.5, [{"runs": [(b, 22, True, ACCENT)], "align": PP_ALIGN.CENTER}])
        text(s, x, 6.4, 1.2, 0.4, [{"runs": [(t, 11, False, INK)], "align": PP_ALIGN.CENTER}])
    card(s, 7.3, 1.7, 5.45, 5.15, "38 problems, each with file, row and reason", [
        "2 accounts with an unapproved type code: rejected.",
        "2 accounts whose client is in no file: rejected.",
        "3 accounts the vendor did not know: loaded with a blank rep ID, reported.",
        "1 model whose weights add to 99: held whole, not partly loaded.",
        "30 owner and transaction rows belonging to held-back accounts: held with them.",
        "Result: all 8 tables identical to the answer key; all 25 checks on the loaded database passed."], size=16)
    footer(s, 7, TOTAL)

    # 8 ── acquisition use
    s = new_slide(prs, "How a firm uses it in an acquisition", "Using it on a deal",
                  "About 2 minutes. Frame it as a repeatable method across a deal. Diligence: you get the notes and a sample of files early, and the platform tells you which fields have no rule, which is a diligence finding in itself. "
                  "Rehearsal: each time the acquired firm sends a refreshed extract you re-run it, and the problem list shrinks. Cutover: the final run, the answer to what was held back, and the audit trail go to compliance. "
                  "Close with who does what: analysts load and run, the IMO lead and domain experts approve, validators check the result.")
    phases = [("Before signing", "Get a sample of files and the written rules. Read them in. Fields with no rule are listed: a ready-made diligence gap list."),
              ("Build the rules", "Edit the notes in plain English, read again, approve. Weak guesses get a written reason. No one writes transformation code."),
              ("Rehearse", "Run on each refreshed extract. Send the vendor file, add the reply, run again. The set-aside list shrinks each cycle."),
              ("Prove it", "Load the target, read it back, compare to expectations. Hand compliance the rules, quotes, approvals and problem lists."),
              ("Cut over and keep going", "Final run on the cutover extract. Held-back rows go to owners with reasons. The same rules serve the next acquisition.")]
    pw = 2.3
    for i, (h, b) in enumerate(phases):
        x = 0.6 + i * (pw + 0.15)
        box(s, x, 1.75, pw, 0.5, fill=ACCENT)
        text(s, x + 0.1, 1.8, pw - 0.2, 0.4, [[(f"{i + 1}  {h}", 13, True, WHITE)]])
        box(s, x, 2.25, pw, 2.5, fill=TINT)
        text(s, x + 0.12, 2.33, pw - 0.24, 2.4, [[(b, 14, False, INK)]])
    box(s, 0.6, 5.0, 12.1, 1.9, fill=None, line=LINE)
    text(s, 0.8, 5.08, 11.7, 1.8, [
        {"runs": [("Who does what", 14, True, ACCENT)], "after": 4},
        {"runs": [("Migration analyst: ", 14, True, INK), ("loads files, reads the notes, runs.   ", 14, False, INK),
                  ("IMO lead: ", 14, True, INK), ("approves rules, loads the target.   ", 14, False, INK)],
         "after": 3},
        {"runs": [("Domain expert: ", 14, True, INK), ("answers what a rule should mean.   ", 14, False, INK),
                  ("Validation specialist: ", 14, True, INK), ("checks results against expectations.   ", 14, False, INK),
                  ("Platform admin: ", 14, True, INK), ("connects a model and infrastructure; sees no client data.", 14, False, INK)]}], name="Roles")
    footer(s, 8, TOTAL)

    # 9 ── what we built, limits, next
    s = new_slide(prs, "What we built, what is honest to say today, and what is next", "Status",
                  "About 1.5 minutes. Left: how the work was staged, each phase committed with tests, 856 in total. Middle: the limits, stated plainly so nobody discovers them in the room: a live model has not yet been run on other people's notes, the demo target supports a local file and PostgreSQL, and the older ten-stage flow is still there behind a fold. "
                  "Right: the ask. Offer a pilot on one real acquired firm's sample files and notes, with a connected model, and a decision on the target system adapter.")
    built = ["Neutral rebrand; all earlier client and product names removed from the demo",
             "Fictional acquired firm: 12 files, notes, vendor step, answer key",
             "Rule inference with citations, validation and approvals",
             "Execution engine: 24 step types, vendor round trip, problem reporting",
             "One guided Migration page, name-based mapping proposals",
             "Separate dm_demo target database with read-back checks",
             "Runs in Docker; walkthrough document; 856 tests"]
    text(s, 0.6, 1.7, 4.6, 0.4, [[("What we built", 15, True, ACCENT)]])
    text(s, 0.6, 2.15, 4.6, 4.7, [{"runs": [("✓  " + t, 15, False, INK)], "after": 9} for t in built])
    card(s, 5.45, 1.7, 3.6, 5.15, "Honest limits", [
        "A live language model has not been run on notes other than the demo's; the demo uses a saved response.",
        "The demo target supports a local file and PostgreSQL, not Azure SQL.",
        "The older ten-stage flow and its pilot data model are still in the product.",
        "Unusual rule wording will need a review pass; unreadable sentences are listed, not skipped silently."], size=15)
    card(s, 9.25, 1.7, 3.5, 5.15, "Proposed next steps", [
        "Pilot on one real firm's sample files and notes, masked.",
        "Connect a model and measure how many rules come back first time.",
        "Add a target adapter for the firm's real system.",
        "Retire the old flow; keep one guided path.",
        "Scheduled re-runs on each refreshed extract."], size=15)
    footer(s, 9, TOTAL)

    prs.save(out)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=DEFAULT_OUT)
    print(build(ap.parse_args().out))
