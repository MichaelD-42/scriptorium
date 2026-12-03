"""How likely a PDF page is to fail its first grade, from cheap signals
triage can read. plan.py extracts and grades the riskiest pages first
(wave 1), so a defect they share is found, and can be patched, before the
rest of the document is graded.

Weights and thresholds are starting values, to tune on run data.
"""

WEIGHTS = {
    "bold_body_runs": 3,
    "table": 2,
    "ocr": 2,
    "quirk": 2,
    "bitmap": 1,
    "dense_drawings": 1,
}
BOLD_RUN_MIN_LINES = 3  # bold label then plain text on one line, at body size
BOLD_SIZE_TOLERANCE = 0.5  # pt
DENSE_DRAWINGS = 200  # vector paths on one page
# shortcut: a ruled grid stands in for a table; upgrade to find_tables() if
# unruled tables turn out to fail as often.
TABLE_MIN_RULES = (4, 3)  # (horizontal, vertical); a page frame has 2 and 2
_BOLD_FLAG_BIT = 16


def _bold(span: dict) -> bool:
    return bool(span["flags"] & _BOLD_FLAG_BIT) or "bold" in span["font"].lower()


def _bold_label_lines(page, body_size: float) -> int:
    count = 0
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if s["text"].strip()]
            if (
                len(spans) >= 2
                and _bold(spans[0])
                and abs(spans[0]["size"] - body_size) <= BOLD_SIZE_TOLERANCE
                and not _bold(spans[1])
            ):
                count += 1
    return count


def _rules(drawings: list) -> tuple[int, int]:
    h = v = 0
    for d in drawings:
        for item in d["items"]:
            if item[0] == "l":
                p, q = item[1], item[2]
                h += abs(p.y - q.y) < 1 and abs(p.x - q.x) > 20
                v += abs(p.x - q.x) < 1 and abs(p.y - q.y) > 10
            elif item[0] == "re":
                r = item[1]
                h += r.height < 2 and r.width > 20
                v += r.width < 2 and r.height > 10
    return h, v


def page_signals(
    page, body_size: float, *, tier: str, bitmap: bool, quirks: list[str]
) -> list[str]:
    """The risk signals present on one fitz page, in a fixed order."""
    drawings = page.get_drawings()
    h, v = _rules(drawings)
    found = {
        "bold_body_runs": _bold_label_lines(page, body_size) >= BOLD_RUN_MIN_LINES,
        "table": h >= TABLE_MIN_RULES[0] and v >= TABLE_MIN_RULES[1],
        "dense_drawings": len(drawings) > DENSE_DRAWINGS,
        "ocr": tier == "ocr",
        "bitmap": bitmap,
    }
    return [name for name, hit in found.items() if hit] + [f"quirk:{q}" for q in quirks]


def score(signals: list[str]) -> float:
    return sum(WEIGHTS["quirk" if s.startswith("quirk:") else s] for s in signals)
