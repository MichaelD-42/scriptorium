"""A document of portrait and landscape pages prints its footer at another
place, and in other words, on each page size. Neither footer reaches 60% of
all pages, but each is on every page of its own size."""

import json

import fitz  # PyMuPDF
import paths
from conftest import run_script


def _mixed_doc(path) -> None:
    pdf = fitz.open()
    total = 12
    for n in range(1, total + 1):
        portrait = n <= 4
        page = pdf.new_page(width=595, height=842) if portrait else pdf.new_page(width=842, height=595)
        footer = f"Page: {n} of {total}" if portrait else f"Pages {n} of {total}"
        page.insert_text((260, page.rect.height - 40), footer, fontsize=9)
        page.insert_text((60, 120), f"Garden plan, bed {n}: beans, peas and lettuce.", fontsize=11)
    pdf.save(str(path))


def test_a_footer_on_every_page_of_one_size_is_furniture(tmp_project):
    _mixed_doc(tmp_project / "input" / "beds.pdf")
    result = run_script("pdf-triage/scripts/triage.py", "--doc", "beds", cwd=tmp_project)
    assert result.returncode == 0, result.stderr
    patterns = json.loads(paths.triage_json("beds").read_text())["furniture"]["line_patterns"]
    masked = {p["masked"] for p in patterns}
    assert {"Page:#of#", "Pages#of#"} <= masked
    assert not any("Garden" in m for m in masked)
