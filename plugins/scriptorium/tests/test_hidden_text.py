"""Text a PDF carries in its text layer but a clip path keeps off the page
(a slide exported with part of its content cut off): no renderer draws it
and the clipped text layer leaves it out, so merge.py keeps it, marked
hidden, after the page's content (lib/hidden_text.py)."""

from collections import Counter

import fitz  # PyMuPDF
import hidden_text
from conftest import load_script
from reportlab.pdfgen import canvas

merge = load_script("assemble-output/scripts/merge.py", "merge_hidden")
assemble = load_script("assemble-output/scripts/assemble.py", "assemble_hidden")
gates = load_script("grade-output/scripts/gates.py", "gates_hidden")

HIDDEN_WORDS = {"optional", "greenhouse", "orchard", "total", "harvest"}


def _deck(path, hidden=True, lower=(("Optional greenhouse", "M04/31"), ("Optional orchard", "M09/32"), ("Total harvest", "12"))):
    """A 960x540 slide: a title and one visible row, then rows drawn under
    a clip path that covers only the upper half (hidden=True)."""
    c = canvas.Canvas(str(path), pagesize=(960, 540))
    c.setFont("Helvetica", 14)
    c.drawString(40, 500, "Garden plan for the next seasons")
    c.drawString(40, 440, "Vegetable beds")
    c.drawString(400, 440, "M03/30")
    c.saveState()
    if hidden:
        clip = c.beginPath()
        clip.rect(0, 300, 960, 240)
        c.clipPath(clip, stroke=0, fill=0)
    for i, (label, start) in enumerate(lower):
        c.drawString(40, 200 - 30 * i, label)
        c.drawString(400, 200 - 30 * i, start)
    c.restoreState()
    c.save()
    return path


def test_the_fixture_hides_its_lower_rows(tmp_path):
    page = fitz.open(_deck(tmp_path / "d.pdf"))[0]
    shown = page.get_text().lower()
    assert "vegetable" in shown and not any(w in shown for w in HIDDEN_WORDS)


def test_hidden_rows_are_read_top_to_bottom_one_row_each(tmp_path):
    page = fitz.open(_deck(tmp_path / "d.pdf"))[0]
    assert hidden_text.hidden_rows(page) == [
        "Optional greenhouse | M04/31", "Optional orchard | M09/32", "Total harvest | 12",
    ]


def test_a_page_that_draws_everything_has_no_hidden_text(tmp_path):
    assert hidden_text.hidden_rows(fitz.open(_deck(tmp_path / "d.pdf", hidden=False))[0]) == []


def test_fewer_hidden_words_than_the_minimum_are_left_out(tmp_path):
    page = fitz.open(_deck(tmp_path / "d.pdf", lower=(("Pond", ""),)))[0]
    assert hidden_text.hidden_rows(page) == []


def _pages(n_elements=1):
    els = [{"type": "paragraph", "text": "Garden plan for the next seasons"}][:n_elements]
    return {1: {"page_number": 1, "tier": "vision", "elements": els}}


def test_merge_appends_a_marker_and_the_rows_on_any_tier(tmp_path):
    pages = _pages()
    merge.add_hidden_text(pages, _deck(tmp_path / "d.pdf"))
    els = pages[1]["elements"]
    assert els[1] == {"type": "paragraph", "text": hidden_text.MARKER_TEXT, "hidden": True}
    assert [e["text"] for e in els[2:]] == ["Optional greenhouse | M04/31", "Optional orchard | M09/32", "Total harvest | 12"]
    md = assemble.elements_to_markdown(els)
    assert f"> **{hidden_text.MARKER_TEXT}**\n>\n> Optional greenhouse | M04/31\n>\n" in md
    assert md.rstrip().endswith("> Total harvest | 12")


def test_a_printed_toc_page_gets_none(tmp_path):
    pages = _pages()
    pages[1]["skipped"] = "toc"
    merge.add_hidden_text(pages, _deck(tmp_path / "d.pdf"))
    assert len(pages[1]["elements"]) == 1


def test_gates_ignore_hidden_text_and_warn_of_it(tmp_path):
    pages = _pages(0)
    merge.add_hidden_text(pages, _deck(tmp_path / "d.pdf"))
    doc = {"pages": pages}
    assert gates.check_no_empty_pages(doc)["passed"] is False
    assert sum(sum(gates._element_words(el).values()) for el in pages[1]["elements"]) == 0
    (warning,) = gates.check_hidden_text(doc)
    assert warning["name"] == "hidden_text" and warning["page"] == 1 and warning["rows"] == 3
    assert gates.check_text_layer_coverage(doc, {1: Counter()})["passed"]


def test_a_line_cut_off_part_way_is_not_hidden(tmp_path):
    """A table cell clips text that overflows it: the visible start is
    already extracted, so the line is no hidden text."""
    path = tmp_path / "cell.pdf"
    c = canvas.Canvas(str(path), pagesize=(595, 842))
    c.setFont("Helvetica", 10)
    c.saveState()
    clip = c.beginPath()
    clip.rect(70, 690, 90, 20)
    c.clipPath(clip, stroke=0, fill=0)
    c.drawString(72, 696, "Watering schedule overflowing its narrow table cell boundary")
    c.restoreState()
    c.save()
    page = fitz.open(path)[0]
    assert "watering" in page.get_text().lower() and "boundary" not in page.get_text().lower()
    assert hidden_text.hidden_rows(page) == []
