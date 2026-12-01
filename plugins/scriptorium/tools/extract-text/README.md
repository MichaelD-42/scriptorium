# Extract Text (Tier 1)

The cheap, deterministic extraction tier. Only run this on pages triage
marked `text` — pages without a usable text layer belong to `ocr-page`
instead.

## How

```bash
uv run --project "${CLAUDE_PLUGIN_ROOT}" python \
  "${CLAUDE_PLUGIN_ROOT}/tools/extract-text/scripts/extract_text.py" --doc <doc-name> --pages 1,2,3 [--body-size 11.0]
```

`--body-size` should be `pdf-triage`'s `body_size` field — pass it through
for every call on this document. Without it, this script falls back to
estimating body size from just the pages it was given, which is unreliable
on a sparse page (e.g. a page with only a heading and one caption line has
no real "body text" sample of its own to measure).

This script also reads `work/<doc>/toc.json` (written by `pdf-triage`) if
it exists, to drive heading-level classification — see "What it does"
below. No `--toc` flag: unlike `--body-size`, there's no reasonable
standalone override for it, so it's read straight from disk when present
and treated as "no TOC" (the fallback path) when absent.

`--pages` is required and explicit on purpose: this tool must never process
a page it wasn't assigned, so a Tier-1 pass can't silently overwrite what a
higher tier already produced for a page that failed grading and got escalated.
It only ever writes **its own** shard file, never reads or touches another
page's or another tier's shard — that's what makes it safe to run several
`extractor` subagents in parallel over different page batches of the same
document.

## What it does

- Text blocks are classified as `heading` (level 1-6) or `paragraph` in one
  of two ways (Task A4), read from `work/<doc>/toc.json` (`pdf-triage`'s
  TOC detection, Task A3) in addition to `triage.json`:
  - **TOC-driven (primary)**, whenever `toc.json` has any entries for this
    document: a block's text is normalized (case-folded, whitespace
    collapsed, trailing punctuation stripped -- `lib/toc.py`'s
    `normalize_toc_text`) and compared against every TOC entry's
    normalized "number + title" text (`toc_entry_heading_text`). An exact
    match makes the block a `heading` at that entry's level; no match
    means `paragraph`, no matter the block's font size or boldness. This
    is what stops a lone bullet glyph, or any other large/bold text that
    isn't an actual TOC-listed heading, from being misclassified as a
    heading. Two exceptions cover headings below the TOC's depth, each a
    one-line block of at most 12 words that does not end a sentence:
    a numbered block (`2.1.1.1 Title`) deeper than the deepest TOC level,
    with an ancestor number in the TOC and at least body size, is a
    heading at its dot depth (at most 6); and a bold block that is larger
    than body size or underlined (a thin drawing just under it) is a
    heading one level below the nearest heading above it that is not one
    of these (the last TOC entry before the page, at the top of a page).
    It carries `"sub_heading": true`, and stays a paragraph when no heading
    is above it. Bold at body size without an underline stays a paragraph:
    it is the label of a label/value list.
  - **Fallback**, only when `toc.json` has zero entries at all (no printed
    TOC, no outline): every DISTINCT font size used by a bold,
    larger-than-body-size, >=3-alphanumeric-character block anywhere in
    the document is ranked largest-first into levels 1-6, with the 6th and
    every smaller distinct size collapsing to level 6 instead of growing
    unbounded. This ranking is computed once over the WHOLE document (not
    just the pages a given `--pages` batch covers), so it stays consistent
    across separate invocations of this script for different page batches
    of the same document. Follow-up R32: a block at least 1.5x the body
    size is a candidate in any weight (a large light-weight title), and a
    one-line block in an accent colour and a heavy weight (bold, or a
    font named Medium/Md/SemiBold/...) at body size or larger, at most 10
    words and not ending a sentence, is a heading one level below the
    smallest size-ranked level (a coloured subheading). A one-row block
    with a dotted section number and a title (`2.1 Title`), a little
    larger than the body but no candidate, is a heading at its number's
    dot depth (a footer or table cell opening with a bare number, or a
    number standing alone, is not; with a TOC, a bold `2.1.3 Title` row is
    a sub-heading even at body size, and a number stays with its title on
    its row when the block is cut at headings); a one-row,
    heading-shaped paragraph numbered deeper than all of those, under one
    of them, is a heading at its depth even at body size.
- Follow-up R31: characters on a bitmap panel are left out of table cell
  text, so a layout table's screenshot cell does not repeat the
  screenshot's text.
- Tables are detected with `pdfplumber` and emitted as `table` elements
  (row-major list of lists). Follow-up R18: cell text is read from
  PyMuPDF's characters (a character belongs to the cell holding its
  center), so it gets the same decoding as body text and a subscript
  stays on its line ("UN = 12V"). Follow-up R20: a row left open at the
  page's top or bottom edge (column rules with an open end beyond the
  first or last word, no horizontal rule) gets a cap rule, so a continued
  table keeps its first row. Fill-only rects that draw no table edge are
  left out before detection: white ones (they paint nothing, such as a
  diagram label's background) and highlights (thicker than 2 pt, with an
  edge more than 1.5 pt from every thin rule). Shading that matches the
  cell grid stays. When no table is left without the highlights, the
  page is read with them (a table drawn only by its shading). A ruled
  header row with no ruled rows under it (1 row, 3 or more cells) takes
  the unruled rows printed below it while each run of words lies inside
  one header cell; the rows stop at a large gap, a horizontal rule, a
  larger font or a line across cells (a paragraph).
- Follow-up R27: a paragraph block made of label/value rows and a body
  (for example "HWC requirement | REQ ..." and "ASIL Value: | To Be /
  Selected" above the requirement text) is split into one paragraph per
  row and one for the body, so the label's value is its own element. A
  row is two or more lines side by side at one y; a line indented past
  the block's left edge continues the row. A short line at the top of a
  block, indented past its left edge and followed by a line at the left
  edge, is its own paragraph (a value continued from the previous page).
  A row paragraph records `row_value_x`, its value column's x.
- Follow-up R28: a paragraph is split after a line that ends so early that
  the next line's first word would have fit on it (with a 1.5x margin on
  the estimated word width), when that line also ends a sentence
  (`.!?:`) or leaves more than 40% of its block's width empty: the source
  broke the line on purpose. A bullet glyph drawn larger than its text
  pairs with the text when their bottoms align, too.
- Follow-up R24: every block on a page with a table loses only its lines
  inside the table's cells (majority-inside the cells together); a caption
  line printed right above the table stays, and so does a line in the
  table bbox that no cell holds (a cell left open by a missing rule).
- Follow-up R25: a block that opens with the last wrapped line of the
  previous bullet item and then starts a new bullet item is read as list
  content; the leading line is appended to the open item when it sits
  right of that item's marker. Only bullet-glyph markers count in that
  position, not enumerators.
- Follow-up R18 (`lib/glyphs.py`): every line's text is decoded before it
  is used. A Symbol-font span (PDF font name, or embedded font program
  name, "Symbol") is mapped with the Adobe Symbol encoding ("£" → "≤",
  "W" → "Ω", U+F028 → "("), keeping the list-marker glyphs as printed.
  The Calibri ligature glyphs U+019F/U+01A9/U+014C become "ti"/"tt"/"ft"
  inside a word, and U+FB00..U+FB06 are expanded. Follow-up R23: a
  combining mark of a non-Latin script after Latin text (an Arial subset
  maps a space-like glyph to U+0BD7) is dropped, or becomes a space
  between two letters. The furniture key stays on the raw text.
- Reading order follows PyMuPDF's block order top-to-bottom, left-to-right.
- Every `heading`/`paragraph`/`table` element carries a `"bbox": [x0, y0,
  x1, y1]` field (fitz/pdfplumber-style, top-left origin, y down).
- If `work/<doc>/triage.json` has a `furniture` section (`pdf-triage`'s
  furniture detection), it's applied before anything else is written: a
  pdfplumber table whose bbox matches a `frame_tables` entry is dropped
  (page frames aren't real tables — never emitted as a `table` element).
  Follow-up R12: with a `content_rect`, tables are detected on the page
  cropped to it (`lib/figures.py`'s `page_tables`, shared with
  `extract-images`), so the title block never joins a table, and a table
  there that covers more than 60% of the rect and matches it within 3 pt
  is the frame again and is dropped, even where its bbox is a few points
  off the `frame_tables` entry.
  For text: a block that sits in the furniture band (the top/bottom 12%,
  or outside triage's `content_rect`, see `band_limits`) has each of
  its **lines** checked individually against `line_patterns` — only the
  matching line(s) are excluded, not the whole block. A block outside the
  edge band, or with no matching lines, is untouched; a block where every
  line matches is dropped entirely; a block that mixes one furniture line
  with unrelated real content on an adjacent line (PyMuPDF sometimes
  groups a footer note and a page number into one block) keeps the real
  line, with its `bbox` recomputed from just the surviving line(s). No
  `triage.json`/`furniture` section => no removal, same output as before.
- **List items (Task A4b)**: a text line that starts with a bullet glyph
  (a single character — ``/``/``/`` (Symbol-font
  private-use glyphs found in real documents), `·`/`•`/`▪`/`–`/`-`)
  or an enumerator token (`1)`, `1.`, `(1)`, `a)`, `(a)`, a short roman
  numeral like `i)`/`ii)`) followed by whitespace and more real text on
  the same line becomes a `list_item` instead of a `paragraph`:
  `{"type": "list_item", "marker": <verbatim marker>, "level": <int>,
  "text": <text without the marker>, "bbox": [...], "text_x": <float>}`.
  `text_x` (fix wave I3) is the x where the item's text starts, after the
  marker, read from the page's words; the merge-time page-break join
  compares the next page's first paragraph with it. A paragraph whose
  last line starts right of its left edge (a hanging indent) gets
  `text_x` too: where that line starts. A TOC-matched (or
  fallback-ranked) heading always wins — the heading check runs first, so
  numbered-heading text is never misread as an enumerator marker. A lone
  marker/number with nothing after it on the same line (e.g. a table
  cell's bare `"10"`) is never a list item — a marker needs text after it.
  Wrapped continuation lines with no marker of their own — whether a
  second PyMuPDF line inside the same block, or (an approximation,
  documented inline in `merge_list_and_paragraph_blocks`) a following
  block at the item's own x-position — stay part of that item's `text`.
  A bullet drawn as its own glyph-sized block next to a separate text
  block on the same visual line (the marker glyph is drawn at a distinctly
  larger font size than its text, so PyMuPDF splits them into two blocks)
  is merged into one `list_item` too. Follow-up R7: Word's level-2 and
  level-3 bullets, `o` (Courier New) and `§` (Wingdings U+00A7), are
  lone-only markers (`LIST_LONE_BULLET_GLYPHS`): they count only in
  these separate-glyph shapes (the glyph as its own block, or as its own
  line of a block, with the text at a larger x on the same visual line),
  never as the first token of a text line, so `o something` and
  `§ 4.2 ...` stay paragraphs. They render as `-` like the other glyphs.
  `level` is the marker's x-position's
  1-based rank among every distinct marker x-position (clustered within
  ~3pt) found anywhere in the document — computed once, document-wide,
  same cross-batch-consistency reason as the fallback heading-size
  ranking above (a printed TOC page never contributes a marker
  x-position, matching that page's own empty shard).
- **Page-break joins are NOT done here.** A paragraph or list item cut by
  a page break — this script's own per-`--pages`-batch view can't see the
  next page, since the elastic-loop pipeline runs separate page batches as
  parallel subprocesses — is joined later, in `lib/elements.py`'s
  `merge_shards()` (invoked by `assemble-output`'s `merge.py`), which
  already sees every page. See that tool's README.md/`lib/elements.py`'s
  own docstrings for the exact join rule.
- **Figure regions (Task A5)**: this script detects the same
  vector-graphic figure regions `extract-images` crop-renders
  (`lib/figures.py`'s `detect_figure_regions`, a shared helper so the two
  tools — which may run as parallel subagent batches over the same
  document — always agree on where a page's figures are without either
  waiting on the other's shard). A text line that falls inside a figure
  region's bbox is excluded from paragraph/heading extraction the same
  per-line way furniture lines are (a block that mixes a figure-region line
  with unrelated real content keeps the real line); those lines become the
  matching `image` element's `figure_text` instead — see `extract-images`'
  README.md.
- If `work/<doc>/triage.json` marks a given page `"role": "toc"`
  (`pdf-triage`'s printed-TOC-page detection), that page's shard is written
  as `{"page_number": n, "elements": [], "skipped": "toc"}` immediately,
  with no text/table extraction attempted — a printed TOC page's own text
  is redundant with `toc.json` and isn't useful body content. This applies
  per-page even when `--pages` mixes a TOC page in with body pages.
- A line rotated off the horizontal that lies wholly in the left or right
  12% of the page (a document number or legal line printed up the margin)
  is furniture and dropped, without any repetition test: such lines often
  differ per page (`lib/furniture.py`'s `is_side_margin_line`).
- Two multi-line blocks that start on one line side by side are text
  columns (follow-up R30): the left one is read first, each wraps at its
  own right edge, and a left column that ends mid-sentence continues into
  the right one as one paragraph. Not when the two are in different
  languages (`lib/languages.py`): a translation beside its source.
- Where text columns stand side by side through a band of the page (a
  German column beside its English one), the band is read column by
  column, left first (`lib/elements.py`'s `column_bands`), and every block
  in it wraps at its column's right edge. A heading alone on its row ends
  the band. The two columns meet at the right column's left edge, which
  few items cross (a left line may run a little past it), and a band needs
  two wide items side by side: a formula's pieces or a chart's labels are
  no columns. A block that decodes to nothing (a margin icon) stays out of
  the ordering. A block set half a line higher than its twin in the other
  column still stands beside it. A one-row, heading-shaped block beside a
  heading in the other column, about as tall, is a heading at that
  heading's level (its translation). A bullet takes a block below it as
  its wrapped line only where the block starts within a hanging indent of
  the bullet's marker; a label set flush right below it stays its own
  paragraph.
- A figure inside a table cell (a chart set in a layout table) keeps its
  labels: the table is read again without them, and a row left empty is
  dropped.
- A table that lies inside a figure region (a screenshot's text layer read
  as a grid) is dropped (follow-up R31); its text is the figure's
  `figure_text`.
- A page with no element, no figure and no text but furniture (a blank
  page, or one with only the header and footer) is written with
  `"skipped": "blank"`, so `no_empty_pages` does not fail it.

## Output

Writes one shard per given page to `work/<doc>/shards/page{N}.text.json` —
see `lib/elements.py` for the shard schema and how `merge.py` (in
`assemble-output`) later combines every page's shards into `elements.json`.
