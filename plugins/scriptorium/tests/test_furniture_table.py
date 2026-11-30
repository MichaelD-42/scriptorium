"""A running footer drawn as a small ruled table: triage finds its lines
as furniture, but the table's cells carried them into the output."""

import json

import fitz

import paths
from conftest import run_script


def _footer_table_pdf(path):
    d = fitz.open()
    for n in range(1, 4):
        page = d.new_page()  # 595 x 842
        page.insert_text((60, 100), f"Chapter {n} describes the garden in spring and summer.", fontsize=11)
        page.insert_text((60, 120), "Each bed gets compost before planting.", fontsize=11)
        for y in (770, 800):
            page.draw_line((45, y), (550, y))
        for x in (45, 220, 400, 550):
            page.draw_line((x, 770), (x, 800))
        page.insert_text((50, 788), "Version 1.0", fontsize=8)
        page.insert_text((225, 788), "Example garden handbook", fontsize=8)
        page.insert_text((405, 788), f"Page {n} of 3", fontsize=8)
    d.save(path)


def test_a_footer_table_is_furniture(tmp_project):
    _footer_table_pdf(tmp_project / "input" / "garden.pdf")
    for script, args in (
        ("pdf-triage/scripts/triage.py", ()),
        ("extract-text/scripts/extract_text.py", ("--pages", "1,2,3", "--body-size", "11")),
    ):
        result = run_script(script, "--doc", "garden", *args, cwd=tmp_project)
        assert result.returncode == 0, result.stderr
    for n in (1, 2, 3):
        elements = json.loads(paths.shard_path("garden", n, "text").read_text())["elements"]
        assert [e["type"] for e in elements] == ["paragraph"] * len(elements), elements
        assert "Version" not in json.dumps(elements)
