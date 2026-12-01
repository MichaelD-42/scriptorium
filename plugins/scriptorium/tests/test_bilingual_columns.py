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
