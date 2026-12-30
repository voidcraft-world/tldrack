"""Kev beside Laya, running: a FAKE reader (a tiny script, no lab, no model) started, crashed and ended for real, and the
three routes over it. Every turn, vote and grade is invented."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

import pytest

from laya_bridge import files, kev_live, kev_votes, lab_files, lab_jobs, paths, review, review_data, rows, votes
from laya_bridge.kev_live import KevLive
from laya_bridge.plugin import LayaPlugin

from test_contract import SCHEMAS
from test_review_data import (  # noqa: F401
    SURFACE,
    FakeAddressees,
    operator,
    pick_where,
    public_golden,
    record,
    snap,
)
from test_review_routes import DECK, LOOPBACK, assert_refusal, get, post
from test_study import drawn

#: What `laya-lab kev live` promises (kev_votes.py § THE READER), in as few lines, and four ways to break it. `kev` is its
#: model server: a process in a group of its own, as laya-lab starts it.
READER = """
import json, os, signal, subprocess, sys, time
folder, mode = sys.argv[1], open(os.path.join(sys.argv[1], "mode")).read()
kev = None
if mode in ("good", "stubborn", "careless"):
    body = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print('up', flush=True); time.sleep(600)"
    kev = subprocess.Popen([sys.executable, "-c", body], start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
    kev.stdout.readline()
if mode == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
def say(state, why=None):
    path = os.path.join(folder, "store", "shadow", "kev-live-status.json")
    said = {"v": 1, "state": state, "why": why, "memory_bytes": 7 if kev else None, "pid": os.getpid(), "at": "2026-12-30T17:10:00Z"}
    open(path + ".new", "w").write(json.dumps(said))
    os.replace(path + ".new", path)
if mode == "refuse":
    say("failed", "Its fingerprint is not the frozen one")
if mode == "crash":
    say("failed", "The model server went away")
if kev:
    say("on")
with open(os.path.join(folder, "starts"), "a") as out:
    out.write(f"{os.getpid()} {kev.pid if kev else 0}\\n")
print("a line for the log", flush=True)
if mode == "refuse":
    sys.exit(3)
if mode in ("crash", "silent crash"):
    sys.exit(1)
while os.read(0, 1):
    pass
if mode == "stubborn":
    time.sleep(600)
if mode == "good":
    kev.kill()
    kev.wait()
"""


def until(check, seconds=10.0):
    """Waits for something true and returns it."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := check():
            return found
        time.sleep(0.01)
    raise AssertionError("it never came true")


def runs(pid: int) -> bool:
    return pid in kev_live.processes()


class Rig:
    """A store with a frozen finalist and its checkpoint, the fake reader, and the owner over both."""

    def __init__(self, folder, fake_runtime) -> None:
        self.folder, self.base, self.fake_runtime = folder, folder / "store", fake_runtime
        self.logged: list[str] = []
        self.owners: list[KevLive] = []
        self.checkpoint = self.base / "voters" / "invented-run"
        self.checkpoint.mkdir(parents=True)
        (self.base / paths.SHADOW_DIRNAME).mkdir()
        (self.checkpoint / kev_live.CHECKPOINT_FILE).write_bytes(b"")
        self.finalists = paths.decision_finalists_path(self.base, kev_votes.FINALISTS_ID)
        self.finalists.parent.mkdir(parents=True)
        self.freeze({"name": "kev-run", "kind": "kev", "folder": "voters/invented-run"})
        self.script = folder / "reader.py"
        self.script.write_text(READER)
        self.mode("good")

    def mode(self, name: str) -> None:
        (self.folder / "mode").write_text(name)

    def freeze(self, voter: dict, name: str = kev_votes.FINALIST) -> None:
        finalist = {"name": name, "columns": [f"{voter['name']}:q"]}
        self.finalists.write_text(json.dumps({"voters": [voter, {"name": "laya", "kind": "laya"}], "finalists": [finalist]}))

    def owner(self, **how) -> KevLive:
        how = {"pauses": (0.01, 0.01), "grace": 10.0, **how}
        made = KevLive(
            lambda: self.base, self.logged.append, argv=lambda: [sys.executable, str(self.script), str(self.folder)], **how
        )
        self.owners.append(made)
        return made

    def plugin(self, **how) -> LayaPlugin:
        return LayaPlugin(context=None, runtime=self.fake_runtime, params_dir=lambda: self.base, kev=self.owner(**how))

    def starts(self) -> list[tuple[int, int]]:
        """`(reader, its Kev)` of every start so far."""
        path = self.folder / "starts"
        lines = path.read_text().splitlines() if path.exists() else []
        return [(int(line.split()[0]), int(line.split()[1])) for line in lines]

    def setting(self) -> object:
        return json.loads(paths.lab_settings_path(self.base).read_text()).get(kev_votes.SETTING)


@pytest.fixture
def rig(tmp_path, fake_runtime, monkeypatch):
    monkeypatch.setattr(lab_jobs, "lab_ok", lambda *_repo: True)
    monkeypatch.setattr(kev_live, "LAB_DIR", tmp_path)
    monkeypatch.setattr(kev_live, "SIGNAL_S", 2.0)
    made = Rig(tmp_path, fake_runtime)
    yield made
    for owner in made.owners:
        owner.close()
    for pid in [pid for start in made.starts() for pid in start if pid and runs(pid)]:
        os.kill(pid, signal.SIGKILL)


def state(owner: KevLive) -> str:
    return owner.status()["state"]


def gave_up(owner: KevLive) -> bool:
    """It will not start the reader again. (A reader may say `failed` of itself a moment before it ends.)"""
    return owner._run is not None and owner._run.failed is not None


# ── can it run here ──


def test_without_the_lab_the_finalist_or_its_checkpoint_it_is_unavailable_and_nothing_starts(rig, monkeypatch):
    plugin = rig.plugin()

    def is_unavailable(why):
        status, body = get(plugin, "/kev")
        assert status == 200 and body["status"] == {"state": "unavailable", "why": why, "memory_bytes": None}
        assert_refusal(post(plugin, "/kev", {"on": True}), 409, "unavailable")
        assert not paths.lab_settings_path(rig.base).exists() and rig.starts() == []

    monkeypatch.setattr(lab_jobs, "lab_ok", lambda *_repo: False)
    is_unavailable("The lab is not installed here")
    monkeypatch.setattr(lab_jobs, "lab_ok", lambda *_repo: True)
    (rig.checkpoint / kev_live.CHECKPOINT_FILE).unlink()
    is_unavailable("The frozen Kev's checkpoint is not here")
    for voter in ({"name": "k", "folder": "../voters/invented-run"}, {"name": "k", "folder": str(rig.checkpoint)}, {"name": "k"}):
        rig.freeze(voter)
        is_unavailable("The frozen Kev's checkpoint is not here")
    rig.freeze({"name": "k", "folder": "voters/invented-run"}, name="kev-another")
    is_unavailable("There is no frozen Kev here")
    for body in ("{", "[]", '{"voters": [], "finalists": 3}'):
        rig.finalists.write_text(body)
        is_unavailable("There is no frozen Kev here")
    rig.finalists.unlink()
    is_unavailable("There is no frozen Kev here")


def test_with_no_store_it_is_unavailable_and_off_is_no_error(rig, fake_runtime):
    plugin = LayaPlugin(context=None, runtime=fake_runtime, params_dir=lambda: None)
    status, body = get(plugin, "/kev")
    assert status == 200 and body["status"]["state"] == "unavailable" and body["ungraded"] == 0
    assert post(plugin, "/kev", {"on": False})[1]["status"]["state"] == "unavailable"
    assert_refusal(post(plugin, "/kev", {"on": True}), 409, "unavailable")
    assert_refusal(get(plugin, "/review/kev"), 503, "params_unavailable")


def test_a_setting_left_on_where_it_cannot_run_starts_nothing_and_says_so_in_the_log(rig):
    votes.press(rig.base, "kev", True)
    rig.finalists.unlink()
    rig.plugin()
    assert rig.starts() == [] and "There is no frozen Kev here" in rig.logged[-1]


# ── on and off ──


def test_on_starts_it_and_off_answers_once_the_reader_and_its_kev_are_gone(rig):
    plugin = rig.plugin()
    assert get(plugin, "/kev")[1]["status"] == {"state": "off", "why": None, "memory_bytes": None}
    status, body = post(plugin, "/kev", {"on": True})
    assert status == 200 and body["status"]["state"] in ("starting", "on") and rig.setting() is True
    until(lambda: get(plugin, "/kev")[1]["status"] == {"state": "on", "why": None, "memory_bytes": 7})
    [(reader, kev)] = rig.starts()
    assert os.getpgid(reader) == reader, "it leads a group of its own"
    assert post(plugin, "/kev", {"on": True})[0] == 200 and len(rig.starts()) == 1, "on again starts no second one"
    status, body = post(plugin, "/kev", {"on": False})
    assert not runs(reader) and not runs(kev)
    assert status == 200 and body["status"] == {"state": "off", "why": None, "memory_bytes": None} and rig.setting() is False
    assert post(plugin, "/kev", {"on": False})[0] == 200, "off again is no error"
    log = paths.kev_live_log_path(rig.base)
    assert log.read_text() == "a line for the log\n" and log.stat().st_mode & 0o077 == 0
    post(plugin, "/kev", {"on": True})
    until(lambda: state(plugin._kev) == "on")
    assert len(rig.starts()) == 2


@pytest.mark.parametrize("mode", ["stubborn", "careless"])
def test_off_ends_a_reader_that_will_not_go_and_a_kev_it_left_behind(rig, mode):
    """`stubborn` hears neither its stdin nor a polite signal, and `careless` ends without stopping its Kev."""
    rig.mode(mode)
    owner = rig.owner(grace=0.2)
    owner.switch({"on": True})
    until(lambda: state(owner) == "on")
    [(reader, kev)] = rig.starts()
    owner.switch({"on": False})
    assert not runs(reader) and not runs(kev) and state(owner) == "off"


def test_a_ps_that_stops_answering_proves_nobody_gone(monkeypatch):
    monkeypatch.setattr(kev_live, "processes", dict)
    assert kev_live._left(4242, {4242: 4242, 4243: 4243}) == {4242, 4243}
    assert kev_live._left(4242, {}) == set(), "it never answered: the reader's own end is all there is to go by"
    monkeypatch.setattr(kev_live, "processes", lambda: {4243: (1, 99), 4244: (1, 4242), 4245: (1, 4245)})
    assert kev_live._left(4242, {4242: 4242, 4243: 4243}) == {4244}, "a reused pid has another group"


def test_a_machine_without_ps_still_waits_for_the_reader_itself(monkeypatch):
    def none(*_, **__):
        raise FileNotFoundError("ps")

    monkeypatch.setattr(subprocess, "run", none)
    assert kev_live.processes() == {}
    with subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        assert kev_live.end(proc, 10.0) is True and proc.returncode is not None


def test_a_process_that_outlives_every_signal_is_not_called_gone(rig, monkeypatch):
    owner = rig.owner()
    owner.switch({"on": True})
    until(lambda: state(owner) == "on")
    [(reader, _kev)] = rig.starts()
    with monkeypatch.context() as stuck:
        stuck.setattr(kev_live, "_left", lambda *_: {reader})
        stuck.setattr(kev_live, "SIGNAL_S", 0.0)
        stuck.setattr(owner, "_grace", 0.0)
        owner.close()
        assert state(owner) != "off", "what still runs is not said to be off"
    assert "did not end with the bridge" in rig.logged[-1]


def test_a_run_ended_before_its_first_start_starts_nothing(rig):
    owner, run = rig.owner(), kev_live._Run()
    run.asked_to_end.set()
    assert owner._live(run) == ("was not started", None, False) and rig.starts() == []
    nowhere = KevLive(lambda: None)
    assert nowhere._live(kev_live._Run()) == ("could not start (FileNotFoundError)", None, False)


def test_a_kev_that_breaks_at_mount_leaves_the_plugin_mounted(rig, fake_runtime, monkeypatch):
    def broken():
        raise RuntimeError("a bug")

    owner = rig.owner()
    monkeypatch.setattr(owner, "mount", broken)
    plugin = LayaPlugin(context=None, runtime=fake_runtime, params_dir=lambda: rig.base, kev=owner)
    assert get(plugin, "/kev")[1]["status"]["state"] == "off"


def test_a_reader_that_cannot_be_ended_is_said_and_no_second_one_starts(rig, monkeypatch):
    plugin = rig.plugin()
    post(plugin, "/kev", {"on": True})
    until(lambda: state(plugin._kev) == "on")
    with monkeypatch.context() as stuck:
        stuck.setattr(kev_live, "end", lambda *_: False)
        assert_refusal(post(plugin, "/kev", {"on": False}), 503, "still_running")
        assert rig.setting() is False and state(plugin._kev) == "on", "it holds its memory, and the status says so"
        assert_refusal(post(plugin, "/kev", {"on": True}), 503, "still_running")
    assert post(plugin, "/kev", {"on": False})[1]["status"]["state"] == "off"
    assert len(rig.starts()) == 1 and not runs(rig.starts()[0][0])


def test_a_status_never_waits_for_a_press(rig, monkeypatch):
    owner = rig.owner()
    owner.switch({"on": True})
    until(lambda: state(owner) == "on")
    with owner._switching:
        assert state(owner) == "on"


def test_the_state_the_reader_names_is_the_state_and_another_process_is_not_believed(rig):
    owner = rig.owner()
    owner.switch({"on": True})
    until(lambda: state(owner) == "on")
    path, [(reader, _kev)] = paths.kev_live_status_path(rig.base), rig.starts()
    said = {"why": "A lab job has the gpu", "memory_bytes": None, "at": "2026-12-30T17:11:00Z"}
    for name in lab_files.KEV_READER_STATES:
        files.replace_whole(path, json.dumps(lab_files.kev_live_status(state=name, pid=reader, **said)).encode())
        assert owner.status() == {"state": name, "why": "A lab job has the gpu", "memory_bytes": None}
    files.replace_whole(path, json.dumps(lab_files.kev_live_status(state="on", pid=reader + 1, **said)).encode())
    assert owner.status() == {"state": "starting", "why": None, "memory_bytes": None}


@pytest.mark.parametrize("body", [None, [], {}, {"on": "yes"}, {"on": None}, {"on": 1}, {"on": True, "force": True}])
def test_a_switch_takes_exactly_one_yes_or_no(rig, body):
    plugin = rig.plugin()
    assert_refusal(post(plugin, "/kev", body), 400, "bad_body")
    refused = post(plugin, "/kev", body)[1]
    assert refused["status"] is None and refused["ungraded"] is None
    assert not paths.lab_settings_path(rig.base).exists()


@pytest.mark.parametrize("on", [True, False])
def test_settings_that_do_not_read_change_nothing(rig, on):
    plugin = rig.plugin()
    if not on:
        post(plugin, "/kev", {"on": True})
        until(lambda: state(plugin._kev) == "on")
    before = get(plugin, "/kev")[1]["status"]["state"]
    paths.lab_settings_path(rig.base).write_text("{")
    assert_refusal(post(plugin, "/kev", {"on": on}), 409, "settings_unreadable")
    assert paths.lab_settings_path(rig.base).read_text() == "{"
    assert get(plugin, "/kev")[1]["status"]["state"] == before and len(rig.starts()) == (0 if on else 1)


def test_settings_that_cannot_be_written_change_nothing(rig, monkeypatch):
    def full(*_):
        raise OSError("no space left")

    monkeypatch.setattr(votes, "press", full)
    assert_refusal(post(rig.plugin(), "/kev", {"on": True}), 503, "settings_unwritable")
    assert rig.starts() == []


# ── a bridge restart ──


def test_the_setting_outlives_the_bridge_and_closing_it_ends_the_reader(rig):
    first = rig.plugin()
    post(first, "/kev", {"on": True})
    until(lambda: state(first._kev) == "on")
    first.close()
    [(reader, kev)] = rig.starts()
    assert not runs(reader) and not runs(kev) and rig.setting() is True
    first._kev._start()
    assert first._kev.status()["state"] == "off", "a closed bridge starts none"
    second = rig.plugin()
    until(lambda: state(second._kev) == "on")
    assert len(rig.starts()) == 2
    post(second, "/kev", {"on": False})
    third = rig.plugin()
    assert state(third._kev) == "off" and len(rig.starts()) == 2, "off outlives it too"


def test_a_bridge_that_dies_takes_the_reader_along(rig):
    """No `close` runs: the pipe the bridge held closes with it."""
    host = f"""
import sys, time
sys.path.insert(0, {str(paths.REPO_ROOT / "plugins" / "laya")!r})
from pathlib import Path
from laya_bridge import kev_live, lab_jobs
lab_jobs.lab_ok = lambda *_repo: True
kev_live.LAB_DIR = Path({str(rig.folder)!r})
owner = kev_live.KevLive(lambda: Path({str(rig.base)!r}), argv=lambda: {[sys.executable, str(rig.script), str(rig.folder)]!r})
owner.switch({{"on": True}})
time.sleep(600)
"""
    bridge = subprocess.Popen([sys.executable, "-c", host])
    try:
        [(reader, kev)] = until(rig.starts)
    finally:
        bridge.kill()
        bridge.wait()
    until(lambda: not runs(reader) and not runs(kev))


def test_a_setting_turned_on_by_hand_is_said_and_starts_nothing(rig):
    owner = rig.owner()
    votes.press(rig.base, "kev", True)
    said = owner.status()
    assert said["state"] == "off" and "switch it on here" in said["why"] and rig.starts() == []
    paths.lab_settings_path(rig.base).write_text("[]")
    assert owner.status() == {"state": "off", "why": "lab-settings.json does not read", "memory_bytes": None}


# ── crashes ──


def test_a_crashed_reader_is_started_again_and_then_not_any_more(rig):
    rig.mode("crash")
    owner = rig.owner()
    owner.switch({"on": True})
    until(lambda: gave_up(owner))
    assert owner.status()["why"] == "3 times in a row Kev's reader ended with exit 1: The model server went away"
    time.sleep(0.1)
    assert len(rig.starts()) == 3, "two pauses are three starts, and no more"
    assert rig.setting() is True, "it is still what the operator wants"
    rig.mode("good")
    owner.switch({"on": True})
    until(lambda: state(owner) == "on")


def test_the_pauses_grow_and_are_said_and_off_ends_one_at_once(rig):
    assert list(kev_live.PAUSES_S) == sorted(set(kev_live.PAUSES_S)) and len(kev_live.PAUSES_S) > 1
    rig.mode("silent crash")
    owner = rig.owner(pauses=(0.01, 600.0))
    owner.switch({"on": True})
    until(lambda: "600 s" in (owner.status()["why"] or ""))
    assert owner.status() == {
        "state": "starting",
        "why": "Kev's reader ended with exit 1: it starts again in 600 s",
        "memory_bytes": None,
    }
    began = time.monotonic()
    owner.switch({"on": False})
    assert time.monotonic() - began < 5 and state(owner) == "off" and len(rig.starts()) == 2


def test_a_reader_that_lasted_starts_the_count_anew(rig, monkeypatch):
    monkeypatch.setattr(kev_live, "STEADY_S", 0.0)
    rig.mode("silent crash")
    owner = rig.owner(pauses=(0.01,))
    owner.switch({"on": True})
    until(lambda: len(rig.starts()) > 3)
    assert state(owner) != "failed"


def test_a_killed_reader_is_a_crash_like_any_other(rig):
    owner = rig.owner(pauses=(0.01,))
    owner.switch({"on": True})
    until(lambda: state(owner) == "on")
    [(first, _kev)] = rig.starts()
    os.kill(first, signal.SIGKILL)
    until(lambda: len(rig.starts()) == 2 and state(owner) == "on")
    assert "was ended by signal 9" in rig.logged[0]


def test_a_refusal_is_final_and_says_why(rig):
    rig.mode("refuse")
    owner = rig.owner()
    owner.switch({"on": True})
    until(lambda: gave_up(owner))
    assert owner.status() == {"state": "failed", "why": "Its fingerprint is not the frozen one", "memory_bytes": None}
    time.sleep(0.1)
    assert len(rig.starts()) == 1


def test_a_reader_that_does_not_start_at_all_fails_the_same_way(rig):
    rig.logged.clear()
    owner = KevLive(lambda: rig.base, rig.logged.append, argv=lambda: [str(rig.folder / "nothing")], pauses=(0.01,))
    rig.owners.append(owner)
    owner.switch({"on": True})
    until(lambda: gave_up(owner))
    assert owner.status()["why"] == "2 times in a row Kev's reader could not start (FileNotFoundError)"


def test_a_failed_reader_whose_checkpoint_is_gone_is_unavailable(rig):
    rig.mode("refuse")
    owner = rig.owner()
    owner.switch({"on": True})
    until(lambda: gave_up(owner))
    rig.finalists.unlink()
    assert state(owner) == "unavailable"


def test_what_it_runs_is_the_labs_own_command():
    assert kev_live.reader_argv() == [str(paths.REPO_ROOT / lab_jobs.LAB_BIN), "kev", "live"]


# ── who may ask ──


@pytest.mark.parametrize(
    ("method", "subpath", "body"), [("GET", "/kev", None), ("POST", "/kev", {"on": True}), ("GET", "/review/kev", None)]
)
def test_a_foreign_page_learns_nothing_and_starts_nothing(rig, method, subpath, body):
    plugin = rig.plugin()
    for headers, code in (
        ({**DECK, "origin": "https://evil.example"}, "origin_refused"),
        ({**DECK, "host": "evil.example"}, "host_refused"),
        ({**LOOPBACK, "sec-fetch-site": "cross-site"}, "no_cors_refused"),
    ):
        assert_refusal(plugin.handle_request(method, subpath, {}, body, headers), 403, code)
    in_process = plugin.handle_get(subpath, {}) if method == "GET" else plugin.handle_post(subpath, {}, body)
    assert_refusal(in_process, 403, "host_too_old")
    assert rig.starts() == [] and not paths.lab_settings_path(rig.base).exists()
    assert f"/plugin/laya{subpath}" in plugin.routes()


def test_the_switch_needs_a_json_body(rig):
    plain = {**DECK, "content-type": "text/plain"}
    assert_refusal(post(rig.plugin(), "/kev", {"on": True}, plain), 415, "unsupported_media_type")


# ── the list ──

NOON = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
#: What Laya and Kev said, by whether each drew a ✅: under 0.3 for Laya, under 0.21 for Kev.
P = {True: 0.08, False: 0.64}


@pytest.fixture
def plugin(tree, fake_runtime):
    tree.path("data/x")
    return LayaPlugin(context=None, runtime=fake_runtime, params_dir=lambda: tree.base)


def pair(tree, text, minute, laya, kev, *, in_ledger=True, **more):
    """One turn that ended `minute` after noon, judged by both: its ledger decision and Kev's pair row; its key."""
    at = NOON + timedelta(minutes=minute)
    decision_id = f"20261230T{at:%H%M%S}-{minute:012x}"
    if in_ledger:
        decision_id = record(tree, text, P[laya], clock=lambda: at, done_threshold=0.3, subject=more.pop("subject", "vc-1"))
    row = lab_files.kev_live_row(
        decision_id=decision_id,
        key=rows.state_key(text),
        at=rows.utc_stamp(at),
        question_version=1,
        served_model="english",
        served_checkpoint=None,
        served_p=P[laya],
        served_done_threshold=0.3,
        finalist=kev_votes.FINALIST,
        fingerprint="00112233445566aa",
        p=P[kev],
        cut=0.21,
        scored_at=rows.utc_stamp(at),
        ms=240 + minute,
    )
    tree.append_jsonl("shadow/kev-live.jsonl", {**row, **more})
    return rows.state_key(text)


def listed(plugin, **query):
    status, body = get(plugin, "/review/kev", **query)
    assert status == 200, body
    return body


def grade(plugin, row, answer):
    return post(
        plugin,
        "/review/answer",
        {"surface": SURFACE, "key": row["key"], "answer": answer, "reference_open": row["reference_open"]},
    )


def test_the_differing_turns_come_back_newest_first_with_the_agreed_sample_among_them(tree, plugin):
    texts = pick_where("a turn", 6, unflagged=None)
    keys = [pair(tree, text, i, laya=i % 2 == 0, kev=i % 2 == 1) for i, text in enumerate(texts[:3])]
    keys.append(pair(tree, texts[3], 3, laya=True, kev=True))
    keys.append(pair(tree, texts[4], 4, laya=False, kev=True))
    keys.append(pair(tree, texts[5], 5, laya=False, kev=False))
    body = listed(plugin)
    sampled = [row["key"] for row in body["rows"] if row["laya_checked"] == row["kev"]["checked"]]
    assert len(sampled) == 1 and sampled[0] in (keys[3], keys[5])
    assert [row["key"] for row in body["rows"]] == [key for key in reversed(keys) if key in {*keys[:3], keys[4], *sampled}]
    assert body["total"] == 5 and body["sources"]["kev_live"] == "ok"
    assert (body["score"]["turns"], body["score"]["differ"]["turns"], body["score"]["agreed"]["turns"]) == (6, 4, 1)
    row = body["rows"][-1]
    assert (row["text"], row["subject"], row["p"], row["mark"], row["laya_checked"]) == (texts[0], "vc-1", 0.08, "done", True)
    assert row["kev"] == {"finalist": kev_votes.FINALIST, "p": 0.64, "cut": 0.21, "checked": False, "ms": 240}
    assert row["reference_open"] is False and row["operator"] is None
    assert get(plugin, "/kev")[1]["ungraded"] == 4, "the agreed one is not counted"
    head = listed(plugin, limit="2")
    assert head["rows"] == body["rows"][:2] and head["total"] == 5
    for bad in ("0", "201", "x", "-1"):
        assert_refusal(get(plugin, "/review/kev", limit=bad), 400, "bad_query")
    assert_refusal(get(plugin, "/review/kev", surface=SURFACE), 400, "bad_query")


def test_a_grade_its_score_and_its_undo_are_the_decks_own(tree, plugin):
    heard = []
    plugin.watch_labels(heard.extend)
    laya_done, kev_done = pick_where("graded", 2, unflagged=None)
    pair(tree, laya_done, 0, laya=True, kev=False)
    pair(tree, kev_done, 1, laya=False, kev=True)
    newest, oldest = listed(plugin)["rows"]
    graded = grade(plugin, newest, "flip")  # Laya said "not ✅", the reference is not open: flipped
    assert graded[0] == 200, graded
    is_open = not newest["reference_open"]
    body = listed(plugin)
    assert [row["key"] for row in body["rows"]] == [oldest["key"], newest["key"]], "an answered one goes under the others"
    assert body["rows"][1]["operator"]["answer"] == "flip" and get(plugin, "/kev")[1]["ungraded"] == 1
    kev_was_right = newest["kev"]["checked"] != is_open
    assert body["score"]["differ"] == {"turns": 2, "laya_right": int(not kev_was_right), "kev_right": int(kev_was_right)}
    assert [(change["decision_id"], change["open"]) for change in heard] == [(newest["decision_id"], is_open)]
    assert grade(plugin, newest, "agree")[1]["code"] == "already_answered"
    assert grade(plugin, oldest, "skip")[0] == 200
    after_skip = listed(plugin)
    assert after_skip["score"] == body["score"], "a skip counts for nobody"
    assert get(plugin, "/kev")[1]["ungraded"] == 0
    undone = post(plugin, "/review/undo", {"surface": SURFACE, "answer_id": graded[1]["answer"]["answer_id"]})
    assert undone[0] == 200
    body = listed(plugin)
    assert body["score"]["differ"] == {"turns": 2, "laya_right": 0, "kev_right": 0} and get(plugin, "/kev")[1]["ungraded"] == 1
    assert body["rows"][0]["key"] == newest["key"] and body["rows"][0]["operator"] is None


def test_a_turn_whose_text_aged_out_leaves_the_list_and_stays_in_the_score(tree, plugin):
    here, gone = pick_where("aged", 2, unflagged=None)
    pair(tree, here, 0, laya=True, kev=False)
    key = pair(tree, gone, 1, laya=True, kev=False, in_ledger=False)
    operator(tree, key, "agree", against_open=True)
    body = listed(plugin)
    assert [row["text"] for row in body["rows"]] == [here] and body["total"] == 1 and get(plugin, "/kev")[1]["ungraded"] == 1
    assert body["score"]["turns"] == 2 and body["score"]["differ"] == {"turns": 2, "laya_right": 0, "kev_right": 1}


@pytest.mark.parametrize("lost", [False, True], ids=["open", "its file lost"])
def test_a_turn_a_blind_study_holds_is_in_no_list_no_count_and_no_score(tree, plugin, lost):
    held, free = pick_where("study", 2, unflagged=None)
    key = pair(tree, held, 0, laya=True, kev=False)
    operator(tree, key, "agree", against_open=True)
    pair(tree, free, 1, laya=True, kev=False)
    assert listed(plugin)["total"] == 2
    drawn(tree, [held], drawn_at="2027-01-05T00:00:00Z")
    if lost:
        tree.path("study/draw-first.json").unlink()
    body = listed(plugin)
    assert [row["text"] for row in body["rows"]] == [free] and body["total"] == 1 and get(plugin, "/kev")[1]["ungraded"] == 1
    assert body["score"]["turns"] == 1 and body["score"]["differ"] == {"turns": 1, "laya_right": 0, "kev_right": 0}
    assert key not in json.dumps(body)


def test_a_turn_written_for_another_agent_is_left_out_also_once_its_text_is_gone(tree, plugin):
    mine, relayed, aged = pick_where("addressed", 3, unflagged=None)
    pair(tree, mine, 0, laya=True, kev=False)
    pair(tree, relayed, 1, laya=True, kev=False, subject="wt-step")
    pair(tree, aged, 2, laya=True, kev=False, in_ledger=False)
    assert listed(plugin)["score"]["turns"] == 3
    review_data.use_addressees(lambda: FakeAddressees(agent={"20261230T120200-000000000002"}, workers={"wt-step"}))
    body = listed(plugin)
    assert [row["text"] for row in body["rows"]] == [mine] and body["score"]["turns"] == 1


def test_a_text_judged_again_keeps_the_verdict_its_pair_was_made_on(tree, plugin):
    [text] = pick_where("again", 1, unflagged=None)
    pair(tree, text, 0, laya=True, kev=False)
    first = listed(plugin)["rows"][0]
    record(tree, text, 0.9, clock=lambda: NOON + timedelta(minutes=9), done_threshold=0.3, subject="vc-2")
    row = listed(plugin)["rows"][0]
    assert [row[name] for name in ("decision_id", "at", "p", "mark", "subject")] == [
        first[name] for name in ("decision_id", "at", "p", "mark", "subject")
    ]
    assert row["reference_open"] is True, "what a grade is checked against is the card's, as on RECENT"
    assert grade(plugin, row, "agree")[0] == 200


def test_pairs_that_do_not_read_give_no_score_and_no_count_and_none_at_all_give_zeros(tree, plugin, monkeypatch):
    built = []
    whole = review_data.snapshot
    monkeypatch.setattr(review_data, "snapshot", lambda *a, **k: built.append(1) or whole(*a, **k))
    assert get(plugin, "/kev")[1]["ungraded"] == 0 and built == [], "a page's poll builds no deck where Kev never ran"
    body = listed(plugin)
    assert body["rows"] == [] and body["score"]["turns"] == 0 and body["sources"]["kev_live"] == "missing"
    pair(tree, "one turn, long enough to read", 0, laya=True, kev=False)
    path = paths.kev_live_path(tree.base)
    path.rename(tree.base / "elsewhere")
    path.symlink_to(tree.base / "elsewhere")
    body = listed(plugin)
    assert body["rows"] == [] and body["total"] == 0 and body["score"] is None and body["sources"]["kev_live"] == "refused"
    assert get(plugin, "/kev")[1]["ungraded"] is None


def test_reading_starts_no_model_and_no_reader(rig, tree, fake_runtime):
    plugin = rig.plugin()
    fake_runtime.calls.clear()
    for subpath in ("/kev", "/review/kev"):
        assert get(plugin, subpath)[0] == 200
    assert fake_runtime.calls == [] and fake_runtime.decided == [] and rig.starts() == []


def test_the_replies_are_the_shapes_the_page_reads(tree, plugin):
    if not (SCHEMAS / "node_modules" / "zod").is_dir():
        pytest.skip("schemas/node_modules has no zod: run `npm ci` in schemas/ to check the Zod contract")
    for i, text in enumerate(pick_where("wire", 6, unflagged=None)):
        pair(tree, text, i, laya=i % 3 == 0, kev=i % 2 == 0)
    grade(plugin, listed(plugin)["rows"][0], "agree")
    status = [get(plugin, "/kev")[1], post(plugin, "/kev", {"on": True})[1], post(plugin, "/kev", {"on": False})[1]]
    script = """
import { readFileSync } from 'node:fs';
import * as m from './src/laya-review.ts';
const { status, lists } = JSON.parse(readFileSync(0, 'utf8'));
status.forEach((body) => m.kevStatusResultSchema.parse(body));
lists.forEach((body) => m.kevDifferencesSchema.parse(body));
console.log(JSON.stringify([m.KEV_DIFFERENCES_DEFAULT, m.KEV_DIFFERENCES_MAX]));
"""
    done = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=SCHEMAS,
        input=json.dumps({"status": status, "lists": [listed(plugin), listed(plugin, limit="1")]}),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [review.VOTES_DEFAULT_LIMIT, review.VOTES_MAX_LIMIT]
