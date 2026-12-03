"""state.py reopen: send pages of a finished document back through the loop
(a downstream rescan found them changed, or a run-local script patch did)."""

import json
from argparse import Namespace

import elements as elements_lib
import paths
import pytest
from conftest import load_script

state = load_script("queue-state/scripts/state.py", "queue_state_reopen")
plan = load_script("queue-state/scripts/plan.py", "queue_plan_reopen")


def _setup(tmp_project, status="passed", tiers=None, attempt=1):
    tiers = tiers or {1: "text", 2: "vision"}
    doc = "d"
    (tmp_project / "input" / f"{doc}.pdf").write_bytes(b"")
    for n, tier in tiers.items():
        elements_lib.write_shard(paths.shard_path(doc, n, "text"), n, [])
        if tier != "text":
            elements_lib.write_shard(paths.shard_path(doc, n, tier), n, [])
        grade = paths.grade_shard_path(doc, n)
        grade.parent.mkdir(parents=True, exist_ok=True)
        grade.write_text("{}")
    elements_lib.save_doc(
        paths.elements_json(doc),
        {
            "doc": doc,
            "page_count": len(tiers),
            "pages": {
                n: {"page_number": n, "tier": t, "elements": []}
                for n, t in tiers.items()
            },
        },
    )
    entry = {
        "status": status,
        "attempt": attempt,
        "input_format": "pdf",
        "format": "md",
        "escalated_pages": {},
        "lang_flag": None,
        "tessdata_prefix": None,
        "attempts": [
            {
                "attempt": attempt,
                "started_at": "2026-01-01T00:00:00+00:00",
                "finished_at": "2026-01-01T00:10:00+00:00",
            }
        ],
    }
    (tmp_project / "runs" / "state.json").write_text(json.dumps({"docs": {doc: entry}}))
    return doc


def _reopen(doc, pages, tier=None):
    state.cmd_reopen(Namespace(doc=doc, pages=pages, tier=tier))
    return state.load_state()["docs"][doc]


@pytest.mark.parametrize("status", ["passed", "needs-human"])
def test_reopen_accepts_passed_and_needs_human(tmp_project, status):
    doc = _setup(tmp_project, status=status)
    assert _reopen(doc, "1")["status"] == "retrying"


@pytest.mark.parametrize("status", ["pending", "retrying"])
def test_reopen_refuses_open_documents(tmp_project, status):
    doc = _setup(tmp_project, status=status)
    with pytest.raises(SystemExit):
        _reopen(doc, "1")


def test_reopen_refuses_a_page_without_body_shard(tmp_project):
    doc = _setup(tmp_project)
    with pytest.raises(SystemExit):
        _reopen(doc, "3")


def test_reopen_keeps_each_pages_merged_tier(tmp_project):
    doc = _setup(tmp_project)
    pages = _reopen(doc, "1,2")["escalated_pages"]
    assert {n: e["tier"] for n, e in pages.items()} == {"1": "text", "2": "vision"}
    assert all(e["body"] is True and e["recheck_images"] for e in pages.values())


def test_reopen_deletes_grade_shards_always(tmp_project):
    doc = _setup(tmp_project)
    _reopen(doc, "2")
    assert not paths.grade_shard_path(doc, 2).exists()
    assert paths.grade_shard_path(doc, 1).exists()


def test_reopen_keeps_higher_body_shards_without_tier(tmp_project):
    doc = _setup(tmp_project)
    _reopen(doc, "2")
    assert paths.shard_path(doc, 2, "vision").exists()


def test_reopen_lower_tier_deletes_higher_body_shards(tmp_project):
    doc = _setup(tmp_project)
    entry = _reopen(doc, "2", tier="text")
    assert not paths.shard_path(doc, 2, "vision").exists()
    assert entry["escalated_pages"]["2"]["tier"] == "text"


def test_reopen_keeps_attempt_and_appends_attempt_record(tmp_project):
    doc = _setup(tmp_project, attempt=4)
    entry = _reopen(doc, "1")
    assert entry["attempt"] == 5
    assert entry["attempt_base"] == 4
    assert len(entry["attempts"]) == 2
    assert entry["attempts"][-1]["attempt"] == 5


def test_max_attempts_counts_from_attempt_base():
    entry = {
        "status": "retrying",
        "attempt": 5,
        "attempt_base": 4,
        "input_format": "pdf",
        "escalated_pages": {},
    }
    report = {
        "overall_passed": False,
        "gates": {"checks": []},
        "warnings": [],
        "rubric_verdict": {
            "per_page": [{"page_number": 1, "issues": ["dropped_text"]}]
        },
    }
    out = state.decide(entry, report, {1: "text"}, max_attempts=3)
    assert out["status"] == "retrying"


def test_scripts_stage_reruns_text_pages_after_reopen(tmp_project):
    doc = _setup(tmp_project)
    _reopen(doc, "1,2")
    assert plan.scripts_stage(doc) == {"extract_text": [1], "extract_images": [1, 2]}
