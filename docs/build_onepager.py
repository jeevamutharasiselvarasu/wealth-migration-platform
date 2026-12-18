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


def chevron(s, x, y, w, h, fill, first=False):
    shp = box(s, x, y, w, h, fill=fill, shape=MSO_SHAPE.PENTAGON if first else MSO_SHAPE.CHEVRON)
    return shp


def build(shot, out):
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    s = prs.slides.add_slide(prs.slide_layouts[6])
    s.notes_slide.notes_text_frame.text = NOTES
    M = 0.45
    LIGHT = RGBColor(0xCF, 0xE6, 0xE6)
    SOFT = RGBColor(0xF6, 0xF9, 0xF9)

    # header band
    box(s, 0, 0, 13.333, 1.55, fill=ACCENT, name="Header band")
    text(s, M, 0.2, 9, 0.28, [[("DATA MIGRATION WORKBENCH", 12, True, LIGHT)]], name="Product name")
    text(s, M, 0.48, 12.4, 0.55, [[("Migration logic written once, in a document. Inferred, cited, approved, run.", 28, True, WHITE)]], name="Headline")
    text(s, M, 1.06, 12.4, 0.4, [[("Purpose: move an acquired firm's advisory book into your systems, with every rule traceable to the sentence it came from and every problem explained.", 14, False, WHITE)]], name="Purpose line")

    # five-step flow
    steps = [("1  Add files", "Data, notes, schema"), ("2  Read the notes", "Rules proposed and cited"), ("3  Confirm", "A person approves"),
             ("4  Run", "Approved rules only"), ("5  Load and check", "Read back and verified")]
    sw, sy, sh = 2.62, 1.8, 1.0
    for i, (h, b) in enumerate(steps):
        x = M + i * (sw - 0.12)
        chevron(s, x, sy, sw, sh, ACCENT if i % 2 == 0 else RGBColor(0x2B, 0x8A, 0x8A), first=(i == 0))
        text(s, x + (0.25 if i == 0 else 0.5), sy + 0.12, sw - 0.85, sh - 0.2,
             [{"runs": [(h, 15, True, WHITE)], "after": 1}, {"runs": [(b, 12, False, WHITE)]}], anchor=MSO_ANCHOR.MIDDLE, name=h)

    # middle row
    ym, hm = 3.0, 3.35
    add_picture_fit(s, shot, M, ym, 4.25, 2.95)
    text(s, M, ym + 3.0, 4.25, 0.3, [[("Review board: every rule shows the line of the notes it came from.", 11, False, GREY)]], name="Caption")

    # how it is built: three layers
    bx = M + 4.5
    text(s, bx, ym - 0.03, 4.1, 0.3, [[("How it is built", 15, True, ACCENT)]], name="Built head")
    layers = [("Model proposes", "Drafts rules from column names and sentences only. Checked for step type, columns and quoted text."),
              ("People decide", "One click for what passed every check; a written reason for weak guesses and rejections."),
              ("Engine executes", "Deterministic code, 24 step types. No model, no generated code. Bad rows set aside with a reason.")]
    for i, (h, b) in enumerate(layers):
        y = ym + 0.35 + i * 0.95
        box(s, bx, y, 0.12, 0.87, fill=ACCENT)
        box(s, bx + 0.12, y, 3.98, 0.87, fill=SOFT, line=LINE)
        text(s, bx + 0.25, y + 0.03, 3.78, 0.84, [{"runs": [(h, 13, True, INK)], "after": 1}, {"runs": [(b, 11, False, INK)]}], name=h)
    text(s, bx, ym + 3.25, 4.1, 0.3, [[("FastAPI, PostgreSQL or SQLite, Docker. No cloud account needed.", 11, False, GREY)]], name="Stack")

    # acquisition use
    ax = M + 8.85
    text(s, ax, ym - 0.03, 3.9, 0.3, [[("Using it on an acquisition", 15, True, ACCENT)]], name="Use head")
    phases = [("Before signing", "Read sample files and rules; fields with no rule are your diligence gap list."),
              ("Build and rehearse", "Edit plain English, approve, re-run on each refreshed extract."),
              ("Prove it", "Compliance gets the rules, quotes, approvals and problem lists."),
              ("Cut over", "Final run; reuse the rules on the next deal.")]
    for i, (h, b) in enumerate(phases):
        y = ym + 0.35 + i * 0.7
        c = box(s, ax, y + 0.05, 0.42, 0.42, fill=ACCENT, shape=MSO_SHAPE.OVAL)
        text(s, ax, y + 0.09, 0.42, 0.35, [{"runs": [(str(i + 1), 14, True, WHITE)], "align": PP_ALIGN.CENTER}])
        text(s, ax + 0.52, y, 3.4, 0.68, [{"runs": [(h, 13, True, INK)], "after": 0}, {"runs": [(b, 11, False, INK)]}], name=h)

    # proof strip
    ys = 6.5
    box(s, 0, ys - 0.05, 13.333, 1.05, fill=TINT)
    stats = [("59", "rules proposed"), ("121", "accounts loaded"), ("38", "problems caught"), ("25/25", "read-back checks"), ("856", "automated tests")]
    for i, (b, t) in enumerate(stats):
        x = M + i * 1.78
        text(s, x, ys, 1.7, 0.5, [{"runs": [(b, 26, True, ACCENT)], "align": PP_ALIGN.LEFT}], name=t)
        text(s, x, ys + 0.5, 1.7, 0.28, [[(t, 11, False, INK)]])
    text(s, M + 5 * 1.78 + 0.1, ys + 0.02, 3.2, 0.8, [[("Demo: 6 entities, 12 files, 8 target tables. Every table identical to the answer key.", 12, False, INK)]], name="Demo scope")
    text(s, M, ys + 0.82, 12.4, 0.2, [[("Limits: a live language model has not yet been run on notes other than the demo's; the demo target supports a local file and PostgreSQL; the older ten-stage flow is still in the product.", 9, False, GREY)]], name="Limits")

    prs.save(out)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--shot", default=DEFAULT_SHOT)
    ap.add_argument("--out", default=DEFAULT_OUT)
    a = ap.parse_args()
    print(build(a.shot, a.out))
