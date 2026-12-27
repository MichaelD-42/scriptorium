# Grade Output

This is where the loop closes. Elastic Loop Engineering's rule: a grader
must sit **outside** the run that produced the work, or you get automated
self-congratulation. That's why grading is its own agent role (`grader`),
never the `extractor` grading its own output.

Three steps:

1. **Gates** (`gates.py`) — deterministic, structural, hard backpressure.
   Runs **once per document** (not per page batch). If gates fail, the
   rubric doesn't matter — fix the structural problem and re-run gates.
2. **Rubric** — for formats with a rendered page (`pdf`, `pptx`, `image`), qualitative
   product backpressure applied by one or more `grader` subagents (`rubric.md`),
   each covering a page batch **in parallel**, looking at each rendered PNG
   and judging the assembled output against it — not a script. Each batch
   writes one shard per page it graded (`write_grade_shard.py`), never a
   whole-document report. For formats with **no** rendered page (`docx`,
   `xlsx`, `html`), there's no pixel ground truth to judge against, so this
   step is instead one deterministic script (`text_mode_grade.py`, see
   `text-rubric.md`) that writes the same per-page shards itself — no
   subagent spawned at all for this step.
3. **Merge** (`merge_grades.py`) — deterministic, combines the gates result
   and every batch's grade shards into the final report. No judgment left
   to make at this point, so this is a script the orchestrator runs itself,
   not another agent call.

## How

```bash
# once per document, before dispatching graders
uv run --project "${CLAUDE_PLUGIN_ROOT}" python \
  "${CLAUDE_PLUGIN_ROOT}/tools/grade-output/scripts/gates.py" --doc <doc-name> [--format md|html|okf|md-tree|jsonl|reqif|reqifz]

# inside each grader subagent, per page it graded — see rubric.md
uv run --project "${CLAUDE_PLUGIN_ROOT}" python \
  "${CLAUDE_PLUGIN_ROOT}/tools/grade-output/scripts/write_grade_shard.py" \
  --doc <doc-name> --page <n> --issues dropped_text --reason "<what is wrong, specifically>"

# OR, for a no-rendered-page format (docx/xlsx/html) — note this does NOT
# apply to image, which is a rendered-page format like pdf/pptx: one script call
# replaces every grader subagent for this document — see text-rubric.md
uv run --project "${CLAUDE_PLUGIN_ROOT}" python \
  "${CLAUDE_PLUGIN_ROOT}/tools/grade-output/scripts/text_mode_grade.py" --doc <doc-name>

# once per document, after every grader batch has finished
uv run --project "${CLAUDE_PLUGIN_ROOT}" python \
  "${CLAUDE_PLUGIN_ROOT}/tools/grade-output/scripts/merge_grades.py" --doc <doc-name> --attempt <n>
```

`gates.py` writes `work/<doc>/gates-report.json` and prints only a summary
(`passed`, each failed check with its pages, the warning count), so the
orchestrator never reads the full report. `merge_grades.py` writes
the final `output/<doc>/grade-report.json` — read that one file for the
pass/fail decision. It exits 1, writing nothing, when a page in
`elements.json` has no grade shard.

## Gate checks

| check | fails when |
|---|---|
| `no_empty_pages` | a page has zero elements (a page whose merged shard has `"skipped": "toc"` or `"skipped": "blank"` — a printed TOC page, or a page with nothing but furniture, see `pdf-triage`/`extract-text` — is exempt: zero elements there is expected, not a failure) |
| `image_refs_resolve` | an `image` element's `asset` path doesn't exist on disk |
| `ocr_confidence_floor` | a tier-`ocr` page's `ocr_confidence` < 0.5 (its `pages` go to `vision` on retry) |
| `output_file_exists` | the assembled output is missing or near-empty (format-aware: single file for `md`/`html`, `index.md` + section files for `okf`, `index.md` whose links all resolve to files for `md-tree` (any `--split-depth`), every line valid JSON for `jsonl`) |
| `furniture_absent` | a heading/paragraph/list_item, table cell, image `figure_text` or `caption`, or a whole line of the `.md`/`.html` files under `output/<doc>/`, has a furniture key (`lib/furniture.py`'s `furniture_key`: whitespace removed, digit runs as `#`) equal to a `triage.json` furniture `line_patterns` entry; or a `table` element's bbox matches a `frame_tables` entry (3pt). An element with a bbox matches any pattern only when its bbox is in the furniture band (`lib/furniture.py`'s `band_limits`: the top/bottom 12% of the page, or exactly the area outside `furniture.content_rect` when triage found one) of its PDF page; an element without a bbox (OCR, vision) matches a letter-bearing pattern anywhere (follow-up R14), and so does each line of the `figure_text` of an image that reaches into the band, as a `figure_text` line has no position of its own. An output line is flagged only when its pattern is a whole line at least max(3, 10% of the body pages) times in one output (a single-file md/html, or one split bundle). A digit-only pattern (no letters, e.g. `#` for a bare page-number footer) is not checked in the output files. Passes trivially with no furniture. Furniture images are not checked: no element records its source xref |
| `toc_headings_match` | a `toc.json` entry has no `heading` with the same normalized text (`lib/toc.py`'s `normalize_toc_text`) within ±1 page, or the heading's level differs from the entry's `level`; or a heading that starts with a section number has a level other than the number's dot depth (`number_level_mismatch`, depth 6 or less); or a heading matches no entry (except the ones extract-text makes below the TOC: a numbered heading at its dot depth under a matched entry's number, and a heading marked `sub_heading`); or `toc.json`'s `unparsed` list (TOC dot-leader lines and numbered lines that gave no entry) is not empty while another of these problems is found or there is no entry. When the unparsed lines are the only problem, the check passes and a `toc_unparsed_lines` warning lists them. Passes trivially when `toc.json` has no entries and no unparsed lines |
| `text_layer_coverage` | (pdf) a `text`-tier page's text layer has at least 3 words (letters only, 4+ characters; furniture bands and side-margin lines left out) that are not in the output of that page, counted per word (a word lost on the page is missing even when it occurs nearby; for a page-break join, an element's words count for every page in its `pages`, and a neighbour page's output words beyond its own text layer count too), and they are at least 5% of the page's words. Its `pages` go to `vision` on retry, the missing words in the `detail` as reason |
| `figures_complete` | (skipped with `--no-describe`) an `image` element has no non-empty `caption`, no non-empty `figure_text` and no `no_visible_text: true` flag (`describe_image.py --no-visible-text`; counts for every input format), or no non-empty `description` |
| `pptx_figures_covered` | (pptx only) a figure in `pptx-triage`'s census (`triage.json` `pages[].figure_shapes`: pictures showing on at least 0.5% of the slide, embedded objects, charts, SmartArt, drawn top-level groups, picture-filled shapes; hidden and degenerate shapes left out) has no `image` or `table` element whose `source_shape_id` is its id or the id of a group that contains it. On a `vision`-tier page it passes when the page has at least as many image and table elements as census shapes. Its `uncovered` list holds `{page, shape_id, kind}`. A failure goes to a human: the extract script is deterministic, so a retry would not add the figure |

The three Task A9 checks also carry a `pages` list (the pages to act on)
and structured details: `offenders` (`furniture_absent`); `missing`,
`page_mismatch`, `level_mismatch`, `number_level_mismatch`, `extra`, `unparsed` (`toc_headings_match`);
`incomplete` (`figures_complete`). `commands/extract.md`'s Decide step
reads them: `figures_complete` sets `recheck_images` on its pages;
`furniture_absent`/`toc_headings_match` send the document to a human.

`figures_complete` depends on order: the extractor agent writes
`description` (and `figure_text` or the `no_visible_text` flag when the
scripts found no caption and no figure_text) with `describe_image.py` in `commands/extract.md` step 2, and
`gates.py` runs in step 3. Run straight after the extract scripts, with
no describe step, the check fails on purpose.

`gates-report.json` also carries a top-level `warnings` list (Task A5b),
separate from `checks` — see below.

## `large_region_excluded` (warning, not a gate)

For a PDF, `gates.py` also checks every page's `excluded_regions` (written
by `extract-images`, see its README.md) and, for any entry whose `reason` is
`furniture_band` or `table_overlap` (never `frame_drawing`/
`repeated_drawing`/`tiny`/`text_box`/`grid_table`/`table_in_figure`/`invisible_drawing`/`bitmap_panel`/`figure_labels` — those are expected/benign; an
`invisible_drawing` draws nothing, a `bitmap_panel` drawing is part of its panel's figure; a
`text_box` keeps its text as body text, and a `grid_table` is a chart's grid
whose cluster became the image, as is a `table_in_figure`) AND whose bbox
covers more than 20% of its page,
appends a `{"name": "large_region_excluded", "page": ..., "bbox": ...,
"reason": ..., "area_fraction": ..., "detail": ...}` entry to
`gates-report.json`'s top-level `warnings` list.

This is deliberately a **warning**, not one of the `checks` above, so it
never flips `passed` to `false` on its own: a large excluded region is very
often a *correct* exclusion (an oversized real table, say), and a hard
gate would force an escalation every time one legitimately occurs. The
point is visibility, not blocking, and visibility is wired through the rest
of the pipeline (Task A5b fix round 1):

- The `grader` subagent (`agents/grader.md`) reads `gates-report.json`'s
  `warnings` for its own batch's pages, looks at the flagged region on the
  rendered PNG, and — only when it's actually a real figure, a judgment
  call gates.py can't make on its own — tags that page `missing_image`
  when it writes its grade shard. A large excluded region that turns out
  to be a correctly-dropped table, say, gets no tag; the warning stays
  informational.
- `merge_grades.py` lifts the same `warnings` list to the top level of
  `output/<doc>/grade-report.json` (alongside `overall_passed`), not just
  nested under `gates`.
- `commands/extract.md`'s Decide step records a non-empty `warnings` list
  in the document's `runs/state.json` queue entry and reports it to the
  human in the loop summary, regardless of `overall_passed` — a warning is
  never silently dropped even when everything else passes.

## `toc_unparsed_lines` (warning, not a gate)

When `toc_headings_match` passes but `toc.json`'s `unparsed` list is not
empty (every TOC entry matched a heading, at the right page and level, and
no heading is extra), `gates.py` appends `{"name": "toc_unparsed_lines",
"page": null, "lines": [...], "detail": ...}` instead of failing the check,
so a few stray lines do not send the document to a human. It has no page
(`toc.json` does not record which TOC page a line came from), so no grader
batch picks it up; the loop summary reports it.

## `hidden_text` (warning, not a gate)

`gates.py` appends a `{"name": "hidden_text", "page": ..., "rows": ...,
"detail": ...}` entry for every page `merge.py` added hidden text to
(`lib/hidden_text.py`): the PDF carries text the page never draws, and the
output keeps it as a marked blockquote. `text_layer_coverage` and
`no_empty_pages` leave hidden elements out: the clipped text layer they
compare against has none of it, and a page whose only elements are hidden
is still empty.

## `orphan_figure_caption` (warning, not a gate)

`gates.py` also appends a `{"name": "orphan_figure_caption", "page": ...,
"caption": ..., "detail": ...}` entry to the same top-level `warnings` list
for every `paragraph` whose text is a figure caption, when no `image`
element on the same page or on the next page has that text as its
`caption`. A figure caption is a line that matches `lib/figures.py`'s
`CAPTION_PATTERN` in its "Figure n" or "Fig. n" form (`is_figure_caption`);
"Table n" captions belong to tables and never warn. It runs for every input
format.

`extract-images` claims each caption line for the image it belongs to, and
`extract-text` then leaves the line out of the body. A caption left as a
paragraph, with no image claiming it, means its figure was probably lost:
removed as page furniture, kept as a text box, or never detected. The
warning backs up both of those filters.

It is wired exactly like `large_region_excluded`: it never flips `passed`;
the `grader` subagent looks for the caption on the rendered PNG and tags the
page `missing_image` only when a real figure next to it has no image in the
output (a list-of-figures entry or a sentence that starts with "Figure 3"
gets no tag); `merge_grades.py` lifts it to `grade-report.json`; and
`commands/extract.md`'s Decide step records it and reports it to the human.

## `figure_without_image` (warning, not a gate)

`gates.py` appends a `{"name": "figure_without_image", "page": ...,
"bbox": ..., "detail": ...}` entry to the same `warnings` list for every
`figure_labels` excluded region that no `image` element overlaps: a
cluster of small-font label lines with no drawing or bitmap that
`extract-images` found. Its figure may be missing from the output. It is
wired exactly like `large_region_excluded`: it never flips `passed`, and
the `grader` subagent tags the page `missing_image` only when the render
shows a real figure there.

## `table_as_figure` (warning, not a gate)

`gates.py` also appends a `{"name": "table_as_figure", "page": ...,
"detail": ...}` entry to the same `warnings` list when a table may have
become an image:

- a `grid_table` excluded region with `filled_cells` above 0 (the entry
  also has `bbox` and `filled_cells`): its table had text, and that text is
  now only the image's `figure_text`;
- an `image` element whose `caption` is a "Table n" caption (the entry has
  `caption`).

`extract-images` makes a table a `grid_table` only with chart evidence (a
data series across the cells, or almost no text in them), so the warning is
often a correct chart. It is wired exactly like `large_region_excluded`: it
never flips `passed`; the `grader` subagent looks at the page and tags it
`table_corruption` only when a real table became an image;
`merge_grades.py` lifts it to `grade-report.json`; and
`commands/extract.md`'s Decide step records it and reports it to the human.

## Notes for the calling agent

- A rubric verdict of "pass" cannot rescue a failed gate — gates are the
  floor, not one more opinion.
- Read `gates-report.json`'s `warnings` list (or `grade-report.json`'s
  top-level copy, once merge_grades.py has run) alongside `checks` — a
  passing `checks` result with a non-empty `warnings` list still deserves a
  look before calling the extraction done.
- Don't grade your own extraction output in the same turn you produced it;
  that's exactly the self-congratulation failure mode this design avoids.
- Each `grader` batch only ever writes shards for **its own** pages — never
  read or touch another batch's shard, so parallel graders don't race.
