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


def test_numbered_plain_headings_without_a_toc_take_their_depth(tmp_project):
    """No TOC; the headings are only a little larger than the body and not
    bold. The number and its title are two spans on one row, and a small
    reference line shares their block."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((71, 80), "1", fontsize=14, fontname="hebo")
    page.insert_text((107, 80), "Garden beds", fontsize=14, fontname="hebo")
    page.insert_text((71, 110), "Every bed is dug in spring and covered in autumn.", fontsize=10)
    page.insert_text((71, 140), "1.2.1", fontsize=12)
    page.insert_text((107, 140), "Soil for the herb bed", fontsize=12)
    page.insert_text((415, 152), "[REF: GARDEN_0042]", fontsize=9)
    page.insert_text((71, 180), "Mix sand into the soil before planting the herbs.", fontsize=10)
    d.save(tmp_project / "input" / "beds.pdf")
    for script, args in (
        ("pdf-triage/scripts/triage.py", ()),
        ("extract-text/scripts/extract_text.py", ("--pages", "1", "--body-size", "10")),
    ):
        result = run_script(script, "--doc", "beds", *args, cwd=tmp_project)
        assert result.returncode == 0, result.stderr
    elements = json.loads(paths.shard_path("beds", 1, "text").read_text())["elements"]
    headings = [(e["text"], e["level"]) for e in elements if e["type"] == "heading"]
    assert headings == [("1 Garden beds", 1), ("1.2.1 Soil for the herb bed", 3)]
    assert any(e["type"] == "paragraph" and e["text"] == "[REF: GARDEN_0042]" for e in elements)


def test_deeper_numbered_headings_at_body_size_follow_a_found_heading(tmp_project):
    """No TOC. "1.2.1" is a little larger than the body; "1.2.1.1" below it
    is set like the body, on the next page. A deeper number without a found
    ancestor, and one that is a sentence, stay paragraphs."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((71, 80), "1.2.1", fontsize=12)
    page.insert_text((107, 80), "Soil for the herb bed", fontsize=12)
    page.insert_text((71, 110), "Mix sand into the soil before planting the herbs.", fontsize=10)
    page = d.new_page()
    page.insert_text((71, 80), "1.2.1.1 Seeds and cuttings", fontsize=10)
    page.insert_text((71, 110), "Sow the seeds thinly and keep them moist.", fontsize=10)
    page.insert_text((71, 140), "1.2.1.2 Water the seedlings every morning.", fontsize=10)
    page.insert_text((71, 170), "7.3.2.1 Tools on loan", fontsize=10)
    d.save(tmp_project / "input" / "beds.pdf")
    for script, args in (
        ("pdf-triage/scripts/triage.py", ()),
        ("extract-text/scripts/extract_text.py", ("--pages", "2", "--body-size", "10")),
    ):
        result = run_script(script, "--doc", "beds", *args, cwd=tmp_project)
        assert result.returncode == 0, result.stderr
    elements = json.loads(paths.shard_path("beds", 2, "text").read_text())["elements"]
    assert [(e["text"], e["level"]) for e in elements if e["type"] == "heading"] == [("1.2.1.1 Seeds and cuttings", 4)]
    paragraphs = {e["text"] for e in elements if e["type"] == "paragraph"}
    assert {"1.2.1.2 Water the seedlings every morning.", "7.3.2.1 Tools on loan"} <= paragraphs


def test_a_bare_number_or_a_number_alone_is_no_numbered_heading(tmp_project):
    """No TOC. A footer "7 Garden plan ..." and a table cell "3 2,0 ..."
    start with a bare number; "1.3.1" stands alone, its title in the next
    block. None of them is a heading by its number."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((71, 80), "1.2.1", fontsize=12)
    page.insert_text((107, 80), "Soil for the herb bed", fontsize=12)
    page.insert_text((71, 110), "Mix sand into the soil before planting the herbs.", fontsize=10)
    page.insert_text((71, 140), "3 2,0 Water per bed", fontsize=12)
    page.insert_text((71, 170), "1.3.1", fontsize=12)
    page.insert_text((71, 230), "Keep the paths free of weeds all summer long.", fontsize=10)
    page.insert_text((71, 800), "7 Garden plan | Version 2", fontsize=12)
    d.save(tmp_project / "input" / "beds.pdf")
    for script, args in (
        ("pdf-triage/scripts/triage.py", ()),
        ("extract-text/scripts/extract_text.py", ("--pages", "1", "--body-size", "10")),
    ):
        result = run_script(script, "--doc", "beds", *args, cwd=tmp_project)
        assert result.returncode == 0, result.stderr
    elements = json.loads(paths.shard_path("beds", 1, "text").read_text())["elements"]
    assert [e["text"] for e in elements if e["type"] == "heading"] == ["1.2.1 Soil for the herb bed"]


def test_a_title_beside_its_heading_takes_its_level():
    heading = {"type": "heading", "level": 2, "text": "2.1 Pflege der Beete", "bbox": [43, 134, 261, 148]}
    twin = {"type": "heading", "level": 6, "sub_heading": True, "text": "Care of the Beds", "bbox": [437, 134, 616, 148]}
    label = {"type": "paragraph", "text": "Information", "bbox": [437, 166, 515, 180]}
    body = {"type": "paragraph", "text": "The beds are dug in spring.", "bbox": [437, 197, 808, 238]}
    elements = [heading, twin, label, body]
    extract_text.adopt_twin_heading_levels(elements, 12.0)
    assert (twin["type"], twin["level"], twin["sub_heading"]) == ("heading", 2, True)
    assert label["type"] == "paragraph" and body["type"] == "paragraph"


def _row(text, size=10.0, bold=False, x0=57.0):
    return {"text": text, "masked": text, "bbox": [x0, 154.0, x0 + 6 * len(text), 170.0], "max_size": size, "bold": bold}


def test_a_line_with_a_bare_number_is_no_sub_heading():
    """A footer, a table cell or a formula opening with a bare number, a
    hair above body size, is no sub-heading; neither is a bold number
    standing alone on its row."""
    for line in (_row("7 Garden plan | Version 2", 10.01), _row("3 2,0 Water per bed", 10.01), _row("1.3.1", 12.0, bold=True)):
        assert not extract_text.is_sub_heading_candidate([line], 10.0), line["text"]
    assert extract_text.is_sub_heading_candidate([_row("1.3.1", 12.0, bold=True), _row("Care of the herb bed", 10.0, True, 93.0)], 10.0)
    assert extract_text.is_sub_heading_candidate([_row("1.3.1 Care of the herb bed", 10.5)], 10.0)


def test_a_number_and_its_title_on_one_row_are_one_heading_above_the_body():
    """PyMuPDF set the number, its title and the body in one block; the
    number is set a size apart from its title."""
    lines = [
        _row("1.3.1", 12.0, bold=True),
        _row("Care of the herb bed", 10.0, True, 93.0),
        {**_row("Cut the herbs back in autumn and cover the bed.", 10.0, x0=57.0), "bbox": [57.0, 172.0, 400.0, 186.0]},
    ]
    pieces = extract_text.split_heading_runs([({"bbox": [57.0, 154.0, 400.0, 186.0], "lines": lines}, lines)], 10.0, {"1 garden": 1}, {})
    assert [[line["text"] for line in piece] for _, piece in pieces] == [
        ["1.3.1", "Care of the herb bed"],
        ["Cut the herbs back in autumn and cover the bed."],
    ]
