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


def test_a_shaded_row_with_thin_image_pieces_is_no_panel():
    """A table row shaded by a filled rect, with its cell borders drawn as
    thin bitmap pieces: the pieces are no pictures, so the row is no panel
    (a figure cut out of the table)."""
    d = _table_and_prose()
    page = d[0]
    page.draw_rect(fitz.Rect(60, 220, 540, 240), color=None, fill=(0, 0, 0))
    piece = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 60, 4), 0)
    piece.clear_with(128)
    for x in (230, 300, 400):
        page.insert_image(fitz.Rect(x, 220, x + 60, 223), pixmap=piece)
    assert figures.bitmap_panels(page) == []
    picture = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 40, 40), 0)
    picture.clear_with(128)
    page.draw_rect(fitz.Rect(60, 260, 300, 330), color=None, fill=(0.9, 0.9, 0.9))
    for x in (70, 180):
        page.insert_image(fitz.Rect(x, 270, x + 50, 320), pixmap=picture)
    assert len(figures.bitmap_panels(page)) == 1  # control: real pictures on a panel


def test_thin_bitmap_pieces_of_a_cell_border_are_no_images():
    """Cell-border pieces drawn as 3 pt bitmaps are rules, not pictures:
    neither script makes an image of them. A small icon still counts."""
    d = fitz.open()
    page = d.new_page()
    piece = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 60, 4), 0)
    piece.clear_with(128)
    for x in (230, 300, 400):
        page.insert_image(fitz.Rect(x, 220, x + 60, 223), pixmap=piece)
    icon = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 8, 8), 0)
    icon.clear_with(64)
    page.insert_image(fitz.Rect(70, 300, 78, 308), pixmap=icon)
    assert figures.bitmap_bboxes(page) == [[70.0, 300.0, 78.0, 308.0]]
