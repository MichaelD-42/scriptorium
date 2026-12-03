# In-run learning: risk-first waves, a lesson file, script patches

Status: draft for review, 2026-12-03.

## Why

When a defect hits many pages, the extraction loop pays for it once on every
page. In a cold run on a long document, about half of the pages failed the
first grade, and most of those failed for one script defect (bold labels at
body size made into headings). The retry sent nearly every failed page to the
vision tier, one agent extraction each. One script defect turned into dozens
of agent extractions.

Lessons reach the scripts today only offline. `--findings` saves the
corrections, and later someone changes the scripts. That offline step also
tunes the scripts to the documents already seen.

The goal: a defect found on the first pages is fixed once, and the pages
that come after it no longer have it.

## Goals

- **Risk-first order.** Triage ranks the pages by how likely they are to
  fail. The riskiest pages are extracted and graded first, as wave 1.
- **A lesson file.** Every defect a grader or extractor finds is written
  down once, as a lesson. Every extractor and grader in the run reads the
  lessons before it starts its batch.
- **Script patches during the run.** A defect that a script causes on many
  pages is fixed by patching the script. The fix happens in a copy of the
  plugin that belongs to the run. The pages still to come run the patched
  script at the cheap tier instead of going to vision.

## Non-goals

- **Lessons kept across runs.** Lessons stay with the run (the user's call,
  2026-12-03). They may quote the document, so they never leave `runs/`.
- **Grading a sample of pages.** Every page is still graded. Sampling is a
  separate cost lever.
- **Patches committed to the plugin automatically.** A patch reaches the
  repo only after a person reviews it and ports it.

## Anti-goals: failure even if it works

- Graders become lenient. A grader that reads "known issue" and lets the
  defect pass breaks the independence of the grade.
- A patch fixes the target pages and quietly makes pages that already
  passed worse.
- Customer text reaches the scriptorium repo, which has a GitHub origin.
  This covers patches, tests and lessons.
- Wall time grows more than the saved retry attempt is worth.

## Constraints from the repo (AGENTS.md)

- **Only the orchestrator spawns agents.** The patcher is a new agent role,
  `fixer`, and the orchestrator starts it between waves.
- **Shards, not a shared file.** Agents never write one shared lesson file.
  Each agent writes its own lesson shard. A script merges the shards into
  the file everyone reads.
- **Context-rot rule.** The orchestrator reads only the one-line summaries
  that the lesson and overlay scripts print. It never reads the lessons
  themselves.
- **Graders tag, scripts score.** A lesson names its defect with a rubric
  tag. The score stays `score_from_issues`.
- `tests/test_prompt_contract.py` must cover every new script, subcommand
  and flag that the command or agent prompts name.

## Approaches considered

- **A. Switches as data.** A defect is matched to a known switch, which is
  set for the document. This is safe and testable, but it covers only
  defect types that already have a switch.
- **B. An agent patches the script code during the run.** This covers new
  defect types too, but it needs guard rails so a patch cannot break pages
  that already passed.
- **C. Canary only.** If a risk-first sample shows a repeated defect, the
  run stops and a person fixes it offline. This needs the least code, but
  the run itself learns nothing.

**Picked: B plus a shared lesson file (the user's call, 2026-12-03).** The
guard rails below are the agent's proposal, which the user accepted in
outline.

## Design

### 1. Risk ranking in triage

`pdf-triage/scripts/triage.py` adds a `risk` score and its `signals` to
each page in `triage.json`. The signals come from detectors that already
exist or are cheap to add:

- `heading_in_block` or bold runs at body size
- a frame-table candidate or a table that pdfplumber finds
- the page is in `bitmap_pages`
- dense vector drawings
- an image repeated across pages
- tier `ocr`
- a quirk from the pre-analysis

`plan.py --stage extract --wave 1` takes the top-ranked pages. It also
makes sure each signal that occurs in the document is present at least
once. The size is about 15% of the pages, at least 5 and at most 30 (the
agent's call, to tune). `--wave 2` takes the rest. Formats other than PDF
keep a single wave.

### 2. Waves in the orchestrator

For attempt 0 only:

1. Wave 1: scripts, then agents, then merge, assemble and gates, then
   grade.
2. Lesson merge, then the fixer when it is triggered (section 4).
3. Wave 2: the rest of the pages, with the lessons and the overlay if a
   patch was accepted. Then merge, assemble, gates and grade on the wave-2
   pages, plus the wave-1 pages that a patch changed.
4. `decide` runs on the whole document as it does today.

Retries (attempt 1 and later) run as today. They read the lessons too, and
they use the overlay.

### 3. The lesson file

- **Shards.** Agents write lesson shards to
  `runs/lessons/<batch-id>.json`. Writes go through a script,
  `queue-state/scripts/lessons.py add`, which checks the schema.
- **Merge.** `lessons.py merge` folds the shards into
  `runs/lessons/lessons.md` and prints one summary line per lesson:
  id, tag, page count, status.
- **Lesson fields:**
  - `id`
  - `doc`
  - `tag` (from the rubric taxonomy)
  - `pattern`: how to recognise it on a page
  - `action`: what an extractor does about it
  - `check`: what a grader checks
  - `pages`
  - `tier`
  - `source` (grader, extractor or fixer)
  - `status` (open, patched or patch-rejected)
- **Merging rule.** Two shards are the same lesson when their doc and tag
  match and their patterns overlap. `merge` lists the candidates. The fixer
  confirms when it runs, and a plain merge keeps both entries (the agent's
  call: no LLM inside a script).
- **Scope.** Lessons cover the whole run, across documents, and each lesson
  names its doc. The run's lessons are deleted when the run's `runs/`
  folder is deleted.
- **Extractors** read `lessons.md` before their batch. They apply each
  `action` whose `pattern` they see, and they write a shard for any new
  defect they notice in the script-tier body they are building on.
- **Graders** read `lessons.md` as a checklist. Their prompt says that a
  lesson never excuses a defect: when the pattern shows on a page, the page
  is checked for it and tagged as usual. Graders write a lesson shard for
  every tag they give that no lesson names yet.
- `report.py` lists the lessons per document.

### 4. Script patches (the fixer)

**Trigger.** The fixer runs at most once per document, right after wave 1
of attempt 0 (the agent's call). It starts when at least one open lesson of
the current document meets both conditions:

- the lesson has at least 3 pages (the agent's call), and
- at least one of those pages was extracted at tier `text`, so a script
  made its body.

A lesson that has only `ocr` or `vision` pages is not something a script
patch can fix, so it stays an agent-level lesson. A document's trigger
counts only that document's own lessons. Open lessons from documents that
have already passed do not trigger the fixer.

**One fixer for all of a document's lessons.** All of the document's
triggered lessons go to a single fixer agent, which handles them in one
patch and one gate (the agent's call). One agent working on one folder keeps
the shards invariant and needs only one gate run.

**Overlay.**

- `queue-state/scripts/overlay.py init` copies the plugin's `tools/`,
  `lib/`, `tests/`, `agents/` and `examples/` into `runs/overlay/`. `plan.py`
  reads `agents/`, and the test fixtures need `examples/`. It does not copy `.venv`, and
  the run keeps using the plugin's `uv` project for its dependencies.
- The `lib` imports are relative, so the scripts run from the copy
  unchanged.
- From the moment a patch is accepted, the orchestrator uses
  `runs/overlay/tools/...` in place of `${CLAUDE_PLUGIN_ROOT}/tools/...`
  for every script call in the run.
- The agents use the overlay too. Every extractor and grader brief gets a
  `scripts root`, which is either the plugin root or `runs/overlay`. The
  agent prompts name their scripts relative to that root, so agent-called
  code such as `ocr.py`, `write_vision_page.py` and `lib/` runs the same
  version as the orchestrator's scripts. `test_prompt_contract.py` covers
  the new brief field.

**The fixer agent** (`agents/fixer.md`, Sonnet, the same tier as the other
two roles; the agent's call). It gets the document's triggered lessons and their pages. Steps:

1. Read the lesson. Look at one or two of its pages: the page image, the
   elements and the script.
2. Write a failing test in `runs/overlay/tests/` that reproduces the
   defect.
3. Patch only the extraction side:
   - `tools/extract-text/`
   - `tools/extract-images/`
   - `tools/assemble-output/`
   - `lib/`, except `lib/grades.py`
4. Return a summary of what it changed and why.

It never edits the plugin itself.

**Protected files.** Everything outside that list is protected:

- triage, because a triage patch would change the tiers and the wave split
  in the middle of a run
- `grade-output/`, the rubric and the gates
- `lib/grades.py`
- `agents/`
- every existing test

The fixer may only add new files under `tests/`.

**Gate.** `overlay.py check` decides. It never trusts the fixer's word.

0. Every protected file still has the same content hash as in the plugin.
   If one doesn't, the patch fails without running anything. This stops a
   fixer from passing by loosening a gate, the score or a test.
1. The overlay's whole test suite passes, the new tests included.
2. The extraction eval (`evals/extraction`, LLM-free) runs on the overlay
   and stays at or above its floors in `corpus.json`. The eval lives at
   the repo root, outside the plugin, so it runs only when the plugin
   comes from a repo checkout (`--plugin-dir`). In an installed run this
   step is skipped, and the report says so (the agent's call). Steps 0, 1
   and 3 still hold.
3. Every page that passed is extracted again with the overlay: this
   document's wave-1 pages, and the pages of documents earlier in the run.
   Only their script-tier bodies are extracted, so this costs no agents.
   The elements are compared with those before the patch:
   - An unchanged page keeps its grade.
   - A changed page that is not one of the lesson's pages fails the gate
     (the agent's call; the strict reading, to be relaxed once there is
     data).
   - A changed page that is one of the lesson's pages is fine.
4. The lesson's pages are extracted again with the overlay. Their changed
   elements go into wave 2's grading.

If the gate passes, the lesson becomes `patched` and the overlay is live.
If it fails, `overlay.py` reverts the copy to the last accepted state, the
lessons become `patch-rejected`, and their pages escalate through `decide`
as today. There is one fixer attempt per document (the agent's call).

**The rerun stays inside attempt 0.** Gate step 4 is the only rerun of the
lesson's pages at tier `text`, and it doesn't count toward
`--max-attempts`. `decide` keeps its rule as it is: a page that still fails
after the patched rerun escalates to the next tier, as today. No
`script_version`. No same-tier exception (the agent's call, simpler than
the exception the first draft had).

**Hand-back.**

- `overlay.py diff` writes each accepted patch as
  `runs/overlay/patches/<n>.diff`. Its test goes with it.
- `report.py` lists the patches next to the lessons.
- A person ports the patch to the repo. The tests they port must use a
  synthetic page, never the customer page. This follows the existing route
  for findings: a pre-analysis quirk plus its measure.

### 5. Files touched

- `commands/extract.md`: the waves, the lesson merge, the fixer step, and
  the overlay root.
- `agents/extractor.md`, `agents/grader.md`: read the lessons, write lesson
  shards, and the checklist-never-excuse rule.
- `agents/fixer.md`: new.
- `tools/pdf-triage/scripts/triage.py`: the risk score.
- `tools/queue-state/scripts/plan.py`: `--wave`.
- `tools/queue-state/scripts/lessons.py` and `overlay.py`: new.
- `tools/queue-state/scripts/plan.py --stage scripts`: on wave 2, the
  lesson's pages that are queued for a rerun at `text`.
- `tools/queue-state/scripts/report.py`: the lessons and patches.
- `lib/paths.py`: the new paths.
- `tests/`: unit tests for the ranking, the wave split, the lesson merge,
  the overlay check (the protected-file hash included), plus the prompt
  contract.
- `docs/architecture.md`, `docs/tooling.md`, `docs/glossary.md` (lesson,
  wave, overlay, fixer), `queue-state/README.md`.
- `/eval-grader` before and after the change to `grader.md`. A drop in
  score means the lessons made graders lenient.

## How we will know it worked

Run the same cold documents again, locally, and compare with the
2026-12-03 run. The baseline figures stay with the documents, outside this
repo.

| Measure               | Baseline                             | Target                  |
| --------------------- | ------------------------------------ | ----------------------- |
| Vision re-extractions | the baseline run's count             | fewer than half of that |
| Tokens and wall time  | the baseline run's totals            | lower                   |
| Blind A/B mean score  | the baseline score, same seed/rubric | not lower               |
| Grader calibration    | the score before the change          | no drop                 |

A target that is not met is reported as measured.

## Related work (a downstream rescan tool)

A downstream project's `extract_rescan.py` reruns the script stages
(triage, extract_text and extract_images) in a scratch folder for every
passed PDF. It compares the shards page by page. It was written to find the
pages that a new plugin release changes. Its author reports that two runs
gave identical shards, which I have not checked. Gate step 3 uses the same
method. Port that comparison into the plugin as one helper that both uses
share, instead of building it twice.

That work also needs the same `plan.py --stage scripts` change: today a
retry never reruns `extract_text` for text-tier pages. It also needs a
`state.py reopen --pages`. Agree with that work which side builds those
first.

## Left to the builder

- The risk signal weights and the wave-size bounds.
- The exact schema of a lesson shard, and the wording of `lessons.md`.
- How `overlay.py check` runs the extraction eval against the overlay
  (a root argument or an environment variable).
- The wall time the full test suite adds to each fixer gate (108 test
  files, not timed). If it is too slow, run the tests of the touched
  folders plus the eval. Keep the protected-file hash and the
  passed-page comparison in full in every case.
