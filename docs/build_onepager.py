"""Build the one-slide executive summary of the Data Migration Workbench.

Usage:
    python build_onepager.py [--shot PATH ...] [--out PATH]

Up to two PNG screenshots (--shot, repeatable) are placed in the right-hand
'Product screens' panel. With none, a neutral 'Screenshots' placeholder shows.
Requires: python-pptx, Pillow.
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

ACCENT = RGBColor(0x0F, 0x6E, 0x6E)
INK = RGBColor(0x1F, 0x29, 0x33)
GREY = RGBColor(0x5B, 0x67, 0x70)
TINT = RGBColor(0xEE, 0xF5, 0xF5)
LINE = RGBColor(0xB8, 0xC4, 0xC8)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
FONT = "Calibri"

LEFT_X, LEFT_W = 0.5, 7.7
RIGHT_X, RIGHT_W = 8.55, 4.28

STEPS = [
    ("Add files",
     "12 messy source files, notes in plain English, and the target schema."),
    ("Read the notes",
     "Rules are proposed. Only column names and sentence text leave the app, never records."),
    ("Confirm",
     "Each rule shows the exact line of the notes it came from. One click approves "
     "everything that passed checks; rejecting needs a reason."),
    ("Run",
     "A deterministic engine applies approved rules only. Vendor round trip: sends account "
     "number and branch code; the vendor's returned column becomes the rep ID."),
    ("Load and check",
     "Loads a separate dm_demo database, then reads it back: row counts, required "
     "columns, references."),
]

STATS = [("59", "rules proposed"), ("121", "accounts loaded"),
         ("38", "problems caught"), ("25/25", "read-back checks")]


def text(slide, x, y, w, h, paras, anchor=MSO_ANCHOR.TOP, margin=0.0, name=None):
    """paras: list of paragraphs; each paragraph is a list of
    (text, size, bold, color) runs, or a dict with 'runs' and options."""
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


def box(slide, x, y, w, h, fill=None, line=None, shape=MSO_SHAPE.RECTANGLE,
        dash=False, name=None):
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
    px, py = x + (w - pw) / 2, y + (h - ph) / 2
    box(slide, x, y, w, h, fill=WHITE, line=LINE)
    slide.shapes.add_picture(path, Inches(px), Inches(py), Inches(pw), Inches(ph))


def build(shots, out):
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    slide = prs.slides.add_slide(prs.slide_layouts[6])

    # Left column: heading
    text(slide, LEFT_X, 0.35, LEFT_W, 0.28,
         [[("DATA MIGRATION WORKBENCH", 12, True, ACCENT)]], name="Product name")
    text(slide, LEFT_X, 0.65, LEFT_W, 1.0,
         [[("Migration logic written once, in a document. "
            "Inferred, cited, approved, run.", 28, True, INK)]], name="Headline")
    text(slide, LEFT_X, 1.72, LEFT_W, 0.6,
         [[("Versus a pipeline tool: ", 12, True, INK),
           ("a pipeline needs every step hand-built. Here the business rules are read from "
            "ordinary documents (plain English, Word, PDF, Excel notes) and turned into "
            "governed rules.", 12, False, INK)]], name="Problem")

    # Left column: 5-step flow
    y, row_h, gap = 2.42, 0.52, 0.05
    for i, (title, desc) in enumerate(STEPS, 1):
        ry = y + (i - 1) * (row_h + gap)
        box(slide, LEFT_X, ry, LEFT_W, row_h, fill=TINT, name=f"Step {i} card")
        c = box(slide, LEFT_X + 0.1, ry + 0.09, 0.34, 0.34, fill=ACCENT,
                shape=MSO_SHAPE.OVAL, name=f"Step {i} number")
        tf = c.text_frame
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        p = tf.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        r = p.add_run()
        r.text = str(i)
        r.font.name, r.font.size, r.font.bold = FONT, Pt(12), True
        r.font.color.rgb = WHITE
        text(slide, LEFT_X + 0.58, ry, LEFT_W - 0.68, row_h,
             [[(title + ". ", 11, True, ACCENT), (desc, 11, False, INK)]],
             anchor=MSO_ANCHOR.MIDDLE, name=f"Step {i} text")

    # Left column: stat strip
    sy, sh = 5.35, 0.8
    sw = (LEFT_W - 3 * 0.15) / 4
    for i, (num, label) in enumerate(STATS):
        sx = LEFT_X + i * (sw + 0.15)
        box(slide, sx, sy, sw, sh, fill=ACCENT, name=f"Stat {i + 1} card")
        text(slide, sx, sy + 0.02, sw, sh - 0.04,
             [{"runs": [(num, 26, True, WHITE)], "align": PP_ALIGN.CENTER},
              {"runs": [(label, 11, False, WHITE)], "align": PP_ALIGN.CENTER}],
             anchor=MSO_ANCHOR.MIDDLE, name=f"Stat {i + 1} text")

    text(slide, LEFT_X, 6.22, LEFT_W, 0.66,
         [[("Demo scope: ", 11, True, INK),
           ("6 entities (households, clients, advisors, accounts, models, transactions) "
            "from 12 files into 8 target tables. 59 rules: 57 passed every check, 2 "
            "name-based guesses needed a note. Loaded 121 accounts, 81 clients, 40 "
            "households, 12 advisors, 663 transactions. Output matches an answer key "
            "exactly.", 11, False, INK)]], name="Demo scope")

    # Right column: product screens panel
    text(slide, RIGHT_X, 0.35, RIGHT_W, 0.3,
         [[("Product screens", 12, True, ACCENT)]], name="Panel title")
    py, ph = 0.72, 3.15
    if shots:
        n = len(shots)
        cell_h = (ph - 0.12 * (n - 1)) / n
        for i, path in enumerate(shots):
            add_picture_fit(slide, path, RIGHT_X, py + i * (cell_h + 0.12),
                            RIGHT_W, cell_h)
    else:
        box(slide, RIGHT_X, py, RIGHT_W, ph, fill=TINT, line=LINE, dash=True,
            name="Screenshot placeholder")
        text(slide, RIGHT_X, py, RIGHT_W, ph,
             [{"runs": [("Screenshots", 14, False, GREY)], "align": PP_ALIGN.CENTER}],
             anchor=MSO_ANCHOR.MIDDLE, name="Screenshot placeholder label")

    # Right column: problems and controls
    box(slide, RIGHT_X, 4.0, RIGHT_W, 1.5, fill=TINT, name="Problems card")
    text(slide, RIGHT_X + 0.12, 4.05, RIGHT_W - 0.24, 1.4,
         [{"runs": [("38 problems set aside, each with file, row and reason", 11, True, ACCENT)],
           "after": 3},
          [("2 accounts with an unapproved type; 2 whose client is in no file; 3 with no "
            "vendor match, loaded with a blank rep ID; 1 model whose weights add to 99, "
            "held whole; 30 child rows held with their held-back accounts.",
            11, False, INK)]],
         anchor=MSO_ANCHOR.MIDDLE, name="Problems text")

    box(slide, RIGHT_X, 5.6, RIGHT_W, 1.28, fill=TINT, name="Controls card")
    text(slide, RIGHT_X + 0.12, 5.64, RIGHT_W - 0.24, 1.2,
         [{"runs": [("Controls", 11, True, ACCENT)], "after": 2},
          {"runs": [("Role-gated: analyst or IMO lead run; approvers decide.", 11, False, INK)]},
          {"runs": [("Every decision is audited.", 11, False, INK)]},
          {"runs": [("Nothing guessed at run time.", 11, False, INK)]},
          {"runs": [("No model needed to run; a model only drafts proposals.", 11, False, INK)]}],
         anchor=MSO_ANCHOR.MIDDLE, name="Controls text")

    # Footer
    text(slide, LEFT_X, 6.98, 12.33, 0.38,
         [[("Built with: ", 10, True, GREY),
           ("FastAPI app, PostgreSQL or local SQLite, Docker Compose, 856 automated tests.  ",
            10, False, GREY),
           ("Limits: ", 10, True, GREY),
           ("a live language model has not yet been tried on notes other than the demo's; "
            "the demo target supports a local file and PostgreSQL.", 10, False, GREY)]],
         name="Footer")

    prs.save(out)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--shot", action="append", default=[], metavar="PATH",
                    help="PNG screenshot for the Product screens panel (repeat, max 2)")
    ap.add_argument("--out", default=DEFAULT_OUT)
    a = ap.parse_args()
    if len(a.shot) > 2:
        ap.error("at most 2 --shot images")
    for s in a.shot:
        if not os.path.isfile(s):
            ap.error(f"screenshot not found: {s}")
    print(build(a.shot, a.out))


if __name__ == "__main__":
    main()
