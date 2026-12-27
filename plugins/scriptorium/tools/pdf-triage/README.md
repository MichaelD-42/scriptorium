# PDF Triage

Classifies every page of a PDF so the orchestrator knows how much effort to
spend before it spends it — this is the Elastic Loop "context grounds the
loop" step: cheap, deterministic, and it runs once per document (per attempt).

## When to use

Always run this first for a new document. A retry does not re-triage: the
escalated tiers come from `runs/state.json` (see `commands/extract.md`).

## How

```bash
uv run --project "${CLAUDE_PLUGIN_ROOT}" python \
  "${CLAUDE_PLUGIN_ROOT}/tools/pdf-triage/scripts/triage.py" --doc <doc-name>
```

Reads `input/<doc-name>.pdf` and writes `work/<doc-name>/triage.json`. Stdout
is a compact summary for the orchestrator, sized by the pages it must act on:

```json
{"doc": "sample", "page_count": 5, "loop_size": "tight", "body_size": 11.0,
 "non_text_pages": {"5": "ocr"}, "triage_json": "work/sample/triage.json"}
```

Every page not in `non_text_pages` is tier `text`.

**Preflight.** Exit 1 with a one-line `error:` on stderr, and no
`triage.json`, when the file is not a PDF, is password-protected, has no
pages, or is damaged so that pdfminer (used by `extract-images`) cannot
parse it, even when MuPDF can repair it.

## Output schema

```json
{
  "doc": "sample",
  "page_count": 5,
  "pages": [
    {"page_number": 1, "tier": "text", "text_ratio": 0.92, "image_count": 1, "reason": "native text layer present"},
    {"page_number": 5, "tier": "ocr",  "text_ratio": 0.0,  "image_count": 1, "reason": "no extractable text, likely scanned"}
  ],
  "loop_size": "tight",
  "body_size": 11.0,
  "furniture": {
    "line_patterns": [
      {"masked": "DocNo.SYN-FUR-#", "edge": "bottom", "y_min": 0.9159, "y_max": 0.9298, "page_count": 11}
    ],
    "frame_tables": [],
    "frame_drawings": [
      {"bbox": [24.0, 24.0, 588.0, 768.0], "page_count": 11}
    ],
    "repeated_drawings": [
      {"bbox": [24.0, 24.0, 588.0, 768.0], "type": "s", "page_count": 11}
    ],
    "image_xrefs": [4],
    "content_rect": null,
    "content_rect_page_size": null
  },
  "furniture_text": "Doc No. SYN-FUR-0001\nRev. B\npage 1 (11)"
}
```

A page that was identified as a printed table-of-contents page (see
`toc.json` below) additionally carries `"role": "toc"` in its `pages[]`
entry. Every other page's entry has no `role` key at all — the default is
"body", never written out explicitly.

A page with no text, no image and no drawing is `"tier": "text"` with
`"reason": "blank page"`: there is nothing to OCR. `extract-text` marks it
`"skipped": "blank"`.

## Pre-analysis (`pre_analysis.py`)

Before any extraction, triage records what the document holds and which
known quirks it has, in `triage.json`'s `pre_analysis`:

```json
"pre_analysis": {
  "scopes": {"scanned_pages": [5], "bitmap_pages": [3], "data_table_pages": [2],
             "furniture": true, "toc_entries": 0, "text_languages": ["deu", "eng"]},
  "quirks": [{"name": "layout_table", "pages": [1, 2], "measure": "..."}]
}
```

The stdout summary carries `quirks` (names), `text_languages` and
`bitmap_pages`. Every quirk has a measure that already runs; the list only
says which ones this document needed:

| quirk | detected when | measure |
|---|---|---|
| `layout_table` | a table under half filled with a cell of 150+ characters: a grid that arranges prose (`lib/figures.py`'s `is_layout_table`) | `extract-text` reads its text as headings and paragraphs, not as a table |
| `heading_in_block` | a text block with a run of lines in a heading style (bold, accent, or larger than the lines next to it) among lines that are not: a heading PyMuPDF grouped with the body above or below it | `extract-text` splits the heading off when it is one (a TOC entry, or a heading by size); a first line that is a TOC entry is split off in any style |
| `side_margin_text` | a rotated line in the left or right margin band | removed as furniture by `extract-text` and `merge` |
| `hidden_text` | text-layer lines a clip path keeps off the page: no character of the line is in the default (clipped) extraction, the line touches the page, at least 3 words (`lib/hidden_text.py`) | `merge.py` appends them after the page's content as `hidden` paragraphs under a marker line; `assemble` renders them as a blockquote; gates leave them out of coverage and empty-page checks and warn `hidden_text` |
| `text_highlight` | a cluster of light fill rects one or two lines high behind text-layer lines, plus thin rules (`lib/figures.py`'s `is_text_highlight`) | `extract-images` treats it as a text box: no figure crop, the text stays body text |
| `garbled_text_layer` | a page's text layer is mostly unmappable glyphs | the page goes to OCR (its tier) |
| `text_language` | the text layer's stopwords are not only English (`deu`, `fra`, `spa`, `ita`, `nld`) | the orchestrator adds the languages to `ensure_language.py --extra`, for scans and bitmap labels |

A new problem found on a real document (a `findings.py` folder) becomes a
detector in `pre_analysis.py`, a measure in the script that handles it,
and a test with a synthetic page that has the quirk.

## `toc.json`

Also writes `work/<doc-name>/toc.json`:

```json
{
  "doc": "furniture_sample",
  "entries": [
    {"number": "1", "title": "Introduction", "page": 4, "level": 1},
    {"number": "2.1.1", "title": "Data Processing Pipeline", "page": 6, "level": 3}
  ],
  "unparsed": []
}
```

`entries` comes from `lib/toc.py`'s `detect_toc()`, tried in this order:

1. **PDF outline** (`document.get_toc()`) — used directly if the document
   has one. A leading `"<number> "` in the outline title is split into
   `number`; otherwise `number` is `null`. `level` is the outline's own
   level, except for a section number (dotted parts of at most 3 digits):
   then it is the number's dot depth, because an outline level set from a
   wrong paragraph style is more common than a wrong printed number. An
   entry whose title is printed nowhere in the document (text layer,
   normalized, line-end hyphens joined) is dropped: an exporter's label
   such as a slide deck's "Slide 1". An outline of only such labels
   counts as none, and the printed TOC pages give the entries. The printed TOC page scan (step 2) still runs, but only to find
   the TOC pages: every page it finds is marked `role: "toc"`, so the
   extractors skip it (fix wave M6). Its lines are not parsed into
   entries for this path.
2. **Printed TOC page detection** (fallback) — pages near the front of the
   document with enough dot-leader lines ("Title .......... 4") are treated
   as a printed TOC and parsed, handling both "number and title on one
   line" and "number alone on one line, title+leader+page on the next".
   A title that wraps (up to 3 lines without a leader before the leader
   line) is joined into one entry. A long title whose leader and page
   number wrap onto a line that holds only the page number (`5` and its
   title at one y, then `53` alone at the next y) is one entry with that
   page; a lone section number is told apart from a page line because it
   always has its title at its y (within 3 pt). A numbered title with no
   leader that ends in whitespace and an integer (`8 TITLE 58`, or `8` with
   its title at the same y) is an entry with that page when the integer is
   at most the document page count and at least the previous entry's page
   (follow-up R15). A part labelled by a capital letter (`A: Title 4`,
   `C. Title .... 6`) is an entry of level 1, with the label as its
   `number`. A number that starts an entry has dotted parts of at most 3
   digits, so a date line (`12.03.2026`) is none. A leader is a run of 2 or more dots. A row whose number, title and page number are separate lines at one y
   (tops within 3 pt) is read as one line, left to right. Such a row also
   counts toward the 15 when it ends in a page number after a spaced
   leader (`. . .`), or starts with a section number and has a gap of at
   least 15% of the page width before its page number. A TOC must start in
   the first 20 pages, but once started it runs on past them. The first TOC page needs at least 15
   dot-leader lines; a page directly after a TOC page also counts when it
   has at least 3 dot-leader lines and its dot-leader plus number-only
   lines are at least 30% of its lines (a short last TOC page).
   `level` is the entry number's dot-depth (`"1"` → 1, `"1.2"` → 2, ...) —
   a number may end in a dot (`"4.1.1."`, level 3), and `number` keeps the
   dot so that `number title` is the printed heading text —
   a later heading-classification step may assign a different level from
   actual font size; this one only reads the printed number. Every page in
   the detected contiguous run is marked `role: "toc"` in `triage.json`.

`unparsed` lists, verbatim, every dot-leader line on a TOC page that gave
no entry (for example a leader line with no section number), and every
numbered line (a section-number token with a title) that ended up in no
entry. A line that is furniture (its furniture key is a `line_patterns`
entry and its y lies in that pattern's y range, such as a title-block
field shaped like a section number, or a footer `2 of 40` that reads as
entry `2` with page 40) is left out before the TOC pages are parsed, so
it gives no entry and sets no page order. It is `[]`
for the outline path. `grade-output`'s `toc_headings_match` reports it,
because each such line may be a lost entry whose heading then became a
paragraph: as a failure when another TOC problem comes with it, else as a
`toc_unparsed_lines` warning.

Empty `entries: []` and no `role` keys anywhere when there's no outline and
no printed TOC found.

- `tier`: `text` (Tier 1, native extraction), `ocr` (Tier 2, needs OCR/vision).
  A page with a text layer still starts at `ocr` when the layer is garbled
  (at least 10% of its non-whitespace chars are control codes, U+FFFD or
  private-use glyphs, the output of a font with no usable ToUnicode map) or
  when images cover at least half the page and it has fewer than 200 text
  chars (a scan with a digital stamp or header). `reason` says which.
  Triage never assigns `vision` directly — that only happens when Tier 2
  (`ocr-extractor`) itself reports low confidence and escalates.
- `loop_size`: `loose` if every page is `text` (low risk, let extractors run
  to completion unsupervised); `tight` if any page needs escalation (grade
  the result closely, expect retries).
- `body_size`: the document's dominant running-text font size, measured once
  across every page (character-weighted, so a page with just a heading and
  a short caption doesn't skew it). Text inside a table is left out, so
  pages of small-print tables don't outweigh the prose; a document that is
  all table counts every character. Pass straight through to every
  `extract-text` call for this document as `--body-size` — a single page's
  own text is often too sparse to reliably tell a heading from body text on
  its own.

- `furniture`: page furniture detected once, document-wide (not yet
  removed — that is a separate, later step).
  - `line_patterns`: text lines whose furniture key repeats in the top or
    bottom furniture band (see `content_rect`) on at least 60% of pages, and on
    at least 2 pages (one line on a one-page document is not furniture) — running
    headers/footers, doc-number/revision/page-number lines, etc. Keys that
    differ only by a page number at the start or end ("12 Title" on even
    pages, "Title 13" on odd ones) count their pages together, and each
    is kept. Also a
    line on at least 60% of the pages of one page size, and on at least 3
    of them (portrait and landscape pages print their footers apart), and
    a line on at least 2 pages that always lies beyond the header or footer
    rule: a thin rule across at least the header-box width, at one y in the
    band on at least 60% of the body pages. That keeps a running header
    that names the current chapter. The key
    (`lib/furniture.py`'s `furniture_key`, stored in `masked`) removes all
    whitespace and then turns every digit run into one `#`, so the
    letter-spaced footer `1 0 ( 1 2 0 )` and the compact `100(120)` are the
    one pattern `#(#)`, and `Doc No. 12` is `DocNo.#`. Every stage that
    compares furniture lines uses the same function. `y_min`/`y_max` are that line's observed y-position range,
    as a fraction of page height.
  - `frame_tables`: tables (per pdfplumber's `find_tables()`) covering more
    than 60% of the page area that repeat at the same bbox (within 2pt) on
    at least 50% of pages — a ruled page-frame border, if pdfplumber's
    table heuristics happen to pick it up. A plain unruled rectangle border
    is legitimately not detected as a table at all, so this is often `[]`.
  - `frame_drawings` (Task A5b): single vector drawings (per PyMuPDF's
    `page.get_drawings()`) covering more than 60% of the page area that
    repeat at the same bbox (within 2pt) on at least 50% of pages — the
    repetition-based counterpart to `frame_tables`, for exactly the case
    `frame_tables` misses: a plain unruled `c.rect()` border, invisible to
    pdfplumber's table heuristics. `extract-images`/`extract-text` use this
    (not size alone) to tell a real page-frame border apart from a
    genuinely large one-off figure before clustering a page's vector
    drawings into figure regions — see `extract-images`'s README.md.
  - `repeated_drawings` (fix wave B1): every vector drawing, of any size
    and any fill/stroke type (`type`: PyMuPDF's `"s"`, `"f"` or `"fs"`),
    whose rect repeats (within 2pt, same type) on at least 80% of the body
    pages (every page that is not `role: "toc"`) of its page size, and on
    at least 3 pages. Each page size counts apart: a logo sits elsewhere on
    a landscape page.
    The fraction is higher than the 50% of the other lists, so that a
    figure which recurs on some pages of a short document stays a figure.
    This finds a page frame drawn from many separate parts — border lines,
    title-block rules, a filled inner panel — that no single large drawing
    covers. Near-identical rects are grouped, so the list has one entry per
    distinct repeated part (`bbox` is the average), not one per page.
    `extract-images`/`extract-text` remove every matching drawing before
    clustering.
  - `image_xrefs`: PyMuPDF image xrefs placed in the 12% header/footer
    band, or over most of the page, on at least 2 pages and 50% of pages —
    typically a repeated logo or letterhead. A screenshot repeated mid-page
    is content.
  - `content_rect` (follow-up R10): the inner content frame, or `null`. A
    `frame_drawings` rect, or a `repeated_drawings` rect covering more
    than 60% of the page, that repeats on at least 80% of the body pages
    and that is an INNER rect: on most body pages it has body text inside
    it and text (the title block) outside it (follow-up R13). An outer
    page border holds the title block too, so it never qualifies. Of
    several, the smallest wins. It moves the furniture bands to exactly
    the page area outside it: the top band ends at its top edge and the
    bottom band starts at its bottom edge, with no 12% minimum, so a
    title block drawn below an inner frame is furniture even where it
    starts above the fixed 12% band, and a table cell near the top of the
    frame is not. `lib/furniture.py`'s `band_limits` is the one rule;
    triage, `extract-text`, `lib/figures.py`'s cluster band test, the
    merge filter and the gates all use it. Without a content rect the
    bands are the top and bottom 12% of the page.
  - `content_rect_page_size` (re-review 2 I2): `[width, height]` of the
    most common body page size, the size `content_rect` (or a header or
    footer limit) was measured on, or `null` with none. `lib/furniture.py`'s
    `page_content_rect` gives a page the rect only when the page has this
    size (within 3 pt) and the rect fits inside it. A page of another size
    (a landscape page in a portrait document) has the 12% bands and its
    tables are not cropped to the rect.
  - `header_limit` / `footer_limit` (present only when found, and only
    without a content rect): the bottom of a running header box, or the
    top of a footer box, that reaches past the 12% band. The
    `repeated_drawings` that start in the band (a rule, a logo strip) seed
    a union, which grows by every repeated drawing that overlaps it or
    lies within 20 pt of it (a drawing taller than 30% of the page never
    joins). The union counts when it is at least half the page wide and
    ends within 30% of the page height from its edge; a thin rule under a
    one-line header stays in the band and gives no limit. With a limit,
    `lib/furniture.py`'s `page_band_rect` gives `band_limits` the limits
    `(max(12%, header_limit), min(88%, footer_limit))`, tested like the 12%
    bands: a header line is furniture when it ends above `header_limit`.
    `page_table_rect` crops `figures.page_tables` to the page below
    `header_limit` only, so a header cell never becomes a table and a
    body table that runs into the bottom band keeps its rows.
- `furniture_text`: the verbatim (unmasked) text of the matched furniture
  lines on the document's first page, top-to-bottom, newline-joined. `null`
  if no line furniture was detected.

## Notes for the calling agent

- This is a pure classification pass — it does not extract any content.
- Treat `reason` as a legibility artifact: surface it in your own reasoning
  and in the final grade report, don't just discard it.
