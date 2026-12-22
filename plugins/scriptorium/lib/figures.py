"""Shared figure-region detection (Task A5).

`extract_images.py` and `extract_text.py` both need to agree on where a
page's vector-graphic figure regions are: the former crop-renders each
region to a PNG asset, the latter must exclude each region's text-layer
lines from paragraph/heading extraction and instead fold them into the
matching image element's `figure_text`. This lives here, not in either
script, because the two run as independent -- and possibly parallel --
subagent batches over the same document (see `commands/extract.md`), so
neither script can wait on the other's shard to exist first. Calling the
same functions from both scripts is what keeps their answers consistent.

Detection pipeline, per page:

1. `page.get_drawings()` lists every vector-graphic item on the page. A
   single item is dropped *before* clustering when its own rect matches
   (within `FRAME_MATCH_TOLERANCE`) an entry of one of two triage lists:
   - `triage.json["furniture"]["frame_drawings"]` (Task A5b,
     `triage.py`'s `_find_frame_drawings`): one drawing covering more than
     60% of the page that repeats at the same bbox on at least half the
     pages AND on at least `FRAME_MIN_PAGE_COUNT` (3) pages. Recorded per
     drawing as `reason: "frame_drawing"`.
   - `triage.json["furniture"]["repeated_drawings"]` (fix wave B1,
     `triage.py`'s `_find_repeated_drawings`): any drawing, of any size
     and any fill/stroke type, whose rect (and drawing type) repeats on at
     least `REPEATED_DRAWING_MIN_PAGE_FRACTION` (80%) of the body pages
     AND on at least `FRAME_MIN_PAGE_COUNT` pages. This catches a frame
     drawn from many parts (border lines, title-block rules, a filled inner
     rect). Recorded as ONE summary entry
     per page, `reason: "repeated_drawing"`, with the union bbox and a
     `count`.

   Repetition is the only signal, on purpose. Task A5b fix round 1 also
   required a frame drawing to be stroke-only and to touch the page edge.
   Fix wave B1 dropped both checks, because they are no longer needed and
   one of them was wrong for real documents:
   - A real page frame can be a FILLED rect (a white body panel). The
     stroke-only check kept it, and it then joined every drawing on the
     page into one page-sized cluster.
   - The removal is per drawing, not per region. A real figure drawn
     inside a repeated box still clusters from its own drawings, which do
     not repeat. Only a drawing that is identical on 80% of the body
     pages is removed, and such a drawing carries no page-specific
     content. The fraction is 80%, not 50%, because a figure can recur
     at one position on a few pages of a short document (follow-up R1).
   - The 1- and 2-page cases that fix round 1 guarded against are covered
     by the `FRAME_MIN_PAGE_COUNT` floor in triage, which both lists use.
   Every removal is still recorded in `excluded_regions`, so nothing
   vanishes without a trace.

   This matters more than it looks: left unfiltered, a full-page-frame
   border (a single stroked rectangle drawn near the page edges, which this
   plugin's own `furniture_sample.pdf` fixture has on every page) makes
   `page.cluster_drawings()` merge *every other drawing on the page* into
   one page-spanning cluster, because the border's bbox geometrically
   contains everything drawn inside it and `cluster_drawings()` joins
   overlapping items transitively. Confirmed empirically against the
   fixture: with the border left in, every page collapses to a single
   cluster exactly matching the border's own bbox; filtering it out first,
   the real diagram/chart/table clusters resolve correctly and separately.
   Task A5b replaced this step's *original* rule -- drop any single drawing
   over 60% of the page area, regardless of repetition -- because that
   older rule silently dropped a genuinely large, one-off real figure (e.g.
   a full-width block diagram on its own page) with no trace at all. Only a
   drawing that *repeats* (i.e. is actually furniture, not content) is
   removed now; everything a filter still removes shows up in
   `excluded_regions` instead of vanishing (see `detect_figure_regions`'s
   own docstring).
2. `page.cluster_drawings()` on what is left groups the remaining vector
   items into candidate regions, then each candidate bbox is padded by
   `REGION_PADDING` points on every side (clamped to the page). Padding
   exists because `cluster_drawings()` only ever looks at vector *drawing*
   items -- axis-label text sitting just below a bar chart's bars, e.g., is
   a few points outside the drawings-only bbox, and would otherwise be
   excluded from both the crop-render (a chart image with its labels cut
   off) and `figure_text` (missing the labels entirely).
3. Each padded candidate is dropped if it:
   - is "tiny" -- smaller than `MIN_CLUSTER_AREA_FRACTION` of the page
     area, almost certainly a stray rule/line rather than a real figure,
     unless it is curve-dense with no text inside (STROKE_GRAPHIC_MIN_CURVES);
   - is a "text_box" (fix wave I1) -- its drawings form exactly one
     axis-aligned rectangle (one `re` item, or at most
     `TEXT_BOX_MAX_LINE_ITEMS` axis-aligned lines, no curves) and at least
     one text-layer line lies inside it. A boxed requirement paragraph or a
     shaded ID row is body text, not a figure; excluding the cluster keeps
     its lines in the body. A multi-item figure (a flow diagram, a bar
     chart) is never a text box. Follow-up R2: before this test, nearby
     would-be text boxes are grouped, and a group (or a single box) with a
     "Figure n" caption line directly next to it is a figure region (a box
     diagram drawn without connectors). See BOX_GROUP_MAX_GAP;
   - has *more than half its own area* inside the top/bottom furniture edge
     band (reuses the same `FURNITURE_EDGE_BAND` convention
     `lib/furniture.py`'s `in_furniture_band` and `extract_text.py`'s `furniture_filtered_lines`
     use, but as a majority-area test rather than either a containment or a
     bare-overlap test -- see `_furniture_band_overlap_fraction`'s
     docstring for why Task A5b tightened this from "any overlap at all");
   - or overlaps a real (non-frame) table's bbox, queried fresh via
     `pdfplumber` and filtered the same way `extract_text.py`'s
     `furniture_lib.matches_any_frame()` filters `frame_tables` out of its own table query.
     Follow-up R11: not when every overlapping table is a grid table
     (`is_grid_table`: a chart's grid, with a data series drawn across its
     cells or almost no text in them). Then the cluster is a figure and
     each such table is recorded as "grid_table".
     Follow-up R16: a cluster that covers more than
     GRID_TABLE_MAX_CLUSTER_FRACTION of the page (or content rect) never
     uses the grid-table rule; a page-sized form stays a table.
     Nor when the overlapping tables together cover less than
     TABLE_IN_FIGURE_MAX_COVER of the cluster: small tables inside a large
     drawing are part of it, recorded as "table_in_figure".

Task A5b: every candidate this pipeline drops -- a pre-filtered frame
drawing, the page's repeated drawings, or an excluded cluster -- is also
returned as an "excluded region" (`{"bbox": [...], "reason":
"frame_drawing"|"repeated_drawing"|"tiny"|"text_box"|"furniture_band"|
"table_overlap"|"grid_table"|"table_in_figure"}`; a "repeated_drawing" entry also has a `count`) via
`detect_figure_regions_with_exclusions`, so a large
region that a filter removes is never silently dropped -- it's visible to
`extract-images` (which writes it into the page's image shard as
`excluded_regions`) and to `grade-output`'s `large_region_excluded` gate.
`detect_figure_regions` itself keeps its original signature/return shape
(regions only) for existing callers that only need the survivors.

Task A6 adds caption detection on top of the same region bboxes (plus
bitmap placement bboxes, via `bitmap_bboxes()`): `find_caption_line()`
searches the text layer just above/below a given image element's own bbox
for a line matching `CAPTION_PATTERN` ("Figure 1: ...", "Table 2 ..."). Both
`extract_images.py` (to fill the element's script-authoritative `caption`
field) and `extract_text.py` (to exclude that same line from paragraph/
heading extraction) call it, again so the two scripts can never disagree
about which line is the caption.
"""

import re
from pathlib import Path

import fitz  # PyMuPDF
import pdfplumber

import fonts
import furniture as furniture_lib
import glyphs
import toc as toc_lib

# The furniture band (FURNITURE_EDGE_BAND) and the frame matching tolerance
# (FRAME_MATCH_TOLERANCE, 3pt; triage groups with 2pt) are in
# lib/furniture.py, shared with every other stage.
FURNITURE_EDGE_BAND = furniture_lib.FURNITURE_EDGE_BAND


# Task A5b: a cluster is dropped for the furniture band only if MORE THAN
# HALF its own area lies inside the top/bottom edge band -- tightened from
# the original "any overlap at all" rule, which excluded a genuinely tall
# real figure just for reaching into the band (see
# _furniture_band_overlap_fraction's docstring).
FURNITURE_BAND_AREA_THRESHOLD = 0.5

# A single candidate region's raw vector-drawings bbox, padded this many
# points on every side before it's used for either the crop-render or the
# figure_text text-overlap query. See module docstring step 2.
REGION_PADDING = 10.0

# A cluster smaller than this fraction of the page area is treated as stray
# line-art (a short rule, an underline) rather than a real figure. A judgment
# call, not a derived constant -- a census of real documents is expected
# to tune it; 1% gives a reasonable ballpark against this repo's fixtures today (the
# smallest real figure region here, furniture_sample.pdf's bar chart, is
# ~4.5% of its page; a single short stray line is two to three orders of
# magnitude smaller).
MIN_CLUSTER_AREA_FRACTION = 0.01

# A cluster under that size is still a figure when its drawings hold at
# least this many curve items and no text line lies inside it: hand-drawn
# strokes (a signature), not a stray rule or a bullet.
STROKE_GRAPHIC_MIN_CURVES = 20

# Overlap-ratio thresholds (see _overlap_ratio) for "this candidate region
# is basically on top of a real table" and "this text line is basically
# inside a figure region" respectively. Not the same value on purpose: a
# region/table pairing that's this codebase's existing >0.5 convention
# (extract_text.py's own table-overlap block-drop) is kept for lines: a text
# line either belongs to the figure or it doesn't, so a straightforward
# majority-overlap test is right. Table-vs-region overlap uses a lower bar
# (0.3) because a real table's grid-line drawings often cluster into a
# region bbox noticeably larger or smaller than pdfplumber's own detected
# table bbox (rounding/stroke-width differences), so demanding >50% overlap
# risked under-excluding a table that should never become a figure.
TABLE_OVERLAP_THRESHOLD = 0.3
LINE_OVERLAP_THRESHOLD = 0.5

# Follow-up R11, re-review 2 I1: pdfplumber reads a chart's grid lines as a
# table. Before the table_overlap exclusion, the overlapping table is
# tested (is_grid_table). It is a grid table only with real chart evidence:
# (a) a data series, a drawing of the cluster with segments off the table's
# cell boundaries (within FRAME_MATCH_TOLERANCE) that does not stay inside
# one cell; or (b) at most GRID_TABLE_MAX_FILLED_FRACTION of its cells hold
# text. The share of empty cells alone is not enough: a sparse requirements
# matrix ("X" in a few variant cells) is a table. A spanned (merged)
# position is not a cell, so it never counts as empty. A grid table's
# cluster is a figure, the table is recorded in excluded_regions as
# "grid_table" (with its `filled_cells`), and extract_text emits no table
# for it. gates.py warns (`table_as_figure`) when such a table had text.
GRID_TABLE_MAX_FILLED_FRACTION = 0.10

# A curve within this distance of a table corner, and no larger than this on
# either side, is a rounded corner of the table's border, not a data series.
GRID_CORNER_ARC_MAX = 12.0  # pt

# Follow-up R16: the grid-table rule is skipped for a cluster that covers
# more than this fraction of the page area (or of the content rect, when
# there is one). A page-sized ruled form or cover page with sparse cells is
# a table, not a chart; the cluster is excluded as table_overlap.
GRID_TABLE_MAX_CLUSTER_FRACTION = 0.60

# Overlapping tables that together cover less than this fraction of a
# cluster's (padded) area do not exclude it: the cluster is a figure and
# each table is recorded as "table_in_figure" (extract_text emits no table
# for it). A table's own ruling plus REGION_PADDING covers far more. Not for
# a cluster over GRID_TABLE_MAX_CLUSTER_FRACTION (a page border's cluster).
TABLE_IN_FIGURE_MAX_COVER = 0.15

# Follow-up R12: a table detected inside the content rect that covers more
# than this fraction of it (and matches it within FRAME_MATCH_TOLERANCE) is
# the page frame, not a table. See page_tables.
FRAME_TABLE_CONTENT_FRACTION = 0.60

# Fix wave I1: a cluster is a text box when its drawings form one
# axis-aligned rectangle -- one `re` item (stroked, filled or both; the same
# rect drawn twice still counts as one), or at most this many axis-aligned
# `l` items (a box drawn as 4 separate sides) -- and it holds at least one
# text-layer line. A line counts as axis-aligned when its two ends differ by
# at most TEXT_BOX_AXIS_TOLERANCE in x or in y.
TEXT_BOX_MAX_LINE_ITEMS = 4
TEXT_BOX_AXIS_TOLERANCE = 0.5  # pt

# Follow-up R2: a diagram of separate labelled boxes (a row of components, a
# stack of layers) has no connectors, so each box is its own cluster and
# would pass the text-box test above. Before that test, the would-be text
# boxes are grouped: two boxes join a group when they are at most
# BOX_GROUP_MAX_GAP apart on one axis and overlap on the other. A group, or
# a single box, is a figure region when a figure-caption line
# (is_figure_caption) lies directly below or above it, at most
# BOX_CAPTION_MAX_GAP from its edge. A box with no caption next to it stays a
# text box, so a boxed paragraph or a shaded ID row stays body text.
BOX_GROUP_MAX_GAP = 24.0  # pt

# A cluster of fill-only rects one or two text lines high and light enough
# to read text on (lightness >= RULE_BAND_MAX_LIGHTNESS), with text on at
# least one, plus at most thin rules (a side <= HIGHLIGHT_MIN_SIDE), is a
# text highlight: coloured backgrounds behind words of body text, as
# requirement tools print them. It takes the text-box path above.
TEXT_HIGHLIGHT_MAX_HEIGHT = 24.0  # pt
BOX_CAPTION_MAX_GAP = 36.0  # pt

# Task A6: a caption line's text pattern -- "Figure 1: ...", "Fig. 2 ...",
# "Table 3: ..." (case-insensitive, optional trailing period/colon after the
# number). Checked against furniture_sample.pdf's real caption text
# ("Figure 1: Process Diagram", "Figure 2: Revenue by Quarter") in
# furniture_golden.json's "figures" entries.
#
# Follow-up R17: the number may also end the line ("Fig. 11" printed as its
# own span, with the title in a second span at the same y; _page_lines joins
# the two).
CAPTION_PATTERN = re.compile(r"^(figure|fig\.?|table)\s+\d+\.?:?(?=\s|$)", re.IGNORECASE)


def is_figure_caption(text: str) -> bool:
    """True when `text` starts like a figure caption: it matches
    CAPTION_PATTERN in its "Figure n" or "Fig. n" form. The "Table n" form
    is left out, because a table caption belongs to a table, not to an
    image."""
    match = CAPTION_PATTERN.match(text or "")
    return bool(match) and match.group(1).lower() != "table"


# How far above/below an image element's own bbox to search for a caption
# line, in points. A judgment call (documented per the brief), not a
# derived constant: verified against furniture_sample.pdf's real layout --
# the diagram's caption sits ~10pt below its region's padded bbox, the
# chart's caption ~30pt below its region's padded bbox -- both comfortably
# inside this window with room to spare. A generous window is safe here
# because CAPTION_PATTERN, not distance, is the real filter: ordinary body
# text never matches it, so widening the search window risks a slow query,
# not a false match. A census of real documents is expected to tune this,
# same as this module's other constants.
CAPTION_SEARCH_DISTANCE = 60.0

# How far inside an image element's bbox edge a caption line may start
# (follow-up R2, probe 2): a vector region's bbox is the drawing padded by
# REGION_PADDING, so a caption printed 5-10 pt below the drawing starts
# inside the padded bbox. The line must still not be majority-inside the
# bbox (line_in_region), or it is figure text.
CAPTION_EDGE_SLACK = REGION_PADDING

# Re-review 2 M2: a lone caption number ("Fig. 11") is joined with a title
# line at its y only when the title starts at most this far to its right (a
# tab stop), and in the caption's column. See _join_split_captions.
CAPTION_JOIN_MAX_GAP = 72.0  # pt
# Follow-up R22: a caption continuation line may stick out this far past
# the caption's own x-span.
CAPTION_CONTINUATION_X_SLACK = 3.0  # pt
# Follow-up R22: a continuation line starts at most this many caption-line
# heights below the caption's last line.
CAPTION_CONTINUATION_GAP_FACTOR = 1.2


# A grid that arranges prose (steps side by side, a picture beside its
# text) rather than data: most of its cells are empty and one holds a
# paragraph. Its text is read as body text, headings included. Every data
# table in the fixtures is fully filled with short cells.
LAYOUT_TABLE_MAX_FILLED_FRACTION = 0.5
LAYOUT_TABLE_MIN_PROSE_CHARS = 150


def is_layout_table(table: dict) -> bool:
    """`table` is a `page_tables` entry."""
    return table["filled_fraction"] < LAYOUT_TABLE_MAX_FILLED_FRACTION and any(
        len(cell) >= LAYOUT_TABLE_MIN_PROSE_CHARS for row in table["rows"] for cell in row
    )


def page_tables(
    pdf_path: Path, page_number: int, frame_tables: list[dict] | None = None,
    content_rect: list[float] | None = None, exclude_regions: list[list[float]] | None = None,
) -> list[dict]:
    """Real (non-frame) tables on this page, queried fresh via pdfplumber
    -- not read from any shard, on purpose: extract_images.py and
    extract_text.py may run in either order, or in parallel, for the same
    page (see module docstring), so neither script can assume the other's
    shard already exists. Each entry is `{"bbox", "rows", "cells",
    "filled_cells", "filled_fraction"}`: `rows` with None positions as "",
    the real cell bboxes, and how many real cells hold text (re-review 2
    I1, `is_grid_table`). A None position is covered by a spanned cell, so
    it is not a cell and never counts as empty. extract_text builds its
    `table` elements from this same list.

    Follow-up R12: with a `content_rect` (triage's
    `furniture["content_rect"]`), tables are detected on the page cropped
    to that rect (pdfplumber keeps page coordinates), so the frame's title
    block never joins a table. A table found there that covers more than
    FRAME_TABLE_CONTENT_FRACTION of the rect and matches it within
    FRAME_MATCH_TOLERANCE is the frame again, and is dropped. This catches
    a frame table whose bbox is a few points off the repeated
    `frame_tables` entry on one page. Re-review 2 I2: the caller passes
    `furniture.page_content_rect` for this page, and a rect that does not
    fit the page is not used here either (no crop).

    Follow-up R20: `_open_edge_caps` closes a row left open at the page's
    top or bottom edge, so a continued table keeps its first (or last)
    row.

    Follow-up R31: characters inside `exclude_regions` (bitmap panels) are
    left out of the cell text: a layout table's screenshot cell would
    otherwise repeat the screenshot's text, which is the figure's."""
    frame_tables = frame_tables or []
    found = []
    pl_doc = _plumber_doc(pdf_path)
    with fitz.open(pdf_path) as fitz_doc:
        pl_page = pl_doc.pages[page_number - 1]
        crop = None
        content_rect = furniture_lib.page_content_rect(
            {"content_rect": content_rect}, pl_page.width, pl_page.height
        )
        if content_rect:
            x0, top, x1, bottom = pl_page.bbox
            crop = [max(content_rect[0], x0), max(content_rect[1], top), min(content_rect[2], x1), min(content_rect[3], bottom)]
            if crop[2] > crop[0] and crop[3] > crop[1]:
                pl_page = pl_page.crop(crop)
            else:
                crop = None
        visible, unhighlighted = _without_fill_rects(pl_page, crop)
        pl_tables = _find_tables(unhighlighted, crop)
        if not pl_tables and len(unhighlighted.rects) < len(visible.rects):
            pl_tables = _find_tables(visible, crop)  # a borderless table drawn only by its shading
        chars = None
        for table in pl_tables:
            if furniture_lib.matches_any_frame(table.bbox, frame_tables):
                continue
            if crop is not None and _is_content_frame(table.bbox, crop):
                continue
            # Follow-up R18: cell text from PyMuPDF's characters, decoded
            # like the body text (pdfplumber leaves "(cid:415)" and Symbol
            # codes, and splits a subscript onto its own line).
            if chars is None:
                chars = [
                    c for c in glyphs.page_chars(fitz_doc[page_number - 1])
                    if not any(r[0] <= c[0] <= r[2] and r[1] <= c[1] <= r[3] for r in exclude_regions or [])
                ]
            raw_rows = []
            for row in table.rows:
                texts = glyphs.cell_texts(chars, row.cells)
                raw_rows.append([None if cell is None else text for cell, text in zip(row.cells, texts)])
            bbox, cells = list(table.bbox), [list(c) for c in table.cells]
            for top, bottom in _rows_below_header(unhighlighted, table):
                row_cells = [[c[0], top, c[2], bottom] for c in table.rows[0].cells]
                raw_rows.append(glyphs.cell_texts(chars, row_cells))
                cells += row_cells
                bbox[3] = bottom
            real = [cell for row in raw_rows for cell in row if cell is not None]
            filled = sum(1 for cell in real if str(cell).strip())
            found.append({
                "bbox": bbox,
                "rows": [[cell if cell is not None else "" for cell in row] for row in raw_rows],
                "cells": cells,
                "filled_cells": filled,
                "filled_fraction": filled / len(real) if real else 0.0,
            })
    pl_doc.pages[page_number - 1].close()  # free the page's parsed objects, as closing the doc used to
    return found


# A ruled header row with no ruled rows under it (1 row, at least
# HEADER_ROW_MIN_COLUMNS cells) takes the unruled rows printed below it.
# A row is the words at one y (within HEADER_ROW_SAME_Y); a phrase is a
# run of words less than HEADER_ROW_WORD_GAP font sizes apart, and each
# phrase must lie inside one header cell (HEADER_ROW_X_SLACK). The rows
# stop at a gap over HEADER_ROW_MAX_GAP row heights, a horizontal rule, a
# font larger than the first row's, or a phrase across cells (a
# paragraph). The first row must fill at least 2 cells.
HEADER_ROW_MIN_COLUMNS = 3
HEADER_ROW_SAME_Y = 3.0  # pt
HEADER_ROW_WORD_GAP = 0.6
HEADER_ROW_X_SLACK = 2.0  # pt
HEADER_ROW_MAX_GAP = 1.5


def _rows_below_header(pl_page, table) -> list[tuple[float, float]]:
    """`(top, bottom)` of each unruled row a header-only `table` takes
    (see HEADER_ROW_MIN_COLUMNS). The rows tile the space below the header
    with no gaps, so every line of them lies in a cell."""
    header = table.rows[0].cells if len(table.rows) == 1 else []
    if len(header) < HEADER_ROW_MIN_COLUMNS or any(c is None for c in header):
        return []
    x0, _top, x1, bottom = table.bbox
    words = sorted(
        (w for w in pl_page.extract_words(extra_attrs=["size"]) if w["top"] >= bottom - 1 and w["x1"] > x0 and w["x0"] < x1),
        key=lambda w: (w["top"], w["x0"]),
    )
    rules = [e["top"] for e in pl_page.edges if e["orientation"] == "h" and e["x1"] > x0 and e["x0"] < x1]
    rows: list[list[float]] = []  # [top, bottom] per row
    size = None
    while words:
        row = [w for w in words if w["top"] - words[0]["top"] <= HEADER_ROW_SAME_Y]
        words = words[len(row):]
        top, row_bottom = min(w["top"] for w in row), max(w["bottom"] for w in row)
        prev = rows[-1][1] if rows else bottom
        row_size = max(w["size"] for w in row)
        size = size or row_size
        if top - prev > HEADER_ROW_MAX_GAP * (row_bottom - top) or row_size > size + 0.5:
            break
        if any(prev + 1 < y < top for y in rules):
            break
        phrases: list[list[float]] = []
        for w in sorted(row, key=lambda w: w["x0"]):
            if phrases and w["x0"] - phrases[-1][1] < HEADER_ROW_WORD_GAP * w["size"]:
                phrases[-1][1] = w["x1"]
            else:
                phrases.append([w["x0"], w["x1"]])
        columns = [
            next((i for i, c in enumerate(header) if c[0] - HEADER_ROW_X_SLACK <= p[0] and p[1] <= c[2] + HEADER_ROW_X_SLACK), None)
            for p in phrases
        ]
        if None in columns or (not rows and len(set(columns)) < 2):
            break
        rows.append([top, row_bottom])
    tiled = []
    for i, (_top, row_bottom) in enumerate(rows):
        start = tiled[-1][1] if tiled else bottom
        end = (row_bottom + rows[i + 1][0]) / 2 if i + 1 < len(rows) else row_bottom + 1
        tiled.append((start, end))
    return tiled


def _find_tables(pl_page, crop):
    settings = {}
    caps = _open_edge_caps(pl_page, crop)
    if caps:
        settings["explicit_horizontal_lines"] = caps
    sides = _open_side_closers(pl_page)
    if sides:
        settings["explicit_vertical_lines"] = sides
    return pl_page.find_tables(settings)


def _rule_runs(h_edges: list[dict]) -> list[tuple[float, float, float]]:
    """`(y, x0, x1)` per horizontal rule: the pieces at one y (within
    OPEN_EDGE_TOLERANCE) that touch are one rule."""
    runs: list[list[float]] = []
    for e in sorted(h_edges, key=lambda e: (round(e["top"]), e["x0"])):
        last = runs[-1] if runs else None
        if last and abs(last[0] - e["top"]) <= OPEN_EDGE_TOLERANCE and e["x0"] <= last[2] + OPEN_EDGE_TOLERANCE:
            last[2] = max(last[2], e["x1"])
        else:
            runs.append([e["top"], e["x0"], e["x1"]])
    return [tuple(r) for r in runs]


def _open_side_closers(pl_page) -> list[dict]:
    """Vertical lines that close a table row open at its left or right side:
    two neighbouring horizontal rules end at one x with no vertical rule
    there, a vertical rule elsewhere spans the row (it is part of a table),
    the table's side rule goes on at that x right above or below the row,
    and text lies between that rule and the open end. A header row whose
    outer border is not drawn otherwise loses its cells there, and their
    text. Two rules around a heading (no vertical rule), or two boxes of a
    diagram joined by arrows (no text beside the arrows), or a chart's
    gridlines (no side rule goes on), get no closer."""
    v_edges = [e for e in pl_page.edges if e["orientation"] == "v"]
    runs = _rule_runs([e for e in pl_page.edges if e["orientation"] == "h"])
    if not v_edges or len(runs) < 2:
        return []
    words = pl_page.extract_words()

    def spanning(x0: float, x1: float, top: float, bottom: float) -> list[float]:
        return [
            e["x0"] for e in v_edges
            if x0 - OPEN_EDGE_TOLERANCE <= e["x0"] <= x1 + OPEN_EDGE_TOLERANCE
            and e["top"] <= top + OPEN_EDGE_TOLERANCE and e["bottom"] >= bottom - OPEN_EDGE_TOLERANCE
        ]

    def holds_text(x0: float, x1: float, top: float, bottom: float) -> bool:
        return any(
            x0 <= (w["x0"] + w["x1"]) / 2 <= x1 and top <= (w["top"] + w["bottom"]) / 2 <= bottom for w in words
        )

    closers = []
    for end in (1, 2):  # a rule's left end (x0), then its right end (x1)
        by_x: dict[int, list[tuple]] = {}
        for run in runs:
            by_x.setdefault(round(run[end]), []).append(run)
        for x, group in by_x.items():
            group.sort()
            for upper, lower in zip(group, group[1:]):
                top, bottom = upper[0], lower[0]
                if any(top < r[0] < bottom and r[1] < x < r[2] for r in runs):
                    continue  # another rule between them: not neighbours
                if spanning(x, x, top, bottom):
                    continue  # closed already
                if not any(
                    abs(e["x0"] - x) <= OPEN_EDGE_TOLERANCE
                    and (abs(e["top"] - bottom) <= OPEN_EDGE_TOLERANCE or abs(e["bottom"] - top) <= OPEN_EDGE_TOLERANCE)
                    for e in v_edges
                ):
                    continue  # no side rule goes on at x: not a table's open side
                inner = (max(upper[1], lower[1]), x) if end == 2 else (x, min(upper[2], lower[2]))
                xs = spanning(inner[0] + 2 * OPEN_EDGE_TOLERANCE, inner[1] - 2 * OPEN_EDGE_TOLERANCE, top, bottom)
                if not xs:
                    continue  # no vertical rule spans the row: no table
                nearest = max(xs) if end == 2 else min(xs)
                if not holds_text(min(nearest, x), max(nearest, x), top, bottom):
                    continue
                closers.append({
                    "x0": x, "x1": x, "top": top, "bottom": bottom, "width": 0, "height": bottom - top,
                    "orientation": "v", "object_type": "line",
                })
    return closers


# A fill-only rect thicker than HIGHLIGHT_MIN_SIDE on both sides with an
# edge more than HIGHLIGHT_RULE_TOLERANCE from every thin rule (a thin rect
# or a line) is a text highlight, not a cell: its edges are no table edges.
HIGHLIGHT_MIN_SIDE = 2.0  # pt
# A dark band at most this thick is a rule, never a highlight (a highlight is
# light, or its text could not be read): a black spacer band between a
# header and the first row parts them.
RULE_BAND_MAX_SIDE = 4.0  # pt
RULE_BAND_MAX_LIGHTNESS = 0.5
HIGHLIGHT_RULE_TOLERANCE = 1.5  # pt


def _is_white(color) -> bool:
    """True for a pdfplumber colour that is white: gray or RGB channels at
    INVISIBLE_FILL_MIN or more, or CMYK channels near 0."""
    if isinstance(color, (int, float)):
        color = (color,)
    if not isinstance(color, (tuple, list)) or not color or not all(isinstance(c, (int, float)) for c in color):
        return False
    if len(color) == 4:
        return all(c <= 1 - INVISIBLE_FILL_MIN for c in color)
    return all(c >= INVISIBLE_FILL_MIN for c in color)


def _without_fill_rects(pl_page, crop: list[float] | None):
    """`(visible, unhighlighted)`: `pl_page` without its invisible
    fill-only rects (white, no stroke: they paint nothing, so they draw no
    table edge), and that page without its highlight rects too
    (HIGHLIGHT_MIN_SIDE). A rect that matches the crop rect is the content
    frame's own fill, which closes a table cut at the crop edge; it stays."""
    def frame(o) -> bool:
        return crop is not None and furniture_lib.bbox_matches([o["x0"], o["top"], o["x1"], o["bottom"]], crop)

    def fill_only(o) -> bool:
        return o["object_type"] == "rect" and bool(o.get("fill")) and not o.get("stroke") and not frame(o)

    def thick(o) -> bool:
        return fill_only(o) and o["width"] > HIGHLIGHT_MIN_SIDE and o["height"] > HIGHLIGHT_MIN_SIDE

    visible = pl_page.filter(lambda o: not (fill_only(o) and _is_white(o.get("non_stroking_color"))))
    rules = visible.filter(lambda o: not thick(o)).edges
    xs = [e["x0"] for e in rules if e["orientation"] == "v"]
    ys = [e["top"] for e in rules if e["orientation"] == "h"]

    def dark_band(o) -> bool:
        color = o.get("non_stroking_color")
        if isinstance(color, (int, float)):
            color = (color,)
        if not isinstance(color, (tuple, list)) or not color or not all(isinstance(c, (int, float)) for c in color):
            return False
        lightness = 1 - max(color) if len(color) == 4 else sum(color) / len(color)
        return min(o["width"], o["height"]) <= RULE_BAND_MAX_SIDE and lightness < RULE_BAND_MAX_LIGHTNESS

    def highlight(o) -> bool:
        return thick(o) and not dark_band(o) and not (
            _near_any(o["x0"], xs, HIGHLIGHT_RULE_TOLERANCE) and _near_any(o["x1"], xs, HIGHLIGHT_RULE_TOLERANCE)
            and _near_any(o["top"], ys, HIGHLIGHT_RULE_TOLERANCE) and _near_any(o["bottom"], ys, HIGHLIGHT_RULE_TOLERANCE)
        )

    return visible, visible.filter(lambda o: not highlight(o))


_plumber_cache: dict = {}


def _plumber_doc(pdf_path: Path):
    """The open pdfplumber doc for `pdf_path`, kept across calls: its first
    `.pages` access parses every page object, so reopening it per page made
    a whole-document run quadratic in page count. Only the most recent file
    stays open.
    shortcut: (mtime, size) spots a rewritten file, but not a same-size
    rewrite within one mtime tick; key on content if that ever matters."""
    stat = Path(pdf_path).stat()
    key = (str(Path(pdf_path).resolve()), stat.st_mtime_ns, stat.st_size)
    if key not in _plumber_cache:
        for doc in _plumber_cache.values():
            doc.close()
        _plumber_cache.clear()
        _plumber_cache[key] = pdfplumber.open(pdf_path)
    return _plumber_cache[key]


# Follow-up R20: rule ends within this many points count as one y, and a
# horizontal rule within it closes them.
OPEN_EDGE_TOLERANCE = 1.0  # pt


# A horizontal edge at most this long on a rule's end is its corner piece,
# not a rule that closes a cell.
CORNER_PIECE_MAX_LENGTH = 2.0  # pt


def _end_is_open(h_edges: list[dict], x: float, y: float) -> bool:
    """True when no horizontal edge touches the point (`x`, `y`): a
    vertical rule's end there closes no cell."""
    return not any(
        abs(e["top"] - y) <= OPEN_EDGE_TOLERANCE
        and e["x1"] - e["x0"] > CORNER_PIECE_MAX_LENGTH
        and e["x0"] - OPEN_EDGE_TOLERANCE <= x <= e["x1"] + OPEN_EDGE_TOLERANCE
        for e in h_edges
    )


def _gap_is_covered(h_edges: list[dict], x0: float, x1: float, y: float) -> bool:
    """True when horizontal edges at `y` cover at least half of `x0`..`x1`."""
    covered = sum(
        max(0.0, min(e["x1"], x1) - max(e["x0"], x0)) for e in h_edges if abs(e["top"] - y) <= OPEN_EDGE_TOLERANCE
    )
    return covered >= (x1 - x0) / 2


def _open_edge_caps(pl_page, crop: list[float] | None = None) -> list[dict]:
    """Follow-up R20: cap rules for a table row left open at the page edge.

    A vertical rule's end is open when no horizontal edge (other than a
    corner piece) touches it. Take the vertical rules whose top ends lie at
    one y at or above the page's first word (or whose bottom ends lie at
    one y at or below its last word). Between two neighbouring such rules,
    at least one of them open there, with no horizontal edge over the gap,
    the row has no closing edge and pdfplumber drops or splits it. Each such
    gap gives an explicit horizontal line across just those two rules (so
    it can not cut another table): the whole row is open, or only its
    middle cells, which go on from the previous page. A box whose sides end
    on its own top edge has no open end, so two closed tables side by side
    are not joined. A y on the crop's own top or bottom edge is the content
    frame, not a row edge, and gets no cap."""
    v_edges = [e for e in pl_page.edges if e["orientation"] == "v"]
    h_edges = [e for e in pl_page.edges if e["orientation"] == "h"]
    words = pl_page.extract_words()
    if len(v_edges) < 2 or not words:
        return []
    text_top = min(w["top"] for w in words)
    text_bottom = max(w["bottom"] for w in words)
    caps = []
    for key, beyond_text in (
        ("top", lambda y: y <= text_top + OPEN_EDGE_TOLERANCE),
        ("bottom", lambda y: y >= text_bottom - OPEN_EDGE_TOLERANCE),
    ):
        groups: dict[int, list[dict]] = {}
        for e in v_edges:
            groups.setdefault(round(e[key]), []).append(e)
        for y, group in groups.items():
            if len(group) < 2 or not beyond_text(y):
                continue
            if crop is not None and (abs(y - crop[1]) <= OPEN_EDGE_TOLERANCE or abs(y - crop[3]) <= OPEN_EDGE_TOLERANCE):
                continue
            group.sort(key=lambda e: e["x0"])
            for left, right in zip(group, group[1:]):
                if not (_end_is_open(h_edges, left["x0"], left[key]) or _end_is_open(h_edges, right["x0"], right[key])):
                    continue
                if _gap_is_covered(h_edges, left["x1"], right["x0"], y):
                    continue
                x0, x1 = left["x0"], right["x1"]
                caps.append({
                    "x0": x0, "x1": x1, "top": y, "bottom": y, "width": x1 - x0, "height": 0,
                    "orientation": "h", "object_type": "line",
                })
    return caps


def _is_content_frame(table_bbox, rect) -> bool:
    """Follow-up R12: a table on the cropped page that is the content frame
    itself (see page_tables)."""
    rect_area = max(1e-6, (rect[2] - rect[0]) * (rect[3] - rect[1]))
    table_area = max(0.0, table_bbox[2] - table_bbox[0]) * max(0.0, table_bbox[3] - table_bbox[1])
    return table_area / rect_area > FRAME_TABLE_CONTENT_FRACTION and furniture_lib.bbox_matches(table_bbox, rect)


def is_grid_table(table: dict, drawings: list[dict] | None = None) -> bool:
    """Follow-up R11, re-review 2 I1: True when `table` (a `page_tables`
    entry) is a chart's grid, not a table: at most
    GRID_TABLE_MAX_FILLED_FRACTION of its cells hold text, or `drawings`
    (the overlapping cluster's drawings) hold a data series
    (`_has_data_series`)."""
    if table["filled_fraction"] <= GRID_TABLE_MAX_FILLED_FRACTION:
        return True
    return _has_data_series(table, drawings or [])


def _near_any(value: float, grid: list[float], tolerance: float) -> bool:
    return any(abs(value - g) <= tolerance for g in grid)


def _inside(bbox, rect, tolerance: float) -> bool:
    return (
        bbox[0] >= rect[0] - tolerance and bbox[1] >= rect[1] - tolerance
        and bbox[2] <= rect[2] + tolerance and bbox[3] <= rect[3] + tolerance
    )


def _is_corner_arc(bbox, table_bbox, tolerance: float) -> bool:
    """True when `bbox` (a curve's) is at most GRID_CORNER_ARC_MAX on each
    side and lies at a corner of `table_bbox`: a rounded table corner."""
    if bbox[2] - bbox[0] > GRID_CORNER_ARC_MAX or bbox[3] - bbox[1] > GRID_CORNER_ARC_MAX:
        return False
    m = GRID_CORNER_ARC_MAX
    return any(
        _inside(bbox, [cx - m, cy - m, cx + m, cy + m], tolerance)
        for cx in (table_bbox[0], table_bbox[2])
        for cy in (table_bbox[1], table_bbox[3])
    )


def _off_grid_item_bbox(item, xs: list[float], ys: list[float], table_bbox, tolerance: float) -> list[float] | None:
    """The bbox of one path item when it is NOT on the table's cell
    boundaries (`xs`, `ys`, within `tolerance`), else None. An
    axis-aligned line is on them when it lies on a boundary y (horizontal)
    or x (vertical); a rect, clipped to the table bbox, when all four
    edges do (a fill overshooting the table edge is shading, a rule
    outside it is border); a small curve at a
    table corner is a rounded corner (`_is_corner_arc`). Anything else (a
    diagonal, a curve, a bar) is off the grid."""
    op = item[0]
    if op == "l":
        p1, p2 = item[1], item[2]
        if abs(p1.y - p2.y) <= TEXT_BOX_AXIS_TOLERANCE and _near_any(p1.y, ys, tolerance):
            return None
        if abs(p1.x - p2.x) <= TEXT_BOX_AXIS_TOLERANCE and _near_any(p1.x, xs, tolerance):
            return None
        return [min(p1.x, p2.x), min(p1.y, p2.y), max(p1.x, p2.x), max(p1.y, p2.y)]
    if op == "re" or (op == "qu" and item[1].is_rectangular):
        r = (item[1] if op == "re" else item[1].rect) & fitz.Rect(table_bbox)
        if r.is_empty:
            return None
        on_grid = (
            _near_any(r.x0, xs, tolerance) and _near_any(r.x1, xs, tolerance)
            and _near_any(r.y0, ys, tolerance) and _near_any(r.y1, ys, tolerance)
        )
        return None if on_grid else [r.x0, r.y0, r.x1, r.y1]
    if op == "qu":
        points = [item[1].ul, item[1].ur, item[1].ll, item[1].lr]
    else:
        points = [p for p in item[1:] if hasattr(p, "x")]
    if not points:
        return None
    bbox = [min(p.x for p in points), min(p.y for p in points), max(p.x for p in points), max(p.y for p in points)]
    if op == "c" and _is_corner_arc(bbox, table_bbox, tolerance):
        return None
    return bbox


def _has_data_series(
    table: dict, drawings: list[dict], tolerance: float = furniture_lib.FRAME_MATCH_TOLERANCE
) -> bool:
    """Re-review 2 I1, rule (a): True when one drawing of `drawings` has
    path items off the table's cell boundaries (`_off_grid_item_bbox`),
    and their union (each item clipped to the table bbox) reaches into the
    table but does not stay inside one cell. A data series crosses cells; a check mark, a cross or a diagonal
    "n/a" stroke stays inside its cell."""
    cells = table.get("cells") or []
    if not cells:
        return False
    xs = sorted({c[0] for c in cells} | {c[2] for c in cells})
    ys = sorted({c[1] for c in cells} | {c[3] for c in cells})
    table_bbox = table["bbox"]
    for d in drawings:
        off = [
            [max(b[0], table_bbox[0]), max(b[1], table_bbox[1]), min(b[2], table_bbox[2]), min(b[3], table_bbox[3])]
            for b in (_off_grid_item_bbox(item, xs, ys, table_bbox, tolerance) for item in d.get("items", []))
            if b is not None
        ]
        off = [b for b in off if b[0] <= b[2] and b[1] <= b[3]]
        if not off:
            continue
        union = _union_bbox(off)
        if furniture_lib.overlap_ratio(union, table_bbox) <= 0:
            continue
        if not any(_inside(union, cell, tolerance) for cell in cells):
            return True
    return False


def _matches_repeated_drawing(drawing: dict, bbox, repeated_drawings: list[dict]) -> bool:
    """True when `drawing` matches a `repeated_drawings` entry: the same
    drawing type (when the entry records one) and a rect within
    FRAME_MATCH_TOLERANCE."""
    dtype = drawing.get("type")
    return any(
        (entry.get("type") is None or entry.get("type") == dtype)
        and furniture_lib.bbox_matches(bbox, entry["bbox"])
        for entry in repeated_drawings
    )


def _furniture_band_overlap_fraction(bbox, page_height: float, content_rect: list[float] | None = None) -> float:
    """Fraction of `bbox`'s own area that lies within the top or bottom
    furniture band of the page (0.0-1.0): `furniture.band_limits`, the
    FURNITURE_EDGE_BAND or, follow-up R13, the area outside the content
    rect.

    Task A5b tightened this from a bare *overlap* test (any part of bbox in
    the band at all excluded the whole cluster) to this majority-area test,
    because the bare-overlap version excluded a genuinely tall real figure
    just for reaching into the band -- the brief's example is a tall
    diagram that mostly sits outside the band but grazes it at one edge.
    Requiring MORE than half the cluster's own area to be inside the band
    (see FURNITURE_BAND_AREA_THRESHOLD) still catches a region-sized
    page-frame border reliably (its bbox spans nearly the whole page, so
    even just its two band-height strips are a large fraction of a
    genuinely small candidate, and a real frame is caught primarily by
    frame_drawings now, not this rule) while keeping a real figure that
    only grazes the band."""
    if page_height <= 0:
        return 0.0
    x0, y0, x1, y1 = bbox
    width = max(0.0, x1 - x0)
    total_height = max(0.0, y1 - y0)
    area = width * total_height
    if area <= 0:
        return 0.0
    top_limit, bottom_limit = furniture_lib.band_limits(page_height, content_rect)
    top_overlap = max(0.0, min(y1, top_limit) - max(y0, 0.0))
    bottom_overlap = max(0.0, min(y1, page_height) - max(y0, bottom_limit))
    return (width * (top_overlap + bottom_overlap)) / area


_overlap_ratio = furniture_lib.overlap_ratio


def _overlaps_table(bbox, table_bbox) -> bool:
    return (
        _overlap_ratio(bbox, table_bbox) > TABLE_OVERLAP_THRESHOLD
        or _overlap_ratio(table_bbox, bbox) > TABLE_OVERLAP_THRESHOLD
    )


# A cluster's drawings outside every table it overlaps, or inside one cell,
# are a figure of their own when there are at least this many (a shaded
# cell is one drawing, a chart dozens).
TABLE_SIDE_FIGURE_MIN_DRAWINGS = 5


def _figures_beside_tables(members: list[dict], tables: list[dict]) -> list[list[float]]:
    """The figures in a cluster that overlaps `tables`: the bbox of its
    drawings that touch no table, and of those strictly inside one cell
    (a chart set in a table cell), each when there are at least
    TABLE_SIDE_FIGURE_MIN_DRAWINGS and one has a curve or a sloped line
    (shaded cells are no figure). A table's own rules lie on its cell
    edges (or its border, within FRAME_MATCH_TOLERANCE), so they count for
    neither."""
    groups: dict[tuple, list[dict]] = {}
    for d in members:
        r = [d["rect"].x0, d["rect"].y0, d["rect"].x1, d["rect"].y1]
        tol = furniture_lib.FRAME_MATCH_TOLERANCE  # a border rule lies on or just outside the table bbox
        touching = [
            t for t in tables
            if r[0] <= t["bbox"][2] + tol and r[2] >= t["bbox"][0] - tol
            and r[1] <= t["bbox"][3] + tol and r[3] >= t["bbox"][1] - tol
        ]
        if not touching:
            groups.setdefault((), []).append(d)
            continue
        cell = next(
            (c for t in touching for c in t.get("cells", []) if c and c[0] < r[0] and c[1] < r[1] and r[2] < c[2] and r[3] < c[3]),
            None,
        )
        if cell is not None:
            groups.setdefault(tuple(cell), []).append(d)
    return [
        _union_bbox([[d["rect"].x0, d["rect"].y0, d["rect"].x1, d["rect"].y1] for d in group])
        for group in groups.values()
        if len(group) >= TABLE_SIDE_FIGURE_MIN_DRAWINGS and any(_is_sloped_or_curved(d) for d in group)
    ]


def _is_sloped_or_curved(drawing: dict) -> bool:
    """`drawing` has a curve or a sloped line (a data series, a connector):
    a table's fills and rules have neither."""
    for item in drawing.get("items", []):
        if item[0] == "c":
            return True
        if item[0] == "l" and abs(item[2].x - item[1].x) > 1 and abs(item[2].y - item[1].y) > 1:
            return True
    return False


def _drawings_in_cluster(cluster_rect, drawings: list[dict]) -> list[dict]:
    """The drawings whose own rect lies inside `cluster_rect` (1pt slack):
    `cluster_drawings()` returns only the cluster rects, not which drawings
    formed each one."""
    slack = 1.0
    return [
        d for d in drawings
        if d["rect"].x0 >= cluster_rect.x0 - slack and d["rect"].y0 >= cluster_rect.y0 - slack
        and d["rect"].x1 <= cluster_rect.x1 + slack and d["rect"].y1 <= cluster_rect.y1 + slack
    ]


def _forms_one_rectangle(drawings: list[dict]) -> bool:
    """True when every path item of `drawings` together draws exactly one
    axis-aligned rectangle: one distinct `re` (or rectangular `qu`) item,
    or 1..TEXT_BOX_MAX_LINE_ITEMS axis-aligned `l` items, and nothing else
    (no curve, no diagonal line, no second rectangle). See
    TEXT_BOX_MAX_LINE_ITEMS."""
    rects = []
    line_count = 0
    for d in drawings:
        for item in d.get("items", []):
            op = item[0]
            if op == "re":
                rects.append(list(item[1]))
            elif op == "qu" and item[1].is_rectangular:
                rects.append(list(item[1].rect))
            elif op == "l":
                p1, p2 = item[1], item[2]
                if abs(p1.x - p2.x) > TEXT_BOX_AXIS_TOLERANCE and abs(p1.y - p2.y) > TEXT_BOX_AXIS_TOLERANCE:
                    return False
                line_count += 1
            else:
                return False
    if rects:
        return line_count == 0 and all(furniture_lib.bbox_matches(r, rects[0]) for r in rects)
    return 1 <= line_count <= TEXT_BOX_MAX_LINE_ITEMS


def _is_text_box(cluster_rect, drawings: list[dict], page_lines: list[dict]) -> bool:
    """Fix wave I1: see TEXT_BOX_MAX_LINE_ITEMS. `page_lines` is the page's
    `_page_lines()` scan; a line counts as inside when it is majority-inside
    the unpadded cluster rect (`line_in_region`)."""
    members = _drawings_in_cluster(cluster_rect, drawings)
    if not members or not _forms_one_rectangle(members):
        return False
    raw_bbox = [cluster_rect.x0, cluster_rect.y0, cluster_rect.x1, cluster_rect.y1]
    return any(line_in_region(line["bbox"], raw_bbox) for line in page_lines)


def _lightness(fill) -> float:
    """Mean channel value of a PyMuPDF fill (gray, RGB or CMYK), 0 dark to 1 white."""
    if len(fill) == 4:
        return 1 - max(fill)
    return sum(fill) / len(fill)


def is_text_highlight(cluster_rect, drawings: list[dict], page_lines: list[dict]) -> bool:
    """See TEXT_HIGHLIGHT_MAX_HEIGHT."""
    highlights = []
    for d in _drawings_in_cluster(cluster_rect, drawings):
        fill = d.get("fill")
        if d.get("color") is not None or not fill or any(item[0] != "re" for item in d.get("items", [])):
            return False
        r = d["rect"]
        if min(r.width, r.height) <= HIGHLIGHT_MIN_SIDE:
            continue  # a thin rule
        if r.height > TEXT_HIGHLIGHT_MAX_HEIGHT or _lightness(fill) < RULE_BAND_MAX_LIGHTNESS:
            return False
        highlights.append(r)
    return any(
        r.y0 <= (line["bbox"][1] + line["bbox"][3]) / 2 <= r.y1 and line["bbox"][0] < r.x1 and line["bbox"][2] > r.x0
        for r in highlights
        for line in page_lines
    )


def _is_stroke_graphic(cluster_rect, drawings: list[dict], page_lines: list[dict]) -> bool:
    """See STROKE_GRAPHIC_MIN_CURVES."""
    curves = sum(1 for d in _drawings_in_cluster(cluster_rect, drawings) for item in d.get("items", []) if item[0] == "c")
    raw_bbox = [cluster_rect.x0, cluster_rect.y0, cluster_rect.x1, cluster_rect.y1]
    return curves >= STROKE_GRAPHIC_MIN_CURVES and not any(line_in_region(line["bbox"], raw_bbox) for line in page_lines)


def _boxes_adjacent(a, b, max_gap: float = BOX_GROUP_MAX_GAP) -> bool:
    """True when bboxes `a` and `b` are at most `max_gap` apart on one axis
    and overlap on the other (see BOX_GROUP_MAX_GAP)."""
    x_gap = max(a[0], b[0]) - min(a[2], b[2])
    y_gap = max(a[1], b[1]) - min(a[3], b[3])
    return (x_gap <= max_gap and y_gap < 0) or (y_gap <= max_gap and x_gap < 0)


def group_boxes(boxes: list[list[float]], max_gap: float = BOX_GROUP_MAX_GAP) -> list[list[list[float]]]:
    """`boxes` split into groups of adjacent boxes (`_boxes_adjacent`,
    joined transitively). A box with no neighbour is a group of one. Groups
    keep the input order of their first box."""
    parent = list(range(len(boxes)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            if _boxes_adjacent(boxes[i], boxes[j], max_gap):
                parent[root(j)] = root(i)
    groups: dict[int, list[list[float]]] = {}
    for i, box in enumerate(boxes):
        groups.setdefault(root(i), []).append(box)
    return list(groups.values())


def _union_bbox(boxes: list[list[float]]) -> list[float]:
    return [
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ]


def line_in_region(line_bbox, region_bbox, threshold: float = LINE_OVERLAP_THRESHOLD) -> bool:
    """True if `line_bbox` (a text line's own bbox) is majority-inside
    `region_bbox` -- the single overlap test both extract_text.py (to drop
    the line from paragraph/heading extraction) and this module's own
    region_text_lines() (to collect it into figure_text) use, so the two
    scripts' answers can never drift apart from each other."""
    return _overlap_ratio(line_bbox, region_bbox) > threshold


# Follow-up R19: a fill channel at or above this counts as white.
INVISIBLE_FILL_MIN = 0.98


def is_invisible_drawing(drawing: dict) -> bool:
    """Follow-up R19: True for a drawing that paints nothing visible on a
    white page -- a fill with no stroke, and the fill white. Word paints
    such rects behind body text; they are not figure evidence."""
    fill = drawing.get("fill")
    if drawing.get("color") is not None or not fill:
        return False
    return all(channel >= INVISIBLE_FILL_MIN for channel in fill)


def detect_figure_regions_with_exclusions(
    page, page_number: int, pdf_path: Path,
    frame_tables: list[dict] | None = None,
    frame_drawings: list[dict] | None = None,
    repeated_drawings: list[dict] | None = None,
    content_rect: list[float] | None = None,
    furniture_xrefs: set[int] | None = None,
) -> tuple[list[dict], list[dict]]:
    """The full detection pipeline (see module docstring): returns
    `(regions, excluded_regions)`.

    `regions`: candidate figure regions that survived every exclusion rule,
    `[{"bbox": [x0, y0, x1, y1]}, ...]`, sorted top-to-bottom by bbox y0.

    `excluded_regions`: Task A5b -- every drawing/cluster a filter removed,
    `[{"bbox": [...], "reason": "frame_drawing"|"repeated_drawing"|"tiny"|
    "text_box"|"furniture_band"|"table_overlap"|"grid_table"|"table_in_figure"|"invisible_drawing"|
    "bitmap_panel"}]`,
    sorted the same way.
    A "grid_table" entry is a pdfplumber table that is a chart's grid; its
    cluster is in `regions`. The page's
    repeated drawings give one summary entry (union bbox plus `count`), not
    one entry per line. This is the "no silent drops"
    record: `extract_images.py` writes it into the page's image shard so a
    large dropped region is visible to `grade-output`'s
    `large_region_excluded` gate and to a human reviewer, instead of simply
    vanishing the way the pre-A5b size-based filter did."""
    frame_tables = frame_tables or []
    frame_drawings = frame_drawings or []
    repeated_drawings = repeated_drawings or []
    page_width, page_height = page.rect.width, page.rect.height
    page_area = page_width * page_height
    if page_area <= 0:
        return [], []
    # Re-review 2 I2: a rect that does not fit this page is not used for
    # the band test, the tables or the reference area.
    content_rect = furniture_lib.page_content_rect({"content_rect": content_rect}, page_width, page_height)

    drawings = page.get_drawings()
    significant = []
    excluded_regions = []
    repeated_bboxes = []
    for d in drawings:
        rect = d["rect"]
        bbox = [rect.x0, rect.y0, rect.x1, rect.y1]
        if furniture_lib.matches_any_frame(bbox, frame_drawings):
            excluded_regions.append({"bbox": bbox, "reason": "frame_drawing"})
            continue
        if _matches_repeated_drawing(d, bbox, repeated_drawings):
            repeated_bboxes.append(bbox)
            continue
        if is_invisible_drawing(d):
            excluded_regions.append({"bbox": bbox, "reason": "invisible_drawing"})
            continue
        significant.append(d)
    if repeated_bboxes:
        union = list(repeated_bboxes[0])
        for b in repeated_bboxes[1:]:
            union = [min(union[0], b[0]), min(union[1], b[1]), max(union[2], b[2]), max(union[3], b[3])]
        excluded_regions.append({"bbox": union, "reason": "repeated_drawing", "count": len(repeated_bboxes)})

    # No drawings: bitmaps and labels may still form a figure zone.
    clusters = page.cluster_drawings(drawings=significant) if significant else []
    tables = page_tables(pdf_path, page_number, frame_tables, content_rect)
    panels = bitmap_panels(page)
    page_lines = _page_lines(page)
    reference_area = page_area
    if content_rect:
        reference_area = max(1e-6, (content_rect[2] - content_rect[0]) * (content_rect[3] - content_rect[1]))

    # The padding stops at the content rect (or the page): it never takes in
    # the title block. The drawing itself is never cut.
    limits = content_rect or [0.0, 0.0, page_width, page_height]

    def padded(raw) -> list[float]:
        return [
            max(0.0, min(raw[0], limits[0]), raw[0] - REGION_PADDING),
            max(0.0, min(raw[1], limits[1]), raw[1] - REGION_PADDING),
            min(page_width, max(raw[2], limits[2]), raw[2] + REGION_PADDING),
            min(page_height, max(raw[3], limits[3]), raw[3] + REGION_PADDING),
        ]

    regions = []

    def keep_unless_band_or_table(bbox, members: list[dict] | None = None) -> None:
        if _furniture_band_overlap_fraction(bbox, page_height, content_rect) > FURNITURE_BAND_AREA_THRESHOLD:
            excluded_regions.append({"bbox": bbox, "reason": "furniture_band"})
            return
        overlapping = [t for t in tables if _overlaps_table(bbox, t["bbox"])]
        area = max(0.0, bbox[2] - bbox[0]) * max(0.0, bbox[3] - bbox[1])
        page_sized = area / reference_area > GRID_TABLE_MAX_CLUSTER_FRACTION
        if (
            overlapping and not page_sized
            and sum(_overlap_ratio(bbox, t["bbox"]) for t in overlapping) < TABLE_IN_FIGURE_MAX_COVER
        ):
            # Small tables inside a large drawing (a legend, labels on
            # backgrounds) are part of the figure; not on a page-sized
            # cluster (a page border joins every drawing into one).
            for t in overlapping:
                excluded_regions.append({"bbox": list(t["bbox"]), "reason": "table_in_figure"})
        elif overlapping:
            # Follow-up R11: a chart's grid read as a table does not hide
            # the chart. Only when every overlapping table is a grid table,
            # and (R16) the cluster is not page-sized.
            if page_sized or not all(is_grid_table(t, members) for t in overlapping):
                excluded_regions.append({"bbox": bbox, "reason": "table_overlap"})
                # A drawing beside the table, or inside one of its cells,
                # is still a figure of its own.
                regions.extend({"bbox": padded(part)} for part in _figures_beside_tables(members or [], overlapping))
                return
            for t in overlapping:
                excluded_regions.append(
                    {"bbox": list(t["bbox"]), "reason": "grid_table", "filled_cells": t["filled_cells"]}
                )
        regions.append({"bbox": bbox})

    box_candidates = []  # raw [x0, y0, x1, y1] of each would-be text box
    for rect in clusters:
        raw = [rect.x0, rect.y0, rect.x1, rect.y1]
        if any(_inside(raw, panel, PANEL_TOLERANCE) for panel in panels):
            excluded_regions.append({"bbox": raw, "reason": "bitmap_panel"})  # drawn on a panel, which is the figure
            continue
        bbox = padded(raw)
        area = max(0.0, bbox[2] - bbox[0]) * max(0.0, bbox[3] - bbox[1])
        if area / page_area < MIN_CLUSTER_AREA_FRACTION and not _is_stroke_graphic(rect, significant, page_lines):
            excluded_regions.append({"bbox": bbox, "reason": "tiny"})
            continue
        if _is_text_box(rect, significant, page_lines) or is_text_highlight(rect, significant, page_lines):
            box_candidates.append(raw)
            continue
        keep_unless_band_or_table(bbox, _drawings_in_cluster(rect, significant))

    # Follow-up R2: a group of nearby boxes, or a single box, with a figure
    # caption next to it is a box diagram, not body text.
    for group in group_boxes(box_candidates):
        union = _union_bbox(group)
        if _nearest_caption_line(page_lines, union, BOX_CAPTION_MAX_GAP, is_figure_caption):
            keep_unless_band_or_table(padded(union))
        else:
            for raw in group:
                excluded_regions.append({"bbox": padded(raw), "reason": "text_box"})

    _merge_figure_zones(
        page, regions, excluded_regions, page_lines, tables, padded, furniture_xrefs, content_rect, page_area,
        panels,
    )
    _absorb_edge_labels(regions, page_lines, page_height, content_rect)
    # A panel is a figure as printed: no table or band rule applies to it.
    regions.extend({"bbox": panel} for panel in panels)
    regions.sort(key=lambda r: r["bbox"][1])
    excluded_regions.sort(key=lambda r: r["bbox"][1])
    return regions, excluded_regions


# Follow-up R22: a label line is at most this long, and within this gap of
# a region's edge.
EDGE_LABEL_MAX_CHARS = 16
EDGE_LABEL_MAX_WORDS = 2
EDGE_LABEL_MAX_GAP = 6.0  # pt


def _rect_gap(a, b) -> float:
    """The distance between two bboxes (0 when they touch or overlap)."""
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return max(dx, dy)


def _absorb_edge_labels(
    regions: list[dict], page_lines: list[dict], page_height: float | None = None, content_rect: list[float] | None = None
) -> None:
    """Follow-up R22: grow each region over the short label lines printed
    just outside it ("CW", "Unom", "10%"). A label line has at most
    EDGE_LABEL_MAX_CHARS characters and EDGE_LABEL_MAX_WORDS words, is not
    a caption, is not already majority-inside a region, lies within
    EDGE_LABEL_MAX_GAP of the region, and its y-range overlaps the
    region's. The region is the drawing padded by REGION_PADDING, so a
    label under an axis that reaches into the padding qualifies. Known
    limit: a short body line printed that close to a drawing qualifies
    too; a line at normal spacing above or below a figure does not. A
    label goes to the nearest region. A line in the furniture band (with
    `content_rect`, outside it) is page furniture, never a label. Changes
    `regions` in place."""
    if not regions:
        return
    for line in page_lines:
        text = line["text"]
        if len(text) > EDGE_LABEL_MAX_CHARS or len(text.split()) > EDGE_LABEL_MAX_WORDS:
            continue
        if CAPTION_PATTERN.match(text) or furniture_lib.in_furniture_band(line["bbox"], page_height, content_rect):
            continue
        if any(line_in_region(line["bbox"], r["bbox"]) for r in regions):
            continue
        beside = [
            r for r in regions
            if line["bbox"][1] < r["bbox"][3] and line["bbox"][3] > r["bbox"][1]
            and _rect_gap(line["bbox"], r["bbox"]) <= EDGE_LABEL_MAX_GAP
        ]
        if not beside:
            continue
        region = min(beside, key=lambda r: _rect_gap(line["bbox"], r["bbox"]))
        region["bbox"] = _union_bbox([region["bbox"], list(line["bbox"])])


# Figure zones: a figure drawn from many small parts (tiny drawings, a few
# bitmaps, several chart clusters) with labels in a smaller font is one
# figure. A label line is smaller than ZONE_LABEL_SIZE_FACTOR x the body
# size. Parts and labels join when at most ZONE_MAX_GAP apart vertically
# and no flow line (body text, a "[...]" marker, a heading) lies inside
# their union.
ZONE_LABEL_SIZE_FACTOR = 0.9
ZONE_MAX_GAP = 24.0  # pt
# A cluster of this many label lines with no drawing or bitmap is recorded
# as `figure_labels`: a figure the detector may have missed.
ZONE_MIN_LABEL_CLUSTER = 4
MARKER_PATTERN = re.compile(r"^\[[^\[\]]+\]$")
SECTION_NUMBER_PATTERN = re.compile(r"^\d+(\.\d+)+\.?(\s|$)")

_BODY_SIZES: dict = {}


def _document_body_size(page) -> float:
    """fonts.document_body_size for `page`'s document, computed once per
    open document."""
    doc = page.parent
    key = (id(doc), doc.name, doc.page_count)
    if key not in _BODY_SIZES:
        _BODY_SIZES[key] = fonts.document_body_size(doc)
    return _BODY_SIZES[key]


def line_kind(line: dict, body_size: float) -> str:
    """"label" (a smaller font than the body: figure text), "flow" (body
    text, a marker, a caption, a numbered heading: never inside a figure)
    or "neutral" (a short body-size line, at most EDGE_LABEL_MAX_CHARS and
    EDGE_LABEL_MAX_WORDS: may be either)."""
    text = line["text"]
    if MARKER_PATTERN.match(text) or CAPTION_PATTERN.match(text):
        return "flow"
    if body_size and 0 < line.get("size", 0) < ZONE_LABEL_SIZE_FACTOR * body_size:
        return "label"
    if SECTION_NUMBER_PATTERN.match(text):
        return "flow"
    if len(text) <= EDGE_LABEL_MAX_CHARS and len(text.split()) <= EDGE_LABEL_MAX_WORDS:
        return "neutral"
    return "flow"


def _merge_figure_zones(
    page, regions: list[dict], excluded_regions: list[dict], page_lines: list[dict], tables: list[dict],
    padded, furniture_xrefs: set[int] | None, content_rect: list[float] | None, reference_area: float,
    panels: list[list[float]] | None = None,
) -> None:
    """Join a figure's parts into one region (see ZONE_LABEL_SIZE_FACTOR).
    Parts are the kept regions, the `tiny` clusters and the page's bitmaps;
    the label lines around them join too. A group becomes one region
    (`"zone": True`) when it holds at least two parts, or one part and a
    label outside it, and covers at least MIN_CLUSTER_AREA_FRACTION of the
    page. A table mostly inside a zone is the figure's (`table_in_figure`);
    a table only partly inside it, or a flow line inside the zone, keeps
    the parts as they were. A group of ZONE_MIN_LABEL_CLUSTER or more
    labels with no part is
    recorded as `figure_labels`. A bitmap or label on a bitmap panel
    belongs to the panel's figure and takes no part. Changes `regions`
    and `excluded_regions` in place. A label line inside a table is the
    table's text (a small-font table), so it joins no group."""
    page_height = page.rect.height
    body_size = _document_body_size(page)
    flow, labels = [], []
    for line in page_lines:
        if furniture_lib.in_furniture_band(line["bbox"], page_height, content_rect):
            continue
        kind = line_kind(line, body_size)
        if kind == "flow":
            flow.append(line["bbox"])
        elif kind == "label" and not any(line_in_region(line["bbox"], t["bbox"]) for t in tables):
            # A small-font table's cell text is the table's, not a figure label.
            labels.append(line["bbox"])
    parts = [r["bbox"] for r in regions] + [r["bbox"] for r in excluded_regions if r["reason"] == "tiny"]
    parts += [
        b for b in bitmap_bboxes(page, furniture_xrefs, content_rect)
        if not furniture_lib.in_furniture_band(b, page_height, content_rect)
    ]
    items = [(list(b), True) for b in parts] + [(list(b), False) for b in labels]
    items = [it for it in items if not any(_inside(it[0], p, PANEL_TOLERANCE) for p in panels or [])]

    def clear(bbox) -> bool:
        return not any(line_in_region(f, bbox) for f in flow)

    parent = list(range(len(items)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, (a, _) in enumerate(items):
        for j in range(i + 1, len(items)):
            b = items[j][0]
            gap = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
            if gap <= ZONE_MAX_GAP and clear(_union_bbox([a, b])):
                parent[root(j)] = root(i)
    groups: dict[int, list[tuple[list[float], bool]]] = {}
    for i, item in enumerate(items):
        groups.setdefault(root(i), []).append(item)

    for group in groups.values():
        part_boxes = [b for b, is_part in group if is_part]
        label_boxes = [b for b, is_part in group if not is_part]
        union = _union_bbox([b for b, _ in group])
        if not part_boxes:
            if len(label_boxes) >= ZONE_MIN_LABEL_CLUSTER:
                excluded_regions.append({"bbox": union, "reason": "figure_labels"})
            continue
        loose_labels = [l for l in label_boxes if not any(line_in_region(l, p) for p in part_boxes)]
        if len(part_boxes) < 2 and not loose_labels:
            continue
        zone = padded(union)
        for f in flow:  # the padding stops at a flow line above or below
            if _x_overlaps(f, zone) and zone[1] < f[3] <= union[1]:
                zone[1] = f[3]
            if _x_overlaps(f, zone) and union[3] <= f[1] < zone[3]:
                zone[3] = f[1]
        area = (zone[2] - zone[0]) * (zone[3] - zone[1])
        if area / reference_area < MIN_CLUSTER_AREA_FRACTION or not clear(zone):
            continue
        overlapping = [t for t in tables if _overlaps_table(zone, t["bbox"])]
        if any(_overlap_ratio(t["bbox"], zone) < 0.5 for t in overlapping):
            continue
        for t in overlapping:
            excluded_regions.append({"bbox": list(t["bbox"]), "reason": "table_in_figure"})
        regions[:] = [r for r in regions if not _inside(r["bbox"], zone, REGION_PADDING)]
        regions.append({"bbox": zone, "zone": True})


def detect_figure_regions(
    page, page_number: int, pdf_path: Path,
    frame_tables: list[dict] | None = None,
    frame_drawings: list[dict] | None = None,
    repeated_drawings: list[dict] | None = None,
    content_rect: list[float] | None = None,
) -> list[dict]:
    """Candidate figure regions for one page -- the `regions` half of
    `detect_figure_regions_with_exclusions`, for the (majority of) callers
    that only need the survivors, not the exclusion record. See that
    function's docstring, and the module docstring, for the full pipeline."""
    regions, _excluded = detect_figure_regions_with_exclusions(
        page, page_number, pdf_path, frame_tables=frame_tables, frame_drawings=frame_drawings,
        repeated_drawings=repeated_drawings, content_rect=content_rect,
    )
    return regions


def _page_lines(page) -> list[dict]:
    """Every non-empty text-layer line on `page`, verbatim, as `{"text":
    ..., "bbox": [x0, y0, x1, y1]}` -- the single raw scan both
    region_text_lines() (filtered to lines inside a region) and
    find_caption_line() (filtered to lines near an arbitrary bbox) build
    on, so the two never derive slightly different line sets from the same
    page. A fresh, independent scan of `page.get_text("dict")` (not shared
    state with extract_text.py's own block/line extraction), matching this
    codebase's existing convention of small independent derivations over
    cross-script imports."""
    symbol_fonts = glyphs.page_symbol_fonts(page)  # follow-up R18
    lines = []
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            stripped = glyphs.line_text(line, symbol_fonts).strip()
            if not stripped:
                continue
            size = max((span["size"] for span in line.get("spans", []) if span["text"].strip()), default=0.0)
            lines.append({"text": stripped, "bbox": list(line["bbox"]), "size": size})
    return lines


def _is_lone_caption_number(text: str) -> bool:
    """True when `text` is only a caption number ("Fig. 11", "Figure 3:"),
    with no title after it."""
    match = CAPTION_PATTERN.match(text)
    return bool(match) and not text[match.end():].strip()


def _gap_bridged(lines: list[dict], left: dict, right: dict) -> bool:
    """True when a line of `lines` other than `left` and `right` spans the
    horizontal gap between them: the two are in one text column, with no
    column gutter between them."""
    return any(
        line is not left and line is not right
        and line["bbox"][0] <= left["bbox"][2] and line["bbox"][2] >= right["bbox"][0]
        for line in lines
    )


def _join_split_captions(lines: list[dict], image_bbox: list[float] | None = None) -> list[dict]:
    """Follow-up R17: a lone caption-number line ("Fig. 11") joined with
    the nearest text line to its right at the same y (tops within
    toc.SAME_Y_TOLERANCE) into one caption line: text "Fig. 11 <title>",
    the union bbox, and `parts`, the two source line bboxes (extract_text
    excludes those from the body). A lone number with no such line stays as
    it is.

    Re-review 2 M2: the partner must start at most CAPTION_JOIN_MAX_GAP to
    the right of the number, and be in the caption's column: it overlaps
    `image_bbox`'s x-range (the image the caption is searched for), or
    another line bridges the gap (`_gap_bridged`). The right column's
    body line on a two-column page is never joined."""
    used: set[int] = set()
    joined: dict[int, dict] = {}
    for i, line in enumerate(lines):
        if i in used or not _is_lone_caption_number(line["text"]):
            continue
        partners = [
            j for j, other in enumerate(lines)
            if j != i and j not in used
            and abs(other["bbox"][1] - line["bbox"][1]) <= toc_lib.SAME_Y_TOLERANCE
            and other["bbox"][0] >= line["bbox"][2]
            and other["bbox"][0] - line["bbox"][2] <= CAPTION_JOIN_MAX_GAP
            and not CAPTION_PATTERN.match(other["text"])
            and (
                (image_bbox is not None and _x_overlaps(other["bbox"], image_bbox))
                or _gap_bridged(lines, line, other)
            )
        ]
        if not partners:
            continue
        j = min(partners, key=lambda k: lines[k]["bbox"][0])
        other = lines[j]
        used.update((i, j))
        joined[i] = {
            "text": f"{line['text']} {other['text']}",
            "bbox": [
                min(line["bbox"][0], other["bbox"][0]), min(line["bbox"][1], other["bbox"][1]),
                max(line["bbox"][2], other["bbox"][2]), max(line["bbox"][3], other["bbox"][3]),
            ],
            "parts": [list(line["bbox"]), list(other["bbox"])],
        }
    return [joined[i] if i in joined else line for i, line in enumerate(lines) if i in joined or i not in used]


def region_text_lines(page, region_bbox, threshold: float = LINE_OVERLAP_THRESHOLD) -> list[dict]:
    """Text-layer lines on `page` whose own bbox is majority-inside
    `region_bbox` (per line_in_region) -- top-to-bottom, left-to-right
    order. Each entry is `{"text": ..., "bbox": [x0, y0, x1, y1]}`."""
    lines = [l for l in _page_lines(page) if line_in_region(l["bbox"], region_bbox, threshold)]
    lines.sort(key=lambda l: (l["bbox"][1], l["bbox"][0]))
    return lines


def _x_overlaps(bbox_a, bbox_b) -> bool:
    """True if the two bboxes' x-ranges intersect at all -- a caption line
    must sit in roughly the same horizontal position as the figure it
    describes, not just anywhere within the vertical search window. This
    repo's fixtures are all single-column, so it rarely changes the answer
    in practice, but it's a cheap, correct guard against picking up an
    unrelated line in a hypothetical multi-column layout."""
    return bbox_a[0] < bbox_b[2] and bbox_b[0] < bbox_a[2]


def find_caption_line(page, bbox: list[float], distance: float = CAPTION_SEARCH_DISTANCE) -> dict | None:
    """A figure/table caption line near `bbox` (an image element's own
    bbox -- a vector region's padded cluster bbox, or a bitmap's placement
    bbox): a text-layer line matching CAPTION_PATTERN within `distance`
    points directly below or above `bbox`, and horizontally overlapping it
    at all (per _x_overlaps). Checks below first (the more common
    convention -- a caption follows the figure it describes), nearest
    match first, then above the same way. `None` if nothing in range
    matches -- the caller leaves `caption` absent rather than guessing, so
    a false match never overwrites a genuinely uncaptioned figure with
    unrelated nearby text.

    A caption line may start up to CAPTION_EDGE_SLACK inside `bbox`'s edge,
    as long as it is not majority-inside `bbox` (then it is figure text).
    A vector region's bbox is padded by REGION_PADDING, so a caption printed
    closer than that to the drawing reaches into the padding."""
    # Follow-up R17, re-review 2 M2: split captions are joined for this
    # image (its x-range is the caption's column).
    lines = _join_split_captions(_page_lines(page), bbox)
    # Follow-up R17: the nearest figure caption wins over a "Table n"
    # caption; a table caption is used only when no figure caption is near.
    caption = _nearest_caption_line(
        lines, bbox, distance, is_figure_caption, edge_slack=CAPTION_EDGE_SLACK
    ) or _nearest_caption_line(lines, bbox, distance, CAPTION_PATTERN.match, edge_slack=CAPTION_EDGE_SLACK)
    # Follow-up R22: a caption that wraps keeps its next line(s).
    if caption:
        return _extend_caption(caption, lines, bbox)
    return _unnumbered_caption(page, lines, bbox)


# An unnumbered caption ("Overview of the assembly") starts at most
# this far below the image and has at most this many words.
UNNUMBERED_CAPTION_MAX_GAP = 18.0  # pt
UNNUMBERED_CAPTION_MAX_WORDS = 12


def _unnumbered_caption(page, lines: list[dict], bbox: list[float]) -> dict | None:
    """find_caption_line's fallback: the first line directly below `bbox`
    (within UNNUMBERED_CAPTION_MAX_GAP, overlapping it horizontally) when
    it reads as a one-line title: a flow line (not a label or a short
    line such as "Selected"), not a marker or numbered heading,
    at most UNNUMBERED_CAPTION_MAX_WORDS words, no closing ".", ":" or ";",
    and no line right under it (a paragraph's first line has one). Known
    limit: a one-line body sentence without a full stop printed that close
    under a figure is taken as its caption."""
    x0, _y0, x1, y1 = bbox
    below = sorted(
        (
            l for l in lines
            if y1 - CAPTION_EDGE_SLACK <= l["bbox"][1] <= y1 + UNNUMBERED_CAPTION_MAX_GAP
            and _x_overlaps(bbox, l["bbox"]) and not line_in_region(l["bbox"], bbox)
        ),
        key=lambda l: l["bbox"][1],
    )
    if not below:
        return None
    line, text = below[0], below[0]["text"]
    if (
        line_kind(line, _document_body_size(page)) != "flow"
        or MARKER_PATTERN.match(text) or SECTION_NUMBER_PATTERN.match(text)
        or len(text.split()) > UNNUMBERED_CAPTION_MAX_WORDS or text.endswith((".", ":", ";"))
    ):
        return None
    height = line["bbox"][3] - line["bbox"][1]
    if any(
        other is not line and _x_overlaps(line["bbox"], other["bbox"])
        and line["bbox"][3] - 1.0 <= other["bbox"][1] < line["bbox"][3] + 0.5 * height
        for other in lines
    ):
        return None
    return line


# Follow-up R22: at most this many continuation lines join a caption.
CAPTION_MAX_CONTINUATION_LINES = 2


# Follow-up R22: a centred continuation line's center is within this
# fraction of the caption's width of the caption's center.
CAPTION_CENTER_FRACTION = 0.25


def _continues_caption_layout(caption: dict, line: dict) -> bool:
    """Follow-up R22: True when `line` is laid out as a caption's wrapped
    line -- centred under the caption, or starting at the caption title's
    x (a hanging indent after "Fig. 11"; the title's x is known when the
    caption was joined from a number line and a title line, R17). A line
    flush with the caption's left edge is body text, not a continuation."""
    x0, _y0, x1, _y1 = caption["bbox"]
    width = x1 - x0
    caption_center = (x0 + x1) / 2
    line_center = (line["bbox"][0] + line["bbox"][2]) / 2
    if abs(line["bbox"][0] - x0) > CAPTION_CONTINUATION_X_SLACK and abs(line_center - caption_center) <= CAPTION_CENTER_FRACTION * width:
        return True
    parts = caption.get("parts", [])
    return len(parts) >= 2 and abs(line["bbox"][0] - parts[1][0]) <= CAPTION_CONTINUATION_X_SLACK


def _extend_caption(caption: dict, lines: list[dict], image_bbox: list[float]) -> dict:
    """Follow-up R22: `caption` with its wrapped continuation lines joined.

    A continuation line starts at most CAPTION_CONTINUATION_GAP_FACTOR
    caption-line heights below the
    caption's last line (line boxes may overlap by the same slack), lies inside the caption's x-span
    (CAPTION_CONTINUATION_X_SLACK slack), is laid out as a wrapped caption
    line (`_continues_caption_layout`), does not end with a colon (a
    lead-in such as "Acceptance criteria:"), is not itself a caption, and
    does not lie in the image's y-range. It is taken only while the caption text does not
    end with a full stop. The result keeps `parts` (every source line
    bbox), which extract_text excludes from the body. Returns `caption`
    unchanged when no line qualifies."""
    current = caption
    for _ in range(CAPTION_MAX_CONTINUATION_LINES):
        if current["text"].rstrip().endswith("."):
            break
        x0, _y0, x1, y1 = current["bbox"]
        last_part = current.get("parts", [current["bbox"]])[-1]
        max_gap = CAPTION_CONTINUATION_GAP_FACTOR * (last_part[3] - last_part[1])
        candidates = [
            line for line in lines
            if line is not caption
            and -CAPTION_CONTINUATION_X_SLACK <= line["bbox"][1] - y1 <= max_gap
            and line["bbox"][0] >= x0 - CAPTION_CONTINUATION_X_SLACK
            and line["bbox"][2] <= x1 + CAPTION_CONTINUATION_X_SLACK
            and not CAPTION_PATTERN.match(line["text"])
            and not line["text"].rstrip().endswith(":")
            and (line["bbox"][1] >= image_bbox[3] or line["bbox"][3] <= image_bbox[1])
            and _continues_caption_layout(caption, line)
        ]
        if not candidates:
            break
        nxt = min(candidates, key=lambda line: line["bbox"][1])
        current = {
            "text": f"{current['text'].rstrip()} {nxt['text']}",
            "bbox": [min(x0, nxt["bbox"][0]), current["bbox"][1], max(x1, nxt["bbox"][2]), nxt["bbox"][3]],
            "parts": [*current.get("parts", [current["bbox"]]), list(nxt["bbox"])],
        }
    return current


def _nearest_caption_line(
    lines: list[dict], bbox: list[float], distance: float, is_caption, edge_slack: float = 0.0
) -> dict | None:
    """find_caption_line's search over an already-scanned line list: the
    nearest line below `bbox` (then above it) within `distance` points that
    overlaps it horizontally and for which `is_caption(text)` is true. With
    `edge_slack`, a line may start that far inside the edge, but never
    majority-inside `bbox`."""
    x0, y0, x1, y1 = bbox

    def outside(line) -> bool:
        return not edge_slack or not line_in_region(line["bbox"], bbox)

    below = sorted(
        (
            l for l in lines
            if y1 - edge_slack <= l["bbox"][1] <= y1 + distance and _x_overlaps(bbox, l["bbox"]) and outside(l)
        ),
        key=lambda l: l["bbox"][1],
    )
    above = sorted(
        (
            l for l in lines
            if y0 - distance <= l["bbox"][3] <= y0 + edge_slack and _x_overlaps(bbox, l["bbox"]) and outside(l)
        ),
        key=lambda l: -l["bbox"][3],
    )
    for line in below + above:
        if is_caption(line["text"]):
            return line
    return None


# Follow-up R31: a screenshot printed as a mosaic of bitmap crops (with
# vector badges on top) on one tinted panel is one figure: the panel. A
# panel is a filled, unstroked, non-white rect, the smallest one around a
# bitmap; it needs this many bitmaps, so a callout box's one icon stays a
# bitmap and its text stays body text.
PANEL_MIN_BITMAPS = 2
PANEL_MAX_PAGE_FRACTION = 0.3
PANEL_TOLERANCE = 1.0
# A bitmap thinner than this is a rule or a piece of a cell border, not a
# picture on a panel: a shaded table row holding such pieces is no panel.
PANEL_BITMAP_MIN_SIDE = 8.0  # pt


def bitmap_panels(page, furniture_xrefs: set[int] | None = None) -> list[list[float]]:
    """Follow-up R31: the bbox of every panel holding PANEL_MIN_BITMAPS
    bitmaps or more (each at least PANEL_BITMAP_MIN_SIDE on both sides),
    top-to-bottom."""
    page_area = page.rect.width * page.rect.height
    fills = [
        [d["rect"].x0, d["rect"].y0, d["rect"].x1, d["rect"].y1]
        for d in page.get_drawings()
        if d.get("fill") and d.get("color") is None and not is_invisible_drawing(d)
        and d["rect"].width * d["rect"].height <= PANEL_MAX_PAGE_FRACTION * page_area
    ]
    counts: dict[tuple, int] = {}
    for bbox in bitmap_bboxes(page, furniture_xrefs):
        if min(bbox[2] - bbox[0], bbox[3] - bbox[1]) < PANEL_BITMAP_MIN_SIDE:
            continue
        holders = [r for r in fills if _inside(bbox, r, PANEL_TOLERANCE)]
        if holders:
            panel = tuple(min(holders, key=lambda r: (r[2] - r[0]) * (r[3] - r[1])))
            counts[panel] = counts.get(panel, 0) + 1
    return sorted((list(p) for p, n in counts.items() if n >= PANEL_MIN_BITMAPS), key=lambda b: b[1])


# Page furniture graphics (a logo, a colour box) in the header/footer band,
# shown once in the output: band drawings and furniture bitmaps grouped by
# proximity. A drawing thinner than FURNITURE_RULE_MAX_SIDE is a rule line,
# and a group with a side under FURNITURE_GRAPHIC_MIN_SIDE is a speck.
FURNITURE_GRAPHIC_GAP = 8.0
FURNITURE_RULE_MAX_SIDE = 1.5
FURNITURE_GRAPHIC_MIN_SIDE = 4.0


def furniture_graphics(
    page, furniture_xrefs: set[int] | None = None, content_rect: list[float] | None = None
) -> list[list[float]]:
    """The bbox of every furniture graphic in `page`'s header/footer band
    (lib/furniture.py's band, with `content_rect`), clipped to the page,
    top-to-bottom."""
    height = page.rect.height
    boxes = []
    for d in page.get_drawings():
        r = d["rect"] & page.rect
        if r.is_empty or min(r.width, r.height) < FURNITURE_RULE_MAX_SIDE or is_invisible_drawing(d):
            continue
        if furniture_lib.in_furniture_band([r.x0, r.y0, r.x1, r.y1], height, content_rect):
            boxes.append([r.x0, r.y0, r.x1, r.y1])
    for img in page.get_images(full=True):
        if img[0] in (furniture_xrefs or set()):
            for r in page.get_image_rects(img[0]):
                r = r & page.rect
                if not r.is_empty and furniture_lib.in_furniture_band([r.x0, r.y0, r.x1, r.y1], height, content_rect):
                    boxes.append([r.x0, r.y0, r.x1, r.y1])
    graphics = [_union_bbox(group) for group in group_boxes(boxes, FURNITURE_GRAPHIC_GAP)]
    graphics = [g for g in graphics if min(g[2] - g[0], g[3] - g[1]) >= FURNITURE_GRAPHIC_MIN_SIDE]
    return sorted(graphics, key=lambda g: (g[1], g[0]))


# A bitmap this thin or thinner is a drawn rule or a piece of a cell border
# (a shaded table row), not a picture: it becomes no image element.
BITMAP_RULE_MAX_SIDE = 5.0  # pt


def is_rule_bitmap(bbox: list[float]) -> bool:
    return min(bbox[2] - bbox[0], bbox[3] - bbox[1]) <= BITMAP_RULE_MAX_SIDE


def bitmap_bboxes(
    page, furniture_xrefs: set[int] | None = None, content_rect: list[float] | None = None
) -> list[list[float]]:
    """Placement bbox for every bitmap XObject on `page`, skipping any xref
    in `furniture_xrefs` (a repeated logo, etc.), plus `unlisted_bitmaps`
    (with `content_rect` for its band test) -- the same universe
    extract_images.py's own extract_bitmaps() turns into `image` elements,
    factored out here (bbox only, no image bytes) so extract_text.py can
    compute the same set independently to find + exclude each bitmap's
    caption line, without waiting on extract_images.py's shard. A rule
    bitmap (`is_rule_bitmap`) is left out."""
    furniture_xrefs = furniture_xrefs or set()
    bboxes = []
    for img in page.get_images(full=True):
        xref = img[0]
        if xref in furniture_xrefs:
            continue
        try:
            bboxes.append(list(page.get_image_bbox(img)))
        except Exception:
            continue
    bboxes += [b["bbox"] for b in unlisted_bitmaps(page, furniture_xrefs, content_rect)]
    return [bbox for bbox in bboxes if not is_rule_bitmap(bbox)]


def unlisted_bitmaps(
    page, furniture_xrefs: set[int] | None = None, content_rect: list[float] | None = None
) -> list[dict]:
    """Bitmaps drawn on `page` that no placement of its image list covers
    (an inline image, or one inside a form XObject that the list misses):
    `{"bbox", "xref"}` per placement, `xref` 0 for an inline image. A
    furniture xref, or a bitmap in the furniture band (an inline header
    logo has no xref to match), is left out."""
    furniture_xrefs = furniture_xrefs or set()
    placed = []
    for img in page.get_images(full=True):
        try:
            placed += [list(r) for r in page.get_image_rects(img[0])]
        except Exception:
            continue
    found = []
    for info in page.get_image_info(xrefs=True):
        bbox = list(info["bbox"])
        if info.get("xref") in furniture_xrefs or any(furniture_lib.bbox_matches(bbox, p) for p in placed):
            continue
        if furniture_lib.in_furniture_band(bbox, page.rect.height, content_rect):
            continue
        found.append({"bbox": bbox, "xref": info.get("xref", 0)})
    return found


def figure_text_for_region(
    page, region_bbox, furniture_masked: set[str] | None = None, band_rect: list[float] | None = None
) -> str | None:
    """The image element's `figure_text` for one region: its text-layer
    lines, top-to-bottom, newline-joined -- the same verbatim/newline-joined
    convention triage.py's furniture_text uses. `None` if the region has no
    text layer at all (per Task A5's brief: a region with no text layer
    leaves figure_text absent/null, so Task A6 knows to fill it via vision
    instead). A furniture line (its key in `furniture_masked`, inside the
    furniture band of `band_rect`), such as a running header a region
    reaches into, is left out."""
    lines = [
        line for line in region_text_lines(page, region_bbox)
        if not (
            furniture_masked
            and furniture_lib.furniture_key(line["text"]) in furniture_masked
            and furniture_lib.in_furniture_band(line["bbox"], page.rect.height, band_rect)
        )
    ]
    if not lines:
        return None
    return "\n".join(line["text"] for line in lines)
