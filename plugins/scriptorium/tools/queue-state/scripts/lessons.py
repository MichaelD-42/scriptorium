#!/usr/bin/env python3
"""Run-scoped lessons: a defect a grader, extractor or fixer found, written
once so every later agent in the run checks for it. See README.md.

    lessons.py add --batch <id> --doc <d> --tag <rubric tag> --pattern <text>
               --action <text> --check <text> --pages <list> --tier <tier>
               --source grader|extractor|fixer
    lessons.py add --batch <id> --doc <d> ... --lesson-id <id> --status patched|patch-rejected
    lessons.py merge          write runs/lessons/lessons.md, one stdout line per lesson
    lessons.py fixer --doc <d>  whether this document's fixer is due, and for which lessons

Shards, not a shared file: each agent writes only runs/lessons/<batch>.json.
A lesson's id is `<batch>.<n>`, unique without any coordination between
agents. A status change is a record in the writer's own shard, never an edit
of another agent's. Lessons may quote the document, so they stay in runs/.
"""

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
import grades
import paths

STATUSES = ("open", "patched", "patch-rejected")
FIXER_MIN_PAGES = 3  # a defect on fewer pages is cheaper to send to vision


def _pages(text: str) -> list[int]:
    return sorted({int(p) for p in text.split(",") if p.strip()})


def _shard_path(batch: str) -> Path:
    return paths.lessons_dir() / f"{batch}.json"


def _read(path: Path) -> dict:
    return (
        json.loads(path.read_text(encoding="utf-8"))
        if path.exists()
        else {"lessons": [], "updates": []}
    )


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8", newline="")
    os.replace(tmp, path)


def load() -> list[dict]:
    """Every lesson of the run, its status after every update record."""
    found, updates = [], {}
    for path in sorted(paths.lessons_dir().glob("*.json")):
        data = _read(path)
        found += data.get("lessons", [])
        updates.update({u["lesson_id"]: u["status"] for u in data.get("updates", [])})
    return [
        {**lesson, "status": updates.get(lesson["id"], lesson["status"])}
        for lesson in found
    ]


def cmd_add(args) -> None:
    if args.tag not in grades.ISSUES:
        print(
            f"error: {args.tag!r} is not a rubric tag ({', '.join(sorted(grades.ISSUES))})",
            file=sys.stderr,
        )
        sys.exit(1)
    path = _shard_path(args.batch)
    data = _read(path)
    data.setdefault("updates", [])
    if args.lesson_id:
        if args.status not in ("patched", "patch-rejected"):
            print(
                "error: --lesson-id needs --status patched or patch-rejected",
                file=sys.stderr,
            )
            sys.exit(1)
        data["updates"].append(
            {"lesson_id": args.lesson_id, "doc": args.doc, "status": args.status}
        )
    else:
        data["lessons"].append(
            {
                "id": f"{args.batch}.{len(data['lessons']) + 1}",
                "doc": args.doc,
                "tag": args.tag,
                "pattern": args.pattern,
                "action": args.action,
                "check": args.check,
                "pages": _pages(args.pages),
                "tier": args.tier,
                "source": args.source,
                "status": args.status or "open",
            }
        )
    _write(path, data)
    print(args.lesson_id or data["lessons"][-1]["id"])


def render(found: list[dict]) -> str:
    out = [
        "# Lessons of this run",
        "",
        "A lesson never excuses a defect: where its pattern shows, check the page for it and tag it as usual.",
        "",
    ]
    for doc in dict.fromkeys(lesson["doc"] for lesson in found):
        out += [f"## {doc}", ""]
        for lesson in (x for x in found if x["doc"] == doc):
            out += [
                f"### {lesson['id']}: {lesson['tag']} ({lesson['status']})",
                "",
                f"- pattern: {lesson['pattern']}",
                f"- action (extractor): {lesson['action']}",
                f"- check (grader): {lesson['check']}",
                f"- pages: {', '.join(map(str, lesson['pages']))} (tier {lesson['tier']}, from the {lesson['source']})",
                "",
            ]
    return "\n".join(out)


def cmd_merge(args) -> None:
    found = load()
    path = paths.lessons_md()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(render(found), encoding="utf-8", newline="")
    os.replace(tmp, path)
    for lesson in found:
        print(
            f"{lesson['id']} {lesson['doc']} {lesson['tag']} pages={len(lesson['pages'])} {lesson['status']}"
        )
    # Same doc, same tag, shared pages: maybe one defect. The fixer decides;
    # a script keeps both.
    for i, a in enumerate(found):
        for b in found[i + 1 :]:
            if (a["doc"], a["tag"]) == (b["doc"], b["tag"]) and set(a["pages"]) & set(
                b["pages"]
            ):
                print(f"candidates: {a['id']} {b['id']}")


def fixer_due(doc: str) -> dict:
    """Run the fixer when the open lessons of `doc` with one tag span
    FIXER_MIN_PAGES pages or more and one of them is at tier text (a script
    made its body). At most once per document: a fixer shard for it means
    it already ran."""
    none = {"run": False, "lessons": [], "pages": []}
    if _shard_path(f"fixer-{doc}").exists():
        return none
    tiers = {
        p["page_number"]: p["tier"]
        for p in json.loads(paths.triage_json(doc).read_text(encoding="utf-8"))["pages"]
    }
    # Parallel grader batches each write their own lesson for one defect, so
    # a tag's pages are counted across the document's open lessons.
    by_tag: dict[str, list[dict]] = {}
    for lesson in load():
        if lesson["doc"] == doc and lesson["status"] == "open":
            by_tag.setdefault(lesson["tag"], []).append(lesson)
    due = []
    for group in by_tag.values():
        pages = {n for lesson in group for n in lesson["pages"]}
        if len(pages) >= FIXER_MIN_PAGES and any(tiers.get(n) == "text" for n in pages):
            due += group
    if not due:
        return none
    return {
        "run": True,
        "lessons": sorted(x["id"] for x in due),
        "pages": sorted({n for x in due for n in x["pages"]}),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser(
        "add", help="write one lesson (or a status update) to this batch's own shard"
    )
    p.add_argument(
        "--batch", required=True, help="this agent's batch id, e.g. <doc>-g0-p12"
    )
    p.add_argument("--doc", required=True)
    p.add_argument("--tag", required=True, help="a rubric tag (rubric.md)")
    p.add_argument(
        "--pattern", default="", help="how to recognise the defect on a page"
    )
    p.add_argument("--action", default="", help="what an extractor does about it")
    p.add_argument("--check", default="", help="what a grader checks")
    p.add_argument("--pages", default="", help="comma-separated page numbers")
    p.add_argument("--tier", default="text", choices=("text", "ocr", "vision"))
    p.add_argument("--source", required=True, choices=("grader", "extractor", "fixer"))
    p.add_argument("--status", choices=STATUSES)
    p.add_argument(
        "--lesson-id",
        dest="lesson_id",
        help="update this lesson's status instead of adding one",
    )
    p.set_defaults(func=cmd_add)
    p = sub.add_parser(
        "merge", help="write lessons.md; one line per lesson, plus overlap candidates"
    )
    p.set_defaults(func=cmd_merge)
    p = sub.add_parser("fixer", help="whether this document's fixer is due")
    p.add_argument("--doc", required=True)
    p.set_defaults(func=lambda a: print(json.dumps(fixer_due(a.doc))))
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
