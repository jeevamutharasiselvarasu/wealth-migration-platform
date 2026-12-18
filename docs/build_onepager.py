"""Build the one-slide summary of the Data Migration Workbench, with a 10-15 minute talk script in the speaker notes.

Usage: python docs/build_onepager.py [--shot PATH] [--out PATH]
--shot is one screenshot for the top-right panel (default: docs/screens/review_board_crop.png).
Also provides the drawing helpers used by build_deck.py. Requires python-pptx and Pillow.
"""
import argparse
import os

from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUT = os.path.join(HERE, "Data_Migration_Demo_OnePager.pptx")
DEFAULT_SHOT = os.path.join(HERE, "screens", "review_board_crop.png")

ACCENT = RGBColor(0x0F, 0x6E, 0x6E)
INK = RGBColor(0x1F, 0x29, 0x33)
GREY = RGBColor(0x5B, 0x67, 0x70)
TINT = RGBColor(0xEE, 0xF5, 0xF5)
LINE = RGBColor(0xB8, 0xC4, 0xC8)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
FONT = "Calibri"

NOTES = """TALK SCRIPT, about 12 minutes. Work through the slide in this order.

1. Purpose (2 min). When a firm acquires another firm's advisory book, the rules for moving the data live in documents and in people's heads: which codes are allowed, which accounts to hold back, which advisor system wins, what to send a vendor. A pipeline tool runs steps well, but someone must translate the document into steps by hand, and later nobody can say why a field looks the way it does. Here the document is the source of the logic.

2. How it works (2 min). One guided page. Add the files and the notes. The platform reads the notes and proposes rules, each with the exact sentence it came from. A person approves: one click for everything that passed every check, a written reason for weak guesses and for any rejection. Only approved rules run. A vendor step is handled in the page: it produces the request file, waits for the vendor's reply, and uses the returned column as the rep ID. Results load into a separate target database and are read back and checked.

3. The screenshot (1 min). This is the review board for one target table. For each field: the source column, a plain-words explanation, the quoted lines of the notes that produced it, the confidence, and who approved it.

4. How it is built (2 min). A language model, or for the bundled demo a saved response, or a simple sentence reader as a fallback, drafts rules from column names and sentence text only. Every proposal is checked: known step type, columns that exist, quoted text that really appears in the notes. Then ordinary code, a deterministic engine with 24 step types, applies the approved rules. The model never sees records and never touches data. FastAPI app, PostgreSQL or local SQLite, Docker Compose, no cloud account needed for the guided page.

5. Controls (1 min). Records stay home. A person approves. Every rule is traceable. Nothing is guessed and no generated code is executed. Every problem row is listed with file, row and reason. Roles are gated and actions are logged.

6. Using it on a deal (2 min). Before signing: read a sample of files and the written rules; fields with no rule are a ready-made diligence gap list. Build the rules by editing plain English. Rehearse on each refreshed extract; the set-aside list shrinks. Prove it: load, read back, hand compliance the rules, quotes, approvals and problem lists. Cut over, and reuse the rules on the next deal.

7. Results and honesty (1 min). On the fictional demo firm: 12 files, 6 entities, 8 target tables, 59 rules proposed, 121 accounts loaded, 38 problems caught with reasons, every table identical to the answer key, 25 of 25 read-back checks passed, 856 automated tests. Limits: a live language model has not yet been run on notes other than the demo's; the demo target supports a local file and PostgreSQL; the older ten-stage flow is still in the product. Proposed next step: a pilot on one real firm's masked sample files and notes with a connected model."""


def text(slide, x, y, w, h, paras, anchor=MSO_ANCHOR.TOP, margin=0.0, name=None):
    """paras: list of paragraphs; each is a list of (text, size, bold, color) runs or a dict with 'runs' and options."""
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    if name:
        tb.name = name
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = Inches(margin)
    tf.margin_top = tf.margin_bottom = Inches(0.02)
    for i, para in enumerate(paras):
        opts = para if isinstance(para, dict) else {"runs": para}
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = opts.get("align", PP_ALIGN.LEFT)
        if "after" in opts:
            p.space_after = Pt(opts["after"])
        for t, size, bold, color in opts["runs"]:
            r = p.add_run()
            r.text = t
            r.font.name = FONT
            r.font.size = Pt(size)
            r.font.bold = bold
            r.font.color.rgb = color
    return tb


def box(slide, x, y, w, h, fill=None, line=None, shape=MSO_SHAPE.RECTANGLE, dash=False, name=None):
    s = slide.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    if name:
        s.name = name
    if fill is None:
        s.fill.background()
    else:
        s.fill.solid()
        s.fill.fore_color.rgb = fill
    if line is None:
        s.line.fill.background()
    else:
        s.line.color.rgb = line
        s.line.width = Pt(1)
        if dash:
            from pptx.enum.dml import MSO_LINE
            s.line.dash_style = MSO_LINE.DASH
    s.shadow.inherit = False
    return s


def add_picture_fit(slide, path, x, y, w, h):
    with Image.open(path) as im:
        iw, ih = im.size
    scale = min(w / iw, h / ih)
    pw, ph = iw * scale, ih * scale
    box(slide, x, y, w, h, fill=WHITE, line=LINE)
    slide.shapes.add_picture(path, Inches(x + (w - pw) / 2), Inches(y + (h - ph) / 2), Inches(pw), Inches(ph))


def panel(s, x, y, w, h, head, lines, size=12.5, fill=TINT):
    """A titled panel; lines are paragraphs, each a string or a (bold lead, rest) pair."""
    box(s, x, y, w, h, fill=fill)
    paras = [{"runs": [(head, 13, True, ACCENT)], "after": 3}]
    for ln in lines:
        if isinstance(ln, tuple):
            paras.append({"runs": [(ln[0], size, True, INK), (ln[1], size, False, INK)], "after": 2})
        else:
            paras.append({"runs": [(ln, size, False, INK)], "after": 2})
    text(s, x + 0.12, y + 0.07, w - 0.24, h - 0.12, paras, name=head)


def build(shot, out):
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    s = prs.slides.add_slide(prs.slide_layouts[6])
    s.notes_slide.notes_text_frame.text = NOTES
    M = 0.4

    # header
    text(s, M, 0.22, 8, 0.25, [[("DATA MIGRATION WORKBENCH", 11, True, ACCENT)]], name="Product name")
    text(s, M, 0.45, 12.5, 0.5, [[("Migration logic written once, in a document. Inferred, cited, approved, run.", 25, True, INK)]], name="Headline")
    text(s, M, 0.98, 12.5, 0.4,
         [[("Purpose: ", 12, True, INK),
           ("help a firm that acquires another firm's advisory book move the data into its own systems, with every rule traceable to the sentence it came from "
            "and every problem explained.", 12, False, INK)]], name="Purpose line")

    # row 1
    y1, h1 = 1.5, 2.72
    panel(s, M, y1, 3.85, h1, "The problem", [
        "A deal delivers many files per entity from several systems: different column names, date formats and code spellings.",
        "The rules for moving them sit in a page of plain English and in people's heads, plus a vendor step.",
        ("Pipeline tool: ", "someone hand-builds every step; later nobody can say why a field looks as it does."),
        ("Here: ", "the document is the source of the logic. Edit the sentence, read again.")])
    panel(s, M + 4.0, y1, 4.7, h1, "How it works: one guided page, five steps", [
        ("1  Add files. ", "Data, notes (txt, Word, PDF, Excel), target schema."),
        ("2  Read the notes. ", "Rules proposed, each with its source line. Only column names and sentences are read, never records."),
        ("3  Confirm. ", "One click approves all that passed every check; weak guesses and rejections need a reason."),
        ("4  Run. ", "Only approved rules run. Vendor step: send account and branch, use the returned column as the rep ID."),
        ("5  Load and check. ", "Separate target database, read back and verified.")])
    add_picture_fit(s, shot, M + 8.85, y1, 3.68, h1 - 0.28)
    text(s, M + 8.85, y1 + h1 - 0.26, 3.68, 0.25, [[("Review board: each rule with the line it came from.", 10, False, GREY)]])

    # row 2
    y2, h2 = 4.32, 2.2
    panel(s, M, y2, 4.1, h2, "How it is built", [
        ("Model proposes: ", "a language model (or saved response, or sentence reader) drafts rules from names and sentences; each is checked for step type, columns and quoted text."),
        ("Engine executes: ", "deterministic code, 24 step types, no model and no generated code."),
        ("Stack: ", "FastAPI, PostgreSQL or SQLite, Docker Compose; no cloud account needed.")], size=11.5)
    panel(s, M + 4.25, y2, 3.95, h2, "Controls", [
        ("Records stay home. ", "A person approves. Roles gated, actions logged."),
        ("Every rule traceable: ", "sentence, line, confidence."),
        ("Nothing guessed: ", "bad rows set aside with file, row and reason."),
        ("Checked after load: ", "row counts, required columns, references.")], size=11.5)
    panel(s, M + 8.35, y2, 4.18, h2, "Using it on an acquisition", [
        ("Before signing: ", "read sample files and rules; fields with no rule are a diligence gap list."),
        ("Build and rehearse: ", "edit plain English, approve, re-run on each refreshed extract."),
        ("Prove it: ", "hand compliance rules, quotes, approvals and problem lists."),
        ("Cut over: ", "final run; reuse the rules on the next deal.")], size=11.5)

    # stats strip
    ys = 6.62
    stats = [("59", "rules proposed"), ("121", "accounts loaded"), ("38", "problems caught"), ("25/25", "read-back checks"), ("856", "automated tests")]
    sw = 1.55
    for i, (b, t) in enumerate(stats):
        x = M + i * (sw + 0.1)
        box(s, x, ys, sw, 0.5, fill=ACCENT)
        text(s, x + 0.05, ys + 0.02, 0.75, 0.46, [{"runs": [(b, 18, True, WHITE)], "align": PP_ALIGN.RIGHT}], anchor=MSO_ANCHOR.MIDDLE)
        text(s, x + 0.85, ys + 0.02, sw - 0.9, 0.46, [[(t, 10, False, WHITE)]], anchor=MSO_ANCHOR.MIDDLE)
    text(s, M + 5 * (sw + 0.1) + 0.05, ys - 0.02, 12.53 - 5 * (sw + 0.1) - 0.05, 0.56,
         [[("Demo: 6 entities, 12 files, 8 target tables; every table identical to the answer key.", 10.5, False, INK)]], anchor=MSO_ANCHOR.MIDDLE, name="Demo scope")
    text(s, M, 7.17, 12.5, 0.26,
         [[("Limits: ", 9.5, True, GREY),
           ("a live language model has not yet been run on notes other than the demo's; the demo target supports a local file and PostgreSQL; the older ten-stage flow is still in the product.", 9.5, False, GREY)]], name="Limits")

    prs.save(out)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--shot", default=DEFAULT_SHOT)
    ap.add_argument("--out", default=DEFAULT_OUT)
    a = ap.parse_args()
    print(build(a.shot, a.out))
