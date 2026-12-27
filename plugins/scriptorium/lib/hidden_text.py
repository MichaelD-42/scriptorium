"""Text a PDF page's text layer holds but never draws: lines a clip path
hides (a slide exported with part of its content cut off). Every renderer
leaves them out, so neither the page image nor the clipped text layer
shows them; merge.py keeps them in the output, marked hidden."""

import fitz  # PyMuPDF

# A page keeps its hidden lines when they hold at least this many words.
# shortcut: judgement, not measured: on the 27-document corpus the pages
# with hidden text had 43 words and the rest none, so any value 1-5 splits
# them the same way; 3 keeps a stray clipped glyph or two out.
HIDDEN_MIN_WORDS = 3

# Lines whose vertical centres lie closer than this share of the line
# height are one printed row, joined left to right.
ROW_TOLERANCE = 0.5

MARKER_TEXT = "In the PDF's text layer, not shown on the page:"


def _char_key(char: dict) -> tuple:
    return round(char["origin"][0], 1), round(char["origin"][1], 1), char["c"]


def _shown_chars(page) -> set:
    return {
        _char_key(char)
        for block in page.get_text("rawdict")["blocks"] if block["type"] == 0
        for line in block["lines"] for span in line["spans"] for char in span["chars"]
    }


def hidden_rows(page) -> list[str]:
    """The page's hidden text, one string per printed row, top to bottom;
    `[]` when it holds fewer than HIDDEN_MIN_WORDS words. A line is hidden
    when the default (clipped) extraction draws none of its characters --
    a line cut off part way, such as a table cell's overflow, is not -- and
    it touches the page."""
    shown = _shown_chars(page)
    rect = page.rect
    lines = []
    for block in page.get_text("rawdict", flags=fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_CLIP)["blocks"]:
        if block["type"] != 0:
            continue
        for line in block["lines"]:
            chars = [c for s in line["spans"] for c in s["chars"] if c["c"].strip()]
            if not chars or any(_char_key(c) in shown for c in chars):
                continue
            if not fitz.Rect(line["bbox"]).intersects(rect):
                continue
            text = " ".join("".join(c["c"] for c in s["chars"]).strip() for s in line["spans"])
            x0, y0, _, y1 = line["bbox"]
            lines.append((x0, y0, y1, " ".join(text.split())))
    if sum(len(text.split()) for *_, text in lines) < HIDDEN_MIN_WORDS:
        return []
    rows: list[list[tuple]] = []
    for line in sorted(lines, key=lambda ln: ((ln[1] + ln[2]) / 2, ln[0])):
        centre, height = (line[1] + line[2]) / 2, line[2] - line[1]
        last = rows[-1][-1] if rows else None
        if last and abs(centre - (last[1] + last[2]) / 2) <= ROW_TOLERANCE * max(height, last[2] - last[1]):
            rows[-1].append(line)
        else:
            rows.append([line])
    return [" | ".join(ln[3] for ln in sorted(row)) for row in rows]


def hidden_elements(page) -> list[dict]:
    """The paragraphs merge.py appends to a page: a marker line, then one
    paragraph per hidden row, each `hidden: true`."""
    rows = hidden_rows(page)
    if not rows:
        return []
    return [{"type": "paragraph", "text": text, "hidden": True} for text in [MARKER_TEXT, *rows]]
