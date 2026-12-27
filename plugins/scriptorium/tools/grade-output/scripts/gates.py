#!/usr/bin/env python3
"""Deterministic structural gates — the hard backpressure layer. See README.md.

These checks never require judgment; anything that needs looking at pixels
belongs in rubric.md instead, applied by the calling agent.
"""

import argparse
import json
import math
import re
import sys
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
import elements as elements_lib  # noqa: E402
import figures as figures_lib  # noqa: E402
import furniture as furniture_lib  # noqa: E402
import paths  # noqa: E402
import toc as toc_lib  # noqa: E402

OCR_CONFIDENCE_FLOOR = 0.5
MIN_OUTPUT_BYTES = 20

# Task A5b: an excluded figure region (lib/figures.py's
# detect_figure_regions_with_exclusions, written into a PDF page's image
# shard as excluded_regions -- see lib/elements.py's merge_shards) is
# flagged here if it's more than this fraction of its page's area AND its
# reason isn't one of the expected/benign ones (a repeated page frame, the
# page's repeated drawings summary, or a stray sliver too small to matter).
# "frame_drawing"/"repeated_drawing"/"tiny"/"text_box" are excluded on
# purpose (a "repeated_drawing" summary's union bbox is often page-sized,
# because it spans the frame parts; a "text_box" keeps its text as body
# text, so nothing is lost); "furniture_band"/"table_overlap" are exactly the two
# rules the brief calls out as capable of excluding a genuinely large real
# figure, so those are the ones worth a human's attention.
LARGE_REGION_EXCLUDED_AREA_FRACTION = 0.2
# Follow-up R11: "grid_table" is a chart's grid read as a table; its cluster
# is the image, so nothing is lost; so is a "table_in_figure".
LARGE_REGION_EXCLUDED_BENIGN_REASONS = {"frame_drawing", "repeated_drawing", "tiny", "text_box", "grid_table", "table_in_figure", "invisible_drawing", "bitmap_panel", "figure_labels"}

# Task A9: a `table` element whose bbox is within
# furniture_lib.FRAME_MATCH_TOLERANCE of a triage `frame_tables` entry is the
# page frame, not a real table. The furniture band is
# furniture_lib.in_furniture_band: triage.json records no band field, so
# every stage applies the same fixed rule from lib/furniture.py.

# Task A9: a TOC entry's heading may land one page away from the printed
# page number (a heading at the very top of a page, a page-number offset).
TOC_PAGE_TOLERANCE = 1


# text_layer_coverage: a text-tier page fails when its text layer holds at
# least this many words (letters only, 4+ long) that the output lacks, and
# they are at least this share of the page's words.
# shortcut: thresholds picked by hand on the shipped fixtures; recalibrate on the eval corpus (evals/).
COVERAGE_MIN_MISSING = 3
COVERAGE_MAX_MISSING_FRACTION = 0.05
_COVERAGE_WORD = re.compile(r"[^\W\d_]{4,}")


def check_no_empty_pages(doc_data: dict) -> dict:
    # Follow-up R21: a page whose content was joined into another page's
    # element (a table cut by the page break) is listed in that element's
    # "pages", and is not empty. A "skipped" page (toc, blank) is empty on purpose.
    joined = {
        n
        for p in doc_data["pages"].values()
        for el in p["elements"]
        for n in el.get("pages", [])
    }
    empty = [
        p["page_number"]
        for p in doc_data["pages"].values()
        # Hidden text (lib/hidden_text.py) is not the page's own extraction.
        if not [el for el in p["elements"] if not el.get("hidden")]
        and not p.get("skipped") and p["page_number"] not in joined
    ]
    return {
        "name": "no_empty_pages",
        "passed": not empty,
        "detail": f"empty pages: {empty}" if empty else "every page has at least one element",
    }


def check_image_refs_resolve(doc_data: dict, output_dir: Path) -> dict:
    missing = []
    for page in doc_data["pages"].values():
        for el in page["elements"]:
            if el["type"] == "image":
                if not (output_dir / el["asset"]).exists():
                    missing.append(el["asset"])
    return {
        "name": "image_refs_resolve",
        "passed": not missing,
        "detail": f"missing assets: {missing}" if missing else "all image assets resolve",
    }


def check_ocr_confidence_floor(doc_data: dict) -> dict:
    low = [
        p["page_number"]
        for p in doc_data["pages"].values()
        if p["tier"] == "ocr" and p.get("ocr_confidence", 0) < OCR_CONFIDENCE_FLOOR
    ]
    return {
        "name": "ocr_confidence_floor",
        "passed": not low,
        "pages": low,
        "detail": f"pages below {OCR_CONFIDENCE_FLOOR} confidence: {low}" if low else "all OCR pages meet the confidence floor",
    }


def check_large_region_excluded(doc_data: dict, page_areas: dict[int, float]) -> list[dict]:
    """Task A5b: a WARNING (never a hard gate failure -- see main()) for
    every page whose image shard recorded an `excluded_regions` entry that
    is both large (more than LARGE_REGION_EXCLUDED_AREA_FRACTION of its
    page) and not one of the benign, expected reasons
    (LARGE_REGION_EXCLUDED_BENIGN_REASONS). `page_areas` maps page_number to
    that page's area in points^2 -- absent/0 for a page this gate can't
    evaluate (no PDF geometry available, e.g. a non-pdf input format), which
    is silently skipped rather than raising, since this check is PDF-vector-
    region-specific and every other input format never writes
    `excluded_regions` at all.

    Deliberately a warning, not a hard failure: the brief's point is
    visibility (the grader/human reviewer must be able to see that a large
    region was dropped and judge whether that was correct), not an
    automatic block -- a large excluded region is very often a correct
    exclusion (a genuinely oversized table, say), and gating hard on it
    would make every one of those a forced escalation for no reason."""
    warnings = []
    for page in doc_data["pages"].values():
        page_number = page.get("page_number")
        page_area = page_areas.get(page_number, 0)
        if not page_area:
            continue
        for region in page.get("excluded_regions", []):
            if region.get("reason") in LARGE_REGION_EXCLUDED_BENIGN_REASONS:
                continue
            bbox = region["bbox"]
            area = max(0.0, bbox[2] - bbox[0]) * max(0.0, bbox[3] - bbox[1])
            fraction = area / page_area
            if fraction > LARGE_REGION_EXCLUDED_AREA_FRACTION:
                warnings.append({
                    "name": "large_region_excluded",
                    "page": page_number,
                    "bbox": bbox,
                    "reason": region.get("reason"),
                    "area_fraction": round(fraction, 3),
                    "detail": (
                        f"page {page_number}: a region covering {fraction:.0%} of the page "
                        f"was excluded (reason: {region.get('reason')}) -- verify this wasn't a real figure"
                    ),
                })
    return warnings


def check_figure_without_image(doc_data: dict) -> list[dict]:
    """A WARNING (never a hard gate failure, like
    check_large_region_excluded) for every `figure_labels` entry in a
    page's `excluded_regions` that no `image` element overlaps: a cluster
    of small-font label lines with no drawing or bitmap the detector found,
    so the figure may be missing from the output."""
    warnings = []
    for page in doc_data["pages"].values():
        images = [el["bbox"] for el in page.get("elements", []) if el.get("type") == "image" and el.get("bbox")]
        for region in page.get("excluded_regions", []):
            if region.get("reason") != "figure_labels":
                continue
            if any(furniture_lib.overlap_ratio(region["bbox"], b) > 0 for b in images):
                continue
            warnings.append({
                "name": "figure_without_image",
                "page": page.get("page_number"),
                "bbox": region["bbox"],
                "detail": (
                    f"page {page.get('page_number')}: a cluster of figure labels has no image -- "
                    "check the page render for a figure the extraction missed"
                ),
            })
    return warnings


def _normalized(text: str) -> str:
    return " ".join((text or "").split())


def check_hidden_text(doc_data: dict) -> list[dict]:
    """A WARNING for every page merge.py added hidden text to
    (lib/hidden_text.py): the PDF carries more than the page shows, so a
    person learns of it. Never a failure: the text is in the output."""
    warnings = []
    for n, page in sorted(doc_data["pages"].items()):
        rows = [el for el in page.get("elements", []) if el.get("hidden")][1:]
        if rows:
            warnings.append({
                "name": "hidden_text",
                "page": n,
                "rows": len(rows),
                "detail": (
                    f"page {n}: {len(rows)} rows of text are in the PDF's text layer but not drawn "
                    f"(clipped out of view); kept in the output as a marked blockquote"
                ),
            })
    return warnings


def check_orphan_figure_caption(doc_data: dict) -> list[dict]:
    """Follow-up R1: a WARNING (never a hard gate failure, like
    check_large_region_excluded) for every `paragraph` whose text is a
    figure caption (`figures.is_figure_caption`: CAPTION_PATTERN in its
    "Figure n" / "Fig. n" form) when no `image` element on the same page
    or on the next page has that text as its `caption`.

    extract-images claims a caption line for the image it belongs to, and
    extract-text then leaves the line out of the body. A caption that is
    still a paragraph with no image claiming it means that its figure was
    probably lost: removed as furniture, kept as a text box, or never
    detected. The next page counts because a caption can sit at the top
    of the page after its figure, and an OCR or vision page can keep the
    caption as a paragraph next to its image.

    A warning, not a gate: the line can also be a list-of-figures entry or
    a body sentence that starts with "Figure 3 shows". The grader looks at
    the page and decides."""
    pages = doc_data.get("pages", {})
    claimed: dict[int, set[str]] = {}
    for page in pages.values():
        claimed[page.get("page_number")] = {
            _normalized(el["caption"])
            for el in page.get("elements", [])
            if el.get("type") == "image" and el.get("caption")
        }
    warnings = []
    for page in sorted(pages.values(), key=lambda p: p.get("page_number") or 0):
        page_number = page.get("page_number")
        for el in page.get("elements", []):
            if el.get("type") != "paragraph":
                continue
            caption = (el.get("text") or "").strip()
            if not figures_lib.is_figure_caption(caption):
                continue
            key = _normalized(caption)
            if key in claimed.get(page_number, set()) or key in claimed.get((page_number or 0) + 1, set()):
                continue
            warnings.append({
                "name": "orphan_figure_caption",
                "page": page_number,
                "caption": caption,
                "detail": (
                    f"page {page_number}: the figure caption {caption!r} is a paragraph, and no image "
                    f"on this page or the next has it as its caption -- verify the figure was not lost"
                ),
            })
    return warnings


def check_table_as_figure(doc_data: dict) -> list[dict]:
    """Re-review 2 I1: a WARNING (never a hard gate failure, like
    check_large_region_excluded) when a table may have become an image:

    - a `grid_table` excluded region whose `filled_cells` is above 0. Its
      table had text, so its cell structure is now only `figure_text`;
    - an `image` element whose `caption` is a "Table n" caption
      (`figures.CAPTION_PATTERN` in its "Table" form).

    `lib/figures.py`'s `is_grid_table` asks for a data series or almost no
    text, so either case can still be a correct chart. The grader looks at
    the page and decides."""
    warnings = []
    for page in sorted(doc_data.get("pages", {}).values(), key=lambda p: p.get("page_number") or 0):
        page_number = page.get("page_number")
        for region in page.get("excluded_regions", []):
            if region.get("reason") == "grid_table" and region.get("filled_cells", 0) > 0:
                warnings.append({
                    "name": "table_as_figure",
                    "page": page_number,
                    "bbox": region["bbox"],
                    "filled_cells": region["filled_cells"],
                    "detail": (
                        f"page {page_number}: a table with {region['filled_cells']} filled cells was read as "
                        f"a chart's grid and became part of an image -- verify it is not a real table"
                    ),
                })
        for el in page.get("elements", []):
            if el.get("type") != "image":
                continue
            caption = (el.get("caption") or "").strip()
            match = figures_lib.CAPTION_PATTERN.match(caption)
            if match and match.group(1).lower() == "table":
                warnings.append({
                    "name": "table_as_figure",
                    "page": page_number,
                    "caption": caption,
                    "detail": (
                        f"page {page_number}: an image has the table caption {caption!r} -- "
                        f"verify the table was not turned into an image"
                    ),
                })
    return warnings


def _output_line_candidates(line: str) -> list[str]:
    """The text pieces of one assembled-output line: the line with HTML tags
    removed, and each Markdown table cell, each with leading Markdown
    markers (#, -, *, >) stripped."""
    plain = re.sub(r"<[^>]+>", " ", line)
    pieces = [plain] + (plain.split("|") if "|" in plain else [])
    result = []
    for piece in pieces:
        cleaned = re.sub(r"^[\s#>*-]+", "", piece).strip()
        if cleaned:
            result.append(cleaned)
    return result


# Follow-up R14: a furniture pattern is flagged in the assembled output only
# when it is a whole line at least max(OUTPUT_REPEAT_MIN_COUNT,
# OUTPUT_REPEAT_MIN_FRACTION of the body pages) times.
OUTPUT_REPEAT_MIN_COUNT = 3
OUTPUT_REPEAT_MIN_FRACTION = 0.10


def output_repeat_threshold(doc_data: dict) -> int:
    """See OUTPUT_REPEAT_MIN_COUNT. Body pages are the pages not skipped as
    a printed TOC."""
    body = sum(1 for p in doc_data.get("pages", {}).values() if p.get("skipped") != "toc")
    return max(OUTPUT_REPEAT_MIN_COUNT, math.ceil(OUTPUT_REPEAT_MIN_FRACTION * body))


def _reaches_band(bbox, page_height: float | None, rect: list[float] | None) -> bool:
    """True when `bbox` reaches into a furniture band of its page (any part
    above the top limit or below the bottom one)."""
    if not bbox or len(bbox) != 4 or not page_height:
        return False
    top, bottom = furniture_lib.band_limits(page_height, rect)
    return bbox[1] < top or bbox[3] > bottom


def check_furniture_absent(
    doc_data: dict, furniture: dict, output_dir: Path, page_heights: dict[int, float] | None = None,
    page_widths: dict[int, float] | None = None,
) -> dict:
    """Task A9: no page furniture (pdf-triage's `triage.json["furniture"]`)
    survived into the merged elements or the assembled output.

    - Text: no heading/paragraph/list_item text, table cell, image
      `figure_text` or `caption` has a line whose furniture key equals
      a `line_patterns` entry. A `figure_text` line has no position of its
      own, so on an image that reaches into the band it is also checked
      against the letter-bearing patterns.
    - Tables: no `table` element's bbox matches a `frame_tables` entry.
    - Assembled output: no whole line of the .md/.html files under the
      doc's output dir (md, md-tree, okf, html) matches a `line_patterns`
      entry at least output_repeat_threshold() times in one output
      (follow-up R14: furniture is repetition, a single matching line is
      body text). These offenders have `page: None` -- an output file names
      no page.
    - Furniture images: NOT checked. No extractor records the source image
      xref on an image element, so gates.py cannot tell which asset came
      from a furniture xref. extract-images skips those xrefs itself.

    Which patterns may match an element is `furniture.patterns_for_element`
    (follow-up R14): an element with a bbox matches any pattern only when
    the bbox lies in a furniture band of its page (`page_heights`, from the
    PDF); an element without a bbox (or with no page height) matches only
    the letter-bearing patterns, anywhere. A digit-only pattern (e.g. "#",
    a footer that is only the page number) is never checked in the
    assembled output, where a bare number tells nothing.

    Passes trivially when the document has no furniture (no line patterns
    and no frame tables -- e.g. every non-PDF format, or no triage.json)."""
    all_patterns = {p["masked"] for p in furniture.get("line_patterns", [])}
    masked_patterns = {m for m in all_patterns if not furniture_lib.is_digit_only_pattern(m)}
    page_heights = page_heights or {}
    page_widths = page_widths or {}
    frame_bboxes = [f["bbox"] for f in furniture.get("frame_tables", [])]
    offenders = []

    def add(page, where, text):
        offenders.append({"page": page, "where": where, "text": text})

    if all_patterns or frame_bboxes:
        for page in doc_data["pages"].values():
            page_number = page.get("page_number")
            for el in page.get("elements", []):
                el_type = el.get("type")
                rect = furniture_lib.page_band_rect(
                    furniture, page_widths.get(page_number), page_heights.get(page_number)
                )
                patterns = furniture_lib.patterns_for_element(
                    all_patterns, el.get("bbox"), page_heights.get(page_number), rect
                )
                if el_type in ("heading", "paragraph", "list_item"):
                    for hit in furniture_lib.furniture_line_hits(el.get("text") or "", patterns):
                        add(page_number, el_type, hit)
                elif el_type == "table":
                    for row in el.get("rows", []):
                        for cell in row:
                            for hit in furniture_lib.furniture_line_hits(str(cell or ""), patterns):
                                add(page_number, "table cell", hit)
                    if any(furniture_lib.bbox_matches(el.get("bbox"), fb) for fb in frame_bboxes):
                        add(page_number, "frame table", f"table bbox {el.get('bbox')}")
                elif el_type == "image":
                    for field in ("figure_text", "caption"):
                        # figure_text lines carry no position of their own: on
                        # an image that reaches into the band, each is checked
                        # against the letter-bearing patterns too.
                        reaches = _reaches_band(el.get("bbox"), page_heights.get(page_number), rect)
                        field_patterns = patterns | masked_patterns if field == "figure_text" and reaches else patterns
                        for hit in furniture_lib.furniture_line_hits(el.get(field) or "", field_patterns):
                            add(page_number, f"image {field}", hit)

    if masked_patterns and output_dir.exists():
        # Follow-up R14: furniture is repetition. A pattern is flagged in the
        # assembled output only when it is a whole line at least
        # output_repeat_threshold() times in one output (a single-file md or
        # html, or one split bundle).
        threshold = output_repeat_threshold(doc_data)
        hits: dict[tuple[str, str], list[tuple[str, str]]] = {}
        for out_file in sorted(list(output_dir.rglob("*.md")) + list(output_dir.rglob("*.html"))):
            rel = out_file.relative_to(output_dir).as_posix()
            group = rel if out_file.parent == output_dir and out_file.stem == output_dir.name else "split"
            for line_number, line in enumerate(out_file.read_text(encoding="utf-8").splitlines(), start=1):
                candidates = _output_line_candidates(line)
                if not candidates:
                    continue
                key = furniture_lib.furniture_key(candidates[0])
                if key in masked_patterns:
                    hits.setdefault((group, key), []).append((f"{rel} line {line_number}", candidates[0]))
        for found in hits.values():
            if len(found) >= threshold:
                for where, text in found:
                    add(None, where, text)

    pages = sorted({o["page"] for o in offenders if o["page"] is not None})
    if not all_patterns and not frame_bboxes:
        detail = "no furniture detected for this document"
    elif offenders:
        detail = "furniture left in the output: " + "; ".join(
            f"{'page ' + str(o['page']) if o['page'] is not None else 'output'} ({o['where']}): {o['text']!r}"
            for o in offenders
        )
    else:
        detail = "no furniture line or frame table in the elements or the assembled output"
    return {"name": "furniture_absent", "passed": not offenders, "detail": detail, "pages": pages, "offenders": offenders}


def _below_toc(heading: dict, matched_numbers: set[str]) -> bool:
    """True for a heading the TOC does not list but extract-text may make:
    a numbered heading under a matched TOC entry (an ancestor number is
    one) at its dot-depth level, or a sub-heading (`sub_heading`, which
    only extract-text sets) with a level. Its level comes from the heading
    above it, which may be on a page or at a depth the gate cannot see."""
    if heading["sub_heading"]:
        return bool(heading["level"])
    number = toc_lib.section_number(heading["text"])
    if number is None:
        return False
    parts = number.rstrip(".").split(".")
    return heading["level"] == min(len(parts), 6) and any(
        ".".join(parts[:k]) in matched_numbers for k in range(1, len(parts))
    )


def check_toc_headings_match(doc_data: dict, toc_entries: list[dict], unparsed: list[str] | None = None) -> dict:
    """Task A9: the TOC (`toc.json["entries"]`) and the body headings agree.

    Every TOC entry must appear as a `heading` element whose normalized
    text (lib/toc.py's `normalize_toc_text`, the same match extract-text
    uses) equals the entry's "<number> <title>" text, on a page within
    TOC_PAGE_TOLERANCE of the entry's `page`, at the entry's `level`
    (toc.json's dot-depth level, which is what extract-text assigns). A
    heading that starts with a section number must also have that number's
    dot depth as its level (`number_level_mismatch`). One
    heading satisfies one entry only. Every heading that no entry uses is
    reported as `extra`, except the ones extract-text makes below the TOC
    (`_below_toc`): a numbered heading deeper than the TOC lists, under a
    matched entry, and a sub-heading (`sub_heading`).

    Fix wave I2: `unparsed` is toc.json's `unparsed` list -- dot-leader
    lines on a printed TOC page that gave no entry. Each one may be a lost
    entry whose heading then became a paragraph, which the comparison above
    cannot see. The check lists those lines. It fails on them when there
    is another problem or no entry at all; when every entry matched and
    nothing else is wrong, they are only a `toc_unparsed_lines` warning
    (`toc_unparsed_warnings`), so a few stray lines do not block the retry
    loop.

    Passes trivially when toc.json has no entries and no unparsed lines (no
    TOC, or not a PDF): heading levels then come from extract-text's
    size-rank fallback, and there is nothing to compare against."""
    unparsed = list(unparsed or [])
    empty = {"missing": [], "page_mismatch": [], "level_mismatch": [], "number_level_mismatch": [], "extra": [], "unparsed": unparsed}
    if not toc_entries and not unparsed:
        return {"name": "toc_headings_match", "passed": True, "detail": "no TOC entries -- nothing to check", "pages": [], **empty}

    headings = []
    for page in doc_data["pages"].values():
        for el in page.get("elements", []):
            if el.get("type") == "heading":
                text = el.get("text") or ""
                headings.append({
                    "page": page.get("page_number"), "level": el.get("level"), "text": text,
                    "norm": toc_lib.normalize_toc_text(text), "used": False, "sub_heading": bool(el.get("sub_heading")),
                })
    headings.sort(key=lambda h: h["page"] or 0)

    missing, page_mismatch, level_mismatch = [], [], []
    matched_numbers = set()
    for entry in toc_entries:
        expected = toc_lib.normalize_toc_text(toc_lib.toc_entry_heading_text(entry))
        candidates = [h for h in headings if not h["used"] and h["norm"] == expected]
        if not candidates:
            missing.append({k: entry.get(k) for k in ("number", "title", "page", "level")})
            continue
        closest = min(candidates, key=lambda h: abs(h["page"] - entry["page"]))
        closest["used"] = True
        if entry.get("number"):
            matched_numbers.add(entry["number"].rstrip("."))
        if abs(closest["page"] - entry["page"]) > TOC_PAGE_TOLERANCE:
            page_mismatch.append({"text": closest["text"], "toc_page": entry["page"], "heading_page": closest["page"]})
        elif closest["level"] != entry["level"]:
            level_mismatch.append({"text": closest["text"], "page": closest["page"], "toc_level": entry["level"], "heading_level": closest["level"]})

    extra = [
        {"text": h["text"], "page": h["page"], "level": h["level"]}
        for h in headings
        if not h["used"] and not _below_toc(h, matched_numbers)
    ]
    # A section number's dot depth is its level; an outline or TOC level
    # that differs from it is the error (both sides would otherwise agree).
    # Past depth 6 a heading may be capped at level 6, so it is not checked.
    number_level_mismatch = []
    for h in headings:
        number = toc_lib.section_number(h["text"])
        depth = toc_lib._level_from_number(number) if number else None
        if depth is not None and depth <= 6 and h["level"] != depth:
            number_level_mismatch.append({
                "text": h["text"], "page": h["page"], "number_level": depth, "heading_level": h["level"],
            })

    pages = {m["page"] for m in missing} | {m["page"] for m in level_mismatch} | {m["page"] for m in extra}
    pages |= {m["page"] for m in number_level_mismatch}
    for m in page_mismatch:
        pages |= {m["toc_page"], m["heading_page"]}

    problems = []
    if unparsed and (missing or page_mismatch or level_mismatch or number_level_mismatch or extra or not toc_entries):
        problems.append("TOC lines not parsed into an entry: " + ", ".join(repr(line) for line in unparsed))
    if missing:
        problems.append("missing: " + ", ".join(f"{toc_lib.toc_entry_heading_text(m)!r} (page {m['page']})" for m in missing))
    if page_mismatch:
        problems.append("page off by more than 1: " + ", ".join(f"{m['text']!r} (TOC page {m['toc_page']}, heading page {m['heading_page']})" for m in page_mismatch))
    if level_mismatch:
        problems.append("level mismatch: " + ", ".join(f"{m['text']!r} (TOC level {m['toc_level']}, heading level {m['heading_level']})" for m in level_mismatch))
    if number_level_mismatch:
        problems.append("level is not the section number's depth: " + ", ".join(f"{m['text']!r} (number level {m['number_level']}, heading level {m['heading_level']})" for m in number_level_mismatch))
    if extra:
        problems.append("not in the TOC: " + ", ".join(f"{m['text']!r} (page {m['page']})" for m in extra))
    detail = "; ".join(problems) if problems else f"all {len(toc_entries)} TOC entries match a heading"
    return {
        "name": "toc_headings_match", "passed": not problems, "detail": detail, "pages": sorted(pages),
        "missing": missing, "page_mismatch": page_mismatch, "level_mismatch": level_mismatch,
        "number_level_mismatch": number_level_mismatch, "extra": extra, "unparsed": unparsed,
    }


def toc_unparsed_warnings(toc_check: dict) -> list[dict]:
    """A `toc_unparsed_lines` warning when `check_toc_headings_match`
    passed with unparsed TOC lines left over."""
    if not toc_check["passed"] or not toc_check.get("unparsed"):
        return []
    lines = toc_check["unparsed"]
    return [{
        "name": "toc_unparsed_lines",
        "page": None,
        "lines": lines,
        "detail": "TOC lines not parsed into an entry: " + ", ".join(repr(line) for line in lines)
        + " -- every TOC entry matched a heading; verify no entry was lost",
    }]


def check_figures_complete(doc_data: dict, input_format: str | None = None) -> dict:
    """Task A9: every `image` element has a non-empty `caption` or a
    non-empty `figure_text`, AND a non-empty `description`.

    Fix round 1: an image with no printed caption and no visible text passes
    the first half only with the recorded flag `no_visible_text: true`
    (describe_image.py --no-visible-text, set by the agent after it checked
    the render). The agent never writes a caption for such an image --
    `caption` is only the printed caption the script extracts.

    The flag counts for every input format; `input_format` is accepted for
    older callers and not used.

    Ordering: the extractor agent writes `description` (and, when the
    scripts found no caption and no figure_text, one of them) with
    describe_image.py in commands/extract.md step 2. merge.py, assemble.py
    and gates.py run after that, in step 3, so this check sees the agent's
    fields. If gates.py runs straight after the extract scripts, with no
    describe step, this check fails -- on purpose."""
    incomplete = []
    for page in sorted(doc_data["pages"].values(), key=lambda p: p.get("page_number") or 0):
        for el in page.get("elements", []):
            if el.get("type") != "image":
                continue
            missing = []
            has_text = (el.get("caption") or "").strip() or (el.get("figure_text") or "").strip()
            flag_counts = el.get("no_visible_text") is True
            if not has_text and not flag_counts:
                missing.append("caption or figure_text")
            if not (el.get("description") or "").strip():
                missing.append("description")
            if missing:
                incomplete.append({"page": page.get("page_number"), "asset": el.get("asset"), "missing": missing})
    pages = sorted({i["page"] for i in incomplete})
    detail = (
        "incomplete images: " + "; ".join(f"page {i['page']} {i['asset']}: missing {', '.join(i['missing'])}" for i in incomplete)
        if incomplete else "every image has a caption, figure_text or no_visible_text, and a description"
    )
    return {"name": "figures_complete", "passed": not incomplete, "detail": detail, "pages": pages, "incomplete": incomplete}


def check_pptx_figures_covered(doc_data: dict, census: dict[int, list[dict]]) -> dict:
    """pptx only: every figure a slide shows has an element.
    check_figures_complete sees only the images that exist; this one sees
    the ones that were never extracted.

    `census` is pptx-triage's `pages[].figure_shapes` by page, read from
    the slide's shape tree apart from pptx-extract. A census shape is
    covered by an `image` or `table` element whose `source_shape_id` is the
    shape's id, or the id of a group that contains it (`groups`).

    A vision-tier page's body is a transcription with no source_shape_id
    (its image shard keeps them). There a shape missing by id still counts
    as covered when the page has at least as many image and table elements
    as census shapes."""
    uncovered = []
    for page_number, shapes in sorted(census.items()):
        page = doc_data["pages"].get(page_number, {})
        figures = [el for el in page.get("elements", []) if el.get("type") in ("image", "table")]
        ids = {el.get("source_shape_id") for el in figures}
        missing = [s for s in shapes if s["shape_id"] not in ids and not ids & set(s.get("groups", []))]
        if missing and page.get("tier") == "vision" and len(figures) >= len(shapes):
            continue
        uncovered += [{"page": page_number, "shape_id": s["shape_id"], "kind": s["kind"]} for s in missing]
    pages = sorted({u["page"] for u in uncovered})
    detail = (
        "figures with no element: " + "; ".join(f"page {u['page']} shape {u['shape_id']} ({u['kind']})" for u in uncovered)
        if uncovered else "every figure on the slides has an image or table element"
    )
    return {"name": "pptx_figures_covered", "passed": not uncovered, "detail": detail, "pages": pages, "uncovered": uncovered}


def _words(text: str) -> Counter:
    return Counter(_COVERAGE_WORD.findall(text.lower()))


def _element_words(el: dict) -> Counter:
    """Words of the text an element carries from the page: its text,
    caption, figure_text and table cells -- never the agent's description,
    and nothing from hidden text (lib/hidden_text.py), which the clipped
    text layer leaves out: its words would pass for a neighbour's surplus."""
    if el.get("hidden"):
        return Counter()
    parts = [el.get("text") or "", el.get("caption") or "", el.get("figure_text") or ""]
    parts += [str(cell) for row in el.get("rows") or [] for cell in row]
    return _words(" ".join(parts))


def check_text_layer_coverage(doc_data: dict, source_words: dict[int, Counter]) -> dict:
    """Dropped text on a `text`-tier page, checked against the page's own
    text layer (`source_words`, from `pdf_text_layer_words`) instead of by
    eye. Words are counted per page, so a word lost on the page is missing
    even when it also occurs nearby. A page-break join moves the start of
    page n+1 onto page n: an element's words count for every page in its
    `pages` (a joined table's repeated header is in no output of its own),
    and a neighbouring page's surplus (its output words beyond its own
    text layer) counts too."""
    pages = doc_data["pages"]
    page_words = {n: Counter() for n in pages}
    for n, page in pages.items():
        for el in page.get("elements", []):
            words = _element_words(el)
            for m in {n, *el.get("pages", [])}:
                page_words.setdefault(m, Counter()).update(words)

    def surplus(m: int) -> Counter:
        return page_words.get(m, Counter()) - Counter(source_words.get(m) or ())

    failing, details = [], []
    for n, page in sorted(pages.items()):
        src = Counter(source_words.get(n) or ())
        if page.get("tier") != "text" or page.get("skipped") or not src:
            continue
        missing = src - page_words[n] - surplus(n - 1) - surplus(n + 1)
        count, total = sum(missing.values()), sum(src.values())
        if count >= COVERAGE_MIN_MISSING and count / total >= COVERAGE_MAX_MISSING_FRACTION:
            failing.append(n)
            details.append(f"page {n}: {count} of {total} text-layer words missing, e.g. {', '.join(sorted(missing)[:8])}")
    detail = "; ".join(details) if details else "every text-tier page's text-layer words are in the output"
    return {"name": "text_layer_coverage", "passed": not failing, "detail": detail, "pages": failing}


def pdf_text_layer_words(input_path: Path, furniture: dict) -> dict[int, Counter]:
    """{page: word counts} of each PDF page's horizontal text lines outside the
    furniture bands and side margins, line-end hyphens joined the way
    extraction joins them."""
    import fitz  # PyMuPDF

    out = {}
    with fitz.open(input_path) as pdf:
        for n, page in enumerate(pdf, start=1):
            width, height = page.rect.width, page.rect.height
            rect = furniture_lib.page_band_rect(furniture, width, height)
            lines = [
                "".join(span["text"] for span in line["spans"])
                for block in page.get_text("dict")["blocks"]
                if block["type"] == 0
                for line in block["lines"]
                if not furniture_lib.is_side_margin_line(line["dir"], line["bbox"], width)
                and not furniture_lib.in_furniture_band(line["bbox"], height, rect)
            ]
            out[n] = _words(elements_lib.join_texts(lines))
    return out


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _pdf_page_areas(input_path: Path) -> dict[int, float]:
    """{page_number: width*height in points^2} for a PDF input -- the
    geometry check_large_region_excluded needs to turn an excluded region's
    bbox into a page-area fraction. gates.py otherwise never opens the
    source PDF (it works entirely from elements.json), so this import is
    local to keep that the common case."""
    import fitz  # PyMuPDF

    with fitz.open(input_path) as doc:
        return {i: page.rect.width * page.rect.height for i, page in enumerate(doc, start=1)}


def check_output_file_exists(doc: str, fmt: str) -> dict:
    if fmt == "okf":
        index = paths.okf_index(doc)
        sections = list(paths.output_dir(doc).glob("[0-9][0-9]-*.md"))
        if index.exists() and index.stat().st_size >= MIN_OUTPUT_BYTES and sections:
            return {"name": "output_file_exists", "passed": True, "detail": f"{index} + {len(sections)} section file(s)"}
        return {"name": "output_file_exists", "passed": False, "detail": "okf bundle incomplete: missing index.md or section files"}

    if fmt == "md-tree":
        # Any --split-depth: index.md links every file it wrote (flat at
        # depth 1, nested folders deeper), so the links are the check. An
        # OKF index links "/NN-slug.md", root-absolute, which never resolves.
        out = paths.output_dir(doc)
        index = out / "index.md"
        links = re.findall(r"\]\(([^)]+)\)", index.read_text(encoding="utf-8")) if index.exists() else []
        missing = [link for link in links if link.startswith("/") or not (out / link).is_file()]
        if index.exists() and index.stat().st_size >= MIN_OUTPUT_BYTES and links and not missing:
            return {"name": "output_file_exists", "passed": True, "detail": f"{index} + {len(links)} linked file(s)"}
        return {
            "name": "output_file_exists", "passed": False,
            "detail": "md-tree bundle incomplete: no index.md, or it links no file"
            + (f", or links missing files ({', '.join(missing[:5])})" if missing else ""),
        }

    if fmt == "reqif":
        candidate = paths.output_file(doc, "reqif")
        if not candidate.exists() or candidate.stat().st_size < MIN_OUTPUT_BYTES:
            return {"name": "output_file_exists", "passed": False, "detail": "no assembled reqif output found"}
        try:
            root_tag = ET.parse(candidate).getroot().tag
        except ET.ParseError as e:
            return {"name": "output_file_exists", "passed": False, "detail": f"{candidate} is not well-formed XML: {e}"}
        if not root_tag.endswith("REQ-IF"):
            return {"name": "output_file_exists", "passed": False, "detail": f"{candidate} root element is {root_tag!r}, expected REQ-IF"}
        return {"name": "output_file_exists", "passed": True, "detail": f"{candidate} exists and is well-formed ReqIF XML"}

    if fmt == "jsonl":
        candidate = paths.output_file(doc, "jsonl")
        lines = candidate.read_text(encoding="utf-8").splitlines() if candidate.exists() else []
        try:
            records = [json.loads(line) for line in lines]
        except json.JSONDecodeError as e:
            return {"name": "output_file_exists", "passed": False, "detail": f"{candidate} has a line that is not JSON: {e}"}
        if not records:
            return {"name": "output_file_exists", "passed": False, "detail": "no assembled jsonl output found"}
        return {"name": "output_file_exists", "passed": True, "detail": f"{candidate} exists ({len(records)} elements)"}

    if fmt == "reqifz":
        candidate = paths.output_file(doc, "reqifz")
        if not candidate.exists() or candidate.stat().st_size < MIN_OUTPUT_BYTES:
            return {"name": "output_file_exists", "passed": False, "detail": "no assembled reqifz output found"}
        if not zipfile.is_zipfile(candidate):
            return {"name": "output_file_exists", "passed": False, "detail": f"{candidate} is not a valid zip archive"}
        expected = f"{doc}.reqif"
        with zipfile.ZipFile(candidate) as zf:
            if expected not in zf.namelist():
                return {"name": "output_file_exists", "passed": False, "detail": f"{candidate} missing {expected}"}
        return {"name": "output_file_exists", "passed": True, "detail": f"{candidate} exists and contains {expected}"}

    candidate = paths.output_file(doc, fmt)
    if candidate.exists() and candidate.stat().st_size >= MIN_OUTPUT_BYTES:
        return {"name": "output_file_exists", "passed": True, "detail": f"{candidate} exists ({candidate.stat().st_size} bytes)"}
    return {"name": "output_file_exists", "passed": False, "detail": f"no assembled {fmt} output found"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--doc", required=True)
    parser.add_argument("--format", choices=["md", "html", "okf", "md-tree", "jsonl", "reqif", "reqifz"], default="md")
    parser.add_argument("--no-describe", action="store_true", help="images carry no agent-written fields; skip figures_complete")
    args = parser.parse_args()

    input_path = paths.input_file(args.doc)
    if input_path is None:
        print(f"error: no input file found for doc '{args.doc}' in input/", file=sys.stderr)
        sys.exit(1)
    input_format = paths.detect_input_format(args.doc)

    elements_path = paths.elements_json(args.doc)
    if not elements_path.exists():
        print(f"error: {elements_path} not found — run extraction first", file=sys.stderr)
        sys.exit(1)
    doc_data = elements_lib.load_doc(elements_path)
    page_sizes = furniture_lib.pdf_page_sizes(input_path) if input_format == "pdf" else {}
    furniture = _load_json(paths.triage_json(args.doc)).get("furniture") or furniture_lib.empty_furniture()

    checks = [
        check_no_empty_pages(doc_data),
        check_image_refs_resolve(doc_data, paths.output_dir(args.doc)),
        check_ocr_confidence_floor(doc_data),
        check_output_file_exists(args.doc, args.format),
        # Task A9 structure checks. No triage.json / toc.json (non-PDF
        # formats never write toc.json) means no furniture / no TOC: pass.
        check_furniture_absent(
            doc_data,
            furniture,
            paths.output_dir(args.doc),
            {n: s[1] for n, s in page_sizes.items()},
            {n: s[0] for n, s in page_sizes.items()},
        ),
        check_toc_headings_match(
            doc_data,
            _load_json(paths.toc_json(args.doc)).get("entries") or [],
            _load_json(paths.toc_json(args.doc)).get("unparsed") or [],
        ),
        (
            {"name": "figures_complete", "passed": True, "detail": "skipped: --no-describe", "pages": [], "incomplete": []}
            if args.no_describe
            else check_figures_complete(doc_data, input_format)
        ),
        check_text_layer_coverage(doc_data, pdf_text_layer_words(input_path, furniture) if input_format == "pdf" else {}),
    ]
    if input_format == "pptx":
        triage_pages = _load_json(paths.triage_json(args.doc)).get("pages") or []
        checks.append(check_pptx_figures_covered(
            doc_data, {p["page_number"]: p.get("figure_shapes") or [] for p in triage_pages}
        ))

    # Task A5b: large_region_excluded is a WARNING, not one of the checks
    # above -- it never affects `passed`. See check_large_region_excluded's
    # docstring for why. Follow-up R1: orphan_figure_caption is a warning
    # for the same reason, and so is re-review 2's table_as_figure.
    page_areas = _pdf_page_areas(input_path) if input_format == "pdf" else {}
    warnings = (
        check_large_region_excluded(doc_data, page_areas)
        + check_orphan_figure_caption(doc_data)
        + check_hidden_text(doc_data)
        + check_figure_without_image(doc_data)
        + check_table_as_figure(doc_data)
        + toc_unparsed_warnings(next(c for c in checks if c["name"] == "toc_headings_match"))
    )

    result = {"doc": args.doc, "passed": all(c["passed"] for c in checks), "checks": checks, "warnings": warnings}

    out_path = paths.gates_report_json(args.doc)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2), encoding="utf-8", newline="")
    # Context-rot rule: a summary for the orchestrator; merge_grades.py reads the full report.
    print(json.dumps({
        "doc": args.doc,
        "passed": result["passed"],
        "failed": {c["name"]: c.get("pages", []) for c in checks if not c["passed"]},
        "warnings": len(warnings),
    }, indent=2))


if __name__ == "__main__":
    main()
