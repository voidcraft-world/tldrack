"""Asking Laya, the way laya-serve asks it: one `Router`, one `predict` per state. torch loads lazily.

`golden`, `sweep` and `review-open-work` all predict through here, so a golden report, a held-out
sweep and the deck's scores are the same numbers for the same text. `open_router` registers the
fine-tunes in `models.json` exactly as the bridge serves them, plus any unregistered checkpoint a
command names (`--model <checkpoint folder>`, `golden --all-checkpoints`).

It also takes the machine's resource lease before a model loads, when one is configured (`hold_slot`): the gpu slot,
one `ROUTER_TARGET_GB` per target the command loads, so a lab run never lands beside another large model. A scheduled
command steps aside between predictions while live work or load wants the machine (`yield_point`). The protocol:
owned by `laya_lab/lease.py` — see the note there.

THE GPU GUARD is what the gpu slot is when no lease is configured (`GpuGuard`): one lab GPU job at a time on this
machine, and it takes turns with the live rack. The lock is `flock` on `<laya store>/gpu.lock`, so the kernel frees it
however its holder dies, and every worktree that shares the store shares the lock. A second job waits, naming the
holder; a scheduled one gives up after `SCHEDULED_WAIT_S` and exits LEASE_REFUSED_EXIT. Between rows the holder pauses
while the live rack is being answered or answered slowly (`latency.LivePressure` reads both). A fit has no rows: `train`
holds the lock and never pauses, and `kev-train` pauses between two layers, for a verdict in flight alone
(`kev_train.Turns`).

KEV BESIDE LAYA (`kev_live.py`) is a model in memory that is no lab job: nobody waits for its answers, so it never holds the
gpu slot, and gives its memory back in the middle of a batch when a job wants it. Two locks make that safe whichever comes first. A job takes the slot, then
waits for `KEV_LOCK_NAME`, which the reader holds for as long as Kev is in memory (`_wait_for_kev`): so by the time a job
reads the free memory, Kev's is free. The reader takes that lock, then looks at `gpu.lock` (`gpu_is_taken`), and again all
the while. A job under a configured lease holds no guard, so it marks `gpu.lock` as shared for as long as it has the slot
(`MarkedLease`).
"""

from __future__ import annotations

import atexit
import fcntl
import hashlib
import ipaddress
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, ClassVar

from laya_lab import siblings  # noqa: F401  (puts laya_bridge on sys.path)
from laya_lab import lease as lease_seam
from laya_bridge import env_names, files
from laya_bridge.files import clip
from laya_bridge.paths import laya_local_model_id, registry_view

#: A refused lease exits 75 (sysexits' EX_TEMPFAIL): a busy machine, never a failed run.
LEASE_REFUSED_EXIT = 75
#: How long a SCHEDULED command (the lease's `LEASE_SCHEDULED_ENV` is "1", set by its scheduler) queues for its slot; by
#: hand it never waits.
SCHEDULED_WAIT_S = 600.0
#: `should_yield`'s code for a live verdict being answered right now (`latency.LivePressure`).
IN_FLIGHT = "in_flight"
#: A torch run on `--device cpu` claims this many cores of the cpu slot.
LAB_CPU_CORES = 4


WHY_MAX = 200


def why_line(error: BaseException) -> str:
    """A step's failure as one line, `$HOME` folded to `~`: a report never carries a home path."""
    text = str(error) or type(error).__name__
    return clip(text.replace(str(Path.home()), "~").splitlines()[0] if text else type(error).__name__, WHY_MAX)


def lease_module() -> Any:
    """The lease in force, or its no-lease answer: owned by `laya_lab/lease.py` — see the note there."""
    return lease_seam.module()


#: Seconds between two tries at a lock another process holds.
LOCK_POLL_S = 0.5
#: What a lock file says of its holder is one short JSON line.
LOCK_NOTE_MAX = 512


class FileLock:
    """An exclusive `flock` on `path`, held until `release` or until this process ends, however it ends. The file stays:
    unlinking a lock file lets two holders lock two different inodes. Its text names the holder, for whoever waits."""

    def __init__(self, path: Path, fd: int) -> None:
        self.path, self._fd = path, fd

    @classmethod
    def take(cls, path: Path, holder: str, *, wait_s: float | None = None) -> FileLock:
        """Waits up to `wait_s` seconds (None: until it is free), saying once who has it. `lease.LeaseRefused` past that."""
        fd = files.open_regular(path, os.O_RDWR | os.O_CREAT)
        try:
            deadline, told = None if wait_s is None else time.monotonic() + wait_s, False
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    held_by = cls._note(fd)
                if deadline is not None and time.monotonic() >= deadline:
                    raise lease_seam.LeaseRefused(f"{path.name} is held by {held_by}")
                if not told:
                    print(f"[laya-lab] waiting: {path.name} is held by {held_by}", file=sys.stderr, flush=True)
                    told = True
                time.sleep(LOCK_POLL_S)
            os.ftruncate(fd, 0)
            os.pwrite(fd, json.dumps({"holder": holder, "pid": os.getpid()}).encode("utf-8")[:LOCK_NOTE_MAX], 0)
        except BaseException:
            os.close(fd)
            raise
        return cls(path, fd)

    @staticmethod
    def _note(fd: int) -> str:
        """`<holder> (pid N)`; a holder between its lock and its note reads as another job."""
        try:
            note = json.loads(os.pread(fd, LOCK_NOTE_MAX, 0))
            return f"{clip(str(note['holder']), WHY_MAX)} (pid {int(note['pid'])})"
        except (OSError, ValueError, KeyError, TypeError):
            return "another job"

    @classmethod
    def share(cls, path: Path) -> FileLock | None:
        """A shared hold on `path`, beside other shared ones; None while somebody holds it alone. It names nobody."""
        fd = files.open_regular(path, os.O_RDWR | os.O_CREAT)
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return None
        return cls(path, fd)

    @staticmethod
    def is_held(path: Path) -> bool:
        """Whether another process holds `path`, alone or shared. A look: it has the lock for microseconds and writes nothing."""
        try:
            fd = files.open_regular(path, os.O_RDWR)
        except FileNotFoundError:
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        finally:
            os.close(fd)
        return False

    def fileno(self) -> int:
        """The lock's open file: a process that inherits it holds the lock too, and the last of them to end frees it."""
        return self._fd

    def release(self) -> bool:
        if self._fd < 0:
            return False
        os.close(self._fd)
        self._fd = -1
        return True


class GpuGuard:
    """The gpu slot with no lease configured, shaped like a lease's `held` (the module note owns what it does)."""

    #: The lock this process holds, by lock file: `flock` would make a second take in one process wait for itself.
    TAKEN: ClassVar[dict[Path, FileLock]] = {}
    LOCK_NAME = "gpu.lock"
    #: Seconds between two looks at the live rack: while running, and while paused. A look costs tens of milliseconds.
    poll_s = 0.25

    def __init__(self, lock: FileLock, pressure: Callable[[], tuple[str, str] | None], *, reentered: bool) -> None:
        self.lock, self.reentered = lock, reentered
        self._pressure = pressure
        self._next_look = 0.0

    @classmethod
    def take(cls, holder: str, *, wait_s: float | None) -> GpuGuard:
        from laya_lab.latency import LivePressure  # latency.py imports this module
        from laya_lab.registry import base_dir

        base = base_dir()
        path = base / cls.LOCK_NAME
        held = cls.TAKEN.get(path)
        if held is not None:
            return cls(held, LivePressure(base), reentered=True)
        try:
            cls.TAKEN[path] = lock = FileLock.take(path, holder, wait_s=wait_s)
        except (OSError, files.SourceError) as error:
            raise SystemExit(f"[laya-lab] cannot lock {path.name} in the laya store ({type(error).__name__})") from None
        return cls(lock, LivePressure(base), reentered=False)

    @classmethod
    def adopt(cls, fd: int) -> GpuGuard:
        """The slot of the process that started this one, by the lock file it handed down (`FileLock.fileno`). This process
        pauses for the live rack as the slot's holder does, takes the slot again freely, and never gives it back."""
        from laya_lab.latency import LivePressure
        from laya_lab.registry import base_dir

        base = base_dir()
        path = base / cls.LOCK_NAME
        cls.TAKEN[path] = lock = FileLock(path, fd)
        HELD["gpu"] = guard = cls(lock, LivePressure(base), reentered=True)
        return guard

    def release(self) -> bool:
        """Frees the slot. Only the first take owns it: a re-entrant one releases nothing."""
        if self.reentered:
            return False
        if self.TAKEN.get(self.lock.path) is self.lock:
            del self.TAKEN[self.lock.path]
        return self.lock.release()

    def should_yield(self) -> tuple[str, str] | None:
        now = time.monotonic()
        if now < self._next_look:
            return None
        reason = self._pressure()
        if reason is None:
            self._next_look = now + self.poll_s
        return reason


#: Held by the reader of `kev_live.py` while Kev is in memory (KEV BESIDE LAYA of the module note).
KEV_LOCK_NAME = "kev-live.lock"
#: The most a job waits for it: the reader sees the job within a second, and stopping Kev takes `kev_server.STOP_TIMEOUT_S`
#: twice at worst.
KEV_LEAVES_S = 45.0


def gpu_is_taken(base: Path) -> bool:
    """Whether a lab job has the gpu slot, with a lease configured or not."""
    return FileLock.is_held(base / GpuGuard.LOCK_NAME)


def _wait_for_kev(base: Path, holder: str) -> None:
    """Until the reader has let Kev go. One that does not costs the job a wait and never the job itself."""
    path = base / KEV_LOCK_NAME
    if not path.exists():
        return
    try:
        FileLock.take(path, holder, wait_s=KEV_LEAVES_S).release()
    except (lease_seam.LeaseRefused, OSError, files.SourceError) as error:
        print(f"[laya-lab] Kev beside Laya is still in memory: {why_line(error)}", file=sys.stderr, flush=True)


class MarkedLease:
    """A configured lease's gpu ticket, and the shared mark on `gpu.lock` that goes back with it."""

    def __init__(self, held: Any, mark: FileLock | None) -> None:
        self._held, self._mark = held, mark

    def __getattr__(self, name: str) -> Any:
        return getattr(self._held, name)

    def release(self) -> bool:
        if self._mark is not None:
            self._mark.release()
        return bool(self._held.release())


#: The leases this command holds, by slot (`hold_slot`): `yield_point` asks them between units of work.
HELD: dict[str, Any] = {}


def hold_slot(slot: str, kind: str, units: float, models: Sequence[str] = ()) -> Any:
    """Takes `units` of `slot` for this command until the process ends, or exits LEASE_REFUSED_EXIT saying who holds
    it. The holder is the command (`laya-lab golden`); a second take in the same command is re-entrant. With no lease
    configured the gpu slot is the GPU guard (the module note); every other slot is free."""
    lease = lease_module()
    holder = "laya-lab " + (sys.argv[1] if len(sys.argv) > 1 else "")
    scheduled = env_names.read(os.environ, lease.LEASE_SCHEDULED_ENV) == "1"
    held: Any
    try:
        if slot == "gpu" and lease is lease_seam:
            held = GpuGuard.take(holder, wait_s=SCHEDULED_WAIT_S if scheduled else None)
        else:
            held = lease.take(slot, units, holder, kind=kind, models=list(models), wait_s=SCHEDULED_WAIT_S if scheduled else 0.0)
    except lease.LeaseRefused as refused:
        print(f"[laya-lab] {refused} (exit {LEASE_REFUSED_EXIT}: try again once it is free)", file=sys.stderr)
        raise SystemExit(LEASE_REFUSED_EXIT) from None
    if slot == "gpu" and not held.reentered:
        from laya_lab.registry import base_dir  # registry.py imports this module

        base = base_dir()
        if lease is not lease_seam:
            held = MarkedLease(held, FileLock.share(base / GpuGuard.LOCK_NAME))
        _wait_for_kev(base, holder)
    if not held.reentered and HELD.get(slot) is not held:
        HELD[slot] = held
        atexit.register(held.release)
    return held


def release_slots() -> None:
    """Gives back the gpu and cpu slots this command holds, once its models are unloaded. A second take in one process
    keeps the first one's units, so a command whose next model is larger releases first, then asks for what it needs."""
    for slot in ("gpu", "cpu"):
        held = HELD.pop(slot, None)
        if held is not None:
            held.release()


def yield_point(sleep: Callable[[float], None] | None = None) -> None:
    """Between units of a command's work: wait while live work (a rack verdict, the next-step chip) or load wants the
    machine back (the held slot's `should_yield`), then carry on. Never aborts. A configured lease asks only a SCHEDULED
    command to wait; the GPU guard asks every command. A pause for a verdict in flight is over in well under a second and
    comes with every one, so it is not announced."""
    for held in list(HELD.values()):
        told = False
        while (reason := held.should_yield()) is not None:
            if not told and reason[0] != IN_FLIGHT:
                print(f"[laya-lab] paused: {reason[1]}", file=sys.stderr, flush=True)
                told = True
            (sleep or time.sleep)(getattr(held, "poll_s", None) or lease_module().WAIT_POLL_S)


def hold_device(device: str, *, targets: int = 1, gb: float | None = None, models: Sequence[str] = ()) -> Any:
    """The slot a torch command on `device` holds: the gpu slot (`gb`, else `targets` router targets) on mps or
    auto, the cpu slot on cpu."""
    if device == "cpu":
        return hold_slot("cpu", "cpu", LAB_CPU_CORES, models)
    return hold_slot("gpu", "mps", gb if gb is not None else lease_module().router_gb(targets), models)


#: Per decision: a small local decoder can take seconds on a long state.
ENDPOINT_TIMEOUT_SECONDS = 120.0
LOOPBACK_NAMES = ("localhost",)


def is_loopback_url(url: str) -> bool:
    """`http(s)://` on this machine only. A golden or held-out text is the operator's own closing message,
    so an endpoint voter never sends one off the machine."""
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or not host:
        return False
    if host in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an HTTPError: a loopback server never gets to name another host."""

    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


#: The one opener for a loopback server. urllib's own reads `http_proxy` and the system's proxy settings, which would
#: hand the operator's text to the proxy.
LOOPBACK_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)


class EndpointRouter:
    """Any `/v1/systemone` server (another local model, a future fine-tune), shaped like `laya.Router`
    so `predict_noul` — and every command built on it — scores it unchanged. Loopback only.

    `predict`'s `model` is the caller's NAME for this voter and is not forwarded; `model` here is what
    the server is asked for, when it serves more than one."""

    def __init__(self, url: str, *, model: str | None = None, timeout: float = ENDPOINT_TIMEOUT_SECONDS) -> None:
        if not is_loopback_url(url):
            raise ValueError(f"{url} is not a loopback URL: an endpoint voter never sends a text off this machine")
        base = url.rstrip("/")
        self.url = base if base.endswith("/v1/systemone") else f"{base}/v1/systemone"
        self.model = model
        self.timeout = timeout
        self.loaded_revisions: dict[str, str | None] = {}

    def predict(self, state: Any, questions: Mapping[str, Any], model: str | None = None) -> dict:
        body: dict[str, Any] = {"state": state, "questions": dict(questions)}
        if self.model:
            body["model"] = self.model
        request = urllib.request.Request(self.url, json.dumps(body).encode("utf-8"), {"Content-Type": "application/json"})
        try:
            with LOOPBACK_OPENER.open(request, timeout=self.timeout) as reply:
                payload = json.loads(reply.read())
        except urllib.error.HTTPError as error:
            raise ValueError(f"{self.url} answered HTTP {error.code}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            raise ValueError(f"{self.url} is unreachable ({error}); is the server up?") from None
        if not isinstance(payload, dict) or not isinstance(payload.get("answers"), dict):
            raise ValueError(f"{self.url} answered without an `answers` object")
        return payload


def open_router(base: Path, device: str, extra: Mapping[str, Path | None] | None = None) -> Any:
    """A Router over the registered fine-tunes and `extra`, with the lease held for the targets the command will load."""
    import laya

    hold_device(device, targets=len(extra or {}) or 1, models=list(extra or {}))
    models = {name: entry["path"] for name, entry in registry_view(base)["models"].items()}
    models.update({name: str(path) for name, path in (extra or {}).items() if path is not None})
    return laya.Router(models=models, device=device, preload=False)


def predict_noul(router: Any, model: str, states: Sequence[Any], question: Mapping[str, Any]) -> list[float]:
    """`p(yes)` per state, in order. A missing or non-probability answer stops the run (ValueError)."""
    out: list[float] = []
    for state in states:
        yield_point()
        answer = router.predict(state, {"q": dict(question)}, model=model)["answers"]["q"]
        p = answer.get("noul") if isinstance(answer, Mapping) else None
        if isinstance(p, bool) or not isinstance(p, (int, float)) or not math.isfinite(p) or not 0 <= p <= 1:
            raise ValueError(f"{model} answered {p!r}, not a probability")
        out.append(float(p))
    return out


#: Beside a checkpoint's weights: their sha256, keyed by the weights' size and mtime, so a 1.6 GB file is hashed once.
DIGEST_SIDECAR = "laya-lab-digest.json"
WEIGHTS_FILE = "model.safetensors"
HASH_CHUNK = 8 * 1024 * 1024


def laya_version() -> str | None:
    from importlib import metadata

    try:
        return metadata.version("laya")
    except metadata.PackageNotFoundError:
        return None


def checkpoint_digest(name: str, path: Path | None) -> str | None:
    """THE identity a report, a score and a shadow row are keyed by (with the device and the case): what would make
    the same name answer differently is in it. A fine-tune is `sha256:<16 hex>` of its weights (cached beside them in
    DIGEST_SIDECAR, re-hashed when their size or mtime moves); a built-in is pinned by the laya release that serves it
    (`english.laya-<version>`). None when it cannot be read: such a row is never reused."""
    if path is None:
        version = laya_version()
        return f"{name}.laya-{version}" if version else None
    weights = Path(path) / WEIGHTS_FILE
    sidecar = Path(path) / DIGEST_SIDECAR
    try:
        stat = weights.stat()
    except OSError:
        return None
    stamp = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    try:
        held = json.loads(sidecar.read_text(encoding="utf-8"))
        if isinstance(held, dict) and held.get("stamp") == stamp and isinstance(held.get("sha256"), str):
            return f"sha256:{held['sha256'][:16]}"
    except (OSError, ValueError):
        pass
    digest = hashlib.sha256()
    try:
        with weights.open("rb") as handle:
            while chunk := handle.read(HASH_CHUNK):
                digest.update(chunk)
    except OSError:
        return None
    from laya_lab.data import atomic_write_text

    try:
        atomic_write_text(sidecar, json.dumps({"stamp": stamp, "sha256": digest.hexdigest()}) + "\n")
    except OSError:
        pass  # a read-only folder still gets its digest, just not cached
    return f"sha256:{digest.hexdigest()[:16]}"


def checkpoint_stamp(base: Path, router: Any, name: str, path: Path | None) -> dict[str, Any]:
    """`{name, path, revision, model_id, registered, digest}` of what answered: `name` is the checkpoint
    FOLDER (None for a built-in), `path` relative to `base`. Read after that model has predicted,
    so `revision` is the Hub commit it actually loaded (None for a local folder). `digest`: `checkpoint_digest`."""
    revision = (getattr(router, "loaded_revisions", None) or {}).get(name)
    revision = revision if isinstance(revision, str) and revision else None
    relative = None
    if path is not None:
        try:
            relative = Path(path).resolve().relative_to(base.resolve()).as_posix()
        except ValueError:
            relative = None
    entry = registry_view(base)["models"].get(name)
    return {
        "name": Path(path).name if path is not None else None,
        "path": relative,
        "revision": revision,
        "model_id": laya_local_model_id(name, revision=revision, path=str(path) if path is not None else None),
        "registered": entry is not None and path is not None and entry["path"] == str(Path(path).resolve()),
        "digest": checkpoint_digest(name, path),
    }
