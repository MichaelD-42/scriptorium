# Tooling — tools, scripts, and file schemas

This document is the reference for the machinery that implements the loop
described in [`architecture.md`](architecture.md): the two agents, the
tools they and the orchestrator run, the shared `lib/`, and the on-disk file/shard formats.

## Agents

| Role | Tools it runs | Job |
|---|---|---|
| `extractor` | render-pages, ocr-page, extract-images (`describe_image.py`, `mermaid_image.py`) | given a page batch: run the right tier per page and format (pdf: text; or OCR → escalate to vision on low confidence. pptx: native extract, escalate to vision on a forced retry. docx/xlsx/html: native extract, no ocr/vision rung at all. image: always OCR → escalate to vision, no text rung), extract + caption images. Writes shards, returns a compact summary only. |
| `grader` | render-pages, grade-output (`write_grade_shard.py`, `rubric.md`) | **independent**: given a page batch, applies the rubric (rendered PNG vs. assembled output) and writes per-page grade shards. Never grades output it produced. Only spawned for formats with a rendered page (`pdf`, `pptx`, `image`) — see `grade-output/text-rubric.md` for the no-render alternative. |
| `fixer` | its own tests, in `runs/overlay/work` | at most once per document, after wave 1 of a PDF's first attempt: patches the extraction scripts in the run's overlay for the document's lessons, failing test first. Never edits the plugin; `overlay.py check` decides whether the patch is used. |

Both are leaves — spawned in parallel, several at once, one per page batch.
See `plugins/scriptorium/agents/extractor.md` and `agents/grader.md` for the
full agent prompts. Each prompt lists the exact commands it runs; neither
preloads anything else.

## Tools

Each tool is `tools/<name>/` with `scripts/*.py` and a `README.md`, run
with `uv run --project "${CLAUDE_PLUGIN_ROOT}"`. They are not Claude Code
skills: nothing is registered or listed in a session. The command and the
agent prompts name each script by path, and a README is read only when a
step needs its detail.

| Tool | Scripts | Role |
|---|---|---|
| `setup-environment` | `check_env.sh` / `check_env.ps1`, `ensure_language.py` | bootstrap `uv`/Python/`tesseract`/`soffice` (LibreOffice, for pptx rendering); detect and install the OCR language pack a document actually needs |
| `queue-state` | `state.py`, `plan.py`, `report.py`, `findings.py`, `lessons.py`, `overlay.py` | orchestrator only (agents call `lessons.py add`). `state.py` owns `runs/state.json` (init, next, reject, set-lang, decide, reopen, summary) and applies the pass / retry / needs-human rules to `grade-report.json`; `plan.py` lists the pages to extract by script, then batches the pages that need an agent by estimated turns against each agent's `maxTurns`; `report.py` writes the end-of-run `output/report.html` (summary, durations, ccusage cost, grades per document); `findings.py` (with `--findings`) saves each page of a passed PDF that failed at a script tier and passed at `vision` as a suggested correction for the scripts; `lessons.py` writes and merges the run's lesson shards and says when the fixer is due; `overlay.py` copies the plugin to `runs/overlay/` and gates a fixer's patch |
| `pdf-triage` | `triage.py`, `pre_analysis.py` | classify PDF pages into tiers + document loop size (`loose`/`tight`); preflight rejects unreadable input and starts garbled-text or stamped-scan pages at `ocr`; the pre-analysis records detection scopes and quirks (layout tables, headings sharing a block with their body, side-margin text, garbled text layer, text-layer language), each with the measure the scripts apply |
| `pptx-triage` | `triage.py` | classify pptx slides (always tier `text`) + loop size (`tight` if any slide has a figure) + each slide's figure census (`figure_shapes`) |
| `docx-triage` | `triage.py` | split a docx into logical pages (Heading-1 sections, via `lib/docx_pages.split_pages`) + loop size (`tight` if any page has a table/image); its `page_count` is the pipeline's own pagination, not an independent source-file property |
| `xlsx-triage` | `triage.py` | classify workbook sheets (always tier `text`, one sheet = one page) + loop size (`tight` if any sheet has an image/chart); its `page_count` (`workbook.sheetnames`) **is** an independent source-file property, like pptx |
| `html-triage` | `triage.py` | classify an HTML document as a single page (always tier `text`, `page_count` always `1` — HTML has no page concept at all) + loop size (`tight` if the page has a table or a saveable image) |
| `image-triage` | `triage.py` | classify a standalone image document as a single page (always tier `ocr`, `page_count` always `1` — same fixed rule as html-triage, but on the pdf-style ocr/vision ladder, not the digital-native one) + loop size (always `tight`) |
| `render-pages` | `render.py`, `render_region.py` | page → PNG; `render_region.py` crops one element's bbox at high dpi for a closer look. PDF pages rasterize directly; pptx is converted to PDF via LibreOffice first, then rasterized the same way; a standalone image document is normalized straight to PNG (no dpi/zoom step). Not used for docx/xlsx/html (no rendered page — see `grade-output/text-rubric.md`) |
| `extract-text` | `extract_text.py` | PDF Tier 1: PyMuPDF text + pdfplumber tables → a shard per page. Removes page furniture (running headers/footers, frame borders) and skips printed-TOC pages before extraction; classifies headings from `toc.json` when present (fallback: font-size ranking) with no level cap; recognizes bullet/enumerator lines as `list_item`; excludes figure-region and caption lines (landed on the matching `image` element instead) |
| `ocr-page` | `ocr.py`, `write_vision_page.py` | PDF Tier 2: Tesseract (`--lang`-aware); Tier 3 (vision) is agent-native, landed via `write_vision_page.py`. pptx also lands its vision escalation through `write_vision_page.py`; docx/xlsx/html have no vision rung. image documents always start here (there's no Tier 1 for image — no text layer to check) |
| `extract-images` | `extract_images.py`, `describe_image.py`, `mermaid_image.py` | PDF: bitmaps + region-level vector-graphic detection (`lib/figures.py`, shared with `extract-text`, frame-vs-figure disambiguated by furniture repetition, not size) → an independent shard per page, each dropped candidate recorded in `excluded_regions`; a standalone image document instead lands the whole file as page 1's one bitmap element. For a PDF/image element, `caption` is script-authoritative (a nearby "Figure n"/"Table n" text-layer line); the agent always writes `--description` via `describe_image.py` (renamed from the old `caption_image.py`), plus `--data-table`/`--mermaid`/`--figure-text` where they apply, or `--no-visible-text` (any format) for an image with no caption and no visible text. The deprecated `--caption` stores `caption_source: "agent"`, which assemble renders as interpretation, never as document text. `mermaid_image.py` lands a `mermaid` field standalone, same as `describe_image.py --mermaid` |
| `pptx-extract` | `extract_pptx.py` | pptx Tier 1: title → heading, text frames → paragraphs (struck runs as `~~…~~`), tables, pictures (cropped as shown) and slide-PDF crops of embedded objects, charts, SmartArt and drawn groups (own shard), speaker notes; footer/slide-number/date placeholders and hidden shapes skipped — body + image shards in one call |
| `docx-extract` | `extract_docx.py` | docx Tier 1: headings (clamped to level 1-3), paragraphs, tables, inline images — body + image shards in one call, using the same page split as `docx-triage` |
| `xlsx-extract` | `extract_xlsx.py` | xlsx Tier 1: sheet name → heading, used range → one table element (full rectangle, blank interior rows kept), embedded images (own shard) — charts not extracted (no rendering engine) |
| `html-extract` | `extract_html.py` | html Tier 1: `<h1>`-`<h6>` → headings (clamped to level 1-3), `<p>`/`<li>`/`<pre>`/`<blockquote>` → paragraphs, `<table>` → table, `<img>` (`data:` URI, or an image file inside the HTML file's own folder — remote sources and paths outside the folder skipped) → image — body + image shards in one call, single page always |
| `assemble-output` | `merge.py`, `assemble.py`, `zip_output.py` | `merge.py` combines every page's shards into `elements.json` (page count from `paths.true_page_count`, format-aware; also joins a paragraph/list item cut by a page break, and appends a PDF page's hidden text, `lib/hidden_text.py`); `assemble.py` renders Markdown, HTML, an OKF bundle, `md-tree` (nested folders/files split at a heading depth, with a stable per-heading anchor — a byte-for-byte contract with a downstream consumer), or a ReqIF document (XML built by the internal `reqif_builder.py` helper, stdlib `xml.etree.ElementTree`, no new dependency); `zip_output.py` (optional, `/scriptorium:extract --zip`) packages `output/<doc>/` into `output/<doc>.zip` |
| `grade-output` | `gates.py`, `write_grade_shard.py`, `merge_grades.py`, `text_mode_grade.py` | `gates.py` (deterministic, whole-doc, any format — empty pages, dangling asset refs, OCR confidence floor, output file exists, figures complete (skipped with `--no-describe`), plus text-layer coverage, furniture absent and TOC headings matched, which only find something on PDFs; and the warnings `large_region_excluded`, `orphan_figure_caption`, `table_as_figure`, `toc_unparsed_lines`) + `rubric.md` (vision judge, per page batch, applied by the `grader` agent via `write_grade_shard.py` — `pdf`/`pptx`/`image` only) **or** `text_mode_grade.py` (deterministic structural check re-reading the source file directly, no agent — `docx`/`xlsx`/`html`, see `text-rubric.md`) + `merge_grades.py` (deterministic, combines every batch's grade shards identically either way) |

`lib/` holds the shard read/write/merge helpers and path
conventions every tool script imports: `paths.py` (path conventions and
input-format dispatch, below), `elements.py` (shard read/write/merge
helpers), `tesseract.py` (OCR backend wrapper), `docx_pages.py` (docx block
iteration, Heading-1 pagination, and image extraction from paragraphs and
table cells, shared by `docx-triage` and `docx-extract` so segmentation
can't drift between them), `html_pages.py` (HTML block iteration, text,
table/heading parsing, and `data:`-URI/local-file image resolution, shared
by `html-triage`, `html-extract`, and `text_mode_grade.py`'s html path),
`pptx_shapes.py` (slide geometry, the figure rules and the figure census, shared by
`pptx-triage` and `pptx-extract`), `fonts.py` (the document's body text
size, shared by `pdf-triage` and `extract-text`), `preflight.py`
(triage's one-line rejection of an input the extract step cannot read),
`grades.py` (the failure taxonomy, split into content and image issues),
`figures.py` (bitmap and vector figure regions, shared by `extract-text` and
`extract-images`), `furniture.py` (page-furniture matching), `glyphs.py`
(repairs text a PDF's own text layer gets wrong), `toc.py` (outline and printed-TOC detection).

### Key script arguments

- `queue-state/scripts/state.py init|next|reject|set-lang|decide|summary ...`
- `queue-state/scripts/plan.py --doc <name> --stage scripts|extract|grade [--max-pages <n>] [--no-describe]` (`--no-describe`: images cost an extractor nothing)
- `queue-state/scripts/report.py` (writes `output/report.html`)
- `queue-state/scripts/findings.py --doc <name> --dest <dir>` (suggested corrections, `<dir>/<doc>-p<N>/`)
- `render-pages/scripts/render.py --doc <name> [--pages <csv>] [--dpi <n>] [--force]`
- `render-pages/scripts/render_region.py --doc <name> --page <n> --bbox x0,y0,x1,y1 [--dpi 400]`
- `pdf-triage/scripts/triage.py --doc <name>`
- `pptx-triage/scripts/triage.py --doc <name>`
- `docx-triage/scripts/triage.py --doc <name>`
- `xlsx-triage/scripts/triage.py --doc <name>`
- `html-triage/scripts/triage.py --doc <name>`
- `image-triage/scripts/triage.py --doc <name>`
- `extract-text/scripts/extract_text.py --doc <name> --pages <csv> [--body-size <float>]`
  (`--body-size` is triage's document-wide measurement, passed through — not
  recomputed per batch)
- `ocr-page/scripts/ocr.py --doc <name> --pages <csv> [--lang eng] [--tessdata-dir <path>]`
- `ocr-page/scripts/write_vision_page.py --doc <name> --page <n>` (elements JSON on stdin)
- `extract-images/scripts/extract_images.py --doc <name> --pages <csv> [--ocr-lang <lang> [--tessdata-dir <dir>]]` (`--ocr-lang`: bitmaps get Tesseract's sure lines as `figure_text`, `figure_text_source: "ocr"`)
- `pptx-extract/scripts/extract_pptx.py --doc <name> --pages <csv>`
- `docx-extract/scripts/extract_docx.py --doc <name> --pages <csv>`
- `xlsx-extract/scripts/extract_xlsx.py --doc <name> --pages <csv>`
- `html-extract/scripts/extract_html.py --doc <name> --pages 1`
- `extract-images/scripts/describe_image.py --doc <name> --page <n> --asset <path> --description <text> [--data-table <json>] [--mermaid <text>] [--caption <text>] [--figure-text <text>] [--no-visible-text]`
  (`--no-visible-text` only for `pdf`/`image` documents; refused together with `--caption`/`--figure-text` or when the element already has one)
- `extract-images/scripts/mermaid_image.py --doc <name> --page <n> --asset <path>`
  (mermaid source on stdin)
- `assemble-output/scripts/merge.py --doc <name>`
- `assemble-output/scripts/assemble.py --doc <name> [--format md|html|okf|md-tree|jsonl|reqif|reqifz] [--split-depth 1-6]`
  (`--split-depth` only applies to `md-tree`: the heading level, 1-6, that starts a new file)
- `assemble-output/scripts/zip_output.py --doc <name>` (optional; packages `output/<doc>/` into `output/<doc>.zip`)
- `grade-output/scripts/gates.py --doc <name> [--format md|html|okf|md-tree|jsonl|reqif|reqifz] [--no-describe]` (`--no-describe` skips `figures_complete`)
  (for `md-tree`, `output_file_exists` checks `index.md` plus the
  `NN-slug/NN.MM-slug.md` files or `00-front-matter.md`)
- `grade-output/scripts/write_grade_shard.py --doc <name> --page <n> [--issues <csv>] [--reason <text>]`
- `grade-output/scripts/text_mode_grade.py --doc <name>` (docx/xlsx/html only — grades every page in one call, no batching)
- `grade-output/scripts/merge_grades.py --doc <name> [--attempt <n>]`
- `setup-environment/scripts/ensure_language.py <image> [--extra <csv>]`

## File & shard layout

Paths are resolved by `lib/paths.py` against the current working
directory, which is the project root when the orchestrator runs the scripts,
not the plugin's install location:

```
input/<doc>.{pdf,pptx,xlsx,docx,html,png,jpg,jpeg,webp,tiff}  one supported input extension

work/<doc>/<doc>.pdf                                pptx only — LibreOffice conversion cache for render-pages
work/<doc>/pages/page{N}.png                        not present for docx/xlsx/html (no rendered page)
work/<doc>/shards/page{N}.{text|ocr|vision}.json    one body shard per page (highest tier wins)
work/<doc>/shards/page{N}.image.json                independent of body tier
                                                     (each image element may carry `caption`
                                                     (`caption_source: "agent"` when an agent
                                                     wrote it), `figure_text`, `no_visible_text`, and
                                                     agent-authored `description`/`data_table`/
                                                     `mermaid`; a pptx image or table also
                                                     carries `source_shape_id`, the slide
                                                     shape it came from; also carries `excluded_regions`,
                                                     the page's dropped figure-region candidates)
work/<doc>/elements.json                            merge.py's output — the merged shards
work/<doc>/triage.json                              pdf only: also carries `furniture`, `furniture_text` and `pre_analysis`
work/<doc>/toc.json                                 pdf only: detected TOC entries (outline or printed)
work/<doc>/gates-report.json

output/<doc>/<doc>.{md,html,jsonl,reqif,reqifz}     single-file formats (reqifz is also a zip archive)
output/<doc>/{index.md,NN-slug.md}                  okf format (multi-file bundle)
output/<doc>/{index.md,00-front-matter.md,NN-slug/NN.MM-slug.md}
                                                     md-tree format (nested-folder bundle,
                                                     `--split-depth 2` only — see
                                                     `tools/assemble-output/README.md`)
output/<doc>/assets/*.{png,jpg,...}
output/<doc>/grade-shards/page{N}.json              one per grader batch page (or per page, for text_mode_grade.py)
output/<doc>/grade-report.json                      merge_grades.py's output
output/<doc>.zip                                    zip_output.py's output (optional; sibling to output/<doc>/)

runs/state.json                                     per-document queue state
runs/env.json                                       check_env.sh's resolved tesseract/soffice paths (null when missing)
runs/lessons/<batch id>.json                        one agent's lesson shard (lessons.py add)
runs/lessons/lessons.md                             lessons.py merge's output, read by every agent of the run
runs/overlay/{work,live}/                           the run's copy of the plugin's scripts (overlay.py)
runs/overlay/patches/<n>.diff                       each accepted script patch, for a person to port
runs/overlay/patches/<n>.json                       overlay.py check's result for that patch (eval ran or skipped)
```

### Key schemas

- **`triage.json`** — `loop_size` (`loose`/`tight`), `pages[]` each with a
  `tier` (always `text` for pptx/docx/xlsx/html; `text`/`ocr` for pdf;
  always `ocr` for `image`). PDF
  triage also has `body_size` (document-wide body-text font size estimate) —
  pptx/docx/xlsx/html/image have no font-size-based heading classification, so
  they omit it. PDF triage also writes `pre_analysis` (`scopes` and
  `quirks`, see `pdf-triage/README.md`). For `docx`, `page_count` is this pipeline's own Heading-1
  segmentation (`lib/docx_pages.split_pages`), not an independent property
  of the source file the way a PDF's page count, a pptx's slide count, or
  an xlsx's sheet count is — see `lib/paths.true_page_count`. For `html`
  and `image`, `page_count` is always `1` — neither has a page concept at
  all, not even docx's Heading-1 split. PDF triage also detects page
  furniture (`furniture`: `line_patterns`, `frame_tables`, `frame_drawings`,
  `repeated_drawings`, `image_xrefs`, `content_rect`, and `header_limit` /
  `footer_limit` for a running header or footer box deeper than the 12%
  band) and its verbatim text (`furniture_text`), and marks any
  detected printed-TOC page `"role": "toc"` in its `pages[]` entry — see
  `pdf-triage/README.md`. pptx triage writes each slide's figure census
  (`pages[].figure_shapes`, `{shape_id, kind, bbox_emu, groups}`, with
  `image_count` its length) and `furniture.line_patterns` from footer
  placeholders — see `pptx-triage/README.md`.
- **`toc.json`** (pdf only) — `entries[]`, each `{number, title, page,
  level}`, from `lib/toc.py`'s `detect_toc()`: the PDF's own outline if it
  has one, else a detected printed table of contents. `extract-text` reads
  this to drive heading-level classification (a numbered heading deeper
  than the TOC, and a `sub_heading: true` heading one level below the
  heading above it, are the only headings it does not list; see
  `extract-text/README.md`); empty `entries: []` when
  neither source is found.
- **`gates-report.json`** — `gates.py`'s deterministic hard-backpressure result:
  `passed` plus the structural checks (empty pages, dangling asset
  refs, OCR confidence floor, output file exists) that run for every input
  format, plus `figures_complete`, `furniture_absent` and
  `toc_headings_match` (the last two only find something on PDFs, the one
  format whose triage detects furniture and a TOC), and for pptx
  `pptx_figures_covered` (every census figure has an element), each carrying its own
  `pages` list and structured detail. Also a top-level `warnings` list
  (`large_region_excluded`, `orphan_figure_caption`, `table_as_figure`,
  `figure_without_image`, `toc_unparsed_lines`, `hidden_text`) that
  never affects `passed` — see `grade-output/README.md`.
- **`grade-report.json`** — `merge_grades.py`'s output: `overall_passed`
  (`gates.passed AND rubric_passed`) and `rubric_verdict.per_page`, each entry
  a score (0-1, computed from the tags by `lib/grades.py`: 1.0 minus 0.3 per
  distinct tag) and any failure-taxonomy tags, plus `blocking_issue_pages`. Shards come from
  `write_grade_shard.py` (a `grader` subagent's visual judgment, `pdf`/`pptx`/`image`)
  or `text_mode_grade.py` (a deterministic structural check, `docx`/`xlsx`/
  `html`) — the shape is identical either way.
- **`runs/state.json`** — one entry per document keyed by stem: `status`
  (`pending`/`retrying`/`passed`/`needs-human`), `attempt`, `input_format`
  (the source file's extension — `pdf`, `pptx`, `docx`, `xlsx`, `html`, or
  `image`; the five image extensions all normalize to `image`, see
  `lib/paths.detect_input_format`), `format`
  (the output format), `escalated_pages` (page → tier, `recheck_images`,
  `body`, reason: the retained feedback), `lang_flag`, `tessdata_prefix`,
  `warnings`, `reason` and `grade_report` (needs-human), and `attempts[]`
  (`started_at`, `finished_at`, `status`, `score`, `cost_usd`, escalations).
  See `tools/queue-state/README.md`.

## Environment bootstrap

`pyproject.toml` + `uv`. `tools/setup-environment/scripts/check_env.sh`
(Linux/macOS) or `check_env.ps1` (Windows) bootstraps `uv` itself (official
installer) if missing, then `uv sync` (which fetches a matching Python and
installs `python-pptx`/`python-docx`/`openpyxl`/`beautifulsoup4` alongside
`pymupdf`/`pdfplumber`/etc.),
then the `tesseract` and `soffice` (LibreOffice, pptx rendering only)
binaries via whatever package manager it finds
(`apt-get`/`pacman`/`dnf`/`zypper`/`brew` on POSIX; `scoop`/`winget`/`choco`
on Windows) — both soft-fail (a document that doesn't need them never
blocks on their absence). Runs once at the start of `/scriptorium:extract`,
and again via the plugin's `SessionStart` hook. The `.venv` lives alongside
the plugin source.

The scripts find the binaries with `lib/office.py` (`find_soffice`) and
`lib/tesseract.py` (`find_tesseract`): the `SCRIPTORIUM_SOFFICE` /
`SCRIPTORIUM_TESSERACT` environment variable first, then `PATH`
(`soffice`, then `libreoffice`), then the usual install folders; under WSL
these include the Windows installs in `C:\Program Files` and each user's
scoop. A Windows `.exe` run from WSL gets every file path translated with
`wslpath -w` (`lib/wsl.py`), including LibreOffice's profile URI and
Tesseract's `--tessdata-dir`. With no `soffice`, `render.py` exits 1 with
one line naming `SCRIPTORIUM_SOFFICE` and the `work/<doc>/<doc>.pdf` it
would reuse if you convert the pptx by hand. `check_env.sh` uses the same
lookup (`setup-environment/scripts/find_tools.py`), installs nothing when it
finds a tool, and writes the result to `runs/env.json`.

OCR language packs are handled per-document, lazily: `ensure_language.py`
runs tesseract's own script detection (OSD) on a representative scanned page
and installs whatever's missing (on Windows, via a direct `.traineddata`
download when no package manager path works). This is coarse — it detects
*script* (Latin/Han/Cyrillic/...), not exact language, so a non-English
Latin-script document still needs its language listed in the plugin's
`ocr_languages` user config (`/plugin` → configure `scriptorium`) to be
ensured explicitly. The vision tier needs no extra setup — it's the calling
subagent's own Read tool.

## Output formats

- `--format md` (default, single file)
- `--format html` (single file)
- `--format okf` (multi-file [OKF v0.1](https://github.com/GoogleCloudPlatform/knowledge-catalog/blob/main/okf/SPEC.md)
  bundle, split by top-level heading, with a TOC `index.md` and
  inter-section links — see `tools/assemble-output/README.md` for the exact
  layout)
- `--format md-tree` (multi-file bundle split into nested folders/files at a
  heading depth, `--split-depth 2` only; every inline heading gets a stable
  cross-repo anchor — see `tools/assemble-output/README.md`'s "md-tree
  format" section)
- `--format reqif` / `--format reqifz` ([OMG ReqIF](https://www.omg.org/spec/ReqIF/About-ReqIF/)
  — the standard requirements-interchange XML format, one `SPEC-OBJECT` per
  element with a `SPEC-HIERARCHY` mirroring the heading tree; `reqifz`
  additionally bundles the `.reqif` with its referenced assets into a
  self-contained zip — see `tools/assemble-output/README.md` for the exact
  element/attribute mapping)

An `image` element with a `mermaid` field renders as a ` ```mermaid ` code
block alongside the kept image (md/okf), a mermaid.js-rendered
`<pre class="mermaid">` alongside the `<img>` (html, mermaid.js pulled from
a CDN only when the document has at least one such element), or an
`<xhtml:pre>` of the raw mermaid source alongside the `<xhtml:object>` image
reference (reqif/reqifz).

OKF is the on-ramp for the deferred local-RAG stretch goal: small,
self-describing, frontmatter-tagged chunks instead of one large document.
