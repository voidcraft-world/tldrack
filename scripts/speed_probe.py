"""The inside of a sealed bridge, timed: what `scripts/speed_bridge.py` cannot see from its own side of the socket.

    python scripts/speed_probe.py <this checkout>/scripts/review_double.py <the arguments of a `tldrack` command>

It is the rack's CLI for the profiled half of the `bridge` case: `review_double.py`, with the bridge that `up` starts run through
this file too. It holds no switch in the product. An uninstrumented bridge never loads it, and it runs only where
`review_double.sealed_root` lets the double run.

With `--launches` in front of the double it hears the children alone and patches nothing else, which costs a request nothing.

WHAT IT NOTES, for each request that carries `READ_HEADER`, and for each other thread by its name:

- a SPAN for each call of a `TARGETS` function: how often, its time, its time without the spans inside it, and the CPU of its
  thread for the latter. A span belongs to a group, and a group's time counts the outermost span of it alone, so a store that
  asks another store is not counted twice. A request is cut into PIECES by own time, so no nanosecond is in two of them: a span of
  `build`, `encode` or `send` is that piece, and any other is the piece it was called in;
- each SQL statement as its verb and its first table, with the time of `execute`. Rows that are fetched later are in the time of
  whoever fetches them;
- each child process at its launch, from Python's own audit event, so none is missed however short it lives. What a child
  itself starts is not seen. The time the bridge waits for it is a span.

NO ARGUMENT IS KEPT. A command is its program, and for git and tmux its verb. A statement is its verb and its table. No path, name
or value goes to the disk.

THE CLOCK is `time.monotonic_ns`, which is one clock for every process of a machine: the reader's marks and these go on one line.

A name in `TARGETS` that the product no longer has is written down as missing. Its time is then in the span around it.

Stdlib only.
"""

from __future__ import annotations

import contextlib
import functools
import importlib
import inspect
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

FOLDER = "speed-probe"
READS, TOTALS = "reads.jsonl", "totals.json"
READ_HEADER = "X-Speed-Read"
FLUSH_SECONDS = 0.5
PIECES = ("build", "encode", "send")
LAUNCHES_ONLY = "--launches"

#: `(module, attribute, label, group)`. A module is patched where the name is looked up, which for `from x import y` is the importer.
TARGETS: tuple[tuple[str, str, str, str], ...] = (
    ("tldrack.lead.service", "LeadService.state_view", "state_view", "build"),
    ("tldrack.lead.service", "LeadService._live", "_live", "build"),
    ("tldrack.lead.service", "LeadService._groups", "_groups", "build"),
    ("tldrack.lead.service", "LeadService._workers", "_workers", "build"),
    ("tldrack.lead.service", "LeadService._reviews_of", "_reviews_of", "build"),
    ("tldrack.lead.service", "LeadService._mirrored_steps", "_mirrored_steps", "build"),
    ("tldrack.lead.service", "LeadService._hold_view", "_hold_view", "build"),
    ("tldrack.lead.service", "LeadService._wake_of", "_wake_of", "build"),
    ("tldrack.lead.service", "LeadService.tick", "lead tick", "build"),
    ("tldrack.lead.plan_link", "annotate", "plan_link.annotate", "build"),
    ("tldrack.plans", "PlanStore.view", "PlanStore.view", "build"),
    ("tldrack.plans", "PlanStore.answer", "PlanStore.answer", "build"),
    ("tldrack.plans", "PlanStore.plan_for_path", "PlanStore.plan_for_path", "build"),
    ("tldrack.plans", "PlanLook._look", "PlanStore.plan_for_path", "build"),  # the same question, asked once for each path
    ("tldrack.plan_doc", "view", "plan_doc.view", "build"),
    ("tldrack.main", "list_tmux_sessions", "list_tmux_sessions", "build"),
    ("tldrack.main", "list_tmux_clients", "list_tmux_clients", "build"),
    ("tldrack.main", "merge_snapshot", "merge_snapshot", "build"),
    ("tldrack.revalidate", "etag_of", "etag", "encode"),
)
#: The same, for modules that are there only once the bridge has loaded its plugins.
PLUGIN_TARGETS: tuple[tuple[str, str, str, str], ...] = (
    ("worktree.plugin", "WorktreePlugin._state", "worktree _state", "build"),
    ("worktree.plugin", "WorktreePlugin._git_snapshot", "worktree _git_snapshot", "build"),
    ("worktree.plugin", "WorktreePlugin._state_landing", "worktree _state_landing", "build"),
    ("worktree.plugin", "WorktreePlugin._watch_trees", "worktree _watch_trees", "build"),
    ("worktree.plugin", "list_worktrees", "worktree cache miss", "build"),
    ("worktree.branches", "sweep_refs", "worktree sweep_refs", "build"),
    ("worktree.branches", "dirty_sweep", "worktree dirty_sweep", "build"),
)
#: Classes whose every public method is a span of the group `stores`: what a LEAD's card asks for once a run.
STORES = (("tldrack.lead.runs", "LeadRuns"), ("tldrack.inbox", "Inbox"), ("tldrack.lead.reviews", "LeadReviews"))
#: The modules that write a response with `json.dumps`.
ENCODERS = ("voidcraft_world_bridge.server", "tldrack.main")

#: A counter that product code keeps of itself, for the contracts of a smaller plan list and of a reuse in shadow: its name in
#: `speed_bridge.py` `CONTRACT_COUNTERS`, then the module and the function without arguments that answers the count. Empty until a change needs
#: one. A counter that nothing here answers is `not reported`, never zero.
CONTRACTS: dict[str, tuple[str, str]] = {}


# -- a name without its arguments ------------------------------------------------

#: Programs that only run the next one, with how many words each of their flags takes along.
WRAPPERS = {"nice": 1, "env": 0, "taskpolicy": 1, "nohup": 0}
#: Flags of git and tmux that take the next word along, before the verb.
TAKES_A_WORD = {
    "git": {"-C", "-c", "--git-dir", "--work-tree", "--namespace"},
    "tmux": {"-L", "-S", "-f", "-c"},
}
VERB = re.compile(r"[a-z][a-z-]{0,30}")
STATEMENT = re.compile(r"\s*([a-z]+)", re.IGNORECASE)
TABLE = re.compile(r"\b(?:from|into|update|table)\s+(?:if\s+(?:not\s+)?exists\s+)?[\"']?([a-z_][a-z0-9_]*)", re.IGNORECASE)


def command_name(argv: object) -> str:
    """`git for-each-ref`, `tmux list-panes`, `ps`: the program, and the verb of the two that have one. Pure."""
    if isinstance(argv, (str, bytes, os.PathLike)):
        words = os.fsdecode(argv).split()[:1]
    elif isinstance(argv, Sequence):
        words = [os.fsdecode(word) for word in argv if isinstance(word, (str, bytes, os.PathLike))]
    else:
        words = []
    while words and os.path.basename(words[0]) in WRAPPERS:
        takes = WRAPPERS[os.path.basename(words.pop(0))]
        while words and (words[0].startswith("-") or "=" in words[0]):
            del words[: 1 + (takes if words[0].startswith("-") else 0)]
    if not words:
        return "unknown"
    program = os.path.basename(words[0]) or "unknown"
    if program not in TAKES_A_WORD:
        return "python" if program.startswith("python") else program
    at = 1
    while at < len(words) and words[at].startswith("-"):
        at += 2 if words[at] in TAKES_A_WORD[program] else 1
    verb = words[at] if at < len(words) else ""
    return f"{program} {verb}" if VERB.fullmatch(verb) else program


def statement_name(sql: object) -> str:
    """`SELECT lead_steps`: the verb of a statement and its first table. Pure."""
    text = sql if isinstance(sql, str) else ""
    verb, table = STATEMENT.match(text), TABLE.search(text)
    return " ".join(filter(None, (verb.group(1).upper() if verb else "OTHER", table.group(1).lower() if table else "")))


def thread_name(name: str) -> str:
    """A thread's name up to its first digit or id: `review-look-17` and `review-look-18` are one kind of work. Pure."""
    found = re.match(r"[A-Za-z]+(?:[-_ ][A-Za-z]+)*(?![A-Za-z0-9])", name)
    return found.group(0) if found else "unnamed"


# -- the notes -------------------------------------------------------------------


class Notes:
    """What one request or one kind of thread did. A span is `[calls, time, own time, own CPU]` in nanoseconds."""

    def __init__(self) -> None:
        self.spans: dict[str, list[int]] = {}
        self.groups: Counter[str] = Counter()
        self.pieces: Counter[str] = Counter()
        self.statements: Counter[str] = Counter()
        self.launches: Counter[str] = Counter()
        self.cpu_ns = 0

    def add_times(self, other: Notes) -> None:
        """Take the times of `other`, which are known once its work has ended. What is counted is added as it happens (`Probe._tally`)."""
        for label, numbers in other.spans.items():
            held = self.spans.setdefault(label, [0, 0, 0, 0])
            held[:] = [a + b for a, b in zip(held, numbers)]
        self.groups.update(other.groups)
        self.pieces.update(other.pieces)
        self.cpu_ns += other.cpu_ns

    def wire(self) -> dict[str, Any]:
        return {
            "spans": {label: list(numbers) for label, numbers in self.spans.items()},
            "groups": dict(self.groups),
            "pieces": dict(self.pieces),
            "statements": dict(self.statements),
            "launches": dict(self.launches),
            "cpu_ns": self.cpu_ns,
        }


class _Open:
    """A span that has not ended."""

    __slots__ = ("began", "cpu", "group", "inner", "inner_cpu", "label", "piece")

    def __init__(self, label: str, group: str, around: str | None) -> None:
        """`around`: the piece of the span that this one is called in."""
        self.label, self.group = label, group
        self.piece = group if group in PIECES else around or "build"
        self.inner = self.inner_cpu = 0
        self.cpu = time.thread_time_ns()
        self.began = time.monotonic_ns()


class _Mine(threading.local):
    """One thread's own: its open spans, what it is noting, and how much of its CPU is noted already."""

    def __init__(self) -> None:
        self.open: list[_Open] = []
        self.notes: Notes | None = None
        self.context: str | None = None
        self.cpu_noted = 0


class Probe:
    """The notes of one bridge. Thread-safe: a thread fills its own `Notes`, and they are added up under the lock."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.missing: list[str] = []
        self._mine = _Mine()
        self._lock = threading.Lock()
        self._totals: dict[str, Notes] = {}
        self._reads: list[dict[str, Any]] = []

    # -- noting

    def _context(self) -> str:
        return self._mine.context or thread_name(threading.current_thread().name)

    def _merge(self, notes: Notes) -> None:
        cpu = time.thread_time_ns()
        notes.cpu_ns += cpu - self._mine.cpu_noted
        self._mine.cpu_noted = cpu
        context = self._context()
        with self._lock:
            self._totals.setdefault(context, Notes()).add_times(notes)

    @contextlib.contextmanager
    def span(self, label: str, group: str) -> Iterator[None]:
        mine = self._mine
        outermost = not mine.open
        if outermost and mine.notes is None:
            mine.notes = Notes()
        one = _Open(label, group, mine.open[-1].piece if mine.open else None)
        mine.open.append(one)
        try:
            yield
        finally:
            took, cpu = time.monotonic_ns() - one.began, time.thread_time_ns() - one.cpu
            mine.open.pop()
            notes = mine.notes
            if notes is not None:
                held = notes.spans.setdefault(label, [0, 0, 0, 0])
                held[0] += 1
                held[1] += 0 if any(each.label == label for each in mine.open) else took
                held[2] += took - one.inner
                held[3] += cpu - one.inner_cpu
                notes.pieces[one.piece] += took - one.inner
                if not any(each.group == group for each in mine.open):
                    notes.groups[group] += took
            if mine.open:
                mine.open[-1].inner += took
                mine.open[-1].inner_cpu += cpu
            elif mine.context is None and notes is not None:
                mine.notes = None
                self._merge(notes)

    def _tally(self, kind: str, name: str) -> None:
        """One more in the totals now: a sweep may launch hundreds of children, and end long after a window that it began in."""
        if self._mine.notes is not None:
            getattr(self._mine.notes, kind)[name] += 1
        context = self._context()
        with self._lock:
            getattr(self._totals.setdefault(context, Notes()), kind)[name] += 1

    def launched(self, argv: object) -> None:
        self._tally("launches", command_name(argv))

    def stated(self, sql: object) -> None:
        self._tally("statements", statement_name(sql))

    @contextlib.contextmanager
    def request(self, context: str, read: str | None, arrived_ns: int) -> Iterator[None]:
        """Everything this thread does until the block ends is the request's. `read`: the reader's own number for it."""
        mine = self._mine
        mine.context, mine.notes, mine.cpu_noted = context, Notes(), time.thread_time_ns()
        began = time.monotonic_ns()
        try:
            yield
        finally:
            ended, notes = time.monotonic_ns(), mine.notes
            self._merge(notes)
            mine.context = mine.notes = None
            if read is not None:
                record = {"read": read, "arrived_ns": arrived_ns, "began_ns": began, "ended_ns": ended, **notes.wire()}
                with self._lock:
                    self._reads.append(record)

    def ended_thread(self) -> None:
        """The CPU of a thread that is about to end and was not noted yet."""
        self._merge(Notes())

    # -- the disk

    def flush(self) -> None:
        with self._lock:
            reads, self._reads = self._reads, []
            contexts = {context: notes.wire() for context, notes in self._totals.items()}
        if reads:
            with (self.folder / READS).open("a", encoding="utf-8") as file:
                file.writelines(json.dumps(read) + "\n" for read in reads)
        body = {
            "at_ns": time.monotonic_ns(),
            "pid": os.getpid(),
            "missing": self.missing,
            "contexts": contexts,
            "contracts": contract_counts(),
        }
        part = self.folder / f"{TOTALS}.part"
        part.write_text(json.dumps(body), encoding="utf-8")
        part.replace(self.folder / TOTALS)

    def write_forever(self) -> None:
        while True:
            time.sleep(FLUSH_SECONDS)
            with contextlib.suppress(OSError):  # the rack's root goes away under a bridge that is being stopped
                self.flush()


def contract_counts(contracts: dict[str, tuple[str, str]] | None = None) -> dict[str, float]:
    """What the product counted of itself (`CONTRACTS`). One whose module is not loaded, or that raises, is left out."""
    found: dict[str, float] = {}
    for counter, (module, function) in (CONTRACTS if contracts is None else contracts).items():
        read = getattr(sys.modules.get(module), function, None)
        if callable(read):
            with contextlib.suppress(Exception):
                found[counter] = float(read())
    return found


# -- the patches -----------------------------------------------------------------


def wrapped(probe: Probe, function: Callable[..., Any], label: str, group: str) -> Callable[..., Any]:
    @functools.wraps(function)
    def spanned(*args: Any, **kwargs: Any) -> Any:
        with probe.span(label, group):
            return function(*args, **kwargs)

    return spanned


def patch(probe: Probe, module_name: str, attribute: str, label: str, group: str) -> bool:
    """Make `attribute` of the module, a function or `Class.method`, a span. False, and noted, when it is not there."""
    try:
        owner: Any = importlib.import_module(module_name)
        *holders, name = attribute.split(".")
        for holder in holders:
            owner = getattr(owner, holder)
        found = inspect.getattr_static(owner, name)
    except (ImportError, AttributeError):
        probe.missing.append(f"{module_name}.{attribute}")
        return False
    if isinstance(found, (staticmethod, classmethod)):
        setattr(owner, name, type(found)(wrapped(probe, found.__func__, label, group)))
    else:
        setattr(owner, name, wrapped(probe, found, label, group))
    return True


def patch_stores(probe: Probe) -> None:
    for module_name, class_name in STORES:
        try:
            owner = getattr(importlib.import_module(module_name), class_name)
        except (ImportError, AttributeError):
            probe.missing.append(f"{module_name}.{class_name}")
            continue
        for name, found in list(vars(owner).items()):
            if not name.startswith("_") and inspect.isfunction(found):
                setattr(owner, name, wrapped(probe, found, f"{class_name}.{name}", "stores"))


class EncodingJson:
    """The `json` of a module that writes responses: the same, with `dumps` a span of the group `encode`."""

    def __init__(self, probe: Probe) -> None:
        self.dumps = wrapped(probe, json.dumps, "json.dumps", "encode")

    def __getattr__(self, name: str) -> Any:
        return getattr(json, name)


def patch_sql(probe: Probe) -> None:
    """Every connection made from now on tells its statements, whatever class it is asked to be."""
    connect, kinds = sqlite3.connect, {}  # type: ignore[var-annotated]

    def telling(kind: type[sqlite3.Connection]) -> type[sqlite3.Connection]:
        def execute(self: Any, sql: str, *args: Any) -> Any:
            probe.stated(sql)
            with probe.span("sql execute", "sql"):
                return kind.execute(self, sql, *args)

        def executemany(self: Any, sql: str, *args: Any) -> Any:
            probe.stated(sql)
            with probe.span("sql execute", "sql"):
                return kind.executemany(self, sql, *args)

        return type(kind.__name__, (kind,), {"execute": execute, "executemany": executemany})

    def telling_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        kind = kwargs.get("factory") or sqlite3.Connection
        if kind not in kinds:
            kinds[kind] = telling(kind)
        kwargs["factory"] = kinds[kind]
        return connect(*args, **kwargs)

    sqlite3.connect = telling_connect  # type: ignore[assignment]


def hear_children(probe: Probe) -> None:
    """Count each launch at its audit event."""

    def heard(event: str, args: tuple[Any, ...]) -> None:
        if event == "subprocess.Popen":
            with contextlib.suppress(Exception):  # an audit hook that raises stops the launch
                probe.launched(args[1])

    sys.addaudithook(heard)


def patch_children(probe: Probe) -> None:
    """Count each launch, and make a span of the time the bridge gives to starting and awaiting a child."""

    def timed(name: str) -> None:
        method = getattr(subprocess.Popen, name)

        @functools.wraps(method)
        def spanned(self: Any, *args: Any, **kwargs: Any) -> Any:
            argv = (args[0] if args else kwargs.get("args")) if name == "__init__" else self.args
            with probe.span(f"child: {command_name(argv)}", "child"):
                return method(self, *args, **kwargs)

        setattr(subprocess.Popen, name, spanned)

    for name in ("__init__", "communicate", "wait"):
        timed(name)
    hear_children(probe)


class TimedWriter:
    """A handler's `wfile`, each write a span of the group `send`."""

    def __init__(self, probe: Probe, file: Any) -> None:
        self._file = file
        self.write = wrapped(probe, file.write, "socket write", "send")
        self.flush = wrapped(probe, file.flush, "socket write", "send")

    def __getattr__(self, name: str) -> Any:
        return getattr(self._file, name)


def route_of(method: str, path: str, known: set[str]) -> str:
    """The request without its query. A path that names no route could hold a name: it is `other`. Pure."""
    path = urlsplit(path).path
    return f"{method} {path if path in known or re.fullmatch('/plugin/[a-z-]+/[a-z-]+', path) else 'other'}"


def patch_handler(probe: Probe, handler: Any) -> Any:
    """The bridge's request handler, with its two verbs a request each. What builds the other three routes is in `TARGETS`."""
    known = {"/snapshot", *handler.GET_ROUTES, *handler.POST_ROUTES}
    setup = handler.setup

    def timed_setup(self: Any) -> None:
        self.speed_arrived_ns = time.monotonic_ns()
        setup(self)
        self.wfile = TimedWriter(probe, self.wfile)

    def requested(verb: str) -> Callable[[Any], None]:
        method = getattr(handler, verb)

        def answered(self: Any) -> None:
            with probe.request(route_of(verb[3:], self.path, known), self.headers.get(READ_HEADER), self.speed_arrived_ns):
                method(self)

        return answered

    handler.setup = timed_setup
    for verb in ("do_GET", "do_POST"):
        setattr(handler, verb, requested(verb))
    handler.snapshot_payload = wrapped(probe, handler.snapshot_payload, "snapshot_payload", "build")
    return handler


def install(bridge: Any, folder: Path, *, launches_only: bool = False) -> Probe:
    """Patch the bridge of this process, before it starts, and write what it does into `folder` every `FLUSH_SECONDS`."""
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name in (READS, TOTALS):
        (folder / name).unlink(missing_ok=True)
    probe = Probe(folder)
    writer = threading.Thread(target=probe.write_forever, name="speed-probe", daemon=True)
    if launches_only:
        hear_children(probe)
        writer.start()
        return probe
    for target in TARGETS:
        patch(probe, *target)
    patch_stores(probe)
    patch_sql(probe)
    patch_children(probe)
    for module_name in ENCODERS:
        importlib.import_module(module_name).json = EncodingJson(probe)

    build, load_plugins, run = bridge.build_status_handler, bridge.load_rack_plugins, threading.Thread.run

    def built(*args: Any, **kwargs: Any) -> Any:
        return patch_handler(probe, build(*args, **kwargs))

    def loaded(*args: Any, **kwargs: Any) -> Any:
        found = load_plugins(*args, **kwargs)
        for target in PLUGIN_TARGETS:
            patch(probe, *target)
        return found

    def ran(self: threading.Thread) -> None:
        try:
            run(self)
        finally:
            probe.ended_thread()

    bridge.build_status_handler, bridge.load_rack_plugins = built, loaded
    threading.Thread.run = ran  # type: ignore[method-assign]
    writer.start()
    return probe


def runs_the_bridge(arguments: Sequence[str]) -> bool:
    """Whether a `tldrack` command line is the server itself and not one of its commands, such as `up` or `kill`. Pure."""
    return not arguments or arguments[0].startswith("-")


def main() -> None:
    options = [LAUNCHES_ONLY] if sys.argv[1:2] == [LAUNCHES_ONLY] else []
    del sys.argv[1 : 1 + len(options)]
    if len(sys.argv) < 2:
        sys.exit("speed-probe: name scripts/review_double.py, then a tldrack command")
    here, double_path = Path(__file__).resolve(), Path(sys.argv[1]).resolve()
    sys.path.insert(0, str(double_path.parent))
    import dev_rack
    import review_double

    try:
        root = review_double.sealed_root(dict(os.environ))
    except dev_rack.RackError as refused:
        sys.exit(f"speed-probe: {refused}")
    from tldrack import ensure
    from tldrack import main as bridge

    serve = bridge.main

    def probed() -> None:
        doubled = ensure.bridge_argv

        def bridge_argv(python: str, *rest: Any) -> list[str]:
            """The double's own line, with this file in front of it."""
            argv = doubled(python, *rest)
            return [argv[0], str(here), *options, *argv[1:]]

        ensure.bridge_argv = bridge_argv
        if runs_the_bridge(sys.argv[1:]):
            install(bridge, root / FOLDER, launches_only=bool(options))
        serve()

    bridge.main = probed  # type: ignore[assignment]
    sys.argv[:2] = [str(double_path)]
    review_double.main()


if __name__ == "__main__":
    main()
