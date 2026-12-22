"""Unit tests for the grade-output/ocr-page/extract-images scripts that
aren't covered elsewhere: text_mode_grade.py's structural checks,
merge_grades.py's arithmetic, and two agent-landing scripts
(write_grade_shard.py, write_vision_page.py). describe_image.py (the old
caption_image.py, generalized in Task A6) has its own dedicated tests in
test_figure_captions.py."""

import io
import json

import pytest
from docx import Document
from openpyxl import Workbook, load_workbook

import docx_pages
import grades
import html_pages
import paths
from conftest import load_script

text_mode_grade = load_script("grade-output/scripts/text_mode_grade.py", "text_mode_grade_module")
merge_grades = load_script("grade-output/scripts/merge_grades.py", "merge_grades_module")
write_grade_shard = load_script("grade-output/scripts/write_grade_shard.py", "write_grade_shard_module")
write_vision_page = load_script("ocr-page/scripts/write_vision_page.py", "write_vision_page_module")


# --- text_mode_grade.py: docx --------------------------------------------

@pytest.fixture
def docx_page2_blocks(docx_doc):
    document = Document(paths.input_file(docx_doc))
    return docx_pages.split_pages(document)[1], document


class TestGradeDocxPage:
    def test_faithful_extraction_scores_perfect(self, docx_page2_blocks):
        blocks, document = docx_page2_blocks
        page = {
            "elements": [
                {"type": "heading", "level": 1, "text": "Quarterly Data"},
                {"type": "table", "rows": [["Quarter", "Revenue"], ["Q1", "120"], ["Q2", "150"]]},
                {"type": "paragraph", "text": "Status indicator image below."},
                {"type": "image", "asset": "assets/page2_bitmap1.png", "caption": "a blue circle icon"},
            ]
        }
        issues = text_mode_grade.grade_docx_page(blocks, page, document)
        assert issues == []

    def test_dropped_truncated_and_missing_image_all_flagged(self, docx_page2_blocks):
        blocks, document = docx_page2_blocks
        page = {
            "elements": [
                {"type": "heading", "level": 2, "text": "Quarterly Data"},  # wrong level (source is 1)
                {"type": "table", "rows": [["Quarter", "Revenue"], ["Q1", "120"]]},  # missing a row
                # paragraph and image both dropped entirely
            ]
        }
        issues = text_mode_grade.grade_docx_page(blocks, page, document)
        assert set(issues) == {"dropped_text", "table_corruption", "missing_image", "wrong_heading_level"}


# --- text_mode_grade.py: xlsx ---------------------------------------------

class TestGradeXlsxSheet:
    def test_faithful_extraction_scores_perfect(self, xlsx_doc):
        workbook = load_workbook(paths.input_file(xlsx_doc), data_only=True)
        ws = workbook["Data"]
        page = {"elements": [
            {"type": "heading", "level": 1, "text": "Data"},
            {"type": "table", "rows": [["Quarter", "Revenue"], ["Q1", "120"], ["Q2", "150"]]},
        ]}
        issues = text_mode_grade.grade_xlsx_sheet(ws, page)
        assert issues == []

    def test_truncated_table_flagged_as_corruption(self, xlsx_doc):
        workbook = load_workbook(paths.input_file(xlsx_doc), data_only=True)
        ws = workbook["Data"]
        page = {"elements": [
            {"type": "heading", "level": 1, "text": "Data"},
            {"type": "table", "rows": [["Quarter", "Revenue"]]},  # missing 2 data rows
        ]}
        issues = text_mode_grade.grade_xlsx_sheet(ws, page)
        assert "table_corruption" in issues


def test_xlsx_check_dropped_text_flags_a_long_missing_cell():
    wb = Workbook()
    ws = wb.active
    ws.append(["This sentence is definitely over fifteen characters long"])
    assert text_mode_grade.xlsx_check_dropped_text(ws, output_text="") is True
    assert text_mode_grade.xlsx_check_dropped_text(
        ws, output_text="this sentence is definitely over fifteen characters long"
    ) is False


def test_xlsx_check_images_flags_generic_caption_regardless_of_source_count():
    wb = Workbook()
    ws = wb.active  # no embedded images at all
    output_elements = [{"type": "image", "asset": "a.png", "caption": "image"}]
    missing_image, bad_caption = text_mode_grade.xlsx_check_images(ws, output_elements)
    assert missing_image is False  # source has 0 images, so "more images than source" can't trigger
    assert bad_caption is True


# --- text_mode_grade.py: html ----------------------------------------------

@pytest.fixture
def html_fixture_parts(html_doc):
    html_path = paths.input_file(html_doc)
    soup = html_pages.parse(html_path)
    blocks = list(html_pages.iter_block_items(soup))
    return blocks, soup, html_path.parent


class TestGradeHtmlPage:
    def test_faithful_extraction_scores_perfect(self, html_fixture_parts):
        blocks, soup, html_dir = html_fixture_parts
        page = {"elements": [
            {"type": "heading", "level": 1, "text": "Elastic Loop HTML Sample"},
            {"type": "heading", "level": 2, "text": "Introduction"},
            {"type": "paragraph", "text": "This document exercises the HTML extraction path of the scriptorium pipeline: headings, paragraphs, a table, and an inline data-URI image."},
            {"type": "paragraph", "text": "Grading here is text-mode, since there is no rendered page image for a grader subagent to judge against."},
            {"type": "heading", "level": 2, "text": "Quarterly Results"},
            {"type": "table", "rows": [["Quarter", "Revenue", "Growth"], ["Q1", "120", "-"], ["Q2", "150", "25%"], ["Q3", "180", "20%"]]},
            {"type": "heading", "level": 2, "text": "Figure: Status Indicator"},
            {"type": "paragraph", "text": "Status indicator image below."},
            {"type": "image", "asset": "assets/page1_bitmap1.png", "caption": "a blue circle status indicator icon"},
        ]}
        issues = text_mode_grade.grade_html_page(blocks, page, soup, html_dir)
        assert issues == []

    def test_dropped_text_truncated_table_and_missing_image_all_flagged(self, html_fixture_parts):
        blocks, soup, html_dir = html_fixture_parts
        page = {"elements": [
            {"type": "heading", "level": 1, "text": "Elastic Loop HTML Sample"},
            {"type": "heading", "level": 2, "text": "Introduction"},
            # both body paragraphs dropped
            {"type": "heading", "level": 3, "text": "Quarterly Results"},  # wrong level (source is 2)
            {"type": "table", "rows": [["Quarter", "Revenue", "Growth"], ["Q1", "120", "-"], ["Q2", "150", "25%"]]},  # missing a row
            {"type": "heading", "level": 2, "text": "Figure: Status Indicator"},
            # image dropped entirely
        ]}
        issues = text_mode_grade.grade_html_page(blocks, page, soup, html_dir)
        assert set(issues) == {"dropped_text", "table_corruption", "missing_image", "wrong_heading_level"}


# --- merge_grades.py --------------------------------------------------------

def _seed_gates_report(tmp_project, doc: str, passed: bool) -> None:
    gates_path = paths.gates_report_json(doc)
    gates_path.parent.mkdir(parents=True, exist_ok=True)
    gates_path.write_text(json.dumps({"doc": doc, "passed": passed, "checks": []}))


def _seed_grade_shard(tmp_project, doc: str, page: int, score: float, issues: list[str]) -> None:
    shard_path = paths.grade_shard_path(doc, page)
    shard_path.parent.mkdir(parents=True, exist_ok=True)
    shard_path.write_text(json.dumps({"page_number": page, "score": score, "issues": issues}))


class TestMergeGrades:
    def test_overall_passed_true_when_gates_pass_and_score_meets_threshold(self, tmp_project, monkeypatch):
        _seed_gates_report(tmp_project, "doc", passed=True)
        _seed_grade_shard(tmp_project, "doc", 1, 1.0, [])
        _seed_grade_shard(tmp_project, "doc", 2, 0.7, ["bad_caption"])  # a content tag would fail by itself

        monkeypatch.setattr("sys.argv", ["merge_grades.py", "--doc", "doc"])
        merge_grades.main()

        result = json.loads(paths.grade_report_json("doc").read_text())
        assert result["rubric_verdict"]["score"] == 0.85
        assert result["rubric_verdict"]["passed"] is True
        assert result["overall_passed"] is True
        assert result["rubric_verdict"]["failure_taxonomy"] == ["bad_caption"]

    def test_overall_passed_false_when_gates_fail_even_if_rubric_passes(self, tmp_project, monkeypatch):
        _seed_gates_report(tmp_project, "doc", passed=False)
        _seed_grade_shard(tmp_project, "doc", 1, 1.0, [])

        monkeypatch.setattr("sys.argv", ["merge_grades.py", "--doc", "doc"])
        merge_grades.main()

        result = json.loads(paths.grade_report_json("doc").read_text())
        assert result["rubric_verdict"]["passed"] is True
        assert result["overall_passed"] is False

    def test_warnings_lifted_to_top_level_when_gate_fired(self, tmp_project, monkeypatch):
        """Task A5b fix round 1 (controller finding 2): gates-report.json's
        warnings (e.g. large_region_excluded) must reach grade-report.json
        at the TOP level, not just nested under "gates" -- that's what
        commands/extract.md's Decide step actually reads."""
        warning = {"name": "large_region_excluded", "page": 1, "reason": "table_overlap", "area_fraction": 0.7}
        gates_path = paths.gates_report_json("doc")
        gates_path.parent.mkdir(parents=True, exist_ok=True)
        gates_path.write_text(json.dumps({"doc": "doc", "passed": True, "checks": [], "warnings": [warning]}))
        _seed_grade_shard(tmp_project, "doc", 1, 1.0, [])

        monkeypatch.setattr("sys.argv", ["merge_grades.py", "--doc", "doc"])
        merge_grades.main()

        result = json.loads(paths.grade_report_json("doc").read_text())
        assert result["warnings"] == [warning]
        assert result["gates"]["warnings"] == [warning]  # nested copy still present too
        assert result["overall_passed"] is True  # a warning never blocks overall_passed

    def test_warnings_defaults_to_empty_list_when_gates_report_has_none(self, tmp_project, monkeypatch):
        """A gates-report.json predating the warnings field (or one with
        nothing to warn about) must still yield an explicit top-level
        `[]`, not a missing key."""
        _seed_gates_report(tmp_project, "doc", passed=True)  # no "warnings" key at all
        _seed_grade_shard(tmp_project, "doc", 1, 1.0, [])

        monkeypatch.setattr("sys.argv", ["merge_grades.py", "--doc", "doc"])
        merge_grades.main()

        result = json.loads(paths.grade_report_json("doc").read_text())
        assert result["warnings"] == []

    def test_missing_gates_report_exits_with_error(self, tmp_project, monkeypatch):
        monkeypatch.setattr("sys.argv", ["merge_grades.py", "--doc", "doc"])
        with pytest.raises(SystemExit) as exc_info:
            merge_grades.main()
        assert exc_info.value.code == 1

    def test_no_grade_shards_exits_with_error(self, tmp_project, monkeypatch):
        _seed_gates_report(tmp_project, "doc", passed=True)
        monkeypatch.setattr("sys.argv", ["merge_grades.py", "--doc", "doc"])
        with pytest.raises(SystemExit) as exc_info:
            merge_grades.main()
        assert exc_info.value.code == 1


# --- write_grade_shard.py / write_vision_page.py --------------------------

def test_write_grade_shard_lands_score_and_issues(tmp_project, monkeypatch):
    monkeypatch.setattr(
        "sys.argv",
        ["write_grade_shard.py", "--doc", "doc", "--page", "3", "--issues", "dropped_text,bad_caption"],
    )
    write_grade_shard.main()
    shard = json.loads(paths.grade_shard_path("doc", 3).read_text())
    assert shard == {"page_number": 3, "score": 0.4, "issues": ["dropped_text", "bad_caption"]}


def test_write_grade_shard_empty_issues_string_yields_empty_list(tmp_project, monkeypatch):
    monkeypatch.setattr("sys.argv", ["write_grade_shard.py", "--doc", "doc", "--page", "1"])
    write_grade_shard.main()
    shard = json.loads(paths.grade_shard_path("doc", 1).read_text())
    assert shard["issues"] == []
    assert shard["score"] == 1.0


def test_write_vision_page_lands_elements_from_stdin(tmp_project, monkeypatch):
    monkeypatch.setattr("sys.argv", ["write_vision_page.py", "--doc", "doc", "--page", "5"])
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps([{"type": "paragraph", "text": "scanned text"}])))
    write_vision_page.main()

    shard = json.loads(paths.shard_path("doc", 5, "vision").read_text())
    assert shard["elements"] == [{"type": "paragraph", "text": "scanned text"}]




def test_write_grade_shard_keeps_the_graders_reason(tmp_project, monkeypatch):
    monkeypatch.setattr(
        "sys.argv",
        ["write_grade_shard.py", "--doc", "doc", "--page", "2", "--issues", "dropped_text",
         "--reason", "second paragraph missing"],
    )
    write_grade_shard.main()
    assert json.loads(paths.grade_shard_path("doc", 2).read_text())["reason"] == "second paragraph missing"


def test_write_grade_shard_refuses_an_unknown_tag(tmp_project, monkeypatch):
    """queue-state decides retries by tag; a typo would be a silent no-op."""
    monkeypatch.setattr("sys.argv", ["write_grade_shard.py", "--doc", "doc", "--page", "1",
                                     "--issues", "droped_text"])
    with pytest.raises(SystemExit) as exc_info:
        write_grade_shard.main()
    assert exc_info.value.code == 1
    assert not paths.grade_shard_path("doc", 1).exists()


def test_write_grade_shard_has_no_score_flag(tmp_project, monkeypatch):
    """The score is computed from the tags; a grader-picked number is refused."""
    monkeypatch.setattr("sys.argv", ["write_grade_shard.py", "--doc", "doc", "--page", "1", "--score", "0.9"])
    with pytest.raises(SystemExit) as exc_info:
        write_grade_shard.main()
    assert exc_info.value.code == 2
    assert not paths.grade_shard_path("doc", 1).exists()


def test_score_counts_distinct_tags():
    assert grades.score_from_issues([]) == 1.0
    assert grades.score_from_issues(["bad_caption", "bad_caption"]) == 0.7
    assert grades.score_from_issues(["a", "b", "c", "d"]) == 0.0


def test_write_vision_page_lands_headings_lists_and_tables(tmp_project, monkeypatch):
    elements = [
        {"type": "heading", "level": 2, "text": "Scope"},
        {"type": "list_item", "marker": "1)", "level": 1, "text": "first"},
        {"type": "table", "rows": [["a", "b"], ["1", "2"]]},
    ]
    monkeypatch.setattr("sys.argv", ["write_vision_page.py", "--doc", "doc", "--page", "5"])
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(elements)))
    write_vision_page.main()
    assert json.loads(paths.shard_path("doc", 5, "vision").read_text())["elements"] == elements


@pytest.mark.parametrize("element", [
    {"type": "heading", "text": "Intro"},  # no level: assemble.py raised KeyError
    {"type": "heading", "level": 9, "text": "Intro"},
    {"type": "list_item", "text": "first"},
    {"type": "paragraph"},
    {"type": "table", "rows": "a,b"},
    {"type": "image", "asset": "assets/x.png"},
    "just text",
])
def test_write_vision_page_refuses_an_element_assemble_cannot_render(tmp_project, monkeypatch, element):
    monkeypatch.setattr("sys.argv", ["write_vision_page.py", "--doc", "doc", "--page", "5"])
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps([element])))
    with pytest.raises(SystemExit) as exc_info:
        write_vision_page.main()
    assert exc_info.value.code == 1
    assert not paths.shard_path("doc", 5, "vision").exists()


def test_merge_grades_stdout_is_compact(tmp_project, monkeypatch, capsys):
    _seed_gates_report(tmp_project, "doc", passed=True)
    for n in range(1, 41):
        _seed_grade_shard(tmp_project, "doc", n, 1.0 if n != 7 else 0.5, [] if n != 7 else ["bad_caption"])
    monkeypatch.setattr("sys.argv", ["merge_grades.py", "--doc", "doc"])
    merge_grades.main()
    summary = json.loads(capsys.readouterr().out)
    assert summary["overall_passed"] is True
    assert summary["pages_with_issues"] == [7]
    assert "rubric_verdict" not in summary


def test_a_content_issue_fails_the_rubric_whatever_the_average(tmp_project, monkeypatch):
    """One page with dropped text among clean pages averages above 0.85; the
    defect would ship and never be retried."""
    _seed_gates_report(tmp_project, "doc", passed=True)
    for n in range(1, 6):
        _seed_grade_shard(tmp_project, "doc", n, 0.4 if n == 3 else 1.0, ["dropped_text"] if n == 3 else [])
    monkeypatch.setattr("sys.argv", ["merge_grades.py", "--doc", "doc"])
    merge_grades.main()

    verdict = json.loads(paths.grade_report_json("doc").read_text())
    assert verdict["rubric_verdict"]["score"] == 0.88
    assert verdict["rubric_verdict"]["blocking_issue_pages"] == [3]
    assert verdict["rubric_verdict"]["passed"] is False
    assert verdict["overall_passed"] is False


def test_an_image_issue_alone_still_passes_on_the_average(tmp_project, monkeypatch):
    _seed_gates_report(tmp_project, "doc", passed=True)
    for n in range(1, 6):
        _seed_grade_shard(tmp_project, "doc", n, 0.6 if n == 3 else 1.0, ["bad_caption"] if n == 3 else [])
    monkeypatch.setattr("sys.argv", ["merge_grades.py", "--doc", "doc"])
    merge_grades.main()

    verdict = json.loads(paths.grade_report_json("doc").read_text())
    assert verdict["rubric_verdict"]["blocking_issue_pages"] == []
    assert verdict["overall_passed"] is True


@pytest.mark.parametrize("tag", ["missing_image", "split_paragraph"])
def test_a_missing_image_or_split_paragraph_fails_whatever_the_average(tmp_project, monkeypatch, tag):
    _seed_gates_report(tmp_project, "doc", passed=True)
    for n in range(1, 6):
        _seed_grade_shard(tmp_project, "doc", n, 0.7 if n == 3 else 1.0, [tag] if n == 3 else [])
    monkeypatch.setattr("sys.argv", ["merge_grades.py", "--doc", "doc"])
    merge_grades.main()

    verdict = json.loads(paths.grade_report_json("doc").read_text())
    assert verdict["rubric_verdict"]["blocking_issue_pages"] == [3]
    assert verdict["overall_passed"] is False


def test_an_ungraded_page_stops_the_merge(tmp_project, monkeypatch, capsys):
    """A grader that runs out of turns leaves pages without a shard; an
    average over the rest would pass pages nobody looked at."""
    _seed_gates_report(tmp_project, "doc", passed=True)
    elements_path = paths.elements_json("doc")
    elements_path.parent.mkdir(parents=True, exist_ok=True)
    elements_path.write_text(json.dumps({"pages": [{"page_number": n, "tier": "text", "elements": []} for n in (1, 2, 3)]}))
    _seed_grade_shard(tmp_project, "doc", 1, 1.0, [])
    _seed_grade_shard(tmp_project, "doc", 2, 1.0, [])
    monkeypatch.setattr("sys.argv", ["merge_grades.py", "--doc", "doc"])
    with pytest.raises(SystemExit) as exc_info:
        merge_grades.main()
    assert exc_info.value.code == 1
    assert "[3]" in capsys.readouterr().err
    assert not paths.grade_report_json("doc").exists()


def test_image_only_is_recorded_and_refused_with_a_missing_figure(tmp_project):
    from conftest import run_script
    (tmp_project / "input" / "d.pdf").write_bytes(b"%PDF-1.4")
    ok = run_script("grade-output/scripts/write_grade_shard.py", "--doc", "d", "--page", "1",
                    "--issues", "wrong_reading_order", "--reason", "plot at page end", "--image-only", cwd=tmp_project)
    assert ok.returncode == 0, ok.stderr
    assert json.loads(paths.grade_shard_path("d", 1).read_text())["image_only"] is True
    bad = run_script("grade-output/scripts/write_grade_shard.py", "--doc", "d", "--page", "2",
                     "--issues", "missing_image", "--image-only", cwd=tmp_project)
    assert bad.returncode == 1
