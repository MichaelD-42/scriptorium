"""A printed TOC can open with letter-labelled parts ("A: ...", "C. ..."),
and its page can carry a date line ("12.03.2026") that is no section number."""

import toc

LINES = [
    "Garden handbook",
    "12.03.2026",
    "Edition 04/2025",
    "A: Club history and members 4",
    "B: Seed catalogue .................... 5",
    "C. Rules of the garden .................... 6",
    "1. Planting .................... 7",
]
YS = [780.0, 791.0, 802.0, 58.0, 76.0, 93.0, 111.0]


def test_letter_labels_are_entries_and_a_date_is_no_number():
    entries, unparsed = toc.parse_toc_page_lines(LINES, YS, page_count=20)
    assert entries == [
        {"number": "A:", "title": "Club history and members", "page": 4, "level": 1},
        {"number": "B:", "title": "Seed catalogue", "page": 5, "level": 1},
        {"number": "C.", "title": "Rules of the garden", "page": 6, "level": 1},
        {"number": "1.", "title": "Planting", "page": 7, "level": 1},
    ]
    assert unparsed == []


def test_a_letter_entry_matches_its_printed_heading():
    entry = toc.parse_toc_page_lines(LINES, YS, page_count=20)[0][2]
    assert toc.normalize_toc_text(toc.toc_entry_heading_text(entry)) == toc.normalize_toc_text("C. Rules of the garden")


def test_a_page_footer_on_the_toc_page_does_not_hide_the_first_entry(tmp_project):
    """The footer "2 of 6" comes first in the TOC page's text and reads as
    entry "2", page 6; the next entry's page 3 then looks out of order."""
    import json

    import fitz  # PyMuPDF
    import paths
    from conftest import run_script

    pdf = fitz.open()
    for n in range(1, 7):
        pdf.new_page().insert_text((280, 820), f"{n} of 6", fontsize=9)
    toc_page = pdf[1]
    toc_page.insert_text((60, 80), "A: Club history 3", fontsize=10)
    for k in range(16):
        toc_page.insert_text((60, 100 + 16 * k), f"{k + 1} Topic {k + 1} " + "." * 50 + " 4", fontsize=10)
    for n in range(2, 6):
        pdf[n].insert_text((60, 100), "Body text of the garden handbook.", fontsize=10)
    pdf.save(tmp_project / "input" / "club.pdf")

    result = run_script("pdf-triage/scripts/triage.py", "--doc", "club", cwd=tmp_project)
    assert result.returncode == 0, result.stderr
    toc = json.loads(paths.toc_json("club").read_text(encoding="utf-8"))
    assert toc["entries"][0] == {"number": "A:", "title": "Club history", "page": 3, "level": 1}
    assert [e["number"] for e in toc["entries"]].count("2") == 1  # "2 Topic 2", not the footer
    assert toc["unparsed"] == []


def test_a_heading_hyphenated_at_its_wrap_matches_its_toc_entry():
    # The body heading wraps "Rain-" / "water"; the TOC prints "Rainwater".
    printed = "5.2.1 Rain-water tanks in the garden"
    assert toc.normalize_toc_text(printed) == toc.normalize_toc_text("5.2.1 Rainwater tanks in the garden")
    assert toc.normalize_toc_text("Tool-shed") == toc.normalize_toc_text("Tool-shed")


def test_quotes_and_arrow_glyphs_do_not_break_a_toc_match():
    # The TOC prints straight quotes, the body German ones; a symbol font's
    # arrow is a private-use code in one and "→" in the other.
    assert toc.normalize_toc_text('3.1 Zone "Hedge"') == toc.normalize_toc_text("3.1 Zone „Hedge“")
    assert toc.normalize_toc_text("3.2 Gate 'north'") == toc.normalize_toc_text("3.2 Gate ‚north‘")
    assert toc.normalize_toc_text("4.1 Shed  path") == toc.normalize_toc_text("4.1 Shed → path")
