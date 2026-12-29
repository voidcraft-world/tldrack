"""scripts/speed_probe.py: what it calls a command and a statement, whose time a span is, and that the product still has what it names.
No bridge is started: the patches that cannot be taken back run in a Python of their own."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import speed_probe
from speed_probe import Probe, command_name, contract_counts, route_of, runs_the_bridge, statement_name, thread_name

ROOT = Path(__file__).resolve().parents[1]
SECRET = "/srv/private/place"


# -- a name without its arguments --------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "name"),
    [
        (["git", "-C", SECRET, "-c", "x.y=z", "for-each-ref", "refs/heads"], "git for-each-ref"),
        (["/usr/bin/git", "--no-optional-locks", "status", SECRET], "git status"),
        (["nice", "-n", "10", "git", "-C", SECRET, "rev-parse"], "git rev-parse"),
        (["env", f"HOME={SECRET}", "ps", "-axo", "pid="], "ps"),
        (["tmux", "-L", "name", "list-panes", "-a"], "tmux list-panes"),
        (["tmux", "-V"], "tmux"),
        (["git", "-C", SECRET, SECRET], "git"),
        ([Path("/opt/bin/python3.14"), "-m", "x"], "python"),
        (f"ls {SECRET}", "ls"),
        ([], "unknown"),
        (None, "unknown"),
    ],
)
def test_a_command_is_its_program_and_its_verb_and_never_an_argument(argv, name):
    assert command_name(argv) == name


@pytest.mark.parametrize(
    ("sql", "name"),
    [
        ("SELECT * FROM lead_steps WHERE id = 'private'", "SELECT lead_steps"),
        ("  insert into events (a) values (?)", "INSERT events"),
        ("UPDATE lead_runs SET hold = ?", "UPDATE lead_runs"),
        ("CREATE TABLE IF NOT EXISTS seen (x)", "CREATE seen"),
        ("BEGIN IMMEDIATE", "BEGIN"),
        (None, "OTHER"),
    ],
)
def test_a_statement_is_its_verb_and_its_table_and_never_a_value(sql, name):
    assert statement_name(sql) == name


@pytest.mark.parametrize(
    ("given", "name"),
    [
        ("state-arbiter", "state-arbiter"),
        ("review-look-17", "review-look"),
        ("Thread-12 (process_request_thread)", "Thread"),
        ("devices-vitals-ab12", "devices-vitals"),
        ("17", "unnamed"),
    ],
)
def test_threads_of_one_kind_of_work_have_one_name(given, name):
    assert thread_name(given) == name


def test_a_path_that_is_no_route_is_not_written_down():
    known = {"/snapshot", "/plans"}
    assert route_of("GET", "/plans?key=private", known) == "GET /plans"
    assert route_of("GET", "/plugin/worktree/state?repo=private", known) == "GET /plugin/worktree/state"
    assert route_of("GET", SECRET, known) == "GET other"


def test_only_the_server_is_probed_and_not_the_commands_that_start_and_stop_it():
    assert runs_the_bridge([]) and runs_the_bridge(["--port", "1"])
    assert not runs_the_bridge(["up", "--port", "1"]) and not runs_the_bridge(["kill"])


# -- spans -------------------------------------------------------------------------


def one_request(probe: Probe, work) -> dict:
    with probe.request("GET /plans", "7", time.monotonic_ns()):
        work()
    probe.flush()
    return json.loads((probe.folder / speed_probe.READS).read_text().splitlines()[-1])


def test_a_planted_slow_call_is_in_its_own_span_and_in_no_other(tmp_path):
    probe = Probe(tmp_path)
    slow = speed_probe.wrapped(probe, lambda: time.sleep(0.05), "slow", "build")
    quick = speed_probe.wrapped(probe, lambda: None, "quick", "build")

    def build() -> None:
        quick()
        slow()

    record = one_request(probe, speed_probe.wrapped(probe, build, "whole", "build"))
    spans = record["spans"]
    calls, took, own, cpu = spans["slow"]
    assert calls == 1 and took >= 50e6 and own == took
    assert cpu < 25e6  # it slept: the time is not the thread's CPU
    assert spans["whole"][1] >= took and spans["whole"][2] <= spans["whole"][1] - took
    assert spans["quick"][1] < 25e6
    assert record["groups"]["build"] == spans["whole"][1]  # the outermost alone
    assert record["ended_ns"] - record["began_ns"] >= record["groups"]["build"]


def test_a_store_that_asks_another_store_is_counted_once_in_the_group(tmp_path):
    probe = Probe(tmp_path)
    inner = speed_probe.wrapped(probe, lambda: time.sleep(0.02), "a.inner", "stores")
    record = one_request(probe, speed_probe.wrapped(probe, inner, "a.outer", "stores"))
    assert record["groups"]["stores"] == record["spans"]["a.outer"][1] < 2 * record["spans"]["a.inner"][1]


def test_a_build_that_also_encodes_and_sends_is_cut_into_pieces_that_do_not_overlap(tmp_path):
    probe = Probe(tmp_path)
    nap = 0.02
    encode = speed_probe.wrapped(probe, lambda: time.sleep(nap), "json.dumps", "encode")
    send = speed_probe.wrapped(probe, lambda: time.sleep(nap), "socket write", "send")
    child = speed_probe.wrapped(probe, lambda: time.sleep(nap), "child: git", "child")

    def answer() -> None:
        child()
        encode()
        send()

    record = one_request(probe, speed_probe.wrapped(probe, answer, "answer", "build"))
    pieces = record["pieces"]
    assert set(pieces) == {"build", "encode", "send"} and min(pieces.values()) >= nap * 1e9
    assert sum(pieces.values()) == record["spans"]["answer"][1] <= record["ended_ns"] - record["began_ns"]


def test_a_span_that_raises_ends_and_the_next_one_is_whole(tmp_path):
    probe = Probe(tmp_path)

    def broken() -> None:
        raise ValueError

    with pytest.raises(ValueError):
        speed_probe.wrapped(probe, broken, "broken", "build")()
    record = one_request(probe, speed_probe.wrapped(probe, lambda: None, "after", "build"))
    assert set(record["spans"]) == {"after"}


def test_work_outside_a_request_is_under_its_threads_name(tmp_path):
    probe = Probe(tmp_path)
    work = speed_probe.wrapped(probe, lambda: probe.stated("SELECT 1 FROM t"), "sweep", "build")
    thread = threading.Thread(target=work, name="worktree-fetch-3")
    thread.start()
    thread.join()
    probe.flush()
    contexts = json.loads((tmp_path / speed_probe.TOTALS).read_text())["contexts"]
    assert contexts["worktree-fetch"]["spans"]["sweep"][0] == 1
    assert contexts["worktree-fetch"]["statements"] == {"SELECT t": 1}


def test_a_launch_is_in_the_totals_at_once_and_not_when_the_long_work_around_it_ends(tmp_path):
    probe = Probe(tmp_path)

    def launched() -> dict:
        probe.flush()
        return {
            context: notes["launches"]
            for context, notes in json.loads((tmp_path / speed_probe.TOTALS).read_text())["contexts"].items()
        }

    with probe.span("sweep", "build"):
        probe.launched(["git", "status"])
        assert list(launched().values()) == [{"git status": 1}]
    assert list(launched().values()) == [{"git status": 1}]
    with probe.request("GET /plans", "1", 0):
        probe.launched(["ps"])
        assert launched()["GET /plans"] == {"ps": 1}
    assert launched()["GET /plans"] == {"ps": 1}
    assert json.loads((tmp_path / speed_probe.READS).read_text())["launches"] == {"ps": 1}


def test_a_name_that_is_gone_is_told_and_not_an_error(tmp_path):
    probe = Probe(tmp_path)
    assert not speed_probe.patch(probe, "json", "no_such_function", "x", "build")
    assert not speed_probe.patch(probe, "no_such_module_here", "f", "x", "build")
    assert probe.missing == ["json.no_such_function", "no_such_module_here.f"]


CHILD = """\
import json, sqlite3, subprocess, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import speed_probe

folder = Path(sys.argv[2])
probe = speed_probe.Probe(folder)
speed_probe.patch_children(probe)
speed_probe.patch_sql(probe)

class Kept(sqlite3.Connection):
    pass

def work():
    for _ in range(7):
        subprocess.run(["git", "--version"], capture_output=True, check=True)
    for _ in range(3):
        subprocess.Popen([sys.executable, "-c", "pass"]).wait()
    try:
        subprocess.run(["no-such-program-here"])
    except FileNotFoundError:
        pass
    conn = sqlite3.connect(":memory:", factory=Kept)
    assert isinstance(conn, Kept)
    conn.execute("CREATE TABLE seen (x)")
    conn.executemany("INSERT INTO seen VALUES (?)", [(1,), (2,)])
    assert conn.execute("SELECT x FROM seen").fetchall() == [(1,), (2,)]

with probe.request("GET /plans", "1", 0):
    work()
probe.flush()
"""


def test_a_burst_of_known_launches_is_counted_exactly_with_the_statements(tmp_path):
    subprocess.run([sys.executable, "-c", CHILD, str(ROOT / "scripts"), str(tmp_path)], check=True, timeout=60)
    record = json.loads((tmp_path / speed_probe.READS).read_text())
    assert record["launches"] == {"git": 7, "python": 3, "no-such-program-here": 1}
    assert record["statements"] == {"CREATE seen": 1, "INSERT seen": 1, "SELECT seen": 1}
    assert record["groups"]["child"] > 0 and record["groups"]["sql"] > 0


# -- the contracts and the product ----------------------------------------------------


def test_a_contract_counter_is_read_off_the_product_and_left_out_when_it_cannot_say(monkeypatch):
    module = type(sys)("planted_contract")
    module.mismatches = lambda: 3
    module.broken = lambda: 1 / 0
    monkeypatch.setitem(sys.modules, "planted_contract", module)
    contracts = {
        "shadow_mismatches": ("planted_contract", "mismatches"),
        "shadow_reads": ("planted_contract", "broken"),
        "plans_mapped": ("not_loaded_here", "count"),
    }
    assert contract_counts(contracts) == {"shadow_mismatches": 3.0}


def names_in(path: Path) -> set[str]:
    """What a module holds at its top, and `Class.method` of its classes."""
    found: set[str] = set()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            found.add(node.name)
        if isinstance(node, ast.ClassDef):
            found |= {f"{node.name}.{each.name}" for each in node.body if isinstance(each, ast.FunctionDef)}
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            found |= {alias.asname or alias.name for alias in node.names}
    return found


def test_the_product_still_has_every_function_the_profile_names():
    homes = {"tldrack": ROOT / "bridge", "worktree": ROOT / "plugins" / "worktree"}
    wanted = [(module, attribute) for module, attribute, _label, _group in (*speed_probe.TARGETS, *speed_probe.PLUGIN_TARGETS)]
    gone = [
        f"{module}.{attribute}"
        for module, attribute in [*wanted, *speed_probe.STORES]
        if attribute not in names_in(homes[module.partition(".")[0]] / (module.replace(".", "/") + ".py"))
    ]
    assert not gone, "scripts/speed_probe.py TARGETS name what is not there: their time would lose its label"
