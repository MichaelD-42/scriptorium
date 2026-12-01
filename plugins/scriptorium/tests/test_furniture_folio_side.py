"""A footer that prints the page number on the outer side: left on even
pages ("12 Garden handbook | Edition 2"), right on odd ones ("Garden
handbook | Edition 2 13"). Its two forms are one footer."""

import json

import fitz
import paths
from conftest import run_script


def test_a_footer_with_its_folio_on_alternating_sides_is_furniture(tmp_project):
    d = fitz.open()
    for n in range(1, 11):
        page = d.new_page()
        page.insert_text((72, 100), f"Section {n} of the garden handbook tells how to care for the beds.", fontsize=11)
        footer = f"{n} Garden handbook | Edition 2" if n % 2 == 0 else f"Garden handbook | Edition 2 {n}"
        page.insert_text((72 if n % 2 == 0 else 300, 810), footer, fontsize=9)
    d.save(tmp_project / "input" / "folio.pdf")
    result = run_script("pdf-triage/scripts/triage.py", "--doc", "folio", cwd=tmp_project)
    assert result.returncode == 0, result.stderr
    triage = json.loads(paths.triage_json("folio").read_text())
    masked = {p["masked"] for p in triage["furniture"]["line_patterns"]}
    assert {"#Gardenhandbook|Edition#", "Gardenhandbook|Edition#"} <= masked
