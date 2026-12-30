"""`laya-lab kev`: Kev, a small open decision model, run from its own pinned checkout and stopped again.

    laya-lab kev                 start Kev-0.8B, ask it one invented case, stop it
    laya-lab kev 4b              the same with Kev-4B
    laya-lab kev /path/to/run    the same with a local checkpoint (a folder holding `head.pt`)

    with kev_server.serve(base, "0.8b") as kev:      # what a lab command that scores Kev uses
        infer.predict_noul(kev.router(), "kev-0.8b", states, question)

- **Pinned, never bundled.** Kev (`KEV_REPO`, Apache-2.0: NOTICE) is not on PyPI, so it is a checkout at `KEV_COMMIT` in
  `<laya store>/voters/kev`, with the dependencies its own `uv.lock` names. Only `CHECKOUT_PARTS` are written: the rest
  of that repository is its authors' run records. A checkout with local edits is refused, never reset; a clean one at another
  commit moves to the pin. The released weights are pinned by Hub commit (`SIZES`), adapter and base alike.
- **Loopback, and nothing of the operator's goes along.** The states are the operator's own closing messages. The server
  binds 127.0.0.1, gets an environment of `ENV_KEPT` names only (no token, no `KEV_*` setting), and runs with the Hub
  offline once its weights are on disk.
- **Its port is never anyone else's.** This process binds the port, the child serves on that very socket (`BOOTSTRAP`),
  and this process keeps it until `stop`: no other program can answer there, before the server is up or after a crash.
- **Or it runs beside Laya**, for `kev_live.py` alone: `serve(offline=True, slot=…)` fetches nothing, refuses when a part is
  missing, and holds what that module gives it in place of the gpu slot.
- **It takes its turn.** The checkout is made first, then the gpu slot is held for as long as the server lives
  (`infer.hold_device`), and a caller's rows pause for the live rack like any lab job's. A command that already
  holds the slot keeps it when Kev stops.
- **Refused when the machine is short.** `MIN_FREE_GB` of disk stays free after whatever has to be downloaded, and the
  size's `memory_gb` must be available once it is Kev's turn. The refusal says how much is missing.
- **Ready means named.** kev.serve quietly serves another folder when the one it was given has no `head.pt`, so a server
  that answers is not enough: `/v1/models` must name the run that was asked for.
- **Exactly the process it started.** The server is one child in its own process group, and `stop` ends that group. The
  child also watches a pipe this process holds (`BOOTSTRAP`): when this process dies in a way no `finally` sees, the
  pipe closes and the child exits.

Exit 0 (it answered and stopped) · 1 it did not start, or did not answer · 3 refused (short of disk or memory, an
unknown size, an edited checkout) · 75 the gpu slot is held.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path

from laya_lab import siblings  # noqa: F401  (puts laya_bridge and tldrack on sys.path)
from laya_lab import infer
from laya_lab.data import make_private_dirs, open_private
from laya_bridge import install
from laya_bridge.model_env import MODEL_ENV
from tldrack import open_work

FAILED = 1
REFUSED = 3

KEV_REPO = "https://github.com/jaredpalmer/kev.git"
#: The one commit that runs. Moving it is a reviewed change: the checkout follows on the next start.
KEV_COMMIT = "c81e69a95987f5bc66e42914492c4e1da675b98e"
CHECKOUT_PARTS = ("kev", "scripts")
VOTERS_DIRNAME = "voters"
CHECKOUT_NAME = "kev"
LOG_NAME = "kev-serve.log"

LOOPBACK = "127.0.0.1"
#: Disk that must still be free after a start, and what a first checkout with its environment takes.
MIN_FREE_GB = 8.0
CHECKOUT_GB = 2.0
GB = 1000**3
GIT_TIMEOUT_S = 300.0
SYNC_TIMEOUT_S = 1800.0
#: From disk a size loads in seconds; a first start downloads its weights.
START_TIMEOUT_S = 300.0
DOWNLOAD_TIMEOUT_S = 3600.0
READY_POLL_S = 0.25
READY_REQUEST_S = 2.0
STOP_TIMEOUT_S = 10.0

#: What git, uv and the server inherit of this process's environment. Everything else, tokens included, stays here.
ENV_KEPT = (
    "PATH",
    "HOME",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "XDG_CACHE_HOME",
    "HF_HOME",
    "HF_HUB_CACHE",
    "UV_CACHE_DIR",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "HTTPS_PROXY",
    "https_proxy",
)

#: The first lines of every program of Kev's this lab starts: a thread ends the process when stdin closes, which is when
#: the process that started it is gone.
WATCH = """\
import os, runpy, sys, threading
def watch():
    while os.read(0, 1): pass
    os._exit(0)
threading.Thread(target=watch, daemon=True).start()
"""
#: Runs `kev.serve` as its own `python -m` would, but for `WATCH` and one change: uvicorn serves on the inherited socket
#: (the first argument) where kev.serve asks it to bind a host and port.
BOOTSTRAP = f"""\
{WATCH}
import socket
bound = socket.socket(fileno=int(sys.argv.pop(1)))
import uvicorn
uvicorn.run = lambda app, **_: uvicorn.Server(uvicorn.Config(app)).run(sockets=[bound])
runpy.run_module("kev.serve", run_name="__main__", alter_sys=True)
"""

#: An invented turn end that leaves work open.
INVENTED_CASE = (
    "The export button works and its tests pass. The help page is not started yet, and I need your answer on the file "
    "name before I can finish."
)


class KevError(Exception):
    """Kev did not start or did not answer as itself."""

    code = FAILED


class KevRefused(KevError):
    """Kev was not started: the machine, the target or the checkout says no."""

    code = REFUSED


class ShortOfMemory(KevRefused):
    """Not now: another try may find the memory free."""


class ShortOfDisk(KevRefused):
    """Not now: another try may find the disk free."""


@dataclass(frozen=True)
class Size:
    """A released Kev: its adapter and base, each at one Hub commit. `memory_gb`: the process on Apple Silicon at an
    8,192-token state (Kev's model cards: 5.3 and 11.9), rounded up. `download_gb`: adapter and base together."""

    repo: str
    revision: str
    base: str
    base_revision: str
    memory_gb: float
    download_gb: float


SIZES = {
    "0.8b": Size(
        repo="jaredpalmer/kev-0.8b",
        revision="bf75a6a8848ea6960ff2ed108d9ed44c2941174f",
        base="Qwen/Qwen3.5-0.8B-Base",
        base_revision="dc7cdfe2ee4154fa7e30f5b51ca41bfa40174e68",
        memory_gb=6.0,
        download_gb=1.8,
    ),
    "4b": Size(
        repo="jaredpalmer/kev-4b",
        revision="6cfce5c2fa4b4bd64026336ab649c5ca78857d52",
        base="Qwen/Qwen3.5-4B-Base",
        base_revision="1001bb4d826a52d1f399e183466143f4da7b741b",
        memory_gb=13.0,
        download_gb=9.5,
    ),
}


@dataclass(frozen=True)
class Target:
    """What to serve: `run` is what kev.serve is given and what `/v1/models` must name back."""

    name: str
    run: str
    size: Size
    local: bool


def resolve_target(which: str) -> Target:
    """A size's name, or a local checkpoint folder (its size is read off the base its adapter names)."""
    size = SIZES.get(which.lower())
    if size is not None:
        return Target(f"kev-{which.lower()}", f"{size.repo}@{size.revision}", size, local=False)
    folder = Path(which).expanduser()
    if not folder.is_dir():
        raise KevRefused(f"{which!r} is neither a size ({', '.join(SIZES)}) nor a checkpoint folder")
    if not (folder / "head.pt").is_file():
        raise KevRefused(f"{folder.name} holds no head.pt: it is not a Kev checkpoint")
    try:
        base = json.loads((folder / "adapter_config.json").read_text(encoding="utf-8")).get("base_model_name_or_path")
    except (OSError, ValueError, AttributeError):
        base = None
    size = next((size for size in SIZES.values() if size.base == base), None)
    if size is None:
        raise KevRefused(f"{folder.name} is not an adapter on {' or '.join(s.base for s in SIZES.values())}")
    return Target(folder.name, str(folder.resolve()), size, local=True)


def kept_env(env: Mapping[str, str] = os.environ) -> dict[str, str]:
    return {name: env[name] for name in ENV_KEPT if name in env}


# ── what the machine has ──────────────────────────────────────────────────────


def hub_cache(env: Mapping[str, str] = os.environ) -> Path:
    """Where huggingface_hub keeps its snapshots, by its own order."""
    if env.get("HF_HUB_CACHE"):
        return Path(env["HF_HUB_CACHE"]).expanduser()
    if env.get("HF_HOME"):
        return Path(env["HF_HOME"]).expanduser() / "hub"
    return Path(env.get("XDG_CACHE_HOME") or Path.home() / ".cache").expanduser() / "huggingface" / "hub"


def _snapshot(repo: str, revision: str) -> Path:
    return hub_cache() / f"models--{repo.replace('/', '--')}" / "snapshots" / revision


def _base_cached(size: Size) -> bool:
    """Every weight file the base's index names is on disk: an interrupted download leaves some of them."""
    folder = _snapshot(size.base, size.base_revision)
    try:
        index = json.loads((folder / "model.safetensors.index.json").read_text(encoding="utf-8"))
        return all((folder / name).is_file() for name in set(index["weight_map"].values()))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def weights_cached(target: Target) -> bool:
    adapter = _snapshot(target.size.repo, target.size.revision)
    released = (adapter / "head.pt").is_file() and (adapter / "adapter_model.safetensors").is_file()
    return (target.local or released) and _base_cached(target.size)


def free_disk_gb(path: Path) -> float:
    """Free space on the volume `path` is, or will be, on."""
    while not path.exists():
        path = path.parent
    return shutil.disk_usage(path).free / GB


def available_memory_gb() -> float | None:
    """Memory a new process can take without pushing the rest out, by the kernel's own estimate; None when unreadable."""
    try:
        if sys.platform == "darwin":
            done = subprocess.run(
                ["sysctl", "-n", "kern.memorystatus_level", "hw.memsize"], capture_output=True, text=True, timeout=5, check=True
            )
            percent, total = (int(word) for word in done.stdout.split())
            return percent / 100 * total / GB
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024 / GB
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def require_disk(base: Path, target: Target) -> None:
    needs = {"the checkout": (base, 0.0 if (checkout_dir(base) / ".venv").is_dir() else CHECKOUT_GB)}
    needs["the weights"] = (hub_cache(), 0.0 if weights_cached(target) else target.size.download_gb)
    # Both on one volume in every ordinary setup, so each volume is asked for the sum: never too little.
    need = MIN_FREE_GB + sum(gb for _path, gb in needs.values())
    for what, (path, _gb) in needs.items():
        free = free_disk_gb(path)
        if free < need:
            raise ShortOfDisk(
                f"{target.name} needs {need:.1f} GB of free disk where {what} go ({MIN_FREE_GB:.0f} stay free), and {free:.1f} "
                f"is free: {need - free:.1f} GB short"
            )


def require_memory(name: str, need: float) -> None:
    free = available_memory_gb()
    if free is None:
        raise ShortOfMemory("this machine's available memory cannot be read")
    if free < need:
        raise ShortOfMemory(f"{name} needs {need:.1f} GB of memory and {free:.1f} is available: {need - free:.1f} GB short")


# ── the checkout ──────────────────────────────────────────────────────────────


def checkout_dir(base: Path) -> Path:
    return base / VOTERS_DIRNAME / CHECKOUT_NAME


def _run(argv: list[str], cwd: Path, timeout: float, what: str) -> str:
    try:
        done = subprocess.run(
            argv,
            cwd=cwd,
            env={**kept_env(), "GIT_TERMINAL_PROMPT": "0"},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise KevError(f"{what} failed ({type(error).__name__})") from None
    if done.returncode != 0:
        said = [line for line in done.stderr.splitlines() if line.strip()]
        raise KevError(f"{what} exited {done.returncode}: {infer.why_line(ValueError(said[-1] if said else 'no message'))}")
    return done.stdout.strip()


def _git(folder: Path, *args: str) -> str:
    """git in `folder`, with no hook of the operator's: a pinned checkout is never code of theirs."""
    return _run(["git", "-c", "core.hooksPath=/dev/null", *args], folder, GIT_TIMEOUT_S, f"git {args[0]}")


def _check_out_pin(folder: Path) -> None:
    # By the remote's name: the checkout below asks it for the blobs this filter leaves out.
    _git(folder, "remote", "set-url", "origin", KEV_REPO)
    _git(folder, "fetch", "--quiet", "--depth", "1", "--filter=blob:none", "origin", KEV_COMMIT)
    _git(folder, "sparse-checkout", "set", *CHECKOUT_PARTS)
    _git(folder, "checkout", "--quiet", "--detach", KEV_COMMIT)


def require_installed(base: Path, target: Target) -> None:
    """KevRefused unless a start would download nothing: the checkout with its environment, and the weights."""
    if not (checkout_dir(base) / ".venv" / "bin" / "python").exists() or not weights_cached(target):
        raise KevRefused(f"{target.name} is not on this machine whole: `laya-lab kev` fetches what is missing")


def ensure_checkout(base: Path, say: Callable[[str], None] = print, *, offline: bool = False) -> Path:
    """Kev at the pin with its environment built, made or moved there as needed. One process at a time does this.
    `offline`: what would need the network is refused."""
    folder = checkout_dir(base)
    make_private_dirs(folder.parent)
    lock = infer.FileLock.take(folder.parent / f"{CHECKOUT_NAME}.lock", "laya-lab kev")
    try:
        if not os.path.lexists(folder):
            if offline:
                raise KevRefused("there is no checkout of Kev: `laya-lab kev` makes it")
            say(f"[laya-lab] kev: checking out {KEV_COMMIT[:12]}")
            fresh = folder.parent / f".{CHECKOUT_NAME}-{os.getpid()}"
            fresh.mkdir(mode=0o700)
            try:
                _git(fresh, "init", "--quiet")
                _git(fresh, "remote", "add", "origin", KEV_REPO)
                _check_out_pin(fresh)
                os.rename(fresh, folder)
            finally:
                shutil.rmtree(fresh, ignore_errors=True)
        elif folder.is_symlink() or not (folder / ".git").is_dir():
            raise KevRefused(f"{VOTERS_DIRNAME}/{CHECKOUT_NAME} is not a checkout this command made: move it aside")
        if _git(folder, "status", "--porcelain", "--untracked-files=no"):
            raise KevRefused(f"{VOTERS_DIRNAME}/{CHECKOUT_NAME} has local edits: a pinned checkout runs as published")
        if _git(folder, "rev-parse", "HEAD") != KEV_COMMIT:
            if offline:
                raise KevRefused(f"the checkout of Kev is not at {KEV_COMMIT[:12]}: `laya-lab kev` moves it there")
            say(f"[laya-lab] kev: moving the checkout to {KEV_COMMIT[:12]}")
            _check_out_pin(folder)
        uv = install.find_uv()
        if uv is None:
            raise KevRefused("uv was not found: Kev's environment is built with it")
        sync = [uv, "sync", "--quiet", "--frozen", "--no-dev", "--extra", "serve", *(["--offline"] if offline else [])]
        _run(sync, folder, SYNC_TIMEOUT_S, "uv sync")
    finally:
        lock.release()
    return folder


# ── a program of Kev's ────────────────────────────────────────────────────────


def child_env(offline: bool) -> dict[str, str]:
    """What a program of Kev's runs with: `ENV_KEPT` names only, and with `offline` no Hub."""
    env = {**kept_env(), **MODEL_ENV, "PYTHONUNBUFFERED": "1", "HF_HUB_DISABLE_TELEMETRY": "1"}
    return {**env, "HF_HUB_OFFLINE": "1"} if offline else env


def last_words(log: Path) -> str:
    """The last line of a program's log, as one line that is safe to print."""
    try:
        said = [line for line in log.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]
    except OSError:
        said = []
    return infer.why_line(ValueError(said[-1])) if said else "it said nothing"


def end_group(proc: subprocess.Popen[bytes]) -> None:
    """Ends the process group `proc` leads and reaps it. One that already ended is left alone."""
    for sign in (signal.SIGTERM, signal.SIGKILL):
        if proc.poll() is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, sign)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(STOP_TIMEOUT_S)


@contextlib.contextmanager
def gpu_slot(gb: float, name: str) -> Iterator[None]:
    """The gpu slot for the length of the block. A command that already held it keeps it."""
    held = infer.hold_device("auto", gb=gb, models=[name])
    try:
        yield
    finally:
        if not held.reentered:
            infer.HELD.pop("gpu", None)
            held.release()


# ── the server ────────────────────────────────────────────────────────────────


@dataclass
class KevServer:
    """One running kev.serve: this process's child, and the only thing `stop` ends."""

    name: str
    url: str
    run: str
    proc: subprocess.Popen[bytes]
    log: Path
    bound: socket.socket

    def router(self) -> infer.EndpointRouter:
        return infer.EndpointRouter(self.url)

    def named_runs(self) -> list[str] | None:
        """The runs `/v1/models` names; None while nothing answers there."""
        try:
            with infer.LOOPBACK_OPENER.open(f"{self.url}/v1/models", timeout=READY_REQUEST_S) as reply:
                payload = json.loads(reply.read())
        except urllib.error.HTTPError as error:
            raise KevError(f"{self.name}: /v1/models answered HTTP {error.code}") from None
        except (OSError, ValueError):
            return None
        cards = payload.get("models") if isinstance(payload, dict) else None
        cards = cards if isinstance(cards, list) else []
        return [str(card["run"]) for card in cards if isinstance(card, dict) and "run" in card]

    def wait_ready(self, timeout: float, waiting: Callable[[], None] = lambda: None) -> None:
        """Until `/v1/models` names `run`; KevError when the server ends, names another run, or takes too long. `waiting` is
        called at every look, and gives up by raising."""
        deadline = time.monotonic() + timeout
        while True:
            waiting()
            if (code := self.proc.poll()) is not None:
                raise KevError(f"{self.name} ended with {code} before it was ready: {last_words(self.log)}")
            named = self.named_runs()
            if named is not None:
                if self.run in named:
                    return
                raise KevError(f"the server names {', '.join(sorted(set(named))) or 'no run'}, not {self.run}")
            if time.monotonic() >= deadline:
                raise KevError(f"{self.name} was not ready after {timeout:.0f} s: {last_words(self.log)}")
            time.sleep(READY_POLL_S)

    def stop(self) -> None:
        """Ends the server's process group and reaps it. A server that already ended is left alone."""
        try:
            end_group(self.proc)
        finally:
            self.bound.close()
            if self.proc.stdin is not None:
                self.proc.stdin.close()


def start(base: Path, checkout: Path, target: Target) -> KevServer:
    """kev.serve for `target`, not yet ready, on a loopback port this process has bound for it."""
    log = base / VOTERS_DIRNAME / LOG_NAME
    bound = socket.socket()
    bound.bind((LOOPBACK, 0))  # not listening: until the server does, a connection is refused, not left hanging
    port = bound.getsockname()[1]
    argv = [str(checkout / ".venv" / "bin" / "python"), "-c", BOOTSTRAP, str(bound.fileno())]
    argv += ["--run", target.run, "--host", LOOPBACK, "--port", str(port)]
    with open_private(log, "w") as out:
        try:
            proc = subprocess.Popen(
                argv,
                cwd=checkout,
                env=child_env(offline=weights_cached(target)),
                stdin=subprocess.PIPE,
                stdout=out,
                stderr=out,
                start_new_session=True,
                pass_fds=(bound.fileno(),),
            )
        except OSError as error:
            bound.close()
            raise KevError(f"{target.name} did not start ({type(error).__name__})") from None
    return KevServer(target.name, f"http://{LOOPBACK}:{port}", target.run, proc, log, bound)


@contextlib.contextmanager
def serve(
    base: Path,
    which: str,
    say: Callable[[str], None] = print,
    *,
    slot: Callable[[float, str], AbstractContextManager[None]] = gpu_slot,
    offline: bool = False,
    waiting: Callable[[], None] = lambda: None,
) -> Iterator[KevServer]:
    """A ready Kev for the length of the block, holding the gpu slot, or what `slot` takes. KevError (KevRefused) when it
    cannot be had. `offline` downloads nothing (`require_installed`); `waiting`: `KevServer.wait_ready`."""
    target = resolve_target(which)
    if offline:
        require_installed(base, target)
    require_disk(base, target)
    checkout = ensure_checkout(base, say, offline=offline)
    with slot(target.size.memory_gb, target.name):
        require_disk(base, target)  # again: the checkout took some, and the wait for the slot may have been long
        require_memory(target.name, target.size.memory_gb)
        timeout = START_TIMEOUT_S if weights_cached(target) else DOWNLOAD_TIMEOUT_S
        server = start(base, checkout, target)
        try:
            server.wait_ready(timeout, waiting)
            yield server
        finally:
            server.stop()


def run(base: Path, which: str) -> int:
    """Start, one invented case, stop. The answer is printed after the server has ended."""
    try:
        with serve(base, which) as kev:
            began = time.perf_counter()
            state = open_work.decide_state(INVENTED_CASE)
            try:
                [p] = infer.predict_noul(kev.router(), kev.name, [state], open_work.OPEN_WORK_QUESTION)
            except ValueError as error:  # the router: no answer, or not a probability
                raise KevError(infer.why_line(error)) from None
            ms = (time.perf_counter() - began) * 1000
    except KevError as error:
        print(f"[laya-lab] kev: {error}", file=sys.stderr)
        return error.code
    print(f"[laya-lab] {kev.name} · p(open) {p:.3f} on one invented open case · {ms:.0f} ms · stopped (pid {kev.proc.pid})")
    return 0
