"""A numbered rule set with a hanging indent ("§3.4 Text" at the margin,
its wrapped lines further right) that runs over a page break continues on
the next page at the wrapped lines' x, and is joined there."""

import elements as elements_lib
from conftest import load_script

extract_text = load_script("extract-text/scripts/extract_text.py", "extract_text_hanging")


def test_a_hanging_paragraph_records_where_its_wrapped_lines_start():
    rule = {"type": "paragraph", "text": "§3.2 Die Wege werden im Sommer frei von Unkraut gehalten, damit", "bbox": [56, 730, 510, 756]}
    words = [
        (56, 730, 80, 742, "§3.2", 0, 0, 0), (85, 730, 120, 742, "Die", 0, 0, 1), (125, 730, 510, 742, "Wege", 0, 0, 2),
        (85, 744, 140, 756, "gehalten,", 0, 1, 0), (145, 744, 200, 756, "damit", 0, 1, 1),
    ]
    assert extract_text.paragraph_wrap_x(rule, words) == 85
    plain = {"type": "paragraph", "text": "Die Beete werden im Frühjahr umgegraben.", "bbox": [56, 100, 510, 126]}
    plain_words = [(56, 100, 90, 112, "Die", 0, 0, 0), (56, 114, 90, 126, "Beete", 0, 1, 0)]
    assert extract_text.paragraph_wrap_x(plain, plain_words) is None


def test_the_continuation_at_the_wrap_x_joins_across_the_page_break():
    rule = {"type": "paragraph", "text": "§3.2 Die Wege werden frei von Unkraut ge-", "bbox": [56, 730, 510, 756], "text_x": 85.0}
    rest = {"type": "paragraph", "text": "halten, damit man trocken zu den Beeten kommt.", "bbox": [85, 87, 510, 112]}
    nxt = {"type": "paragraph", "text": "§3.3 Im Herbst wird das Laub gerecht.", "bbox": [56, 130, 510, 142]}
    pages = {1: {"page_number": 1, "elements": [rule]}, 2: {"page_number": 2, "elements": [rest, nxt]}}
    elements_lib.apply_page_break_joins(pages)
    assert rule["text"] == "§3.2 Die Wege werden frei von Unkraut ge-halten, damit man trocken zu den Beeten kommt."
    assert pages[2]["elements"] == [nxt]


def test_a_hanging_paragraph_still_goes_on_at_its_own_left_edge():
    rule = {"type": "paragraph", "text": "2.3.2 Beete im Schatten mit Farn und", "bbox": [72, 711, 550, 747], "text_x": 107.0}
    rest = {"type": "paragraph", "text": "Moos am Rand", "bbox": [72, 81, 490, 119]}
    pages = {1: {"page_number": 1, "elements": [rule]}, 2: {"page_number": 2, "elements": [rest]}}
    elements_lib.apply_page_break_joins(pages)
    assert rule["text"] == "2.3.2 Beete im Schatten mit Farn und Moos am Rand"
