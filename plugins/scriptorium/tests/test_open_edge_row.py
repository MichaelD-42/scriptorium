"""Follow-up R20: a table row at a page edge with no rule on its open side.

A table that continues from the previous page often starts with a row that
has no top rule: its column rules start above the page's first text line,
but no horizontal rule closes the row. pdfplumber builds cells only between
two horizontal edges, so that row was dropped and its text became a loose
paragraph. `figures.page_tables` now adds a cap rule (as an explicit
horizontal line, only across those column rules) where at least two
vertical rules start above the page's first text line (or end below its
last) with no horizontal rule there.
"""

import figures as figures_lib
import fitz  # PyMuPDF

W, H = 595.0, 842.0


def _table_pdf(path, open_top: bool) -> None:
    pdf = fitz.open()
    page = pdf.new_page(width=W, height=H)
    xs = (64, 160, 450)
    top, rows = 40, (60, 80, 100)
    for x in xs:
        page.draw_line((x, top), (x, rows[-1]), width=0.8)
    for y in rows if open_top else (top,) + rows:
        page.draw_line((xs[0], y), (xs[-1], y), width=0.8)
    page.insert_text((68, 54), "IMDS", fontsize=10)
    page.insert_text((164, 54), "Synthetic material data system", fontsize=10)
    page.insert_text((68, 74), "ImSn", fontsize=10)
    page.insert_text((164, 74), "Immersion tin", fontsize=10)
    page.insert_text((68, 94), "ISO", fontsize=10)
    page.insert_text((164, 94), "Standards body", fontsize=10)
    page.insert_text((64, 140), "Body text below the table.", fontsize=10)
    pdf.save(str(path))
    pdf.close()


class TestOpenTopRow:
    def test_open_top_row_is_kept(self, tmp_path):
        pdf = tmp_path / "open_top.pdf"
        _table_pdf(pdf, open_top=True)
        tables = figures_lib.page_tables(pdf, 1)
        assert len(tables) == 1
        assert [row[0] for row in tables[0]["rows"]] == ["IMDS", "ImSn", "ISO"]

    def test_closed_table_is_unchanged(self, tmp_path):
        pdf = tmp_path / "closed.pdf"
        _table_pdf(pdf, open_top=False)
        tables = figures_lib.page_tables(pdf, 1)
        assert len(tables) == 1
        assert [row[0] for row in tables[0]["rows"]] == ["IMDS", "ImSn", "ISO"]

    def test_a_single_vertical_rule_gets_no_cap(self, tmp_path):
        pdf_path = tmp_path / "single.pdf"
        pdf = fitz.open()
        page = pdf.new_page(width=W, height=H)
        page.draw_line((300, 30), (300, 200), width=0.8)
        page.insert_text((64, 54), "Left column text.", fontsize=10)
        page.insert_text((310, 54), "Right column text.", fontsize=10)
        pdf.save(str(pdf_path))
        pdf.close()
        assert figures_lib.page_tables(pdf_path, 1) == []


def _partly_open_pdf(path) -> None:
    """A continued table whose top rule is drawn over its outer columns only:
    its middle cells go on from the previous page. A corner square sits on
    the open column rule's top end."""
    pdf = fitz.open()
    page = pdf.new_page(width=W, height=H)
    xs = (64, 140, 220, 330, 450)
    top, rows = 40, (60, 80)
    for x in xs:
        page.draw_line((x, top), (x, rows[-1]), width=0.8)
    page.draw_line((64, top), (140, top), width=0.8)
    page.draw_line((330, top), (450, top), width=0.8)
    page.draw_rect(fitz.Rect(219.6, 39.6, 220.4, 40.4), color=None, fill=(0, 0, 0))
    for y in rows:
        page.draw_line((xs[0], y), (xs[-1], y), width=0.8)
    for x, text in zip(xs, ("Pump", "Tank", "Hose and the long note", "Valve")):
        page.insert_text((x + 4, 54), text, fontsize=10)
        page.insert_text((x + 4, 74), "x", fontsize=10)
    page.insert_text((64, 140), "Body text below the table.", fontsize=10)
    pdf.save(str(path))
    pdf.close()


class TestPartlyOpenTopRow:
    def test_a_row_open_over_its_middle_columns_stays_one_table(self, tmp_path):
        pdf = tmp_path / "partly_open.pdf"
        _partly_open_pdf(pdf)
        tables = figures_lib.page_tables(pdf, 1)
        assert len(tables) == 1
        assert tables[0]["rows"][0] == ["Pump", "Tank", "Hose and the long note", "Valve"]

    def test_two_closed_tables_side_by_side_stay_apart(self, tmp_path):
        pdf_path = tmp_path / "side_by_side.pdf"
        pdf = fitz.open()
        page = pdf.new_page(width=W, height=H)
        for x0, x1 in ((64, 250), (330, 520)):
            mid = (x0 + x1) / 2
            for x in (x0, mid, x1):
                page.draw_line((x, 40), (x, 80), width=0.8)
            for y in (40, 60, 80):
                page.draw_line((x0, y), (x1, y), width=0.8)
            for y in (54, 74):
                page.insert_text((x0 + 4, y), "Seed", fontsize=10)
                page.insert_text((mid + 4, y), "Bulb", fontsize=10)
        pdf.save(str(pdf_path))
        pdf.close()
        assert len(figures_lib.page_tables(pdf_path, 1)) == 2


def _open_side_pdf(path) -> None:
    """A header row whose rules run to the table's right edge, but whose
    right side has no vertical rule: its group label sits in that open part."""
    pdf = fitz.open()
    page = pdf.new_page(width=W, height=H)
    xs = (64, 200, 330, 450)
    for y in (40, 52, 72, 92):
        page.draw_line((xs[0], y), (xs[-1], y), width=0.8)
    for x in (64, 200):
        page.draw_line((x, 40), (x, 52), width=0.8)
    for x in xs:
        page.draw_line((x, 52), (x, 92), width=0.8)
    page.insert_text((68, 49), "Shed", fontsize=8)
    page.insert_text((260, 49), "Garden tools", fontsize=8)
    for y, row in ((66, ("Item", "Spade", "Rake")), (86, ("Count", "2", "3"))):
        for x, text in zip(xs, row):
            page.insert_text((x + 4, y), text, fontsize=8)
    page.insert_text((64, 140), "Body text below the table.", fontsize=10)
    pdf.save(str(path))
    pdf.close()


class TestOpenSideRow:
    def test_a_row_open_at_its_right_side_keeps_its_label(self, tmp_path):
        pdf = tmp_path / "open_side.pdf"
        _open_side_pdf(pdf)
        tables = figures_lib.page_tables(pdf, 1)
        assert len(tables) == 1
        assert "Garden tools" in tables[0]["rows"][0]

    def test_two_rules_around_a_heading_are_no_table(self, tmp_path):
        pdf_path = tmp_path / "rules.pdf"
        pdf = fitz.open()
        page = pdf.new_page(width=W, height=H)
        for y in (40, 60):
            page.draw_line((64, y), (450, y), width=0.8)
        page.insert_text((68, 54), "Planting season", fontsize=12)
        pdf.save(str(pdf_path))
        pdf.close()
        assert figures_lib.page_tables(pdf_path, 1) == []

    def test_chart_gridlines_get_no_side_closer(self, tmp_path):
        """A chart: gridlines that end at one x, two vertical lines across
        them, and point labels right of those. No side rule goes on at the
        gridlines' end, so the grid read as a table does not grow over the
        labels."""
        pdf_path = tmp_path / "chart.pdf"
        pdf = fitz.open()
        page = pdf.new_page(width=W, height=H)
        for y in (100, 140, 180):
            page.draw_line((100, y), (300, y), width=0.5)
        for x in (150, 200):
            page.draw_line((x, 80), (x, 200), width=0.8)
        page.insert_text((250, 124), "P1", fontsize=8)
        page.insert_text((250, 164), "P2", fontsize=8)
        pdf.save(str(pdf_path))
        pdf.close()
        assert [t["bbox"][2] for t in figures_lib.page_tables(pdf_path, 1)] == [200.0]
