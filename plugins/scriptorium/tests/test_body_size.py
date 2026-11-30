"""The body size is the prose's, not a small-print table's: when 6 pt
table cells outweigh the 12 pt prose, a body size of 6 makes every 12 pt
paragraph a heading."""

import fitz

import figures
import fonts


def _table_and_prose():
    d = fitz.open()
    page = d.new_page()
    page.insert_text((60, 80), "The garden club meets on the first Monday of every month.", fontsize=12)
    page.insert_text((60, 100), "Members bring their own seeds and tools.", fontsize=12)
    for row in range(31):
        y = 140 + row * 20
        page.draw_line((60, y), (540, y))
    for x in (60, 220, 380, 540):
        page.draw_line((x, 140), (x, 740))
    for row in range(30):
        for col, x in enumerate((60, 220, 380)):
            page.insert_text((x + 4, 154 + row * 20), f"Bed {row}.{col} tomatoes beans and onions", fontsize=6)
    return d


def test_table_text_does_not_set_the_body_size():
    assert round(fonts.document_body_size(_table_and_prose())) == 12


def test_a_document_that_is_all_table_still_has_a_body_size():
    d = _table_and_prose()
    d[0].add_redact_annot(fitz.Rect(0, 60, 600, 110))
    d[0].apply_redactions()
    assert round(fonts.document_body_size(d)) == 6


def test_a_small_font_table_is_no_figure(tmp_path):
    """With the body size right, the table's 6 pt cells are smaller than
    the body. Next to small drawings (column-head icons) they made one
    figure zone that swallowed the table."""
    d = _table_and_prose()
    for i in range(6):
        d[0].draw_rect(fitz.Rect(230 + i * 30, 120, 250 + i * 30, 136))
    pdf = tmp_path / "table.pdf"
    d.save(pdf)
    page = fitz.open(pdf)[0]
    regions, excluded = figures.detect_figure_regions_with_exclusions(page, 1, pdf)
    assert not [r for r in excluded if r["reason"] == "table_in_figure"]
    assert not [r for r in regions if r["bbox"][3] > 300]  # no region reaches into the table
