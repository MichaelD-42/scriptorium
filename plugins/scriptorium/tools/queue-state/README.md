# Queue state and batch planning

Two scripts, both deterministic, both with compact stdout (the orchestrator
reads them under the context-rot rule). `commands/extract.md` says when to
run each.

## `state.py` — the queue

| Subcommand | Does |
|---|---|
| `init --format <fmt>` | creates `input/` (exit 1 with an `error:` line if it cannot) and `runs/state.json`, adds each new supported `input/` file as `pending` (image extensions become `input_format: "image"`). A file whose content changed (`input_sha256`) is queued again from nothing: `work/<doc>/`, `output/<doc>/` and `output/<doc>.zip` are deleted, so old ocr/vision shards cannot outrank the new extraction. Two inputs with one name: the one `paths.input_file` picks (the scripts' rule) is queued, the other skipped with a warning. A different `--format` updates a pending/retrying entry; a finished one keeps its status and gets a warning naming the `assemble.py` command that re-renders it |
| `next [--doc <name>]` | prints the next `pending`/`retrying` document in `input/` order, or nothing |
| `reject --doc <name> --reason <text>` | `needs-human` with the reason (triage's `error:` line) |
| `set-lang --doc <name> --lang-flag <f> [--tessdata-prefix <p>]` | records `ensure_language.py`'s result |
| `decide --doc <name> --max-attempts <n>` | applies `output/<doc>/grade-report.json` (rules below) |
| `reopen --doc <name> --pages <list> [--tier text\|ocr\|vision]` | sends pages of a `passed` or `needs-human` document back through the loop as `retrying` (a rescan or a script patch changed them). Each page keeps its merged tier unless `--tier` names one; a lower `--tier` deletes the page's higher body shards, so paid vision work is only dropped on request. Always deletes the pages' grade shards. A page with no body shard (a rejected document) is refused. The attempt counter goes on and a new attempt record opens; `attempt_base` makes `--max-attempts` count from the reopen |
| `summary` | status counts, needs-human reasons, auto-accepted documents, warning counts |

Writes are atomic (temp file, then rename). `next` opens an attempt
record (`started_at`) when it picks a document, and `decide` opens the next
one when it returns `retrying`; `decide` and `reject` close it
(`finished_at`, `status`, `score`, `cost_usd`, and on a retry the
`escalated_pages` with their reasons).

`cost_usd` is what the Claude Code session spent during the attempt,
orchestrator and subagents together: [ccusage](https://github.com/ryoppippi/ccusage)'s
total for the session (`ccusage session --id $CLAUDE_CODE_SESSION_ID --json`)
at the close minus the total at the open (`cost_at_start`, `session_id`).
It is `null` when `ccusage` is not on `PATH`, `CLAUDE_CODE_SESSION_ID` is
not set, or the attempt was resumed in another session. Everything the
session does in that window counts, including chat with the user. A queue
entry:

```json
{"status": "retrying", "attempt": 1, "input_format": "pdf", "format": "md",
 "escalated_pages": {"3": {"tier": "vision", "recheck_images": false, "body": true, "reason": "second paragraph missing"}},
 "lang_flag": null, "tessdata_prefix": null, "warnings": [], "reason": null, "grade_report": null,
 "input_sha256": "9f2c..."}
```

### Decision rules (`decide`)

A page's current tier is the tier it was actually extracted at
(`elements.json`), so an extractor that fell back from OCR to vision on its
own is counted at `vision`.

1. The report's `warnings` are recorded in the entry, whatever the outcome.
2. `overall_passed` → `passed`.
3. Otherwise `attempt += 1`, then each failure is sorted:
   - Gate `furniture_absent` or `toc_headings_match` failed → needs a human.
     Their input is deterministic script output: the same tier gives the
     same result, and a higher tier has no TOC-driven heading levels.
   - Gate `figures_complete` failed → each page in its `pages`: same tier,
     `recheck_images`, `body: false` (the body is not extracted again), the
     gate's `detail` as reason.
   - Gate `ocr_confidence_floor` or `text_layer_coverage` failed → each page
     in its `pages` goes to `vision`, the gate's `detail` as reason.
   - Any other failed gate is document-level and names no page: needs a
     human, since a retry cannot fix it.
   - A page tagged with a content issue (`dropped_text`, `hallucinated_text`,
     `wrong_reading_order`, `duplicated_text`, `wrong_heading_level`,
     `table_corruption`) moves one rung up its format's ladder:
     `pdf` text → vision and ocr → vision (text skips OCR: Tesseract writes
     only paragraphs, so a page with a text layer would lose its tables and
     headings), `pptx` text → vision (no OCR rung),
     `image` ocr → vision. Already at the top → needs a human.
     `docx`/`xlsx`/`html` → needs a human at once: extraction is
     deterministic and there is no rendered page, so a retry gives
     byte-identical output.
   - A page tagged `split_paragraph` → needs a human: page-break joins are
     a script rule (`lib/elements.py`), so no tier changes the result.
   - A page tagged only `missing_image`/`bad_caption`/`bad_mermaid` → same
     tier, `recheck_images`, `body: false`. This retries for every format,
     except `missing_image` on `docx`/`xlsx`/`html` → needs a human: the
     format's extract script drops the same image again.
     A page escalated for both its body and its images keeps `body: true`.
   - The reason is the grader's `reason` text from the grade shard, or the
     tags when the grader wrote none.
4. Status: a page to retry and `attempt < max_attempts` → `retrying` with
   `escalated_pages`, whose grade shards are deleted: `merge_grades.py`
   then refuses to pass a page the retry did not regrade. Anything that
   needs a human is kept in `reason` meanwhile; it comes back from the next
   grade, since the gates rerun and unescalated pages keep their grade
   shards. Else anything that needs a human (a needs-human gate, a
   document-level gate, a content issue with no rung left) → `needs-human`
   with all reasons. Else `attempt >= max_attempts` → `needs-human`. Else no
   page to retry (a low score without tags) → `needs-human`, since a retry
   would re-run nothing.
5. Auto-accept: a `needs-human` outcome (no retry left that could change
   it) becomes `passed` when every gate passed, the score meets the
   threshold, and every page with issues is marked `image_only` by its
   grader or tagged only with `lib/grades.py`'s `NO_LOSS_ISSUES`
   (`duplicated_text`, `wrong_reading_order`, `split_paragraph`,
   `bad_caption`, `bad_mermaid`), never `missing_image`, and every failed
   gate is in `NO_LOSS_GATES` (`toc_headings_match`, `furniture_absent`:
   no tier changes them and they lose no content). A document whose only
   problem is such a gate is accepted on it alone. The entry
   records `accepted`: `by: "scriptorium"`, `decision`, `reason`, `pages`
   and the `defects` text that would have gone to a person. `summary`
   lists these under `accepted`. Dropped or invented text, a table
   defect, a wrong heading level, a missing figure and any other failed
   gate (an empty page, a missing asset, low text coverage) always go to
   a person.

## `lessons.py` — what this run has learned

```bash
lessons.py add --batch <id> --doc <d> --tag <rubric tag> --pattern <text> --action <text> --check <text> --pages <list> --tier text|ocr|vision --source grader|extractor|fixer
lessons.py add --batch <id> --doc <d> --tag <tag> --source fixer --lesson-id <id> --status patched|patch-rejected
lessons.py merge             # writes runs/lessons/lessons.md; prints "<id> <doc> <tag> pages=<k> <status>" per lesson, "candidates: <id> <id>" per overlap
lessons.py fixer --doc <d>   # {"run": bool, "lessons": [ids], "pages": [...]}
```

A lesson is a defect a grader, extractor or fixer found: its rubric tag,
how to recognise it (`pattern`), what an extractor does about it
(`action`), what a grader checks (`check`), its pages and tier. Each agent
writes only `runs/lessons/<batch>.json`, so its id is `<batch>.<n>`, and a
status change is a record in the writer's own shard. `merge` keeps two
lessons with the same doc, tag and shared pages, and names them as
candidates for the fixer. `fixer` is due when the document's open lessons
with one tag span 3 pages or more and one of them is at tier `text`, once
per document (`runs/lessons/fixer-<doc>.json` marks it done). Lessons may
quote the document: they stay in `runs/`. `state.py init` deletes them, and
the overlay copies, when no document was open before it: a new run.

## `overlay.py` — run-local script patches

```bash
overlay.py init                                        # copy the plugin to runs/overlay/work and runs/overlay/live (once per run; again after a plugin upgrade)
overlay.py root                                        # the run's scripts root: the plugin, or runs/overlay/live once a patch is accepted
overlay.py check --doc <d> --pages <list> --lessons <id> [<id> ...]  # {"accepted": bool, "reason": str, "changed_lesson_pages": [...], "eval": "ran" | "skipped: installed plugin" | "not run"}
```

The `fixer` agent edits `runs/overlay/work`; the run's scripts use
`runs/overlay/live` once it holds an accepted patch (`live/ACCEPTED`,
`paths.scripts_root`). `init` copies `tools`, `lib`, `tests`, `agents`,
`examples`, `commands` and `pyproject.toml`, and records every file's
sha256 for the plugin and for `live` in `runs/overlay/manifest.json`. The
`uv` project stays the plugin's. `check` decides; the fixer's own report
has no say:

0. The plugin still hashes as at `init`, and nothing sits at the top of
   `work` or `live` outside the copied folders (a `conftest.py` there
   would run with the gate's tests). Every protected file, in `work` and
   in `live`, matches the plugin itself, and `live` matches the manifest:
   both sit where the fixer can write. Every file that differs between
   `work` and `live` sits under `tools/extract-text/`,
   `tools/extract-images/` or `lib/` (not `grades.py`, `paths.py`,
   `shard_compare.py` or `elements.py`); a new file there or as
   `tests/test_*.py`; nothing deleted. Triage, assembly, grading, the
   rubric, the agents and every existing test are protected, so a patch
   cannot pass by loosening a gate, the score or a test, or by a change
   the shard comparison cannot see. No change at all: `no change`.
1. pytest from `work` on the new tests (at least one) and every existing
   test file that names a changed file's module as a whole word, stopping
   at the first failure. Not the whole suite: it takes
   minutes per gate.
2. `evals/extraction/run.py --plugin work` at its floors, when the plugin
   is a repo checkout (`--plugin-dir`); otherwise `skipped: installed
   plugin`.
3. The extraction scripts from `work` run again in
   `runs/overlay/scratch/<doc>` (triage not rerun: `triage.json` and
   `toc.json` copied) on the document's pages that passed their grade and
   the lesson pages, and on every page of earlier passed PDFs. Compared
   with `lib/shard_compare.py` (fields an agent wrote are left out), a
   changed page that is not a lesson page fails the gate.
4. At least one lesson page must change. Those pages get the new text
   shard (and image shard, if its script fields changed) and lose their
   grade shard, so wave 2 extracts and grades them again.

Pass: `patches/<n>.diff` (the change, its test included) and
`patches/<n>.json` (the check's result; the report shows a skipped eval),
`work` copied
to `live`, the lessons `patched` (`runs/lessons/fixer-<doc>.json`). Fail:
`work` reset to `live`, the lessons `patch-rejected`; their pages escalate
through `decide` as before. A check that crashes is a fail, its reason
`gate crashed: ...`. When `init` finds the plugin changed since the
overlay was made (an upgrade), it starts the overlay again from the new
plugin: an accepted patch is dropped, its diff kept. A rerun at tier `text` here does not count as
an attempt. One check on the 5-page `sample.pdf` with no related tests
and no eval took 1.8 s (2026-12-03); the related tests and the eval add
their own time.

## `findings.py` — suggested corrections from passed documents

```bash
findings.py --doc <name> --dest <dir>   # {"doc": ..., "findings": ["<dir>/<doc>-p<N>", ...]}
```

Run by the orchestrator for a `passed` PDF when `/scriptorium:extract` has
`--findings <dir>`. A page that failed its grade at `text` or `ocr` and
passed at `vision` is a script defect with an answer the grader accepted.
Each lands in `<dir>/<doc>-p<N>/`: `page.pdf` (the source page),
`reference.md` (the passing page), `script.md` (the scripts' output) and
`finding.json` (source, page, tiers, every escalation reason,
`"status": "suggested"`). The reference is a vision transcription: review
it before committing. `evals/extraction/run.py` scores every finding folder
in `evals/findings/`. Exits 1 for a document that is not `passed`; a
non-PDF document gives no findings.

## `report.py` — the end-of-run report

```bash
report.py   # {"report": "output/report.html", "documents": n, "passed": n, "needs_human": n}
```

Run once when the queue is empty. Writes one self-contained HTML file (no
scripts, light and dark mode) from `runs/state.json` and each document's
`grade-report.json`, `elements.json` and `toc.json`: summary tiles
(documents, passed, needs a human, pages, furniture graphics, images,
charts, tables, attempts, extraction time), a row per document with its
page-grade strip, and per document its reason, its contents (`toc.json`'s
entries, else the extracted headings), a page table (tier, furniture,
images, charts, tables, score, issues, the grader's reason), attempts
(start, time, outcome, score, escalations with reasons), failed gates and
warnings. Under the title it lists the versions used: scriptorium,
Python, PyMuPDF, pdfplumber, Tesseract, LibreOffice and ccusage ("not
installed" when missing). A chart is a figure read into a `data_table`; furniture counts
the graphics shown once (page 1's `furniture_images`). Time is the sum of
attempt durations, from `next` to `decide`/`reject`; it is not split by
phase. A document's cost is the sum of its attempts' `cost_usd`, shown in
its row and details; "–" when any finished attempt has none. All document text is HTML-escaped.

## `plan.py` — what needs an agent, and batch sizes

```bash
plan.py --doc <name> --stage scripts                  # {"extract_text": [...], "extract_images": [...]} or {"format_extract": [...]}
plan.py --doc <name> --stage extract [--max-pages n] [--no-describe]  # {"agent_free_pages": n, "batches": [...], "over_budget_pages": [...], "stale_pages": [...]}
plan.py --doc <name> --stage grade   [--max-pages n]  # {"text_mode": false, "batches": [{"pages": [...]}], "over_budget_pages": [...]}
```

The page set is the attempt's: every page on attempt 0, the escalated pages
on a retry.

- **scripts**: deterministic extraction the orchestrator runs itself.
  Attempt 0: `extract_text` for text-tier PDF pages, `extract_images` for
  every PDF/image page, `format_extract` for every pptx/docx/xlsx/html page.
  A retry re-runs the image step of `recheck_images` pages, and
  `extract_text` only for a page escalated at tier `text` with `body:
  true`, which only `reopen` writes (a content escalation never goes back
  to `text`).
- **extract**: run after the scripts. A page needs an extractor only for an
  `ocr`/`vision` body or an image element without a `description`; the
  rest are `agent_free_pages`. Each extract batch carries `pages`, `tiers`,
  `recheck_images` and, on a retry, `reasons`. A `body: false` page is
  left out of `tiers` and costs no body turns: the extractor only redoes
  its images. On a retry, a `recheck_images` page whose image shard is
  older than the attempt's `started_at` is listed in `stale_pages` with a
  `warning:` on stderr and is not counted agent-free: the scripts stage
  has not rewritten it yet, so run that first and plan again.
- **grade**: every page of the set for `pdf`/`pptx`/`image`; `text_mode:
  true` with no batches for `docx`/`xlsx`/`html`.

**Waves** (`--wave 1|2`, attempt 0 of a PDF only; elsewhere ignored with
a `warning:`): wave 1 is the riskiest pages (`triage.json`'s per-page
`risk` and `signals`): the highest-risk page of each signal present, then
the rest by risk, 15% of the pages, at least 5 and at most 30. The scripts
stage runs on every page first, without `--wave`. `--stage extract --wave
1` and `--stage grade --wave 1` cover wave 1. Wave 2 is read from disk:
`--stage extract --wave 2` is every page that still needs agent work (a
wave-1 page whose body shard exists costs no body turns, but an image a
patch reset is described again), `--stage grade --wave 2` every page
without a grade shard, and `--stage scripts --wave 2` the pages outside
wave 1, which the orchestrator reruns only after `overlay.py` accepted a
patch.

Batches are contiguous whole pages: `describe_image.py` rewrites a page's
image shard, so two agents on one page would race. Pages are packed
greedily into a turn budget of 60% of the agent's `maxTurns` (read from
`agents/extractor.md` and `agents/grader.md`). The remaining 40% absorbs
retried calls and the summary. Estimated turns:

| Work | Turns |
|---|---|
| `ocr` body (shared OCR call plus a possible vision fallback) | 2 |
| `vision` body | 3 |
| image without description, with caption or `figure_text` | 2 |
| image without description, caption or `figure_text` (zoom and transcribe) | 3 |
| grading a page | 2, plus 1 per figure |

A page whose work alone exceeds the budget gets its own batch and is listed
in `over_budget_pages`.
