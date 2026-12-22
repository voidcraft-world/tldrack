"""Who can answer a study's questions, and what the paid ones may cost. The collector: `decisions.py`.

A voter has `identity(dataset, asked)`: the `IDENTITY` fields of its fingerprint, each a short string, `UNSTATED` where
the voter cannot say. It has `predict(dataset, state, asked, raw)`, which returns `{"answers": {id: {"noul": p}}}`.
`voter_of` builds one from its entry in a study's config (`decisions.py` § THE CONFIG).

PRIVATE ROWS NEVER LEAVE. A hosted voter answers the public sets by name and refuses every other one before it opens a
connection. Everything else is in process or on loopback.

MONEY (`Spend`). `<laya store>/evals/decisions/spend.jsonl` has one line per hosted request, for every run and study
together. The line is written BEFORE the request goes out, at the most that request could cost (`most_it_costs`), and
rewritten in place with the billed cost once a reply says it. So a killed process, a timeout or a refused reply stays
charged at the most, and two collectors see each other's requests. A request whose most would take the total past
`BUDGET_USD` is never sent. Lines are `WIDTH` bytes, padded, so the rewrite never moves another one.
"""

from __future__ import annotations

import fcntl
import hashlib
import http.client
import json
import math
import os
import time
from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from laya_lab import data, floor, golden, infer, registry
from laya_bridge import files, paths
from tldrack import open_work, transcript

WORK = golden.SUITES["agent-open-work"]
PUBLIC_SETS = ("golden", "long", "intent")
IDENTITY = ("revision", "runtime", "precision", "device")
UNSTATED = "unstated"
#: A kev-<size> of this release, as its server names the run.
KEV_RUN = "jaredpalmer/kev-{size}@v1.0"

BUDGET_USD = 5.0
WIDTH = 256
#: A request's most: a flat part, and a price per byte of its body. A token is at least one byte. The dearest decision
#: model OpenRouter listed on 2026-12-22 asked 0.24 USD per million tokens or 0.001 USD per request.
MOST_FLAT_USD = 0.002
MOST_USD_PER_BYTE = 0.25e-6
RETRIED = (429, 500, 502, 503, 504)


class BudgetReached(ValueError):
    """The next hosted request could take the total past `BUDGET_USD`."""


def most_it_costs(body: bytes) -> float:
    return MOST_FLAT_USD + len(body) * MOST_USD_PER_BYTE


def spend_path(base: Path) -> Path:
    return base / "evals" / "decisions" / "spend.jsonl"


class Spend:
    """The ledger of hosted requests (the module note's MONEY)."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def _locked(self) -> Iterator[int]:
        data.make_private_dirs(self.path.parent)
        fd = files.open_regular(self.path, os.O_RDWR | os.O_CREAT)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield fd
        finally:
            os.close(fd)

    @staticmethod
    def _read(fd: int) -> tuple[float, int]:
        """`(total USD, where the next line goes)`. A torn last line was never followed by its request, so it is
        written over. A whole line that will not read stops the run: a total is never guessed low."""
        raw = os.pread(fd, os.fstat(fd).st_size, 0)
        end = len(raw) - len(raw) % WIDTH
        total = 0.0
        for start in range(0, end, WIDTH):
            row = files.loads(raw[start : start + WIDTH])
            usd = row.get("usd") if isinstance(row, dict) else None
            if usd is None or not files.is_number(usd) or usd < 0:
                raise ValueError("spend.jsonl holds a line that is not a cost")
            total += usd
        return total, end

    @staticmethod
    def _line(model: str, usd: float, billed: bool) -> bytes:
        at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        row = {"at": at, "model": model, "usd": math.ceil(usd * 1e9) / 1e9, "billed": billed}
        line = json.dumps(row).encode()
        if len(line) >= WIDTH:
            raise ValueError("a hosted model's name is too long for the spend ledger")
        return line.ljust(WIDTH - 1) + b"\n"

    def total(self) -> float:
        if not self.path.exists():
            return 0.0
        with self._locked() as fd:
            return self._read(fd)[0]

    def hold(self, model: str, usd: float) -> int:
        """Charge the next request's most and return its line's place, or raise `BudgetReached`."""
        with self._locked() as fd:
            total, end = self._read(fd)
            if total + usd > BUDGET_USD:
                raise BudgetReached(f"{total:.4f} of {BUDGET_USD:.2f} USD is spent: the next request could pass it")
            os.ftruncate(fd, end)
            os.pwrite(fd, self._line(model, usd, False), end)
            os.fsync(fd)
            return end

    def settle(self, place: int, model: str, usd: float) -> None:
        """What the request at `place` was billed, in place of its most."""
        with self._locked() as fd:
            os.pwrite(fd, self._line(model, usd, True), place)


def stated(value: object) -> str:
    return value if isinstance(value, str) and value else UNSTATED


def setting(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"set {name} for this command")
    return value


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
    cost = 0.0

    @abstractmethod
    def identity(self, dataset: str, asked: Mapping[str, Any]) -> dict[str, str]:
        """The `IDENTITY` fields of what answers `dataset`; a revision not known yet is empty."""

    @abstractmethod
    def predict(self, dataset: str, state: Any, asked: Mapping[str, Any], raw: Any = None) -> dict:
        """One reply to every question of `asked`."""

    def close(self) -> None:  # noqa: B027  (most voters hold nothing to close)
        """Let go of the connection, when there is one."""


class Endpoint(Voter):
    """Direct connections only. Never follow redirects or pass the hosted credential to a local model."""

    conn: http.client.HTTPConnection
    model: str
    route: str

    def __init__(self) -> None:
        self.headers = {"Content-Type": "application/json"}

    def attempt(self, method: str, route: str, body: bytes | None) -> tuple[int, bytes]:
        self.conn.request(method, route, body, self.headers)
        response = self.conn.getresponse()
        return response.status, response.read(65537)

    def request(self, route: str, body: bytes | None = None) -> dict:
        for attempt in range(4):
            try:
                status, raw = self.attempt("POST" if body else "GET", route, body)
                if len(raw) > 65536:
                    raise ValueError("oversized response")
                if status == 200:
                    value = files.loads(raw)
                    if not isinstance(value, dict):
                        raise ValueError("invalid response")
                    return value
                if status not in RETRIED:
                    raise ValueError(f"decision endpoint HTTP {status}")
            except (OSError, http.client.HTTPException):
                if attempt == 3:
                    raise
            self.conn.close()
            time.sleep(2**attempt)
        raise ValueError("decision endpoint unavailable")

    def predict(self, dataset: str, state: Any, asked: Mapping[str, Any], raw: Any = None) -> dict:
        body = {"model": self.model, "state": state, "questions": dict(asked)}
        return self.request(self.route, json.dumps(body).encode())

    def close(self) -> None:
        self.conn.close()


class Hosted(Endpoint):
    """An OpenRouter decision model. Its revision is known from its first reply, and every later reply must repeat it."""

    def __init__(self, model: str, spend: Spend) -> None:
        super().__init__()
        self.model, self.spend, self.revision = model, spend, ""
        self.headers["Authorization"] = "Bearer " + setting("OPENROUTER_API_KEY")
        self.route = "/api/alpha/decisions"
        self.conn = http.client.HTTPSConnection("openrouter.ai", timeout=60)

    def identity(self, dataset: str, asked: Mapping[str, Any]) -> dict[str, str]:
        return {"revision": self.revision, "runtime": "openrouter", "precision": UNSTATED, "device": "hosted"}

    def attempt(self, method: str, route: str, body: bytes | None) -> tuple[int, bytes]:
        """One request, charged before it goes out. A reply that names no cost stays charged at the most."""
        most = most_it_costs(body or b"")
        place = self.spend.hold(self.model, most)
        status, raw = super().attempt(method, route, body)
        if status == 200 and len(raw) <= 65536:
            reply = files.loads(raw)
            usage = reply.get("usage") if isinstance(reply, dict) else None
            cost = usage.get("cost") if isinstance(usage, dict) else None
            if cost is None or not files.is_number(cost) or cost < 0:
                raise ValueError("invalid cost")
            self.spend.settle(place, self.model, cost)
            self.cost += cost
            if cost > most:
                raise ValueError("a hosted request cost more than its most: raise MOST_USD_PER_BYTE before the next one")
        return status, raw

    def predict(self, dataset: str, state: Any, asked: Mapping[str, Any], raw: Any = None) -> dict:
        if dataset not in PUBLIC_SETS:
            raise ValueError("refused nonpublic set")
        reply = super().predict(dataset, state, asked)
        revision = reply.get("model")
        if (
            not isinstance(revision, str)
            or not (revision == self.model or revision.startswith(self.model + "-"))
            or (self.revision and self.revision != revision)
        ):
            raise ValueError("unexpected hosted model")
        self.revision = revision
        return reply


class Kev(Endpoint):
    """A `kev.serve` on loopback. It must say it runs the checkpoint the config names: a released size, or a folder of
    the laya store, whose revision is then its files' digest."""

    def __init__(self, entry: Mapping[str, Any], port: int, base: Path) -> None:
        super().__init__()
        self.model, self.route = "kev-latest", "/v1/systemone"
        self.conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
        models = self.request("/v1/models").get("models")
        card = models[0] if isinstance(models, list) and models and isinstance(models[0], dict) else {}
        run = card.get("run")
        if "folder" in entry:
            folder = (base / entry["folder"]).resolve()
            matches = isinstance(run, str) and Path(run).expanduser().resolve() == folder
            self.revision = folder_digest(folder) if matches else ""
        else:
            self.revision = KEV_RUN.format(size=entry["size"])
            matches = run == self.revision
        if not matches:
            raise ValueError("wrong Kev checkpoint")
        self.runtime = "kev" if stated(card.get("backend")) == UNSTATED else f"kev-{card['backend']}"
        self.precision, self.device = stated(card.get("dtype")), stated(card.get("device"))

    def identity(self, dataset: str, asked: Mapping[str, Any]) -> dict[str, str]:
        return {"revision": self.revision, "runtime": self.runtime, "precision": self.precision, "device": self.device}


class Loopback(Voter):
    """Any other `/v1/systemone` server on this machine. It cannot say what it runs, so its config entry must."""

    def __init__(self, entry: Mapping[str, Any]) -> None:
        self.stated = {key: entry.get(key, UNSTATED) for key in IDENTITY}
        self.router = infer.EndpointRouter(entry["url"], model=entry.get("model"))

    def identity(self, dataset: str, asked: Mapping[str, Any]) -> dict[str, str]:
        return dict(self.stated)

    def predict(self, dataset: str, state: Any, asked: Mapping[str, Any], raw: Any = None) -> dict:
        return self.router.predict(state, asked)


class Laya(Voter):
    """A Laya checkpoint in process: `model` is what `registry.resolve_model` takes. The intent question always asks the
    base model, as the rack does."""

    def __init__(self, model: str, device: str, base: Path) -> None:
        self.model, path = registry.resolve_model(base, WORK.surface, model)
        if model == registry.SERVED and path is None:
            raise ValueError("no fine-tune served")
        digests = {"english": infer.checkpoint_digest("english", None), self.model: infer.checkpoint_digest(self.model, path)}
        if None in digests.values():
            raise ValueError("a Laya checkpoint has no readable revision")
        self.digests = digests
        self.router = infer.open_router(base, device, {"english": None, self.model: path})

    def _asks(self, dataset: str) -> str:
        return "english" if dataset == "intent" else self.model

    def identity(self, dataset: str, asked: Mapping[str, Any]) -> dict[str, str]:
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
        rows = hashlib.sha256(json.dumps([texts, labels]).encode()).hexdigest()
        self.revision = f"tfidf-logistic:{rows[:16]}"

    def identity(self, dataset: str, asked: Mapping[str, Any]) -> dict[str, str]:
        return {"revision": self.revision, "runtime": "numpy", "precision": "float64", "device": "cpu"}

    def predict(self, dataset: str, state: Any, asked: Mapping[str, Any], raw: Any = None) -> dict:
        return self.router.predict(state, asked)


class Rules(Voter):
    """What the rack can tell without a model: a closing whose last line asks something is open
    (`transcript.ends_on_question`), and a prompt that asks something wants an answer (`open_work.asks_question`)."""

    one_question = True

    def identity(self, dataset: str, asked: Mapping[str, Any]) -> dict[str, str]:
        return {"revision": "ends-on-question", "runtime": "tldrack", "precision": "exact", "device": "cpu"}

    def predict(self, dataset: str, state: Any, asked: Mapping[str, Any], raw: Any = None) -> dict:
        if not isinstance(raw, Mapping):
            raise ValueError("the rules read a row's raw state")
        says = open_work.asks_question(raw["request"]) if dataset == "intent" else transcript.ends_on_question(raw["hand_off"])
        return {"answers": {name: {"noul": 1.0 if says else 0.0} for name in asked}}


def voter_of(entry: Mapping[str, Any], *, port: int, device: str, base: Path | None = None) -> Voter:
    """The voter a checked config entry names. Opens its connection or its model."""
    base = paths.laya_dir() if base is None else base
    kind = entry["kind"]
    if kind == "hosted":
        model = setting(entry["model_env"]) if "model_env" in entry else entry["model"]
        return Hosted(model, Spend(spend_path(base)))
    if kind == "kev":
        return Kev(entry, port, base)
    if kind == "endpoint":
        return Loopback(entry)
    if kind == "laya":
        return Laya(entry["model"], device, base)
    return Floor(base) if kind == "floor" else Rules()
