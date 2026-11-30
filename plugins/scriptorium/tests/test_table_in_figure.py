"""A small table inside a large diagram does not hide the diagram; a
table's own ruling stays a table."""

import fitz  # PyMuPDF
from conftest import load_script
from test_fill_rects import _state_diagram_page
from test_header_row_table import _header_row_page

W, H = 595.0, 842.0

figures = load_script("../lib/figures.py", "figures_table_in_figure")


def test_state_diagram_with_label_backgrounds_is_a_figure(tmp_path):
    pdf_path = tmp_path / "diagram.pdf"
    _state_diagram_page(pdf_path)
    with fitz.open(pdf_path) as doc:
        regions, excluded = figures.detect_figure_regions_with_exclusions(doc[0], 1, pdf_path)
    assert any(r["bbox"][0] <= 50 and r["bbox"][3] >= 340 for r in regions), excluded


def _diagram_with_small_table_page(path) -> None:
    """A large diagram (boxes and connector lines) with a small ruled 2x2
    legend table in one corner."""
    pdf = fitz.open()
    page = pdf.new_page(width=W, height=H)
    shape = page.new_shape()
    for box in (fitz.Rect(80, 200, 200, 260), fitz.Rect(320, 200, 440, 260), fitz.Rect(200, 380, 320, 440)):
        shape.draw_rect(box, radius=0.1)
        shape.finish(color=(0, 0, 0), fill=(0.8, 0.9, 1.0), width=0.8)
    for a, b in (((200, 230), (320, 230)), ((140, 260), (240, 380)), ((380, 260), (280, 380))):
        shape.draw_line(a, b)
        shape.finish(color=(0, 0, 0), width=0.8)
    shape.commit()
    page.insert_text((100, 235), "Source", fontsize=9)
    page.insert_text((340, 235), "Target", fontsize=9)
    page.insert_text((220, 415), "Store", fontsize=9)
    for x in (380, 420, 460):
        page.draw_line((x, 400), (x, 430), width=0.5)
    for y in (400, 415, 430):
        page.draw_line((380, y), (460, y), width=0.5)
    for x, y, t in ((382, 411, "Key"), (422, 411, "Val"), (382, 426, "a"), (422, 426, "b")):
        page.insert_text((x, y), t, fontsize=7)
    pdf.save(str(path))
    pdf.close()


def test_small_table_inside_a_diagram_does_not_hide_it(tmp_path):
    pdf_path = tmp_path / "legend.pdf"
    _diagram_with_small_table_page(pdf_path)
    with fitz.open(pdf_path) as doc:
        regions, excluded = figures.detect_figure_regions_with_exclusions(doc[0], 1, pdf_path)
    assert any(r["bbox"][0] <= 80 and r["bbox"][3] >= 440 for r in regions), excluded
    assert [r["reason"] for r in excluded if "table" in r["reason"]] == ["table_in_figure"], excluded


def test_ruled_table_row_stays_excluded_as_table(tmp_path):
    pdf_path = tmp_path / "row.pdf"
    _header_row_page(pdf_path, data_rows=0)
    with fitz.open(pdf_path) as doc:
        regions, excluded = figures.detect_figure_regions_with_exclusions(doc[0], 1, pdf_path)
    assert regions == [], regions
    assert [r["reason"] for r in excluded] == ["table_overlap"], excluded


def test_page_border_with_a_small_table_is_no_figure(tmp_path):
    """A one-page document with a border near the page edges: the border
    joins every drawing into one page-sized cluster, which a small table
    in it must not turn into a figure."""
    pdf = fitz.open()
    page = pdf.new_page(width=W, height=H)
    page.draw_rect(fitz.Rect(20, 20, W - 20, H - 20), width=1)
    page.draw_line((60, 120), (535, 120), width=0.5)
    for i in range(10):
        page.insert_text((60, 150 + 14 * i), f"Body text line {i} of the bordered page.", fontsize=10)
    for x in (60, 160, 260):
        page.draw_line((x, 400), (x, 430), width=0.5)
    for y in (400, 415, 430):
        page.draw_line((60, y), (260, y), width=0.5)
    for x, y, t in ((62, 411, "Key"), (162, 411, "Val"), (62, 426, "a"), (162, 426, "b")):
        page.insert_text((x, y), t, fontsize=8)
    pdf.save(str(tmp_path / "border.pdf"))
    pdf.close()
    with fitz.open(tmp_path / "border.pdf") as doc:
        regions, excluded = figures.detect_figure_regions_with_exclusions(doc[0], 1, tmp_path / "border.pdf")
    assert regions == [], (regions, excluded)
    assert [r["reason"] for r in excluded] == ["table_overlap"], excluded


def _ruled_table(page, xs, ys) -> None:
    for x in xs:
        page.draw_line((x, ys[0]), (x, ys[-1]), width=0.7)
    for y in ys:
        page.draw_line((xs[0], y), (xs[-1], y), width=0.7)


def _diagram_above_table_page(path) -> None:
    """A box diagram whose lowest connector ends 2 pt above a ruled
    two-column table: one drawing cluster holds both."""
    pdf = fitz.open()
    page = pdf.new_page(width=W, height=H)
    shape = page.new_shape()
    for box in (fitz.Rect(90, 120, 210, 170), fitz.Rect(300, 120, 420, 170), fitz.Rect(195, 260, 315, 310)):
        shape.draw_rect(box)
        shape.finish(color=(0, 0, 0), fill=(0.85, 0.9, 1.0), width=0.8)
    for a, b in (((210, 145), (300, 145)), ((150, 170), (240, 260)), ((360, 170), (270, 260)), ((255, 310), (255, 398))):
        shape.draw_line(a, b)
        shape.finish(color=(0, 0, 0), width=0.8)
    shape.commit()
    for x, y, t in ((110, 150, "Seeds"), (320, 150, "Water"), (220, 290, "Harvest")):
        page.insert_text((x, y), t, fontsize=9)
    _ruled_table(page, (80, 260, 440), tuple(400 + 18 * i for i in range(7)))
    rows = (("Rosen", "Roses"), ("Kräuter", "Herbs"), ("Bohnen", "Beans"), ("Erbsen", "Peas"), ("Kürbis", "Pumpkin"), ("Salat", "Lettuce"))
    for i, (de, en) in enumerate(rows):
        page.insert_text((84, 412 + 18 * i), de, fontsize=9)
        page.insert_text((264, 412 + 18 * i), en, fontsize=9)
    pdf.save(str(path))
    pdf.close()


def test_a_diagram_right_above_a_table_is_still_a_figure(tmp_path):
    pdf_path = tmp_path / "above.pdf"
    _diagram_above_table_page(pdf_path)
    with fitz.open(pdf_path) as doc:
        regions, excluded = figures.detect_figure_regions_with_exclusions(doc[0], 1, pdf_path)
    assert [r for r in regions if r["bbox"][1] <= 120 and 310 <= r["bbox"][3] < 410], (regions, excluded)


def _chart_in_cell_page(path) -> None:
    """A chart set in the first cell of a ruled table, its captions in the
    row below."""
    pdf = fitz.open()
    page = pdf.new_page(width=W, height=H)
    _ruled_table(page, (80, 300, 420), (200, 360, 378))
    for a, b in (((110, 220), (110, 340)), ((110, 340), (280, 340)), ((108, 250), (280, 250)), ((108, 280), (280, 280)), ((108, 310), (280, 310))):
        page.draw_line(a, b, color=(0.5, 0.5, 0.5), width=0.4)
    page.draw_polyline([(110, 340), (150, 320), (190, 290), (230, 250), (270, 225)], color=(0, 0, 1), width=1.2)
    for y, t in ((253, "75"), (283, "50"), (313, "25")):
        page.insert_text((92, y), t, fontsize=7)
    page.insert_text((84, 372), "Wachstum", fontsize=9)
    page.insert_text((304, 372), "Growth", fontsize=9)
    pdf.save(str(path))
    pdf.close()


def test_a_chart_in_a_table_cell_is_a_figure(tmp_path):
    pdf_path = tmp_path / "cell.pdf"
    _chart_in_cell_page(pdf_path)
    with fitz.open(pdf_path) as doc:
        regions, excluded = figures.detect_figure_regions_with_exclusions(doc[0], 1, pdf_path)
    assert [r for r in regions if r["bbox"][0] >= 80 and r["bbox"][2] <= 300 and r["bbox"][3] <= 360 + 10], (regions, excluded)


def test_a_chart_in_a_table_cell_leaves_its_labels_out_of_the_table(tmp_project):
    import json

    import paths
    from conftest import run_script

    _chart_in_cell_page(tmp_project / "input" / "cell.pdf")
    result = run_script("extract-text/scripts/extract_text.py", "--doc", "cell", "--pages", "1", "--body-size", "9", cwd=tmp_project)
    assert result.returncode == 0, result.stderr
    tables = [e for e in json.loads(paths.shard_path("cell", 1, "text").read_text())["elements"] if e["type"] == "table"]
    assert [t["rows"] for t in tables] == [[["Wachstum", "Growth"]]]


def test_shaded_lines_in_a_table_cell_are_no_figure(tmp_path):
    """A cell whose text lines each sit on a shaded band: fills, no chart."""
    pdf = fitz.open()
    page = pdf.new_page(width=W, height=H)
    _ruled_table(page, (80, 300, 420), (200, 300, 318))
    for i in range(6):
        page.draw_rect(fitz.Rect(84, 206 + 15 * i, 296, 218 + 15 * i), color=None, fill=(0.85, 0.85, 0.85))
        page.insert_text((86, 216 + 15 * i), f"Beet {i + 1} wird im Herbst umgegraben", fontsize=9)
    page.insert_text((84, 312), "Rosen", fontsize=9)
    page.insert_text((304, 312), "Roses", fontsize=9)
    pdf_path = tmp_path / "shaded.pdf"
    pdf.save(str(pdf_path))
    pdf.close()
    with fitz.open(pdf_path) as doc:
        regions, excluded = figures.detect_figure_regions_with_exclusions(doc[0], 1, pdf_path)
    assert regions == [], (regions, excluded)
