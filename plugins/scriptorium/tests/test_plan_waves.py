"""plan.py --wave: on attempt 0 of a PDF, the riskiest pages are extracted
and graded first (wave 1); wave 2 is what is left, read from disk."""

import json

import elements as elements_lib
import paths
from conftest import load_script

plan = load_script("queue-state/scripts/plan.py", "queue_plan_waves")


def _pages(n, risky=(), signals=None):
    signals = signals or {}
    return [
        {
            "page_number": i,
            "tier": "text",
            "risk": 3 if i in risky else 0,
            "signals": signals.get(i, []),
        }
        for i in range(1, n + 1)
    ]


def _setup(tmp_project, pages, fmt="pdf", attempt=0, escalated=None):
    doc = "d"
    (tmp_project / "input" / f"{doc}.{fmt}").write_bytes(b"")
    paths.triage_json(doc).parent.mkdir(parents=True, exist_ok=True)
    paths.triage_json(doc).write_text(
        json.dumps({"page_count": len(pages), "pages": pages})
    )
    entry = {
        "status": "pending",
        "attempt": attempt,
        "input_format": fmt,
        "format": "md",
        "escalated_pages": escalated or {},
    }
    (tmp_project / "runs" / "state.json").write_text(json.dumps({"docs": {doc: entry}}))
    return doc


def test_wave_one_size_15_percent_bounded():
    assert len(plan.wave_one(_pages(100))) == 15
    assert len(plan.wave_one(_pages(20))) == 5
    assert len(plan.wave_one(_pages(400))) == 30
    assert plan.wave_one(_pages(4)) == [1, 2, 3, 4]


def test_wave_one_takes_highest_risk_then_page_order():
    assert plan.wave_one(_pages(40, risky={7, 30})) == [1, 2, 3, 4, 7, 30]


def test_wave_one_covers_every_signal_present():
    pages = _pages(100, risky=set(range(1, 40)), signals={90: ["ocr"]})
    pages[89]["risk"] = 2
    assert 90 in plan.wave_one(pages)


def test_wave_one_never_exceeds_cap_for_coverage():
    signals = {i: [f"quirk:q{i}"] for i in range(1, 41)}
    pages = _pages(400, signals=signals)
    for p in pages[:40]:
        p["risk"] = p["page_number"]  # higher page, higher risk
    wave = plan.wave_one(pages)
    assert len(wave) == 30
    assert wave == list(range(11, 41))


def test_scripts_wave_two_is_pages_outside_wave_one(tmp_project):
    doc = _setup(tmp_project, _pages(20, risky={20}))
    out = plan.scripts_stage(doc, wave=2)
    assert out["extract_text"] == list(range(5, 20))
    assert 20 not in out["extract_images"]


def test_extract_wave_one_batches_only_wave_one_pages(tmp_project):
    pages = _pages(20, risky={20})
    pages[19]["tier"] = pages[10]["tier"] = "ocr"
    doc = _setup(tmp_project, pages)
    out = plan.extract_stage(doc, None, wave=1)
    assert [p for b in out["batches"] for p in b["pages"]] == [20]


def test_extract_wave_two_skips_done_wave_one_pages_but_keeps_reset_images(tmp_project):
    pages = _pages(20, risky={19, 20})
    pages[19]["tier"] = pages[10]["tier"] = "ocr"
    doc = _setup(tmp_project, pages)
    elements_lib.write_shard(
        paths.shard_path(doc, 20, "ocr"), 20, []
    )  # wave 1 did page 20's body
    elements_lib.write_shard(
        paths.shard_path(doc, 19, "image"), 19, [{"type": "image", "asset": "a.png"}]
    )
    out = plan.extract_stage(doc, None, wave=2)
    assert [p for b in out["batches"] for p in b["pages"]] == [11, 19]


def test_grade_wave_two_is_pages_without_grade_shard(tmp_project):
    doc = _setup(tmp_project, _pages(6))
    elements_lib.save_doc(
        paths.elements_json(doc), {"doc": doc, "page_count": 6, "pages": {}}
    )
    for n in (1, 2, 3, 4, 5):
        paths.grade_shard_path(doc, n).parent.mkdir(parents=True, exist_ok=True)
        paths.grade_shard_path(doc, n).write_text("{}")
    out = plan.grade_stage(doc, None, wave=2)
    assert [p for b in out["batches"] for p in b["pages"]] == [6]


def test_wave_ignored_for_docx_and_retries(tmp_project, capsys):
    doc = _setup(tmp_project, _pages(20), fmt="docx")
    assert plan.scripts_stage(doc, wave=1) == plan.scripts_stage(doc)
    assert "warning:" in capsys.readouterr().err
