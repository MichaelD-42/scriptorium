#!/usr/bin/env python3
"""The extraction queue, runs/state.json, and the pass / retry /
needs-human decision after each grade. See README.md.

Deterministic: the orchestrator runs these subcommands and acts on their
compact stdout instead of editing state.json or applying the escalation
rules by hand.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
import elements as elements_lib  # noqa: E402
import grades  # noqa: E402
import paths  # noqa: E402

STATE_PATH = Path("runs") / "state.json"
OPEN_STATUSES = ("pending", "retrying")
# One rung up the body-tier ladder per format; a tier with no entry is the top.
NEXT_TIER = {
    # text skips ocr: tesseract writes only paragraphs, so a page with a good
    # text layer would lose its tables and headings.
    "pdf": {"text": "vision", "ocr": "vision"},
    "pptx": {"text": "vision"},  # no ocr rung: pptx is digital-native, vision reads the rendered slide
    "image": {"ocr": "vision"},
}
TIER_ORDER = ("text", "ocr", "vision")
# Deterministic extraction, no rendered page: a content defect cannot be retried.
DIGITAL_NATIVE = ("docx", "xlsx", "html")
NEEDS_HUMAN_GATES = ("furniture_absent", "toc_headings_match")
# Gates whose failure loses no content: headings that disagree with the
# TOC (a heading that vanished is the graders' dropped_text), and page
# furniture left in (text added, none lost). No tier changes either, so
# auto_accept may accept a document they fail.
NO_LOSS_GATES = frozenset(NEEDS_HUMAN_GATES)


def load_state() -> dict:
    if not STATE_PATH.exists():
        return {"docs": {}}
    return json.loads(STATE_PATH.read_text(encoding="utf-8"))


def save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8", newline="")
    os.replace(tmp, STATE_PATH)  # an interrupted write never leaves a half-written queue


def decide(entry: dict, report: dict, tiers: dict[int, str], max_attempts: int) -> dict:
    """The queue entry after a grade. `report` is grade-report.json,
    `tiers` each page's body tier as extracted (elements.json)."""
    entry = {**entry, "escalated_pages": {}}
    entry.pop("reason", None)
    entry.pop("accepted", None)
    if report.get("warnings"):
        entry["warnings"] = report["warnings"]
    if report["overall_passed"]:
        entry["status"] = "passed"
        return entry

    entry["attempt"] += 1
    fmt = entry["input_format"]
    escalations: dict[int, dict] = {}
    human: list[str] = []
    unretryable: list[str] = []

    def escalate(page: int, tier: str, recheck: bool, reason: str, body: bool = True) -> None:
        """`body`: the page's body is redone at `tier`; False when only its images are."""
        old = escalations.get(page)
        if old:
            tier = max(tier, old["tier"], key=TIER_ORDER.index)  # never back down to a tier that failed
            reason = f"{old['reason']}; {reason}"
            recheck = recheck or old["recheck_images"]
            body = body or old["body"]
        escalations[page] = {"tier": tier, "recheck_images": recheck, "body": body, "reason": reason}

    for check in report["gates"]["checks"]:
        if check["passed"]:
            continue
        if check["name"] in NEEDS_HUMAN_GATES:
            human.append(f"{check['name']}: {check['detail']}")
        elif check["name"] == "figures_complete":
            for page in check.get("pages", []):
                escalate(page, tiers.get(page, "text"), True, check["detail"], body=False)
        elif check["name"] in ("ocr_confidence_floor", "text_layer_coverage") and check.get("pages"):
            for page in check["pages"]:
                escalate(page, "vision", False, check["detail"])
        else:
            unretryable.append(f"{check['name']}: {check['detail']}")

    for shard in report["rubric_verdict"]["per_page"]:
        issues = set(shard.get("issues", []))
        if not issues:
            continue
        page, tier = shard["page_number"], tiers.get(shard["page_number"], "text")
        reason = shard.get("reason") or ", ".join(sorted(issues))
        if issues & grades.JOIN_ISSUES:
            human.append(f"page {page}: {reason} (page-break joins are a script rule; no tier changes them)")
        elif issues & grades.CONTENT_ISSUES:
            next_tier = NEXT_TIER.get(fmt, {}).get(tier)
            if fmt in DIGITAL_NATIVE:
                human.append(f"page {page}: {reason} (digital-native extraction is deterministic)")
            elif next_tier is None:
                human.append(f"page {page}: {reason} (already at tier {tier})")
            else:
                escalate(page, next_tier, bool(issues & grades.IMAGE_ISSUES), reason)
        elif fmt in DIGITAL_NATIVE and "missing_image" in issues:
            human.append(f"page {page}: {reason} (digital-native image extraction is deterministic)")
        else:
            escalate(page, tier, True, reason, body=False)

    failed_gates = [c["name"] for c in report["gates"]["checks"] if not c["passed"]]
    human += unretryable  # a retry re-extracts pages; it cannot fix a document-level gate
    attempts = entry["attempt"] - entry.get("attempt_base", 0)  # a reopen starts the count again
    if escalations and attempts < max_attempts:
        # Retry the pages first; the human items come back from the next
        # grade (gates rerun, unescalated pages keep their grade shards).
        entry["status"] = "retrying"
        entry["escalated_pages"] = {str(p): escalations[p] for p in sorted(escalations)}
        if human:
            entry["reason"] = "; ".join(human)
    elif human:
        entry["status"], entry["reason"] = "needs-human", "; ".join(human)
    elif attempts >= max_attempts:
        entry["status"], entry["reason"] = "needs-human", f"still failing after {attempts} attempts"
    else:
        entry["status"] = "needs-human"
        entry["reason"] = "rubric failed without page-level issues to retry"
    if entry["status"] == "needs-human" and set(failed_gates) <= NO_LOSS_GATES:
        accepted = auto_accept(report, failed_gates)
        if accepted:
            entry["status"], entry["accepted"] = "passed", {**accepted, "defects": entry.pop("reason")}
    return entry


def auto_accept(report: dict, failed_gates: list[str] | None = None) -> dict | None:
    """A needs-human document scriptorium accepts as is, since no retry is
    left that could change it: the score at or above the threshold, and
    every page with issues either marked `image_only` by its grader or
    tagged only with grades.NO_LOSS_ISSUES (duplicates, misplacement, a
    page-break split, a caption), never `missing_image`. Returns the
    decision record, or None: then a person decides. `failed_gates` are
    the gates that failed, all in NO_LOSS_GATES (the caller checks that);
    a document with no flawed page is accepted on them alone."""
    verdict = report["rubric_verdict"]
    score, threshold = verdict.get("score"), verdict.get("threshold")
    flawed = [p for p in verdict["per_page"] if p.get("issues")]
    if score is None or threshold is None or score < threshold or not (flawed or failed_gates):
        return None
    def no_loss(page: dict) -> bool:
        issues = set(page["issues"])
        return "missing_image" not in issues and (page.get("image_only") or issues <= grades.NO_LOSS_ISSUES)

    if not all(no_loss(p) for p in flawed):
        return None
    gates_note = f"; failed gates that lose no content and no tier changes: {', '.join(failed_gates)}" if failed_gates else ""
    return {
        "by": "scriptorium",
        "decision": "accept as is",
        "reason": "no retry left can change the result, and the defects left lose no content "
                  "(text shown twice, an element in the wrong place, a page-break split, an image's "
                  "caption or description); the score meets the threshold" + gates_note,
        "pages": [p["page_number"] for p in flawed],
    }


def page_tiers(doc: str) -> dict[int, str]:
    """Each page's body tier as extracted; triage's tier for a page with no
    merged body yet."""
    tiers = {}
    triage_path = paths.triage_json(doc)
    if triage_path.exists():
        tiers = {p["page_number"]: p["tier"] for p in json.loads(triage_path.read_text(encoding="utf-8"))["pages"]}
    for n, page in elements_lib.load_doc(paths.elements_json(doc))["pages"].items():
        tiers[n] = page["tier"]
    return tiers


def cmd_init(args) -> None:
    try:
        Path("input").mkdir(exist_ok=True)
    except OSError as e:
        print(f"error: cannot create input/: {e}", file=sys.stderr)
        sys.exit(1)
    state = load_state()
    if not any(e["status"] in OPEN_STATUSES for e in state["docs"].values()):
        # No open document: a new run starts, and lessons and the overlay are
        # run-scoped. The accepted patches stay for a person to port.
        shutil.rmtree(paths.lessons_dir(), ignore_errors=True)
        for name in ("work", "live", "scratch", "manifest.json"):
            target = paths.overlay_dir() / name
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink(missing_ok=True)
    for path in sorted(Path("input").iterdir()):
        # Split the name ourselves: Python 3.14's pathlib gives "..pdf" no
        # suffix, which would skip it silently instead of warning below.
        doc, _, ext = path.name.rpartition(".")
        if ext.lower() not in paths.SUPPORTED_INPUT_EXTS:
            continue
        if doc in ("", ".", ".."):  # work/<doc> would be work/ or the project root, and init deletes it
            print(f"warning: {path} skipped; not a usable document name", file=sys.stderr)
            continue
        chosen = paths.input_file(doc)
        # The scripts read paths.input_file's pick, so the queue must too;
        # samefile, not ==, since macOS finds Report.pdf for Report.PDF.
        if chosen is None or not chosen.samefile(path):
            print(f"warning: {path} skipped; the scripts read {chosen} for '{doc}'", file=sys.stderr)
            continue
        with path.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        entry = state["docs"].get(doc)
        if entry and entry.get("input_sha256", digest) == digest:
            entry["input_sha256"] = digest  # an entry from before 0.5.1 keeps its status
            if entry["format"] != args.format:
                if entry["status"] in OPEN_STATUSES:
                    entry["format"] = args.format
                else:  # re-queuing would redo all extraction; the merged elements are enough
                    print(
                        f"warning: {doc} is {entry['status']} as {entry['format']}; --format {args.format} "
                        f"does not re-queue it. To re-render: assemble.py --doc {doc} --format {args.format}",
                        file=sys.stderr,
                    )
            continue
        # New or changed input: old ocr/vision shards would outrank the new
        # extraction at merge time, so the document starts from nothing.
        shutil.rmtree(paths.work_dir(doc), ignore_errors=True)
        shutil.rmtree(paths.output_dir(doc), ignore_errors=True)
        paths.output_zip(doc).unlink(missing_ok=True)
        state["docs"][doc] = {
            "status": "pending", "attempt": 0, "input_sha256": digest,
            "input_format": paths.detect_input_format(doc),
            "format": args.format, "escalated_pages": {}, "lang_flag": None, "tessdata_prefix": None,
        }
    save_state(state)
    print(json.dumps(summary(state)))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def session_cost() -> float | None:
    """This Claude Code session's cost so far in USD, orchestrator and
    subagents, from ccusage; None without ccusage or a session id."""
    session, ccusage = os.environ.get("CLAUDE_CODE_SESSION_ID"), shutil.which("ccusage")
    if not (session and ccusage):
        return None
    try:
        result = subprocess.run([ccusage, "session", "--id", session, "--json"], capture_output=True, text=True, timeout=60)
        return float(json.loads(result.stdout)["totalCost"])
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        return None


def _open_attempt(entry: dict) -> None:
    entry.setdefault("attempts", []).append({
        "attempt": entry["attempt"], "started_at": _now(),
        "session_id": os.environ.get("CLAUDE_CODE_SESSION_ID"), "cost_at_start": session_cost(),
    })


def _close_attempt(entry: dict, **fields) -> None:
    """Finish the open attempt record that `next` or a retry started
    (report.py's timing and cost)."""
    if entry.get("attempts") and "finished_at" not in entry["attempts"][-1]:
        attempt = entry["attempts"][-1]
        start, end = attempt.get("cost_at_start"), session_cost()
        # Another session's total says nothing about this one's spend.
        same_session = attempt.get("session_id") == os.environ.get("CLAUDE_CODE_SESSION_ID")
        cost = round(end - start, 4) if None not in (start, end) and same_session else None
        attempt.update(finished_at=_now(), cost_usd=cost, **fields)


def cmd_next(args) -> None:
    state = load_state()
    docs = state["docs"]
    names = [args.doc] if args.doc else list(docs)
    doc = next((n for n in names if docs.get(n, {}).get("status") in OPEN_STATUSES), "")
    if doc:  # picking a document starts its attempt; asking again starts nothing new
        attempts = docs[doc].get("attempts")
        if not attempts or "finished_at" in attempts[-1]:
            _open_attempt(docs[doc])
            save_state(state)
    print(doc)


def cmd_reject(args) -> None:
    state = load_state()
    entry = state["docs"][args.doc]
    entry.update(status="needs-human", reason=args.reason)
    _close_attempt(entry, status="needs-human")
    save_state(state)


def cmd_set(args) -> None:
    state = load_state()
    state["docs"][args.doc].update(lang_flag=args.lang_flag, tessdata_prefix=args.tessdata_prefix)
    save_state(state)


def cmd_decide(args) -> None:
    report_path = paths.grade_report_json(args.doc)
    if not report_path.exists():
        print(f"error: {report_path} not found — run merge_grades.py first", file=sys.stderr)
        sys.exit(1)
    state = load_state()
    report = json.loads(report_path.read_text(encoding="utf-8"))
    entry = decide(state["docs"][args.doc], report, page_tiers(args.doc), args.max_attempts)
    if entry["status"] == "needs-human":
        entry["grade_report"] = str(report_path)
    escalated = {"escalated_pages": entry["escalated_pages"]} if entry["escalated_pages"] else {}
    _close_attempt(entry, status=entry["status"], score=report["rubric_verdict"].get("score"), **escalated)
    if entry["status"] == "retrying":  # the orchestrator loops back to extraction without `next`
        _open_attempt(entry)
        # merge_grades.py must see these pages as ungraded until a grader rewrites them.
        for page in entry["escalated_pages"]:
            paths.grade_shard_path(args.doc, int(page)).unlink(missing_ok=True)
    state["docs"][args.doc] = entry
    save_state(state)
    out = {k: entry[k] for k in ("status", "attempt", "reason", "escalated_pages") if k in entry}
    out["warnings"] = len(entry.get("warnings", []))
    print(json.dumps({"doc": args.doc, **out}, indent=2))


def cmd_reopen(args) -> None:
    """Send pages of a passed or needs-human document back through the
    loop. Each page keeps its merged tier unless --tier names one; a lower
    --tier deletes the page's higher body shards, so paid vision work is
    only dropped on request. The attempt counter goes on (cost history),
    and max-attempts counts from here."""
    state = load_state()
    entry = state["docs"].get(args.doc)
    if not entry or entry["status"] not in ("passed", "needs-human"):
        print(f"error: {args.doc} is {entry and entry['status']}; reopen takes a passed or needs-human document",
              file=sys.stderr)
        sys.exit(1)
    pages = [int(p) for p in args.pages.split(",") if p.strip()]
    tiers = page_tiers(args.doc)
    missing = [n for n in pages
               if not any(paths.shard_path(args.doc, n, t).exists() for t in elements_lib.BODY_KINDS_BY_PRIORITY)]
    if missing:
        print(f"error: pages {missing} have no body shard to reopen", file=sys.stderr)
        sys.exit(1)
    escalated = {}
    for n in pages:
        tier = args.tier or tiers.get(n, "text")
        if args.tier and TIER_ORDER.index(args.tier) < TIER_ORDER.index(tiers.get(n, "text")):
            for higher in TIER_ORDER[TIER_ORDER.index(args.tier) + 1:]:
                paths.shard_path(args.doc, n, higher).unlink(missing_ok=True)
        paths.grade_shard_path(args.doc, n).unlink(missing_ok=True)
        escalated[str(n)] = {"tier": tier, "recheck_images": True, "body": True, "reason": "reopened"}
    _close_attempt(entry, status=entry["status"])
    entry.pop("reason", None)
    entry.pop("accepted", None)
    entry.update(status="retrying", attempt_base=entry["attempt"], attempt=entry["attempt"] + 1,
                 escalated_pages=escalated)
    _open_attempt(entry)
    save_state(state)
    print(json.dumps({"doc": args.doc, **{k: entry[k] for k in ("status", "attempt", "escalated_pages")}}))


def summary(state: dict) -> dict:
    counts: dict[str, int] = {}
    for entry in state["docs"].values():
        counts[entry["status"]] = counts.get(entry["status"], 0) + 1
    return {
        "counts": counts,
        "needs_human": {n: e.get("reason") for n, e in state["docs"].items() if e["status"] == "needs-human"},
        "accepted": {n: e["accepted"] for n, e in state["docs"].items() if e.get("accepted")},
        "warnings": {n: len(e["warnings"]) for n, e in state["docs"].items() if e.get("warnings")},
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init", help="create the queue file, add every new input/ file as pending")
    p.add_argument("--format", default="md")
    p.set_defaults(func=cmd_init)
    p = sub.add_parser("next", help="print the next pending/retrying doc, empty if none")
    p.add_argument("--doc")
    p.set_defaults(func=cmd_next)
    p = sub.add_parser("reject", help="needs-human with a reason (e.g. triage's error line)")
    p.add_argument("--doc", required=True)
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_reject)
    p = sub.add_parser("set-lang", help="record ensure_language.py's result")
    p.add_argument("--doc", required=True)
    p.add_argument("--lang-flag", required=True)
    p.add_argument("--tessdata-prefix")
    p.set_defaults(func=cmd_set)
    p = sub.add_parser("decide", help="apply grade-report.json: passed / retrying / needs-human")
    p.add_argument("--doc", required=True)
    p.add_argument("--max-attempts", type=int, default=3)
    p.set_defaults(func=cmd_decide)
    p = sub.add_parser("reopen", help="send pages of a passed or needs-human document back through the loop")
    p.add_argument("--doc", required=True)
    p.add_argument("--pages", required=True, help="comma-separated page numbers")
    p.add_argument("--tier", choices=TIER_ORDER, help="redo the body at this tier; a lower tier deletes higher body shards")
    p.set_defaults(func=cmd_reopen)
    p = sub.add_parser("summary", help="status counts, needs-human reasons, warning counts")
    p.set_defaults(func=lambda a: print(json.dumps(summary(load_state()), indent=2)))
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
