"""Who can answer a study's questions, and what the paid ones may cost. The collector: `decisions.py`.

A voter has `identity(dataset, asked)`: the `IDENTITY` fields of its fingerprint, each a short string, `UNSTATED` where
the voter cannot say. It has `predict(dataset, state, asked, raw)`, which returns `{"answers": {id: {"noul": p}}}`.
`voter_of` builds one from its entry in a study's config (`decisions.py` § THE CONFIG).

PRIVATE ROWS NEVER LEAVE. A hosted voter answers the public sets by name and refuses every other one before it opens a
connection. Everything else is in process or on loopback, through `infer.EndpointRouter`.

MONEY (`Spend`). `<laya store>/evals/decisions/spend.jsonl` has one line per hosted request, for every run and study
together. The line is written BEFORE the request goes out, at the most that request could cost (`most_it_costs`), and
rewritten in place with the billed cost once a reply says it. So a killed process, a timeout, a refused reply or one
billed at nothing stays charged at the most, and two collectors see each other's requests. A request whose most would
take the total past `BUDGET_USD` is never sent. Lines are `WIDTH` bytes, padded, so the rewrite never moves another one.

THE TOTAL IS NEVER READ LOW. `spend-count.json` beside the ledger holds how many lines and how much money it had at
least. Each write keeps the ledger at or above that count whatever moment it is killed, so a ledger below it was cut,
edited or deleted, and is refused; so is one with no count, and none at all beside hosted answers. The one damage a kill
can do is a last line written in part: it counts as the most one request may cost (`MOST_ONE_USD`).
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import http.client
import inspect
import json
import math
import os
import platform
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

from laya_lab import data, floor, golden, infer, kev_server, registry
from laya_bridge import files, paths, rows
from tldrack import open_work, transcript

WORK = golden.SUITES["agent-open-work"]
PUBLIC_SETS = ("golden", "long", "intent", "matched", "signals")
IDENTITY = ("revision", "runtime", "precision", "device")
UNSTATED = "unstated"
#: What a built-in Laya model answers as (`infer.checkpoint_digest`); a fine-tune is a digest of its weights.
BUILTIN_REVISION = re.compile(r"[a-z-]+\.laya-[0-9][0-9A-Za-z.+-]*")
#: An endpoint's `record` when it serves a released model, tuned on nothing of the operator's.
RELEASED = "released"

BUDGET_USD = 5.0
WIDTH = 256
#: A request's most: a flat part, and a price per byte of its body. A token is at least one byte. The dearest decision
#: model OpenRouter listed on 2026-12-22 asked 0.24 USD per million tokens or 0.001 USD per request.
MOST_FLAT_USD = 0.002
MOST_USD_PER_BYTE = 0.25e-6
#: No larger request is sent, so no request may cost more than `MOST_ONE_USD`.
BODY_CAP = 65536
MOST_ONE_USD = MOST_FLAT_USD + BODY_CAP * MOST_USD_PER_BYTE
NANO = 1_000_000_000
#: Where a hosted request goes on openrouter.ai unless the study's config says otherwise: the path the first study used.
HOSTED_PATH = "/api/alpha/decisions"
REPLY_CAP = 65536
#: `spend-count.json` for a ledger a person has put right: whatever its lines hold, and the next request counts them.
COUNT_AGAIN = '{"lines": 0, "nanos": 0}'
ATTEMPTS = 4
RETRIED = (429, 500, 502, 503, 504)


#: What the floor's fit runs on.
FITTED_WITH = f"numpy-{np.__version__} python-{platform.python_version()}"


class LedgerRefused(ValueError):
    """The spend ledger may read low. Its message is several lines: what to check and how to recover."""


class BudgetReached(ValueError):
    """The next hosted request could take the total past `BUDGET_USD`."""


def most_it_costs(body: bytes) -> float:
    return MOST_FLAT_USD + len(body) * MOST_USD_PER_BYTE


def spend_path(base: Path) -> Path:
    return base / "evals" / "decisions" / "spend.jsonl"


def nanos(usd: float) -> int:
    return math.ceil(usd * NANO)


class Held(NamedTuple):
    """What the ledger holds, in billionths of a USD, so that sums are exact."""

    lines: int
    nanos: int
    #: Where its last whole line ends.
    end: int
    #: A last line written in part follows.
    torn: bool


class Spend:
    """The ledger of hosted requests (the module note's MONEY and THE TOTAL IS NEVER READ LOW)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.count_path = path.with_name("spend-count.json")

    @contextlib.contextmanager
    def _locked(self) -> Iterator[int]:
        if not self.path.exists():
            self._missing()  # refused, not started again
        data.make_private_dirs(self.path.parent)
        fd = files.open_regular(self.path, os.O_RDWR | os.O_CREAT)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield fd
        finally:
            os.close(fd)

    def _missing(self) -> Held | None:
        """What a ledger that is not there holds: nothing, or a refusal when it went missing. None when another process
        has just made the first request."""
        try:
            return self._read(b"")
        except ValueError:
            if self.path.exists():
                return None
            raise

    @staticmethod
    def _bytes(fd: int) -> bytes:
        return os.pread(fd, os.fstat(fd).st_size, 0)

    def _damaged(self, how: str) -> LedgerRefused:
        return LedgerRefused(
            f"the spend ledger {how}, so no hosted request is sent.\n"
            f"Check {self.path}: every line is {WIDTH} bytes, a request's JSON padded with spaces, and their `usd` add up to at"
            " least what openrouter.ai says the key has spent.\n"
            "To recover, cut off what is not a whole line, add a line with any cost that is missing, then write"
            f" {COUNT_AGAIN} to {self.count_path}."
        )

    def _usd_of(self, line: bytes) -> int:
        try:
            row = files.loads(line) if line.endswith(b"\n") and line.count(b"\n") == 1 else None
        except ValueError:
            row = None
        usd = row.get("usd") if isinstance(row, dict) else None
        if usd is None or not files.is_number(usd) or usd < 0:
            raise self._damaged("holds a line that is not a cost")
        return round(usd * NANO)

    def _answered(self) -> bool:
        """Whether a run beside the ledger holds a hosted voter's answers. (The first study's own files are from before
        there was a ledger, and name no runtime.)"""
        for path in self.path.parent.glob("*/*.jsonl"):
            with path.open("rb") as handle:
                if b'"runtime": "openrouter' in handle.readline(REPLY_CAP):
                    return True
        return False

    def _read(self, raw: bytes) -> Held:
        end = len(raw) - len(raw) % WIDTH
        total = sum(self._usd_of(raw[start : start + WIDTH]) for start in range(0, end, WIDTH))
        torn = raw[end:]
        if torn:
            if not torn.startswith(b"{") or b"\n" in torn:
                raise self._damaged("ends in bytes that no request wrote")
            total += nanos(MOST_ONE_USD)
        held = Held(end // WIDTH + bool(torn), total, end, bool(torn))
        text = files.read_capped(self.count_path, 1024)
        if text is None:
            if held.lines:
                raise self._damaged("has lost its count")
        else:
            try:
                count = files.loads(text)
            except ValueError:
                count = None
            if not isinstance(count, dict) or not all(files.is_count(count.get(key)) for key in ("lines", "nanos")):
                raise self._damaged("has a count that cannot be read")
            if held.lines < count["lines"] or held.nanos < count["nanos"]:
                raise self._damaged("holds less than it did")
        if not held.lines and self._answered():
            raise self._damaged("is missing, and there are hosted answers")
        return held

    def _count(self, lines: int, total: int) -> None:
        data.atomic_write_text(self.count_path, data.jsonl_line({"lines": lines, "nanos": total}))

    @staticmethod
    def _write(fd: int, lines: bytes, place: int) -> None:
        os.pwrite(fd, lines, place)
        os.fsync(fd)

    @staticmethod
    def _line(model: str, cost: int, billed: bool) -> bytes:
        at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        line = json.dumps({"at": at, "model": model, "usd": cost / NANO, "billed": billed}).encode()
        if len(line) >= WIDTH:
            raise ValueError("a hosted model's name is too long for the spend ledger")
        return line.ljust(WIDTH - 1) + b"\n"

    def total(self) -> float:
        if not self.path.exists() and (nothing := self._missing()) is not None:
            return nothing.nanos / NANO
        with self._locked() as fd:
            return self._read(self._bytes(fd)).nanos / NANO

    def hold(self, model: str, usd: float) -> int:
        """Charge the next request's most and return its line's place, or raise `BudgetReached`."""
        with self._locked() as fd:
            held, cost = self._read(self._bytes(fd)), nanos(usd)
            if held.nanos + cost > nanos(BUDGET_USD):
                spent = held.nanos / NANO
                raise BudgetReached(f"{spent:.4f} of {BUDGET_USD:.2f} USD is spent: the next request could pass it")
            line = self._line(model, cost, False)
            repair = self._line("torn", nanos(MOST_ONE_USD), False) if held.torn else b""
            if not held.lines:
                self._count(0, 0)
            self._write(fd, repair + line, held.end)
            self._count(held.lines + 1, held.nanos + cost)
            return held.end + len(repair)

    def settle(self, place: int, model: str, usd: float) -> None:
        """What the request at `place` was billed, in place of its most. Of the ledger and its count, the one that must
        not end up below the other is written so that a kill in between leaves the ledger the higher."""
        with self._locked() as fd:
            raw, cost = self._bytes(fd), nanos(usd)
            held, before = self._read(raw), self._usd_of(raw[place : place + WIDTH])
            count = (held.lines, held.nanos - before + cost)
            if cost < before:
                self._count(*count)
            self._write(fd, self._line(model, cost, True), place)
            if cost >= before:
                self._count(*count)


def stated(value: object) -> str:
    return value if isinstance(value, str) and value else UNSTATED


def setting(name: str) -> str:
    """A variable this command needs. One that no header can carry is refused here, because the HTTP client's own error
    would print it."""
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"set {name} for this command")
    if not re.fullmatch(r"[\x21-\x7e]+", value):
        raise ValueError(f"{name} holds a space, a line break or a letter outside ASCII: set it again")
    return value


def code_digest(*parts: Any) -> str:
    """The identity of the modules and classes that answer: their source."""
    return hashlib.sha256("\0".join(inspect.getsource(part) for part in parts).encode()).hexdigest()[:16]


def folder_digest(folder: Path) -> str:
    """The identity of a local checkpoint folder: its files' names and bytes."""
    found = hashlib.sha256()
    names = sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file())
    if not names:
        raise ValueError("the local checkpoint folder is missing or empty")
    for name in names:
        with (folder / name).open("rb") as handle:
            found.update(f"{name}\0{hashlib.file_digest(handle, 'sha256').hexdigest()}\n".encode())
    return f"sha256:{found.hexdigest()[:16]}"


class Voter(ABC):
    #: Answers the one served question only.
    one_question = False
    #: Reads the open-work sets only.
    work_only = False
    #: Asks another of its models the intent question, so its two kinds of set have a revision each.
    own_intent_model = False
    cost = 0.0

    @abstractmethod
    def identity(self, dataset: str, asked: Mapping[str, Any]) -> dict[str, str]:
        """The `IDENTITY` fields of what answers `dataset`; a revision not known yet is empty."""

    @abstractmethod
    def predict(self, dataset: str, state: Any, asked: Mapping[str, Any], raw: Any = None) -> dict:
        """One reply to every question of `asked`."""

    @classmethod
    def reads(cls, dataset: str, raw: Any) -> Any:
        """What its answer takes from a row's raw state, which the row itself does not show. None for nothing."""
        return None

    def pids(self) -> list[int]:
        """The processes on this machine that answer, for whoever measures them. Empty when that is not known."""
        return [os.getpid()]

    def close(self) -> None:  # noqa: B027  (most voters hold nothing to close)
        """Let go of the connection, when there is one."""


class Hosted(Voter):
    """An OpenRouter decision model. Its revision is known from its first reply, and every later reply must repeat it.
    One direct connection: a redirect is an error, so the credential goes nowhere else."""

    def __init__(self, model: str, spend: Spend, path: str = HOSTED_PATH) -> None:
        self.model, self.spend, self.path, self.revision = model, spend, path, ""
        self.headers = {"Content-Type": "application/json", "Authorization": "Bearer " + setting("OPENROUTER_API_KEY")}
        self.conn = http.client.HTTPSConnection("openrouter.ai", timeout=60)

    def identity(self, dataset: str, asked: Mapping[str, Any]) -> dict[str, str]:
        return {"revision": self.revision, "runtime": f"openrouter{self.path}", "precision": UNSTATED, "device": "hosted"}

    def attempt(self, body: bytes) -> dict | None:
        """One request, charged before it goes out; None when it may be tried again. A reply that names no cost, or a
        cost of nothing, stays charged at the most."""
        if len(body) > BODY_CAP:
            raise ValueError("too large a hosted request")
        most = most_it_costs(body)
        place = self.spend.hold(self.model, most)
        self.conn.request("POST", self.path, body, self.headers)
        response = self.conn.getresponse()
        raw = response.read(REPLY_CAP + 1)
        if len(raw) > REPLY_CAP:
            raise ValueError("oversized response")
        if response.status in RETRIED:
            return None
        if response.status != 200:
            raise ValueError(f"decision endpoint HTTP {response.status}")
        reply = files.loads(raw)
        if not isinstance(reply, dict):
            raise ValueError("invalid response")
        usage = reply.get("usage")
        cost = usage.get("cost") if isinstance(usage, dict) else None
        if cost is None or not files.is_number(cost) or cost < 0:
            raise ValueError("invalid cost")
        if cost > 0:
            self.spend.settle(place, self.model, cost)
        self.cost += cost or most
        if cost > most:
            raise ValueError("a hosted request cost more than its most: raise MOST_USD_PER_BYTE before the next one")
        return reply

    def request(self, body: bytes) -> dict:
        for attempt in range(ATTEMPTS):
            try:
                reply = self.attempt(body)
                if reply is not None:
                    return reply
            except (OSError, http.client.HTTPException):
                if attempt == ATTEMPTS - 1:
                    raise
            self.conn.close()
            time.sleep(2**attempt)
        raise ValueError("decision endpoint unavailable")

    def predict(self, dataset: str, state: Any, asked: Mapping[str, Any], raw: Any = None) -> dict:
        if dataset not in PUBLIC_SETS:
            raise ValueError("refused nonpublic set")
        reply = self.request(json.dumps({"model": self.model, "state": state, "questions": dict(asked)}).encode())
        revision = reply.get("model")
        if (
            not isinstance(revision, str)
            or not (revision == self.model or revision.startswith(self.model + "-"))
            or (self.revision and self.revision != revision)
        ):
            raise ValueError("unexpected hosted model")
        self.revision = revision
        return reply

    def pids(self) -> list[int]:
        return []

    def close(self) -> None:
        self.conn.close()


class Routed(Voter):
    """A server on this machine, asked through `infer.EndpointRouter`. What it runs is known when it is opened."""

    stated: dict[str, str]
    router: infer.EndpointRouter

    def pids(self) -> list[int]:
        return []

    def identity(self, dataset: str, asked: Mapping[str, Any]) -> dict[str, str]:
        return dict(self.stated)

    def predict(self, dataset: str, state: Any, asked: Mapping[str, Any], raw: Any = None) -> dict:
        return self.router.predict(state, asked)


class Kev(Routed):
    """Kev, started from its pinned checkout for as long as this voter is open, holding the gpu slot
    (`kev_server.serve`): a released size, or a checkpoint folder of the laya store. A size's revision is its Hub
    commit; a folder's is its files' digest, because its path says nothing of what is in it. `how`: `kev_server.serve`'s
    own options, for the one caller that is no lab job (`kev_live.py`)."""

    def __init__(self, entry: Mapping[str, str], base: Path, **how: Any) -> None:
        folder = base / entry["folder"] if "folder" in entry else None
        revision = folder_digest(folder) if folder else None
        self.held = contextlib.ExitStack()
        try:
            server = self.held.enter_context(kev_server.serve(base, str(folder) if folder else entry["size"], **how))
            self.server, self.router = server, server.router()
            card = self._card(server)
        except BaseException:
            self.close()
            raise
        self.stated = {
            "revision": revision or server.run,
            "runtime": f"kev-{stated(card.get('backend'))}@{kev_server.KEV_COMMIT[:12]}",
            "precision": stated(card.get("dtype")),
            "device": stated(card.get("device")),
        }

    def pids(self) -> list[int]:
        return [self.server.proc.pid]

    @staticmethod
    def _card(server: kev_server.KevServer) -> dict[str, Any]:
        """What the running server says of the run it was started for."""
        with infer.LOOPBACK_OPENER.open(f"{server.url}/v1/models", timeout=kev_server.READY_REQUEST_S) as reply:
            found = files.loads(reply.read(REPLY_CAP))
        cards = found.get("models") if isinstance(found, dict) else None
        cards = cards if isinstance(cards, list) else []
        return next((card for card in cards if isinstance(card, dict) and card.get("run") == server.run), {})

    def close(self) -> None:
        self.held.close()


class Loopback(Routed):
    """Any other `/v1/systemone` server on this machine, started by someone else: it takes no gpu slot, and it cannot say
    what it runs, so its config entry must. Its `record` says what it trained on: `RELEASED`, or the folder of the laya
    store its training record is beside. With neither it has no private figure."""

    def __init__(self, entry: Mapping[str, Any]) -> None:
        self.stated = {key: entry.get(key, UNSTATED) for key in IDENTITY}
        self.router = infer.EndpointRouter(entry["url"], model=entry.get("model"))


class Laya(Voter):
    """A Laya checkpoint in process: `model` is what `registry.resolve_model` takes. The intent question always asks the
    base model, as the rack does."""

    own_intent_model = True

    def __init__(self, model: str, device: str, base: Path) -> None:
        self.model, path = registry.resolve_model(base, WORK.surface, model)
        if model == registry.SERVED and path is None:
            raise ValueError("no fine-tune served")
        digests = {"english": infer.checkpoint_digest("english", None), self.model: infer.checkpoint_digest(self.model, path)}
        if None in digests.values():
            raise ValueError("a Laya checkpoint has no readable revision")
        self.digests = digests
        #: Whether the store can say what it trained on. A built-in model trained on nothing of the operator's.
        self.recorded = path is None or rows.checkpoint_keys(base, path.name) is not None
        self.router = infer.open_router(base, device, {"english": None, self.model: path})

    def _asks(self, dataset: str) -> str:
        return "english" if dataset == "intent" else self.model

    def identity(self, dataset: str, asked: Mapping[str, Any]) -> dict[str, str]:
        if dataset not in PUBLIC_SETS and not self.recorded:
            raise ValueError(f"{self.model} has no training record: it may have trained on these private rows")
        # The router's own agent says where it landed: `auto`, and a device that is not there, both resolve at load.
        agent = self.router.load(self._asks(dataset))
        return {
            "revision": str(self.digests[self._asks(dataset)]),
            "runtime": f"laya-{infer.laya_version()}",
            "precision": str(agent.dtype_for(len(asked))).removeprefix("torch."),
            "device": str(agent.device),
        }

    def predict(self, dataset: str, state: Any, asked: Mapping[str, Any], raw: Any = None) -> dict:
        return self.router.predict(state, asked, model=self._asks(dataset))

    def close(self) -> None:
        """Frees its weights: the next voter of one command may be a larger model."""
        if hasattr(self.router, "unload"):
            self.router.unload()


def floor_rows(texts: Sequence[str], labels: Sequence[bool]) -> str:
    """The identity of the rows the floor was fitted on."""
    return hashlib.sha256(json.dumps([texts, labels]).encode()).hexdigest()[:16]


class Floor(Voter):
    """The TF-IDF floor, fitted on the served checkpoint's own training rows (`floor.py`)."""

    one_question = True
    work_only = True

    def __init__(self, base: Path) -> None:
        _name, path = registry.resolve_model(base, WORK.surface, registry.SERVED)
        if path is None:
            raise ValueError("no fine-tune served: the floor trains on the served checkpoint's rows")
        texts, labels = floor.checkpoint_rows(base, path.name)
        self.router = floor.FloorRouter(floor.fit(texts, labels, WORK.false_warning_cost))
        self.revision = f"tfidf-logistic:{floor_rows(texts, labels)}:{code_digest(floor, Floor)}"

    def identity(self, dataset: str, asked: Mapping[str, Any]) -> dict[str, str]:
        return {"revision": self.revision, "runtime": FITTED_WITH, "precision": "float64", "device": "cpu"}

    def predict(self, dataset: str, state: Any, asked: Mapping[str, Any], raw: Any = None) -> dict:
        return self.router.predict(state, asked)


class Rules(Voter):
    """What the rack can tell without a model: a closing whose last line asks something is open
    (`transcript.ends_on_question`), and a prompt that asks something wants an answer (`open_work.asks_question`)."""

    one_question = True

    def __init__(self) -> None:
        self.revision = f"rules:{code_digest(Rules, open_work, transcript)}"

    def identity(self, dataset: str, asked: Mapping[str, Any]) -> dict[str, str]:
        return {"revision": self.revision, "runtime": "tldrack", "precision": "exact", "device": "cpu"}

    @classmethod
    def reads(cls, dataset: str, raw: Any) -> Any:
        if not isinstance(raw, Mapping):
            raise ValueError("the rules read a row's raw state")
        return raw["request" if dataset == "intent" else "hand_off"]

    def predict(self, dataset: str, state: Any, asked: Mapping[str, Any], raw: Any = None) -> dict:
        text = self.reads(dataset, raw)
        says = open_work.asks_question(text) if dataset == "intent" else transcript.ends_on_question(text)
        return {"answers": {name: {"noul": 1.0 if says else 0.0} for name in asked}}


class Record(NamedTuple):
    """The keys of the private rows that shaped a voter: none for a released model and for the rules."""

    trained: frozenset[str] = frozenset()
    #: The rows its temperature was fitted on, or its training step chosen on. None when its record does not say.
    calibrated: frozenset[str] | None = frozenset()


def trained_on(entry: Mapping[str, Any], revision: str, base: Path) -> Record | None:
    """What shaped the voter that answered as `revision`. None when that cannot be known, and then no private row may score it."""
    kind = entry["kind"]
    if kind == "laya":
        if BUILTIN_REVISION.fullmatch(revision):
            return Record()
        # By the revision, not the alias: the alias may name another checkpoint since.
        found = registry.available_checkpoints(base, WORK.surface).items()
        return next((_record(path) for name, path in found if infer.checkpoint_digest(name, path) == revision), None)
    if kind == "kev" and "folder" in entry:
        folder = base / entry["folder"]
        if folder.is_dir():
            return _record(folder) if folder_digest(folder) == revision else None
        if folder.exists() or folder.is_symlink():
            return None
        from laya_lab import kev_train

        report = kev_train.training_report(folder)
        return _record(folder) if report and revision and report.get("revision") == revision else None
    if kind == "endpoint":
        said = entry.get("record")
        return Record() if said == RELEASED else _record(base / said) if said else None
    if kind == "floor":
        _name, path = registry.resolve_model(base, WORK.surface, registry.SERVED)
        same = path is not None and floor_rows(*floor.checkpoint_rows(base, path.name)) == revision.split(":")[1]
        fitted_on = _record(path) if path is not None and same else None
        return fitted_on and Record(fitted_on.trained)  # the checkpoint's calibration is not the floor's
    return Record()


def _record(model: Path) -> Record | None:
    """An empty record is no record: a tuned model trained on something. Laya's trainer fits its temperatures on
    `eval.jsonl`. One that keeps a `validation.jsonl` calibrated on that and only scored `eval.jsonl`."""
    trained = rows.record_keys(model)
    if not trained:
        return None
    validated = (rows.record_folder(model) / "validation.jsonl").exists()
    return Record(trained, rows.record_keys(model, "validation.jsonl" if validated else "eval.jsonl"))


def voter_of(entry: Mapping[str, Any], *, device: str, base: Path | None = None, hosted_path: str = HOSTED_PATH) -> Voter:
    """The voter a checked config entry names. Opens its connection or its model."""
    base = paths.laya_dir() if base is None else base
    kind = entry["kind"]
    if kind == "hosted":
        model = setting(entry["model_env"]) if "model_env" in entry else entry["model"]
        return Hosted(model, Spend(spend_path(base)), hosted_path)
    if kind == "kev":
        return Kev(entry, base)
    if kind == "endpoint":
        return Loopback(entry)
    if kind == "laya":
        return Laya(entry["model"], device, base)
    return Floor(base) if kind == "floor" else Rules()
