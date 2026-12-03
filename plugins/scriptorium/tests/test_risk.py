"""lib/risk.py: which pages are likely to fail the first grade, so they go
first (wave 1). Pages are built here with fitz; no document text."""

import fitz
import risk

BODY = 10.0


def _page(lines=(), drawings=0, grid=None):
    """lines: (bold_label, rest, size) rows; grid: (h, v) ruling counts."""
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    y = 80
    for label, rest, size in lines:
        x = 72
        if label:
            page.insert_text((x, y), label, fontname="hebo", fontsize=size)
            x += fitz.get_text_length(label, "hebo", size) + 4
        if rest:
            page.insert_text((x, y), rest, fontname="helv", fontsize=size)
        y += size * 1.6
    for i in range(drawings):
        page.draw_circle((300 + i % 20, 600 + i // 20), 1)
    if grid:
        h, v = grid
        for i in range(h):
            page.draw_line((72, 400 + 20 * i), (500, 400 + 20 * i))
        for i in range(v):
            page.draw_line((72 + 100 * i, 400), (72 + 100 * i, 400 + 20 * (h - 1)))
    return doc, page


def _signals(page, **kw):
    return risk.page_signals(
        page, BODY, **{"tier": "text", "bitmap": False, "quirks": [], **kw}
    )


def test_bold_line_start_at_body_size_flags_bold_body_runs():
    _, page = _page([("Mode:", "the unit starts in standby", BODY)] * 3)
    assert "bold_body_runs" in _signals(page)


def test_two_bold_labels_are_not_enough():
    _, page = _page([("Mode:", "the unit starts in standby", BODY)] * 2)
    assert "bold_body_runs" not in _signals(page)


def test_bold_heading_above_body_size_does_not_flag():
    _, page = _page([("Overview", "of the unit", 16)] * 3)
    assert "bold_body_runs" not in _signals(page)


def test_whole_bold_line_does_not_flag():
    _, page = _page([("A bold line on its own", "", BODY)] * 3)
    assert "bold_body_runs" not in _signals(page)


def test_many_drawings_flag_dense_drawings():
    _, page = _page(drawings=risk.DENSE_DRAWINGS + 1)
    assert "dense_drawings" in _signals(page)
    _, page = _page(drawings=10)
    assert "dense_drawings" not in _signals(page)


def test_ruled_grid_flags_table_but_a_page_frame_does_not():
    _, page = _page(grid=(5, 4))
    assert "table" in _signals(page)
    _, page = _page(grid=(2, 2))
    assert "table" not in _signals(page)


def test_ocr_tier_bitmap_and_quirk_signals():
    _, page = _page()
    assert _signals(page, tier="ocr", bitmap=True, quirks=["layout_table"]) == [
        "ocr",
        "bitmap",
        "quirk:layout_table",
    ]


def test_risk_is_sum_of_weights():
    assert risk.score(["bold_body_runs", "quirk:layout_table", "ocr"]) == (
        risk.WEIGHTS["bold_body_runs"] + risk.WEIGHTS["quirk"] + risk.WEIGHTS["ocr"]
    )
    assert risk.score([]) == 0


def test_triage_writes_risk_and_signals_per_page(tmp_project):
    import json
    import shutil

    from conftest import EXAMPLES_ROOT, run_script

    shutil.copyfile(EXAMPLES_ROOT / "sample.pdf", tmp_project / "input" / "sample.pdf")
    result = run_script("pdf-triage/scripts/triage.py", "--doc", "sample", cwd=tmp_project)
    assert result.returncode == 0, result.stderr
    pages = json.loads((tmp_project / "work" / "sample" / "triage.json").read_text())["pages"]
    assert all(isinstance(p["signals"], list) and p["risk"] == risk.score(p["signals"]) for p in pages)
