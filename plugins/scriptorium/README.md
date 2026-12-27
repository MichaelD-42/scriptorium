# scriptorium

Elastic-loop document extraction team. See the repo root `README.md` for
setup and how to run the example.

For the full architecture — the two-level agent tree, the queue loop,
context-rot prevention, and the escalation ladder — see
[`docs/architecture.md`](../../docs/architecture.md). For the tools,
scripts, and file/shard schemas that implement it, see
[`docs/tooling.md`](../../docs/tooling.md).

In short: an `orchestrator` (this plugin's `/scriptorium:extract` command)
triages a document page-by-page, then spawns `extractor` and `grader`
subagents in parallel over page batches — cheap deterministic extraction
first, with local OCR and Claude vision escalated to only where needed, and
an independent grader deciding pass/retry/escalate. Extraction is
format-agnostic at the agent level; only the *tools* are format-specific.
PDF, PowerPoint (`.pptx`), Word (`.docx`), Excel (`.xlsx`), HTML (`.html`),
and standalone images (`.png`/`.jpg`/`.jpeg`/`.webp`/`.tiff`) are
implemented today.

## 0.9.9

- PDF text that a clip path keeps off the page (a slide exported with part
  of its content cut off) is kept: `merge.py` appends it after the page's
  content, every tier, as a blockquote headed "In the PDF's text layer,
  not shown on the page:". The grader treats it as correct by design;
  gates warn `hidden_text` and leave it out of coverage and empty-page
  checks. Pre-analysis lists the `hidden_text` quirk.

## 0.9.8

- Auto-accept also covers the two gates that lose no content and that no
  tier changes: `toc_headings_match` and `furniture_absent`. A document
  failing only those, with page defects inside the rule and the score
  at the threshold, is accepted and recorded. Every other failed gate
  still goes to a person.

## 0.9.7

- **Fix**: an outline entry whose title is printed nowhere in the
  document is no TOC entry. A slide deck exported to PDF gets an outline
  of made-up labels (a body root, "Slide 1"); `toc_headings_match` no
  longer fails the deck on them.
- At the end of a run, needs-human documents are asked about again after
  a re-run that ends needs-human again, never ended silently.

## 0.9.6

- Auto-accept covers more: once no retry is left that could change a
  document, it is accepted and recorded when every flawed page is
  image-only or has only defects that lose no content (text shown twice,
  an element in the wrong place, a page-break split, a caption), the
  gates pass and the score meets the threshold. Dropped or invented
  text, table defects, heading levels and missing figures still go to a
  person.
- The grader marks a copy of body text in an image's figure text,
  blockquote or caption as image-only.

## 0.9.5

- A document left with only image defects is accepted by scriptorium:
  the grader marks such a page `--image-only` (a misplaced or decorative
  image, a caption or description; no text or table cell affected), and
  when every gate passed, the score meets the threshold and every flawed
  page is image-only, `state.py decide` sets `passed` with an `accepted`
  record (who, decision, reason, pages, defects) instead of
  `needs-human`. A text, table or missing-figure defect still goes to a
  person.

## 0.9.4

- **Fix**: a blank span at the end of a line (Word's paragraph mark,
  often larger) no longer sets the line's size, so bold keywords and
  formula lines at body size are no longer sub-headings. Pages with them
  stay at the text tier instead of escalating to vision.
- **Fix**: a table row cut by a page break is joined back into the cells
  above it when its first cell is empty and its text continues in lower
  case.

## 0.9.3

- **Fix**: coloured highlights behind words of body text (a requirement
  tool's attribute lines) are no longer cropped as figures; the text stays
  body text. Pre-analysis lists them as the `text_highlight` quirk.
- **Fix**: a TOC page whose entries lost their page numbers (a broken
  Word field), and a last TOC page holding one entry under the running
  header, are TOC pages: no stray TOC heading, no empty page.
- `describe_image.py --fields <file>` takes text with line breaks from a
  JSON file. The extractor writes scratch files under `work/<doc>/tmp/`
  and runs one command per call; the grader skips the gates report in
  wave 1 and knows where the assets are; the fixer's test command needs
  no `cd`.
- At the end of a run, needs-human documents get one question each, in
  one call: accept, or re-run named pages, with a hint under "Other".

## 0.9.2

- **Fix**: a linked picture in a pptx slide no longer stops the slide's
  extraction; it is cropped from the slide PDF.
- **Fix**: a deck whose template keeps the slide title in a body
  placeholder gets one heading per slide.
- **Fix**: md-tree numbers a pptx slide's folder by its slide number, not
  by a number at the start of its title.

## 0.9.1

- **Fix**: the fixer trigger counts one tag's pages across grader
  batches, and every document and retry gets the lessons file.
- **Fix**: the overlay gate refuses files outside the copied folders,
  checks protected files in both copies against the plugin, and protects
  the score, the paths, the shard comparison and the merge rules.
  `assemble-output` is no longer patchable; merge and assemble always run
  from the plugin.
- `overlay.py root` prints the scripts root, so it survives a compacted
  context. `--lessons` takes the ids as separate arguments.
- `state.py init` with no open document starts a new run: it deletes the
  last run's lessons and overlay copies (patch diffs stay). `overlay.py
  init` starts the overlay again after a plugin upgrade.
- A crashed gate rejects the patch with a reason. The report says when a
  patch's extraction eval was skipped. The gate's related tests match
  whole module names and stop at the first failure.

## 0.9.0

The loop learns during a run: a script defect found on the first pages
is fixed once, and the rest of the document no longer has it.

- **Risk-first waves**: PDF triage gives each page risk signals (bold
  labels at body size, ruled tables, dense drawings, OCR tier, bitmaps,
  pre-analysis quirks). On the first attempt, the riskiest pages are
  extracted and graded first (`plan.py --wave`).
- **Lessons**: graders and extractors write each new defect as a lesson
  (`lessons.py`), and every later agent of the run reads them. A grader
  still tags a defect a lesson names. Lessons stay in `runs/`.
- **Fixer and overlay**: when one document's lessons with one tag span 3
  or more pages, one of them text-tier, a
  `fixer` agent patches the extraction scripts in the run's copy
  (`overlay.py`). The patch is used only if protected files and the
  plugin are unchanged, the tests pass, the extraction eval holds and no
  passed page changes. Accepted patches are kept as diffs for a person
  to port.
- **`state.py reopen --pages`** sends pages of a finished document back
  through the loop; retries rerun text-tier pages that a reopen names.
- `lib/shard_compare.py` compares two shard folders on the fields the
  scripts write.

## 0.8.11

Contents pages and running headers no longer come out as headings.

- **Contents without dot leaders**: a contents page that sets number,
  title and page number as separate pieces on one row, with a spaced
  leader (". . .") or only a wide gap before the page number, is found
  as a contents page and parsed. Before, it was read as body text, and
  each of its rows came out as a heading.
- **Long contents**: a contents run that starts near the front goes on
  past the front-of-document bound (20 pages) until it ends.
- **Deep headings at body size**: a numbered heading deeper than the
  contents lists counts as body size when its font size rounds to the
  body size (9.97 pt over 10 pt). Before, it was dropped as too small.
- **Running header of a one-page section**: a header line above the
  header rule that names the current section is furniture even when it
  is on one page only, if it sits at the y of a running header found on
  other pages. Before, it needed 2 pages and came out as a heading.

## 0.8.10

Paragraphs across a page break.

- **German beside English**: where both columns run over a page break,
  each column goes on in its own column on the next page, so the German
  paragraph and the English one are each joined. Before, the English
  column's end met the German continuation and nothing was joined.
- **Hanging indents**: a numbered rule set with a hanging indent ("§3.4"
  at the margin, its wrapped lines further right) is joined with its
  continuation on the next page, which starts at the wrapped lines' x.
  extract-text records that x as the paragraph's `text_x`.
- **Footer page number on the outer side**: a footer that prints the page
  number left on even pages and right on odd ones ("12 Title", "Title 13")
  is one footer pattern, so it is removed on every page. Its two forms
  were each on half the pages, below the threshold, and the footer
  blocked the page-break join.

## 0.8.9

German beside English, again.

- **A short translation column**: where the English column holds only
  short lines ("Remark: ..."), the German text beside it is read as a
  column again. The column split was put halfway across the items, too far
  left of the English column, so the German paragraphs seemed to cross
  both columns and the page was read row by row. The split is now the left
  edge of the right column (the item edge near the middle that the fewest
  items cross), where few items cross it; a German line may run a little
  past it.
- **Formulas and charts are no columns**: a band needs two wide items side
  by side, so the pieces of a displayed formula or a chart's labels keep
  their order.
- **Margin icons**: a block that decodes to nothing no longer falls between
  a list item and its wrapped line on a page with columns.

## 0.8.8

- **TOC match across quote styles and symbol glyphs**: a heading printed
  with typographic quotes („...“) matches its TOC entry printed with
  straight ones, and a symbol font's arrow (a private-use code on one
  side, "→" on the other) no longer breaks the match. Both extract-text's
  TOC lookup and the `toc_headings_match` gate use this match, so such a
  heading is found and no longer reported missing.

## 0.8.7

Fixes for regressions in 0.8.6.

- **Labels under a bullet**: a label set flush right below a bullet (a
  requirement ID) is its own paragraph again. 0.8.6 joined it to the
  bullet as a wrapped line; now a block below a bullet wraps it only where
  it starts within a hanging indent of the marker.
- **Numbered headings**: only a dotted number with a title (`2.1 Title`)
  makes a heading by its number, with or without a TOC. A footer, table
  cell or formula opening with a bare number ("7 Garden plan") was an H1,
  and a bold number alone on its row was split off its title as a
  heading of its own. A bold `2.1.3 Title` row at body size, in a
  document with a TOC that does not list it, is now a sub-heading at its
  number's depth, also where PyMuPDF set it in one block with its body.
- **Translated headings**: a heading in the English column beside a
  German heading takes the German heading's level. 0.8.6 left it at the
  deepest level. A block set half a line higher than its twin still pairs
  with it.
- **Table pictures**: a bitmap of a table is dropped only when every word
  in it is in the table. A table read without its header row keeps the
  picture.

## 0.8.6

Bilingual pages, numbered headings without a TOC, figures by tables.

- **German beside English**: where a German column stands beside its
  English translation, each column is read whole, German first. The two
  were read row by row before, so the languages alternated item by item.
  A block in one language no longer continues into the other column, a
  bullet keeps a wrapped line that PyMuPDF set in a block of its own or on
  its own row, and a margin icon that decodes to nothing makes no empty
  paragraph.
- **Numbered headings without a TOC**: a plain numbered heading on one
  row, a little larger than the body, is a heading at its number's depth.
  A deeper one set like the body ("2.4.1.3 Title" under a found "2.4.1")
  is one too.
- **Double-spaced paragraphs**: a line half a line height below the one
  before is a wrapped line, so a double-spaced paragraph whose lines are
  separate blocks stays one paragraph.
- **Figure next to a table**: a figure whose drawings touch a table below
  it, or a chart set in a table cell, is a figure again; the cell keeps
  only its own text.
- **Table pictured twice**: a bitmap of a table that the page's body
  already holds as a table (a vision page transcribes it) is dropped at
  merge.

## 0.8.5

Table headers.

- **Header row open at its side**: a header row whose rules run to the
  table's edge, but whose outer side has no vertical rule, kept no cells
  there, and its group label became a loose paragraph above the table. Such
  a row is now closed at that side when the table's side rule goes on right
  above or below it, a vertical rule elsewhere spans it, and text lies in
  the open part. A chart's gridlines get no such side.
- **Dark spacer band**: a black band of 4 pt or less between a header and
  the first row was read as a text highlight and dropped, so the first data
  row merged into the header. A dark band that thin is now a rule.

## 0.8.4

Headings, furniture, lists and tables. Re-run triage: the furniture and
TOC changes are made there.

- **Headings inside a block**: a heading in any place of a text block (at
  its end, after the paragraph above it) is split off, not only one at the
  top. A first line that is a TOC entry is split off in any style. A
  chapter label line ("Chapter 3") and its title line give the TOC heading
  "3 Title". A numbered sub-heading the TOC does not list gets its number's
  dot depth as its level.
- **Heading levels by size**: sizes a rounding error apart (18.02 and
  17.98 pt) are one size, so one heading style gets one level.
- **TOC matching**: a heading hyphenated where it wraps ("Rain-" / "water")
  matches its TOC entry, and so does a heading with a pictograph after it.
  Parts labelled `A:` or `C.` are TOC entries of level 1. A date line is
  no section number, and a page footer on a TOC page is left out before
  parsing, so it no longer swallows or hides the entries after it.
- **Furniture**: a running header that names the current chapter (above a
  thin header rule on most pages) is furniture, also where the rule sits
  at another x on left and right pages. A footer on every page of one page
  size is furniture in a document of portrait and landscape pages; logos
  and other repeated drawings are counted per page size too. A footer line
  in a block that starts above the band is removed, and a table that holds
  only furniture lines (a footer laid out as a table) is no table. Figure
  text leaves out furniture lines a figure region reaches into.
- **Lists and joins**: the wrapped lines of an item printed "a) text" with
  a hanging indent stay in the item. A bold line with a plain trailing
  space counts as bold, so a bold label after a list item's last lines
  ends the item and a page-break join finds its continuation. A caption
  above a figure at the end of a page is not joined to the next page's
  text, and a bold caption is no sub-heading.
- **Tables across pages**: a continued table whose top rule is open over
  only some columns stays one table, so it is joined to the page before.
- **Bitmaps**: a bitmap 5 pt or thinner (a piece of a cell border or a
  shaded row) is no image, and one under 8 pt on a side does not make a
  shaded table row a panel. Text in a pictograph font (`marvosym`) is
  dropped.

## 0.8.3

Heading and body-size fixes.

- **Headings grouped with their body**: a TOC-listed heading that PyMuPDF
  put in one text block with the paragraph below it (a bold heading that
  wraps onto a second line, then the body) came out as a paragraph. The
  heading lines at the top of a block are now split off whenever they are
  a heading.
- **Body size ignores tables**: triage's `body_size` leaves out text inside
  tables. A document with more 6 pt table text than 12 pt prose got body
  size 6, so every 12 pt paragraph became a heading. A small-font table's
  cell text no longer counts as figure labels either, so such a table stays
  a table and is not taken into a figure next to it.
- **md-tree file names**: a file or folder name's slug is at most 60
  characters. A paragraph taken for a heading made a name over 255 bytes,
  and `assemble.py --format md-tree` stopped before writing `index.md`.
- **Missing images on docx/xlsx/html** go to a human at once: the
  format's extract script drops the same image on every retry.

## 0.8.2

Python support.

- **Python 3.12 and 3.14**: CI tests both; Python 3.11 is no longer
  supported (`requires-python = ">=3.12"`). uv fetches a matching Python
  on its own, so an install needs no action.
- **Fix** (Python 3.14): an `input/` file named only dots and an extension
  (`..pdf`) is reported as "not a usable document name" again. Python
  3.14's pathlib gives such a name no suffix, so `state.py init` skipped it
  without a word. Nothing was deleted either way.

## 0.8.1

PDF figure fix.

- **Figures in one piece**: a figure drawn from many small parts (tiny
  drawings, bitmaps, chart clusters) with labels in a smaller font than
  the body is one image, not crops plus loose label paragraphs and empty
  tables. The figure stops at body text, `[...]` marker lines, captions
  and numbered headings, so those stay in the text.
- **Captions without a number**: a one-line title directly below a figure
  ("Overview of the assembly") is its caption.
- **New warning** `figure_without_image`: a cluster of figure labels with
  no image found.

## 0.8.0

Extraction, gate and environment fixes.

- **Queue routing**: a human item no longer throws away the document's page
  retries. Retryable pages are retried first; the document goes to
  needs-human once nothing retryable is left.
- **pptx**: embedded worksheets, charts and SmartArt produce an element (a
  table from the visible worksheet range, else a crop of the rendered
  slide). A group that draws a figure becomes one image. Cropped pictures
  are exported cropped. Struck-through text is marked `~~…~~` (`<del>` in
  HTML). Footer, slide-number and date placeholders are furniture. Shapes
  in groups sort by their slide position; hidden shapes are skipped. New
  gate `pptx_figures_covered` checks every figure on a slide has an
  element.
- **Captions**: agents no longer write captions for any format; `caption`
  is the printed caption only. An older agent caption is marked
  `caption_source: "agent"` and shown as interpretation.
- **PDF tables**: fill-only rects (white label backgrounds, text
  highlights) no longer make phantom tables, rows or columns. A ruled
  header row takes the unruled rows below it. Table text is no longer
  duplicated as a paragraph, and text in an open cell is no longer
  dropped. A table that overhangs its frame or drifts a few points from
  its rules stays a table, not a chart.
- **PDF figures**: a diagram with a few small tables inside stays a figure.
  Figures stay inside the content frame. Small signature-like drawings and
  inline images are extracted.
- **Headings**: numbered headings deeper than the TOC, and bold or
  underlined sub-headings, are headings. Trailing-dot numbers (`4.1.1.`)
  are levelled by their dot depth.
- **Running headers** deeper than the 12% band are found from the drawn
  header box and removed, so page-break joins work again.
- **Gates**: title-block lines are no longer reported as unparsed TOC
  lines; unparsed lines alone are a warning. Text-layer coverage counts
  words per page.
- **Environment**: `soffice` and tesseract are found through
  `SCRIPTORIUM_SOFFICE`/`SCRIPTORIUM_TESSERACT`, PATH, or a Windows install
  under WSL. A missing `soffice` gives one clear message.
  `check_env.sh` installs behind a proxy, prints options that need no root
  and writes `runs/env.json`. `plan.py` flags image pages planned before the
  scripts ran.

## 0.7.1

Fixes from a repository audit.

- **HTML text**: inline markup no longer glues words together
  (`Hello <b>world</b>` came out as `Helloworld`), a `<br>` separates the
  words around it, and text held directly in a `<div>`, `<span>` or the
  `<body>` is extracted instead of dropped.
- **Text-mode grader** (docx, html): `dropped_text` now also fires when a
  word of the source is missing from the output, with the words read
  straight from the file rather than through the extractor's own block
  walk, so it catches what that walk skips. The shard's `reason` names the
  missing words. A docx whose text boxes were silently lost now goes to a
  human instead of passing.
- **docx images in tables** are extracted and counted (they were dropped
  and the grader did not see them either).
- **pptx groups**: pictures and text inside a group shape, and a filled
  picture placeholder, are extracted. A grouped picture used to be tagged
  `missing_image` on every attempt and end as needs-human.
- **Upper-case extensions** for docx, pptx, xlsx and html (`Report.DOCX`)
  are triaged and extracted; triage rejected them as unreadable.
- **`describe_image.py --data-table`** refuses anything but a JSON array
  of rows; a malformed table crashed `assemble.py` for the whole document.
- **Image-only retries** keep the page's body: an escalation for a figure
  problem (`missing_image`, `bad_caption`, `bad_mermaid`,
  `figures_complete`) records `body: false`, and the extractor redoes only
  the images instead of transcribing an `ocr`/`vision` page again.
- **HTML output** loads a pinned Mermaid (10.9.1) instead of the latest
  10.x.
- **Internal**: the body-size measure lives once, in `lib/fonts.py`
  (pdf-triage and extract-text each had a copy).

## 0.7.0

- **Graders tag, scripts score**: `write_grade_shard.py` no longer takes
  `--score`; a page's score is 1.0 minus 0.3 per distinct tag
  (`lib/grades.py`), the rule `text_mode_grade.py` already used. A grader
  can no longer soften a defect with a high number.
- **Blocking tags**: `missing_image` and the new `split_paragraph` now fail
  the document whatever the average, like the content tags.
  `grade-report.json`'s `content_issue_pages` is now `blocking_issue_pages`.
- **Paragraphs across pages**: an `ocr`/`vision` page has no bbox, so its
  paragraphs never joined across a page break. They now join when the next
  page continues in lowercase. The rubric grades a paragraph left split
  (`split_paragraph`, goes to a human: the join is a script rule) and no
  longer grades visual layout; a layout table is fine as long as its text
  is complete and in order.
- **`text_layer_coverage` gate** (pdf): every word of a `text`-tier page's
  text layer must be in the output. Dropped text on such a page is now
  found by a script, not by the grader; the page goes to `vision` with the
  missing words as reason.
- **Bitmap `figure_text` from Tesseract**: `extract_images.py --ocr-lang`
  keeps the lines Tesseract reads with confidence 80+ on every word
  (`figure_text_source: "ocr"`); the extractor may correct them.
- **`--no-describe`**: images get no description, mermaid or data table,
  so a text-layer document needs no extractor agent at all.
- **Pre-analysis** (pdf): before extraction, triage records the detection
  scopes (scans, bitmaps, data tables, furniture, TOC, text languages) and
  quirks, each with its measure: `layout_table` (now read as headings and
  paragraphs, not a table), `heading_in_block` (a heading sharing a
  block with its body is split off), `side_margin_text`,
  `garbled_text_layer`, `text_language` (passed to OCR, so a German scan or
  screenshot is no longer read as English). The KSEM guide's pages now come
  out of the scripts with tables 1.0 and headings 0.83 in the extraction
  eval, up from 0.0 and 0.17.
- **Findings** (`--findings <dir>`): a passed PDF's pages that failed at a
  script tier and passed at vision are saved as suggested corrections
  (`findings.py`), and the extraction eval scores every one of them.
- **Evals** (`evals/`, not run in CI): a committed grader calibration set
  (one synthetic document, nine injected defects, `/eval-grader`) and an
  LLM-free extraction eval against reference Markdown.
- **Output formats**: `md-tree` takes any `--split-depth` 1-6 (one file
  per chapter, section, subsection, ...; folders nest), with depth 2 byte
  for byte as before. New `jsonl`: one JSON object per element with its
  heading path and source pages, furniture left out. New plugin option
  **Default output format** for runs without `--format`. The `md-tree`
  gate now checks that every file `index.md` links exists.
- **C4 model**: the evals as a container with a developer actor and a
  `GraderEval` dynamic view; grader, gates, queue, image and merge
  descriptions match 0.7.0.

### Fixes

- **Retries**: a page a grader never reached no longer passes.
  `merge_grades.py` exits 1 naming pages with no grade shard, and `decide`
  deletes an escalated page's old shard, so a retry's new body cannot ride
  on the previous grade. When a gate and the grader both escalate one page,
  it keeps the higher tier instead of re-running the tier that failed.
- **Input**: `Scan.PDF`, `Photo.JPG` and other upper-case extensions are
  queued on Linux (they were skipped with a warning).
- **OCR**: one element per paragraph, not per printed line; figures keep
  their place among a scan's paragraphs. A language the package manager
  cannot install (no passwordless sudo) comes from the pinned, verified
  tessdata download instead of being dropped.
- **Output**: md-tree no longer overwrites a section that repeats another's
  number and title (it gets `-2`); okf and md-tree remove the previous
  attempt's files before writing; ReqIF stays valid XML when the text holds
  control characters; pptx line breaks no longer glue words together.
- **Orchestrator**: `gates.py` prints a summary (failed checks and their
  pages), not its full report; a failed `uv sync` in `check_env` is fatal
  (exit 1). Page PNGs are written atomically, so a parallel agent never
  reads a half-written one.
- **Removed**: the `page_count_match` gate (it compared a number with
  itself) and `ocr.py --backend` (Tesseract is the only backend).

## 0.6.2


- **Cost per document**: each attempt records what the session spent,
  measured with `ccusage` (optional, on `PATH`); the run report shows each
  document's total. See `tools/queue-state/README.md`.
- **Fix**: a retry opened no attempt record, because the orchestrator loops
  back to extraction without `next`, so the report showed only attempt 0's
  time. `decide` now opens the next attempt when it returns `retrying`.
- **Fix**: the `ocr_languages` option (`/plugin` → configure `scriptorium`)
  was never passed to `ensure_language.py`, so a German scan was OCR'd as
  English. The orchestrator now passes it as `--extra`; entries that are
  not tesseract codes are dropped with a warning.
- **Fix**: a language pack that only exists in scriptorium's own tessdata
  dir (`~/.cache/scriptorium/tessdata`) counted as installed, but on a
  machine with a package manager tesseract was never pointed there, so it
  OCR'd in English. `ensure_language.py` now returns `tessdata_prefix`
  whenever a wanted pack lives only there.
- **Fix**: `state.py init` crashed when `input/` did not exist. It now
  creates the folder, and exits 1 with an `error:` line if it cannot.
- **README**: rewritten for humans and agents: install and system tools
  first, full flag reference, where results and the run report land.

## 0.6.1

- **Fix**: a blank PDF page, or one with only the header and footer, sent
  the document to a human (`no_empty_pages`). Triage now keeps a fully
  blank page off OCR, and `extract-text` marks such pages
  `skipped: "blank"`.
- **Fix**: a content issue on a text-layer PDF page now goes to `vision`,
  not `ocr`. Tesseract writes only paragraphs, so the retry lost the
  page's tables and headings.
- **Fix**: `write_vision_page.py` refuses elements `assemble.py` cannot
  render (e.g. a heading without `level` crashed assembly), and the
  extractor prompt lists the heading, list and table shapes.
- **Fix**: `write_grade_shard.py` refuses a score outside 0-1; a
  percentage would have passed the document.
- **Fix**: a failed document-level gate goes to a human at once with its
  detail, instead of burning retries and ending as "still failing after N
  attempts". A low OCR-confidence page is retried at `vision`.
- `init` with a different `--format` updates open documents and warns
  about finished ones instead of silently ignoring the flag.
- **Fix (lost figures)**: on a two-page document every image counted as a
  repeated "furniture" image (one page is 50%), and a screenshot reused on
  every page of a bilingual guide did too. A furniture image now sits in
  the header/footer band or covers most of the page, on at least 2 pages.
- **Fix**: a screenshot printed as a mosaic of bitmap crops on a tinted
  panel (with number badges on top) is one figure, the rendered panel,
  instead of one figure per crop; a "table" read from a screenshot's text
  layer is dropped.
- **Headings without a TOC**: a title at 1.5x body size or more is a
  heading in any weight, and a short one-line subheading in an accent
  colour and a heavy weight (e.g. Helvetica Neue Medium) is one too.
- **Fix**: a layout table's screenshot cell no longer repeats the
  screenshot's text.
- **Grading**: a caption is only the line printed outside a figure; text
  inside a figure is never a caption, so a gap in `figure_text` is no
  longer tagged `bad_caption`.
- **Run report**: totals for furniture graphics, images, charts and
  tables; per document a contents list (the TOC, else the headings) and
  the same counts per page.
  The report lists the scriptorium, Python, PyMuPDF, pdfplumber, Tesseract
  and LibreOffice versions.
- **Furniture graphics once**: page 1's logo and colour boxes in the
  header/footer band appear once, at the top of the output, instead of not
  at all.
- **Side-margin furniture**: text rotated up the left or right page margin
  (document number, "Aktuelle Informationen ...") is dropped as furniture,
  even when it differs per page.
- **Fix**: a paragraph set in two side-by-side columns is read left column
  first, wraps at each column's own edge, and is one paragraph when the
  left column ends mid-sentence.

## 0.6.0

- **No skills**: the plugin registers no Claude Code skills, so nothing
  of it shows up in the skill list of every session. `skills/` is now
  `tools/`; each folder keeps its `scripts/` and has a `README.md` in
  place of `SKILL.md`. `/scriptorium:extract` is still the one entry
  point. The `extractor` and `grader` prompts list the exact commands
  they run and no longer preload about 40 KB and 14 KB of skill text at
  every spawn; they read a tool's README only when they need it.

## 0.5.2

- **Fix (data loss)**: an input named `...pdf` or `..pdf` made
  `state.py init` delete the project folder or all of `work/` and
  `output/`. Such names are now skipped with a warning.
- **Fix (macOS)**: an input with an upper-case extension (`Report.PDF`)
  is queued again; 0.5.1 skipped it.
- `init` hashes inputs in chunks instead of reading each file into memory.

## 0.5.1

- **Run report**: when the queue is empty, `output/report.html` sums up the
  run (documents, passed, needs a human, pages, attempts, extraction time)
  and shows each document's attempts with durations and escalation
  reasons, failed gates, warnings and per-page grades. Attempt timing is
  recorded in `runs/state.json`.
- **Security**: an HTML input's `<img>` is read only from inside the HTML
  file's own folder and only if it is an image; before, any local file
  could be copied into the output.
- **Reruns start clean**: a new or changed input file deletes the
  document's old `work/` and `output/`, so old OCR/vision text can no
  longer override the new extraction, and a replaced file is queued again.
- **Fixes**: repeated heading text at two levels no longer fails a correct
  docx/html document; parallel graders converting one pptx no longer share
  a LibreOffice profile or read a half-written PDF; with two inputs of one
  name the queue uses the file the scripts read.
- **Cleanup**: one grouping helper in PDF triage (identical output), four
  unused functions removed.

## 0.5.0

- **Work-sized batches**: the orchestrator runs the deterministic extract
  scripts itself and spawns an extractor only for pages that need judgment
  (OCR/vision bodies, undescribed images). Batches are sized by estimated
  turns against each agent's `maxTurns` instead of a fixed `--batch-size`
  (now an optional cap); grader batches are weighted by figure count.
- **Scripted queue** (`queue-state`): `state.py` owns `runs/state.json` and
  the pass / retry / needs-human rules; a failure with nothing page-level to
  retry goes to a human instead of burning attempts. Grade shards keep the
  grader's `--reason`, which the next extractor receives verbatim.
- **Stricter pass rule**: any page tagged with a content issue (dropped,
  hallucinated, duplicated or misordered text, wrong heading level, broken
  table) fails the document, whatever the average score.
- **Preflight in triage**: unreadable, password-protected, empty or damaged
  inputs (every format) and multi-page TIFFs are rejected with a one-line
  reason. A PDF page with a garbled text layer or a stamped scan starts at
  OCR.
- **Fixes**: a header line on a one-page PDF is no longer dropped as page
  furniture. PDF triage is up to 2.4x faster and prints a compact summary.
- **Docs and tests**: a Structurizr C4 model (`docs/c4/workspace.dsl`);
  acceptance tests that drive the whole queue loop; coverage now measures
  the scripts tests run as subprocesses (95%).

## 0.4.5

- **Faster PDF extraction**: table detection no longer reopens the PDF for
  every page, which made `extract-text` and `extract-images` quadratic in
  page count. On a 207-page PDF, `extract_text` drops from 14 s to 3.4 s
  and `extract_images` from 5.2 s to 1.6 s, with identical output.

## 0.4.4

Line breaks the R28 rule still missed or added, from the golden-document
run of 2026-10-06 (follow-up R29):

- **Bold label lines**: a whole bold line after a plain line (or the
  reverse) is its own paragraph ("… 0,6 V" / "Verification method").
- **List-item lines**: a line that starts a list item ("1. …", "- …",
  "– …") is a new paragraph after a line that ends a sentence (also before
  a closing bracket: "etc.)") or leaves room for the marker.
- **Inline bullets**: an item printed inline with its bullet and no hanging
  indent no longer absorbs the paragraph after the list.
- **Line-end hyphens**: "10-" + "second" joins as "10-second", not
  "10- second".
- **Paragraphs split into blocks**: a paragraph that PyMuPDF splits into one
  block per line is joined again when the line before is full and the gap
  is a line gap.
- **List indent**: a run of list items is indented relative to its first
  item, so a list that starts at level 3 is no longer a Markdown code block.

## 0.4.3

- **Explicit line breaks** (R28): a line the source broke on purpose (it
  ends a sentence, or is a short line, and the next word would have fit)
  ends its paragraph, instead of being joined like wrapped text.
- **Taller bullet glyphs** (R28): a bullet drawn in a larger font than its
  text is paired with the text by their common baseline.

## 0.4.2

Second round of fixes from the golden-document run (follow-ups R23–R27):

- **Label/value rows**: a block made of two-column header rows ("HWC
  requirement | REQ …", "ASIL Value: | To Be Selected") and a body is split
  into one paragraph per row, so a downstream tagger finds the label's
  value.
- **Stray marks**: a non-Latin combining mark after Latin text (a font's
  space-like glyph mapped to U+0BD7) is dropped or becomes a space.
- **Table captions**: a caption line that shares a text block with the
  table's header cells is kept.
- **List continuation**: a block that opens with the previous bullet's
  last line and then starts a new bullet is read as list content.
- **Figure text**: `render_region.py` renders one figure at a high dpi for
  reading small labels, and `describe_image.py` refuses a `--figure-text`
  that holds a legibility note instead of a transcription.

## 0.4.1

Fixes from the first golden-document run (follow-ups R18–R22):

- **Glyph decoding**: Symbol-font text ("£" for "≤", "W" for "Ω") and the
  Calibri "ti"/"tt"/"ft" ligature glyphs are decoded in body text, table
  cells, captions, figure text and the TOC match. Table cell text is read
  from PyMuPDF by visual line, so subscripts and footnote markers stay in
  place ("Us (V)", "LW 1)").
- **Invisible drawings**: a white, unstroked rectangle behind body text is
  no longer taken for a figure (`invisible_drawing` excluded region).
- **Open table rows**: a continued table keeps the first row on its new
  page when that row has no top rule.
- **Tables across page breaks** are joined into one table, a repeated
  header is dropped, and a join can span several pages.
- **Captions and labels**: a caption that wraps keeps its second line, and
  short labels just outside a figure go into its figure text and crop.

## 0.4.0

PDF extraction quality, for documents with running headers/footers, a
printed or outline table of contents, and figures on otherwise text-heavy
pages:

- **Page furniture** (running headers/footers, doc-number/revision/page
  blocks, a repeated frame border or logo) is detected once per document
  and removed from extracted text, tables, and images.
- **Headings** are classified from the document's table of contents
  (outline or printed) when one exists, instead of font-size heuristics
  alone; levels are no longer capped at 3.
- **List items** (bulleted and enumerated) are recognized as their own
  element type, with nesting level and cross-page-break paragraph joins.
- **Figures** are detected at the region level — a diagram or chart on a
  page that also has body text — instead of only whole-page vector
  renders; captions are read directly off the page, and a new
  `describe_image.py` records an agent's description, data table, and
  mermaid diagram separately from that caption.
- **New output format**: `md-tree` splits a document into nested folders
  and files with stable per-heading anchors, for a downstream per-section
  consumer.
- **New grading checks**: furniture actually absent from the output, every
  TOC heading present at the right page and level, and every figure
  captioned or described — the first two send a document straight to
  human review on failure, since the underlying data is deterministic and
  a retry can't change it.
