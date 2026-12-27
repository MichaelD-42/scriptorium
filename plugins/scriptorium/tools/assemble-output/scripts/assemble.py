#!/usr/bin/env python3
"""Assemble elements.json into the final Markdown, HTML, or OKF document.
See README.md."""

import argparse
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
import elements as elements_lib  # noqa: E402
import hidden_text  # noqa: E402
import paths  # noqa: E402

import reqif_builder  # noqa: E402

import yaml
from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup, escape

TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "templates"

# Struck text in an element's text is written as Markdown `~~...~~`
# (pptx-extract); the HTML output shows it as <del>.
STRIKE_RE = re.compile(r"~~(\S(?:.*?\S)?)~~")


def strike_html(text) -> Markup:
    return Markup(STRIKE_RE.sub(r"<del>\1</del>", str(escape(text))))


def render_markdown_table(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]

    def escape(cell: str) -> str:
        return str(cell).replace("|", "\\|").replace("\n", " ")

    header = "| " + " | ".join(escape(c) for c in rows[0]) + " |"
    sep = "| " + " | ".join("---" for _ in range(width)) + " |"
    body = ["| " + " | ".join(escape(c) for c in r) + " |" for r in rows[1:]]
    return "\n".join([header, sep, *body])


INTERPRETATION_START = "<!-- scriptorium:interpretation -->"
INTERPRETATION_END = "<!-- /scriptorium:interpretation -->"


def render_image_markdown(el: dict, asset_prefix: str = "") -> list[str]:
    """Render one `image` element as a list of Markdown lines/blocks, in
    order:

    1. The image itself, `![alt](asset)` -- alt prefers `description` (the
       richest available text), falling back to `caption`, then empty.
       `asset_prefix` is prepended to `el['asset']` verbatim -- empty for
       single-file md/okf output (asset paths are already root-relative,
       `assets/...`), `"../"` when this is called from a file one directory
       below the output root (Task A8's md-tree format).
    2. `caption`, if present -- plain text, script-authoritative, verbatim.
       NOT wrapped in interpretation markers: it's deterministic matched
       text, not agent interpretation.
    3. `figure_text`, if present -- rendered as a Markdown blockquote (this
       codebase has no other precedent for "verbatim quoted content" in
       Markdown output, so blockquote was chosen for readability over a
       fenced code block). Also NOT wrapped in markers -- same trust tier
       as `caption`, verbatim extracted text.
    4. `description`/`data_table`/`mermaid`, if any are present, wrapped in
       an `INTERPRETATION_START`/`INTERPRETATION_END` HTML-comment pair --
       these are the fields an agent judged/authored, not extracted
       verbatim, so a downstream mechanical validator can grep the markers
       to exclude this span from a "verbatim" check. No markers at all if
       none of the three are present (never an empty pair).

    A caption an agent wrote (`caption_source: "agent"`) is not document
    text: it goes first inside the markers, and never into alt.
    """
    lines = []
    caption = elements_lib.printed_caption(el)

    alt = el.get("description") or caption
    lines.append(f"![{alt}]({asset_prefix}{el['asset']})")

    if caption:
        lines.append(caption)

    figure_text = el.get("figure_text") or ""
    if figure_text:
        lines.append("\n".join(f"> {line}" for line in figure_text.splitlines()))

    interpretation_parts = []
    if el.get("caption_source") == "agent" and el.get("caption"):
        interpretation_parts.append(el["caption"])
    description = el.get("description") or ""
    if description:
        interpretation_parts.append(description)
    data_table = el.get("data_table")
    if data_table:
        interpretation_parts.append(render_markdown_table(data_table))
    mermaid = el.get("mermaid") or ""
    if mermaid:
        interpretation_parts.append(f"```mermaid\n{mermaid}\n```")

    if interpretation_parts:
        lines.append(INTERPRETATION_START)
        lines.append("\n\n".join(interpretation_parts))
        lines.append(INTERPRETATION_END)

    return lines


def list_item_depths(elements: list[dict]) -> list[int | None]:
    """Follow-up R29: each `list_item`'s indent depth inside its run of
    consecutive list items (None for any other element). `level` is
    document-wide (Task A4b's marker-x clusters), so a run can start at
    level 3; its first item renders at depth 0 and an item is at most one
    step deeper than the item before it. Rendering `level - 1` instead gave
    a run starting at level 3 four spaces, which Markdown reads as a code
    block (golden run 2026-10-06, e.g. REQ 24453445-17, -34)."""
    depths: list[int | None] = []
    open_levels: list[int] = []
    for el in elements:
        if el["type"] != "list_item":
            depths.append(None)
            open_levels = []
            continue
        while open_levels and open_levels[-1] >= el["level"]:
            open_levels.pop()
        depths.append(len(open_levels))
        open_levels.append(el["level"])
    return depths


def render_list_item_markdown(el: dict, depth: int | None = None) -> str:
    """Task A4b's exact, cross-repo-comparable Markdown rendering rule for
    a `list_item`: `"  " * depth` (2 spaces per indent step; follow-up R29:
    `depth` from `list_item_depths`, default `level - 1`) + the rendered
    marker + a space + `text`. A bullet-glyph
    marker (a single character -- see `extract_text.py`'s
    LIST_BULLET_GLYPHS and LIST_LONE_BULLET_GLYPHS) always renders as a
    plain ASCII `-`, regardless of
    which glyph was actually printed; an enumerator marker (more than one
    character, e.g. `"1)"`, `"a)"`, `"(1)"`) renders verbatim, exactly as
    extracted. See README.md's element -> output mapping table -- a later
    cross-repo check compares this output byte for byte, so this rule must
    not change without updating both."""
    marker = el["marker"]
    marker_render = marker if len(marker) > 1 else "-"
    indent = "  " * (el["level"] - 1 if depth is None else depth)
    return f"{indent}{marker_render} {el['text']}"


def paragraph_markdown(el: dict) -> str:
    """A paragraph's Markdown. Hidden text (lib/hidden_text.py: in the
    PDF's text layer, never drawn) is a blockquote, its marker line bold."""
    if not el.get("hidden"):
        return el["text"]
    if el["text"] == hidden_text.MARKER_TEXT:
        return f"> **{el['text']}**"
    return f"> {el['text']}"


def elements_to_markdown(elements: list[dict], asset_prefix: str = "") -> str:
    lines = []
    depths = list_item_depths(elements)
    for i, el in enumerate(elements):
        if el["type"] == "heading":
            lines.append(f"{'#' * el['level']} {el['text']}")
        elif el["type"] == "paragraph":
            lines.append(paragraph_markdown(el))
            # Hidden rows stay one blockquote: a bare ">" between them.
            if el.get("hidden") and i + 1 < len(elements) and elements[i + 1].get("hidden"):
                lines.append(">")
                continue
        elif el["type"] == "list_item":
            lines.append(render_list_item_markdown(el, depths[i]))
            # Consecutive list items render with no blank line between them
            # -- only append the usual trailing blank line once the run of
            # list items ends (or the elements stream ends).
            if i + 1 < len(elements) and elements[i + 1]["type"] == "list_item":
                continue
        elif el["type"] == "table":
            lines.append(render_markdown_table(el["rows"]))
        elif el["type"] == "image":
            lines.extend(render_image_markdown(el, asset_prefix=asset_prefix))
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def add_furniture_images(doc_data: dict) -> None:
    """Page furniture graphics (extract-images' `furniture_images`, from the
    first page) become plain image elements at the top of the first page:
    shown once, with an empty alt text, since they are decoration."""
    if not doc_data["pages"]:
        return
    first = doc_data["pages"][min(doc_data["pages"])]
    graphics = [
        {"type": "image", "kind": "furniture", "asset": f["asset"], "bbox": f["bbox"]}
        for f in first.get("furniture_images", [])
    ]
    first["elements"] = graphics + first["elements"]


def sorted_pages(doc_data: dict) -> list[dict]:
    return sorted(doc_data["pages"].values(), key=lambda p: p["page_number"])


def to_markdown(doc_data: dict) -> str:
    all_elements = [el for page in sorted_pages(doc_data) for el in page["elements"]]
    return elements_to_markdown(all_elements)


# The element fields a jsonl record carries when set (bbox: provenance on the page).
JSONL_FIELDS = ("level", "marker", "text", "rows", "asset", "caption", "description",
                "figure_text", "data_table", "mermaid", "bbox", "hidden")


def to_jsonl(doc_data: dict) -> str:
    """One JSON object per element in reading order: `id` (`p<page>-<n>`),
    `type`, source `pages`, `heading_path` (the headings above it,
    outermost first) and the element's own fields. Furniture images are
    decoration and left out."""
    lines: list[str] = []
    open_headings: list[tuple[int, str]] = []
    for page in sorted_pages(doc_data):
        n = page["page_number"]
        body = [el for el in page["elements"] if el.get("kind") != "furniture"]
        for i, el in enumerate(body, start=1):
            if el["type"] == "heading":
                open_headings = [h for h in open_headings if h[0] < el["level"]]
            record = {"id": f"p{n}-{i}", "type": el["type"], "pages": el.get("pages", [n]),
                      "heading_path": [text for _, text in open_headings]}
            record.update({k: el[k] for k in JSONL_FIELDS if el.get(k) not in (None, "")})
            lines.append(json.dumps(record, ensure_ascii=False))
            if el["type"] == "heading":
                open_headings.append((el["level"], el["text"]))
    return "\n".join(lines) + "\n"


def to_html(doc_data: dict) -> str:
    pages = sorted_pages(doc_data)
    has_mermaid = any(
        el["type"] == "image" and el.get("mermaid")
        for page in pages
        for el in page["elements"]
    )
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)), autoescape=True)
    env.filters["strike"] = strike_html
    template = env.get_template("output.html.j2")
    return template.render(doc=doc_data["doc"], pages=pages, has_mermaid=has_mermaid)


# --- OKF (https://github.com/GoogleCloudPlatform/knowledge-catalog/blob/main/okf/SPEC.md) ---

# A file or folder name's slug is at most this long: a heading the scripts
# got wrong can be a whole paragraph, and a name over 255 bytes is an OSError.
SLUG_MAX_CHARS = 60


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:SLUG_MAX_CHARS].rstrip("-") or "section"


def split_sections_by_h1(pages: list[dict]) -> list[dict]:
    """Flatten every page's elements into one stream, split into sections at
    each H1. Content before the first H1 (if any) becomes a "Front Matter"
    section. The H1 element itself becomes the section's title (frontmatter),
    not a body element — deeper headings (H2/H3) stay inside the section."""
    preamble = {"title": None, "elements": [], "source_pages": []}
    sections = [preamble]
    current = preamble
    for page in pages:
        for el in page["elements"]:
            if el["type"] == "heading" and el.get("level") == 1:
                current = {"title": el["text"], "elements": [], "source_pages": []}
                sections.append(current)
                continue
            current["elements"].append(el)
            if page["page_number"] not in current["source_pages"]:
                current["source_pages"].append(page["page_number"])

    if sections[0]["title"] is None:
        if sections[0]["elements"]:
            sections[0]["title"] = "Front Matter"
        else:
            sections.pop(0)
    return sections


def first_sentence(elements: list[dict], max_len: int = 160) -> str:
    for el in elements:
        if el["type"] != "paragraph" or not el["text"].strip():
            continue
        text = el["text"].strip()
        match = re.search(r"[.!?](\s|$)", text)
        if match:
            return text[: match.end()].strip()
        if len(text) <= max_len:
            return text
        return text[:max_len].rsplit(" ", 1)[0] + "…"  # word-boundary truncation, not mid-word
    return ""


def render_frontmatter(fields: dict) -> str:
    return "---\n" + yaml.safe_dump(fields, sort_keys=False, allow_unicode=True) + "---\n"


def clear_bundle(doc: str) -> None:
    """Remove a previous okf/md-tree bundle (index.md and every NN-* file or
    folder): a retry that fixes a heading renames its section, and the old
    one must not ship beside it. `<doc>.*` stays."""
    out_dir = paths.output_dir(doc)
    for path in out_dir.glob("[0-9][0-9]*"):
        if path.is_dir():
            shutil.rmtree(path)
        elif path.suffix == ".md" and path.stem != doc:
            path.unlink()
    (out_dir / "index.md").unlink(missing_ok=True)


def write_okf(doc_data: dict, doc: str) -> list[Path]:
    clear_bundle(doc)
    sections = split_sections_by_h1(sorted_pages(doc_data))
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    resource = doc_data.get("source_file") or ""

    prepared = []
    for i, section in enumerate(sections):
        title = section["title"] or doc
        prepared.append({
            "path": paths.okf_section(doc, i, slugify(title)),
            "title": title,
            "description": first_sentence(section["elements"]),
            "source_pages": section["source_pages"],
            "body": elements_to_markdown(section["elements"]),
        })

    written = []
    for i, sec in enumerate(prepared):
        frontmatter = render_frontmatter({
            "type": "Document Section",
            "title": sec["title"],
            "description": sec["description"],
            "timestamp": timestamp,
            "resource": resource,
            "source_pages": sec["source_pages"],
        })
        nav = []
        if i > 0:
            nav.append(f"[← {prepared[i - 1]['title']}](/{prepared[i - 1]['path'].name})")
        if i < len(prepared) - 1:
            nav.append(f"[{prepared[i + 1]['title']} →](/{prepared[i + 1]['path'].name})")
        nav_block = f"\n---\n\n{' | '.join(nav)}\n" if nav else ""

        sec["path"].parent.mkdir(parents=True, exist_ok=True)
        sec["path"].write_text(f"{frontmatter}\n{sec['body']}{nav_block}", encoding="utf-8", newline="")
        written.append(sec["path"])

    toc_lines = [f"# {doc}", ""]
    for sec in prepared:
        suffix = f" - {sec['description']}" if sec["description"] else ""
        toc_lines.append(f"* [{sec['title']}](/{sec['path'].name}){suffix}")

    index_path = paths.okf_index(doc)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text('---\nokf_version: "0.1"\n---\n\n' + "\n".join(toc_lines) + "\n", encoding="utf-8", newline="")
    written.append(index_path)
    return written


# --- md-tree (Task A8) -------------------------------------------------

# The anchor contract: a downstream consumer implements the same
# `slugify_heading` rule independently; the rule below is a byte-for-byte
# contract (no shared code). See README.md's "md-tree format" section for the
# documented contract; any drift here breaks the consumer's links into
# md-tree files.
LEADING_NUMBER_RE = re.compile(r"^\s*(\d+(?:\.\d+)*)")


def slugify_heading(text: str) -> str:
    """Stable per-heading anchor slug (Task A8's cross-repo contract -- see
    the module comment above `LEADING_NUMBER_RE`).

    Preferred source: the heading's own leading number (e.g. "2.3.1 Some
    Title" -> "2-3-1"), matched from the very start of the text (only
    leading whitespace is skipped -- note this means a heading like "3D
    Printing" anchors as "3", not "3d-printing": the contract rule has no
    word-boundary check after the digit groups, and this reproduces that
    exactly, not a stricter version of it). No
    leading number -> slugify the full text: lowercase, every run of
    anything outside ASCII a-z and 0-9 replaced with a single "-" (so
    "Übersicht" gives "bersicht"), leading/trailing "-" stripped,
    "section" if empty."""
    match = LEADING_NUMBER_RE.match(text)
    if match:
        return match.group(1).replace(".", "-")
    slug = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")
    return slug or "section"


# A leading section number followed by whitespace and the rest of the title,
# e.g. "1.2 Document Overview" -> ("1.2", "Document Overview"). Distinct from
# LEADING_NUMBER_RE above: this one REQUIRES whitespace after the number
# group (so "3D Printing" is never misparsed as number "3", title "D
# Printing"), because this is used for md-tree's own NN/MM folder/file
# naming, not the anchor contract -- the two are deliberately different
# rules for different purposes, not the same regex reused twice. Same shape
# as lib/toc.py's own NUMBER_PREFIX_RE, kept here as an independent copy
# rather than importing that module's private helper.
_SECTION_NUMBER_RE = re.compile(r"^(\d+(?:\.\d+)*)\s+(.+)$")


def split_section_number(text: str) -> tuple[str | None, str]:
    """`("1.2", "Document Overview")` for "1.2 Document Overview"; `(None,
    text)` (stripped) when there's no leading "<number> " prefix."""
    match = _SECTION_NUMBER_RE.match(text.strip())
    if match:
        return match.group(1), match.group(2).strip()
    return None, text.strip()


def _zero_pad_component(number: str | None, fallback_index: int) -> str:
    """The 2-digit `NN`/`MM` naming component for one heading's OWN digit
    group (the last dot-separated component of its full number, e.g. "3"
    from "2.3" -- level-1 numbers have no dots, so this is just the whole
    number for those). Falls back to a 1-based sequential index, zero-padded
    the same way, when the heading had no parseable leading number at all --
    an untested edge case in this repo (every heading in furniture_sample.pdf
    is numbered), kept simple so a numberless heading degrades gracefully
    instead of crashing."""
    if number is not None:
        own = number.split(".")[-1]
        try:
            return f"{int(own):02d}"
        except ValueError:
            pass
    return f"{fallback_index:02d}"


def build_md_tree_sections(pages: list[dict], split_depth: int, by_page: bool = False) -> tuple[dict, list[dict]]:
    """Walk every page's elements in document order and build md-tree's
    section tree:

    - `front_matter`: `{"elements": [...], "source_pages": [...]}` -- content
      before the first heading at a level <= split_depth.
    - the root nodes, each `{"number", "title", "heading_text", "level",
      "elements", "source_pages", "children"}`. A heading at level <
      split_depth opens a folder node, nested under the open folder of a
      shallower level (a stack, so any depth nests correctly); a heading at
      level == split_depth opens a file node (no children). A deeper
      heading, or any other element, goes into the innermost open node: a
      folder node's `elements` are its own content before its first child.

    The heading element that OPENS a node is never itself body content --
    it becomes that node's frontmatter `title`/`section` (same convention
    `split_sections_by_h1`/OKF uses); `heading_text` keeps it for the
    anchor `write_md_tree` writes at the top of a file.

    `by_page` (pptx): a heading's leading number stays in its title, since a
    slide title's number ("9 - Scope" on slide 33) is not its position."""
    front_matter = {"elements": [], "source_pages": []}
    roots: list[dict] = []
    stack: list[dict] = []  # open folder nodes, shallowest first
    active_file = None

    def new_node(text, level: int, source_pages: list[int]) -> dict:
        if text is None:
            number, title = None, None
        elif by_page:
            number, title = None, text.strip()
        else:
            number, title = split_section_number(text)
        return {"number": number, "title": title, "heading_text": text, "level": level,
                "elements": [], "source_pages": source_pages, "children": []}

    def track_page(bucket: dict, page_number: int) -> None:
        if page_number not in bucket["source_pages"]:
            bucket["source_pages"].append(page_number)

    def track_element_pages(bucket: dict, el: dict, page_number: int) -> None:
        # A paragraph or list item joined across a page break carries
        # `pages: [n, n+1]` (lib/elements.py); its file holds text from
        # both pages, so both go into `source_pages`.
        track_page(bucket, page_number)
        for joined_page in el.get("pages", []):
            track_page(bucket, joined_page)

    for page in pages:
        page_number = page["page_number"]
        for el in page["elements"]:
            level = el.get("level") if el["type"] == "heading" else None
            if level is not None and level <= split_depth:
                node = new_node(el["text"], level, [page_number])
                active_file = None
                while stack and stack[-1]["level"] >= level:
                    stack.pop()
                if level == split_depth and split_depth > 1 and not stack:
                    # A file heading before any folder heading: an unlabeled
                    # folder holds it, so the file still lands somewhere.
                    placeholder = new_node(None, 1, [])
                    roots.append(placeholder)
                    stack.append(placeholder)
                (stack[-1]["children"] if stack else roots).append(node)
                if level == split_depth:
                    active_file = node
                else:
                    stack.append(node)
                continue
            target = active_file or (stack[-1] if stack else front_matter)
            target["elements"].append(el)
            track_element_pages(target, el, page_number)

    return front_matter, roots


def elements_to_markdown_with_anchors(elements: list[dict], asset_prefix: str = "") -> str:
    """md-tree's own per-file element renderer. Calls the exact same
    `render_markdown_table`/`render_image_markdown` functions
    `elements_to_markdown` uses for table/image elements -- not a second
    rendering path for those -- but additionally emits a stable
    `<a id="...">` anchor immediately before every heading line (Task A8's
    anchor contract, `slugify_heading`). `elements_to_markdown` itself is
    left untouched so the single-file md/OKF formats' existing heading
    rendering (and their tests, e.g. `test_heading_levels_map_to_hashes`'s
    `md.startswith("## Title")`) are unaffected -- anchors are new behavior
    scoped to md-tree only."""
    lines = []
    depths = list_item_depths(elements)
    for i, el in enumerate(elements):
        if el["type"] == "heading":
            anchor = slugify_heading(el["text"])
            lines.append(f'<a id="{anchor}"></a>')
            lines.append("")
            lines.append(f"{'#' * el['level']} {el['text']}")
        elif el["type"] == "paragraph":
            lines.append(paragraph_markdown(el))
            # Hidden rows stay one blockquote: a bare ">" between them.
            if el.get("hidden") and i + 1 < len(elements) and elements[i + 1].get("hidden"):
                lines.append(">")
                continue
        elif el["type"] == "list_item":
            # Same rendering/blank-line rule as elements_to_markdown -- see
            # render_list_item_markdown's docstring.
            lines.append(render_list_item_markdown(el, depths[i]))
            if i + 1 < len(elements) and elements[i + 1]["type"] == "list_item":
                continue
        elif el["type"] == "table":
            lines.append(render_markdown_table(el["rows"]))
        elif el["type"] == "image":
            lines.extend(render_image_markdown(el, asset_prefix=asset_prefix))
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def _with_opener_anchors(heading_texts: list[str | None], body: str, has_elements: bool) -> str:
    """Put one `<a id="...">` line per opener heading at the top of a split
    file's body. The heading that opens a file is frontmatter only, so this
    is the only place its anchor can live; without it an L1/L2 heading would
    have no anchor in any md-tree file."""
    anchors = [f'<a id="{slugify_heading(t)}"></a>' for t in heading_texts if t]
    if not anchors:
        return body
    if not has_elements:
        return "\n\n".join(anchors) + "\n"
    return "\n\n".join(anchors + [body])


def write_md_tree(doc_data: dict, doc: str, split_depth: int) -> list[Path]:
    """`--format md-tree --split-depth N`: a folder per heading of level <
    N (nested), a file per level-`N` heading, deeper headings inline. See
    README.md's "md-tree format" section for the layout/frontmatter/anchor
    contract; `--split-depth 2` is the original layout, unchanged."""
    clear_bundle(doc)
    pages = sorted_pages(doc_data)
    by_page = paths.detect_input_format(doc) == "pptx"  # a slide's NN is its slide number
    front_matter, roots = build_md_tree_sections(pages, split_depth, by_page)

    out_dir = paths.output_dir(doc)
    out_dir.mkdir(parents=True, exist_ok=True)

    written: list[Path] = []
    index_lines = [f"# {doc}", ""]
    # Headings of folders with no content of their own: their anchors go at
    # the top of the next file written inside them.
    pending: list[str] = []

    if front_matter["elements"]:
        fm_path = out_dir / "00-front-matter.md"
        frontmatter = render_frontmatter({
            "doc": doc,
            "section": None,
            "title": "Front Matter",
            "level": None,
            "source_pages": front_matter["source_pages"],
        })
        body = elements_to_markdown_with_anchors(front_matter["elements"])
        fm_path.write_text(f"{frontmatter}\n{body}", encoding="utf-8", newline="")
        written.append(fm_path)
        index_lines.append(f"* [Front Matter]({fm_path.name})")

    def write_file(path: Path, node: dict, title: str | None, openers: list[str], asset_prefix: str) -> None:
        frontmatter = render_frontmatter({
            "doc": doc,
            "section": node["number"],
            "title": title,
            "level": node["level"],
            "source_pages": node["source_pages"],
        })
        body = _with_opener_anchors(
            openers,
            elements_to_markdown_with_anchors(node["elements"], asset_prefix=asset_prefix),
            has_elements=bool(node["elements"]),
        )
        path.write_text(f"{frontmatter}\n{body}", encoding="utf-8", newline="")
        written.append(path)

    used: set[Path] = set()

    def unique_name(parent_dir: Path, base: str, ext: str) -> str:
        # Two parts that repeat "1.1 Scope" share a name; the second gets -2.
        name, n = base + ext, 2
        while parent_dir / name in used:
            name, n = f"{base}-{n}{ext}", n + 1
        used.add(parent_dir / name)
        return name

    def write_nodes(nodes: list[dict], parent_dir: Path, rel: str, prefix: str, depth: int) -> None:
        for idx, node in enumerate(nodes, start=1):
            component = _zero_pad_component(node["number"], node["source_pages"][0] if by_page and node["source_pages"] else idx)
            code = f"{prefix}.{component}" if prefix else component
            slug = slugify(node["title"] or "section")
            label = f"{node['number']} {node['title']}".strip() if node["number"] else (node["title"] or component)
            indent = "  " * depth

            if node["level"] == split_depth:  # a file
                path = parent_dir / unique_name(parent_dir, f"{code}-{slug}", ".md")
                write_file(path, node, node["title"], [*pending, node["heading_text"]], "../" * depth)
                pending.clear()
                index_lines.append(f"{indent}* [{label}]({rel}{path.name})")
                continue

            if not node["elements"] and not node["children"]:
                # Neither content nor sub-sections: listed in the index so
                # the section isn't silently missing, but no file is written.
                index_lines.append(f"{indent}* {label}")
                continue

            dirname = unique_name(parent_dir, f"{code}-{slug}", "")
            folder_dir = parent_dir / dirname
            folder_dir.mkdir(parents=True, exist_ok=True)
            if node["elements"]:
                # Also covers a folder with no sub-sections: all its content
                # lands in its own NN.00 file.
                path = folder_dir / f"{code}.00-{slug}.md"
                write_file(path, node, node["title"], [*pending, node["heading_text"]], "../" * (depth + 1))
                pending.clear()
                index_lines.append(f"{indent}* [{label}]({rel}{dirname}/{path.name})")
            else:
                index_lines.append(f"{indent}* {label}")
                if node["heading_text"]:
                    pending.append(node["heading_text"])
            write_nodes(node["children"], folder_dir, f"{rel}{dirname}/", code, depth + 1)
            if node["heading_text"] in pending:  # no file inside took it
                pending.remove(node["heading_text"])

    write_nodes(roots, out_dir, "", "", 0)

    index_path = out_dir / "index.md"
    index_path.write_text("\n".join(index_lines) + "\n", encoding="utf-8", newline="")
    written.append(index_path)
    return written


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--doc", required=True)
    parser.add_argument("--format", choices=["md", "html", "okf", "md-tree", "jsonl", "reqif", "reqifz"], default="md")
    parser.add_argument(
        "--split-depth", type=int, default=2,
        help="md-tree only, 1-6: heading level at which a new FILE starts (shallower levels become nested folders, deeper stay inline).",
    )
    args = parser.parse_args()

    elements_path = paths.elements_json(args.doc)
    if not elements_path.exists():
        print(f"error: {elements_path} not found — run merge.py first", file=sys.stderr)
        sys.exit(1)

    doc_data = elements_lib.load_doc(elements_path)
    add_furniture_images(doc_data)

    if args.format == "okf":
        for path in write_okf(doc_data, args.doc):
            print(path)
        return

    if args.format == "md-tree":
        if not 1 <= args.split_depth <= 6:
            print(f"error: --split-depth {args.split_depth} must be a heading level, 1-6", file=sys.stderr)
            sys.exit(1)
        for path in write_md_tree(doc_data, args.doc, args.split_depth):
            print(path)
        return

    if args.format in ("reqif", "reqifz"):
        reqif_xml = reqif_builder.build_reqif_xml(args.doc, doc_data)
        reqif_path = paths.output_file(args.doc, "reqif")
        reqif_path.parent.mkdir(parents=True, exist_ok=True)
        reqif_path.write_text(reqif_xml, encoding="utf-8", newline="")
        print(str(reqif_path))
        if args.format == "reqifz":
            print(str(reqif_builder.write_reqifz(args.doc, doc_data, reqif_xml)))
        return

    content = {"md": to_markdown, "html": to_html, "jsonl": to_jsonl}[args.format](doc_data)
    out_path = paths.output_file(args.doc, args.format)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(content, encoding="utf-8", newline="")
    print(str(out_path))


if __name__ == "__main__":
    main()
