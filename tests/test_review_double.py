"""scripts/review_double.py runs only inside the seal of a dev rack. No rack is started here: the double behind the real
routes is `bridge/tests/test_review_routes.py`'s."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import dev_rack
import review_double

SCRIPTS = Path(review_double.__file__).parent


@pytest.fixture
def seal():
    """A sealed rack's record and environment, as `start` leaves them, with no bridge."""
    root = dev_rack._short_root("review-double-test-") / "rack"
    env = dev_rack.sealed_env(root, base={"PATH": os.environ["PATH"], "HOME": str(root)})
    dev_rack.Rack(str(root.resolve()), dev_rack.DEV_PORT, dev_rack.DEV_STATUS_PORT, ["tldrack"], None).save()
    yield root.resolve(), env
    dev_rack.shutil.rmtree(root.parent, ignore_errors=True)


def test_inside_the_seal_it_finds_the_racks_root(seal):
    root, env = seal
    assert review_double.sealed_root(env) == root


@pytest.mark.parametrize(
    "changed",
    [
        {"TLDRACK_CONFIG_DIR": None},
        {"TLDRACK_CONFIG_DIR": "/nowhere/config"},
        {"TLDRACK_STATE_DIR": "/nowhere/state"},
        {"TLDRACK_DATA_DIR": None},
        {"TMUX_TMPDIR": "/nowhere/tmux"},
        {"TLDRACK_PORT": "7681"},
        {"TLDRACK_STATUS_PORT": None},
    ],
    ids=str,
)
def test_an_environment_that_is_not_the_seals_is_refused(seal, changed):
    env = {name: value for name, value in {**seal[1], **changed}.items() if value is not None}
    with pytest.raises(dev_rack.RackError):
        review_double.sealed_root(env)


def test_a_record_that_names_the_live_ports_is_refused(seal):
    root, env = seal
    dev_rack.Rack(str(root), *dev_rack.LIVE_PORTS, ["tldrack"], None).save()
    live = {**env, "TLDRACK_PORT": str(dev_rack.LIVE_PORTS[0]), "TLDRACK_STATUS_PORT": str(dev_rack.LIVE_PORTS[1])}
    with pytest.raises(dev_rack.RackError):
        review_double.sealed_root(live)


def test_a_port_on_the_command_line_is_the_seals_too(seal):
    env = seal[1]
    review_double.refuse_other_ports(["up", "--port", "7781", "--status-port=7791"], env)
    for argv in (["--port", "7681"], ["--status-port=7682"], ["up", "--port", "7781", "--port", "9000"], ["--port"]):
        with pytest.raises(dev_rack.RackError):
            review_double.refuse_other_ports(argv, env)


@pytest.mark.parametrize(
    ("packet", "outcome"),
    [({"tasks": [{"id": "t1"}]}, {"coverage", "concerns"}), ({"run": "R0412-0a1b", "steps": []}, {"tried", "none"})],
    ids=["a review", "a finished run"],
)
def test_with_no_answer_of_a_tests_own_it_answers_the_packet_it_got(tmp_path, packet, outcome):
    (tmp_path / "packets").mkdir()
    client = tmp_path / "claude"
    client.write_text(review_double.CLIENT.format(python=sys.executable, version="1", here=str(tmp_path)), encoding="utf-8")
    sent = {**packet, "evidence": [{"id": "e7"}]}
    argv = [sys.executable, str(client), "--session-id", "one"]
    ran = subprocess.run(argv, input=json.dumps(sent), capture_output=True, text=True, timeout=30)
    answer = json.loads(ran.stdout.splitlines()[-1])["structured_output"]
    assert set(answer) == outcome
    assert [row["evidence"] for row in answer.get("coverage") or answer["tried"]] == [["e7"]]
    assert json.loads((tmp_path / "packets" / "one.json").read_text(encoding="utf-8")) == sent


def test_run_as_a_plain_cli_it_starts_nothing():
    env = {"PATH": os.environ["PATH"], "HOME": "/nowhere"}
    ran = subprocess.run(
        [sys.executable, str(SCRIPTS / "review_double.py"), "status"], env=env, capture_output=True, text=True, timeout=30
    )
    assert ran.returncode == 1 and ran.stdout == "" and "only inside a sealed dev rack" in ran.stderr


def test_the_shipped_bridge_names_the_double_nowhere_but_in_one_note():
    """No flag, setting or variable of the package reaches it."""
    package = SCRIPTS.parent / "bridge" / "tldrack"
    named = {path.name: path.read_text(encoding="utf-8").count("review_double") for path in package.rglob("*.py")}
    assert {name: count for name, count in named.items() if count} == {"main.py": 1}
