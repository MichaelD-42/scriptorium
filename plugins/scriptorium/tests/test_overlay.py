"""queue-state overlay.py: a run-local copy of the plugin that a fixer agent
patches, and the gate that decides, without trusting the agent, whether
the run uses the patch.

The tests copy the real plugin's scripts into tmp as a stand-in plugin, so
nothing here can edit the real one, and run the gate on the synthetic
sample.pdf."""

import json
import shutil

import paths
import pytest
from conftest import EXAMPLES_ROOT, PLUGIN_ROOT, load_script, run_script

overlay = load_script("queue-state/scripts/overlay.py", "queue_overlay")
COPIED = ("tools", "lib", "agents", "examples", "commands", "pyproject.toml")


@pytest.fixture
def plugin(tmp_path):
    """A stand-in plugin: the real scripts and a one-file tests folder."""
    root = tmp_path / "plugin"
    for name in COPIED:
        src = PLUGIN_ROOT / name
        if src.is_dir():
            shutil.copytree(
                src, root / name, ignore=shutil.ignore_patterns("__pycache__")
            )
        else:
            shutil.copy(src, root / name)
    (root / "tests").mkdir()
    (root / "tests" / "conftest.py").write_text("", encoding="utf-8")
    (root / "tests" / "test_existing.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8"
    )
    return root


@pytest.fixture
def project(tmp_project, plugin):
    """sample.pdf triaged and extracted by the scripts, every page graded
    as passed except page 2, and the overlay initialized."""
    doc = "sample"
    shutil.copyfile(EXAMPLES_ROOT / "sample.pdf", tmp_project / "input" / "sample.pdf")
    run = lambda rel, *a: run_script(rel, *a, cwd=tmp_project)
    assert run("pdf-triage/scripts/triage.py", "--doc", doc).returncode == 0
    triage = json.loads(paths.triage_json(doc).read_text())
    pages = [p["page_number"] for p in triage["pages"]]
    csv = ",".join(map(str, pages))
    assert (
        run(
            "extract-text/scripts/extract_text.py",
            "--doc",
            doc,
            "--pages",
            ",".join(str(p["page_number"]) for p in triage["pages"] if p["tier"] == "text"),
            "--body-size",
            str(triage["body_size"]),
        ).returncode
        == 0
    )
    assert (
        run(
            "extract-images/scripts/extract_images.py", "--doc", doc, "--pages", csv
        ).returncode
        == 0
    )
    for n in pages:
        shard = {
            "page_number": n,
            "score": 1.0 if n != 2 else 0.7,
            "issues": [] if n != 2 else ["wrong_heading_level"],
        }
        paths.grade_shard_path(doc, n).parent.mkdir(parents=True, exist_ok=True)
        paths.grade_shard_path(doc, n).write_text(json.dumps(shard))
    state = {
        "docs": {
            doc: {
                "status": "pending",
                "attempt": 0,
                "input_format": "pdf",
                "format": "md",
                "escalated_pages": {},
                "lang_flag": None,
            }
        }
    }
    (tmp_project / "runs" / "state.json").write_text(json.dumps(state))
    overlay.init(plugin)
    return doc, pages


def _check(doc, pages="2", lessons="g1.1"):
    return overlay.check(doc, [int(p) for p in pages.split(",")], lessons.split(","))


def _edit(rel, old, new):
    path = paths.overlay_work() / rel
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


# A patch that changes page 2's text shard only: it renames the paragraph
# element type of headings on page 2. Crude, but it is a real script edit.
PAGE2_PATCH = (
    "tools/extract-text/scripts/extract_text.py",
    '    print(f"extracted text for pages {page_numbers}")',
    ('    _p2 = paths.shard_path(args.doc, 2, "text")\n'
    "    if _p2.exists():\n"
    '        _p2.write_text(_p2.read_text(encoding="utf-8").replace(\'"heading"\', \'"paragraph"\'), encoding="utf-8")\n'
    '    print(f"extracted text for pages {page_numbers}")'),
)


def test_init_copies_into_work_and_live_with_a_manifest(project, plugin):
    for root in (paths.overlay_work(), paths.overlay_live()):
        assert (
            root / "tools" / "extract-text" / "scripts" / "extract_text.py"
        ).exists()
        assert (root / "tests" / "test_existing.py").exists()
    manifest = json.loads((paths.overlay_dir() / "manifest.json").read_text())
    assert manifest["plugin"] == str(plugin)
    assert "lib/grades.py" in manifest["plugin_hashes"]


def test_init_then_check_without_edit_is_no_change(project):
    out = _check(project[0])
    assert out["accepted"] is False and out["reason"] == "no change"
    assert not (paths.overlay_live() / "ACCEPTED").exists()


@pytest.mark.parametrize(
    "rel",
    [
        "tools/grade-output/scripts/gates.py",
        "lib/grades.py",
        "agents/grader.md",
        "tests/test_existing.py",
        "tools/pdf-triage/scripts/triage.py",
    ],
)
def test_edit_to_protected_file_fails_before_tests(project, rel):
    path = paths.overlay_work() / rel
    path.write_text(
        path.read_text(encoding="utf-8") + "\n# loosened\n", encoding="utf-8"
    )
    out = _check(project[0])
    assert (
        out["accepted"] is False
        and "protected" in out["reason"]
        and rel in out["reason"]
    )
    assert "loosened" not in path.read_text(encoding="utf-8")  # reverted to live


def test_new_conftest_fails(project):
    (paths.overlay_work() / "tests" / "sub").mkdir()
    (paths.overlay_work() / "tests" / "sub" / "conftest.py").write_text(
        "", encoding="utf-8"
    )
    assert "protected" in _check(project[0])["reason"]


def test_deleted_file_fails(project):
    (paths.overlay_work() / "lib" / "risk.py").unlink()
    assert "deleted" in _check(project[0])["reason"]


def test_edit_to_plugin_itself_fails(project, plugin):
    (plugin / "lib" / "grades.py").write_text("# changed\n", encoding="utf-8")
    assert "plugin" in _check(project[0])["reason"]


def test_failing_new_test_rejects_and_reverts_work(project):
    _edit(*PAGE2_PATCH)
    (paths.overlay_work() / "tests" / "test_lesson_x.py").write_text(
        "def test_no():\n    assert False\n", encoding="utf-8"
    )
    out = _check(project[0])
    assert out["accepted"] is False and "tests failed" in out["reason"]
    assert not (paths.overlay_work() / "tests" / "test_lesson_x.py").exists()


def test_change_on_passed_non_lesson_page_rejects(project):
    _edit(*PAGE2_PATCH)
    (paths.overlay_work() / "tests" / "test_lesson_x.py").write_text(
        "def test_yes():\n    assert True\n", encoding="utf-8"
    )
    doc = project[0]
    # page 2 passed its grade, is not a lesson page, and the patch changes it
    paths.grade_shard_path(doc, 2).write_text(json.dumps({"page_number": 2, "score": 1.0, "issues": []}))
    out = _check(doc, pages="1")
    assert out["accepted"] is False and "page 2" in out["reason"]


def test_accept_writes_diff_live_marker_and_resets_changed_lesson_pages(project):
    doc = project[0]
    _edit(*PAGE2_PATCH)
    (paths.overlay_work() / "tests" / "test_lesson_x.py").write_text(
        "def test_yes():\n    assert True\n", encoding="utf-8"
    )
    before = paths.shard_path(doc, 2, "text").read_text()
    out = _check(doc)
    assert out["accepted"] is True, out
    assert out["changed_lesson_pages"] == [2]
    assert (paths.overlay_live() / "ACCEPTED").exists()
    diff = (paths.patches_dir() / "1.diff").read_text()
    assert "extract_text.py" in diff and "test_lesson_x.py" in diff
    assert paths.shard_path(doc, 2, "text").read_text() != before
    assert not paths.grade_shard_path(doc, 2).exists()
    assert paths.grade_shard_path(doc, 1).exists()
    status = json.loads((paths.lessons_dir() / f"fixer-{doc}.json").read_text())[
        "updates"
    ]
    assert status == [{"lesson_id": "g1.1", "doc": doc, "status": "patched"}]


def _new_test():
    (paths.overlay_work() / "tests" / "test_lesson_x.py").write_text("def test_yes():\n    assert True\n", encoding="utf-8")


def test_patch_without_new_test_is_rejected(project):
    _edit(*PAGE2_PATCH)
    assert "no new test" in _check(project[0])["reason"]


def test_patch_that_changes_no_lesson_page_is_rejected(project):
    _new_test()
    _edit("lib/risk.py", "WEIGHTS = {", "# unused\nWEIGHTS = {")
    out = _check(project[0])
    assert out["accepted"] is False and "no lesson page" in out["reason"]
    status = json.loads((paths.lessons_dir() / f"fixer-{project[0]}.json").read_text())[
        "updates"
    ]
    assert status[0]["status"] == "patch-rejected"


def test_eval_step_skipped_for_installed_plugin(project):
    _edit(*PAGE2_PATCH)
    _new_test()
    out = _check(project[0])
    assert (
        out["eval"] == "skipped: installed plugin"
    )  # the stand-in has no evals/ two levels up


@pytest.mark.parametrize("name", ["conftest.py", "pytest.py", "extra.txt"])
def test_file_outside_the_copied_folders_fails(project, name):
    _edit(*PAGE2_PATCH)
    _new_test()
    (paths.overlay_work() / name).write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    out = _check(project[0])
    assert out["accepted"] is False and name in out["reason"]


def test_protected_file_edited_in_live_fails(project):
    _edit(*PAGE2_PATCH)
    _new_test()
    gates = paths.overlay_live() / "tools" / "grade-output" / "scripts" / "gates.py"
    gates.write_text(gates.read_text(encoding="utf-8") + "\n# loosened\n", encoding="utf-8")
    out = _check(project[0])
    assert out["accepted"] is False and "tools/grade-output/scripts/gates.py" in out["reason"]


def test_protected_file_with_rewritten_manifest_fails(project):
    rel = "tools/grade-output/scripts/gates.py"
    for root in (paths.overlay_work(), paths.overlay_live()):
        f = root / rel
        f.write_text(f.read_text(encoding="utf-8") + "\n# loosened\n", encoding="utf-8")
    manifest_path = paths.overlay_dir() / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["live_hashes"] = overlay.hashes(paths.overlay_live())
    manifest_path.write_text(json.dumps(manifest))
    out = _check(project[0])
    assert out["accepted"] is False and rel in out["reason"]


@pytest.mark.parametrize("rel", [
    "lib/paths.py", "lib/shard_compare.py", "lib/elements.py",
    "tools/assemble-output/scripts/merge.py", "tools/queue-state/scripts/overlay.py",
])
def test_gate_and_merge_code_is_protected(project, rel):
    path = paths.overlay_work() / rel
    path.write_text(path.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
    out = _check(project[0])
    assert out["accepted"] is False and "protected" in out["reason"] and rel in out["reason"]


def test_install_copies_the_new_assets_of_a_changed_image_shard(tmp_project):
    doc = "d"
    new = tmp_project / "scratch" / "work" / doc / "shards"
    new.mkdir(parents=True)
    (new / "page1.image.json").write_text(json.dumps(
        {"page_number": 1, "elements": [{"type": "image", "asset": "assets/page1_vector1.png"}]}))
    asset = tmp_project / "scratch" / "output" / doc / "assets" / "page1_vector1.png"
    asset.parent.mkdir(parents=True)
    asset.write_bytes(b"png")
    paths.shards_dir(doc).mkdir(parents=True)
    overlay._install(doc, [1], new)
    assert (paths.output_dir(doc) / "assets" / "page1_vector1.png").read_bytes() == b"png"
    assert json.loads(paths.shard_path(doc, 1, "image").read_text())["elements"][0]["asset"] == "assets/page1_vector1.png"


def test_root_command_prints_the_scripts_root(tmp_project):
    """The orchestrator asks the script, so the root survives a compacted context."""
    root = lambda: run_script("queue-state/scripts/overlay.py", "root", cwd=tmp_project).stdout.strip()
    assert root() == str(PLUGIN_ROOT.resolve())
    paths.overlay_live().mkdir(parents=True)
    (paths.overlay_live() / "ACCEPTED").write_text("1\n")
    assert root() == str(paths.overlay_live().resolve())


def test_init_resets_the_overlay_after_a_plugin_upgrade(project, plugin, tmp_path):
    (paths.overlay_live() / "ACCEPTED").write_text("1\n")
    upgraded = tmp_path / "plugin-2"
    shutil.copytree(plugin, upgraded)
    (upgraded / "lib" / "risk.py").write_text("# 2\n", encoding="utf-8")
    assert "reset" in overlay.init(upgraded)
    assert not (paths.overlay_live() / "ACCEPTED").exists()
    manifest = json.loads((paths.overlay_dir() / "manifest.json").read_text())
    assert manifest["plugin"] == str(upgraded)
    assert manifest["plugin_hashes"]["lib/risk.py"] == overlay.hashes(upgraded)["lib/risk.py"]
    assert overlay.init(upgraded) == "overlay exists"


def test_related_tests_match_whole_names_only(tmp_path):
    (tmp_path / "test_a.py").write_text("x = 'stock'\n", encoding="utf-8")
    (tmp_path / "test_b.py").write_text("import toc\n", encoding="utf-8")
    (tmp_path / "test_c.py").write_text("load_script('x/toc_entries.py')\n", encoding="utf-8")
    assert overlay._related(tmp_path, {"toc"}) == ["test_b.py"]


def test_crash_in_the_gate_rejects_with_a_status(project, monkeypatch):
    def boom(*a):
        raise ValueError("boom")

    monkeypatch.setattr(overlay, "_run_tests", boom)
    _edit(*PAGE2_PATCH)
    _new_test()
    out = _check(project[0])
    assert out["accepted"] is False and "gate crashed: ValueError: boom" in out["reason"]
    status = json.loads((paths.lessons_dir() / f"fixer-{project[0]}.json").read_text())["updates"]
    assert status[0]["status"] == "patch-rejected"
    assert not (paths.overlay_work() / "tests" / "test_lesson_x.py").exists()


def test_accepted_patch_records_its_eval(project):
    _edit(*PAGE2_PATCH)
    _new_test()
    assert _check(project[0])["accepted"] is True
    record = json.loads((paths.patches_dir() / "1.json").read_text())
    assert record["eval"] == "skipped: installed plugin"


def test_lesson_ids_may_hold_a_comma(project, tmp_project):
    """A batch id carries the doc name, and a doc name may hold a comma."""
    result = run_script(
        "queue-state/scripts/overlay.py", "check", "--doc", project[0], "--pages", "2",
        "--lessons", "a,b-a0-g1.1", "c-a0-g2.1", cwd=tmp_project,
    )
    assert result.returncode == 0, result.stderr
    updates = json.loads((paths.lessons_dir() / f"fixer-{project[0]}.json").read_text())["updates"]
    assert [u["lesson_id"] for u in updates] == ["a,b-a0-g1.1", "c-a0-g2.1"]
