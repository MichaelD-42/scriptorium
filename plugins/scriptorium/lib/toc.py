"""Table-of-contents detection and parsing (Task A3).

Two strategies, tried in order, against a `fitz.Document`:

  1. **PDF outline** (`document.get_toc()`) -- if the document carries a
     real outline/bookmark tree, use it directly. PyMuPDF's own
     `(level, title, page)` tuples map straight onto this module's entry
     shape; a leading `"<number> "` in `title` is split off into `number`
     when present, otherwise `number` is `None` (not omitted -- keeping the
     key present gives every entry the same shape regardless of which
     strategy produced it).
  2. **Printed TOC page detection** (fallback, when there is no outline):
     scan the first TOC_SEARCH_MAX_PAGES pages of the document for a
     contiguous run of pages with at least MIN_QUALIFYING_LINES lines that
     look like dot-leader TOC entries ("Title .......... 4"), then parse
     entries off of just those pages. Handles both "number and title on one
     line" and "number alone on one line, title+leader+page on the next"
     (PyMuPDF's line-grouping sometimes puts a printed TOC's number on its
     own line when it's right-aligned or otherwise laid out apart from the
     title). Both the line-count threshold and the front-of-document bound
     exist to keep a false positive here from being silent, gate-passing
     data loss -- see MIN_QUALIFYING_LINES's and TOC_SEARCH_MAX_PAGES's
     comments below.

`detect_toc(document)` is the main entry point: returns
`(entries, toc_pages)`, where `toc_pages` is the list of 1-indexed page
numbers identified as printed TOC pages. The printed-page scan runs on both
paths (fix wave M6): with an outline, the entries come from the outline,
but a printed TOC page is still found, so triage marks it `role: "toc"` and
the extractors skip it. `detect_toc_with_unparsed(document)` returns the same plus
`unparsed`: every dot-leader line on a TOC page that gave no entry (fix
wave I2), so a lost entry is visible instead of silent. `get_toc(document)`
is a thin convenience wrapper for callers that only want the entries list.

Fix wave I2 also accepts a short last TOC page (see
CONTINUATION_MIN_QUALIFYING_LINES) and joins a title that wraps onto
further lines (see WRAP_MAX_LINES). Follow-up R9 accepts a title whose
leader and page number wrap onto a line that holds only the page number
(see SAME_Y_TOLERANCE), and puts every numbered line that gives no entry in
`unparsed`.

`normalize_toc_text(text)` and `toc_entry_heading_text(entry)` (Task A4) are
the shared normalization this module's "does this printed text match this
TOC entry" comparisons use — currently just `extract_text.py`'s TOC-driven
heading classification, but kept here rather than duplicated in that script
so any future caller with the same need reuses it instead of inventing its
own.
"""

import re
import unicodedata

import glyphs

# A page qualifies as a printed TOC page once it has at least this many
# lines matching DOT_LEADER_RE. This is the brief's original spec'd value.
#
# An earlier revision of this module calibrated this down to 3 to fit
# furniture_sample.pdf's then-5-line-per-page TOC. That was unsafe for
# production: a `role: "toc"` page's extraction is silently skipped
# (`skipped: "toc"`, zero elements) and `no_empty_pages` exempts it -- so a
# false positive here is silent, gate-passing data loss. A threshold of 3 is
# easily tripped by an ordinary dot-leader-aligned pricing/spec table (real
# RFQ documents contain exactly that shape), which would then vanish from
# the extracted output without any error. Fixed by extending the fixture's
# TOC pages to a more realistic >=15 dot-leader lines each (see
# examples/generate_furniture_fixture.py and task-A3-report.md's fix note)
# and raising this constant back to match, rather than lowering the
# production threshold to fit a small fixture.
MIN_QUALIFYING_LINES = 15

# "........ 4" -- two or more dots (follow-up R15: a short leader of 2 dots
# is still a leader), optional whitespace, a trailing page number, optional
# trailing whitespace, end of line.
DOT_LEADER_RE = re.compile(r"\.{2,}\s*\d+\s*$")

# "<title> .......... <page>" -- same shape as DOT_LEADER_RE but capturing
# the title and page number separately.
TITLE_LEADER_PAGE_RE = re.compile(r"^(.*?)\s*\.{2,}\s*(\d+)\s*$")

# Follow-up R15: "<title> 58" -- a title with no leader that ends in
# whitespace and an integer (the page). Used only when no leader closes the
# entry, and only for a page within the document and not before the
# previous entry's page.
TRAILING_PAGE_RE = re.compile(r"^(.*\S)\s+(\d+)$")

# A bare section number on its own line, e.g. "2.1.1" or "2.1.1.".
NUMBER_ONLY_RE = re.compile(r"^(\d+(?:\.\d+)*\.?)$")

# A leading section number followed by the rest of the text, e.g.
# "1.2 Document Overview" -> ("1.2", "Document Overview"). A trailing dot
# ("4.1.1. Title") stays in the number, so `toc_entry_heading_text` gives
# the printed heading's text back.
NUMBER_PREFIX_RE = re.compile(r"^(\d+(?:\.\d+)*\.?)\s+(.+)$")

# A TOC is always near the front of a document -- find_printed_toc_pages
# only scans this many pages from the start. Without a bound, a page deep in
# a long document whose lines coincidentally match DOT_LEADER_RE often
# enough (e.g. a dense pricing/spec table) could be accepted as a TOC page
# purely on pattern-matching the line count, regardless of MIN_QUALIFYING_LINES
# -- a real risk given `role: "toc"` pages are silently skipped by the
# extractors (see MIN_QUALIFYING_LINES's comment above). A fixed page count,
# rather than a fraction of the document's length, is used deliberately so
# the scan doesn't become more permissive just because the rest of the
# document happens to be long. 20 pages comfortably covers realistic front
# matter (a cover page, a short revision history, a multi-page TOC itself)
# for the RFQ-sized specification documents this toolkit targets.
TOC_SEARCH_MAX_PAGES = 20

# Fix wave I2: the last page of a printed TOC often holds only a few
# entries. A page with fewer than MIN_QUALIFYING_LINES leader lines is
# still a TOC page when it directly follows a detected TOC page, has at
# least CONTINUATION_MIN_QUALIFYING_LINES leader lines, and its leader lines
# plus number-only lines are at least CONTINUATION_MIN_LINE_FRACTION of its
# non-empty lines. The first TOC page still needs MIN_QUALIFYING_LINES, so
# the A3 guard against a dot-leader pricing table starting a TOC is kept.
CONTINUATION_MIN_QUALIFYING_LINES = 3
CONTINUATION_MIN_LINE_FRACTION = 0.30

# A TOC page whose entries lost their page numbers (Word prints a broken
# field as "Error! Bookmark not defined.") has too few DOT_LEADER_RE lines.
# Within TOC_SEARCH_MAX_PAGES it is still a TOC page when it has a line that
# is only a TOC title and a dot leader (LEADER_RE). A short last TOC page is
# a continuation page when it has a leader line and every other line is a
# number or also on the TOC page before it, digits aside (the running
# header and footer), with at least one such shared line.
TOC_TITLE_RE = re.compile(
    r"^(table of contents|contents|inhaltsverzeichnis|inhalt|sommaire|table des mati[eè]res"
    r"|[íi]ndice|inhoud|inhoudsopgave)$",
    re.IGNORECASE,
)
LEADER_RE = re.compile(r"\.{5,}")
_DIGITS_RE = re.compile(r"\d+")

# Fix wave I2: a TOC title can wrap. After a number-only line, or a numbered
# title line with no leader, up to this many further lines without a leader
# are joined to the title, until a leader line closes the entry.
WRAP_MAX_LINES = 3

# Follow-up R9: a long title can push its leader and page number onto the
# next line, which then holds only the page number ("5" / "<TITLE>" at one y,
# then "53" alone). Two lines are on the same visual line when their tops
# differ by at most this much. A lone page number has no other text at its
# y; a lone section number always has its title span at its y.
SAME_Y_TOLERANCE = 3.0  # pt

# A bare integer line: the page-number-only line of a wrapped entry.
PAGE_ONLY_RE = re.compile(r"^(\d+)$")

# A section-number token for the `unparsed` check: dotted parts of at most 3
# digits each, so a long document number in the title block ("12345678") is
# not one.
SECTION_NUMBER_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3})*\.?$")


# A letter label that numbers a part of a printed TOC: "A: Title" or
# "C. Title". Its level is 1.
LETTER_PREFIX_RE = re.compile(r"^([A-Z][.:])\s+(.+)$")


def _level_from_number(number: str) -> int:
    """"1" -> 1, "1.2" -> 2, "1.2.3." -> 3, ... -- dot-depth (a trailing dot
    does not count), no hardcoded cap."""
    return number.rstrip(".").count(".") + 1


def section_number(text: str) -> str | None:
    """The leading section number of `text` ("4.1.1." of "4.1.1. Title"),
    or None: dotted parts of at most 3 digits each (SECTION_NUMBER_RE), so a
    year ("2024 Plan") is no section number."""
    match = NUMBER_PREFIX_RE.match(text.strip())
    if match and SECTION_NUMBER_RE.match(match.group(1)):
        return match.group(1)
    return None


def _split_leading_number(text: str) -> tuple[str | None, str]:
    match = NUMBER_PREFIX_RE.match(text.strip())
    if match:
        return match.group(1), match.group(2).strip()
    return None, text.strip()


def toc_from_outline(document) -> list[dict]:
    """`document.get_toc()` entries, mapped onto this module's shape. Empty
    list if the document has no outline. A section number's dot depth wins
    over a differing outline level: outline levels often come from
    paragraph styles an author set wrong, the printed number less often.
    An entry whose title is printed nowhere in the document is dropped: a
    label the exporter made up, such as a slide deck's "Slide 1" and its
    body root, names no heading to match."""
    outline = document.get_toc()
    printed = _printed_text(document) if outline else ""
    entries = []
    for level, title, page in outline:
        number, clean_title = _split_leading_number(title)
        if normalize_toc_text(clean_title) not in printed:
            continue
        if number is not None and SECTION_NUMBER_RE.match(number):
            level = _level_from_number(number)
        entries.append({"number": number, "title": clean_title, "page": page, "level": level})
    return entries


def _printed_text(document) -> str:
    """The document's text layer, normalized as TOC text is, with words
    hyphenated at a line end joined, for the outline's printed-title test."""
    text = " ".join(page.get_text() for page in document)
    return normalize_toc_text(re.sub(r"(?<=[^\W\d_])-\s*\n\s*(?=[^\W\d_])", "", text))


def _page_lines(page) -> list[str]:
    return _page_line_records(page)[0]


def _page_line_records(page) -> tuple[list[str], list[float]]:
    """The same lines as `_page_lines` (PyMuPDF's "text" output is its
    "dict" lines in order, each line's spans joined), plus each line's top
    y, for the same-y checks of follow-up R9."""
    symbol_fonts = glyphs.page_symbol_fonts(page)  # follow-up R18
    lines, ys = [], []
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            text = glyphs.line_text(line, symbol_fonts).strip()
            if text:
                lines.append(text)
                ys.append(line["bbox"][1])
    return lines, ys


def _page_row_records(page) -> tuple[list[str], list[float]]:
    """`_page_line_records`, with the lines of one visual row (tops within
    SAME_Y_TOLERANCE) joined left to right into one line: a TOC that sets
    number, title and page number as lines of their own at one y ("1" /
    "Scope" / "7") gives "1 Scope 7"."""
    symbol_fonts = glyphs.page_symbol_fonts(page)
    parts = []
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            text = glyphs.line_text(line, symbol_fonts).strip()
            if text:
                parts.append((line["bbox"], text))
    rows: list[list] = []
    for bbox, text in sorted(parts, key=lambda part: (part[0][1], part[0][0])):
        if rows and abs(rows[-1][0][0][1] - bbox[1]) <= SAME_Y_TOLERANCE:
            rows[-1].append((bbox, text))
        else:
            rows.append([(bbox, text)])
    lines, ys = [], []
    for row in rows:
        row.sort(key=lambda part: part[0][0])
        lines.append(" ".join(text for _bbox, text in row))
        ys.append(row[0][0][1])
    return lines, ys


def _qualifying_line_count(lines: list[str]) -> int:
    return sum(1 for line in lines if DOT_LEADER_RE.search(line))


# A TOC row whose parts are separate lines at one y: a spaced leader
# (". . . .") before the page number, or a section number first and the
# page number set at least this share of the page width right of the title.
SPACED_LEADER_RE = re.compile(r"(\.\s?){3,}$")
ROW_PAGE_NUMBER_MIN_GAP_FRACTION = 0.15


def _qualifying_row_count(page) -> int:
    """The visual rows (lines whose tops lie within SAME_Y_TOLERANCE, read
    left to right) that end in a lone page number after a leader, or after
    a gap when the row starts with a section number: a TOC printed without
    dot leaders, or with its page numbers as lines of their own."""
    parts = sorted(
        ((line["bbox"], "".join(span["text"] for span in line["spans"]).strip())
         for block in page.get_text("dict").get("blocks", []) if block.get("type") == 0
         for line in block.get("lines", [])),
        key=lambda part: (part[0][1], part[0][0]),
    )
    rows: list[list] = []
    for bbox, text in parts:
        if not text:
            continue
        if rows and abs(rows[-1][0][0][1] - bbox[1]) <= SAME_Y_TOLERANCE:
            rows[-1].append((bbox, text))
        else:
            rows.append([(bbox, text)])
    count = 0
    for row in rows:
        row.sort(key=lambda part: part[0][0])
        if len(row) < 2 or not row[-1][1].isdigit():
            continue
        before = " ".join(text for _bbox, text in row[:-1])
        gap = row[-1][0][0] - row[-2][0][2]
        if SPACED_LEADER_RE.search(before) or (
            NUMBER_PREFIX_RE.match(before) and gap >= ROW_PAGE_NUMBER_MIN_GAP_FRACTION * page.rect.width
        ):
            count += 1
    return count


def _is_continuation_page(lines: list[str], qualifying: int) -> bool:
    """See CONTINUATION_MIN_QUALIFYING_LINES. Only called for the page
    directly after a detected TOC page."""
    if qualifying < CONTINUATION_MIN_QUALIFYING_LINES or not lines:
        return False
    number_only = sum(1 for line in lines if NUMBER_ONLY_RE.match(line))
    return (qualifying + number_only) / len(lines) >= CONTINUATION_MIN_LINE_FRACTION


def _is_titled_toc_page(lines: list[str]) -> bool:
    """See TOC_TITLE_RE."""
    return any(TOC_TITLE_RE.match(line) for line in lines) and any(LEADER_RE.search(line) for line in lines)


def _is_short_continuation_page(lines: list[str], previous_lines: list[str]) -> bool:
    """See TOC_TITLE_RE: a leader line, a line shared with the previous TOC
    page (digits aside), and nothing that is neither shared nor a number."""
    seen = {_DIGITS_RE.sub("#", line) for line in previous_lines}
    rest = [line for line in lines if not LEADER_RE.search(line)]
    shared = [line for line in rest if _DIGITS_RE.sub("#", line) in seen]
    return len(rest) < len(lines) and bool(shared) and all(
        line in shared or NUMBER_ONLY_RE.match(line) for line in rest
    )


def find_printed_toc_pages(document) -> list[int]:
    """The contiguous run of pages, scanning from the start of the document
    and bounded to the first TOC_SEARCH_MAX_PAGES pages, whose dot-leader
    line count meets MIN_QUALIFYING_LINES. Pages before the first qualifying
    page are skipped (a title/cover page); the run stops at the first page
    after that point that doesn't qualify -- a TOC is always near the front
    and contiguous, never resuming after a gap, and a qualifying-looking page
    outside the front-of-document bound never starts one (a TOC that started
    inside it may run on past it). Once the
    run has started, a page directly after a TOC page also qualifies as a
    continuation page (fix wave I2, see CONTINUATION_MIN_QUALIFYING_LINES)."""
    toc_pages = []
    started = False
    previous_lines: list[str] = []
    for page_number in range(1, document.page_count + 1):
        if not started and page_number > TOC_SEARCH_MAX_PAGES:
            break  # a TOC starts near the front; once started, it may run on
        page = document[page_number - 1]
        lines = _page_lines(page)
        qualifying = max(_qualifying_line_count(lines), _qualifying_row_count(page))
        if qualifying >= MIN_QUALIFYING_LINES or (not started and _is_titled_toc_page(lines)):
            started = True
            toc_pages.append(page_number)
        elif started and (_is_continuation_page(lines, qualifying) or _is_short_continuation_page(lines, previous_lines)):
            toc_pages.append(page_number)
        elif started:
            break
        previous_lines = lines
    return toc_pages


def _entry(number: str, title: str, target_page: int) -> dict:
    return {"number": number, "title": title, "page": target_page, "level": _level_from_number(number)}


def _entry_start(line: str) -> tuple[str, str | None] | None:
    """`(number, title)` when `line` opens a TOC entry of its own: a bare
    section number (title None), or a title after a section number or a
    letter label. A date ("12.03.2026") is no section number
    (SECTION_NUMBER_RE)."""
    for pattern in (NUMBER_ONLY_RE, NUMBER_PREFIX_RE, LETTER_PREFIX_RE):
        match = pattern.match(line.strip())
        if match:
            if pattern is not LETTER_PREFIX_RE and not SECTION_NUMBER_RE.match(match.group(1)):
                return None
            return match.group(1), match.group(2).strip() if pattern.groups > 1 else None
    return None


def _starts_entry(line: str) -> bool:
    return _entry_start(line) is not None


def _split_entry_number(text: str) -> tuple[str | None, str]:
    """`_split_leading_number`, plus a letter label ("C. Title")."""
    number, title = _split_leading_number(text)
    if number is None and (letter := LETTER_PREFIX_RE.match(text.strip())):
        return letter.group(1), letter.group(2).strip()
    return number, title


def _close_wrapped_entry(lines: list[str], i: int, number: str, title_parts: list[str]) -> tuple[dict, int] | None:
    """Fix wave I2: the entry that `lines[i]` opens (a number-only line, or
    a numbered title with no leader), closed by a leader line within the
    next WRAP_MAX_LINES + 1 lines. Lines in between must have no leader and
    must not open an entry of their own; they are joined to the title. The
    closing leader line must not carry its own number. Returns
    `(entry, next_index)`, or None when no leader line closes the entry."""
    parts = list(title_parts)
    j = i + 1
    while j < len(lines) and j - i <= WRAP_MAX_LINES + 1:
        line = lines[j]
        leader = TITLE_LEADER_PAGE_RE.match(line)
        if leader:
            left = leader.group(1).strip()
            if _split_entry_number(left)[0] is not None:
                return None  # the next entry, not this one's closing line
            parts.append(left)
            title = " ".join(p for p in parts if p)
            return _entry(number, title, int(leader.group(2))), j + 1
        if _starts_entry(line) or j - i > WRAP_MAX_LINES:
            return None
        parts.append(line.strip())
        j += 1
    return None


def _same_y(ys: list[float], a: int, b: int) -> bool:
    return abs(ys[a] - ys[b]) <= SAME_Y_TOLERANCE


def _alone_at_its_y(ys: list[float], k: int) -> bool:
    """True when no other line of the page starts at line `k`'s y."""
    return not any(j != k and _same_y(ys, j, k) for j in range(len(ys)))


def _close_page_wrapped_entry(
    lines: list[str], ys: list[float] | None, i: int, number: str, title: str | None
) -> tuple[dict, int] | None:
    """Follow-up R9: the entry that `lines[i]` opens when its title has no
    leader and no page number, and the next line holds only the page number.
    `title` is the title when `lines[i]` carries it ("5 TITLE"); for a
    number-only line it is None, and the title must be the next line, at the
    same y. The page line must be a bare integer with no other text at its
    y, which tells it apart from a lone section number (that one always has
    its title span at its y). Needs the line ys; returns `(entry,
    next_index)` or None."""
    if ys is None:
        return None
    j = i + 1
    if title is None:
        if j >= len(lines) or not _same_y(ys, i, j):
            return None
        title_line = lines[j]
        if TITLE_LEADER_PAGE_RE.match(title_line) or _starts_entry(title_line):
            return None
        title = title_line.strip()
        j += 1
    if j >= len(lines) or not PAGE_ONLY_RE.match(lines[j]) or not _alone_at_its_y(ys, j):
        return None
    return _entry(number, title, int(lines[j])), j + 1


def _is_numbered_line(lines: list[str], ys: list[float] | None, k: int) -> bool:
    """Follow-up R9: `lines[k]` starts with a section-number token
    (SECTION_NUMBER_RE) and carries a title: letters after the number, or,
    for a number-only line, a line with letters at the same y (needs the
    ys). A footer like "2 ( 1 2 0 )" or a document number has no title."""
    line = lines[k]
    prefix = NUMBER_PREFIX_RE.match(line)
    if prefix and SECTION_NUMBER_RE.match(prefix.group(1)):
        return bool(re.search(r"[^\W\d_]", prefix.group(2)))
    if SECTION_NUMBER_RE.match(line) and ys is not None:
        return any(
            j != k and _same_y(ys, j, k) and re.search(r"[^\W\d_]", lines[j]) for j in range(len(lines))
        )
    return False


def _close_trailing_page_entry(
    lines: list[str], ys: list[float] | None, i: int, number: str, title: str | None,
    page_count: int | None, min_page: int,
) -> tuple[dict, int] | None:
    """Follow-up R15: the entry that `lines[i]` opens when its title ends in
    whitespace and an integer, with no leader: "8 TITLE 58", or a
    number-only line "8" with "TITLE 58" at the same y (needs `ys`). The
    integer is the page when it is at most `page_count` (when known) and at
    least `min_page`, the previous entry's page. Returns `(entry,
    next_index)` or None."""
    j = i + 1
    if title is None:
        if ys is None or j >= len(lines) or not _same_y(ys, i, j):
            return None
        title = lines[j]
        if _starts_entry(title):
            return None
        j += 1
    match = TRAILING_PAGE_RE.match(title.strip())
    if not match:
        return None
    page = int(match.group(2))
    if page < min_page or (page_count is not None and page > page_count):
        return None
    return _entry(number, match.group(1).strip(), page), j


def parse_toc_page_lines(
    lines: list[str], ys: list[float] | None = None, page_count: int | None = None, min_page: int = 0,
) -> tuple[list[dict], list[str]]:
    """`(entries, unparsed)` for one printed TOC page's lines. An entry is
    one of:
    - a numbered title with a leader on one line ("1 Introduction .... 4");
    - a number-only line, then the title with the leader ("2" / "Scope ....
      5"), with up to WRAP_MAX_LINES wrapped title lines in between;
    - a numbered title with no leader, then up to WRAP_MAX_LINES further
      wrapped lines and the line with the leader;
    - follow-up R9: a numbered title with no leader and no page number (on
      one line, or a number-only line and its title at the same y), then a
      line that holds only the page number, alone at its y. This shape
      needs `ys`, each line's top y (`_page_line_records`);
    - follow-up R15: a numbered title with no leader that ends in whitespace
      and an integer ("8 TITLE 58", or "8" with "TITLE 58" at the same y),
      when the integer is at most `page_count` and at least the previous
      entry's page (`min_page` for the first entry of this page).
    `unparsed` (fix wave I2) is every dot-leader line that gave no entry,
    verbatim -- for example a leader line with no section number. Follow-up
    R9 adds every numbered line (`_is_numbered_line`) that ends up in no
    entry, so the next unknown shape is visible too. Both kinds keep page
    order."""
    entries: list[dict] = []
    unparsed_at: list[int] = []
    used: set[int] = set()
    i = 0
    while i < len(lines):
        line = lines[i]

        full_match = TITLE_LEADER_PAGE_RE.match(line)
        if full_match:
            left, target_page = full_match.group(1).strip(), int(full_match.group(2))
            number, title = _split_entry_number(left)
            if number is not None:
                entries.append(_entry(number, title, target_page))
                used.add(i)
            else:
                unparsed_at.append(i)
            i += 1
            continue

        start = _entry_start(line)
        if start:
            number, title = start
            previous_page = entries[-1]["page"] if entries else min_page
            closed = _close_wrapped_entry(lines, i, number, [title] if title else [])
            if closed is None:
                closed = _close_page_wrapped_entry(lines, ys, i, number, title)
            if closed is None:
                closed = _close_trailing_page_entry(lines, ys, i, number, title, page_count, previous_page)
            if closed is not None:
                entry, next_i = closed
                entries.append(entry)
                used.update(range(i, next_i))
                i = next_i
                continue

        i += 1
    unparsed_at.extend(k for k in range(len(lines)) if k not in used and _is_numbered_line(lines, ys, k))
    return entries, [lines[k] for k in sorted(set(unparsed_at))]


def parse_printed_toc_with_unparsed(document, toc_pages: list[int], skip_line=None) -> tuple[list[dict], list[str]]:
    """`skip_line(text, y_fraction)`, when given, is true for a line that is
    page furniture: such a line is left out before parsing."""
    entries: list[dict] = []
    unparsed: list[str] = []
    for page_number in toc_pages:
        page = document[page_number - 1]
        lines, ys = _page_row_records(page)
        if skip_line is not None:
            kept = [(text, y) for text, y in zip(lines, ys) if not skip_line(text, y / page.rect.height)]
            lines, ys = [text for text, _y in kept], [y for _text, y in kept]
        page_entries, page_unparsed = parse_toc_page_lines(
            lines, ys, page_count=document.page_count, min_page=entries[-1]["page"] if entries else 0
        )
        entries.extend(page_entries)
        unparsed.extend(page_unparsed)
    return entries, unparsed


def detect_toc_with_unparsed(document, skip_line=None) -> tuple[list[dict], list[int], list[str]]:
    """Returns `(entries, toc_pages, unparsed)`. The entries come from
    the PDF outline when it has any, else from the printed TOC pages.
    `toc_pages` comes from the printed-page scan on both paths (fix wave
    M6), so a printed TOC in an outlined PDF is still skipped. `unparsed`
    is always `[]` for the outline path: the printed lines are not the
    source of the entries there. `skip_line`: see
    `parse_printed_toc_with_unparsed`."""
    toc_pages = find_printed_toc_pages(document)
    outline_entries = toc_from_outline(document)
    if outline_entries:
        return outline_entries, toc_pages, []

    if not toc_pages:
        return [], [], []
    entries, unparsed = parse_printed_toc_with_unparsed(document, toc_pages, skip_line)
    return entries, toc_pages, unparsed


def detect_toc(document) -> tuple[list[dict], list[int]]:
    """Returns `(entries, toc_pages)`: `detect_toc_with_unparsed` without
    the unparsed lines."""
    entries, toc_pages, _unparsed = detect_toc_with_unparsed(document)
    return entries, toc_pages


def get_toc(document) -> list[dict]:
    """Convenience wrapper for callers that only need the entries list."""
    entries, _toc_pages = detect_toc(document)
    return entries


# A run of whitespace and/or these punctuation marks at the end of a string
# -- ".", ":", ";", "," and both dash variants (hyphen, en dash, em dash),
# the marks a printed heading/TOC line is likely to trail with.
_TRAILING_PUNCT_RE = re.compile(r"[\s.:;,\-–—]+$")


_QUOTE_FOLD = str.maketrans({c: '"' for c in "„“”«»″"} | {c: "'" for c in "‚‘’‹›′"})


def normalize_toc_text(text: str) -> str:
    """Case-fold, fold quote styles, drop symbol glyphs, collapse internal
    whitespace to a single space, and strip trailing punctuation -- the
    one normalization every "does this printed
    text match this TOC entry" comparison in this codebase uses (Task A4's
    heading-classification match against toc.json). Picked once, here, so
    nothing duplicates it: a candidate heading block's own text and a TOC
    entry's "number + title" text (see `toc_entry_heading_text`) both go
    through this same function before being compared for equality."""
    # A pictograph ("Requirement ☝") is no part of the title: the body text
    # layer may draw it from a pictograph font that is dropped (glyphs).
    # A symbol font's glyph decodes to a private-use code ("Co") on one side
    # and to an arrow on the other.
    text = "".join(ch for ch in text if unicodedata.category(ch) not in ("So", "Co") and not "\u2190" <= ch <= "\u21ff")
    # Straight quotes in the TOC, typographic ones in the body.
    text = text.translate(_QUOTE_FOLD)
    # A heading hyphenated where it wraps ("Rain-" / "water") matches its
    # TOC entry ("Rainwater"); a real hyphen is dropped on both sides alike.
    text = re.sub(r"(?<=[^\W\d_])-(?=[^\W\d_])", "", text)
    collapsed = re.sub(r"\s+", " ", text.strip())
    return _TRAILING_PUNCT_RE.sub("", collapsed).casefold()


def toc_entry_heading_text(entry: dict) -> str:
    """The "number + title" text a TOC entry's matching body heading is
    expected to be printed as (see generate_furniture_fixture.py's
    `draw_heading`: `f"{number} {title}"`) -- `title` alone when the entry
    has no number (e.g. an outline entry with no leading number)."""
    number = entry.get("number")
    title = entry["title"]
    return f"{number} {title}" if number else title
