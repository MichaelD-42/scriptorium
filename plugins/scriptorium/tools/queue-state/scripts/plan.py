#!/usr/bin/env python3
"""Plan one attempt's work for a document: which pages the orchestrator
extracts by script alone, and how to batch the pages that need an agent so
that no extractor or grader runs out of turns. See README.md.

    plan.py --doc <name> --stage scripts   deterministic extraction to run directly
    plan.py --doc <name> --stage extract   extractor batches (after the scripts ran)
    plan.py --doc <name> --stage grade     grader batches (after merge/assemble/gates)

The page set is the attempt's: every page on attempt 0, the escalated pages
on a retry (runs/state.json). A batch is whole pages, never part of one:
describe_image.py rewrites a page's image shard, so two agents on one page
would race.
"""

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
import elements as elements_lib  # noqa: E402
import paths  # noqa: E402

AGENTS_DIR = Path(__file__).resolve().parents[3] / "agents"
# Share of an agent's maxTurns a batch may plan for; the rest absorbs
# retried tool calls, zoomed re-renders and the final summary.
HEADROOM = 0.6
# Estimated agent turns per unit of work.
BODY_TURNS = {"ocr": 2, "vision": 3}  # ocr: shared OCR call + a possible vision fallback
IMAGE_TURNS = 2  # read the crop, describe_image.py
UNLABELLED_IMAGE_TURNS = 3  # + zoomed render to transcribe figure_text
GRADE_PAGE_TURNS = 2  # read the rendered page, write_grade_shard.py
GRADE_IMAGE_TURNS = 1  # check one figure against the page
RENDERED_FORMATS = ("pdf", "pptx", "image")
# Wave 1 (risk-first attempt 0): a share of the pages, within bounds.
WAVE_SHARE, WAVE_MIN, WAVE_MAX = 0.15, 5, 30


def turn_budget(role: str) -> int:
    text = (AGENTS_DIR / f"{role}.md").read_text(encoding="utf-8")
    return int(int(re.search(r"^maxTurns:\s*(\d+)", text, re.M).group(1)) * HEADROOM)


def pack(work: list[tuple[int, int]], budget: int, max_pages: int | None) -> tuple[list[list[int]], list[int]]:
    """Greedy contiguous batches of (page, turns) within `budget` turns and
    `max_pages` pages. A page over budget on its own gets its own batch and
    is reported."""
    batches, over, current, used = [], [], [], 0
    for page, turns in work:
        if current and (used + turns > budget or (max_pages and len(current) >= max_pages)):
            batches.append(current)
            current, used = [], 0
        current.append(page)
        used += turns
        if turns > budget:
            over.append(page)
    if current:
        batches.append(current)
    return batches, over


def wave_one(pages: list[dict]) -> list[int]:
    """The pages to extract and grade first: the highest-risk page of each
    risk signal present, then the rest by risk, then page order."""
    size = min(len(pages), WAVE_MAX, max(WAVE_MIN, round(WAVE_SHARE * len(pages))))
    ranked = sorted(pages, key=lambda p: (-p.get("risk", 0), p["page_number"]))
    chosen: list[int] = []
    for signal in dict.fromkeys(s for p in ranked for s in p.get("signals", [])):
        carrier = next(p["page_number"] for p in ranked if signal in p.get("signals", []))
        if carrier not in chosen and len(chosen) < size:
            chosen.append(carrier)
    for p in ranked:
        if len(chosen) >= size:
            break
        if p["page_number"] not in chosen:
            chosen.append(p["page_number"])
    return sorted(chosen)


def _wave_pages(doc: str, entry: dict, wave: int | None) -> set[int] | None:
    """Wave 1's pages when a wave applies (a PDF on attempt 0), else None."""
    if wave is None:
        return None
    if entry["input_format"] != "pdf" or entry["attempt"] != 0:
        print(f"warning: --wave applies to attempt 0 of a PDF; {doc} gets all its pages", file=sys.stderr)
        return None
    return set(wave_one(json.loads(paths.triage_json(doc).read_text(encoding="utf-8"))["pages"]))


def _context(doc: str) -> tuple[dict, dict[int, str]]:
    """(queue entry, {page: tier} for this attempt's pages)."""
    entry = json.loads(Path("runs/state.json").read_text(encoding="utf-8"))["docs"][doc]
    if entry["attempt"] == 0:
        triage = json.loads(paths.triage_json(doc).read_text(encoding="utf-8"))
        return entry, {p["page_number"]: p["tier"] for p in triage["pages"]}
    return entry, {int(n): e["tier"] for n, e in entry["escalated_pages"].items()}


def _recheck(entry: dict) -> list[int]:
    return sorted(int(n) for n, e in entry["escalated_pages"].items() if e.get("recheck_images"))


def _redo_body(entry: dict, page: int) -> bool:
    """False for a retry page whose escalation is about its images only:
    its body passed and is not extracted again."""
    return entry["escalated_pages"].get(str(page), {}).get("body", True)


def scripts_stage(doc: str, wave: int | None = None) -> dict:
    entry, tiers = _context(doc)
    first_wave = _wave_pages(doc, entry, wave)
    if first_wave is not None and wave == 2:  # rerun after an accepted patch
        tiers = {n: t for n, t in tiers.items() if n not in first_wave}
    fmt, first = entry["input_format"], entry["attempt"] == 0
    image_pages = sorted(tiers) if first else _recheck(entry)
    if fmt == "pdf":
        # A retry reruns a text body only where it is asked for explicitly
        # (state.py reopen); decide never escalates a body to text.
        text_pages = sorted(
            n for n, t in tiers.items()
            if t == "text" and (first or entry["escalated_pages"][str(n)].get("body") is True)
        )
        return {"extract_text": text_pages, "extract_images": image_pages}
    if fmt == "image":
        return {"extract_images": image_pages}
    return {"format_extract": image_pages}


def _stale(doc: str, entry: dict) -> list[int]:
    """Recheck pages whose image shard predates this attempt: the scripts
    stage, which rewrites it without descriptions, has not run yet."""
    attempts = entry.get("attempts")
    if entry["attempt"] == 0 or not attempts:
        return []
    started = datetime.fromisoformat(attempts[-1]["started_at"]).timestamp()
    return [
        n for n in _recheck(entry)
        if (shard := paths.shard_path(doc, n, "image")).exists() and shard.stat().st_mtime < started
    ]


def extract_stage(doc: str, max_pages: int | None, describe: bool = True, wave: int | None = None) -> dict:
    entry, tiers = _context(doc)
    first_wave = _wave_pages(doc, entry, wave)
    if first_wave is not None and wave == 1:
        tiers = {n: t for n, t in tiers.items() if n in first_wave}
    stale = _stale(doc, entry)
    if stale:
        print(f"warning: the image shards of pages {stale} predate this attempt; run the "
              "--stage scripts commands first, then plan --stage extract again", file=sys.stderr)
    work = []
    for page, tier in sorted(tiers.items()):
        shard = elements_lib.read_shard(paths.shard_path(doc, page, "image")) or {"elements": []}
        body_done = wave == 2 and first_wave is not None and paths.shard_path(doc, page, tier).exists()
        turns = BODY_TURNS.get(tier, 0) * _redo_body(entry, page) * (not body_done) + describe * sum(
            IMAGE_TURNS if el.get("caption") or el.get("figure_text") else UNLABELLED_IMAGE_TURNS
            for el in shard["elements"]
            if el.get("type") == "image" and not el.get("description")
        )
        if turns:
            work.append((page, turns))
    batches, over = pack(work, turn_budget("extractor"), max_pages)
    recheck = set(_recheck(entry))
    escalated = entry["escalated_pages"]
    in_work = {page for page, _ in work}
    return {
        "agent_free_pages": len(tiers) - len(work) - len(set(stale) - in_work),
        "batches": [
            {
                "pages": b,
                "tiers": {str(n): tiers[n] for n in b if _redo_body(entry, n)},
                "recheck_images": [n for n in b if n in recheck],
                **({"reasons": {str(n): escalated[str(n)]["reason"] for n in b if str(n) in escalated}} if escalated else {}),
            }
            for b in batches
        ],
        "over_budget_pages": over,
        "stale_pages": stale,
    }


def grade_stage(doc: str, max_pages: int | None, wave: int | None = None) -> dict:
    entry, tiers = _context(doc)
    if entry["input_format"] not in RENDERED_FORMATS:
        return {"text_mode": True, "batches": []}
    first_wave = _wave_pages(doc, entry, wave)
    if first_wave is not None:
        keep = (lambda n: n in first_wave) if wave == 1 else (lambda n: not paths.grade_shard_path(doc, n).exists())
        tiers = {n: t for n, t in tiers.items() if keep(n)}
    pages = elements_lib.load_doc(paths.elements_json(doc))["pages"]
    work = [
        (n, GRADE_PAGE_TURNS + GRADE_IMAGE_TURNS * sum(
            1 for el in pages.get(n, {}).get("elements", []) if el.get("type") == "image"))
        for n in sorted(tiers)
    ]
    batches, over = pack(work, turn_budget("grader"), max_pages)
    return {"text_mode": False, "batches": [{"pages": b} for b in batches], "over_budget_pages": over}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--doc", required=True)
    parser.add_argument("--stage", required=True, choices=("scripts", "extract", "grade"))
    parser.add_argument("--max-pages", type=int, help="cap on pages per batch (the old --batch-size)")
    parser.add_argument("--no-describe", action="store_true", help="images need no agent: no description, figure_text or mermaid")
    parser.add_argument("--wave", type=int, choices=(1, 2), help="attempt 0 of a PDF: 1 = the riskiest pages, 2 = the rest")
    args = parser.parse_args()
    if args.stage == "scripts":
        out = scripts_stage(args.doc, args.wave)
    elif args.stage == "extract":
        out = extract_stage(args.doc, args.max_pages, describe=not args.no_describe, wave=args.wave)
    else:
        out = grade_stage(args.doc, args.max_pages, args.wave)
    print(json.dumps(out))


if __name__ == "__main__":
    main()
