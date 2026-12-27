"""scripts/context_budget.py: the rack's own text in an agent's context, over an invented tree.

uvx --from pytest==9.2.0 pytest -q tests/test_context_budget.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import context_budget
from context_budget import GUIDES, PRINTED, RENDERED, WHEN, files, measure, size, split_skill, summary
from ratchet import compare

POTTING = """---
name: potting
description: Repot a seedling. Use when the roots show.
---

# Potting

Loosen the roots, then water.
"""
BUILT = dict.fromkeys(RENDERED, 7)


def write(path: Path, text: str) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return len(text.encode())


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    for path in (*GUIDES.values(), *PRINTED.values()):
        write(tmp_path / path, f"{path.name}: trowel, twine, a watering can\n")
    write(tmp_path / ".claude" / "skills" / "potting" / "SKILL.md", POTTING)
    write(tmp_path / ".claude" / "skills" / "potting" / "reference.md", "read on demand, never counted\n" * 40)
    return tmp_path


def test_a_skill_is_its_frontmatter_and_its_body() -> None:
    frontmatter, body = split_skill(POTTING)
    assert frontmatter.splitlines() == ["---", "name: potting", "description: Repot a seedling. Use when the roots show.", "---"]
    assert body.startswith("\n# Potting")
    assert frontmatter + body == POTTING


@pytest.mark.parametrize("text", ["# Potting\n\nno block at all\n", "---\nname: potting\nthe block never closes\n", ""])
def test_a_file_with_no_closed_block_is_all_body(text: str) -> None:
    assert split_skill(text) == ("", text)


def test_bytes_are_utf8_not_characters() -> None:
    assert size("—") == 3
    assert size("") == 0


def test_canvas_start_counts_the_script_path_relative_to_the_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(context_budget.ROOT / "plugins" / "agent-canvas"))
    start = context_budget._of("agent_canvas.session_start")
    script = start.REGISTER_SCRIPT.relative_to(context_budget.ROOT)
    monkeypatch.setattr(start, "REGISTER_SCRIPT", script)
    expected = start.session_start_text(context_budget.FIXTURE["canvas"])
    for root in (tmp_path / "a", tmp_path / "a longer checkout"):
        monkeypatch.setattr(context_budget, "ROOT", root)
        monkeypatch.setattr(start, "REGISTER_SCRIPT", root / script)
        assert RENDERED["hook.canvas-start"](context_budget.FIXTURE) == expected


def test_every_file_text_is_counted_under_its_key(tree: Path) -> None:
    sizes = files(tree)
    frontmatter, body = split_skill(POTTING)
    assert sizes["skill.potting.frontmatter"] == len(frontmatter.encode())
    assert sizes["skill.potting.body"] == len(body.encode())
    for key, path in {**GUIDES, **PRINTED}.items():
        assert sizes[key] == (tree / path).stat().st_size
    assert set(sizes) == {*GUIDES, *PRINTED, "skill.potting.frontmatter", "skill.potting.body"}


def test_a_missing_guide_is_an_error_not_a_drop(tree: Path) -> None:
    (tree / GUIDES["guide.root"]).unlink()
    with pytest.raises(FileNotFoundError, match=r"guide\.root"):
        files(tree)


def test_measure_joins_files_and_built_texts_sorted(tree: Path) -> None:
    sizes = measure(tree, built=lambda root: BUILT)
    assert list(sizes) == sorted(sizes)
    assert set(RENDERED) <= set(sizes)
    assert sizes["hook.lead"] == 7


def test_every_key_belongs_to_a_family_the_summary_names(tree: Path) -> None:
    sizes = measure(tree, built=lambda root: BUILT)
    assert {name.split(".")[0] for name in sizes} == set(WHEN)


def test_a_longer_text_is_risen_and_a_new_skill_starts_at_zero(tree: Path) -> None:
    baseline = measure(tree, built=lambda root: BUILT)
    (tree / GUIDES["guide.root"]).write_text("one sentence more, each one reasonable\n" * 9)
    write(tree / ".claude" / "skills" / "pruning" / "SKILL.md", POTTING.replace("potting", "pruning"))
    sizes = measure(tree, built=lambda root: BUILT)
    risen, dropped = compare(sizes, baseline)
    assert risen == ["guide.root", "skill.pruning.body", "skill.pruning.frontmatter"]
    assert dropped == []
    said = summary(sizes, baseline, risen, dropped)
    assert "| guide.root |" in said and "risen" in said
    assert "| skill.pruning.frontmatter | " in said and "| new |" in said


def test_the_summary_totals_each_family(tree: Path) -> None:
    sizes = measure(tree, built=lambda root: BUILT)
    said = summary(sizes, sizes, [], [])
    hooks = sum(1 for name in RENDERED if name.startswith("hook."))
    assert f"| hook | {hooks * 7:,} | {WHEN['hook']} |" in said
    assert "Against the baseline" not in said


def test_check_fails_on_a_rise_and_record_writes_it(
    tree: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    baseline = tree / "context-baseline.json"
    monkeypatch.setattr(context_budget, "BASELINE", baseline)
    monkeypatch.setattr(context_budget, "measure", lambda: measure(tree, built=lambda root: BUILT))
    assert context_budget.main(["--record"]) == 0
    recorded = json.loads(baseline.read_text())
    assert context_budget.main(["--check"]) == 0

    (tree / GUIDES["guide.root"]).write_text("grown\n" * 50)
    assert context_budget.main(["--check"]) == 1
    assert "guide.root" in capsys.readouterr().out
    assert json.loads(baseline.read_text()) == recorded
    assert context_budget.main(["--tighten"]) == 0
    assert json.loads(baseline.read_text()) == recorded, "tighten never banks a rise"

    (tree / GUIDES["guide.root"]).write_text("cut\n")
    assert context_budget.main(["--check"]) == 0
    assert "bank them with --tighten" in capsys.readouterr().out
    assert context_budget.main(["--tighten"]) == 0
    assert json.loads(baseline.read_text())["guide.root"] == 4


def test_a_text_that_cannot_be_built_is_exit_2(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    def broken() -> dict[str, int]:
        raise ValueError("the built texts did not render")

    monkeypatch.setattr(context_budget, "measure", broken)
    assert context_budget.main(["--check"]) == 2
    assert "did not render" in capsys.readouterr().err


def test_the_tree_s_own_baseline_names_every_text_measured_here() -> None:
    """A text added to the registry without a `--record` would be held at 0 and fail in CI, late."""
    baseline = json.loads(context_budget.BASELINE.read_text())
    assert set(files(context_budget.ROOT)) | set(RENDERED) == set(baseline)


def test_no_file_text_of_this_tree_is_longer_than_its_baseline() -> None:
    """The same judgement `--check` makes in the lint job, for the texts that are files: it needs no
    environment, so an edit to a guide or a skill fails here, next to the edit, and not only in CI."""
    baseline = json.loads(context_budget.BASELINE.read_text())
    sizes = files(context_budget.ROOT)
    risen, _dropped = compare(sizes, {key: baseline[key] for key in sizes if key in baseline})
    grown = [f"{key}: {sizes[key]:,} bytes, the baseline allows {baseline.get(key, 0):,}" for key in risen]
    assert not grown, (
        "longer than its baseline; if the agent gains from it, run scripts/context_budget.py --record:\n" + "\n".join(grown)
    )
