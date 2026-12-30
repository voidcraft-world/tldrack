"""Kev's lifecycle (laya_lab/kev_server.py), against a fake `kev.serve` in a fake checkout: no test starts Kev, reaches a
network or loads a model. The fake runs through the real command line and `BOOTSTRAP`, so what is proven is the process
handling. The checkout tests use a local git repository as Kev's."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import TCPServer

import pytest

from laya_lab import cli, decision_voters, infer, kev_server

#: `FAKE` in the checkout says how it behaves: `ok`, `wrong` (names another run), `crash`, `deaf` (ignores SIGTERM) or
#: `slow` (never answers).
FAKE_SERVE = """
import argparse, json, os, pathlib, signal, sys, time
from http.server import BaseHTTPRequestHandler
import uvicorn
mode = pathlib.Path("FAKE").read_text()
ap = argparse.ArgumentParser()
for flag in ("--run", "--host", "--port"): ap.add_argument(flag)
a = ap.parse_args()
pathlib.Path("env.json").write_text(json.dumps(dict(os.environ)))
if mode == "crash":
    print("RuntimeError: invented crash", file=sys.stderr); sys.exit(7)
if mode == "deaf": signal.signal(signal.SIGTERM, signal.SIG_IGN)
if mode == "slow": time.sleep(60)
class H(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def reply(self, body):
        data = json.dumps(body).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        self.reply({"models": [{"name": "kev-latest", "run": "runs/smoke" if mode == "wrong" else a.run}]})
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.reply({"model": "kev-latest", "answers": {name: {"type": "noul", "noul": 0.9} for name in body["questions"]}})
uvicorn.run(H, host=a.host, port=int(a.port))
"""
#: What `BOOTSTRAP` uses of uvicorn, over a plain handler class. Its own `run` would bind a port: that is a failure here.
FAKE_UVICORN = """
from socketserver import TCPServer
def run(app, **_): raise SystemExit("it bound a port of its own")
def Config(app): return app
class Server:
    def __init__(self, app): self.app = app
    def run(self, sockets):
        server = TCPServer(("127.0.0.1", 0), self.app, bind_and_activate=False)
        server.socket.close()
        server.socket = sockets[0]
        server.server_activate()
        server.serve_forever()
"""


@pytest.fixture(autouse=True)
def quiet_slot(monkeypatch):
    monkeypatch.setattr(infer, "HELD", {})
    monkeypatch.setattr(infer.GpuGuard, "TAKEN", {})
    monkeypatch.setattr(kev_server, "free_disk_gb", lambda _path: 100.0)
    monkeypatch.setattr(kev_server, "available_memory_gb", lambda: 64.0)
    monkeypatch.setattr(kev_server, "STOP_TIMEOUT_S", 1.0)


@pytest.fixture
def hub(tmp_path, monkeypatch) -> Path:
    """An empty Hub cache: nothing here reads the machine's own."""
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    return tmp_path / "hub"


@pytest.fixture
def fake(tmp_path, monkeypatch, hub):
    """`fake(mode)` puts a fake checkout in `ensure_checkout`'s place and returns its folder."""

    def install(mode: str) -> Path:
        folder = tmp_path / "checkout"
        (folder / "kev").mkdir(parents=True)
        (folder / "kev" / "__init__.py").touch()
        (folder / "kev" / "serve.py").write_text(FAKE_SERVE, encoding="utf-8")
        (folder / "uvicorn.py").write_text(FAKE_UVICORN, encoding="utf-8")
        (folder / "FAKE").write_text(mode, encoding="utf-8")
        (folder / ".venv" / "bin").mkdir(parents=True)
        (folder / ".venv" / "bin" / "python").symlink_to(sys.executable)
        monkeypatch.setattr(kev_server, "ensure_checkout", lambda _base, _say=print, **_how: folder)
        return folder

    return install


def gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def started(monkeypatch) -> list[kev_server.KevServer]:
    """Every server `serve` starts, for a test that needs its pid after a failure."""
    seen: list[kev_server.KevServer] = []
    real = kev_server.start
    monkeypatch.setattr(kev_server, "start", lambda *args: seen.append(real(*args)) or seen[-1])
    return seen


# ── start, answer, stop ───────────────────────────────────────────────────────


def test_one_command_starts_kev_answers_one_case_and_leaves_no_process(lab, fake, monkeypatch, capsys):
    fake("ok")
    servers = started(monkeypatch)
    assert kev_server.run(lab.base, "0.8b") == 0
    out = capsys.readouterr().out
    assert "kev-0.8b · p(open) 0.900 on one invented open case" in out
    assert gone(servers[0].proc.pid) and str(servers[0].proc.pid) in out
    assert infer.HELD == {} and infer.GpuGuard.TAKEN == {}, "the gpu slot went back with it"


def test_the_command_line_reaches_it(monkeypatch):
    asked = []
    monkeypatch.setattr(kev_server, "run", lambda _base, which: asked.append(which) or 0)
    assert cli.main(["kev"]) == 0 and cli.main(["kev", "4b"]) == 0
    assert asked == ["0.8b", "4b"]


def test_the_server_gets_no_token_and_no_kev_setting(lab, fake, monkeypatch):
    folder = fake("ok")
    monkeypatch.setenv("KEV_API_KEY", "invented")
    monkeypatch.setenv("INVENTED_TOKEN", "invented")
    with kev_server.serve(lab.base, "0.8b") as kev:
        assert kev.url.startswith("http://127.0.0.1:")
    env = json.loads((folder / "env.json").read_text())
    assert not {"KEV_API_KEY", "INVENTED_TOKEN"} & env.keys()
    assert "HF_HUB_OFFLINE" not in env, "the weights are not on disk here, so the Hub must be reachable"


def test_nobody_else_can_take_the_port_while_it_starts_or_after_a_crash(lab, fake):
    server = kev_server.start(lab.base, fake("crash"), kev_server.resolve_target("0.8b"))
    try:
        port = server.bound.getsockname()[1]
        for _moment in ("starting", "crashed"):
            with socket.socket() as other, pytest.raises(OSError):
                other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                other.bind(("127.0.0.1", port))
            server.proc.wait(20)
    finally:
        server.stop()
    with socket.socket() as other:
        other.bind(("127.0.0.1", port))


def test_a_proxy_setting_never_sees_a_text(lab, fake, dead_proxy):
    fake("ok")
    assert kev_server.run(lab.base, "0.8b") == 0


def test_a_redirect_is_refused_not_followed():
    hits = []

    class Redirects(BaseHTTPRequestHandler):
        def log_message(self, *_args) -> None: ...

        def do_POST(self) -> None:
            hits.append(self.path)
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            hits.append(self.path)
            self.send_error(500)

    with TCPServer(("127.0.0.1", 0), Redirects) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            router = infer.EndpointRouter(f"http://127.0.0.1:{server.server_address[1]}")
            with pytest.raises(ValueError, match="HTTP 302"):
                router.predict("invented", {"q": {"type": "noul"}})
        finally:
            server.shutdown()
    assert hits == ["/v1/systemone"]


def test_a_server_that_names_another_run_is_stopped(lab, fake, monkeypatch):
    fake("wrong")
    servers = started(monkeypatch)
    wrong = pytest.raises(kev_server.KevError, match="names runs/smoke, not jaredpalmer/kev-0.8b@")
    with wrong, kev_server.serve(lab.base, "0.8b"):
        pytest.fail("it was never ready")
    assert gone(servers[0].proc.pid) and infer.GpuGuard.TAKEN == {}


def test_a_crash_says_what_the_server_said_last(lab, fake, monkeypatch, capsys):
    fake("crash")
    assert kev_server.run(lab.base, "0.8b") == kev_server.FAILED
    assert "ended with 7 before it was ready: RuntimeError: invented crash" in capsys.readouterr().err
    assert infer.GpuGuard.TAKEN == {}


def test_an_answer_that_is_no_probability_fails_and_still_stops_it(lab, fake, monkeypatch, capsys):
    folder = fake("ok")
    serve = folder / "kev" / "serve.py"
    serve.write_text(serve.read_text().replace('"noul": 0.9', '"noul": 9'), encoding="utf-8")
    servers = started(monkeypatch)
    assert kev_server.run(lab.base, "0.8b") == kev_server.FAILED
    assert "kev-0.8b answered 9, not a probability" in capsys.readouterr().err
    assert gone(servers[0].proc.pid)


def test_a_server_that_never_answers_is_given_up_on(lab, fake, monkeypatch):
    fake("slow")
    servers = started(monkeypatch)
    monkeypatch.setattr(kev_server, "START_TIMEOUT_S", 0.5)
    monkeypatch.setattr(kev_server, "DOWNLOAD_TIMEOUT_S", 0.5)
    with pytest.raises(kev_server.KevError, match="not ready after"), kev_server.serve(lab.base, "0.8b"):
        pytest.fail("it was never ready")
    assert gone(servers[0].proc.pid)


def test_a_server_deaf_to_sigterm_is_killed_and_a_neighbour_is_not(lab, fake):
    fake("deaf")
    neighbour = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        with kev_server.serve(lab.base, "0.8b") as kev:
            pid = kev.proc.pid
        assert gone(pid) and kev.proc.returncode == -signal.SIGKILL
        assert neighbour.poll() is None, "stop ends its own child only"
    finally:
        neighbour.kill()
        neighbour.wait()


def test_a_failure_in_the_block_still_stops_it(lab, fake):
    fake("ok")
    with pytest.raises(RuntimeError, match="invented"), kev_server.serve(lab.base, "0.8b") as kev:
        raise RuntimeError("invented")
    assert gone(kev.proc.pid)


def test_the_server_ends_when_its_parent_is_killed(lab, fake, tmp_path):
    """SIGKILL runs no `finally`: the pipe the child watches closes instead."""
    folder = fake("ok")
    script = f"""
import time
from pathlib import Path
from laya_lab import kev_server
server = kev_server.start(Path({str(lab.base)!r}), Path({str(folder)!r}), kev_server.resolve_target("0.8b"))
server.wait_ready(20)
print(server.proc.pid, flush=True)
time.sleep(60)
"""
    env = {**os.environ, "PYTHONPATH": str(Path(kev_server.__file__).parents[1])}
    parent = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True, env=env)
    assert parent.stdout is not None
    pid = int(parent.stdout.readline())
    assert not gone(pid)
    parent.kill()
    parent.wait()
    parent.stdout.close()
    deadline = time.monotonic() + 10
    while not gone(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert gone(pid)


def test_a_command_that_holds_the_gpu_keeps_it_when_kev_stops(lab, fake):
    fake("ok")
    mine = infer.hold_device("mps")
    with kev_server.serve(lab.base, "0.8b"):
        pass
    assert {"gpu": mine} == infer.HELD and mine.lock.path in infer.GpuGuard.TAKEN
    assert mine.release()


def test_a_study_voter_holds_the_gpu_for_as_long_as_it_is_open(lab, fake, monkeypatch):
    fake("ok")
    servers = started(monkeypatch)
    voter = decision_voters.voter_of({"name": "kev", "kind": "kev", "size": "0.8b"}, device="cpu", base=lab.base)
    size = kev_server.SIZES["0.8b"]
    assert voter.identity("golden", {})["revision"] == f"{size.repo}@{size.revision}" and "gpu" in infer.HELD
    reply = voter.predict("golden", "text", {"q": {}, "read": {}})
    assert {name: answer["noul"] for name, answer in reply["answers"].items()} == {"q": 0.9, "read": 0.9}
    voter.close()
    assert gone(servers[0].proc.pid) and infer.HELD == {}


# ── refusals ──────────────────────────────────────────────────────────────────


def test_a_short_disk_is_refused_before_anything_is_fetched(lab, hub, monkeypatch, capsys):
    monkeypatch.setattr(kev_server, "free_disk_gb", lambda _path: 9.0)
    monkeypatch.setattr(kev_server, "ensure_checkout", lambda *_a: pytest.fail("it fetched"))
    assert kev_server.run(lab.base, "0.8b") == kev_server.REFUSED
    # 8 stay free, 2.0 for the checkout, 1.8 for the weights.
    assert "needs 11.8 GB of free disk" in (err := capsys.readouterr().err) and "2.8 GB short" in err


def test_what_is_on_disk_already_is_not_asked_for_again(lab, hub, monkeypatch):
    target = kev_server.resolve_target("0.8b")
    monkeypatch.setattr(kev_server, "free_disk_gb", lambda _path: 8.5)
    with pytest.raises(kev_server.KevRefused):
        kev_server.require_disk(lab.base, target)
    (kev_server.checkout_dir(lab.base) / ".venv").mkdir(parents=True)
    adapter = kev_server._snapshot(target.size.repo, target.size.revision)
    base = kev_server._snapshot(target.size.base, target.size.base_revision)
    for path in (adapter / "head.pt", adapter / "adapter_model.safetensors", base / "a.safetensors"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    index = base / "model.safetensors.index.json"
    index.write_text(json.dumps({"weight_map": {"x": "a.safetensors", "y": "b.safetensors"}}))
    assert not kev_server.weights_cached(target), "an interrupted download is not a cached one"
    (base / "b.safetensors").touch()
    assert kev_server.weights_cached(target)
    kev_server.require_disk(lab.base, target)


@pytest.mark.parametrize(("free", "said"), [(4.0, "2.0 GB short"), (None, "cannot be read")])
def test_short_memory_is_refused_and_nothing_starts(lab, fake, monkeypatch, capsys, free, said):
    fake("ok")
    monkeypatch.setattr(kev_server, "available_memory_gb", lambda: free)
    monkeypatch.setattr(kev_server, "start", lambda *_a: pytest.fail("it started"))
    assert kev_server.run(lab.base, "0.8b") == kev_server.REFUSED
    assert said in capsys.readouterr().err
    assert infer.GpuGuard.TAKEN == {}


def test_a_target_is_a_known_size_or_a_kev_checkpoint(tmp_path):
    with pytest.raises(kev_server.KevRefused, match="neither a size"):
        kev_server.resolve_target("9b")
    run = tmp_path / "my-run"
    run.mkdir()
    with pytest.raises(kev_server.KevRefused, match="no head.pt"):
        kev_server.resolve_target(str(run))
    (run / "head.pt").touch()
    with pytest.raises(kev_server.KevRefused, match="not an adapter on"):
        kev_server.resolve_target(str(run))
    (run / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": "Qwen/Qwen3.5-4B-Base"}))
    target = kev_server.resolve_target(str(run))
    assert (target.name, target.run, target.size, target.local) == ("my-run", str(run.resolve()), kev_server.SIZES["4b"], True)


# ── the pinned checkout ───────────────────────────────────────────────────────


def git(folder: Path, *args: str) -> str:
    identity = ["-c", "user.name=invented", "-c", "user.email=invented", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", *identity, *args], cwd=folder, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def upstream(tmp_path, monkeypatch) -> dict[str, str]:
    """A local repository in Kev's place with two commits, and a uv that only notes where it ran."""
    source = tmp_path / "upstream"
    source.mkdir()
    git(source, "init", "--quiet")
    for name in ("kev/serve.py", "scripts/calibrate.py", "runs/big.json", "uv.lock"):
        (source / name).parent.mkdir(exist_ok=True)
        (source / name).write_text("one\n")
    commits = {}
    for name in ("first", "second"):
        (source / "kev" / "serve.py").write_text(f"{name}\n")
        git(source, "add", ".")
        git(source, "commit", "--quiet", "-m", name)
        commits[name] = git(source, "rev-parse", "HEAD")
    git(source, "config", "uploadpack.allowAnySHA1InWant", "true")
    git(source, "config", "uploadpack.allowFilter", "true")
    uv = tmp_path / "uv"
    uv.write_text('#!/bin/sh\nmkdir -p .venv && echo "$@" > .venv/asked\n')
    uv.chmod(0o755)
    monkeypatch.setattr(kev_server.install, "find_uv", lambda: str(uv))
    monkeypatch.setattr(kev_server, "KEV_REPO", source.as_uri())
    monkeypatch.setattr(kev_server, "KEV_COMMIT", commits["first"])
    return commits


def test_the_checkout_is_made_at_the_pin_and_follows_it(lab, upstream, monkeypatch):
    folder = kev_server.ensure_checkout(lab.base)
    assert folder == lab.base / "voters" / "kev"
    assert git(folder, "rev-parse", "HEAD") == upstream["first"], "the pin, not the newest commit"
    assert (folder / "kev" / "serve.py").read_text() == "first\n"
    assert (folder / "scripts").is_dir() and not (folder / "runs").exists(), "only the parts that run"
    assert (folder / ".venv" / "asked").read_text().split() == ["sync", "--quiet", "--frozen", "--no-dev", "--extra", "serve"]
    assert sorted(p.name for p in folder.parent.iterdir()) == ["kev", "kev.lock"], "no half-made checkout stays"
    monkeypatch.setattr(kev_server, "KEV_COMMIT", upstream["second"])
    kev_server.ensure_checkout(lab.base)
    assert (folder / "kev" / "serve.py").read_text() == "second\n"


def test_offline_it_fetches_nothing(lab, upstream, monkeypatch):
    """No checkout, and one at another commit, are refused; the one at the pin is used, and uv is told too."""
    with pytest.raises(kev_server.KevRefused, match="no checkout"):
        kev_server.ensure_checkout(lab.base, offline=True)
    folder = kev_server.ensure_checkout(lab.base)
    assert kev_server.ensure_checkout(lab.base, offline=True) == folder
    assert "--offline" in (folder / ".venv" / "asked").read_text().split()
    monkeypatch.setattr(kev_server, "KEV_COMMIT", upstream["second"])
    with pytest.raises(kev_server.KevRefused, match="is not at"):
        kev_server.ensure_checkout(lab.base, offline=True)
    assert (folder / "kev" / "serve.py").read_text() == "first\n"


def test_an_edited_checkout_is_refused_and_left_as_it_is(lab, upstream):
    folder = kev_server.ensure_checkout(lab.base)
    (folder / "kev" / "serve.py").write_text("edited\n")
    with pytest.raises(kev_server.KevRefused, match="local edits"):
        kev_server.ensure_checkout(lab.base)
    assert (folder / "kev" / "serve.py").read_text() == "edited\n"


def test_a_failed_fetch_leaves_nothing_behind(lab, upstream, monkeypatch):
    monkeypatch.setattr(kev_server, "KEV_COMMIT", "0" * 40)
    with pytest.raises(kev_server.KevError, match="git fetch exited"):
        kev_server.ensure_checkout(lab.base)
    assert [p.name for p in (lab.base / "voters").iterdir()] == ["kev.lock"]
