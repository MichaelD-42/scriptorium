# Extract Images

Handles both image kinds a PDF can contain:

- **Bitmaps**: images embedded via `/Image` XObjects (photos, scanned
  figures, logos) — extracted directly from the PDF at native resolution.
  A bitmap the page's image list misses (an inline image, or one inside a
  form XObject; `lib/figures.py`'s `unlisted_bitmaps`) is found from the
  page's image placements, unless it lies in the furniture band.
- **Vector graphics**: diagrams/charts drawn with PDF path operators
  (lines, curves, fills) rather than embedded as an image. These have no
  extractable "image" to pull out, so this tool clusters a page's vector
  drawings into candidate regions (`lib/figures.py`'s
  `detect_figure_regions_with_exclusions`, shared with `extract-text` — see
  below) and crop-renders each surviving region, not the whole page, at
  200dpi to `page{N}_vector{k}.png`. A candidate region is dropped if:
  - it's a single drawing matching `triage.json["furniture"]
    ["frame_drawings"]` (Task A5b — a page-frame border identified by
    *repetition* across the document, not by size, so a large one-off real
    figure is never mistaken for furniture and dropped before clustering
    even sees it);
  - it's a single drawing matching `triage.json["furniture"]
    ["repeated_drawings"]` (fix wave B1 — any drawing, of any size and
    fill, that repeats on at least 80% of the body pages: the separate
    parts of a page frame or title block). Without this, those parts join every
    other drawing on the page into one page-sized cluster. These two
    removals use repetition only (no stroke-only or page-edge check any
    more): a real page frame can be a filled panel, and a real figure drawn
    inside a repeated box still clusters from its own, non-repeated
    drawings;
  - it's a text box (fix wave I1): its drawings form exactly one
    axis-aligned rectangle (one `re` item, or at most 4 axis-aligned
    lines, no curves) with at least one text-layer line inside — a boxed
    paragraph or a shaded ID row. A text highlight counts too: fill-only
    rects at most 24 pt high and light enough to read text on, with text
    on one, plus at most thin rules (coloured backgrounds behind words of
    a requirement line). Its text stays body text in
    `extract-text`; nothing is cropped. Nearby text boxes (at most 24 pt
    apart on one axis, overlapping on the other) are grouped first, and
    a group or a single box with a "Figure n" caption line within 36 pt
    directly below or above it is a figure region instead (a box diagram
    drawn without connectors);
  - it is invisible (follow-up R19): a fill with no stroke, the fill
    white — Word paints these behind body text. Recorded as
    `invisible_drawing`, and left out before clustering;
  - it lies on a bitmap panel (follow-up R31): a tinted, unstroked rect
    whose smallest-enclosing bitmaps number 2 or more, e.g. a screenshot
    printed as a mosaic of crops with number badges on top. The panel
    itself is the figure region (rendered whole, no table or band rule),
    its bitmaps get no element of their own, and drawings on it are
    recorded as `bitmap_panel`. One icon on a tinted callout box stays a
    bitmap;
  - *more than half* its own area lies inside the furniture edge band
    (Task A5b tightened this from "any overlap at all", so a tall real
    figure that only grazes the band survives);
  - it overlaps a real (non-frame) table's bbox — unless every overlapping
    table is a grid table (follow-up R11, re-review 2: the cluster has a
    data series, a drawing off the table's cell boundaries that does not
    stay inside one cell, each part clipped to the table bbox first, so a
    fill or rule overhanging the table edge is no series; or at most 10%
    of the table's cells hold text.
    A spanned cell's positions are not empty cells). Then the cluster is a
    figure, the table is recorded as `grid_table` with its `filled_cells`,
    and `extract-text` emits no table for it. A
    cluster that covers more than 60% of the page (or of the content rect)
    never uses this rule (follow-up R16): a page-sized form stays a table.
    Overlapping tables that together cover less than 15% of the cluster
    do not exclude it either: they are part of a large drawing (a legend,
    labels on background boxes), recorded as `table_in_figure`, and
    `extract-text` emits no table for them. A cluster excluded as
    `table_overlap` still yields a figure for its drawings that touch no
    table (a diagram right above one), and for those inside one cell (a
    chart set in a table), each when there are at least 5 and one has a
    curve or a sloped line (shaded cells are no figure); or
  - it's too small to be more than a stray line (under 1% of the page),
    unless its drawings hold 20 or more curves and no text line lies
    inside it: hand-drawn strokes such as a signature.

  **Figure zones.** After these filters, a figure drawn from many small
  parts is joined into one region (`_merge_figure_zones`). Parts are the
  kept regions, the `tiny` clusters and the page's bitmaps. Label lines
  are lines in a font smaller than 0.9 x the document's body size. Parts
  and labels join when they are at most 24 pt apart vertically and no
  flow line lies inside their union. A flow line is body text, a
  `[...]` marker line, a caption or a numbered heading. A group with two
  or more parts, or one part and a label outside it, becomes one region
  (`"zone": true` on the `image` element). The region covers at least 1%
  of the page, and its padding stops at the flow lines above and below.
  It is rendered as one crop, its labels become `figure_text`, a bitmap
  inside it gets no element of its own, and a table mostly inside it is
  `table_in_figure`. A table only partly inside it keeps the parts as
  they were. A cluster of 4 or more label lines with no part is recorded
  as `figure_labels`, and `grade-output` warns `figure_without_image`.
  Known limit: labels in the body font size do not join a zone (the R22
  edge-label rule below still takes short ones).

  This is what catches a diagram or chart sitting on an otherwise
  text-heavy page — the old whole-page rule (gated on the page having
  little text overall) missed this case entirely.

For a standalone **image** document (`input_format` `image`), there's
nothing to detect — the whole input file *is* the diagram/photo. This tool
normalizes it to PNG and lands it as page 1's single bitmap element
(`assets/page1_bitmap1.png`), skipping the bitmap-XObject/vector-region
logic above entirely. Captioning and mermaid work exactly the same
afterward, via the calling agent.

## How

```bash
uv run --project "${CLAUDE_PLUGIN_ROOT}" python \
  "${CLAUDE_PLUGIN_ROOT}/tools/extract-images/scripts/extract_images.py" --doc <doc-name> --pages 2,4
```

For an image document, `--pages` is always `1` — there's only ever page 1.

`--ocr-lang <lang>` (and `--tessdata-dir <dir>`), the document's resolved
OCR language: each PDF bitmap without a caption gets the lines Tesseract
reads with confidence 80 or better on every word, as `figure_text` with
`"figure_text_source": "ocr"` (images under 1500 px are upscaled 3x
first). Nothing when Tesseract is missing or reads nothing sure. The
extractor may replace such a `figure_text` with `describe_image.py
--figure-text`; a text-layer `figure_text` stays refused.

## Output

- Saves assets to `output/<doc>/assets/page{N}_{bitmap|vector}{idx}.png`
  (`vector{idx}` is 1-indexed per page, in top-to-bottom region order).
- Page 1 only: every furniture graphic in the header/footer band (band
  drawings and furniture bitmaps grouped by proximity; rule lines left out,
  `figures.furniture_graphics`) is rendered to `assets/furniture{k}.png`
  and listed in the shard's `furniture_images` (`asset`, `bbox`).
  `assemble.py` puts them once at the top of the output, as bare images.
- Writes one shard per given page to `work/<doc>/shards/page{N}.image.json`
  (`image` elements, `kind: "bitmap"|"vector"`, `asset: "assets/..."`,
  `bbox: [x0, y0, x1, y1]`) — even when a page has no images, so a retry
  can tell "checked, found nothing" apart from "never checked". This shard
  is independent of whatever text/OCR/vision shard the page has; `merge.py`
  combines them, interleaving image elements with text elements by `bbox`
  y-position (Task A5) rather than always trailing them after.
- A vector-region `image` element also carries `figure_text` — the
  region's own text-layer lines (if any), newline-joined — whenever the
  region has a text layer at all; absent/`null` when it doesn't (e.g. a
  pure-raster chart with no underlying text), which is the signal a later
  vision-fallback step uses to fill it in instead. These lines are excluded
  from `extract-text`'s paragraph/heading output for the same page, so they
  never appear twice. Follow-up R22: a short label line (at most 16
  characters, 2 words, not a caption) within 6 pt of a region and beside
  it (its y-range overlaps the region's) grows the region first, so the
  label lands in `figure_text` and in the crop. Known limit: a short body
  line printed that close to a drawing is taken too. A line in the
  furniture band (outside the content rect, when triage found one) is
  never a label, and a region's padding stops at the content rect, so a
  figure drawn just below the frame top does not take in the title block.
- Every `image` element (bitmap or vector-region) also gets a
  script-authoritative `caption`: `lib/figures.py`'s `find_caption_line`
  searches the text layer within 60pt directly above or below the
  element's own bbox for a line matching `Figure n[.:]`/`Fig. n`/`Table n`
  (case-insensitive) and, if found, sets `caption` to that line's text
  verbatim; absent/`null` if nothing nearby matches. Follow-up R17: the
  number may end the line (`Fig. 11`), and a lone caption-number line is
  joined with the text line at its y (within 3 pt) into one caption, so
  a caption printed as two spans is still found; the nearest figure
  caption wins over a `Table n` caption, which is used only when no
  figure caption is near. Follow-up R22: a caption that wraps keeps its
  continuation line(s) — directly below (at most 1.2 caption-line heights),
  inside the caption's x-span, centred under it or starting at its title's
  x, not ending with a colon, while the caption does not end with a full
  stop. That same line (every source line, when joined) is
  excluded from `extract-text`'s paragraph/heading output on the same page
  — same "shared detection, no ordering dependency" pattern as
  `figure_text` above, so the two scripts can never disagree about which
  line is the caption. With no numbered caption, a one-line title
  directly below the image (at most 18 pt below, at most 12 words, no
  closing `.`/`:`/`;`, not a label, a short line, a marker or a
  numbered heading, and no line right under it) is the caption
  ("Overview of the assembly"). This only applies to PDF image elements — pptx/docx/
  xlsx/html images have no text-layer/bbox convention to search, so their
  `caption` stays empty.
- If `work/<doc>/triage.json` has a `furniture` section (`pdf-triage`'s
  furniture detection), a bitmap whose xref is in `image_xrefs` (e.g. a logo
  repeated on every page) is skipped entirely — no `image` element is
  written for it. `frame_tables` entries are also excluded from
  `lib/figures.py`'s real-table lookup (`page_tables`), so a
  page whose only pdfplumber-detected table is the page frame doesn't
  suppress vector-region detection on that page, and a real ruled table
  never itself becomes a vector-region `image` element. No
  `triage.json`/`furniture` section => no filtering, same output as before.
- **`excluded_regions` (Task A5b, "no silent drops")**: the page's image
  shard also carries `excluded_regions: [{"bbox": [...], "reason":
  "frame_drawing"|"repeated_drawing"|"tiny"|"text_box"|"furniture_band"|
  "table_overlap"|"grid_table"|"table_in_figure"|"invisible_drawing"|"bitmap_panel"|"figure_labels"}]` — every candidate a filter dropped on this page (the
  page's `repeated_drawings` matches give ONE `repeated_drawing` entry with
  their union bbox and a `count`, not one entry per line), always present (an empty list
  when nothing was dropped), so a large region that a filter removes is
  never simply invisible. `merge.py` passes it through to the merged page
  dict the same way `skipped` already does. `grade-output`'s
  `large_region_excluded` gate flags (as a warning, not a hard failure) any
  entry here whose reason isn't `frame_drawing`/`repeated_drawing`/`tiny`/`text_box`/`grid_table`/`table_in_figure`/`invisible_drawing`/`bitmap_panel`/`figure_labels` and whose area is
  more than 20% of the page — see `grade-output`'s README.md.
- If `work/<doc>/triage.json` marks a given page `"role": "toc"`
  (`pdf-triage`'s printed-TOC-page detection), that page's shard is written
  as `{"page_number": n, "elements": [], "skipped": "toc"}` immediately,
  with no bitmap/vector-region extraction attempted. Applies per-page even
  when `--pages` mixes a TOC page in with body pages.
- Interpretation is intentionally **not** done here — a script can't judge
  what an image shows, whether it encodes tabular data, or whether it's a
  diagram simple enough to redraw. The calling agent (the `extractor` role)
  looks at the saved PNG (with the Read tool) and fills these in with
  `describe_image.py` (generalized from the old `caption_image.py` — Task
  A6, since `caption` is script-authoritative for a PDF element now, per
  above):

  ```bash
  uv run --project "${CLAUDE_PLUGIN_ROOT}" python \
    "${CLAUDE_PLUGIN_ROOT}/tools/extract-images/scripts/describe_image.py" \
    --doc <doc-name> --page 2 --asset assets/page2_bitmap1.png \
    --description "A bar chart showing quarterly revenue." \
    [--data-table '[["Q1", 10], ["Q2", 14]]'] \
    [--mermaid 'flowchart TD
  A --> B']
  ```

  - `--fields <file>` (optional) reads any of `description`,
    `data_table` (an array), `mermaid`, `caption` and `figure_text` from a
    JSON object, so text with line breaks needs no multi-line argument. A
    flag given on the command line wins; an unknown key exits 1.
  - `--description` is always given, for any figure.
  - `--data-table` (optional) is a JSON array of rows — only for a
    chart-like figure; it's parsed and stored as a structure, not kept as a
    raw string.
  - `--mermaid` (optional) is only for a diagram/flowchart the agent can
    faithfully reconstruct — validated the same way `mermaid_image.py`
    validates its own stdin-read source (must start with a recognized
    diagram keyword).
  - `--caption` still exists as a deprecated, warned-about alias. It
    stores the text with `"caption_source": "agent"`: assemble renders such
    a caption inside the interpretation markers, never as alt text, a
    `<figcaption>` or a ReqIF LONG-NAME, and `text_mode_grade.py`'s
    `bad_caption` ignores it.
  - `--figure-text` (optional, PDF vector-region elements only) lands a
    vision transcription — only used when the region's script-side
    `figure_text` (above) came back null/absent, i.e. the region had no
    text layer at all. Enforced, not just documented: `describe_image.py`
    refuses (exits 1) to overwrite an element that already has a non-empty
    `figure_text`, since that precondition is deterministic and
    code-checkable, unlike the other agent-judgment fields.
  - `--no-visible-text` (Task A9 fix round 1) sets `"no_visible_text":
    true`: the agent checked the render and the image has no printed
    caption and no visible text. It is refused (exit 1) when the element
    has a caption or figure_text, or together with `--caption`/
    `--figure-text`. It works for every input format. It is not rendered in the output; the description
    already renders inside the interpretation markers.

  `mermaid_image.py` (below) still exists standalone too, for a
  stdin-based, `describe_image.py`-independent call.

- For a diagram/flowchart the agent can faithfully reconstruct, it can
  alternatively set `mermaid` on its own via `mermaid_image.py` — same
  effect as `describe_image.py`'s `--mermaid`, useful when the agent wants
  to land the diagram separately from the description/data_table call:

  ```bash
  echo 'flowchart TD
    A --> B' | uv run --project "${CLAUDE_PLUGIN_ROOT}" python \
    "${CLAUDE_PLUGIN_ROOT}/tools/extract-images/scripts/mermaid_image.py" \
    --doc <doc-name> --page 2 --asset assets/page2_vector1.png
  ```

  Mermaid source is read from stdin (it's multi-line); the script rejects
  input that doesn't start with a recognized mermaid diagram keyword.
