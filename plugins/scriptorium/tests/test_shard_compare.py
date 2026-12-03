"""lib/shard_compare.py: which pages a scripts rerun changed, ignoring the
fields an agent writes (describe_image.py) on top of a script's shard."""

import json

from shard_compare import compare


def _write(folder, name, shard):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(json.dumps(shard), encoding="utf-8")


def _image(**extra):
    return {
        "elements": [
            {"type": "image", "asset": "assets/p1.png", "bbox": [0, 0, 10, 10], **extra}
        ]
    }


def test_description_only_difference_is_unchanged(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    _write(
        old,
        "page1.image.json",
        _image(
            description="A chart.",
            mermaid="flowchart TD\n A-->B",
            data_table=[["a", 1]],
            no_visible_text=True,
            caption="Agent caption",
            caption_source="agent",
        ),
    )
    _write(new, "page1.image.json", _image())
    assert compare(old, new, [1]) == ([], [])


def test_figure_text_from_agent_is_ignored(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    _write(old, "page1.image.json", _image(figure_text="read by the agent"))
    _write(new, "page1.image.json", _image())
    assert compare(old, new, [1]) == ([], [])


def test_agent_figure_text_replacing_ocr_is_ignored(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    _write(old, "page1.image.json", _image(figure_text="read by the agent"))
    _write(
        new,
        "page1.image.json",
        _image(figure_text="tesseract", figure_text_source="ocr"),
    )
    assert compare(old, new, [1]) == ([], [])


def test_script_figure_text_change_counts(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    _write(old, "page1.image.json", _image(figure_text="Axis A"))
    _write(new, "page1.image.json", _image(figure_text="Axis B"))
    assert compare(old, new, [1]) == ([1], [])


def test_text_change_counts_only_without_higher_shard(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    for n in (1, 2):
        _write(
            old,
            f"page{n}.text.json",
            {"elements": [{"type": "paragraph", "text": "before"}]},
        )
        _write(
            new,
            f"page{n}.text.json",
            {"elements": [{"type": "paragraph", "text": "after"}]},
        )
    _write(old, "page2.ocr.json", {"elements": []})
    assert compare(old, new, [1, 2]) == ([1], [2])


def test_image_change_counts_even_with_higher_shard(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    _write(old, "page1.vision.json", {"elements": []})
    _write(old, "page1.image.json", _image())
    _write(new, "page1.image.json", {"elements": []})
    assert compare(old, new, [1]) == ([1], [1])


def test_missing_on_one_side_is_a_change(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    _write(old, "page1.text.json", {"elements": []})
    new.mkdir()
    assert compare(old, new, [1]) == ([1], [])
