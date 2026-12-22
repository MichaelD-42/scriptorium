"""Coloured backgrounds behind words of body text (requirement tools print
attribute values on light fills, with a thin rule above the line) are no
figure: `lib/figures.py`'s `is_text_highlight` sends such a cluster down
the text-box path, and pre-analysis lists the `text_highlight` quirk."""

import json

import figures as figures_lib
import fitz  # PyMuPDF
import paths
from conftest import run_script

CYAN = (0.96, 1.0, 1.0)


def _highlighted_line(page, y: float, fill=CYAN) -> None:
    """A text line on a light highlight with a thin grey rule just above,
    as a requirement tool prints an attribute line."""
    page.draw_rect(fitz.Rect(232, y - 0.8, 539, y - 0.2), color=None, fill=(0.5, 0.5, 0.5), width=0)
    page.draw_rect(fitz.Rect(72, y, 312, y + 11.5), color=None, fill=fill, width=0)
    page.insert_text((74, y + 9), "Requirement 4711 shall provide the signal value", fontsize=10)


def _regions(path):
    return figures_lib.detect_figure_regions_with_exclusions(fitz.open(path)[0], 1, path)[0]


def _pdf(tmp_project, draw, name="hl"):
    pdf = fitz.open()
    page = pdf.new_page(width=595, height=842)
    draw(page)
    path = tmp_project / "input" / f"{name}.pdf"
    pdf.save(path)
    return path


def test_highlighted_text_lines_are_no_figure(tmp_project):
    path = _pdf(tmp_project, lambda p: [_highlighted_line(p, y) for y in (120, 300, 480)])
    assert _regions(path) == []


def test_a_diagram_with_a_connector_is_still_a_figure(tmp_project):
    """Control: a highlight joined to a drawn connector is part of a figure."""
    def draw(p):
        _highlighted_line(p, 120)
        p.draw_line((330, 126), (500, 300), width=1)
    assert len(_regions(_pdf(tmp_project, draw))) == 1


def test_pre_analysis_lists_the_text_highlight_quirk(tmp_project):
    _pdf(tmp_project, lambda p: _highlighted_line(p, 120))
    result = run_script("pdf-triage/scripts/triage.py", "--doc", "hl", cwd=tmp_project)
    assert result.returncode == 0, result.stderr
    assert "text_highlight" in json.loads(result.stdout)["quirks"]
    analysis = json.loads(paths.triage_json("hl").read_text())["pre_analysis"]
    assert next(q for q in analysis["quirks"] if q["name"] == "text_highlight")["pages"] == [1]
