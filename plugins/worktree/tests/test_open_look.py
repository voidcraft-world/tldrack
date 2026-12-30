"""The cheap look at GitHub's open list between two turns of the watch (open_look.py), alone and in the plugin."""

import json

import pytest

from test_plugin_harbor import Recorder, plugin  # noqa: F401
from worktree.open_look import PAGE_MAX, REST_MAX_SECONDS, REST_SECONDS, OpenLook

A, B, C = "a" * 40, "b" * 40, "c" * 40
URL = "https://github.com/o/r/pull/41"
TAG = 'W/"0123abc"'


def answer(status: int, pulls=None, *, tag: str = TAG, **headers) -> str:
    """What `gh api -i` prints. `headers` by their name with `_` for `-`."""
    lines = [f"HTTP/2.0 {status} Whatever", f"Etag: {tag}", *(f"{k.replace('_', '-').title()}: {v}" for k, v in headers.items())]
    return "\r\n".join(lines) + "\r\n\r\n" + ("" if pulls is None else json.dumps(pulls))


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def look(clock) -> OpenLook:
    return OpenLook(10.0, clock, wall=lambda: 5000.0)


def shown(number: int, head: str = A, state: str = "open") -> dict:
    return {"number": number, "state": state, "head_oid": head}


class TestWhatIsNews:
    INDEX = {"one": shown(1), "two": shown(2, B), "old": shown(3, C, "merged")}
    LIST = [[1, "one", A], [2, "two", B]]

    @pytest.fixture(autouse=True)
    def read_once(self, look):
        assert look.news(answer(200, self.LIST), self.INDEX, frozenset({1}), ()) == (False, None, 0)

    @pytest.mark.parametrize(
        ("after", "news"),
        [
            ([[1, "one", A], [2, "two", B]], False),  # a comment, a label: a new ETag over the same facts
            ([[2, "two", B], [1, "one", A]], False),
            ([[2, "two", B]], True),
            ([[1, "one", A], [2, "two", C]], True),
            ([[1, "one", A], [2, "two", B], [4, "new", C]], True),
        ],
        ids=["the same", "another order", "one left", "one took commits", "one came"],
    )
    def test_only_a_pull_request_that_came_went_or_took_commits_is(self, look, after, news):
        assert look.news(answer(200, after), self.INDEX, frozenset({1}), ()) == (news, None, 0)
        assert look.news(answer(200, after), self.INDEX, frozenset({1}), ()) == (False, None, 0), "told once"

    def test_what_the_index_says_already_is_none(self, look):
        knows = {**self.INDEX, "one": shown(1, state="merged")}
        assert look.news(answer(200, [[2, "two", B]]), knows, frozenset(), ())[0] is False

    def test_a_304_is_none_and_sends_the_same_tag_again(self, look):
        assert look.command()[-2:] == ["-H", f"If-None-Match: {TAG}"]
        assert look.news(answer(304), self.INDEX, frozenset({1}), ()) == (False, None, 0)
        assert look.command()[-1] == f"If-None-Match: {TAG}"


def test_the_first_list_is_held_against_what_is_drawn_and_what_waits(clock):
    def first(index, pulls, numbers=(), waiting=()):
        return OpenLook(10.0, clock).news(answer(200, pulls), index, frozenset(numbers), waiting)[0]

    index = {"one": shown(1), "two": shown(2)}
    assert first(index, [[1, "one", A], [2, "two", A]], {1}) is False
    assert first(index, [[2, "two", A]], {1}) is True
    assert first(index, [[1, "one", A]], {1}) is False, "one that no worktree has is the index's own beat"
    assert first(index, [[1, "one", A], [2, "two", A], [5, "mine", B]], {1}, ["mine"]) is True


@pytest.mark.parametrize("tag", ["", "no quotes", '"a" -H "x', '"' + "x" * 300 + '"'])
def test_what_is_no_etag_never_goes_on_a_command_line(look, tag):
    look.news(answer(200, [], tag=tag), {}, frozenset(), ())
    assert "-H" not in look.command()


@pytest.mark.parametrize(
    ("said", "why", "rest"),
    [
        ("", "no answer", REST_SECONDS),
        (answer(404), "HTTP 404", REST_SECONDS),
        (answer(403, retry_after=60), "HTTP 403", REST_SECONDS),
        (answer(429, retry_after=1800), "HTTP 429", 1800),
        (answer(429, retry_after=999999), "HTTP 429", REST_MAX_SECONDS),
        (answer(403, x_ratelimit_remaining=0, x_ratelimit_limit=5000, x_ratelimit_reset=7000), "HTTP 403", 2000),
        (answer(304, x_ratelimit_remaining=999, x_ratelimit_limit=5000, x_ratelimit_reset=6500), "rate limit low", 1500),
        (answer(304, retry_after=5), "Retry-After", REST_SECONDS),
        (answer(200).replace("\r\n\r\n", "\r\n\r\nnot json"), "no list", REST_SECONDS),
        (answer(200, [[1, "one", "short"]]), "no list", REST_SECONDS),
        (answer(200, [[n, "b", A] for n in range(PAGE_MAX)]), f"{PAGE_MAX} or more open", REST_SECONDS),
    ],
)
def test_it_stands_back(look, clock, said, why, rest):
    assert look.news(said, {"one": shown(1)}, frozenset({1}), ())[:2] == (False, why), "and it is no news"
    clock.now += rest - 1
    assert not look.due()
    clock.now += 1
    assert look.due()


def test_a_list_that_came_with_a_low_limit_still_counts(look):
    said = answer(200, [], x_ratelimit_remaining=10, x_ratelimit_limit=5000)
    assert look.news(said, {"one": shown(1)}, frozenset({1}), ()) == (True, "rate limit low", 0)


def test_a_page_that_polls_every_five_seconds_a_little_late_looks_every_ten(look, clock):
    begun = []
    for _poll in range(120):
        if look.due():
            begun.append(clock.now)
            look.started()
        clock.now += 5.01
    assert 59 <= len(begun) <= 61 and min(b - a for a, b in zip(begun, begun[1:])) >= 5


def test_none_turns_it_off(clock):
    assert OpenLook(0, clock).due() is False


class TestInThePlugin:
    """On the worktree plugin, with `gh` faked: what a page that polls every 5 s makes it ask."""

    LISTED = {"number": 41, "headRefName": "pr-demo", "headRefOid": A, "baseRefName": "main", "url": URL}
    LOOK, WATCH, INDEX = ("gh", "api", "-i"), ("gh", "pr", "list", "--state", "open"), ("gh", "pr", "list", "--state", "all")

    @pytest.fixture(autouse=True)
    def github(self, plugin, monkeypatch):  # noqa: F811
        monkeypatch.setattr("worktree.plugin.shutil.which", lambda _name: "/usr/bin/gh")
        monkeypatch.setattr("worktree.pr.gh_authed", lambda: True)
        monkeypatch.setattr("worktree.landing.local_branch_names", lambda _root: [])
        self.rec = Recorder({("gh", "api", "graphql"): (1, "", "")})
        monkeypatch.setattr("worktree.create.run_bounded", self.rec)
        self.wire(plugin)
        self.github_says("OPEN")
        plugin._refresh_pr_index()
        self.minute = self.asked(plugin, 60)
        self.heard: list = []
        plugin._context.changed = self.heard.append

    def wire(self, plugin):  # noqa: F811
        self.jobs: list = []
        plugin._start_background = lambda target, name: self.jobs.append(target) if name == "worktree-prs" else None

    def github_says(self, state: str) -> None:
        still = [self.LISTED] if state == "OPEN" else []
        self.rec.answers[self.INDEX] = (0, json.dumps([{**self.LISTED, "state": state}]), "")
        self.rec.answers[self.WATCH] = (0, json.dumps(still), "")
        self.open_list(answer(200, [[p["number"], p["headRefName"], p["headRefOid"]] for p in still], tag=f'"{state}"'))

    def open_list(self, said: str) -> None:
        """GitHub's answer, a 304 for whoever sends its tag back."""
        self.said = said
        self.rec.answers = {self.LOOK: None, **{k: v for k, v in self.rec.answers.items() if k != self.LOOK}}
        self.rec.answers[self.LOOK] = (0, said, "")

    def asked(self, plugin, seconds: float, *, every: float = 5.0) -> list[str]:  # noqa: F811
        self.rec.calls.clear()
        for _poll in range(int(seconds / every)):
            tag = self.said.partition("Etag: ")[2].partition("\r")[0]
            same = tag and self.said.startswith("HTTP/2.0 200") and tag in plugin._open_look.command()[-1]
            self.rec.answers[self.LOOK] = (1, answer(304, tag=tag), "gh: HTTP 304") if same else (0, self.said, "")
            plugin.handle_get("/state", {})
            while self.jobs:
                self.jobs.pop(0)()
            plugin.clock.advance(every)
        return [{"api": "look" if c[0][2] == "-i" else "words", "pr": c[0][4]}[c[0][1]] for c in self.rec.calls]

    def state(self, plugin) -> str:  # noqa: F811
        trees = plugin.handle_get("/state", {})[1]["worktree_trees"]
        return next(tree["pr"]["state"] for tree in trees if tree["branch"] == "pr-demo")

    def test_at_rest_a_minute_is_the_watch_as_ever_and_five_looks(self, plugin):  # noqa: F811
        assert self.minute == ["open", "words", *["look"] * 5]
        assert self.asked(plugin, 3600) == ["open", "words", *["look"] * 5] * 60
        assert self.heard == []

    def test_a_merge_shows_at_the_next_look_and_only_the_refresh_says_so(self, plugin):  # noqa: F811
        assert self.asked(plugin, 15) == ["open", "words", "look"]
        self.github_says("MERGED")
        self.rec.answers[self.INDEX] = (0, json.dumps([{**self.LISTED, "state": "OPEN"}]), "")  # the whole list lags
        assert self.asked(plugin, 10) == ["look", "all", "words"]
        assert self.state(plugin) == "open" and self.heard == [], "a PR that left the open list is not a merge"
        self.github_says("MERGED")
        assert self.asked(plugin, 40)[-2:] == ["open", "all"], "the watch still comes"
        assert self.state(plugin) == "merged" and self.heard == ["worktree"]

    def test_a_merge_is_read_within_ten_seconds(self, plugin):  # noqa: F811
        self.asked(plugin, 15)
        self.github_says("MERGED")
        assert self.asked(plugin, 10) == ["look", "all"]
        assert self.state(plugin) == "merged" and self.heard == ["worktree"]

    def test_a_comment_costs_a_look_and_no_refresh(self, plugin):  # noqa: F811
        self.asked(plugin, 15)
        self.open_list(self.said.replace('"OPEN"', '"COMMENTED"'))
        assert self.asked(plugin, 20) == ["look", "look"] and self.heard == []

    def test_a_merge_the_bridge_was_told_of_is_not_read_twice(self, plugin):  # noqa: F811
        self.asked(plugin, 15)
        self.github_says("MERGED")
        plugin.pull_request_merged(URL)
        assert self.asked(plugin, 20) == ["all", "look", "look"]

    @pytest.mark.parametrize("status", [403, 429])
    def test_refused_it_is_the_watch_alone_again(self, plugin, status):  # noqa: F811
        self.asked(plugin, 15)
        self.open_list(answer(status, {"message": "secondary rate limit"}, tag=TAG))
        assert self.asked(plugin, 45) == ["look"]
        assert self.asked(plugin, 300) == ["open", "words"] * 5
        lines = [line for line in plugin._context.lines if "once a minute" in line]
        assert len(lines) == 1 and f"HTTP {status}" in lines[0]
        assert not any(secret in line for line in plugin._context.lines for secret in ("0123abc", A, "secondary"))
        self.github_says("OPEN")
        assert "look" in self.asked(plugin, 360), "and it comes back"

    def test_retry_after_holds_the_watch_too(self, plugin):  # noqa: F811
        self.asked(plugin, 15)
        self.open_list(answer(429, retry_after=300))
        assert self.asked(plugin, 300) == ["look"]
        assert self.asked(plugin, 10) == ["open", "words"]

    def test_without_gh_nothing_is_run(self, plugin, monkeypatch):  # noqa: F811
        self.asked(plugin, 15)
        monkeypatch.setattr("worktree.plugin.shutil.which", lambda _name: None)
        assert self.asked(plugin, 120) == [] and plugin._pr_refreshing is False

    def test_a_crash_frees_the_slot_and_rests(self, plugin, monkeypatch):  # noqa: F811
        self.asked(plugin, 15)

        def boom(*_a):
            raise RuntimeError(TAG)

        monkeypatch.setattr(plugin._open_look, "news", boom)
        assert self.asked(plugin, 45) == ["look"] and plugin._pr_refreshing is False
        assert not any("0123abc" in line for line in plugin._context.lines)

    def test_off_is_the_minute_as_it_was(self, plugin):  # noqa: F811
        plugin._open_look.every = 0
        assert self.asked(plugin, 180) == ["open", "words"] * 3

    def test_one_at_a_time_and_never_beside_a_refresh(self, plugin):  # noqa: F811
        self.asked(plugin, 15)
        for _poll in range(6):
            plugin.handle_get("/state", {})
            plugin.clock.advance(5)
        assert len(self.jobs) == 1, "the look that is out holds the slot"
        self.jobs.pop(0)()
        plugin._start_pr_job(plugin._pr_refresh_worker)
        plugin.clock.advance(11)
        plugin.handle_get("/state", {})
        assert len(self.jobs) == 1, "and so does a refresh"

    def test_an_agents_hook_and_a_rack_nobody_reads_start_none(self, plugin, monkeypatch):  # noqa: F811
        from pathlib import Path

        from test_branches import MANAGED

        self.asked(plugin, 15)
        monkeypatch.setattr("worktree.pr.dirty_count", lambda _path: 0)
        plugin.clock.advance(15)
        plugin.pull_request_view(Path(f"{MANAGED}/cache-all-pages"))
        plugin._sync_group_prs()
        assert self.jobs == []

    def test_a_repository_with_nothing_to_wait_for_asks_nothing(self, plugin, monkeypatch):  # noqa: F811
        monkeypatch.setattr("worktree.plugin.owed_commits", lambda *_a: 0)
        self.github_says("MERGED")
        self.asked(plugin, 70)
        assert self.asked(plugin, 120) == []


def test_two_repositories_each_keep_their_own_list_and_rest(clock):
    one, two = OpenLook(10.0, clock), OpenLook(10.0, clock)
    one.news(answer(200, [[1, "same-name", A]], tag='"one"'), {"same-name": shown(1)}, frozenset({1}), ())
    two.news(answer(200, [[1, "same-name", B]], tag='"two"'), {"same-name": shown(1, B)}, frozenset({1}), ())
    assert (one.command()[-1], two.command()[-1]) == ('If-None-Match: "one"', 'If-None-Match: "two"')
    assert one.news(answer(200, []), {"same-name": shown(1)}, frozenset({1}), ())[0] is True
    assert two.news(answer(304), {"same-name": shown(1, B)}, frozenset({1}), ())[0] is False
    one.news(answer(429), {}, frozenset(), ())
    assert (one.due(), two.due()) == (False, True)
