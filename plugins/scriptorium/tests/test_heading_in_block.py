"""A TOC-listed heading that PyMuPDF puts in one block with the body below
it (bold 12 pt "4.2.1 ..." wrapping onto a second line, then 10 pt body).
The block's whole text never matches the TOC entry, so the heading came
out as a paragraph."""

import json

import fitz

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


def test_leading_heading_run_needs_a_style_change():
    heading, body = _line("1.1 Scope", True, 12), _line("Body text.", False, 10)
    assert extract_text.leading_heading_run([heading, heading, body]) == 2
    assert extract_text.leading_heading_run([body, body]) == 2  # one style: no split
    assert extract_text.leading_heading_run([body, heading]) == 2  # a plain first line is no heading
