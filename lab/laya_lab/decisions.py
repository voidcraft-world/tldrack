"""Offline scoring and opt-in collection of paired System One decisions. See lab/README.md."""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import time
from pathlib import Path
from typing import Any

from laya_lab import bench, data, golden, infer, registry
from laya_bridge import files, paths

WORK = golden.SUITES["agent-open-work"]
INTENT = golden.SUITES["agent-turn-intent"]
PANEL = {
    "approval": "Is the agent waiting for the operator's approval or permission before proceeding?",
    "failed": "Is there still a failing test or build that needs fixing?",
    "promised": "Is any promised work still unfinished or not yet started?",
    "asking": "Is the agent asking the operator a question?",
    "read": "Is the response complete, with useful information to read and no more work required?",
    "blocked": "Is progress blocked until a person intervenes?",
}
HOSTED = {"reference", "hosted"}
KEV = {"kev-0.8b", "kev-4b", "kev-9b"}
LAYA = {"laya-base", "laya-served"}
VOTERS = sorted(HOSTED | KEV | LAYA)
# Pin the actual ordered, rendered public inputs. A modified fixture or state builder requires review before egress.
PUBLIC = "97f9ee3b22e733a748de18be73a1aafd061c342406bb194a011455da2f3cbceb"
Sets = dict[str, list[bench.Row]]


def questions(name: str) -> dict[str, Any]:
    if name == "intent":
        return {"q": INTENT.question}
    return {"q": WORK.question, **{k: {"type": "noul", "instructions": v} for k, v in PANEL.items()}}


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def datasets(private: bool, hosted: bool) -> Sets:
    if hosted and private:
        raise ValueError("OpenRouter is public-only")
    long = bench.long_rows(WORK)
    if not long or not WORK.build_state_at:
        raise ValueError("long cases missing")
    sets: Sets = {
        "golden": bench.golden_rows(WORK.name, WORK),
        "long": [(i, WORK.build_state_at(raw, 5), y) for (i, _, y), raw in zip(long, long.raws)],
        "intent": bench.golden_rows(INTENT.name, INTENT),
    }
    if hosted and digest([sets, questions("golden"), questions("intent")]) != PUBLIC:
        raise ValueError("review changed public cases before sending")
    if private:
        local, why = bench.load_sets(paths.laya_dir(), WORK.name, WORK, labels="operator")
        if "heldout" not in local:
            raise ValueError(why or "no operator holdout")
        sets["heldout"] = local["heldout"]
    return sets


def probability(p: Any) -> float:
    if not files.is_p(p):
        raise ValueError("expected a finite probability")
    return float(p)


def unpack(reply: Any, asked: dict[str, Any]) -> dict[str, float]:
    answers = reply.get("answers") if isinstance(reply, dict) else None
    if not isinstance(answers, dict) or answers.keys() != asked.keys():
        raise ValueError("incomplete answer set")
    return {k: probability(a.get("noul") if isinstance(a, dict) else None) for k, a in answers.items()}


class Endpoint:
    """Direct connections only. Never follow redirects or pass the hosted credential to a local model."""

    def __init__(self, voter: str, port: int):
        self.voter = voter
        self.cost = 0.0
        self.headers = {"Content-Type": "application/json"}
        self.conn: http.client.HTTPConnection
        if voter in HOSTED:
            self.conn = http.client.HTTPSConnection("openrouter.ai", timeout=60)
            self.headers["Authorization"] = "Bearer " + os.environ["OPENROUTER_API_KEY"]
            self.route = "/api/alpha/decisions"
            self.model = os.environ["OPENROUTER_DECISION_MODEL"].strip()
            if not self.model:
                raise ValueError("empty hosted model")
            self.revision = ""
        elif voter in KEV:
            self.conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
            self.route = "/v1/systemone"
            self.model = "kev-latest"
            self.revision = f"jaredpalmer/{voter}@v1.0"
            models = self.request("/v1/models").get("models")
            if (
                not isinstance(models, list)
                or not models
                or not isinstance(models[0], dict)
                or models[0].get("run") != self.revision
            ):
                raise ValueError("wrong Kev checkpoint")
        else:
            raise ValueError("unknown endpoint")

    def request(self, route: str, body: bytes | None = None) -> dict:
        for attempt in range(4):
            try:
                self.conn.request("POST" if body else "GET", route, body, self.headers)
                response = self.conn.getresponse()
                raw = response.read(65537)
                if len(raw) > 65536:
                    raise ValueError("oversized response")
                if response.status == 200:
                    value = files.loads(raw)
                    if not isinstance(value, dict):
                        raise ValueError("invalid response")
                    return value
                if response.status not in (429, 500, 502, 503, 504):
                    raise ValueError(f"decision endpoint HTTP {response.status}")
            except (OSError, http.client.HTTPException):
                if attempt == 3:
                    raise
            self.conn.close()
            time.sleep(2**attempt)
        raise ValueError("decision endpoint unavailable")

    def predict(self, name: str, state: str, asked: dict) -> dict:
        if self.voter in HOSTED and name not in ("golden", "long", "intent"):
            raise ValueError("refused nonpublic set")
        reply = self.request(self.route, json.dumps({"model": self.model, "state": state, "questions": asked}).encode())
        if self.voter in HOSTED:
            revision = reply.get("model")
            if (
                not isinstance(revision, str)
                or not (revision == self.model or revision.startswith(self.model + "-"))
                or (self.revision and self.revision != revision)
            ):
                raise ValueError("unexpected hosted model")
            self.revision = revision
            usage = reply.get("usage")
            if not isinstance(usage, dict) or not files.is_number(usage.get("cost")) or usage["cost"] < 0:
                raise ValueError("invalid cost")
            self.cost += usage["cost"]
        return reply


class Laya:
    cost = 0.0

    def __init__(self, voter: str, device: str):
        base = paths.laya_dir()
        self.model, path = registry.resolve_model(base, WORK.surface, "served" if voter == "laya-served" else "english")
        if voter == "laya-served" and path is None:
            raise ValueError("no fine-tune served")
        self.revision = infer.checkpoint_digest(self.model, path)
        self.router = infer.open_router(base, device, {"english": None, self.model: path})

    def predict(self, name: str, state: str, asked: dict) -> dict:
        return self.router.predict(state, asked, model="english" if name == "intent" else self.model)


def collect(voter: str, private: bool, port: int, device: str, folder: Path) -> None:
    sets = datasets(private, voter in HOSTED)
    if any((folder / f"{voter}-{name}.json").exists() for name in sets):
        raise ValueError("existing results for this voter, choose a new --run")
    client = Laya(voter, device) if voter in LAYA else Endpoint(voter, port)
    for name, rows in sets.items():
        asked = questions(name)
        results = []
        for i, (_, state, _) in enumerate(rows):
            infer.yield_point()
            start = time.perf_counter()
            scores = unpack(client.predict(name, state, asked), asked)
            elapsed = (time.perf_counter() - start) * 1000
            results.append([scores, round(elapsed, 2)])
            if (i + 1) % 50 == 0:
                print(voter, name, i + 1, flush=True)
        revision = infer.checkpoint_digest("english", None) if name == "intent" and voter in LAYA else client.revision
        record = {"voter": voter, "revision": revision, "digest": digest([rows, asked]), "results": results}
        data.atomic_write_text(folder / f"{voter}-{name}.json", data.jsonl_line(record))
        print(voter, name, len(rows), "complete, cumulative USD", round(client.cost, 6), flush=True)
    if isinstance(client, Endpoint):
        client.conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=[*VOTERS, "report"])
    parser.add_argument("--private", action="store_true", help="Include operator holdout for local voters only")
    parser.add_argument("--port", type=int, default=8009)
    parser.add_argument("--device", default="auto", choices=["auto", "cpu", "mps", "cuda"])
    parser.add_argument("--run", default="first")
    parser.add_argument("--cut", type=float, help="Open-work threshold for the offline report")
    args = parser.parse_args()
    if not args.run.isalnum():
        parser.error("use an alphanumeric run name")
    folder = paths.laya_dir() / "evals" / "decisions" / args.run
    if args.action == "report":
        from laya_lab.decision_report import report

        report(folder, datasets(args.private, False), args.cut)
    else:
        if args.cut is not None:
            parser.error("--cut only applies to report")
        collect(args.action, args.private, args.port, args.device, folder)


if __name__ == "__main__":
    main()
