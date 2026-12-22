"""A blank span at the end of a line (Word's paragraph mark, often set in
a larger size) sets no size: a bold keyword line at body size is no
sub-heading just because its trailing space is larger."""

import fitz

from conftest import load_script

extract_text = load_script("extract-text/scripts/extract_text.py", "extract_text_blank_span")


def _keyword_line_blocks(tmp_path):
    d = fitz.open()
    page = d.new_page()
    page.insert_text((72, 100), "1 Control flow", fontsize=14, fontname="hebo")
    page.insert_text((72, 130), "WHEN", fontsize=10, fontname="hebo")
    page.insert_text((72 + fitz.get_text_length("WHEN", "hebo", 10), 130), " ", fontsize=11)
    page.insert_text((72, 150), "the switch is pressed the lamp turns on.", fontsize=10)
    d.save(tmp_path / "k.pdf")
    blocks, _ = extract_text.extract_page_text_blocks(fitz.open(tmp_path / "k.pdf")[0], 10.0)
    return [line for block in blocks for line in block["lines"]]


def test_a_trailing_blank_span_sets_no_size(tmp_path):
    line = next(line for line in _keyword_line_blocks(tmp_path) if line["text"] == "WHEN")
    assert line["max_size"] == 10.0


def test_a_bold_keyword_at_body_size_is_no_sub_heading(tmp_path):
    line = next(line for line in _keyword_line_blocks(tmp_path) if line["text"] == "WHEN")
    assert not extract_text.is_sub_heading_candidate([line], 10.0)
