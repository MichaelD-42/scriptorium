"""Which pages a scripts rerun changed: compare two shards folders page by
page, on the fields the scripts write.

An image shard on disk may carry an agent's work on top of the script's
(describe_image.py: description, data_table, mermaid, no_visible_text, an
agent caption, a vision figure_text). A rerun writes the shard without
them, so those fields are left out of the comparison. Used by
queue-state's overlay gate and by downstream rescans of a new release.
"""

from collections.abc import Iterable
from pathlib import Path

from elements import read_shard

AGENT_FIELDS = ("description", "data_table", "mermaid", "no_visible_text")
HIGHER_TIERS = ("ocr", "vision")


def _script_element(old: dict, new: dict | None) -> dict:
    el = {k: v for k, v in old.items() if k not in AGENT_FIELDS}
    if el.get("caption_source") == "agent":
        el.pop("caption", None)
        el.pop("caption_source", None)
    # A figure_text without a source is the text layer's or an agent's; the
    # agent writes one only where the script found none or only Tesseract's.
    if el.get("figure_text") and "figure_text_source" not in el:
        script_side = new or {}
        if (
            not script_side.get("figure_text")
            or script_side.get("figure_text_source") == "ocr"
        ):
            el.pop("figure_text")
            for key in ("figure_text", "figure_text_source"):
                if key in script_side:
                    el[key] = script_side[key]
    return el


def script_view(shard: dict | None, rerun: dict | None = None) -> dict | None:
    """`shard` without the agent-owned fields. `rerun`, the same page's shard
    from a scripts rerun, tells an agent's figure_text from the script's."""
    if shard is None:
        return None
    others = (rerun or {}).get("elements", [])
    elements = [
        _script_element(el, others[i] if i < len(others) else None)
        for i, el in enumerate(shard.get("elements", []))
    ]
    return {**shard, "elements": elements}


def compare(old: Path, new: Path, pages: Iterable[int]) -> tuple[list[int], list[int]]:
    """(changed pages, pages an ocr or vision shard covers in `old`). A text
    shard counts only where no higher-tier shard wins at merge."""
    changed, higher = [], []
    for n in pages:
        top = any((old / f"page{n}.{t}.json").exists() for t in HIGHER_TIERS)
        if top:
            higher.append(n)
        new_image = read_shard(new / f"page{n}.image.json")
        image = (
            script_view(read_shard(old / f"page{n}.image.json"), new_image) != new_image
        )
        text = not top and read_shard(old / f"page{n}.text.json") != read_shard(
            new / f"page{n}.text.json"
        )
        if image or text:
            changed.append(n)
    return changed, higher
