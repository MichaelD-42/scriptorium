# Architecture — the loop

This document covers the elastic loop itself: why the agent tree has the
shape it does, how the orchestrator drives a document through it, and how
failures turn into targeted retries. For the tools/scripts/schemas that
implement each step, see [`tooling.md`](tooling.md). The C4 model
(context, containers, scripts, one attempt, one grader eval run) is
[`c4/workspace.dsl`](c4/workspace.dsl): open it in Structurizr Lite with
`docker run -it --rm -p 8080:8080 -v "$PWD/docs/c4:/usr/local/structurizr" structurizr/lite`.
Check it after an edit with
`docker run --rm -v "$PWD/docs/c4:/w" structurizr/structurizr validate -workspace /w/workspace.dsl`
(silent with exit 0 when valid).

## Elastic Loop mapping

> Intent opens the loop. Context grounds it. Backpressure keeps it useful.
> Verification closes it.

| Elastic Loop concept | This plugin |
|---|---|
| Intent opens the loop | `/scriptorium:extract` sets doc (or the whole `input/` queue), format, `--max-attempts`, optional `--batch-size` cap |
| Context grounds it | the input document, per-page rendered PNGs, per-page shards; for a PDF, triage's pre-analysis first (detection scopes and known quirks, each with the measure the scripts apply) |
| Backpressure (structural/hard) | `grade-output`'s `gates.py` — empty pages, dangling asset refs, OCR confidence floor, figures complete, plus checks that only find something on PDFs: every text-layer word in the output (dropped text on a text-tier page, caught without a grader), furniture removed and TOC headings matched (only PDF triage detects furniture and a TOC) |
| Backpressure (product/soft) | `grade-output/rubric.md` — reading order, dropped/hallucinated/duplicated text, data-table integrity, headings, captions, paragraphs kept together across page breaks; visual layout is not graded. The grader only tags; the score is computed from the tags (`lib/grades.py`). Pass threshold (0.85) is hardcoded in `merge_grades.py`, not a CLI flag; a blocking tag (wrong body text, a missing image, a split paragraph) fails the document whatever the average |
| Verification closes it | the `grader` role — independent of `extractor`, never grades its own work |
| Loop sizing | each format's triage script classifies the document `loose` (all text tier, no visuals) or `tight` (expect escalation) |
| Elastic escalation | text (PyMuPDF, native) or OCR (Tesseract, scans) → vision (Claude); a text page skips OCR |
| Retained feedback | a failed grade's per-page failure taxonomy drives exactly which pages escalate to which tier on retry — not a blind re-run. Across documents (`--findings`): a page that failed at a script tier and passed at vision is saved as a suggested correction, scored by the extraction eval until the scripts get it right, and turned into a pre-analysis quirk with a measure |
| Harness engineering | environment bootstrap, page sharding, and the context-rot rule below — the loop only works if the scaffold around the model is sound |

## The two-level agent tree (why there are only two agent *roles*)

Claude Code subagents are a two-level tree: the orchestrator (root) spawns
subagents, but a subagent **cannot spawn its own subagents**. So the
orchestrator is the only spawner, and `extractor`/`grader` are **roles it
spawns many times in parallel**, once per page batch of a document — not
five different specialist agents taking turns. Specialization still exists;
it just lives in the *tools* each role runs (text vs. OCR vs. vision vs.
images), not in five separate agent identities.

```mermaid
flowchart TD
    O["orchestrator<br/>(/scriptorium:extract)"]
    O -->|batch 1| E1[extractor]
    O -->|batch 2| E2[extractor]
    O -->|batch N| E3[extractor]
    O -->|batch 1| G1[grader]
    O -->|batch 2| G2[grader]
    O -->|batch N| G3[grader]
    E1 -. "cannot spawn<br/>subagents" .-x X1[ ]
    style X1 fill:none,stroke:none
```

## Context-rot prevention

Each `extractor`/`grader` subagent has its own isolated context window. Page
images, full element lists, and raw script output all stay inside the leaf
that produced them; only a compact summary comes back to the orchestrator.
The orchestrator's own context stays small no matter how many pages or how
many retries a document takes — it reads script stdout (paths/counts) and
`grade-report.json`/`state.json`, never bulk content. If the orchestrator is
ever about to `Read` a page image or `elements.json` directly, that's a bug:
that's a subagent's job.

## The orchestrator queue loop

`commands/extract.md` (`/scriptorium:extract`):

1. **Bootstrap** the environment once (`setup-environment`), before the queue
   loop starts.
2. **Pick** the next document with `status` `pending` or `retrying`
   (`queue-state`'s `state.py next`; only `state.py` writes
   `runs/state.json`). None left → write `output/report.html` (status,
   attempts, time and cost per document) and stop.
3. **Triage / resume** — attempt 0 runs the format's triage script (pure classification, no
   agent needed; an unreadable input fails here and goes to a human); a
   retry reuses `escalated_pages` from state instead of re-triaging. If any page needs OCR/vision and the document's OCR language
   hasn't been resolved yet, resolve it once via `ensure_language.py`.
4. **Extract — scripts first, then parallel batches**: for the pages to
   (re-)extract (all pages on attempt 0, only `escalated_pages` on retry),
   the orchestrator runs the deterministic extract scripts itself. Then
   `plan.py` batches only the pages that still need judgment (an OCR/vision
   body, an image without a description), each batch sized to fit an
   extractor's turn limit, and one `extractor` per batch is spawned **in a
   single message** so they run in parallel. A text-only page never costs an
   agent. Each writes only its own pages' shards — race-free by construction.
5. **Merge and assemble** (deterministic scripts, not agents): `merge.py` →
   `assemble.py` → `gates.py`. `merge.py` recombines every page's shards, old
   and new, so a retry that only touched 2 pages still produces a complete
   document.
6. **Grade — parallel batches**: same page-set rule as extraction, batched
   by `plan.py` by figure count, one `grader` subagent per batch, spawned in parallel, each judging the
   assembled output against the rendered pages. `merge_grades.py` combines
   every batch's shards into `grade-report.json`.
7. **Decide** (`state.py decide`, a script): `overall_passed` (gates AND
   rubric) → `passed`, next document. Otherwise escalate (below),
   `status: retrying` (which opens the next attempt), loop back to step 4 — or `status: needs-human` at
   `max-attempts`, or when nothing page-level is left to retry. A failure
   only a human can fix (no tier left, a page-break join, a document-level
   gate) does not stop the other pages' retries: it rides along in the
   entry's `reason` and decides the document once those retries are done.

```mermaid
flowchart TD
    Start(["/scriptorium:extract"]) --> Bootstrap[bootstrap environment]
    Bootstrap --> Pick{"pending/retrying<br/>doc in queue?"}
    Pick -- no --> Done([report + stop])
    Pick -- yes --> Triage["triage / resume<br/>(script, attempt 0 only)"]
    Triage --> Extract["extract: parallel<br/>extractor batches"]
    Extract --> Merge["merge + assemble + gate<br/>(scripts)"]
    Merge --> Grade["grade: parallel<br/>grader batches"]
    Grade --> MergeGrades["merge_grades.py<br/>-> grade-report.json"]
    MergeGrades --> Decide{overall_passed?}
    Decide -- yes --> Passed["status: passed"] --> Pick
    Decide -- "no, attempts left" --> Escalate["escalate failing pages<br/>(retained feedback)"] --> Triage
    Decide -- "no, attempts exhausted" --> Human["status: needs-human"] --> Pick
```

## The escalation ladder and retained feedback

Body extraction has three tiers: **Tier 1 text** (PyMuPDF, cheap,
deterministic) → **Tier 2 OCR** (Tesseract, local) → **Tier 3 vision**
(Claude reading the rendered page directly). A document is only as expensive
as it needs to be: triage starts every page at the cheapest tier that
should work, and only a failed grade bumps a page up.

```mermaid
flowchart LR
    T["Tier 1: text<br/>(PyMuPDF)"] -->|"content wrong<br/>(skips OCR)"| V["Tier 3: vision<br/>(Claude reads the PNG)"]
    O["Tier 2: OCR<br/>(Tesseract; triage: no or garbled text layer)"] -->|"confidence < 0.5,<br/>or content wrong"| V
    V -->|"still failing"| H["needs-human<br/>(no tier left to try)"]
```

When a grade fails, the grader's per-page failure taxonomy — not a blind
re-run — decides what happens next:

| Failure tag | Effect on retry |
|---|---|
| `dropped_text`, `hallucinated_text`, `wrong_reading_order`, `duplicated_text`, `wrong_heading_level`, `table_corruption` | move that page's body tier up to `vision` (`text → vision`, `ocr → vision`). A text-layer page skips OCR: Tesseract writes only paragraphs, so its tables and headings would be lost |
| a page already at `vision` still failing | don't retry that page again — the document goes `needs-human` once no other page is left to retry |
| `split_paragraph` | `needs-human`: page-break joins are a script rule (`lib/elements.py`), so no tier changes the result |
| `missing_image`, `bad_caption` | body tier unchanged; set `recheck_images: true` so the next `extractor` batch redoes just the image step |

Each escalation records the grader's actual `reason` text alongside it in
`runs/state.json` — that's what makes this retained feedback instead of a
blind retry, and what the next `extractor` batch is told directly.

## In-run learning: waves, lessons and the fixer

When one script defect hits many pages, the loop used to pay for it on
every page: each failed page went to vision. Now a PDF's first attempt
extracts and grades its riskiest pages first (wave 1, from triage's
per-page `risk` and `signals`). Graders and extractors write each new
defect as a lesson (`queue-state/scripts/lessons.py`, one shard per
agent), and every later agent of the run reads the merged `lessons.md`.
A grader treats a lesson as a checklist item, never as an excuse.

When a document's open lessons with one tag span 3 or more pages (graders
in parallel batches each write their own lesson for one defect) and a
script made at least one of their bodies, the orchestrator spawns one
`fixer` for the document. It patches the extraction code in the run's overlay copy of the plugin, with
a failing test first. `overlay.py check` then decides, without trusting
the fixer: protected files (triage, assembly, grading, the rubric, the
score, the paths, the shard comparison, agents, existing tests) must match
the plugin in both overlay copies, the plugin itself must hash as before, the
new and related tests must pass, the extraction eval must hold (in a repo
checkout), and a scripts rerun may change no page that passed its grade
except the lesson's pages. An accepted patch becomes the run's scripts
root; the wave-2 pages are re-extracted with it, and the lesson's pages
are graded again. A rejected one changes nothing, and those pages
escalate through `decide` as before. Lessons and patches never leave
`runs/`: a person reviews a patch (`runs/overlay/patches/<n>.diff`) and
ports it with a synthetic test.

## Why shards, not one shared file

An earlier version had every extraction script read-modify-write one
`elements.json` per document — a lost-update race under concurrency, since
two parallel writers can silently clobber each other's pages. Now every
extractor/grader subagent **writes only its own page(s)' shard files**
(`work/<doc>/shards/page{N}.{text|ocr|vision|image}.json`,
`output/<doc>/grade-shards/page{N}.json`) and never reads or touches another
page's or another batch's shard. Two deterministic scripts (`merge.py`,
`merge_grades.py`) combine everything afterward — no locking needed, because
nothing is ever shared while it's being written.
