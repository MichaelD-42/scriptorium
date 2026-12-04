#!/usr/bin/env python3
"""A run-local copy of the plugin's scripts that a fixer agent may patch,
and the gate that decides whether the run uses the patch. See README.md.

    overlay.py init                                  copy the plugin to runs/overlay/{work,live}
    overlay.py root                                  print the run's scripts root
    overlay.py check --doc <d> --pages <list> --lessons <id> [<id> ...]
                                                     gate the fixer's edits in work/

The fixer edits runs/overlay/work. The run's scripts use runs/overlay/live
once it holds an accepted patch (paths.scripts_root). check never trusts
the fixer's report:

0. the plugin is unchanged; no file sits outside the copied folders;
   every protected file in work and live matches the plugin itself
   (protected: everything but extract-text, extract-images and lib/, and
   in lib/ the score, the paths, the shard reader and this gate's
   comparison); work differs from live only in the patchable code, new
   files only there or as tests/test_*.py
1. the new tests, and the existing tests that name a changed file, pass
2. the extraction eval stays at its floors (a repo checkout only)
3. a scripts rerun from work changes no page that passed its grade, other
   than the lesson's pages, here or in an earlier passed document
4. at least one lesson page changes; those pages get the new shards and
   lose their grade

Pass: work becomes live, the patch is kept as patches/<n>.diff, the lessons
become `patched`. Fail: work is reset to live, the lessons become
`patch-rejected`, and their pages escalate through `decide` as before.
"""

import argparse
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import elements as elements_lib
import grades
import lessons as lessons_lib
import paths
from shard_compare import compare, script_view

PLUGIN = Path(__file__).resolve().parents[3]
COPIED = ("tools", "lib", "tests", "agents", "examples", "commands", "pyproject.toml")
# Only what the gate's shard comparison can see: merge and assemble (and
# lib/elements.py's merge rules) change pages after the shards, unmeasured.
PATCHABLE = ("tools/extract-text/", "tools/extract-images/", "lib/")
# The score, the paths, the shard reader and this gate's own comparison.
PROTECTED_IN_PATCHABLE = ("lib/grades.py", "lib/paths.py", "lib/shard_compare.py", "lib/elements.py")
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache")


def hashes(root: Path) -> dict[str, str]:
    out = {}
    for name in COPIED:
        top = root / name
        files = (
            [top] if top.is_file() else sorted(top.rglob("*")) if top.is_dir() else []
        )
        for f in files:
            if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".pyc":
                out[f.relative_to(root).as_posix()] = hashlib.sha256(
                    f.read_bytes()
                ).hexdigest()
    return out


def _copy(src: Path, dest: Path) -> None:
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    for name in COPIED:
        if (src / name).is_dir():
            shutil.copytree(src / name, dest / name, ignore=SKIP)
        elif (src / name).is_file():
            shutil.copy2(src / name, dest / name)


def _manifest_path() -> Path:
    return paths.overlay_dir() / "manifest.json"


def _save_manifest(manifest: dict) -> None:
    tmp = _manifest_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest, indent=1), encoding="utf-8", newline="")
    os.replace(tmp, _manifest_path())


def init(plugin: Path = PLUGIN) -> str:
    """Idempotent: a run's overlay is made once and kept for the whole run,
    unless the plugin changed since (an upgrade): then it starts again from
    the new plugin, and an accepted patch is dropped (its diff stays)."""
    reset = ""
    if _manifest_path().exists():
        manifest = json.loads(_manifest_path().read_text(encoding="utf-8"))
        if manifest["plugin"] == str(plugin) and manifest["plugin_hashes"] == hashes(plugin):
            return "overlay exists"
        reset = "overlay reset, the plugin changed: "
    _copy(plugin, paths.overlay_work())
    _copy(plugin, paths.overlay_live())
    _save_manifest(
        {
            "plugin": str(plugin),
            "plugin_hashes": hashes(plugin),
            "live_hashes": hashes(plugin),
        }
    )
    return f"{reset}overlay ready: {paths.overlay_work()}"


def _patchable(rel: str) -> bool:
    return rel.startswith(PATCHABLE) and rel not in PROTECTED_IN_PATCHABLE


def _new_test(rel: str) -> bool:
    return (
        rel.startswith("tests/")
        and rel.count("/") == 1
        and Path(rel).name.startswith("test_")
    )


def _extras(root: Path, allowed: tuple[str, ...]) -> list[str]:
    """Top-level entries outside the copied folders: never hashed, and a
    conftest.py or pytest.py there would run with the gate's tests."""
    return sorted(p.name for p in root.iterdir() if p.name not in allowed)


def _edits(manifest: dict) -> tuple[list[str], list[str], str | None]:
    """(changed, added, reason the edit set is refused or None)."""
    plugin = Path(manifest["plugin"])
    now = hashes(plugin)
    moved = sorted(k for k, v in now.items() if manifest["plugin_hashes"].get(k) != v)
    moved += sorted(set(manifest["plugin_hashes"]) - set(now))
    if moved:
        return [], [], f"the plugin itself changed: {', '.join(moved)}"
    extras = _extras(paths.overlay_work(), COPIED) + [
        f"live/{x}" for x in _extras(paths.overlay_live(), (*COPIED, "ACCEPTED"))
    ]
    if extras:
        return [], [], f"files outside the copied folders: {', '.join(extras)}"
    live, work = hashes(paths.overlay_live()), hashes(paths.overlay_work())
    # Protected files must match the plugin itself in both copies: the
    # manifest and live/ sit where the fixer can write.
    tampered = {k for k, v in now.items() if not _patchable(k) for tree in (work, live) if tree.get(k) != v}
    tampered |= {k for k in live if k not in now and not _patchable(k) and not _new_test(k)}
    if tampered:
        return [], [], f"protected: {', '.join(sorted(tampered))}"
    if live != manifest["live_hashes"]:
        return [], [], "the live copy changed outside the gate"
    changed = sorted(k for k in work if k in live and work[k] != live[k])
    added = sorted(set(work) - set(live))
    deleted = sorted(set(live) - set(work))
    if deleted:
        return changed, added, f"deleted: {', '.join(deleted)}"
    bad = [k for k in changed if not _patchable(k)] + [
        k for k in added if not (_patchable(k) or _new_test(k))
    ]
    if bad:
        return changed, added, f"protected: {', '.join(bad)}"
    return changed, added, None


def _repo(plugin: Path) -> Path | None:
    repo = plugin.parents[1] if len(plugin.parents) > 1 else None
    return (
        repo if repo and (repo / "evals" / "extraction" / "run.py").exists() else None
    )


def _related(tests: Path, stems: set[str]) -> list[str]:
    """The test files that name a changed module as a whole word."""
    # shortcut: the full suite takes minutes per gate; run the tests that name a
    # changed file. Upgrade to the full suite if a patch slips through.
    if not stems:
        return []
    names = re.compile(r"\b(?:" + "|".join(map(re.escape, sorted(stems))) + r")\b")
    return [
        f.name
        for f in sorted(tests.glob("test_*.py"))
        if names.search(f.read_text(encoding="utf-8"))
    ]


def _run_tests(changed: list[str], added: list[str], plugin: Path) -> str | None:
    work = paths.overlay_work()
    new_tests = [k for k in added if _new_test(k)]
    if not new_tests:
        return "no new test: the fixer must add a test that reproduces the defect"
    stems = {Path(k).stem for k in changed + added if not k.startswith("tests/")}
    related = [f"tests/{name}" for name in _related(work / "tests", stems)]
    env = dict(os.environ)
    if repo := _repo(plugin):
        env["SCRIPTORIUM_REPO"] = str(repo)
    result = subprocess.run(
        [
            sys.executable,
            "-P",  # the cwd (work/) is not put on sys.path
            "-m",
            "pytest",
            "-q",
            "-x",  # the first failure decides
            "-p",
            "no:cacheprovider",
            "-o",
            "addopts=",
            *sorted(set(new_tests + related)),
        ],
        cwd=work,
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    if result.returncode != 0:
        tail = " | ".join(result.stdout.strip().splitlines()[-3:])
        return f"tests failed: {tail}"
    return None


def _run_eval(plugin: Path) -> tuple[str, str | None]:
    repo = _repo(plugin)
    if repo is None:
        return "skipped: installed plugin", None
    result = subprocess.run(
        [
            sys.executable,
            str(repo / "evals" / "extraction" / "run.py"),
            "--plugin",
            str(paths.overlay_work()),
        ],
        cwd=repo,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return "ran", f"extraction eval failed: {result.stderr.strip()[-300:]}"
    return "ran", None


def _sh(script: str, *args: str, cwd: Path) -> None:
    result = subprocess.run(
        [sys.executable, str(paths.overlay_work().resolve() / "tools" / script), *args],
        cwd=cwd,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"{script}: {result.stderr.strip()[-300:]}")


def rerun(doc: str, pages: list[int], entry: dict) -> Path:
    """Run the extraction scripts from work on `pages` in a scratch folder
    (triage.json and toc.json copied, triage not run again: a triage patch
    is refused anyway). Returns the scratch shards folder."""
    scratch = (paths.overlay_dir() / "scratch" / doc).resolve()
    shutil.rmtree(scratch, ignore_errors=True)
    (scratch / "input").mkdir(parents=True)
    source = paths.input_file(doc)
    shutil.copy2(source, scratch / "input" / source.name)
    for name in ("triage.json", "toc.json"):
        if (paths.work_dir(doc) / name).exists():
            (scratch / "work" / doc).mkdir(parents=True, exist_ok=True)
            shutil.copy2(paths.work_dir(doc) / name, scratch / "work" / doc / name)
    triage = json.loads(paths.triage_json(doc).read_text(encoding="utf-8"))
    tiers = {p["page_number"]: p["tier"] for p in triage["pages"]}
    text = [n for n in pages if tiers.get(n) == "text"]
    if text:
        _sh(
            "extract-text/scripts/extract_text.py",
            "--doc",
            doc,
            "--pages",
            ",".join(map(str, text)),
            "--body-size",
            str(triage["body_size"]),
            cwd=scratch,
        )
    lang = ["--ocr-lang", entry["lang_flag"]] if entry.get("lang_flag") else []
    lang += (
        ["--tessdata-dir", entry["tessdata_prefix"]]
        if entry.get("tessdata_prefix")
        else []
    )
    _sh(
        "extract-images/scripts/extract_images.py",
        "--doc",
        doc,
        "--pages",
        ",".join(map(str, pages)),
        *lang,
        cwd=scratch,
    )
    return scratch / "work" / doc / "shards"


def _passed_pages(doc: str) -> list[int]:
    out = []
    for f in paths.grade_shards_dir(doc).glob("page*.json"):
        shard = json.loads(f.read_text(encoding="utf-8"))
        if not set(shard.get("issues", [])) & grades.BLOCKING_ISSUES:
            out.append(shard["page_number"])
    return sorted(out)


def _regressions(
    doc: str, lesson_pages: list[int], docs: dict
) -> tuple[str | None, Path]:
    """Gate step 3, plus the lesson pages' rerun (step 4) in the same scratch run."""
    pages = sorted(set(_passed_pages(doc)) | set(lesson_pages))
    new = rerun(doc, pages, docs[doc])
    changed, _ = compare(paths.shards_dir(doc), new, pages)
    if bad := [n for n in changed if n not in lesson_pages]:
        return f"{doc}: page {', page '.join(map(str, bad))} passed and changed", new
    # shortcut: earlier documents are checked when they are PDFs; the other
    # formats' extract scripts sit outside the patchable folders except lib/.
    for other, entry in docs.items():
        if (
            other == doc
            or entry.get("status") != "passed"
            or entry.get("input_format") != "pdf"
        ):
            continue
        triage = json.loads(paths.triage_json(other).read_text(encoding="utf-8"))
        every = [p["page_number"] for p in triage["pages"]]
        moved, _ = compare(paths.shards_dir(other), rerun(other, every, entry), every)
        if moved:
            return (
                f"{other}: page {', page '.join(map(str, moved))} passed and changed",
                new,
            )
    return None, new


def _diff(changed: list[str], added: list[str]) -> str:
    live, work, out = paths.overlay_live(), paths.overlay_work(), []
    for rel in changed + added:
        old = (
            (live / rel).read_text(encoding="utf-8").splitlines(keepends=True)
            if rel in changed
            else []
        )
        new = (work / rel).read_text(encoding="utf-8").splitlines(keepends=True)
        out += difflib.unified_diff(old, new, f"a/{rel}", f"b/{rel}")
    return "".join(out)


def _status(doc: str, lesson_ids: list[str], status: str) -> None:
    for lesson_id in lesson_ids:
        lessons_lib.cmd_add(
            argparse.Namespace(
                batch=f"fixer-{doc}",
                doc=doc,
                tag="dropped_text",
                pattern="",
                action="",
                check="",
                pages="",
                tier="text",
                source="fixer",
                status=status,
                lesson_id=lesson_id,
            )
        )


def _install(doc: str, pages: list[int], new: Path) -> None:
    """The changed lesson pages get the patched scripts' shards; their old
    grade no longer applies. An image shard is replaced only when its script
    fields changed, so an unchanged page keeps its descriptions."""
    for n in pages:
        text = new / f"page{n}.text.json"
        if text.exists():
            shutil.copy2(text, paths.shard_path(doc, n, "text"))
        image = elements_lib.read_shard(new / f"page{n}.image.json")
        if image is not None and (
            script_view(
                elements_lib.read_shard(paths.shard_path(doc, n, "image")), image
            )
            != image
        ):
            shutil.copy2(new / f"page{n}.image.json", paths.shard_path(doc, n, "image"))
            # The new shard's crops were written under the scratch folder.
            assets = new.parents[2] / "output" / doc
            for el in image.get("elements", []):
                if el.get("asset") and (assets / el["asset"]).exists():
                    (paths.output_dir(doc) / el["asset"]).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(assets / el["asset"], paths.output_dir(doc) / el["asset"])
        paths.grade_shard_path(doc, n).unlink(missing_ok=True)


def check(doc: str, lesson_pages: list[int], lesson_ids: list[str]) -> dict:
    result = {
        "accepted": False,
        "reason": "",
        "changed_lesson_pages": [],
        "eval": "not run",
    }
    try:
        manifest, changed, added, new, reason = _decide(doc, lesson_pages, result)
    except Exception as e:  # a crashed gate rejects, so the lessons get a status
        reason = f"gate crashed: {type(e).__name__}: {e}"
    if reason is not None:
        if paths.overlay_live().is_dir():
            _copy(paths.overlay_live(), paths.overlay_work())
        _status(doc, lesson_ids, "patch-rejected")
        return {**result, "reason": reason}
    paths.patches_dir().mkdir(parents=True, exist_ok=True)
    number = len(list(paths.patches_dir().glob("*.diff"))) + 1
    (paths.patches_dir() / f"{number}.diff").write_text(
        _diff(changed, added), encoding="utf-8", newline=""
    )
    _copy(paths.overlay_work(), paths.overlay_live())
    (paths.overlay_live() / "ACCEPTED").write_text(
        f"{number}\n", encoding="utf-8", newline=""
    )
    _save_manifest({**manifest, "live_hashes": hashes(paths.overlay_live())})
    _install(doc, result["changed_lesson_pages"], new)
    _status(doc, lesson_ids, "patched")
    result = {**result, "accepted": True, "reason": f"patch {number} accepted"}
    # The report shows whether the eval ran for this patch.
    (paths.patches_dir() / f"{number}.json").write_text(
        json.dumps({"doc": doc, "lessons": lesson_ids, **result}), encoding="utf-8", newline=""
    )
    return result


def _decide(doc: str, lesson_pages: list[int], result: dict):
    """Gate steps 0 to 4: (manifest, changed, added, new shards, reason or None)."""
    manifest = json.loads(_manifest_path().read_text(encoding="utf-8"))
    plugin = Path(manifest["plugin"])
    changed, added, reason = _edits(manifest)
    if reason is None and not changed and not added:
        reason = "no change"
    if reason is None:
        reason = _run_tests(changed, added, plugin)
    if reason is None:
        result["eval"], reason = _run_eval(plugin)
    new = None
    if reason is None:
        docs = json.loads(Path("runs/state.json").read_text(encoding="utf-8"))["docs"]
        try:
            reason, new = _regressions(doc, lesson_pages, docs)
        except RuntimeError as e:
            reason = f"scripts rerun failed: {e}"
    if reason is None:
        moved, _ = compare(paths.shards_dir(doc), new, lesson_pages)
        result["changed_lesson_pages"] = moved
        if not moved:
            reason = "the patch changed no lesson page"
    return manifest, changed, added, new, reason


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser(
        "init",
        help="copy the plugin's scripts to runs/overlay/{work,live} (once per run)",
    )
    p.add_argument(
        "--plugin",
        type=Path,
        default=PLUGIN,
        help="the plugin root to copy (default: this script's)",
    )
    sub.add_parser("root", help="print the run's scripts root: the plugin, or runs/overlay/live once a patch is accepted")
    p = sub.add_parser("check", help="gate the fixer's edits in runs/overlay/work")
    p.add_argument("--doc", required=True)
    p.add_argument("--pages", required=True, help="the lessons' pages, comma-separated")
    p.add_argument(
        "--lessons",
        required=True,
        nargs="+",
        help="the lesson ids the fixer worked on (a doc name, so an id, may hold a comma)",
    )
    args = parser.parse_args()
    if args.cmd == "init":
        print(init(args.plugin))
    elif args.cmd == "root":
        print(paths.scripts_root(PLUGIN).resolve())
    else:
        pages = [int(p) for p in args.pages.split(",") if p.strip()]
        print(
            json.dumps(
                check(args.doc, pages, args.lessons)
            )
        )


if __name__ == "__main__":
    main()
