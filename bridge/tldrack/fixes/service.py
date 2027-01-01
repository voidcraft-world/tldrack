"""What `/fixes` answers: the operator's presses, a job's session, and what a page reads. `main.py` § Fix jobs has the guards
that read the request (Host, Origin, the switch, the decision secret), and `requests.py` what one may say.

WHO SPEAKS FOR A JOB IS THE PANE. `main.py` resolves it to a session. Here that session's own stamp gives the lineage, and the
store finds the one job that holds it. A request names no job. tmux that cannot be read is said as that, never as "you have no
job": an agent that is told it has none gives up its work.

A PRESS IS SEEN AT ONCE. The engine sleeps while nothing is open, so whatever makes room or work wakes it: a start, a stop, the
limit, a decision about a finding, and a job that its session settled. The open pages are told to look, and nothing more. What
finishes a job by itself is woken with it (`finish.py`). Only the operator can ask for a merge.

THE BRIEF IS READ, NEVER STORED. It holds the reports of the problem as it stands when it is asked for. The head's own comes
first, because it is what the operator pressed FIX on, then the newest. The oldest are left out past the bounds, and counted. A
report says nothing of who wrote it or in which run: what an agent does not know it cannot put in a public pull request. One that an
audit made of a pull request names that, and the commit that was read: it is where the problem came in, and so no fix of it.
A lesson's comes with its history, its evidence and where it was given (`lessons/store.py` `for_a_job`). One that came back has the
reports since it was applied too, inside the same bounds: they are what shows why the change did not hold.

TEXT STAYS ON ITS ROUTE. Nothing here logs, and no refusal quotes what it refused.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from tldrack.findings import FindingProblems, FindingRefused, FindingSighting, compact_json, utf8_bytes
from tldrack.fixes.engine import FixEngine, wire_job
from tldrack.fixes.finish import FixFinisher
from tldrack.fixes.repository import Served, suggested
from tldrack.fixes.requests import fix_action, fix_read, fix_verb, invalid
from tldrack.fixes.store import Asked, FixRefused, StoredJob
from tldrack.fixes.wire import FIX_REPORTS_MAX, FIX_REPORTS_MAX_BYTES, fix_is_lesson
from tldrack.lead.merge import repo_of
from tldrack.lessons.store import LessonSubjects

NO_TMUX = "tmux did not answer, so the rack cannot tell which fix job is yours: run the same command again"
NO_STORE = "the store of fix jobs cannot be used right now"

Answer = tuple[int, dict[str, Any]]


@dataclass(frozen=True)
class FixService:
    """Each public method answers a status and a body.

    - `served`: the worktree plugin's rows by key, or None without one that can start a job (`worktrees.py`).
    - `directories`: where each session that the rack still knows works or worked, by its lineage.
    - `run_repository`: the repository that a LEAD run leads, by its id, or None.
    """

    engine: FixEngine
    finisher: FixFinisher
    served: Callable[[], Served | None]
    directories: Callable[[], Mapping[str, str]]
    run_repository: Callable[[str], str | None]

    # ── The operator's page ──

    def act(self, body: object) -> Answer:
        """`POST /fixes/action`, once the caller has checked the decision secret."""
        return _answer(lambda: self._act(fix_action(body)))

    def read(self, query: str) -> Answer:
        """`GET /fixes`: the newest job of each subject, a page of jobs, or the repository that each subject is about."""
        return _answer(lambda: self._read(fix_read(query)))

    def counts(self, query: str) -> Answer:
        """`GET /fixes/counts`: numbers only."""

        def count() -> dict[str, Any]:
            if query:
                raise invalid("a read of the counts takes no parameter")
            return self.engine.store.counts()

        return _answer(count)

    def decided(self, finding: str) -> None:
        """A decision about a finding is stored (`finding_routes.py`), and what was queued for its problem goes with it. Whatever comes of
        this, the decision stands, so nothing here refuses it: when it fails here, the engine's next look does the same."""
        stopped = 0
        try:
            stopped = self.engine.store.decided(finding)
        except sqlite3.Error as err:
            self.engine.rack.log(f"fixes: the queued jobs of a decided problem could not be stopped ({type(err).__name__})")
        if stopped:
            self._moved()
        else:
            self.engine.wake()

    # ── A job's session ──

    def said(self, body: object, session: str | None) -> Answer:
        """`POST /fixes/session`. `session`: the one that the caller's pane is in, None when that is none."""
        return _answer(lambda: self._said(fix_verb(body), session))

    # ── Behind them ──

    def _act(self, action: Mapping[str, Any]) -> dict[str, Any]:
        store = self.engine.store
        if action["action"] == "close_sessions":
            return {"ok": True, **self.engine.close_sessions(action["jobs"])}
        said: dict[str, Any]
        if action["action"] == "start":
            asked = [Asked(one["id"], one["if_rev"], one["repository"]) for one in action["subjects"]]
            pressed = store.start(action["press"], asked, self.served() or {}, finish="finish" in action)
            jobs = self._jobs([one.job for one in pressed.subjects if one.job is not None])
            subjects = [
                {"subject": one.subject, "outcome": one.outcome, "job": jobs[one.job["id"]] if one.job is not None else None}
                for one in pressed.subjects
            ]
            said = {"subjects": subjects, "replayed": pressed.replayed}
        elif action["action"] == "stop":
            job = store.stop(action["job"])
            said = {"job": self._jobs([job])[job["id"]]}
        elif action["action"] == "start_now":
            job = store.start_now(action["job"])
            said = {"job": self._jobs([job])[job["id"]]}
        elif action["action"] == "stop_queued":
            said = {"stopped": store.stop_queued()}
        elif action["action"] == "finish":
            job = self.finisher.finishes.want(action["job"], action["on"])
            said = {"job": self._jobs([job])[job["id"]]}
        elif action["action"] == "finish_off":
            off, left = self.finisher.finishes.want_none()
            said = {"off": off, "left": left}
        else:
            said = {"limit": store.set_limit(action["limit"])}
        self._moved()
        return {"ok": True, **said}

    def _read(self, asked: Mapping[str, Any]) -> dict[str, Any]:
        store = self.engine.store
        if "suggest" in asked:
            served = self.served() or {}
            suggested = self._suggest(asked["suggest"], served)
            return {"suggested": suggested, "repositories": list(served), "finish": True}
        if "checks" in asked:
            return {"checks": self.finisher.checks(asked["checks"])}
        if "subjects" in asked:
            newest = store.newest(asked["subjects"])
            jobs = self._jobs([job for _subject, job in newest])
            return {"jobs": [{"subject": subject, "job": jobs[job["id"]]} for subject, job in newest]}
        page, before = store.page(**asked)
        jobs = self._jobs(page)
        return {"jobs": [jobs[job["id"]] for job in page], "next_before": before}

    def _said(self, verb: Mapping[str, Any], session: str | None) -> dict[str, Any]:
        store, live = self.engine.store, self.engine.rack.sessions()
        if live is None:
            raise _NoTmux
        lineage = next((held for held, one in live.items() if one.name == session), None)
        if verb["verb"] == "brief":
            job = store.of_session(lineage)
            subject, is_lesson = job["subject"], fix_is_lesson(job["subject"])
            about = {
                "problem": None if is_lesson else self._problem(subject),
                "lesson": self._lesson(subject) if is_lesson else None,
            }
            return {"ok": True, "job": job["id"], "repository": job["repository"], **about}
        if verb["verb"] == "ready":
            if "commit" in verb:
                said = self.finisher.ready_with_commit(lineage, session or "", verb["commit"], verb["proof"])
            else:
                said = self.finisher.ready(lineage, session or "", verb["pr"])
            more = {"pr": said.job["pr"]}
        else:
            said, more = store.cannot(lineage, verb["reason"]), {}
        if not said.replayed:
            self._moved()
        elif verb["verb"] == "ready":
            self.finisher.wake()  # said again it can stand for another commit
        return {"ok": True, "job": said.job["id"], **more, "replayed": said.replayed}

    def _moved(self) -> None:
        self.engine.wake()
        self.finisher.wake()
        self.engine.rack.changed()

    def _jobs(self, jobs: Iterable[StoredJob]) -> dict[str, dict[str, Any]]:
        """These jobs as a reply has them, by id. tmux is asked only when one of them has a session."""
        jobs = list(jobs)
        live = self.engine.rack.sessions() if any(job["lineage"] is not None for job in jobs) else {}
        return {job["id"]: wire_job(job, live) for job in jobs}

    def _suggest(self, subjects: Iterable[str], served: Served) -> list[dict[str, str | None]]:
        directories, in_pull = self.directories(), self._pulls_of(served)

        def about(subject: str, problems: FindingProblems, lessons: LessonSubjects) -> str | None:
            if fix_is_lesson(subject):
                own = lessons.repository(subject)
                return own if own in served else None
            if problems.rev(subject) is None:
                return None
            return suggested(problems.reports(subject), served, directories, self.run_repository, in_pull)

        with self.engine.store.db.read() as conn:
            conn.execute("BEGIN")  # one view of the file
            known = FindingProblems(conn), LessonSubjects(conn)
            return [{"subject": subject, "repository": about(subject, *known)} for subject in subjects]

    def _pulls_of(self, served: Served) -> Callable[[str], str | None]:
        """Which served repository a pull request is in. None: it is in none of them, or in two clones of one. Each is asked for its
        origin once, and only when a report names a pull request."""
        origins: dict[str, str] = {}

        def holding(link: str) -> str | None:
            named = repo_of(link)
            if named is None:
                return None
            if not origins:
                origins.update({key: (self.finisher.rack.slug(key) or "").lower() for key in served})
            keys = [key for key, origin in origins.items() if origin == named[0].lower()]
            return keys[0] if len(keys) == 1 else None

        return holding

    def _lesson(self, subject: str) -> dict[str, Any]:
        """The lesson that a job is about, as its brief has it."""
        with self.engine.store.db.read() as conn:
            conn.execute("BEGIN")
            lessons = LessonSubjects(conn)
            about = lessons.for_a_job(subject)
            shown, left_out = _that_fit(lessons.reported_since(subject))
            return {**about, "since": {"reports": shown, "left_out": left_out}} if shown or left_out else about

    def _problem(self, subject: str) -> dict[str, Any]:
        """The problem that a job is about, as its brief has it (`fix_brief_reply_schema`)."""
        with self.engine.store.db.read() as conn:
            conn.execute("BEGIN")
            problems = FindingProblems(conn)
            shown, left_out = _that_fit(problems.reports(subject))
            return {"reports": shown, "left_out": left_out, "fix": problems.fix(subject)}


class _NoTmux(Exception):
    """Nobody can tell whose pane it is."""


def _report(sighting: FindingSighting) -> dict[str, Any]:
    said = {name: sighting.said[name] for name in ("description", "impact", "evidence", "next_check")}
    link = sighting.said.get("pull")
    pull = {"pull": {"url": link, "revision": sighting.said["revision"]}} if link is not None else {}
    return {"finding": sighting.finding, "at": sighting.at, **said, **pull}


def _that_fit(sightings: Iterable[FindingSighting]) -> tuple[list[dict[str, Any]], int]:
    """The first of these reports that a brief has room for, and how many it has not."""
    shown: list[dict[str, Any]] = []
    size, left_out = 2, 0
    for sighting in sightings:
        report = _report(sighting)
        size += utf8_bytes(compact_json(report)) + 1
        if left_out or len(shown) == FIX_REPORTS_MAX or size > FIX_REPORTS_MAX_BYTES:
            left_out += 1  # and so is every older one, whatever its size
        else:
            shown.append(report)
    return shown, left_out


def _answer(answer: Callable[[], dict[str, Any]]) -> Answer:
    try:
        return 200, answer()
    except FixRefused as refused:
        return refused.status, refused.reply()
    except FindingRefused as refused:  # the claim of a `ready`: its code is not one of this wire's
        return refused.status, {"ok": False, "error": refused.message}
    except _NoTmux:
        return 503, {"ok": False, "error": NO_TMUX}
    except sqlite3.Error:
        return 500, {"ok": False, "error": NO_STORE}  # no `code`: nobody knows whether it landed
