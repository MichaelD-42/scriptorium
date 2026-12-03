"""queue-state lessons.py: run-scoped lessons. Each agent writes its own
shard; merge folds them into the lessons.md every agent reads."""

import json
from argparse import Namespace

import paths
import pytest
from conftest import load_script

lessons = load_script("queue-state/scripts/lessons.py", "queue_lessons")


def _add(
    batch,
    doc="d",
    tag="wrong_heading_level",
    pages="1,2,3",
    tier="text",
    source="grader",
    **kw,
):
    args = {
        "batch": batch,
        "doc": doc,
        "tag": tag,
        "pattern": "bold label at body size",
        "action": "keep it in the paragraph",
        "check": "no heading from a bold label",
        "pages": pages,
        "tier": tier,
        "source": source,
        "status": None,
        "lesson_id": None,
    }
    args.update(kw)
    lessons.cmd_add(Namespace(**args))


def _triage(doc, tiers):
    paths.triage_json(doc).parent.mkdir(parents=True, exist_ok=True)
    paths.triage_json(doc).write_text(
        json.dumps({"pages": [{"page_number": n, "tier": t} for n, t in tiers.items()]})
    )


def test_add_rejects_unknown_tag(tmp_project):
    with pytest.raises(SystemExit):
        _add("g1", tag="looks_odd")


def test_add_prints_the_new_lesson_id(tmp_project, capsys):
    _add("g1")
    assert capsys.readouterr().out.strip() == "g1.1"


def test_add_writes_only_its_batch_shard(tmp_project):
    _add("g1")
    _add("g1", tag="dropped_text")
    _add("g2")
    shards = sorted(p.name for p in paths.lessons_dir().glob("*.json"))
    assert shards == ["g1.json", "g2.json"]
    assert [
        x["id"]
        for x in json.loads((paths.lessons_dir() / "g1.json").read_text())["lessons"]
    ] == ["g1.1", "g1.2"]


def test_merge_lists_each_lesson_once_with_status(tmp_project, capsys):
    _add("g1")
    _add("g2", doc="e", tag="dropped_text", pages="4")
    lessons.cmd_merge(Namespace())
    out = capsys.readouterr().out.splitlines()
    assert "g1.1 d wrong_heading_level pages=3 open" in out
    assert "g2.1 e dropped_text pages=1 open" in out
    text = paths.lessons_md().read_text()
    assert "## d" in text and "## e" in text and "bold label at body size" in text


def test_merge_names_overlap_candidates_but_keeps_both(tmp_project, capsys):
    _add("g1", pages="1,2,3")
    _add("g2", pages="3,4,5")
    _add("g3", pages="9")
    capsys.readouterr()  # drop add's id lines
    lessons.cmd_merge(Namespace())
    out = capsys.readouterr().out.splitlines()
    assert "candidates: g1.1 g2.1" in out
    assert sum(line.startswith("g") for line in out) == 3


def test_status_update_shard_overrides_open(tmp_project, capsys):
    _add("g1")
    _add("fixer-d", source="fixer", status="patched", lesson_id="g1.1")
    lessons.cmd_merge(Namespace())
    assert (
        "g1.1 d wrong_heading_level pages=3 patched"
        in capsys.readouterr().out.splitlines()
    )


def test_fixer_trigger_needs_three_pages_and_a_text_page(tmp_project):
    _triage("d", {1: "text", 2: "ocr", 3: "ocr", 4: "ocr", 5: "ocr"})
    _add("g1", pages="1,2")
    _add("g2", tag="dropped_text", pages="2,3,4")
    assert lessons.fixer_due("d") == {"run": False, "lessons": [], "pages": []}
    _add("g3", tag="table_corruption", pages="1,4,5")
    assert lessons.fixer_due("d") == {
        "run": True,
        "lessons": ["g3.1"],
        "pages": [1, 4, 5],
    }


def test_fixer_trigger_ignores_other_docs_and_runs_once(tmp_project):
    _triage("d", {1: "text", 2: "text", 3: "text"})
    _add("g1", doc="e")
    assert lessons.fixer_due("d")["run"] is False
    _add("g2")
    assert lessons.fixer_due("d")["run"] is True
    _add("fixer-d", source="fixer", status="patch-rejected", lesson_id="g2.1")
    assert lessons.fixer_due("d")["run"] is False


def test_fixer_trigger_counts_one_tag_across_batches(tmp_project):
    """Graders in parallel batches each write their own lesson for one
    defect; the trigger counts the doc's pages per tag, not per lesson."""
    _triage("d", {n: "text" for n in range(1, 7)})
    _add("g1", pages="1,2")
    _add("g3", pages="3,4")
    _add("g5", tag="dropped_text", pages="5")
    assert lessons.fixer_due("d") == {"run": True, "lessons": ["g1.1", "g3.1"], "pages": [1, 2, 3, 4]}
