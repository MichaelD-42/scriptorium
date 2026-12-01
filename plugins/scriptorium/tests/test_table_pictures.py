"""A bitmap picturing a table that the page's body already holds as a
table (a vision body transcribes it) is dropped at merge."""

import elements as elements_lib

TABLE = {
    "type": "table",
    "rows": [["Bed", "Water (l)"], ["Roses", "4"], ["Herbs", "1"], ["Beans", "3"]],
}


def _bitmap(figure_text, kind="bitmap"):
    return {
        "type": "image",
        "kind": kind,
        "asset": "assets/p1.png",
        "figure_text": figure_text,
    }


def test_a_picture_of_the_table_is_dropped():
    picture = _bitmap("Bed\nWater (l)\nRoses\n4\nHerbs\n1\nBeans\n3")
    assert elements_lib.drop_table_pictures([TABLE, picture]) == ([TABLE], 1)


def test_a_chart_whose_labels_are_in_the_table_stays():
    chart = _bitmap("Roses\nHerbs\n0\n2\n4")
    assert elements_lib.drop_table_pictures([TABLE, chart]) == ([TABLE, chart], 0)


def test_a_vector_figure_stays():
    figure = _bitmap("Bed\nWater (l)\nRoses\n4\nHerbs\n1\nBeans\n3", kind="vector")
    assert elements_lib.drop_table_pictures([TABLE, figure]) == ([TABLE, figure], 0)


def test_a_picture_holding_a_row_the_table_lost_stays():
    """The body read the table without its header row; the picture still
    holds it, so it is no copy of the table, though most words match."""
    plants = ["Roses", "Herbs", "Beans", "Peas", "Kale", "Leeks", "Onions", "Chard", "Basil", "Mint"]
    rows = [[plant, str(n)] for n, plant in enumerate(plants, 1)]
    body_table = {"type": "table", "rows": rows}
    picture = _bitmap("\n".join(["Bed", "Water"] + [cell for row in rows for cell in row]))
    assert elements_lib.drop_table_pictures([body_table, picture]) == ([body_table, picture], 0)
