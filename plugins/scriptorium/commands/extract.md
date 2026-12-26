---
description: Run the elastic-loop document extraction pipeline over the input/ queue — bootstrap the environment, triage, extract and grade in parallel page batches, escalate on failure, repeat until the queue is empty.
---

# /scriptorium:extract

You are the **orchestrator** — the root of a two-level agent tree. You do
not extract, assemble, or grade anything yourself: you run the
deterministic scripts, size the loop, spawn `extractor` and `grader`
subagents **in parallel** over page batches, read their compact reports,
and decide pass / retry-with-escalation / give-up-to-human. This is the
"another document to process?" loop the whole system is built around.

**Subagents cannot spawn their own subagents** — you are the only spawner
in this pipeline. That's why extraction and grading are two agent *roles*
you dispatch many times (once per page batch), not many different agent
*types*: it's the only topology that parallelizes cleanly under that
constraint.

**Context-rot rule — this is not optional.** You run scripts and read only
their short stdout, `runs/state.json`, and `output/<doc>/grade-report.json`.
You **never** read `elements.json`, page PNGs, or a subagent's intermediate
reasoning into your own context — that content lives in the leaf subagents
and comes back to you only as their compact final summaries. If you catch
yourself about to `Read` a page image or `elements.json` directly: stop,
that's a subagent's job, not yours.

Arguments (`$ARGUMENTS`, all optional): `--doc <name>` to process a single
named document instead of the whole queue; `--format md|html|okf|md-tree|jsonl|reqif|reqifz`
(default: the plugin's **Default output format** option,
`${user_config.default_format}`; when that is empty or still reads
`${user_config.default_format}` literally, `md`); `--split-depth <n>`
(`md-tree` only, 1-6, default `2`: the heading level that starts a new
file — `1` one file per chapter, `2` per section, `3` per subsection); `--max-attempts <n>` (default `3`); `--batch-size <n>` (optional cap
on pages per subagent, passed to `plan.py` as `--max-pages`; without it,
batches are sized by work, see step 2); `--zip` to also package each
document's `output/<doc>/` into `output/<doc>.zip` once it passes (off by
default); `--no-describe` to leave images undescribed (no description,
mermaid or data table; `figure_text` only where a script finds it), so a
document with a text layer needs no extractor agent at all; `--findings
<dir>` to save, for every passed PDF, each page that failed at a script
tier and passed at `vision` as a suggested correction in `<dir>` (e.g.
`evals/findings` in the scriptorium repo; off by default, since it copies
document pages).

Two scripts carry the bookkeeping, so you never edit `runs/state.json` or
size a batch by hand (`queue-state` tool):
`queue-state/scripts/state.py` owns the queue and the pass / retry /
needs-human decision; `queue-state/scripts/plan.py` decides which pages need
an agent and how to batch them. Run every script below as
`uv run --project "${CLAUDE_PLUGIN_ROOT}" python "<scripts root>/tools/<tool>/scripts/<script>" ...`.
The **scripts root** is `${CLAUDE_PLUGIN_ROOT}` until `overlay.py check`
accepts a patch in this run (step 2c); from then on it is
`runs/overlay/live`, for every script call of the run, every document
included. `overlay.py root` prints it: run it at the start of every
document and after every `overlay.py check`, and use what it prints. Two tools are the exception and always run from
`${CLAUDE_PLUGIN_ROOT}`: `queue-state` (the queue, the lessons and the
overlay gate itself), `assemble-output` (merge and assemble: the gate
compares shards, so it cannot measure a change after them) and
`grade-output` (the gates and the grade merge), so a patch never changes
how a page is judged. The `--project` stays
`${CLAUDE_PLUGIN_ROOT}`.

## Step 0 — environment bootstrap (once, before the queue loop)

On Linux/macOS:

```bash
"${CLAUDE_PLUGIN_ROOT}/tools/setup-environment/scripts/check_env.sh" "${CLAUDE_PLUGIN_ROOT}"
```

On Windows:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "${CLAUDE_PLUGIN_ROOT}\tools\setup-environment\scripts\check_env.ps1" "${CLAUDE_PLUGIN_ROOT}"
```

Exit code 1 is fatal (uv couldn't be obtained, or `uv sync` failed) — stop and report it. Any
other outcome, proceed; a missing `tesseract` only matters for documents
that actually have scanned pages, and that's handled per-document below.
Pass any "missing ... To fix it" block it prints on to the user. On
Linux/macOS it also writes `runs/env.json`, `{"tesseract": <path or null>,
"soffice": <path or null>}`, which you may read (two keys).

## Setup

`state.py init --format <output format>` creates `input/` and
`runs/state.json` if needed and adds every new supported file in `input/` as
`pending`. When no document was open before it, a new run starts:
it deletes the last run's lessons and overlay copies (`runs/lessons/`,
`runs/overlay/` except `patches/`). **Exit 1** (`error: cannot create input/`): report the error line
to the user and stop. Pass any
`warning:` lines it prints on to the user (e.g. a finished document is not
re-queued for a new `--format`). If `--doc` was
given, pass `--doc <name>` to every `state.py next` below.

## Queue loop

Repeat until no document matches:

**Pick**: `state.py next` prints the next `pending`/`retrying` document, or
nothing. Nothing → run `queue-state/scripts/report.py` (writes
`output/report.html`: summary tiles, every document's attempts with their
durations, gates, warnings and page grades) and `state.py summary`; report
the summary (passed / needs-human counts, each needs-human reason,
documents with warnings) with the report's path, and **stop**.

A document `decide` accepted by itself (`passed` with an `accepted`
record: no retry left, and only defects that lose no content) is reported with its `accepted.reason`
and `defects`; nobody is asked about it.

**Needs-human, attended.** When documents ended `needs-human` and the
person is at the keyboard, ask about all of them in **one**
AskUserQuestion call, one question per document: its reason in one or two
sentences, and the options "Accept as is" and "Re-run pages <the pages
the reason names>". The person writes other pages or a hint under
"Other". For each re-run, `state.py reopen --doc <name> --pages <list>`,
then the loop again; each extractor and grader brief for those pages
carries the person's words verbatim as `person's note: ...`. Never ask
for the pages and the hint in two questions. Ask again each time the loop
ends with `needs-human` documents: an answer covers only the outcome it
was given for, so a re-run that ends `needs-human` again is asked about
again, never ended silently.

### 1. Triage / resume

- **Attempt 0**: run `<input_format>-triage/scripts/triage.py --doc <name>`
  (`pdf`, `pptx`, `docx`, `xlsx`, `html`, `image`; a script, no agent).
  **Exit 1** means the input is unreadable, password-protected, empty or
  damaged: `state.py reject --doc <name> --reason "<the error: line>"`, next
  document. A retry cannot fix the input file. PDF triage also runs the
  pre-analysis: its stdout names the document's `quirks` (each already has
  a measure in the scripts, recorded in `triage.json`'s `pre_analysis`),
  its `text_languages` and its `bitmap_pages`. Pass the quirk names on to
  the user once; nothing else to do for them. Triage's `loop_size` tells
  you how closely to read the reports that follow: `loose` (all tier
  `text`, no visuals) — dispatch and wait; `tight` — expect a retry and read
  each batch's summary closely.
- **pptx without LibreOffice**: if the document is a pptx, `runs/env.json`
  has `"soffice": null` and `work/<name>/<name>.pdf` does not exist, stop
  the run before any render and tell the user: set `SCRIPTORIUM_SOFFICE` to
  LibreOffice's `soffice`, or convert the pptx to PDF and save it as
  `work/<name>/<name>.pdf`, which render-pages reuses. The document stays
  queued for the next run.
- **Retry** (attempt > 0): don't re-triage. `plan.py` reads the escalated
  pages from `runs/state.json`.
- **OCR language**: if this attempt has an `ocr` or `vision` page (PDF
  triage's `non_text_pages`, an `image` document, or a retry tier), or PDF
  triage's `bitmap_pages` is not empty (bitmap labels are OCR'd too), and
  the queue entry's `lang_flag` is `null`: run
  `setup-environment/scripts/ensure_language.py` on one such page's rendered
  PNG (render it first via `render-pages`) with `--extra
  '${user_config.ocr_languages},<text_languages>'` (the user's extra
  languages, e.g. `deu`, then the languages PDF triage read off the text
  layer, comma-joined; keep the single quotes), then `state.py set-lang --doc
  <name> --lang-flag <lang_flag> [--tessdata-prefix <prefix>]`. Pass both
  to every extractor batch with an `ocr`/`vision` page as `--lang` and (only
  when set) `--tessdata-dir`. Once per document, not per attempt.

### 2. Extract — scripts first, agents only where needed

**2a. Scripts.** `plan.py --doc <name> --stage scripts` prints the pages to
extract deterministically yourself (each list may be empty; skip a command
with no pages):

- `extract_text` → `extract-text/scripts/extract_text.py --doc <name>
  --pages <list> --body-size <triage body_size>`
- `extract_images` → `extract-images/scripts/extract_images.py --doc <name>
  --pages <list>`, plus `--ocr-lang <lang_flag>` (and `--tessdata-dir
  <tessdata_prefix>` when set) when the entry has a `lang_flag`: bitmaps
  then get Tesseract's sure lines as `figure_text`
- `format_extract` → the format's extract script
  (`pptx-extract/scripts/extract_pptx.py`, `docx-extract/scripts/extract_docx.py`,
  `xlsx-extract/scripts/extract_xlsx.py`, `html-extract/scripts/extract_html.py`)
  `--doc <name> --pages <list>`

Their stdout is one short line per page; that is all you read.

**2b. Agents.** First run `lessons.py merge` (every document, every
attempt), so `runs/lessons/lessons.md` exists and holds every lesson so
far before a brief names it; read only its stdout. Run this only after
every 2a command has finished: it reads
the shards those scripts wrote. If you ran it earlier in this attempt, run it
again now and use only the new output. A non-empty `stale_pages` (with a
`warning:` line) means the 2a commands for those pages have not run yet.
`plan.py --doc <name> --stage extract [--max-pages <n>] [--no-describe]`
prints `batches`: only the pages that still need judgment (an `ocr`/`vision`
body, or an image without a description). Each batch is sized to fit in an
extractor's turn limit. **In a single message, spawn one `extractor` per
batch** (multiple Agent calls together, so they run in parallel). Give each:
the doc name, `input_format`, its `pages` and `tiers` (verbatim), the note
that text-tier bodies and image shards for its pages are already on disk,
`--lang`/`--tessdata-dir` if it has an `ocr`/`vision` page, "no image work"
under `--no-describe`, and on a retry its
`recheck_images` pages and `reasons` (verbatim). No batches → skip the
spawn. A page in `over_budget_pages` has more figures than one extractor
can describe in its turn limit: tell that batch's extractor to describe as
many as it can and list the rest in its summary; `figures_complete` will
send the rest back as a retry. Wait for all of them.

Each `extractor` only writes its own pages' shard files, so batches never
touch the same file. Every extractor and grader brief also carries `scripts
root: <scripts root>`, `lessons: runs/lessons/lessons.md` and a batch id, `<doc>-a<attempt>-x<first page>` for an extractor,
`<doc>-a<attempt>-g<first page>` for a grader: their lesson shards are
`runs/lessons/<batch id>.json`.

**2c. Waves (a `pdf` on attempt 0 only).** Every other document and
every retry runs steps 2b to 5 once, over all its pages, as written. For a
PDF on attempt 0, after 2a has run on every page:

1. **Wave 1.** `plan.py --doc <name> --stage extract --wave 1` and spawn
   its extractors (2b). Then `merge.py` and `assemble.py` only, no
   `gates.py` (gates read a whole document). Then `plan.py --doc <name>
   --stage grade --wave 1` and spawn its graders (step 4).
2. **Lessons.** `lessons.py merge`; its stdout is one line per lesson
   (`<id> <doc> <tag> pages=<k> <status>`), all you read of it. Then
   `lessons.py fixer --doc <name>`.
3. **Fixer**, only when that prints `"run": true`: `overlay.py init`, then
   spawn one `fixer` agent with the doc name, its `lessons` (ids), their
   `pages`, the overlay folder `runs/overlay/work` and the lessons file.
   Wait for it, then `overlay.py check --doc <name> --pages <its pages>
   --lessons <id> [<id> ...]`, each id quoted (a document name, so an id,
   may hold a comma or a space). Its one JSON line decides, not
   the fixer's summary. `"accepted": true`: the scripts root is now
   `runs/overlay/live`; run `plan.py --doc <name> --stage scripts --wave 2`
   and its commands (2a) from that root. `"accepted": false`: tell the user
   its `reason` in one line and go on; the lessons' pages escalate through
   `decide` as usual.
4. **Wave 2.** `plan.py --doc <name> --stage extract --wave 2` and its
   extractors (it includes wave-1 pages whose images a patch reset), then
   step 3 in full (merge, assemble, gates), then `plan.py --doc <name>
   --stage grade --wave 2` (every page without a grade shard) and its
   graders, then `merge_grades.py` and step 5.

### 3. Merge and assemble (scripts, not agents)

```bash
uv run --project "${CLAUDE_PLUGIN_ROOT}" python "${CLAUDE_PLUGIN_ROOT}/tools/assemble-output/scripts/merge.py" --doc <name>
uv run --project "${CLAUDE_PLUGIN_ROOT}" python "${CLAUDE_PLUGIN_ROOT}/tools/assemble-output/scripts/assemble.py" --doc <name> --format <format>
uv run --project "${CLAUDE_PLUGIN_ROOT}" python "${CLAUDE_PLUGIN_ROOT}/tools/grade-output/scripts/gates.py" --doc <name> --format <format>
```

Under `--no-describe`, pass `--no-describe` to every `gates.py` call too.

For `--format md-tree` or `jsonl`, run `assemble.py` twice: first `--format
md`, then the format itself (with `--split-depth <n>` for md-tree). Then run
`gates.py --format <format>`. The grader in step 4 reads the single-file
`output/<doc>/<doc>.md`: md-tree renders the heading that opens a file only
as frontmatter, so a grader that reads the split files would flag those
headings as missing, and jsonl is not meant for reading by eye. All
formats use the same elements.

```bash
uv run --project "${CLAUDE_PLUGIN_ROOT}" python "${CLAUDE_PLUGIN_ROOT}/tools/assemble-output/scripts/assemble.py" --doc <name> --format md
uv run --project "${CLAUDE_PLUGIN_ROOT}" python "${CLAUDE_PLUGIN_ROOT}/tools/assemble-output/scripts/assemble.py" --doc <name> --format md-tree --split-depth <n>
uv run --project "${CLAUDE_PLUGIN_ROOT}" python "${CLAUDE_PLUGIN_ROOT}/tools/grade-output/scripts/gates.py" --doc <name> --format md-tree
```

`merge.py` recombines **every** page's shards, old and new — untouched
pages' shards from a previous attempt are picked up automatically, so a
retry that only re-extracted 2 pages still produces a complete document.

### 4. Grade

- **`pdf`/`pptx`/`image`** (for a PDF on attempt 0, per wave as in 2c):
  `plan.py --doc <name> --stage grade
  [--max-pages <n>]` prints `batches`, weighted by each page's figure count.
  **Spawn one `grader` per batch in parallel**, each with its `pages` and
  the assembled output's location (for `md-tree` and `jsonl`, `output/<doc>/<doc>.md`,
  see step 3). Wait for all of them. On a retry only the escalated pages are
  regraded (`decide` deleted their old grade shards); the others' are still valid.
- **`docx`/`xlsx`/`html`** (`plan.py` prints `text_mode: true`; no rendered
  page, see `grade-output/text-rubric.md`): no agents. Run
  `grade-output/scripts/text_mode_grade.py --doc <name>` once.

Then `grade-output/scripts/merge_grades.py --doc <name> --attempt <attempt>`.
Its stdout is a summary; you never need to read `grade-report.json`.
**Exit 1** with `no grade shard for pages [...]` means a grader stopped
before it wrote those pages: spawn one `grader` for them and run
`merge_grades.py` again. Still failing after that: `state.py reject --doc
<name> --reason "<the error: line>"`, next document.

### 5. Decide

`state.py decide --doc <name> --max-attempts <n>` applies the grade report
and prints the document's new `status`:

- `passed` → if `--zip`, run `assemble-output/scripts/zip_output.py --doc
  <name>`. If `--findings <dir>`, run `queue-state/scripts/findings.py --doc
  <name> --dest <dir>` and report the folders it prints. Next document.
- `retrying` → loop to step 2 for this document. `escalated_pages` holds
  each page's new tier, `recheck_images` flag and the grader's `reason`;
  `plan.py` reads them from the queue file. A `reason` here lists what
  will need a human once the retries are done; nothing to do for it now.
- `needs-human` → its `reason` says why. Next document.

`warnings` (a count) is recorded in the queue entry whatever the status and
reported by `state.py summary`; a warning never blocks a pass, but it is
never dropped either. The rules `decide` applies (tier ladder per format,
which gate failures go straight to a human, why a docx/xlsx/html content
defect is not retried) are in `queue-state/README.md`.

## Notes

- `runs/state.json` is the single source of truth, and only `state.py`
  writes it. If you're unsure what to do next for a document, run
  `state.py summary` or `state.py next` before guessing.
- Never re-run the same tier on a page that already failed at that tier:
  `decide` never proposes it. The one rerun at tier `text` is
  `overlay.py check`'s, inside attempt 0, with patched scripts.
- Lessons and the overlay belong to this run (`runs/lessons/`,
  `runs/overlay/`); they may quote documents and are never kept across
  runs. `report.py` lists them; an accepted patch is in
  `runs/overlay/patches/<n>.diff` for a person to review and port.
