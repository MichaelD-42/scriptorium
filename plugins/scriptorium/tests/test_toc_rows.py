"""A printed TOC whose number, title and page number are separate lines
on one row (no dot leader), or whose leader is spaced (". . . .") with the
page number set apart, is still found as a TOC page."""

import fitz
import toc

TITLES = ["Beds", "Paths", "Hedges", "Roses", "Herbs", "Beans", "Peas", "Kale", "Leeks", "Onions", "Chard", "Basil", "Mint", "Sage", "Thyme", "Dill"]


def _body(page):
    for n in range(8):
        page.insert_text((72, 100 + 20 * n), f"The garden club meets on day {n + 1} to care for the beds and the paths.", fontsize=11)


def test_rows_of_number_title_and_page_without_a_leader():
    d = fitz.open()
    _body(d.new_page())
    page = d.new_page()
    for n, title in enumerate(TITLES):
        y = 100 + 20 * n
        page.insert_text((72, y), f"{n // 4 + 1}.{n % 4 + 1}", fontsize=11)
        page.insert_text((110, y), title, fontsize=11)
        page.insert_text((520, y), str(5 + n), fontsize=11)
    for _ in range(3):
        _body(d.new_page())
    assert toc.find_printed_toc_pages(d) == [2]


def test_rows_with_a_spaced_leader_and_the_page_number_apart():
    d = fitz.open()
    page = d.new_page()
    for n, title in enumerate(TITLES):
        y = 100 + 20 * n
        page.insert_text((72, y), f"{title} of the garden " + ". " * 20, fontsize=11)
        page.insert_text((520, y), str(5 + n), fontsize=11)
    _body(d.new_page())
    assert toc.find_printed_toc_pages(d) == [1]


def test_a_page_of_body_text_is_no_toc():
    d = fitz.open()
    for _ in range(3):
        _body(d.new_page())
    assert toc.find_printed_toc_pages(d) == []


def test_a_toc_that_starts_on_the_last_searched_page_runs_on():
    d = fitz.open()
    for _ in range(toc.TOC_SEARCH_MAX_PAGES - 1):
        _body(d.new_page())
    for _ in range(2):
        page = d.new_page()
        for n, title in enumerate(TITLES):
            page.insert_text((72, 100 + 20 * n), f"{title} of the garden ........ {5 + n}", fontsize=11)
    _body(d.new_page())
    assert toc.find_printed_toc_pages(d) == [toc.TOC_SEARCH_MAX_PAGES, toc.TOC_SEARCH_MAX_PAGES + 1]


def test_rows_of_number_title_and_page_are_parsed_into_entries():
    d = fitz.open()
    _body(d.new_page())
    page = d.new_page()
    for n, title in enumerate(TITLES):
        y = 100 + 20 * n
        page.insert_text((72, y), f"{n // 4 + 1}.{n % 4 + 1}", fontsize=11)
        page.insert_text((110, y), title, fontsize=11)
        page.insert_text((520, y), str(5 + n), fontsize=11)
    for _ in range(20):
        _body(d.new_page())
    entries, unparsed = toc.parse_printed_toc_with_unparsed(d, [2])
    assert [(e["number"], e["title"], e["page"]) for e in entries][:3] == [("1.1", "Beds", 5), ("1.2", "Paths", 6), ("1.3", "Hedges", 7)]
    assert len(entries) == len(TITLES) and unparsed == []


def test_deep_heading_a_hair_under_body_size_is_a_heading():
    """A heading font that renders at 9.97 pt over a 10 pt body is body size."""
    from conftest import load_script

    extract_text = load_script("extract-text/scripts/extract_text.py", "extract_text_deep_size")
    lookup = {"1 Alpha": 1, "1.1 Alpha one": 2}
    assert extract_text.toc_deep_heading_level("1.1.1 Alpha deep", 9.97, 10.0, lookup) == 3
    assert extract_text.toc_deep_heading_level("1.1.1 Alpha deep", 9.5, 10.0, lookup) is None
