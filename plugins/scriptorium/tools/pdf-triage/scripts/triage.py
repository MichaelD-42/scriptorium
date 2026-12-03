#!/usr/bin/env python3
"""Classify each page of a PDF into an extraction tier (text|ocr) and the
document into a loop size (tight|loose). See README.md for the schema."""

import argparse
import itertools
import json
import math
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
import fonts  # noqa: E402
import furniture as furniture_lib  # noqa: E402
import paths  # noqa: E402
import risk  # noqa: E402
import toc as toc_lib  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pre_analysis  # noqa: E402

import fitz  # PyMuPDF
import pdfplumber

TEXT_CHAR_THRESHOLD = 20  # fewer non-whitespace chars than this => treat page as scanned
# Preflight: a text layer that exists but cannot be used. GARBLED_MIN_FRACTION
# is the share of non-whitespace chars that are control codes, U+FFFD or
# private-use glyphs: a font with no usable ToUnicode map reads out glyph ids
# ("2VBSUFSMZ\x01SFQPSU" for "Quarterly report"). Real text has almost none;
# Word's private-use list bullets stay near 2%. A page covered at least
# SCAN_MIN_IMAGE_FRACTION by images with fewer than SCAN_MAX_TEXT_CHARS of
# text is a scan with a digital stamp or header on it: the text tier would
# extract the stamp and drop the scanned body.
GARBLED_MIN_FRACTION = 0.10
SCAN_MIN_IMAGE_FRACTION = 0.50
SCAN_MAX_TEXT_CHARS = 200

# Furniture thresholds (see README.md). The edge band and the bbox
# tolerances are in lib/furniture.py: FURNITURE_EDGE_BAND (top/bottom 12% of
# the page height) and FRAME_GROUP_TOLERANCE (2pt, the grouping tolerance
# used here to decide whether two pages' bboxes are the same frame; see that
# module for why the later matching tolerance is 3pt).
LINE_PATTERN_MIN_PAGE_FRACTION = 0.60
# A line on one page only is not repeated, even when that is 100% of a
# one-page document; assemble.py never renders furniture_text, so a wrong
# match is lost from the output.
LINE_PATTERN_MIN_PAGE_COUNT = 2
# A line on LINE_PATTERN_MIN_PAGE_FRACTION of the pages of one page size is
# furniture too, when it is on at least this many of them: portrait and
# landscape pages print their footers at other places.
LINE_PATTERN_MIN_SIZE_GROUP_PAGES = 3
FRAME_TABLE_MIN_AREA_FRACTION = 0.60
FRAME_TABLE_MIN_PAGE_FRACTION = 0.50
REPEATED_IMAGE_MIN_PAGE_FRACTION = 0.50
# Same rule as LINE_PATTERN_MIN_PAGE_COUNT: on a two-page document one page
# is already 50%.
REPEATED_IMAGE_MIN_PAGE_COUNT = 2

# Task A5b fix round 1 (controller finding 1): a document with fewer than
# this many pages can never have a "repeated" frame_table/frame_drawing at
# all, no matter how high FRAME_TABLE_MIN_PAGE_FRACTION's *fraction* is
# satisfied -- a single large drawing/table on a 1-page document trivially
# "repeats" on 100% of that one page, and on a 2-page document a drawing on
# just page 1 already clears the 50% fraction. Both are real documents A5b's
# original fraction-only gate would have silently misclassified as page
# furniture on the strength of a single occurrence. Requiring at least
# FRAME_MIN_PAGE_COUNT independent occurrences is a second, page-count-based
# gate alongside the fraction, applied identically by both
# _find_frame_tables and _find_frame_drawings (one named constant, so they
# can't drift apart from each other).
FRAME_MIN_PAGE_COUNT = 3

# Task A5b: a single vector drawing (page.get_drawings()) whose own bbox
# covers more than FRAME_TABLE_MIN_AREA_FRACTION of the page, repeating at
# (approximately) the same bbox on at least FRAME_TABLE_MIN_PAGE_FRACTION of
# pages -- the same two thresholds _find_frame_tables uses, reused rather
# than duplicated under a new name since the brief specifies the identical
# 60%/50% values. This is what lets lib/figures.py identify a page-frame
# border BY REPETITION instead of by size alone: a plain unruled c.rect()
# border (this plugin's furniture_sample.pdf fixture, and presumably many
# real documents) is invisible to pdfplumber's table heuristics
# (_find_frame_tables), so frame_tables alone was never enough -- but a
# genuinely large, one-off real diagram that happens to be large is NOT a
# frame_drawing, because it doesn't repeat.


def _image_area_fraction(page) -> float:
    """Share of the page area covered by placed images, capped at 1.0
    (overlapping images are counted twice)."""
    page_area = page.rect.width * page.rect.height
    if page_area <= 0:
        return 0.0
    covered = sum(abs(fitz.Rect(info["bbox"]) & page.rect) for info in page.get_image_info())
    return min(1.0, covered / page_area)


def _garbled_fraction(text: str) -> float:
    chars = [ch for ch in text if not ch.isspace()]
    if not chars:
        return 0.0
    bad = sum(1 for ch in chars if ch == "\ufffd" or unicodedata.category(ch) in ("Cc", "Co"))
    return bad / len(chars)


def classify_page(page) -> dict:
    text = page.get_text("text")
    non_ws = len(text.strip())
    image_count = len(page.get_images(full=True))
    text_ratio = min(1.0, non_ws / 500) if non_ws else 0.0

    if non_ws >= TEXT_CHAR_THRESHOLD:
        reason = "native text layer present"
        tier = "text"
        garbled = _garbled_fraction(text)
        image_fraction = _image_area_fraction(page)
        if garbled >= GARBLED_MIN_FRACTION:
            tier, reason = "ocr", f"text layer garbled ({garbled:.0%} unmappable glyphs)"
        elif non_ws < SCAN_MAX_TEXT_CHARS and image_fraction >= SCAN_MIN_IMAGE_FRACTION:
            tier, reason = "ocr", f"image covers {image_fraction:.0%} of the page with only {non_ws} text chars, likely a stamped scan"
        return {
            "tier": tier,
            "text_ratio": round(text_ratio, 3),
            "image_count": image_count,
            "reason": reason,
        }
    if not non_ws and not image_count and not page.get_drawings():
        # Nothing to OCR: extract-text marks it skipped "blank".
        return {"tier": "text", "text_ratio": 0.0, "image_count": 0, "reason": "blank page"}
    return {
        "tier": "ocr",
        "text_ratio": round(text_ratio, 3),
        "image_count": image_count,
        "reason": "no extractable text, likely scanned",
    }


def _folio_free(masked: str) -> str:
    """A furniture key without a page number at its start or end, where it
    stands next to a letter ("#Title" and "Title#" give "Title")."""
    return re.sub(r"^#(?=[^\W\d_])|(?<=[^\W\d_])#$", "", masked)


def _find_repeated_lines(document, rect_furniture: dict | None = None) -> tuple[list[dict], dict]:
    """Text lines whose furniture key (`furniture_lib.furniture_key`: no
    whitespace, digit runs as "#") repeats, at the same document edge, on at
    least LINE_PATTERN_MIN_PAGE_FRACTION of pages. `rect_furniture` holds
    `content_rect`, `content_rect_page_size`, `header_limit` and
    `footer_limit`; each page's bands use `furniture_lib.page_band_rect`
    (re-review 2 I2). It may also hold `header_rule` and `footer_rule`
    (`_edge_rules`, page-height fractions): a line that is always above the
    header rule (below the footer rule) needs only
    LINE_PATTERN_MIN_PAGE_COUNT pages, so a running header that names the
    current chapter is furniture too, and such a header line on one page
    only when its top lies within EDGE_RULE_Y_TOLERANCE of a kept one's. A line on LINE_PATTERN_MIN_PAGE_FRACTION
    of the pages of one page size (LINE_PATTERN_MIN_SIZE_GROUP_PAGES or
    more) is furniture as well.

    Returns `(line_patterns, occurrences)` -- `occurrences` maps each kept
    (masked_text, edge) key to its per-page raw text and y-position, so
    `_furniture_text_for_first_page` can reuse it without a second pass."""
    page_count = document.page_count
    occurrences: dict[tuple[str, str], dict] = {}
    header_rule = (rect_furniture or {}).get("header_rule")
    footer_rule = (rect_furniture or {}).get("footer_rule")
    page_sizes = {n: (round(p.rect.width), round(p.rect.height)) for n, p in enumerate(document, start=1)}
    size_totals = Counter(page_sizes.values())

    def size_group_share(pages) -> bool:
        for size, count in Counter(page_sizes[n] for n in pages).items():
            if count >= LINE_PATTERN_MIN_SIZE_GROUP_PAGES and count / size_totals[size] >= LINE_PATTERN_MIN_PAGE_FRACTION:
                return True
        return False

    for page_number, page in enumerate(document, start=1):
        height = page.rect.height
        if height <= 0:
            continue
        content_rect = furniture_lib.page_band_rect(rect_furniture, page.rect.width, height)
        for block in page.get_text("dict").get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                text = "".join(span["text"] for span in line["spans"]).strip()
                if not text:
                    continue
                y0, y1 = line["bbox"][1], line["bbox"][3]
                y_top_frac = y0 / height
                y_bottom_frac = y1 / height

                edge = furniture_lib.furniture_edge(y0, y1, height, content_rect)
                if edge is None:
                    continue

                masked = furniture_lib.furniture_key(text)
                key = (masked, edge)
                entry = occurrences.setdefault(
                    key, {"pages": {}, "y_mins": [], "y_maxs": [], "beyond_rule": True}
                )
                entry["beyond_rule"] = entry["beyond_rule"] and (
                    (edge == "top" and header_rule is not None and y_bottom_frac <= header_rule)
                    or (edge == "bottom" and footer_rule is not None and y_top_frac >= footer_rule)
                )
                # (raw text, top-of-line y fraction) -- the y fraction lets
                # furniture_text order same-page lines top-to-bottom later.
                entry["pages"][page_number] = (text, y_top_frac)
                entry["y_mins"].append(y_top_frac)
                entry["y_maxs"].append(y_bottom_frac)

    # A footer with its page number on the outer side ("12 Title" on even
    # pages, "Title 13" on odd ones) is one footer in two keys: count their
    # pages together, and keep each key.
    folio_free: dict[tuple[str, str], set] = {}
    for (masked, edge), entry in occurrences.items():
        folio_free.setdefault((_folio_free(masked), edge), set()).update(entry["pages"])

    line_patterns = []
    kept_occurrences = {}
    for (masked, edge), entry in sorted(occurrences.items()):
        matched_page_count = len(folio_free[(_folio_free(masked), edge)])
        if (
            page_count
            and matched_page_count >= LINE_PATTERN_MIN_PAGE_COUNT
            and (
                matched_page_count / page_count >= LINE_PATTERN_MIN_PAGE_FRACTION
                or entry["beyond_rule"]
                or size_group_share(entry["pages"])
            )
        ):
            line_patterns.append(
                {
                    "masked": masked,
                    "edge": edge,
                    "y_min": round(min(entry["y_mins"]), 4),
                    "y_max": round(max(entry["y_maxs"]), 4),
                    "page_count": matched_page_count,
                }
            )
            kept_occurrences[(masked, edge)] = entry

    # A running header on one page only (a section that fills one page) is
    # furniture when it sits above the header rule at the top of a kept one.
    # Top edge only: a one-page line at the footer's y is a cover page's notice.
    running_tops = [
        min(entry["y_mins"]) for (_m, edge), entry in kept_occurrences.items()
        if edge == "top" and entry["beyond_rule"]
    ]
    for (masked, edge), entry in sorted(occurrences.items()):
        if (masked, edge) in kept_occurrences or edge != "top" or not entry["beyond_rule"]:
            continue
        top = min(entry["y_mins"])
        if any(abs(top - y) <= EDGE_RULE_Y_TOLERANCE for y in running_tops):
            line_patterns.append(
                {"masked": masked, "edge": edge, "y_min": round(top, 4),
                 "y_max": round(max(entry["y_maxs"]), 4), "page_count": len(entry["pages"])}
            )
            kept_occurrences[(masked, edge)] = entry

    line_patterns.sort(key=lambda p: (p["edge"], p["y_min"]))
    return line_patterns, kept_occurrences


def _frame_table_candidate_pages(document) -> set[int]:
    """Pages whose vector drawings span more than FRAME_TABLE_MIN_AREA_FRACTION
    of the page. pdfplumber's default "lines" strategy builds tables only
    from ruling lines and rects, so a page whose drawings all fit in a smaller
    box cannot hold a frame table, and `find_tables()` (most of triage's
    run time) is skipped there."""
    snap = 3  # pt, pdfplumber's default snap/join tolerance
    candidates = set()
    for page_number, page in enumerate(document, start=1):
        page_area = page.rect.width * page.rect.height
        extent = fitz.Rect()
        for d in page.get_drawings():
            extent |= d["rect"]
        if page_area > 0 and not extent.is_empty:
            extent = fitz.Rect(extent.x0 - snap, extent.y0 - snap, extent.x1 + snap, extent.y1 + snap)
            if extent.width * extent.height / page_area > FRAME_TABLE_MIN_AREA_FRACTION:
                candidates.add(page_number)
    return candidates


def _repeating_groups(items, page_total: int, min_fraction: float) -> list[dict]:
    """Group `(page_number, bbox, kind)` items whose bboxes match within
    FRAME_GROUP_TOLERANCE (same kind), and keep the groups found on at
    least FRAME_MIN_PAGE_COUNT pages AND at least `min_fraction` of
    `page_total` pages. Each kept group is `{"bbox", "kind", "page_count"}`;
    `bbox` is the average over all occurrences."""
    tolerance = furniture_lib.FRAME_GROUP_TOLERANCE
    groups: list[dict] = []  # [{"kind", "bboxes": [...], "pages": set()}]
    # Grid index over the rounded-down coordinates (cell size = tolerance),
    # so each lookup checks only the neighbouring cells, not every group.
    index: dict[tuple, list[dict]] = {}

    def cell(bbox) -> tuple:
        return tuple(math.floor(v / tolerance) for v in bbox)

    for page_number, bbox, kind in items:
        base = cell(bbox)
        group = None
        for offset in itertools.product((-1, 0, 1), repeat=4):
            key = (kind, *(c + o for c, o in zip(base, offset)))
            group = next(
                (g for g in index.get(key, []) if furniture_lib.bbox_matches(g["bboxes"][0], bbox, tolerance)),
                None,
            )
            if group is not None:
                break
        if group is None:
            group = {"kind": kind, "bboxes": [], "pages": set()}
            groups.append(group)
            index.setdefault((kind, *base), []).append(group)
        group["bboxes"].append(bbox)
        group["pages"].add(page_number)

    kept = []
    for group in groups:
        matched_page_count = len(group["pages"])
        if (
            page_total
            and matched_page_count >= FRAME_MIN_PAGE_COUNT
            and matched_page_count / page_total >= min_fraction
        ):
            n = len(group["bboxes"])
            avg_bbox = [round(sum(b[i] for b in group["bboxes"]) / n, 2) for i in range(4)]
            kept.append({"bbox": avg_bbox, "kind": group["kind"], "page_count": matched_page_count})
    return kept


def _find_frame_tables(pdf_path: Path, page_count: int, candidate_pages: set[int] | None = None) -> list[dict]:
    """Tables (per pdfplumber's `find_tables()`) whose bbox covers more than
    FRAME_TABLE_MIN_AREA_FRACTION of the page area, and that repeat at
    (approximately) the same bbox on at least FRAME_TABLE_MIN_PAGE_FRACTION
    of pages AND at least FRAME_MIN_PAGE_COUNT distinct pages (both gates
    must hold -- see that constant's docstring for why the fraction alone
    isn't enough on a short document). A plain ruled rectangle with no
    internal lines is often not detected as a table at all by pdfplumber's
    heuristics -- that's a legitimate empty result, not a bug."""
    items = []
    with pdfplumber.open(pdf_path) as pdf:
        for page_number in sorted(candidate_pages) if candidate_pages is not None else range(1, page_count + 1):
            page = pdf.pages[page_number - 1]
            page_area = page.width * page.height
            if page_area <= 0:
                continue
            try:
                tables = page.find_tables()
            except Exception:
                tables = []
            for table in tables:
                bbox = table.bbox
                area = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
                if area / page_area > FRAME_TABLE_MIN_AREA_FRACTION:
                    items.append((page_number, list(bbox), None))
    return [
        {"bbox": g["bbox"], "page_count": g["page_count"]}
        for g in _repeating_groups(items, page_count, FRAME_TABLE_MIN_PAGE_FRACTION)
    ]


def _find_frame_drawings(document) -> list[dict]:
    """Single vector drawings (`page.get_drawings()`) whose bbox covers more
    than FRAME_TABLE_MIN_AREA_FRACTION of the page area, repeating at
    (approximately, within FRAME_GROUP_TOLERANCE) the same bbox on at
    least FRAME_TABLE_MIN_PAGE_FRACTION of pages AND at least
    FRAME_MIN_PAGE_COUNT distinct pages (both gates must hold). The same
    test as `_find_frame_tables`, over fitz drawings instead of pdfplumber
    tables -- see the constants' docstring above for why this exists
    alongside frame_tables rather than replacing it."""
    items = []
    for page_number, page in enumerate(document, start=1):
        page_area = page.rect.width * page.rect.height
        if page_area <= 0:
            continue
        for d in page.get_drawings():
            rect = d["rect"]
            if rect.width * rect.height / page_area > FRAME_TABLE_MIN_AREA_FRACTION:
                items.append((page_number, [rect.x0, rect.y0, rect.x1, rect.y1], None))
    return [
        {"bbox": g["bbox"], "page_count": g["page_count"]}
        for g in _repeating_groups(items, document.page_count, FRAME_TABLE_MIN_PAGE_FRACTION)
    ]


def _find_repeated_drawings(document, body_pages: set[int] | None = None) -> list[dict]:
    """Every vector drawing (`page.get_drawings()`), of any size and any
    fill/stroke type, whose rect repeats (within FRAME_GROUP_TOLERANCE, same
    drawing type) on at least furniture_lib.REPEATED_DRAWING_MIN_PAGE_FRACTION
    (80%) of the body pages of its page size AND on at least
    FRAME_MIN_PAGE_COUNT body pages.

    This finds a page frame that is drawn from many separate parts: border
    lines, title-block rules, a filled inner rect. Each part is small or
    thin, so `_find_frame_drawings` (one large drawing) misses most of them.
    Left in, the parts touch each other and the page content, and
    `cluster_drawings()` joins everything into one page-sized cluster.
    Repetition, not size, is the signal. The fraction is 80%, not the 50%
    of the other furniture lists: a figure can recur at one position on a
    few pages of a short document (4 of 6 pages is 67%), but real frame
    parts sit on nearly every body page.

    `body_pages` is the set of page numbers to count (every page that is
    not a printed TOC page); None means every page. Near-identical rects
    are grouped into one entry, so the list has one entry per distinct
    repeated part, not one per occurrence. Each entry is
    `{"bbox", "type", "page_count"}`; `bbox` is the average over all
    occurrences."""
    if body_pages is None:
        body_pages = set(range(1, document.page_count + 1))
    # Counted per page size: a document of portrait and landscape pages
    # draws its header at a different place on each, and neither size may
    # reach 80% of all pages.
    by_size: dict[tuple, list[tuple]] = {}
    for page_number, page in enumerate(document, start=1):
        if page_number not in body_pages:
            continue
        size = (round(page.rect.width), round(page.rect.height))
        by_size.setdefault(size, []).append((page_number, page))
    repeated = [
        {"bbox": g["bbox"], "type": g["kind"], "page_count": g["page_count"]}
        for pages in by_size.values()
        for g in _repeating_groups(
            [
                (page_number, [d["rect"].x0, d["rect"].y0, d["rect"].x1, d["rect"].y1], d.get("type"))
                for page_number, page in pages
                for d in page.get_drawings()
            ],
            len(pages),
            furniture_lib.REPEATED_DRAWING_MIN_PAGE_FRACTION,
        )
    ]
    repeated.sort(key=lambda r: (r["bbox"][1], r["bbox"][0], r["bbox"][3], r["bbox"][2]))
    return repeated


def _is_furniture_placement(rect, page_rect) -> bool:
    """In the 12% header/footer band (a logo), or covering most of the page
    (a letterhead background). A screenshot repeated mid-page is content."""
    bbox = [rect.x0, rect.y0, rect.x1, rect.y1]
    if furniture_lib.in_furniture_band(bbox, page_rect.height):
        return True
    return rect.get_area() >= FRAME_TABLE_MIN_AREA_FRACTION * page_rect.get_area()


def _find_repeated_images(document) -> list[int]:
    """Image xrefs (PyMuPDF's `page.get_images(full=True)`) placed as
    furniture (`_is_furniture_placement`) on at least
    REPEATED_IMAGE_MIN_PAGE_COUNT pages and REPEATED_IMAGE_MIN_PAGE_FRACTION
    of pages."""
    page_count = document.page_count
    xref_pages: dict[int, set] = {}
    for page_number, page in enumerate(document, start=1):
        for image in page.get_images(full=True):
            xref = image[0]
            rects = page.get_image_rects(xref)
            if rects and all(_is_furniture_placement(r, page.rect) for r in rects):
                xref_pages.setdefault(xref, set()).add(page_number)

    return sorted(
        xref
        for xref, pages in xref_pages.items()
        if len(pages) >= REPEATED_IMAGE_MIN_PAGE_COUNT
        and len(pages) / page_count >= REPEATED_IMAGE_MIN_PAGE_FRACTION
    )


def _furniture_text_for_first_page(line_occurrences: dict) -> str | None:
    """Verbatim (unmasked) text of the furniture lines as found on the first
    page of the document, top-to-bottom, newline-joined. `None` if no line
    furniture was detected at all."""
    if not line_occurrences:
        return None

    first_page_lines = [
        entry["pages"][1] for entry in line_occurrences.values() if 1 in entry["pages"]
    ]
    if not first_page_lines:
        return None

    first_page_lines.sort(key=lambda text_and_y: text_and_y[1])
    return "\n".join(text for text, _y in first_page_lines)


def _page_line_bboxes(document, body_pages: set[int] | None) -> dict[int, list[list[float]]]:
    """{body page number: [text line bbox, ...]}, for
    `furniture_lib.find_content_rect`'s inner-rect test (follow-up R13)."""
    found = {}
    for page_number, page in enumerate(document, start=1):
        if body_pages is not None and page_number not in body_pages:
            continue
        found[page_number] = [
            list(line["bbox"])
            for block in page.get_text("dict").get("blocks", [])
            if block.get("type") == 0
            for line in block.get("lines", [])
            if "".join(span["text"] for span in line.get("spans", [])).strip()
        ]
    return found


def _body_page_size(document, body_pages: set[int] | None) -> tuple[float, float] | None:
    """The most common (width, height) of the body pages (all pages when
    `body_pages` is None, the first such size on a tie), or None for an
    empty document."""
    counts: dict[tuple[float, float], int] = {}
    for page_number, page in enumerate(document, start=1):
        if body_pages is not None and page_number not in body_pages:
            continue
        size = (round(page.rect.width, 1), round(page.rect.height, 1))
        counts[size] = counts.get(size, 0) + 1
    if not counts and document.page_count:
        first = document[0].rect
        return first.width, first.height
    return max(counts, key=counts.get) if counts else None


# A running header or footer drawn as a box of many parts (rules, a logo
# strip, cell borders) can reach deeper than the 12% band. Its parts are
# `repeated_drawings`: the ones that start in the band seed a union, which
# grows by every part that overlaps it or lies within HEADER_BOX_MAX_GAP of
# it. The union bounds the header (footer) when it is at least
# HEADER_BOX_MIN_WIDTH_FRACTION of the page wide and stays within
# HEADER_BOX_MAX_DEPTH_FRACTION of its edge. A part taller than that depth
# (a page frame) never joins.
HEADER_BOX_MAX_GAP = 20.0  # pt, about one header row
HEADER_BOX_MIN_WIDTH_FRACTION = 0.5
HEADER_BOX_MAX_DEPTH_FRACTION = 0.30


def _grown_union(parts: list[list[float]], seeds: list[list[float]]) -> list[float] | None:
    if not seeds:
        return None
    union = [min(b[0] for b in seeds), min(b[1] for b in seeds), max(b[2] for b in seeds), max(b[3] for b in seeds)]
    grown = True
    while grown:
        grown = False
        for b in parts:
            near = (
                b[0] <= union[2] and b[2] >= union[0]
                and b[1] <= union[3] + HEADER_BOX_MAX_GAP and b[3] >= union[1] - HEADER_BOX_MAX_GAP
            )
            if near and (b[0] < union[0] or b[1] < union[1] or b[2] > union[2] or b[3] > union[3]):
                union = [min(union[0], b[0]), min(union[1], b[1]), max(union[2], b[2]), max(union[3], b[3])]
                grown = True
    return union


def _header_footer_limits(repeated_drawings: list[dict], width: float, height: float) -> tuple[float | None, float | None]:
    """`(header_limit, footer_limit)`: the bottom of the grown header box
    and the top of the grown footer box (see HEADER_BOX_MAX_GAP), each None
    unless the box reaches past the 12% band. A thin rule under a one-line
    header stays inside the band and gives None."""
    band = furniture_lib.FURNITURE_EDGE_BAND * height
    depth = HEADER_BOX_MAX_DEPTH_FRACTION * height
    parts = [r["bbox"] for r in repeated_drawings if r["bbox"][3] - r["bbox"][1] <= depth]
    header_box = _grown_union(parts, [b for b in parts if b[1] <= band])
    footer_box = _grown_union(parts, [b for b in parts if b[3] >= height - band])
    wide = HEADER_BOX_MIN_WIDTH_FRACTION * width
    header = header_box[3] if header_box and header_box[2] - header_box[0] >= wide and band < header_box[3] <= depth else None
    footer = (
        footer_box[1]
        if footer_box and footer_box[2] - footer_box[0] >= wide and height - depth <= footer_box[1] < height - band
        else None
    )
    return header, footer


# A header (footer) rule: a drawing at most this thick, at least
# HEADER_BOX_MIN_WIDTH_FRACTION of the page wide, inside the top (bottom)
# 12% band, at one height (within EDGE_RULE_Y_TOLERANCE) on at least
# LINE_PATTERN_MIN_PAGE_FRACTION of the body pages. Its x may change: a
# two-sided layout mirrors it on even pages.
EDGE_RULE_MAX_THICKNESS = 2.0  # pt
EDGE_RULE_Y_TOLERANCE = 0.003  # of the page height, about 2.5 pt on A4


def _edge_rules(document, body_pages: set[int] | None = None) -> tuple[float | None, float | None]:
    """`(header_rule, footer_rule)` as page-height fractions: the lowest
    header rule in the top band and the highest footer rule in the bottom
    band (see EDGE_RULE_MAX_THICKNESS), each None when there is none."""
    pages_at: dict[str, dict[float, set[int]]] = {"top": {}, "bottom": {}}
    counted = 0
    for page_number, page in enumerate(document, start=1):
        if body_pages is not None and page_number not in body_pages:
            continue
        counted += 1
        width, height = page.rect.width, page.rect.height
        if width <= 0 or height <= 0:
            continue
        for d in page.get_drawings():
            r = d["rect"]
            if r.height > EDGE_RULE_MAX_THICKNESS or r.width < HEADER_BOX_MIN_WIDTH_FRACTION * width:
                continue
            edge = furniture_lib.furniture_edge(r.y0, r.y1, height)
            if edge is None:
                continue
            y = r.y0 / height
            known = next((k for k in pages_at[edge] if abs(k - y) <= EDGE_RULE_Y_TOLERANCE), y)
            pages_at[edge].setdefault(known, set()).add(page_number)
    rules = {
        edge: [y for y, pages in found.items() if counted and len(pages) / counted >= LINE_PATTERN_MIN_PAGE_FRACTION]
        for edge, found in pages_at.items()
    }
    return max(rules["top"], default=None), min(rules["bottom"], default=None)


def detect_furniture(document, pdf_path: Path, body_pages: set[int] | None = None) -> tuple[dict, str | None]:
    """Runs once per document (not per page): finds repeated header/footer
    lines, repeated full-page-covering tables and drawings, repeated
    drawings of any size (counted over `body_pages`, see
    `_find_repeated_drawings`), and repeated images. Returns
    `(furniture, furniture_text)` for folding into triage.json."""
    frame_tables = _find_frame_tables(pdf_path, document.page_count, _frame_table_candidate_pages(document))
    frame_drawings = _find_frame_drawings(document)
    repeated_drawings = _find_repeated_drawings(document, body_pages)
    image_xrefs = _find_repeated_images(document)
    # Follow-up R10: a repeated inner frame rect moves the bands to the page
    # area outside it, so the line search runs after the drawing search.
    # Re-review 2 I2: the rect is measured on the most common body page
    # size, and that size is stored with it (furniture.page_content_rect).
    page_size = _body_page_size(document, body_pages)
    content_rect = (
        furniture_lib.find_content_rect(
            frame_drawings, repeated_drawings,
            len(body_pages) if body_pages is not None else document.page_count,
            page_size[0], page_size[1],
            _page_line_bboxes(document, body_pages),
        )
        if page_size is not None
        else None
    )
    header_limit, footer_limit = (
        _header_footer_limits(repeated_drawings, page_size[0], page_size[1])
        if page_size is not None and content_rect is None
        else (None, None)
    )
    content_rect_page_size = [page_size[0], page_size[1]] if content_rect or header_limit or footer_limit else None
    header_rule, footer_rule = _edge_rules(document, body_pages)
    line_patterns, line_occurrences = _find_repeated_lines(
        document,
        {
            "content_rect": content_rect, "content_rect_page_size": content_rect_page_size,
            "header_limit": header_limit, "footer_limit": footer_limit,
            "header_rule": header_rule, "footer_rule": footer_rule,
        },
    )

    furniture = {
        "line_patterns": line_patterns,
        "frame_tables": frame_tables,
        "frame_drawings": frame_drawings,
        "repeated_drawings": repeated_drawings,
        "image_xrefs": image_xrefs,
        "content_rect": content_rect,
        "content_rect_page_size": content_rect_page_size,
    }
    # Only when found, so a triage.json without a header box keeps its shape.
    for key, limit in (("header_limit", header_limit), ("footer_limit", footer_limit)):
        if limit is not None:
            furniture[key] = limit
    furniture_text = _furniture_text_for_first_page(line_occurrences)
    return furniture, furniture_text


def furniture_line_check(line_patterns: list[dict]):
    """`(text, y_fraction) -> bool`: true for a TOC-page line that is
    furniture, i.e. its `furniture_key` is a line pattern's `masked` and its
    y lies within that pattern's y range. A title-block field can look like a
    lone section number, and a page footer "2 of 40" like entry "2" with page
    40; a real TOC line never repeats on most body pages."""
    ranges: dict[str, list[tuple[float, float]]] = {}
    for pattern in line_patterns:
        ranges.setdefault(pattern["masked"], []).append((pattern["y_min"], pattern["y_max"]))

    def is_furniture(text: str, y_frac: float) -> bool:
        return any(lo - 0.005 <= y_frac <= hi for lo, hi in ranges.get(furniture_lib.furniture_key(text), []))

    return is_furniture


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--doc", required=True, help="document name (without .pdf)")
    args = parser.parse_args()

    pdf_path = paths.input_file(args.doc)
    if pdf_path is None:
        print(f"error: no input file found for doc '{args.doc}' in input/", file=sys.stderr)
        sys.exit(1)

    try:
        document = fitz.open(pdf_path)
    except RuntimeError as e:  # pymupdf.FileDataError: not a PDF, or damaged beyond repair
        print(f"error: {pdf_path} cannot be opened as a PDF ({e})", file=sys.stderr)
        sys.exit(1)
    try:
        # MuPDF repairs a damaged file silently; pdfminer (pdfplumber, used by
        # extract-images) does not, and would fail mid-run instead of here.
        with pdfplumber.open(pdf_path) as pdf:
            pdf.pages[0]
    except Exception as e:
        print(
            f"error: {pdf_path} is damaged ({type(e).__name__}); "
            "a re-saved copy (e.g. `mutool clean in.pdf out.pdf`) may work",
            file=sys.stderr,
        )
        sys.exit(1)
    if document.needs_pass:
        print(f"error: {pdf_path} is password-protected", file=sys.stderr)
        sys.exit(1)
    if document.page_count == 0:
        print(f"error: {pdf_path} has no pages", file=sys.stderr)
        sys.exit(1)
    pages = []
    for i, page in enumerate(document, start=1):
        classification = classify_page(page)
        pages.append({"page_number": i, **classification})
    body_size = fonts.document_body_size(document)
    toc_entries, toc_pages, toc_unparsed = toc_lib.detect_toc_with_unparsed(document)
    body_pages = {p["page_number"] for p in pages} - set(toc_pages)
    furniture, furniture_text = detect_furniture(document, pdf_path, body_pages)
    if toc_pages:
        # Parse the TOC again without its furniture lines: a footer read as
        # an entry would also set the page order the next entries must keep.
        toc_entries, _toc_pages, toc_unparsed = toc_lib.detect_toc_with_unparsed(
            document, furniture_line_check(furniture["line_patterns"])
        )
    for page in pages:
        if page["page_number"] in toc_pages:
            page["role"] = "toc"
    analysis = pre_analysis.analyze(document, pdf_path, pages, furniture, toc_entries, body_size)
    bitmap_pages = set(analysis["scopes"]["bitmap_pages"])
    for page in pages:
        n = page["page_number"]
        quirks = [q["name"] for q in analysis["quirks"] if n in q.get("pages", ())]  # text_language has no pages
        page["signals"] = risk.page_signals(
            document[n - 1], body_size, tier=page["tier"], bitmap=n in bitmap_pages, quirks=quirks
        )
        page["risk"] = risk.score(page["signals"])
    document.close()

    loop_size = "tight" if any(p["tier"] != "text" for p in pages) else "loose"
    result = {
        "doc": args.doc,
        "page_count": len(pages),
        "pages": pages,
        "loop_size": loop_size,
        "body_size": round(body_size, 1),
        "furniture": furniture,
        "furniture_text": furniture_text,
        "pre_analysis": analysis,
    }

    out_path = paths.triage_json(args.doc)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2), encoding="utf-8", newline="")
    # Context-rot rule: the orchestrator reads this stdout, so it gets a
    # summary sized by the pages it must act on, not the whole triage.json.
    summary = {
        "doc": args.doc,
        "page_count": len(pages),
        "loop_size": loop_size,
        "body_size": result["body_size"],
        "non_text_pages": {str(p["page_number"]): p["tier"] for p in pages if p["tier"] != "text"},
        "quirks": [q["name"] for q in analysis["quirks"]],
        "text_languages": analysis["scopes"]["text_languages"],
        "bitmap_pages": analysis["scopes"]["bitmap_pages"],
        "triage_json": str(out_path),
    }
    print(json.dumps(summary, indent=2))

    toc_out_path = paths.toc_json(args.doc)
    toc_out_path.parent.mkdir(parents=True, exist_ok=True)
    toc_out_path.write_text(
        json.dumps({"doc": args.doc, "entries": toc_entries, "unparsed": toc_unparsed}, indent=2), encoding="utf-8", newline=""
    )


if __name__ == "__main__":
    main()
