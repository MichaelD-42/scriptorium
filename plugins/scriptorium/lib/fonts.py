"""The document's running-text font size, shared by pdf-triage (which
records it as triage.json's `body_size`) and extract-text (which falls back
to it when run without `--body-size`), so the two can never disagree."""

import statistics

import fitz  # PyMuPDF

# find_tables() would print an advert for pymupdf_layout to a script's stdout.
fitz.no_recommend_layout()


def _in_table(line_bbox, tables) -> bool:
    """At least half of the line lies inside one of `tables` (fitz Rects)."""
    rect = fitz.Rect(line_bbox)
    area = rect.get_area()
    return any((rect & table).get_area() >= area / 2 for table in tables)


def document_body_size(document) -> float:
    """The document's dominant running-text font size, character-weighted
    across every page of a fitz document. Computed once, document-wide,
    because a per-page median is unstable on sparse pages (a page with only
    a heading and one caption line has no reliable "body" sample of its
    own) — extract_text.py uses this as a stable reference for classifying
    headings by relative size instead of recomputing it per page.

    Text inside a table is left out: pages of small-print tables would
    otherwise outweigh the prose. A document that is all table falls back
    to every character."""
    prose_sizes, all_sizes = [], []
    for page in document:
        tables = [fitz.Rect(t.bbox) for t in page.find_tables().tables]
        for block in page.get_text("dict").get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                in_table = bool(tables) and _in_table(line["bbox"], tables)
                for span in line.get("spans", []):
                    text_len = len(span["text"].strip())
                    if text_len:
                        all_sizes.extend([span["size"]] * text_len)
                        if not in_table:
                            prose_sizes.extend([span["size"]] * text_len)
    sizes = prose_sizes or all_sizes
    return statistics.median(sizes) if sizes else 0.0
