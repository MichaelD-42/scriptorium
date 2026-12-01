"""A book-style document: a running header above a header rule names the
current chapter (so it changes per chapter and repeats on fewer than 60% of
pages), each chapter starts with a label line ("Chapter 2") above its
title, and requirement headings end in a pictograph drawn from MarVoSym.
The TOC lists "2 Title" and "2.1.0.1 Requirement ☝"."""

import json

import fitz
import pytest

import glyphs
import paths
import toc as toc_lib
from conftest import run_script

CHAPTERS = ["Soil and Compost", "Watering", "Harvest", "Storage"]  # the last fills one page


def _book(path, mirrored=False):
    d = fitz.open()
    toc = []
    for c, title in enumerate(CHAPTERS, start=1):
        for p in range(1 if c == len(CHAPTERS) else 2):
            page = d.new_page()
            page.insert_text((60, 30), f"Chapter {c} {title}", fontsize=9)
            shift = 20 if mirrored and d.page_count % 2 == 0 else 0  # a two-sided layout
            page.draw_line((40 + shift, 40), (535 + shift, 40))
            if p == 0:
                page.insert_text((60, 110), f"Chapter {c}", fontsize=18, fontname="hebo")
                page.insert_text((60, 140), title, fontsize=18, fontname="hebo")
                toc.append([1, f"{c} {title}", d.page_count])
            page.insert_text((60, 200), f"The beds in part {p + 1} of this chapter are dug in autumn.", fontsize=11)
        page.insert_text((60, 230), "Each bed gets a layer of compost before winter comes.", fontsize=11)
    d.set_toc(toc)
    d.save(path)


@pytest.mark.parametrize("mirrored", [False, True])
def test_a_chapter_header_above_the_header_rule_is_furniture_and_the_label_joins_the_title(tmp_project, mirrored):
    _book(tmp_project / "input" / "book.pdf", mirrored)
    pages = ",".join(str(n) for n in range(1, 8))
    for script, args in (
        ("pdf-triage/scripts/triage.py", ()),
        ("extract-text/scripts/extract_text.py", ("--pages", pages, "--body-size", "11")),
    ):
        result = run_script(script, "--doc", "book", *args, cwd=tmp_project)
        assert result.returncode == 0, result.stderr
    headings, texts = [], []
    for n in range(1, 8):
        for e in json.loads(paths.shard_path("book", n, "text").read_text())["elements"]:
            texts.append(e.get("text", ""))
            if e["type"] == "heading":
                headings.append((e["level"], e["text"]))
    assert headings == [(1, f"{c} {t}") for c, t in enumerate(CHAPTERS, start=1)]
    assert not [t for t in texts if t.startswith("Chapter ")]


def test_a_pictograph_font_glyph_is_dropped_and_the_toc_symbol_ignored():
    assert glyphs.span_text({"text": "E", "font": "ABCDEF+MarVoSym"}, set()) == ""
    assert glyphs.span_text({"text": "E", "font": "Helvetica"}, set()) == "E"
    assert toc_lib.normalize_toc_text("2.1.0.1 Requirement ☝") == toc_lib.normalize_toc_text("2.1.0.1 Requirement ")


def test_a_running_header_inside_a_figure_region_is_no_figure_text():
    import figures
    import furniture as furniture_lib

    d = fitz.open()
    page = d.new_page()
    page.insert_text((60, 40), "3 Soil and Compost", fontsize=9)
    page.insert_text((200, 300), "Pump", fontsize=8)
    region = [50.0, 30.0, 500.0, 400.0]
    masked = {furniture_lib.furniture_key("3 Soil and Compost")}
    assert figures.figure_text_for_region(page, region) == "3 Soil and Compost\nPump"  # control
    assert figures.figure_text_for_region(page, region, masked) == "Pump"
