# In-run learning Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use
> superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use
> checkbox (`- [ ]`) syntax for tracking.

**Goal:** A script defect found on a document's riskiest pages is patched once,
in a run-local copy of the plugin, so the document's other pages stay at the
cheap tier instead of going to vision.

**Architecture:** Triage ranks pages by risk. On attempt 0, the agent work and
the grading run in two waves. Graders and extractors write lesson shards, and a
script merges them. After wave 1, at most one `fixer` agent per document patches
a working copy of the plugin. `overlay.py check` accepts the patch or rejects
it, and the agent's own report has no say in that. Everything new is a script or
a prompt. `decide` keeps its rules.

**Tech Stack:** Python 3.12+, uv, pytest, PyMuPDF; Claude Code agent prompts
(Markdown).

**Spec:** `docs/superpowers/specs/2026-12-03-in-run-learning-design.md`

## Global Constraints

- No customer text in any commit, test, fixture, lesson example or commit
  message. Tests use synthetic pages built in the test (fitz) or the generators
  in `examples/`.
- AGENTS.md invariants hold: only the orchestrator spawns agents; one shard per
  writer; the orchestrator reads only one-line summaries; graders tag and
  `score_from_issues` scores; `tests/test_prompt_contract.py` covers every
  script, subcommand and flag the prompts name.
- `decide` gets no new retry rule (spec section 4). The only change is the
  attempt base for `reopen` (Task 2).
- Every run artifact (lessons, overlay, patches) lives under `runs/`, which git
  ignores (Task 3).
- Run every script as
  `uv run --project "${CLAUDE_PLUGIN_ROOT}" python <root>/tools/...`. The `uv`
  project is always the plugin's. Only the scripts root changes.

## Departures from the spec (the agent's calls, to confirm with Michael)

1. **The scripts stage still runs on every page at the start.** Only agent
   extraction and grading run in waves. The reason: `merge_shards` joins
   paragraphs across page breaks, and wave-1 graders would see broken joins next
   to empty wave-2 pages. Script runs cost no agents. After a patch is accepted,
   the wave-2 pages are re-extracted with the overlay
   (`plan.py --stage scripts --wave 2`).
2. **No gates after wave 1, only merge and assemble.** `no_empty_pages` and
   `toc_headings_match` fail on a partly extracted document, and
   `toc_headings_match` goes straight to needs-human. Gates run once, after wave
   2, on the whole document.
3. **Wave 2 is computed from disk, not stored.** Extract wave 2 covers every
   page that still needs agent work: wave-1 pages included, whose image shard a
   patch reset. Grade wave 2 covers every page without a grade shard.
4. **The overlay keeps two copies:** `runs/overlay/work` (the fixer edits it)
   and `runs/overlay/live` (the accepted state that the scripts run). Revert
   means copying `live` over `work`. `check` writes the diff when it accepts a
   patch, so there is no `diff` subcommand.
5. **The gate runs fewer tests.** The full suite takes about 5 minutes (measured
   2026-12-03, 1099 tests). The gate runs the fixer's new tests, plus every
   existing test file whose text names a changed file's stem. The hash check and
   the passed-page comparison always run in full. This is the spec's own
   fallback.
6. **The overlay also copies `commands/` and `pyproject.toml`.**
   `test_prompt_contract.py` reads `commands/`, and pytest reads its markers
   from `pyproject.toml`. Both are protected.
7. **The repeated-image risk signal is dropped** until there is data that it
   predicts failure. The other six signals stay.
8. **`lessons.py fixer --doc`** prints the trigger decision. This keeps the
   trigger rule in a script and out of the prompt.
9. **`evals/extraction/run.py --plugin <dir>`** runs the eval against an overlay
   root.

## Review Focus

- **A patch that changes nothing.** Running `overlay.py init` and then `check`
  with no edit must pass, and it must accept no patch
  (`accepted: false, reason: "no change"`). This is the null-patch control. Test
  in Task 7.
- **Described images count as changes.** A scripts rerun rewrites an image shard
  without its `description`, `mermaid` or `data_table`. A naive compare marks
  every described page as changed and rejects every patch. The compare in Task 1
  ignores agent-owned fields.
- **The fixer edits a protected file, adds a `conftest.py` or edits the plugin
  itself.** Each must fail the gate before any test runs. Tests in Task 7.
- **A grade from before the patch on a page the patch changed.** That grade
  shard must be deleted, or `merge_grades` keeps the old grade. Test in Task 7.
- **A document with fewer than 5 pages, or with one signal on every page.** The
  wave rules must still give a valid split: wave 1 equals the whole document
  when there are 5 pages or fewer. Test in Task 5.

---

### Task 1: Field-level shard compare

**Files:**

- Create: `plugins/scriptorium/lib/shard_compare.py`
- Test: `plugins/scriptorium/tests/test_shard_compare.py`

**Interfaces:**

- Produces:
  `compare(old: Path, new: Path, pages: Iterable[int]) -> tuple[list[int], list[int]]`.
  It returns `(changed, higher)`: `higher` holds the pages that have an `ocr` or
  `vision` shard in `old`. Also
  `script_view(shard: dict | None) -> dict | None`, which is the shard without
  agent-owned fields.

- [ ] **Step 1: Write the failing tests**

```python
def test_description_only_difference_is_unchanged(tmp_path): ...
    # old image shard has description/mermaid/data_table/no_visible_text and
    # caption with caption_source "agent"; new is the same minus those -> changed == []
def test_figure_text_from_agent_is_ignored(tmp_path): ...
    # old figure_text without figure_text_source (agent wrote it), new has none -> unchanged
def test_text_change_counts_only_without_higher_shard(tmp_path): ...
    # page1 text differs, no ocr shard -> [1]; page2 text differs, ocr shard present -> not changed, higher == [2]
def test_image_change_counts_even_with_higher_shard(tmp_path): ...
def test_missing_on_one_side_is_a_change(tmp_path): ...
```

- [ ] **Step 2: Run them and see them fail.** Run:
      `cd plugins/scriptorium && uv run pytest tests/test_shard_compare.py -q`.
      Expected: ImportError.
- [ ] **Step 3: Implement it.** Port `extract_rescan.compare()` (the downstream rescan tool) and compare `script_view` instead of the raw shard. Agent-owned
      fields are the ones `describe_image.py` writes: `description`,
      `data_table`, `mermaid` and `no_visible_text`; `caption` when
      `caption_source == "agent"`; `figure_text` when it has no
      `figure_text_source` and the new side has none. Read the shards with
      `elements.read_shard`.
- [ ] **Step 4: Run the tests and see them pass.**
- [ ] **Step 5: Commit** `lib/shard_compare.py` and its test
      (`feat: field-level shard compare for reruns`).

### Task 2: `state.py reopen` and the text-tier rerun

**Files:**

- Modify: `plugins/scriptorium/tools/queue-state/scripts/state.py` (`decide`,
  `cmd_decide`, `main`, new `cmd_reopen`)
- Modify: `plugins/scriptorium/tools/queue-state/scripts/plan.py:79-88`
  (`scripts_stage`)
- Modify: `plugins/scriptorium/tools/queue-state/README.md`
- Test: `plugins/scriptorium/tests/test_state_reopen.py`, an extended
  `tests/test_plan*.py`

**Interfaces:**

- Produces: `state.py reopen --doc <d> --pages <list> [--tier text|ocr|vision]`.
  It prints `{"doc", "status": "retrying", "attempt", "escalated_pages"}`. The
  entry gains `attempt_base: int`.
- Produces: `plan.py --stage scripts` on a retry lists `extract_text` for every
  escalated page with `tier == "text"` and `body` true.

These rules are what the downstream rescan needs (the downstream rescan session, 2026-12-03):

- [ ] **Step 1: Write the failing tests**

```python
def test_reopen_accepts_passed_and_needs_human(): ...   # status -> "retrying"; pending/retrying/rejected-without-shards -> exit 1
def test_reopen_keeps_each_pages_merged_tier(): ...      # elements.json tiers {1: text, 2: vision} -> escalated {1: text, 2: vision}
def test_reopen_deletes_grade_shards_always(): ...
def test_reopen_lower_tier_deletes_higher_body_shards_only_when_named(): ...  # --tier text on a vision page deletes page2.vision.json; no --tier keeps it
def test_reopen_keeps_attempt_and_appends_attempt_record(): ...  # attempt n -> n+1, attempts list grows, attempt_base == n
def test_max_attempts_counts_from_attempt_base(): ...    # decide with attempt_base=5, attempt=6, max 3 -> retrying, not needs-human
def test_scripts_stage_reruns_text_pages_on_retry(): ...  # escalated {"3": {"tier": "text", "body": True}} -> extract_text [3]
```

A rejected document has no shards: `reopen` refuses a page that has no body
shard.

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.** In `cmd_reopen`, set
      `entry["attempt_base"] = entry["attempt"]`, add 1 to `attempt`, build
      `escalated_pages[str(p)] = {"tier", "recheck_images": True, "body": True, "reason": "reopened"}`,
      call `_close_attempt` if a record is open, then `_open_attempt`, and save.
      In `decide`, change the two `max_attempts` comparisons to
      `entry["attempt"] - entry.get("attempt_base", 0)`. In `scripts_stage` on a
      retry, set
      `text_pages = [n for n, t in tiers.items() if t == "text" and _redo_body(entry, n)]`.
- [ ] **Step 4: Run the queue-state tests.** Run:
      `uv run pytest tests -q -k "state or plan or decide"`. Expected: all pass.
- [ ] **Step 5: Update the docs.** Write down the rules in
      `queue-state/README.md`.
- [ ] **Step 6: Commit**
      (`feat: state.py reopen --pages; retries rerun text-tier pages`).
- [ ] **Step 7: Tell the downstream rescan session** that `reopen` and
      `lib/shard_compare.py` have shipped, and give the commit hash.

### Task 3: Run paths and gitignore

**Files:**

- Modify: `.gitignore` (replace `runs/state.json` with `runs/*`, keep
  `!runs/state.example.json`)
- Modify: `plugins/scriptorium/lib/paths.py`

**Interfaces:**

- Produces: `lessons_dir() -> Path` (`runs/lessons`), `lessons_md() -> Path` and
  `overlay_dir() -> Path` (`runs/overlay`), plus `overlay_work()`,
  `overlay_live()` and `patches_dir()`. Also
  `scripts_root(plugin: Path) -> Path`: `overlay_live()` once that holds an
  accepted patch (the marker file `runs/overlay/live/ACCEPTED`), and `plugin`
  otherwise.

- [ ] **Step 1:** Write a test that `scripts_root` returns the plugin root
      without the marker file and `overlay_live` with it. Run it and see it
      fail. Then implement and see it pass.
- [ ] **Step 2: Check the ignore rules.** Run:
      `git check-ignore runs/lessons/x.json runs/overlay/live/ACCEPTED runs/env.json`.
      Expected: all three print. Also run
      `git check-ignore runs/state.example.json`. Expected: it prints nothing.
- [ ] **Step 3: Commit** (`feat: run paths for lessons and the overlay`).

### Task 4: Risk score in PDF triage

**Files:**

- Modify: `plugins/scriptorium/tools/pdf-triage/scripts/triage.py` (after
  `analysis = pre_analysis.analyze(...)`)
- Create: `plugins/scriptorium/lib/risk.py`
- Test: `plugins/scriptorium/tests/test_risk.py`

**Interfaces:**

- Produces: in `triage.json`, each page gains `"risk": float` and
  `"signals": list[str]`. The possible signals are `bold_body_runs`, `table`,
  `bitmap`, `dense_drawings`, `ocr` and `quirk:<name>`.
- Produces:
  `page_signals(page, body_size, *, bitmap, table_pages, quirk_pages) -> list[str]`
  and `WEIGHTS: dict[str, float]`. The score is the sum of the weights. Any
  `quirk:*` signal weighs `WEIGHTS["quirk"]`.

- [ ] **Step 1: Write the failing tests** on synthetic fitz pages built in the
      test:

```python
def test_bold_line_start_at_body_size_flags_bold_body_runs(): ...   # "Label: text" with bold "Label:" at body size
def test_bold_heading_above_body_size_does_not_flag(): ...
def test_many_drawings_flag_dense_drawings(): ...                    # > DENSE_DRAWINGS (start: 200) paths
def test_ocr_tier_and_bitmap_and_quirk_signals(): ...
def test_risk_is_sum_of_weights(): ...
```

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.** `bold_body_runs` means at least 3 lines
      (`BOLD_RUN_MIN_LINES`) whose first span is bold, within 0.5pt of
      `body_size`, and followed by a non-bold span on the same line. `table`
      means the page is in `frame_tables`, or `page.find_tables()` finds a
      table. That call runs only on pages that `_frame_table_candidate_pages`
      already lists, because it is slow. Start the weights at
      `{"bold_body_runs": 3, "table": 2, "bitmap": 1, "dense_drawings": 1, "ocr": 2, "quirk": 2}`.
- [ ] **Step 4: Run the tests and the extraction eval.** Run:
      `uv run pytest tests -q -k "triage or risk"` and
      `uv run --project plugins/scriptorium python evals/extraction/run.py`.
      Expected: pass, and the eval stays at or above its floors (triage tiers
      are unchanged).
- [ ] **Step 5: Commit** (`feat: per-page risk score in PDF triage`).

### Task 5: Waves in `plan.py`

**Files:**

- Modify: `plugins/scriptorium/tools/queue-state/scripts/plan.py`
- Test: `plugins/scriptorium/tests/test_plan_waves.py`

**Interfaces:**

- Consumes: the triage `risk` and `signals` fields from Task 4.
- Produces: `wave_one(pages: list[dict]) -> list[int]`.
  `plan.py --stage scripts|extract|grade --wave 1|2`. Without `--wave`, the
  output stays as it is today. `--wave` applies only when the format is PDF and
  the attempt is 0. Otherwise it is ignored, with a `warning:` line.
- `--stage scripts --wave 2` lists the pages outside wave 1. The orchestrator
  runs it only after an accepted patch.
- `--stage extract --wave 2` lists every attempt page that still needs agent
  work (the existing `work` computation), minus the wave-1 pages that already
  have their body shard at their tier and all their images described.
- `--stage grade --wave 2` lists the attempt pages that have no grade shard.

- [ ] **Step 1: Write the failing tests**

```python
def test_wave_one_size_15_percent_bounded():  # 100 pages -> 15; 20 pages -> 5; 400 pages -> 30; 4 pages -> all 4
def test_wave_one_takes_highest_risk_then_page_order(): ...
def test_wave_one_covers_every_signal_present(): ...  # a lone `ocr` page with low risk is still in wave 1
def test_wave_one_never_exceeds_cap_for_coverage(): ... # more distinct signals than 30 -> cap wins, highest-risk carrier per signal first
def test_extract_wave_two_includes_wave_one_page_with_reset_image(tmp_path): ...
def test_grade_wave_two_is_pages_without_grade_shard(tmp_path): ...
def test_wave_ignored_for_docx_and_retries(tmp_path, capsys): ...
```

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement `wave_one`.** Size:
      `min(30, max(5, round(0.15 * n)))`, capped at `n`. First take the
      highest-risk page for each signal present. Then fill the rest by
      `(-risk, page_number)`.
- [ ] **Step 4: Run the tests and see them pass.**
- [ ] **Step 5: Commit** (`feat: plan.py --wave for risk-first attempt 0`).

### Task 6: `lessons.py`

**Files:**

- Create: `plugins/scriptorium/tools/queue-state/scripts/lessons.py`
- Test: `plugins/scriptorium/tests/test_lessons.py`

**Interfaces:**

- Produces:
  `lessons.py add --batch <id> --doc <d> --tag <rubric tag> --pattern <text> --action <text> --check <text> --pages <list> --tier <tier> --source grader|extractor|fixer [--status open|patched|patch-rejected] [--lesson-id <id>]`.
  It appends one lesson to `runs/lessons/<batch>.json` (the batch's own shard)
  and checks the tag against the taxonomy in `lib/grades.py`. The lesson's `id`
  is `<doc>:<tag>:<n>`, where `n` is the next free number for that pair across
  all shards.
- Produces: `lessons.py merge`. It writes `runs/lessons/lessons.md` and prints
  one line per lesson: `<id> <tag> pages=<k> <status>`. It also prints a
  `candidates:` line for each pair that shares a doc and a tag and whose pages
  overlap. A later shard with `--lesson-id` sets that lesson's status, so the
  fixer and the overlay update a lesson without writing to another shard.
- Produces: `lessons.py fixer --doc <d>`. It prints
  `{"run": bool, "lessons": [ids], "pages": [ints]}`. `run` is true when an open
  lesson of this doc has 3 pages or more (`FIXER_MIN_PAGES`) and at least one of
  those pages is at tier `text` in triage. It is false when a `fixer` shard for
  the doc already exists, which keeps the limit of one fixer per document.

- [ ] **Step 1: Write the failing tests**

```python
def test_add_rejects_unknown_tag(tmp_path): ...
def test_add_writes_only_its_batch_shard(tmp_path): ...
def test_merge_lists_each_lesson_once_with_status(tmp_path): ...
def test_merge_names_overlap_candidates_but_keeps_both(tmp_path): ...
def test_status_update_shard_overrides_open(tmp_path): ...
def test_fixer_trigger_needs_three_pages_and_a_text_page(tmp_path): ...
def test_fixer_trigger_ignores_other_docs_and_runs_once(tmp_path): ...
```

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.** `lessons.md` is one `##` section per doc, then one
      entry per lesson with tag, pattern, action, check, pages and status. Write
      it with `os.replace` from a temp file, the way `save_state` does.
- [ ] **Step 4: Run the tests and see them pass.**
- [ ] **Step 5: Commit**
      (`feat: lessons.py, run-scoped lesson shards and merge`).

### Task 7: `overlay.py`

**Files:**

- Create: `plugins/scriptorium/tools/queue-state/scripts/overlay.py`
- Modify: `evals/extraction/run.py` (add `--plugin <dir>`, default as today)
- Modify: `plugins/scriptorium/tests/test_furniture_fixture.py:24`,
  `tests/test_furniture_removal.py:32` (read `REPO_ROOT` from `SCRIPTORIUM_REPO`
  when it is set)
- Test: `plugins/scriptorium/tests/test_overlay.py`

**Interfaces:**

- Consumes: `shard_compare.compare` (Task 1);
  `lessons.py add --lesson-id ... --status` (Task 6); `paths.overlay_*` (Task
  3).
- Produces: `overlay.py init`. It is idempotent. It copies
  `tools lib tests agents examples commands pyproject.toml` from the plugin into
  `work` and `live`, skipping `__pycache__` and `.venv`. It writes
  `runs/overlay/manifest.json`, which maps each file path to its sha256 for the
  plugin and for `live`.
- Produces: `overlay.py check --doc <d> --lessons <ids> --pages <list>`. It
  prints one JSON line:
  `{"accepted": bool, "reason": str, "changed_lesson_pages": [...], "eval": "ran"|"skipped: installed plugin"}`.

Gate order. The first failure stops the gate, and a failed gate reverts `work`
to `live`:

0. The plugin's own files still hash as in the manifest. In `work`, a file that
   differs from `live` passes only if it sits under `tools/extract-text/`,
   `tools/extract-images/`, `tools/assemble-output/` or `lib/`, and is not
   `lib/grades.py`. A new file passes only under those folders or as
   `tests/test_*.py`. A deleted file always fails. No change at all gives
   `accepted: false, reason: "no change"`, and the gate reverts nothing.
1. pytest runs from `work`: the new tests, plus every existing test file that
   names a changed file's stem. `SCRIPTORIUM_REPO` points at the repo when the
   plugin is a checkout.
2. When `<plugin>/../../evals/extraction/run.py` exists: `run.py --plugin work`,
   with exit 0 required.
3. For this doc's graded and passed pages, and for every page of documents with
   status `passed`: rerun the scripts from `work` into a scratch folder
   `runs/overlay/scratch/<doc>`. That folder holds a symlink to the input, plus
   copies of `work/<doc>/triage.json`, `toc.json` and `runs/env.json`. Triage
   does not run again. Then compare with `work/<doc>/shards`. A changed page
   outside `--pages` fails the gate.
4. Accept: write `runs/overlay/patches/<n>.diff` (from `difflib`, `live` against
   `work`) and copy `work` to `live`. Write `ACCEPTED`, and update the `live`
   hashes in the manifest. For each lesson page whose scripts output changed,
   copy its text shard into `work/<doc>/shards`. Copy its image shard too if its
   script view changed. Then delete its grade shard. Finally, write a
   `fixer`-source status shard (`patched`, or `patch-rejected` on a failure).

- [ ] **Step 1: Write the failing tests.** Use a tmp project with the synthetic
      `examples/sample.pdf` and a stub plugin root, so the tests never edit the
      real plugin:

```python
def test_init_then_check_without_edit_is_no_change(tmp_path): ...          # null-patch control
def test_edit_to_protected_file_fails_before_tests(tmp_path): ...          # tools/grade-output/..., lib/grades.py, agents/x.md, an existing test
def test_new_conftest_fails(tmp_path): ...
def test_edit_to_plugin_itself_fails(tmp_path): ...
def test_failing_new_test_rejects_and_reverts_work(tmp_path): ...
def test_change_on_passed_non_lesson_page_rejects(tmp_path): ...
def test_accept_writes_diff_live_marker_and_deletes_changed_lesson_grade_shards(tmp_path): ...
def test_eval_step_skipped_for_installed_plugin(tmp_path): ...
```

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement** `overlay.py`. Also add `--plugin` to
      `evals/extraction/run.py`, and `SCRIPTORIUM_REPO` to the two furniture
      tests.
- [ ] **Step 4: Run the tests and see them pass.** Then time one `check` on
      `sample.pdf` with a one-line patch to `extract_text.py`, and record the
      measured time in `queue-state/README.md`.
- [ ] **Step 5: Run the full suite and the extraction eval.** Expected: all
      pass.
- [ ] **Step 6: Commit**
      (`feat: overlay.py, run-local script patches behind a hash and regression gate`).

### Task 8: Prompts (extract, extractor, grader, fixer)

**Files:**

- Create: `plugins/scriptorium/agents/fixer.md` (`model: sonnet`,
  `maxTurns: 40`)
- Modify: `plugins/scriptorium/commands/extract.md`, `agents/extractor.md`,
  `agents/grader.md`
- Modify: `plugins/scriptorium/tests/test_prompt_contract.py`, only if the
  parser misses the new `<scripts root>` form

- [ ] **Step 1: Take the grader baseline before any prompt edit.** Run
      `/eval-grader` in a session started with
      `claude --plugin-dir plugins/scriptorium`. Keep
      `evals/run/score-sonnet.json` outside the repo.
- [ ] **Step 2: Edit `extract.md`.** In step 2, for a PDF on attempt 0: run the
      scripts stage on every page as today. Then do wave 1
      (`--stage extract --wave 1`, merge, assemble, `--stage grade --wave 1`, no
      gates) and `lessons.py merge`. Next run `lessons.py fixer --doc`. When
      `run` is true: `overlay.py init`, spawn one `fixer` with its lesson ids,
      pages and `runs/overlay/work`, then `overlay.py check`. When it is
      accepted, set the scripts root to `runs/overlay/live` and run
      `--stage scripts --wave 2`. Then do wave 2: extract, merge, assemble,
      gates, grade and `merge_grades`, then `decide`. From the first accepted
      patch on, every script call in the run uses the scripts root. Every
      extractor and grader brief carries `scripts root` and
      `lessons: runs/lessons/lessons.md`.
- [ ] **Step 3: Edit `extractor.md`.** Add a scripts root paragraph: replace
      `${CLAUDE_PLUGIN_ROOT}/tools` and `/lib` with the brief's root. Read the
      lessons first. Apply each lesson's `action` where its `pattern` shows.
      Write a `lessons.py add` shard for each new script-tier defect seen.
- [ ] **Step 4: Edit `grader.md`.** The scripts root as for the extractor. The
      lessons are a checklist. Use this exact rule: "A lesson never excuses a
      defect. When its pattern shows on a page, check the page for it and tag it
      as usual." Write a lesson shard for each tag given that no lesson names
      yet.
- [ ] **Step 5: Write `fixer.md`.** It follows spec section 4's steps 1–4 and
      the allowed areas. It gets the lesson pages' images, elements and scripts.
      It writes the failing test first, in `work/tests/test_lesson_<id>.py`. The
      test page is built in code (fitz) and carries no document text. It never
      touches the plugin. It returns a summary of 5 lines or fewer.
- [ ] **Step 6: Run the prompt contract.** Run:
      `uv run pytest tests/test_prompt_contract.py -q`. Expected: pass. The test
      must cover `lessons.py add/merge/fixer`, `overlay.py init/check` and
      `plan.py --wave`.
- [ ] **Step 7: Run the grader eval after the edit.** Run `/eval-grader` again.
      This time stage a `runs/lessons/lessons.md` into `evals/run/` that names 4
      of the injected tags (`dropped_text`, `wrong_heading_level`,
      `table_corruption`, `split_paragraph`). Without that file, the eval cannot
      show leniency. Expected: recall on those 4 tags is not below the baseline,
      and there are no new false positives.
- [ ] **Step 8: Commit**
      (`feat: waves, lessons and the fixer in the extract loop`).

### Task 9: Report, docs, release

**Files:**

- Modify: `plugins/scriptorium/tools/queue-state/scripts/report.py` (a lessons
  table and a patch list per document, read from `runs/lessons/*.json` and
  `runs/overlay/patches/`)
- Modify: `docs/architecture.md`, `docs/tooling.md`, `docs/glossary.md` (lesson,
  wave, overlay, fixer, scripts root),
  `plugins/scriptorium/tools/queue-state/README.md`, `README.md`
- Modify: `plugins/scriptorium/.claude-plugin/plugin.json` (`0.8.11` to `0.9.0`)

- [ ] **Step 1:** Write a test that `report.html` lists a lesson's id, tag and
      status, and links `patches/1.diff`. Run it and see it fail. Then implement
      and see it pass.
- [ ] **Step 2:** Update the docs, and bump the version.
- [ ] **Step 3:** Run the full suite, the extraction eval and
      `uv run --project plugins/scriptorium pytest evals/tests`. Then scan
      `git diff HEAD` for customer terms, and commit
      (`feat: in-run learning (0.9.0)`).
- [ ] **Step 4:** Tell the session that runs the A/B that the build is ready for its A/B
      rerun, with the targets from the spec's table.
