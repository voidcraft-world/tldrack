"""scripts/first_run.py: reading the README's Quickstart and sorting its lines. Nothing is started here:
the run itself is `python3 scripts/first_run.py`, which `install.yml` runs on macOS and Linux."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import first_run  # noqa: E402

README_TEXT = first_run.README.read_text()

FRESH_README = """# A tool

## Quickstart

Some words.

```bash
brew install tmux ttyd node uv                   # macOS
sudo apt-get update && sudo apt-get install -y tmux ttyd nodejs npm \\
  && curl -LsSf https://example.invalid/uv.sh | sh   # Linux
curl -fsSL https://claude.ai/install.sh | bash   # an agent CLI
claude                                           # log in once
```

```bash
git clone https://example.invalid/tool
uv tool install --editable ./tool/bridge   # the CLI
cd /path/to/your/project
tldrack up                                 # the rack
```

```json
{"not": "a command"}
```

For occupied ports, use `export TLDRACK_PORT=7781 TLDRACK_STATUS_PORT=7791`.

## The next section

```bash
echo never read
```
"""


def kinds(steps):
    return [(step.kind, step.kept) for step in steps]


def test_todays_readme_yields_the_install_line_and_tldrack_up():
    commands = first_run.quickstart_commands(README_TEXT)
    assert any(line.startswith("uv tool install --editable") and line.endswith("/bridge") for line in commands)
    assert "tldrack up" in commands
    kept = [step.kind for step in first_run.plan(commands) if step.kept and step.kind != "cd"]
    assert kept == ["install", "up"]


def test_todays_readme_gives_an_install_line_for_each_system_and_the_dev_ports():
    steps = first_run.plan(first_run.quickstart_commands(README_TEXT))
    assert first_run.install_line(steps, "macos").startswith("brew install ")
    linux = first_run.install_line(steps, "linux")
    assert "apt-get install" in linux and "ttyd" in linux.split()
    assert first_run.readme_ports(README_TEXT) == (7781, 7791)


def test_commands_join_continuations_drop_comments_and_stop_at_the_next_heading():
    commands = first_run.quickstart_commands(FRESH_README)
    assert commands == [
        "brew install tmux ttyd node uv",
        "sudo apt-get update && sudo apt-get install -y tmux ttyd nodejs npm && curl -LsSf https://example.invalid/uv.sh | sh",
        "curl -fsSL https://claude.ai/install.sh | bash",
        "claude",
        "git clone https://example.invalid/tool",
        "uv tool install --editable ./tool/bridge",
        "cd /path/to/your/project",
        "tldrack up",
    ]


def test_a_readme_without_the_heading_is_an_error_that_names_it():
    with pytest.raises(first_run.FirstRunError, match="## Quickstart"):
        first_run.quickstart_commands("# A tool\n\n## Install\n\n```bash\ntldrack up\n```\n")


def test_a_quickstart_with_no_shell_block_is_an_error():
    with pytest.raises(first_run.FirstRunError, match="no fenced shell block"):
        first_run.quickstart_commands("## Quickstart\n\nJust words.\n")


def test_plan_keeps_the_install_and_up_and_drops_the_rest_with_a_reason():
    steps = first_run.plan(first_run.quickstart_commands(FRESH_README))
    assert kinds(steps) == [
        ("package-manager", False),
        ("package-manager", False),
        ("agent-install", False),
        ("agent-login", False),
        ("clone", False),
        ("install", True),
        ("cd", True),
        ("up", True),
    ]
    assert all(step.why for step in steps)
    assert [step.system for step in steps[:2]] == ["macos", "linux"]


def test_plan_points_the_install_at_this_checkout_and_up_never_opens_a_tab(tmp_path):
    steps = {step.kind: step for step in first_run.plan(first_run.quickstart_commands(FRESH_README))}
    assert first_run.install_argv(steps["install"], tmp_path) == ["uv", "tool", "install", "--editable", str(tmp_path / "bridge")]
    assert first_run.up_argv(steps["up"], "/bin/tldrack") == ["/bin/tldrack", "up", "--no-open"]


def test_a_line_the_plan_does_not_know_is_an_error_that_names_it():
    with pytest.raises(first_run.FirstRunError, match="`make everything`"):
        first_run.plan(["uv tool install --editable ./bridge", "make everything", "tldrack up"])


def test_a_plan_without_its_install_or_its_up_is_an_error():
    with pytest.raises(first_run.FirstRunError, match="one `tldrack up`"):
        first_run.plan(["uv tool install --editable ./bridge"])
    with pytest.raises(first_run.FirstRunError, match="one `uv tool install"):
        first_run.plan(["tldrack up", "uv tool install --editable ./bridge"])


def test_an_install_line_missing_for_a_system_is_an_error():
    steps = first_run.plan(["brew install tmux", "uv tool install --editable ./bridge", "tldrack up"])
    with pytest.raises(first_run.FirstRunError, match="for linux"):
        first_run.install_line(steps, "linux")


def test_the_run_has_its_own_uv_tool_dirs_first_on_the_path(tmp_path):
    env = first_run.run_env({"PATH": "/usr/bin", "HOME": "/nowhere"}, tmp_path)
    assert env["UV_TOOL_DIR"] == str(tmp_path / "uv-tools")
    assert env["UV_TOOL_BIN_DIR"] == str(tmp_path / "uv-bin")
    assert env["PATH"].split(":")[0] == str(tmp_path / "uv-bin")


def test_the_tree_version_is_the_bridges():
    assert first_run.tree_version().count(".") >= 2
