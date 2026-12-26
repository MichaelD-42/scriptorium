"""queue-state: the queue file and the pass / retry / needs-human decision,
as a script instead of orchestrator prose."""

import json
import shutil

import paths
from conftest import EXAMPLES_ROOT, load_script, run_script

state = load_script("queue-state/scripts/state.py", "queue_state")


def _entry(input_format="pdf", attempt=0):
    return {
        "status": "pending",
        "attempt": attempt,
        "input_format": input_format,
        "format": "md",
        "escalated_pages": {},
        "lang_flag": None,
        "tessdata_prefix": None,
    }


def _report(per_page=(), checks=(), passed=False, warnings=()):
    return {
        "overall_passed": passed,
        "gates": {"passed": all(c["passed"] for c in checks), "checks": list(checks)},
        "rubric_verdict": {"per_page": list(per_page)},
        "warnings": list(warnings),
    }


def _page(n, issues, reason=None):
    shard = {"page_number": n, "score": 0.5 if issues else 1.0, "issues": issues}
    if reason:
        shard["reason"] = reason
    return shard


def _decide(report, tiers, input_format="pdf", attempt=0, max_attempts=3):
    return state.decide(_entry(input_format, attempt), report, tiers, max_attempts)


class TestDecide:
    def test_pass_records_warnings(self):
        warning = {"name": "orphan_figure_caption", "page": 2, "caption": "Figure 3"}
        out = _decide(_report(passed=True, warnings=[warning]), {1: "text"})
        assert out["status"] == "passed"
        assert out["warnings"] == [warning]
        assert out["escalated_pages"] == {}

    def test_pdf_content_issue_bumps_text_to_vision_with_the_graders_reason(self):
        """Not ocr: tesseract writes only paragraphs, so a table or heading
        defect on a page with a good text layer would get worse."""
        out = _decide(
            _report([_page(3, ["dropped_text"], "second paragraph missing")]),
            {3: "text"},
        )
        assert out["status"] == "retrying"
        assert out["attempt"] == 1
        assert out["escalated_pages"] == {
            "3": {
                "tier": "vision",
                "recheck_images": False,
                "body": True,
                "reason": "second paragraph missing",
            }
        }

    def test_split_paragraph_is_needs_human_not_vision(self):
        """The join is a script rule: a vision re-read leaves it unchanged."""
        out = _decide(_report([_page(4, ["split_paragraph"], "sentence cut at page 4/5")]), {4: "text"})
        assert out["status"] == "needs-human"
        assert "sentence cut at page 4/5" in out["reason"]
        assert out["escalated_pages"] == {}

    def test_pdf_ocr_page_goes_to_vision(self):
        out = _decide(_report([_page(1, ["hallucinated_text"])]), {1: "ocr"})
        assert out["escalated_pages"]["1"]["tier"] == "vision"
        assert out["escalated_pages"]["1"]["reason"] == "hallucinated_text"

    def test_page_already_at_vision_is_needs_human(self):
        out = _decide(_report([_page(1, ["dropped_text"])]), {1: "vision"})
        assert out["status"] == "needs-human"
        assert "page 1" in out["reason"]
        assert out["escalated_pages"] == {}

    def test_a_human_item_does_not_drop_the_other_pages_retry(self):
        """Page 2 can still be retried; page 1's human item is carried in
        the reason and decided once nothing is left to retry."""
        out = _decide(
            _report([_page(1, ["dropped_text"]), _page(2, ["dropped_text"])]),
            {1: "vision", 2: "text"},
        )
        assert out["status"] == "retrying"
        assert list(out["escalated_pages"]) == ["2"]
        assert "page 1" in out["reason"]

    def test_a_human_item_is_needs_human_on_the_last_attempt(self):
        out = _decide(
            _report([_page(1, ["dropped_text"]), _page(2, ["dropped_text"])]),
            {1: "vision", 2: "text"},
            attempt=2,
            max_attempts=3,
        )
        assert out["status"] == "needs-human"
        assert "page 1" in out["reason"]
        assert out["escalated_pages"] == {}

    def test_pptx_has_no_ocr_rung(self):
        out = _decide(
            _report([_page(2, ["wrong_reading_order"])]),
            {2: "text"},
            input_format="pptx",
        )
        assert out["escalated_pages"]["2"]["tier"] == "vision"

    def test_image_ocr_goes_to_vision(self):
        out = _decide(
            _report([_page(1, ["dropped_text"])]), {1: "ocr"}, input_format="image"
        )
        assert out["escalated_pages"]["1"]["tier"] == "vision"

    def test_digital_native_content_issue_is_needs_human_at_once(self):
        out = _decide(
            _report([_page(1, ["table_corruption"])]), {1: "text"}, input_format="docx"
        )
        assert out["status"] == "needs-human"
        assert out["attempt"] == 1

    def test_image_issue_keeps_the_tier_and_rechecks_images(self):
        out = _decide(
            _report([_page(1, ["missing_image"])]), {1: "text"}, input_format="pdf"
        )
        assert out["status"] == "retrying"
        assert out["escalated_pages"]["1"] == {
            "tier": "text",
            "recheck_images": True,
            "body": False,
            "reason": "missing_image",
        }

    def test_digital_native_missing_image_is_needs_human_at_once(self):
        """The format's extract script drops the same image on every retry."""
        out = _decide(
            _report([_page(1, ["missing_image"], "image dropped")]), {1: "text"}, input_format="docx"
        )
        assert out["status"] == "needs-human"
        assert "image dropped" in out["reason"]

    def test_digital_native_bad_caption_still_retries(self):
        out = _decide(
            _report([_page(1, ["bad_caption"])]), {1: "text"}, input_format="xlsx"
        )
        assert out["status"] == "retrying"
        assert out["escalated_pages"]["1"]["recheck_images"] is True

    def test_content_and_image_issue_on_one_page(self):
        out = _decide(_report([_page(4, ["dropped_text", "bad_caption"])]), {4: "text"})
        assert out["escalated_pages"]["4"]["tier"] == "vision"
        assert out["escalated_pages"]["4"]["recheck_images"] is True

    def test_figures_complete_gate_rechecks_its_pages(self):
        check = {
            "name": "figures_complete",
            "passed": False,
            "detail": "page 2: image without text",
            "pages": [2],
        }
        out = _decide(_report(checks=[check]), {2: "ocr"})
        assert out["escalated_pages"] == {
            "2": {
                "tier": "ocr",
                "recheck_images": True,
                "body": False,
                "reason": "page 2: image without text",
            }
        }

    def test_furniture_gate_is_needs_human(self):
        check = {
            "name": "furniture_absent",
            "passed": False,
            "detail": "title block on page 3",
            "pages": [3],
        }
        out = _decide(_report(checks=[check]), {1: "text"})
        assert out["status"] == "needs-human"
        assert "furniture_absent" in out["reason"]

    def test_a_human_gate_waits_for_the_page_retries(self):
        check = {"name": "furniture_absent", "passed": False, "detail": "title block on page 3", "pages": [3]}
        out = _decide(_report([_page(1, ["missing_image"])], checks=[check]), {1: "text"})
        assert out["status"] == "retrying"
        assert list(out["escalated_pages"]) == ["1"]
        assert "furniture_absent" in out["reason"]

    def test_last_attempt_is_needs_human(self):
        out = _decide(
            _report([_page(1, ["dropped_text"])]),
            {1: "text"},
            attempt=2,
            max_attempts=3,
        )
        assert out["status"] == "needs-human"
        assert out["attempt"] == 3

    def test_failure_with_nothing_to_retry_is_needs_human(self):
        """A document-level gate, or low scores with no tags, gives no page
        to re-extract; a retry would rerun nothing and burn an attempt."""
        check = {
            "name": "output_file_exists",
            "passed": False,
            "detail": "no assembled md output found",
        }
        out = _decide(_report([_page(1, [])], checks=[check]), {1: "text"})
        assert out["status"] == "needs-human"
        assert "output_file_exists" in out["reason"]

    def test_low_scores_without_tags_are_needs_human(self):
        out = _decide(_report([_page(1, [])]), {1: "text"})
        assert out["status"] == "needs-human"
        assert out["reason"] == "rubric failed without page-level issues to retry"

    def test_gate_and_grader_on_one_page_merge_into_one_escalation(self):
        check = {
            "name": "figures_complete",
            "passed": False,
            "detail": "image without text",
            "pages": [2],
        }
        out = _decide(
            _report([_page(2, ["dropped_text"], "caption missing")], checks=[check]),
            {2: "text"},
        )
        assert out["escalated_pages"] == {
            "2": {
                "tier": "vision",
                "recheck_images": True,
                "body": True,
                "reason": "image without text; caption missing",
            }
        }

    def test_text_layer_coverage_sends_its_pages_to_vision(self):
        check = {"name": "text_layer_coverage", "passed": False, "pages": [2],
                 "detail": "page 2: 9 of 80 text-layer words missing, e.g. firmware"}
        out = _decide(_report(checks=[check]), {1: "text", 2: "text"})
        assert out["status"] == "retrying"
        assert out["escalated_pages"] == {
            "2": {"tier": "vision", "recheck_images": False, "body": True, "reason": check["detail"]}
        }

    def test_low_ocr_confidence_goes_to_vision(self):
        check = {
            "name": "ocr_confidence_floor",
            "passed": False,
            "detail": "pages below 0.5 confidence: [2]",
            "pages": [2],
        }
        out = _decide(_report(checks=[check]), {2: "ocr"})
        assert out["status"] == "retrying"
        assert out["escalated_pages"]["2"]["tier"] == "vision"

    def test_unretryable_gate_is_carried_through_the_page_retries(self):
        """A retry re-extracts pages; it cannot fix a document-level gate,
        so the gate's detail stays in the reason while the pages retry."""
        check = {
            "name": "image_refs_resolve",
            "passed": False,
            "detail": "missing assets: ['assets/p1-1.png']",
        }
        out = _decide(_report([_page(1, ["missing_image"])], checks=[check]), {1: "text"})
        assert out["status"] == "retrying"
        assert "image_refs_resolve: missing assets" in out["reason"]

    def test_a_gate_escalation_keeps_its_tier_when_the_grader_tags_an_image(self):
        """The gate wants vision; an image tag on the same page must not
        pull the page back to the tier that already failed."""
        check = {"name": "text_layer_coverage", "passed": False, "pages": [3], "detail": "words missing"}
        out = _decide(_report([_page(3, ["bad_caption"], "caption wrong")], checks=[check]), {3: "text"})
        assert out["escalated_pages"] == {
            "3": {"tier": "vision", "recheck_images": True, "body": True, "reason": "words missing; caption wrong"}
        }


class TestCli:
    def _state(self):
        return json.loads((paths.Path("runs/state.json")).read_text())

    def test_init_creates_a_missing_input_dir(self, tmp_project):
        (tmp_project / "input").rmdir()
        result = run_script("queue-state/scripts/state.py", "init", cwd=tmp_project)
        assert result.returncode == 0, result.stderr
        assert (tmp_project / "input").is_dir() and self._state()["docs"] == {}

    def test_init_fails_cleanly_when_input_cannot_be_a_dir(self, tmp_project):
        (tmp_project / "input").rmdir()
        (tmp_project / "input").write_text("not a directory")
        result = run_script("queue-state/scripts/state.py", "init", cwd=tmp_project)
        assert result.returncode == 1
        assert result.stderr.startswith("error: cannot create input/") and "Traceback" not in result.stderr

    def test_init_with_another_format(self, tmp_project):
        """A finished document is not re-queued (that would redo all
        extraction), but init says so; an open one takes the new format."""
        shutil.copyfile(EXAMPLES_ROOT / "sample.pdf", tmp_project / "input" / "done.pdf")
        shutil.copyfile(EXAMPLES_ROOT / "sample.png", tmp_project / "input" / "open.png")
        run_script("queue-state/scripts/state.py", "init", "--format", "md", cwd=tmp_project)
        state = self._state()
        state["docs"]["done"]["status"] = "passed"
        paths.Path("runs/state.json").write_text(json.dumps(state))

        result = run_script("queue-state/scripts/state.py", "init", "--format", "reqif", cwd=tmp_project)

        assert result.returncode == 0, result.stderr
        assert "done is passed as md" in result.stderr
        assert "assemble.py --doc done --format reqif" in result.stderr
        docs = self._state()["docs"]
        assert (docs["done"]["status"], docs["done"]["format"]) == ("passed", "md")
        assert (docs["open"]["status"], docs["open"]["format"]) == ("pending", "reqif")

    def _leftovers(self):
        (paths.lessons_dir()).mkdir(parents=True)
        (paths.lessons_dir() / "g1.json").write_text("{}")
        paths.overlay_live().mkdir(parents=True)
        (paths.overlay_live() / "ACCEPTED").write_text("1\n")
        paths.patches_dir().mkdir(parents=True)
        (paths.patches_dir() / "1.diff").write_text("")

    def test_init_with_no_open_document_starts_a_new_run(self, tmp_project):
        """Lessons and the overlay are run-scoped; the patches stay for a person."""
        self._leftovers()
        result = run_script("queue-state/scripts/state.py", "init", cwd=tmp_project)
        assert result.returncode == 0, result.stderr
        assert not paths.lessons_dir().exists() and not paths.overlay_live().exists()
        assert (paths.patches_dir() / "1.diff").exists()

    def test_init_keeps_lessons_and_overlay_while_a_document_is_open(self, tmp_project):
        shutil.copyfile(EXAMPLES_ROOT / "sample.png", tmp_project / "input" / "a.png")
        run_script("queue-state/scripts/state.py", "init", cwd=tmp_project)
        self._leftovers()
        run_script("queue-state/scripts/state.py", "init", cwd=tmp_project)
        assert (paths.lessons_dir() / "g1.json").exists() and (paths.overlay_live() / "ACCEPTED").exists()

    def test_init_next_reject(self, tmp_project):
        shutil.copyfile(EXAMPLES_ROOT / "sample.pdf", tmp_project / "input" / "b.pdf")
        shutil.copyfile(EXAMPLES_ROOT / "sample.png", tmp_project / "input" / "a.png")

        result = run_script(
            "queue-state/scripts/state.py", "init", "--format", "html", cwd=tmp_project
        )
        assert result.returncode == 0, result.stderr
        docs = self._state()["docs"]
        assert docs["a"]["input_format"] == "image" and docs["b"]["format"] == "html"

        assert (
            run_script(
                "queue-state/scripts/state.py", "next", cwd=tmp_project
            ).stdout.strip()
            == "a"
        )
        run_script(
            "queue-state/scripts/state.py",
            "reject",
            "--doc",
            "a",
            "--reason",
            "error: bad",
            cwd=tmp_project,
        )
        assert self._state()["docs"]["a"]["status"] == "needs-human"
        assert (
            run_script(
                "queue-state/scripts/state.py", "next", cwd=tmp_project
            ).stdout.strip()
            == "b"
        )

    def test_set_lang_records_the_ocr_language(self, tmp_project):
        shutil.copyfile(EXAMPLES_ROOT / "sample.pdf", tmp_project / "input" / "s.pdf")
        run_script("queue-state/scripts/state.py", "init", cwd=tmp_project)

        result = run_script(
            "queue-state/scripts/state.py",
            "set-lang",
            "--doc",
            "s",
            "--lang-flag",
            "deu+eng",
            "--tessdata-prefix",
            "/td",
            cwd=tmp_project,
        )

        assert result.returncode == 0, result.stderr
        entry = self._state()["docs"]["s"]
        assert (entry["lang_flag"], entry["tessdata_prefix"]) == ("deu+eng", "/td")

    def test_decide_reads_report_and_actual_tiers(self, tmp_project):
        shutil.copyfile(EXAMPLES_ROOT / "sample.pdf", tmp_project / "input" / "s.pdf")
        run_script(
            "queue-state/scripts/state.py", "init", "--format", "md", cwd=tmp_project
        )
        # The extractor escalated page 1 to vision on its own; the shard tier is the truth.
        paths.elements_json("s").parent.mkdir(parents=True)
        paths.elements_json("s").write_text(
            json.dumps(
                {"pages": [{"page_number": 1, "tier": "vision", "elements": []}]}
            )
        )
        paths.grade_report_json("s").parent.mkdir(parents=True)
        paths.grade_report_json("s").write_text(
            json.dumps(_report([_page(1, ["dropped_text"])]))
        )

        result = run_script(
            "queue-state/scripts/state.py",
            "decide",
            "--doc",
            "s",
            "--max-attempts",
            "3",
            cwd=tmp_project,
        )

        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["status"] == "needs-human"
        assert self._state()["docs"]["s"]["status"] == "needs-human"

    def test_a_retry_drops_the_escalated_pages_grade_shards(self, tmp_project):
        """merge_grades.py fails on a page with no grade shard; an old shard
        left in place would let the re-extracted page pass ungraded."""
        shutil.copyfile(EXAMPLES_ROOT / "sample.pdf", tmp_project / "input" / "s.pdf")
        run_script("queue-state/scripts/state.py", "init", cwd=tmp_project)
        paths.elements_json("s").parent.mkdir(parents=True)
        paths.elements_json("s").write_text(json.dumps({"pages": [
            {"page_number": 1, "tier": "text", "elements": []},
            {"page_number": 2, "tier": "text", "elements": []},
        ]}))
        check = {"name": "text_layer_coverage", "passed": False, "pages": [1], "detail": "words missing"}
        paths.grade_report_json("s").parent.mkdir(parents=True)
        paths.grade_report_json("s").write_text(json.dumps(_report([_page(1, []), _page(2, [])], checks=[check])))
        for n in (1, 2):
            paths.grade_shard_path("s", n).parent.mkdir(parents=True, exist_ok=True)
            paths.grade_shard_path("s", n).write_text(json.dumps(_page(n, [])))

        result = run_script("queue-state/scripts/state.py", "decide", "--doc", "s", cwd=tmp_project)

        assert json.loads(result.stdout)["status"] == "retrying", result.stderr
        assert not paths.grade_shard_path("s", 1).exists()
        assert paths.grade_shard_path("s", 2).exists()


class TestAutoAccept:
    """A needs-human document whose only defects touch images is accepted
    by scriptorium itself, with the decision recorded."""

    @staticmethod
    def _scored(per_page, checks=(), score=0.99):
        report = _report(per_page, checks)
        report["rubric_verdict"].update(score=score, threshold=0.85)
        return report

    @staticmethod
    def _image_only(n):
        return {**_page(n, ["wrong_reading_order"], "the plot sits at the page end"), "image_only": True}

    def test_image_only_defects_at_the_last_tier_are_accepted(self):
        out = _decide(self._scored([self._image_only(19)]), {19: "vision"})
        assert out["status"] == "passed"
        assert out["accepted"]["by"] == "scriptorium" and out["accepted"]["pages"] == [19]
        assert "page 19" in out["accepted"]["defects"]

    def test_a_text_defect_still_asks(self):
        report = self._scored([self._image_only(19), _page(16, ["table_corruption"])])
        assert _decide(report, {16: "vision", 19: "vision"})["status"] == "needs-human"

    def test_a_missing_figure_still_asks(self):
        page = {**_page(4, ["missing_image"]), "image_only": True}
        assert _decide(self._scored([page]), {4: "vision"}, attempt=2)["status"] == "needs-human"

    def test_a_failed_gate_still_asks(self):
        check = {"name": "no_empty_pages", "passed": False, "detail": "empty pages: [3]"}
        assert _decide(self._scored([self._image_only(19)], [check]), {19: "vision"})["status"] == "needs-human"

    def test_a_score_under_the_threshold_still_asks(self):
        assert _decide(self._scored([self._image_only(19)], score=0.8), {19: "vision"})["status"] == "needs-human"

    def test_a_retry_comes_before_accepting(self):
        assert _decide(self._scored([self._image_only(19)]), {19: "text"})["status"] == "retrying"

    def test_duplicates_and_misplacement_at_the_last_tier_are_accepted(self):
        pages = [_page(5, ["duplicated_text", "wrong_reading_order"]), _page(9, ["split_paragraph"])]
        out = _decide(self._scored(pages), {5: "vision", 9: "vision"})
        assert out["status"] == "passed" and out["accepted"]["pages"] == [5, 9]

    def test_dropped_text_still_asks(self):
        assert _decide(self._scored([_page(5, ["dropped_text"])]), {5: "vision"})["status"] == "needs-human"

    def test_no_loss_defects_under_the_threshold_still_ask(self):
        report = self._scored([_page(5, ["duplicated_text"])], score=0.77)
        assert _decide(report, {5: "vision"})["status"] == "needs-human"

    TOC_FAIL = {"name": "toc_headings_match", "passed": False, "detail": "missing: 'Slide 1' (page 1)"}

    def test_a_no_loss_gate_alone_is_accepted(self):
        out = _decide(self._scored([_page(1, [])], [self.TOC_FAIL], score=1.0), {1: "vision"})
        assert out["status"] == "passed"
        assert "toc_headings_match" in out["accepted"]["reason"] and out["accepted"]["pages"] == []

    def test_a_no_loss_gate_with_lost_text_still_asks(self):
        out = _decide(self._scored([_page(1, ["dropped_text"])], [self.TOC_FAIL]), {1: "vision"})
        assert out["status"] == "needs-human"

    def test_a_no_loss_gate_beside_a_loss_gate_still_asks(self):
        empty = {"name": "no_empty_pages", "passed": False, "detail": "empty pages: [2]"}
        out = _decide(self._scored([_page(1, [])], [self.TOC_FAIL, empty], score=1.0), {1: "vision"})
        assert out["status"] == "needs-human"
