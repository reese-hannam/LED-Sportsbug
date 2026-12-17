"""Build the customer guide PDF from docs/SETUP-GUIDE.md.

    python -m venv /tmp/guide && /tmp/guide/bin/pip install reportlab pillow
    /tmp/guide/bin/python tools/make_guide.py

Writes "docs/SportsBug Setup Guide.pdf". The markdown is the source of truth
(the setup page links to it too); this only understands the small subset the
guide uses: # / ## / ### headings, paragraphs, - and 1. lists (one level of
nesting), | tables |, > callouts, ![images](file) and **bold**.
"""

import os
import re
import sys

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    CondPageBreak,
    Image,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "docs", "SETUP-GUIDE.md")
OUT = os.path.join(ROOT, "docs", "SportsBug Setup Guide.pdf")

ORANGE = colors.HexColor("#E8861A")
INK = colors.HexColor("#1D1D1F")
MUTED = colors.HexColor("#6E6E73")
RULE = colors.HexColor("#D9D9DE")
TINT = colors.HexColor("#FFF4E6")
HEAD_BG = colors.HexColor("#F2F2F5")

W, H = letter
MARGIN = 0.75 * inch
BODY_W = W - 2 * MARGIN

base = {"fontName": "Helvetica", "fontSize": 10.5, "leading": 15, "textColor": INK, "alignment": TA_LEFT}
ST = {
    "title": ParagraphStyle("title", **{**base, "fontName": "Helvetica-Bold", "fontSize": 30, "leading": 34}),
    "subtitle": ParagraphStyle("subtitle", **{**base, "fontSize": 13, "leading": 18, "textColor": MUTED}),
    "part": ParagraphStyle("part", **{**base, "fontName": "Helvetica-Bold", "fontSize": 22, "leading": 26,
                                      "textColor": ORANGE, "spaceAfter": 6}),
    "h2": ParagraphStyle("h2", **{**base, "fontName": "Helvetica-Bold", "fontSize": 15, "leading": 19,
                                  "spaceBefore": 14, "spaceAfter": 5, "keepWithNext": 1}),
    "h3": ParagraphStyle("h3", **{**base, "fontName": "Helvetica-Bold", "fontSize": 12, "leading": 16,
                                  "spaceBefore": 10, "spaceAfter": 3, "keepWithNext": 1}),
    "p": ParagraphStyle("p", **{**base, "spaceBefore": 3, "spaceAfter": 6}),
    "p_keep": ParagraphStyle("p_keep", **{**base, "spaceBefore": 3, "spaceAfter": 6, "keepWithNext": 1}),
    "li": ParagraphStyle("li", **{**base, "leftIndent": 18, "bulletIndent": 4, "spaceAfter": 3}),
    "li2": ParagraphStyle("li2", **{**base, "leftIndent": 36, "bulletIndent": 22, "spaceAfter": 2}),
    "cell": ParagraphStyle("cell", **{**base, "fontSize": 9.5, "leading": 13}),
    "callout": ParagraphStyle("callout", **{**base, "fontSize": 10, "leading": 14.5}),
}


def inline(text: str) -> str:
    """Markdown inline -> reportlab mini-HTML. Escape first, then bold/code."""
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"`(.+?)`", r'<font face="Courier">\1</font>', text)
    return text


def table(rows: list[list[str]]):
    ncol = len(rows[0])
    widths = [BODY_W * 0.32, BODY_W * 0.68] if ncol == 2 else [BODY_W / ncol] * ncol
    data = [[Paragraph(f"<b>{inline(c)}</b>" if i == 0 else inline(c), ST["cell"]) for c in r]
            for i, r in enumerate(rows)]
    t = Table(data, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), HEAD_BG),
        ("LINEBELOW", (0, 0), (-1, -1), 0.5, RULE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]))
    return [Spacer(1, 4), t, Spacer(1, 8)]


def callout(text: str):
    t = Table([[Paragraph(inline(text), ST["callout"])]], colWidths=[BODY_W])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), TINT),
        ("LINEBEFORE", (0, 0), (0, -1), 3, ORANGE),
        ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10),
    ]))
    return [Spacer(1, 4), t, Spacer(1, 8)]


def image(path: str):
    from PIL import Image as PILImage
    full = os.path.join(os.path.dirname(SRC), path)
    with PILImage.open(full) as im:
        w, h = im.size
    width = BODY_W * 0.62
    img = Image(full, width=width, height=width * h / w)
    img.hAlign = "CENTER"
    return [Spacer(1, 4), img, Spacer(1, 4)]


def build(md: str):
    story, lines, i = [], md.splitlines(), 0
    seen_title = False
    num = 0
    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if not s:
            i += 1
            continue
        if s.startswith("# "):
            text = inline(s[2:])
            if not seen_title:
                seen_title = True
                story += [Spacer(1, 0.2 * inch), Paragraph("SportsBug", ST["title"]),
                          Paragraph(text.replace("SportsBug ", ""), ST["subtitle"]), Spacer(1, 6)]
                story.append(Table([[""]], colWidths=[BODY_W], rowHeights=[3],
                                   style=[("BACKGROUND", (0, 0), (-1, -1), ORANGE)]))
                story.append(Spacer(1, 12))
            else:
                # A new page only when the part would start near the bottom.
                story += [CondPageBreak(3.2 * inch), Spacer(1, 14), Paragraph(text, ST["part"]),
                          Table([[""]], colWidths=[BODY_W], rowHeights=[1.5],
                                style=[("BACKGROUND", (0, 0), (-1, -1), ORANGE)]), Spacer(1, 4)]
            i += 1
            continue
        if s.startswith("## "):
            story.append(Paragraph(inline(s[3:]), ST["h2"]))  # keepWithNext in its style
            i += 1
            continue
        if s.startswith("### "):
            story.append(Paragraph(inline(s[4:]), ST["h3"]))
            i += 1
            continue
        if s.startswith("!["):
            m = re.match(r"!\[[^\]]*\]\(([^)]+)\)", s)
            story += image(m.group(1))
            i += 1
            continue
        if s.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-+:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            story += table(rows)
            continue
        if s.startswith(">"):
            text = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                text.append(lines[i].strip()[1:].strip())
                i += 1
            story += callout(" ".join(text))
            continue
        m = re.match(r"^(\s*)(- |\d+\. )(.*)$", line)
        if m:
            indent, marker, text = m.groups()
            nested = len(indent) >= 2
            if marker.strip().endswith("."):
                num = int(marker.strip()[:-1])
                bullet = f"{num}."
            else:
                bullet = "•"
            story.append(Paragraph(inline(text), ST["li2" if nested else "li"], bulletText=bullet))
            i += 1
            continue
        # A paragraph: consecutive non-blank, non-special lines.
        para = [s]
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(r"^\s*(#|\||>|- |\d+\. |!\[)", lines[i]):
            para.append(lines[i].strip())
            i += 1
        # A sentence that introduces a table or list stays on its page.
        j = i
        while j < len(lines) and not lines[j].strip():
            j += 1
        leads = j < len(lines) and re.match(r"^\s*(\||- |\d+\. )", lines[j])
        story.append(Paragraph(inline(" ".join(para)), ST["p_keep" if leads else "p"]))
    return story


def footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 8.5)
    canvas.setFillColor(MUTED)
    canvas.drawString(MARGIN, 0.5 * inch, "SportsBug Setup and User Guide")
    canvas.drawRightString(W - MARGIN, 0.5 * inch, f"Page {doc.page}")
    canvas.restoreState()


def main():
    with open(SRC, encoding="utf-8") as f:
        md = f.read()
    doc = SimpleDocTemplate(OUT, pagesize=letter, leftMargin=MARGIN, rightMargin=MARGIN,
                            topMargin=MARGIN, bottomMargin=0.8 * inch,
                            title="SportsBug Setup and User Guide", author="SportsBug")
    doc.build(build(md), onFirstPage=footer, onLaterPages=footer)
    print("wrote", OUT)


if __name__ == "__main__":
    sys.exit(main())
