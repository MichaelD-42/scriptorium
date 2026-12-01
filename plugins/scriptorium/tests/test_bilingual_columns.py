"""A German column beside its English translation: each column is read
whole, German first, and neither language is joined into the other."""

import json

import elements as elements_lib
import fitz
import paths
from conftest import load_script, run_script

extract_text = load_script("extract-text/scripts/extract_text.py", "extract_text_bilingual")


def _extract(tmp_project, page_setup, body_size="12") -> list[dict]:
    d = fitz.open()
    page = d.new_page(width=850, height=480)
    page_setup(page)
    d.save(tmp_project / "input" / "garden.pdf")
    result = run_script(
        "extract-text/scripts/extract_text.py",
        "--doc",
        "garden",
        "--pages",
        "1",
        "--body-size",
        body_size,
        cwd=tmp_project,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(paths.shard_path("garden", 1, "text").read_text())["elements"]


def test_a_german_list_beside_its_english_one_reads_column_by_column(tmp_project):
    """The German list has one item more, and its first item wraps."""

    def setup(page):
        page.insert_text((43, 60), "Version 2 (spring)", fontsize=14)
        for x, y, text in (
            (60, 100, "- Neues Kapitel über die Pflege der Rosen und der"),
            (72, 114, "Kräuter im Garten."),
            (60, 140, "- Ein Abschnitt über das Gießen der Beete."),
            (60, 166, "- Ein Abschnitt über die Ernte im Herbst."),
            (380, 100, "- New chapter on the care of roses and herbs."),
            (380, 126, "- A section on watering the beds."),
        ):
            page.insert_text((x, y), text, fontsize=12)
        page.insert_text((43, 220), "Version 3 (summer)", fontsize=14)

    texts = [e["text"] for e in _extract(tmp_project, setup)]
    assert texts == [
        "Version 2 (spring)",
        "Neues Kapitel über die Pflege der Rosen und der Kräuter im Garten.",
        "Ein Abschnitt über das Gießen der Beete.",
        "Ein Abschnitt über die Ernte im Herbst.",
        "New chapter on the care of roses and herbs.",
        "A section on watering the beds.",
        "Version 3 (summer)",
    ]


GERMAN = [
    "Die Beete werden im Frühjahr umgegraben und mit Kompost",
    "versorgt, damit die Pflanzen in der warmen Zeit genug",
    "Nährstoffe für das Wachstum der Blätter und der Wurzeln",
]
ENGLISH = [
    "The beds are dug in spring and given compost, so that",
    "the plants have enough nutrients for the growth of the",
    "leaves and the roots during the warm season.",
]


def test_a_translation_beside_its_source_is_no_next_column(tmp_project):
    """The German column ends mid-sentence at its right edge; the English
    one beside it is no continuation of it."""

    def setup(page):
        for x, lines in ((43, GERMAN), (436, ENGLISH)):
            for n, text in enumerate(lines):
                page.insert_text((x, 100 + 14 * n), text, fontsize=12)

    texts = [e["text"] for e in _extract(tmp_project, setup)]
    assert texts == [" ".join(GERMAN), " ".join(ENGLISH)]


def _box(x0, y0, x1, y1, kind="paragraph"):
    return {"type": kind, "bbox": [x0, y0, x1, y1]}


def test_a_label_column_far_left_of_its_values_keeps_row_order():
    rows = [
        item
        for y in (100, 120, 140)
        for item in (_box(43, y, 90, y + 12), _box(450, y, 800, y + 12))
    ]
    assert elements_lib.order_column_bands(rows) == rows


def test_a_heading_alone_on_its_row_ends_the_band():
    de1, en1 = _box(43, 100, 416, 130), _box(436, 100, 808, 120)
    heading = _box(43, 150, 360, 165, "heading")
    de2, en2 = _box(43, 180, 416, 200), _box(436, 180, 808, 210)
    assert elements_lib.order_column_bands([de1, en1, heading, en2, de2]) == [
        de1,
        en1,
        heading,
        de2,
        en2,
    ]


def _line(text, bbox):
    return {"text": text, "masked": text, "bbox": bbox, "max_size": 12.0, "bold": False}


def test_a_block_right_below_an_unfinished_item_wraps_it():
    """PyMuPDF put the item's wrapped lines in a block of their own."""
    item = [
        _line("- Eine Überarbeitung des Kapitels über", [60, 100, 414, 112]),
        _line("die Beete im", [70, 114, 200, 126]),
    ]
    wrap = [_line("Garten und im Gewächshaus.", [71, 128, 300, 140])]
    blocks = [
        ({"bbox": [60, 100, 414, 126], "lines": item}, item),
        ({"bbox": [71, 128, 300, 140], "lines": wrap}, wrap),
    ]
    elements = extract_text.merge_list_and_paragraph_blocks(
        blocks,
        body_size=12.0,
        toc_lookup={},
        heading_size_ranks={},
        list_level_lookup=[60.0],
    )
    assert [(e["type"], e["text"]) for e in elements] == [
        (
            "list_item",
            "Eine Überarbeitung des Kapitels über die Beete im Garten und im Gewächshaus.",
        ),
    ]


def test_a_second_line_on_the_items_own_row_stays_in_the_item():
    """PyMuPDF split the item's first row into two lines."""
    lines = [
        _line("- New chapter on the care of", [454, 215, 725, 227]),
        _line("roses", [737, 215, 810, 227]),
        _line("and herbs in the garden.", [466, 229, 700, 241]),
    ]
    items = extract_text.parse_block_list_items(lines, [454.0], right_edge=810.0)
    assert [(e["type"], e["text"]) for e in items] == [("list_item", "New chapter on the care of roses and herbs in the garden.")]


def test_a_label_flush_right_below_an_item_is_no_wrapped_line():
    """An ID label printed flush right above the next item."""
    item = [_line("- Rosen im Beet am", [99, 86, 317, 99])]
    label = [_line("[ID: GARDEN_0031]", [417, 102, 522, 114])]
    blocks = [({"bbox": item[0]["bbox"], "lines": item}, item), ({"bbox": label[0]["bbox"], "lines": label}, label)]
    elements = extract_text.merge_list_and_paragraph_blocks(
        blocks, body_size=10.0, toc_lookup={}, heading_size_ranks={}, list_level_lookup=[99.0],
    )
    assert [(e["type"], e["text"]) for e in elements] == [("list_item", "Rosen im Beet am"), ("paragraph", "[ID: GARDEN_0031]")]


def test_a_translation_set_a_little_higher_still_pairs_with_its_source():
    """The English label ends just above its German twin's top."""
    de1, en1 = _box(43, 100, 416, 130), _box(436, 100, 808, 128)
    de2, en2 = _box(43, 150, 200, 162), _box(436, 137, 600, 149)
    de3, en3 = _box(43, 170, 416, 200), _box(436, 170, 808, 198)
    assert elements_lib.order_column_bands([de1, en1, en2, de2, de3, en3]) == [de1, de2, de3, en1, en2, en3]


def test_a_short_translation_column_still_makes_a_band():
    """The English column holds only short lines, so the items end far
    left of the page's right edge; the German text still is its own column."""
    de_h, en_h = _box(43, 100, 187, 114, "heading"), _box(437, 100, 515, 114, "heading")
    de_p, en_p = _box(41, 130, 416, 200), _box(437, 130, 646, 142)
    de_h2, en_h2 = _box(43, 215, 187, 229, "heading"), _box(437, 215, 515, 229, "heading")
    de_p2, en_p2 = _box(42, 245, 416, 330), _box(437, 246, 646, 258)
    items = [de_h, en_h, de_p, en_p, en_h2, de_h2, de_p2, en_p2]
    assert elements_lib.order_column_bands(items) == [de_h, de_p, de_h2, de_p2, en_h, en_p, en_h2, en_p2]


def test_a_band_cut_before_its_other_side_is_no_band():
    """A line across both columns falls between an item and its partner
    set a little lower: the item stands alone, in y order."""
    en, across, de = _box(437, 100, 800, 112), _box(43, 105, 800, 117), _box(43, 110, 400, 122)
    side_l, side_r = _box(43, 200, 400, 230), _box(437, 200, 800, 230)
    items = [en, across, de, side_l, side_r]
    for kind, *parts in elements_lib.column_bands(items):
        assert kind == "item" or all(parts), parts
    assert elements_lib.order_column_bands(items) == items


def test_the_pieces_of_a_formula_are_no_columns():
    """A displayed formula: its name, the fraction and the equation number
    are narrow pieces side by side, read in y order."""
    body = _box(56, 600, 540, 640)
    num, name, frac, eq = _box(247, 678, 320, 690), _box(184, 687, 240, 699), _box(322, 679, 420, 691), _box(488, 687, 512, 699)
    items = [body, num, frac, name, eq]
    assert elements_lib.order_column_bands(items) == items


def test_a_left_line_running_a_little_past_the_gutter_stays_in_its_column():
    de_h, en_h = _box(43, 100, 187, 114, "heading"), _box(437, 100, 515, 114, "heading")
    de_p, en_p = _box(42, 130, 442, 185), _box(437, 130, 808, 171)
    de_h2, en_h2 = _box(43, 200, 187, 214, "heading"), _box(437, 200, 518, 214, "heading")
    de_p2, en_p2 = _box(43, 230, 414, 271), _box(436, 230, 810, 271)
    items = [de_h, en_h, de_p, en_p, de_h2, en_h2, de_p2, en_p2]
    assert elements_lib.order_column_bands(items) == [de_h, de_p, de_h2, de_p2, en_h, en_p, en_h2, en_p2]


def test_a_blank_margin_icon_does_not_split_an_item_from_its_wrap():
    """A page with a band; a margin icon that decodes to nothing sits
    beside a list item's wrapped line, between the two blocks' tops."""
    item = [_line("- Die Beete werden im Herbst mit Laub ab-", [82, 218, 416, 230])]
    icon = [_line("\x1b", [4, 223, 18, 255])]
    wrap = [_line("gedeckt.", [98, 233, 287, 245])]
    de = [_line("Die Beete werden im Frühjahr umgegraben.", [43, 300, 416, 312])]
    en = [_line("The beds are dug in spring.", [437, 300, 646, 312])]
    blocks = [({"bbox": lines[0]["bbox"], "lines": lines}, lines) for lines in (item, wrap, icon, de, en)]
    ordered = extract_text.order_column_blocks(blocks)
    texts = [lines[0]["text"] for _block, lines in ordered]
    assert texts.index("gedeckt.") == texts.index("- Die Beete werden im Herbst mit Laub ab-") + 1


def test_each_column_goes_on_in_its_own_column_on_the_next_page():
    de = {"type": "paragraph", "text": "Die Beete werden im Frühjahr mit", "bbox": [43, 700, 416, 740]}
    en = {"type": "paragraph", "text": "The beds are given compost in", "bbox": [437, 700, 808, 740]}
    de_rest = {"type": "paragraph", "text": "Kompost versorgt.", "bbox": [43, 60, 416, 72]}
    en_rest = {"type": "paragraph", "text": "spring.", "bbox": [437, 60, 808, 72]}
    pages = {
        1: {"page_number": 1, "elements": [de, en]},
        2: {"page_number": 2, "elements": [de_rest, en_rest]},
    }
    elements_lib.apply_page_break_joins(pages)
    assert (de["text"], en["text"]) == ("Die Beete werden im Frühjahr mit Kompost versorgt.", "The beds are given compost in spring.")
    assert pages[2]["elements"] == []
