"""A TOC-listed heading that PyMuPDF puts in one block with the body below
it (bold 12 pt "4.2.1 ..." wrapping onto a second line, then 10 pt body).
The block's whole text never matches the TOC entry, so the heading came
out as a paragraph."""

import json

import fitz
import pytest

import paths
from conftest import load_script, run_script

extract_text = load_script("extract-text/scripts/extract_text.py", "extract_text_heading_in_block")

HEADING = "4.2.1 Power supply and battery charging of the weather station / Stromversorgung"


def _elements(tmp_project):
    d = fitz.open()
    page = d.new_page()
    page.insert_text((57, 200), "4.2.1 Power supply and battery charging of the weather station /", fontsize=12, fontname="hebo")
    page.insert_text((57, 214), "Stromversorgung", fontsize=12, fontname="hebo")
    page.insert_text((57, 228), "The station runs from a solar panel and charges its battery by day.", fontsize=10)
    d.set_toc([[1, "4 Electrics", 1], [2, "4.2 Power", 1], [3, HEADING, 1]])
    d.save(tmp_project / "input" / "spec.pdf")
    blocks, _ = extract_text.extract_page_text_blocks(fitz.open(tmp_project / "input" / "spec.pdf")[0], 10.0)
    assert len(blocks) == 1 and len(blocks[0]["lines"]) == 3  # the quirk: one block
    for script, args in (
        ("pdf-triage/scripts/triage.py", ()),
        ("extract-text/scripts/extract_text.py", ("--pages", "1", "--body-size", "10")),
    ):
        result = run_script(script, "--doc", "spec", *args, cwd=tmp_project)
        assert result.returncode == 0, result.stderr
    return json.loads(paths.shard_path("spec", 1, "text").read_text())["elements"]


def test_a_wrapped_toc_heading_sharing_a_block_with_its_body_is_split(tmp_project):
    assert [(e["type"], e.get("level"), e["text"]) for e in _elements(tmp_project)] == [
        ("heading", 3, HEADING),
        ("paragraph", None, "The station runs from a solar panel and charges its battery by day."),
    ]


def _line(text, bold, size):
    return {"text": text, "bold": bold, "max_size": size, "bbox": [0, 0, 100, 10]}


def test_heading_style_runs_need_a_style_change():
    heading, body = _line("1.1 Scope", True, 12), _line("Body text.", False, 10)
    assert extract_text.heading_style_runs([heading, heading, body]) == [0]
    assert extract_text.heading_style_runs([body, body]) == []  # one style: no split
    assert extract_text.heading_style_runs([body, heading]) == [1]  # a heading after the body
    assert extract_text.heading_style_runs([body, heading, body]) == [1]


def test_a_toc_listed_first_line_in_body_style_is_split(tmp_project):
    """Requirement IDs set in the body's own font and size, first line of
    the block: only the TOC tells them apart."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((72, 200), "5.1.1.1 Note", fontsize=12)
    page.insert_text((72, 214), "The pump stops when the tank is empty.", fontsize=12)
    d.set_toc([[1, "5 Pump", 1], [2, "5.1 Control", 1], [3, "5.1.1 Levels", 1], [4, "5.1.1.1 Note", 1]])
    d.save(tmp_project / "input" / "pump.pdf")
    for script, args in (
        ("pdf-triage/scripts/triage.py", ()),
        ("extract-text/scripts/extract_text.py", ("--pages", "1", "--body-size", "12")),
    ):
        result = run_script(script, "--doc", "pump", *args, cwd=tmp_project)
        assert result.returncode == 0, result.stderr
    elements = json.loads(paths.shard_path("pump", 1, "text").read_text())["elements"]
    assert [(e["type"], e.get("level"), e["text"]) for e in elements] == [
        ("heading", 4, "5.1.1.1 Note"),
        ("paragraph", None, "The pump stops when the tank is empty."),
    ]


def test_a_section_title_after_the_last_paragraph_is_split(tmp_project):
    """No TOC: a bold, larger section title that PyMuPDF grouped with the
    paragraph above it, as its last lines."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((63, 100), "Overview", fontsize=14, fontname="hebo")
    page.insert_text((63, 130), "The club keeps its tools in the shed behind the garden.", fontsize=12)
    page.insert_text((63, 145), "II.", fontsize=14, fontname="hebo")
    page.insert_text((63, 162), "Rules of the shed", fontsize=14, fontname="hebo")
    page.insert_text((63, 200), "Return every tool clean and dry.", fontsize=12)
    d.save(tmp_project / "input" / "shed.pdf")
    blocks, _ = extract_text.extract_page_text_blocks(fitz.open(tmp_project / "input" / "shed.pdf")[0], 12.0)
    assert any(len(b["lines"]) == 3 for b in blocks)  # the quirk: body and title in one block
    for script, args in (
        ("pdf-triage/scripts/triage.py", ()),
        ("extract-text/scripts/extract_text.py", ("--pages", "1", "--body-size", "12")),
    ):
        result = run_script(script, "--doc", "shed", *args, cwd=tmp_project)
        assert result.returncode == 0, result.stderr
    elements = json.loads(paths.shard_path("shed", 1, "text").read_text())["elements"]
    assert [(e["type"], e["text"]) for e in elements] == [
        ("heading", "Overview"),
        ("paragraph", "The club keeps its tools in the shed behind the garden."),
        ("heading", "II. Rules of the shed"),
        ("paragraph", "Return every tool clean and dry."),
    ]


def test_a_bold_line_with_a_plain_trailing_space_is_bold():
    d = fitz.open()
    page = d.new_page()
    page.insert_text((60, 100), "Watering days", fontname="hebo", fontsize=10)
    width = fitz.get_text_length("Watering days", fontname="hebo", fontsize=10)
    page.insert_text((60 + width, 100), "  ", fontname="helv", fontsize=10)
    blocks, _ = extract_text.extract_page_text_blocks(page, 10.0)
    assert blocks[0]["lines"][0]["bold"] is True


@pytest.mark.parametrize(("text", "expected"), [
    ("Abbildung Beet mit Kräutern", False),
    ("Figure 2 A bed of herbs", False),
    ("A bed of herbs", True),
])
def test_a_bold_larger_caption_is_no_sub_heading(text, expected):
    line = {"text": text, "bbox": [57, 419, 231, 437], "max_size": 12.0, "bold": True}
    assert extract_text.is_sub_heading_candidate([line], 10.0) is expected


def test_heading_sizes_a_rounding_error_apart_share_a_level():
    d = fitz.open()
    for size in (18.02, 17.98):
        page = d.new_page()
        page.insert_text((63, 100), "Rules of the shed", fontsize=size, fontname="hebo")
        page.insert_text((63, 130), "Return every tool clean and dry after use.", fontsize=12)
    ranks = extract_text.document_heading_size_ranks(d, 12.0, set())
    levels = set()
    for page in d:
        blocks, _ = extract_text.extract_page_text_blocks(page, 12.0)
        line = blocks[0]["lines"][0]
        levels.add(extract_text.classify_heading_level(line["text"], True, line["max_size"], 12.0, {}, ranks, single_line=True))
    assert levels == {1}
