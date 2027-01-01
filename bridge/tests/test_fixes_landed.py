"""Has a fix landed (`tldrack/fixes/landed.py`): what GitHub's answers mean, what is asked and how often, and the route.

`Hub` is GitHub as `gh` shows it: pull requests, and the commits on a default branch. The clock is the test's. Where the
process matters, the real `run_gh` runs a `gh` that the test wrote. No test reaches GitHub, and every name is invented.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest
from test_memory_routes import EVIL, build_rack

from tldrack.features import SHARED_MEMORY
from tldrack.findings import FindingRefused
from tldrack.fixes import landed, wire
from tldrack.fixes.landed import Answer, Change, LandedFixes, fix_change
from tldrack.lead import merge
from tldrack.lead.merge import run_gh

EXCHANGE = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/fixes-exchange.json").read_text(encoding="utf-8")
)
REPO = "sample-org/recipe-box"
KEY = "recipe-box-0123abcd"
MAIN, SIDE = "a" * 40, "b" * 40
SHA = "0123456789abcdef0123456789abcdef01234567"


def pull(number: int, repo: str = REPO) -> str:
    return f"https://github.com/{repo}/pull/{number}"


def commit(sha: str, repo: str = REPO) -> str:
    return f"https://github.com/{repo}/commit/{sha}"


class Hub:
    """`gh` over an invented GitHub. `fails` maps a pull request's number or a hash to what `gh` says instead."""

    def __init__(self) -> None:
        self.pulls: dict[str, tuple[str, str | None]] = {}
        self.on_default = {MAIN}
        self.elsewhere = {SIDE}
        self.fails: dict[str, tuple[int, str]] = {}
        self.calls: list[list[str]] = []
        self.timeouts: set[float] = set()
        self.during = lambda: None

    def __call__(self, argv: list[str], timeout: float) -> tuple[int, str]:
        self.calls.append(argv)
        self.timeouts.add(timeout)
        self.during()
        if argv[:3] == ["gh", "pr", "view"]:
            assert argv[4:6] == ["--repo", f"github.com/{REPO}"], "never another host, whatever GH_HOST says"
            return self.fails.get(argv[3]) or self._pull(argv[3])
        assert argv[:4] == ["gh", "api", "--hostname", "github.com"]
        path = next(arg for arg in argv if arg.startswith("repos/"))
        return self._compare(path.split("/compare/HEAD...")[1].removesuffix("?per_page=1"))

    def _pull(self, number: str) -> tuple[int, str]:
        if number not in self.pulls:
            return 1, f"GraphQL: Could not resolve to a PullRequest with the number of {number}. (repository.pullRequest)"
        state, merged = self.pulls[number]
        view = {"number": int(number), "state": state, "mergeCommit": {"oid": merged} if merged else None}
        return 0, json.dumps(view)

    def _compare(self, named: str) -> tuple[int, str]:
        if named in self.fails:
            return self.fails[named]
        full = next((sha for sha in self.on_default | self.elsewhere if sha.startswith(named)), None)
        if full is None:
            return 1, "gh: Not Found (HTTP 404)"
        here = full in self.on_default
        return 0, json.dumps({"status": "behind" if here else "diverged", "base": full if here else "c" * 40})


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Asker:
    def __init__(self, gh=None, roots=None, origin: tuple[int, str] = (0, f"https://github.com/{REPO}.git")) -> None:
        self.hub, self.clock, self.git_calls = Hub(), Clock(), []

        def git(argv: list[str]) -> tuple[int, str]:
            self.git_calls.append(argv)
            return origin

        roots = {KEY: "/fixture/recipe-box"} if roots is None else roots
        self.fixes = LandedFixes(gh or self.hub, roots.get, keys=lambda: roots, git=git, clock=self.clock)

    def read(self, *fixes: str | dict) -> list[tuple[str, str | None]]:
        body = {"fixes": [{"ref": fix} if isinstance(fix, str) else fix for fix in fixes]}
        reply = self.fixes.read(body)["fixes"]
        assert [each["ref"] for each in reply] == [each["ref"] for each in body["fixes"]]
        return [(each["state"], each["reason"]) for each in reply]


@pytest.fixture
def asker() -> Asker:
    return Asker()


# ── what an answer means ────────────────────────────────────────────────────────────────────────────────────────


def test_a_fix_is_served_when_a_repository_of_this_bridge_holds_it_and_github_is_not_asked(asker):
    serves, link = asker.fixes.serves, f"https://github.com/{REPO}"
    assert serves(f"{link}/pull/7") and serves(f"{link.replace(REPO, REPO.upper())}/commit/{'a' * 40}")
    assert not any(map(serves, (f"{link}-2/pull/7", "https://example.com/pull/7", f"{link}/issues/7", "a" * 40)))
    assert not Asker(roots={}).fixes.serves(f"{link}/pull/7")
    assert not Asker(origin=(1, "")).fixes.serves(f"{link}/pull/7")
    assert asker.hub.calls == []


def test_a_page_of_fixes_gets_four_honest_answers(asker):
    asker.hub.pulls = {"12": ("MERGED", MAIN), "13": ("OPEN", None), "14": ("CLOSED", None)}
    assert asker.read(pull(12), pull(13), pull(14), pull(15)) == [
        ("landed", None),
        ("open", None),
        ("closed", None),
        ("unknown", "not_readable"),
    ]


def test_a_pull_request_merged_into_another_branch_is_open_until_its_commit_is_on_the_default_one(asker):
    asker.hub.pulls["12"] = ("MERGED", SIDE)
    assert asker.read(pull(12)) == [("open", None)]
    asker.hub.on_default.add(SIDE)
    asker.clock.now += landed.PAUSE_SECONDS
    assert asker.read(pull(12)) == [("landed", None)]


def test_a_commit_has_landed_when_it_is_on_the_default_branch(asker):
    assert asker.read(commit(MAIN), commit(MAIN[:7]), commit(SIDE), commit("d" * 40)) == [
        ("landed", None),
        ("landed", None),
        ("open", None),
        ("unknown", "not_readable"),
    ]


def test_a_short_hash_that_github_took_for_a_branch_is_not_landed(asker):
    asker.hub.fails["abc1234"] = (0, json.dumps({"status": "behind", "base": MAIN}))
    assert asker.read(commit("abc1234")) == [("unknown", "failed")]


def test_a_merge_with_no_commit_or_an_answer_of_another_shape_is_unknown(asker):
    asker.hub.pulls = {"12": ("MERGED", None), "13": ("LIMBO", None)}
    asker.hub.fails = {"14": (0, "not json"), "15": (0, "[]"), SHA: (0, "[]"), MAIN: (0, '{"status": "behind", "base": null}')}
    refs = [pull(12), pull(13), pull(14), pull(15), commit(SHA), commit(MAIN)]
    assert asker.read(*refs) == [("unknown", "failed")] * 6


@pytest.mark.parametrize(
    ("said", "reason"),
    [
        ((127, "the `gh` CLI was not found on this machine"), "no_gh"),
        ((4, "To get started with GitHub CLI, please run:  gh auth login"), "signed_out"),
        ((1, "HTTP 401: Bad credentials\nTry authenticating with:  gh auth login -h github.com"), "signed_out"),
        ((1, "gh: Bad credentials (HTTP 401)"), "signed_out"),
        ((1, "GraphQL: Could not resolve to a Repository with the name 'sample-org/recipe-box'."), "not_readable"),
        ((1, "gh: Resource protected by organization SAML enforcement (HTTP 403)"), "not_readable"),
        ((1, "gh: No commit found for the hash (HTTP 422)"), "not_readable"),
        ((1, "gh: API rate limit exceeded for this user (HTTP 403)"), "failed"),
        ((1, "gh: TimeoutExpired"), "too_slow"),
        ((1, "error connecting to api.github.com"), "failed"),
        ((1, "HTTP 502: Bad Gateway"), "failed"),
    ],
)
def test_why_it_is_not_known(asker, said, reason):
    asker.hub.pulls["13"] = ("MERGED", MAIN)
    asker.hub.fails = {"12": said, MAIN: said}
    assert asker.read(pull(12)) == [("unknown", reason)]
    asker.clock.now += landed.PAUSE_SECONDS
    assert asker.read(pull(13)) == [("unknown", reason)], "a merge whose commit could not be looked for is not landed"


# ── what a link may be ──────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("link", EXCHANGE["links"], ids=lambda link: link["ref"])
def test_a_ref_names_the_same_change_as_in_the_browser(link):
    said, change = fix_change(link["ref"]), link["change"]
    if isinstance(change, str):
        assert said == Answer("unknown", change)
    else:
        which = change["number"] if change["kind"] == "pull" else change["commit"]
        assert said == Change(change["kind"], change["repository"], str(which))


@pytest.mark.parametrize(
    ("ref", "reason"),
    [
        ("https://git.example.org/sample-org/recipe-box/pull/12", "not_github"),
        ("https://github.com.example.org/sample-org/recipe-box/pull/12", "not_github"),
        ("https://github.com/--repo/recipe-box/pull/12", "not_a_change"),
        ("https://github.com/sample-org/../pull/12", "not_a_change"),
        ("https://github.com/sample-org/recipe-box/pull/--web", "not_a_change"),
        ("https://github.com/sample-org/recipe-box/commit/../../main", "not_a_change"),
        ("https://github.com/sample-org/recipe-box/commit/--hostname", "not_a_change"),
        ("sha256:" + "ab" * 32, "not_a_change"),
        (SHA, "no_repository"),
    ],
)
def test_what_the_link_alone_says_is_answered_before_gh_runs(asker, ref, reason):
    assert asker.read(ref) == [("unknown", reason)]
    assert asker.hub.calls == [] and asker.git_calls == []


def test_only_the_parts_of_a_link_reach_gh(asker):
    asker.hub.pulls["12"] = ("OPEN", None)
    assert asker.read(pull(12) + "/files?w=1;$(id)#--web") == [("open", None)]
    ((_gh, _pr, _view, number, _flag, repo, _json, fields),) = asker.hub.calls
    assert (number, repo) == ("12", f"github.com/{REPO}") and "mergeCommit" in fields


@pytest.mark.parametrize(
    "body",
    [
        [],
        {},
        {"fixes": []},
        {"fixes": "x"},
        {"fixes": [pull(1)]},
        {"fixes": [{}]},
        {"fixes": [{"ref": 12}]},
        {"fixes": [{"ref": "--web"}]},
        {"fixes": [{"ref": "../../etc"}]},
        {"fixes": [{"ref": "http://github.com/sample-org/recipe-box/pull/12"}]},
        {"fixes": [{"ref": pull(1) + "\n"}]},
        {"fixes": [{"ref": "main"}]},
        {"fixes": [{"ref": pull(1), "session": "rs-dev-a"}]},
        {"fixes": [{"ref": pull(1)}], "author": "rs-dev-a"},
        {"fixes": [{"ref": SHA, "repository": None}]},
        {"fixes": [{"ref": SHA, "repository": "../recipe-box"}]},
        {"fixes": [{"ref": SHA, "repository": "--upload-pack-0123abcd"}]},
        {"fixes": [{"ref": SHA, "repository": "a" * 300 + "-0123abcd"}]},
        {"fixes": [{"ref": pull(1)}, {"ref": pull(1)}]},
        {"fixes": [{"ref": pull(n + 1)} for n in range(wire.FIX_LINKS_MAX + 1)]},
    ],
)
def test_a_request_that_does_not_parse_asks_nothing(asker, body):
    with pytest.raises(FindingRefused) as refused:
        asker.fixes.read(body)
    assert refused.value.code == "invalid" and refused.value.status == wire.FIX_REFUSALS["invalid"]
    assert asker.hub.calls == [] and asker.git_calls == []


# ── a bare commit ───────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "origin",
    [
        f"https://github.com/{REPO}.git",
        f"https://github.com/{REPO}",
        f"https://git@github.com/{REPO}/",
        f"git@github.com:{REPO}.git",
        f"ssh://git@github.com/{REPO}.git",
    ],
)
def test_a_bare_commit_is_looked_for_where_its_repository_comes_from(origin):
    asker = Asker(origin=(0, origin))
    assert asker.read({"ref": MAIN, "repository": KEY}, {"ref": SIDE, "repository": KEY}) == [("landed", None), ("open", None)]
    assert asker.git_calls == [["git", "-C", "/fixture/recipe-box", "remote", "get-url", "origin"]], "asked once a read"
    assert all(any(f"repos/{REPO}/compare/" in arg for arg in argv) for argv in asker.hub.calls)


@pytest.mark.parametrize(
    ("origin", "reason"),
    [
        ((0, "https://git.example.org/sample-org/recipe-box.git"), "not_github"),
        ((0, "https://github.com.example.org/sample-org/recipe-box.git"), "not_github"),
        ((0, "https://github.com/--hostname/recipe-box.git"), "not_github"),
        ((0, "https://github.com/sample-org/.."), "not_github"),
        ((0, "/fixture/bare.git"), "not_github"),
        ((2, ""), "failed"),
    ],
)
def test_a_repository_whose_origin_is_no_github_one_is_never_asked_about(origin, reason):
    asker = Asker(origin=origin)
    assert asker.read({"ref": MAIN, "repository": KEY}) == [("unknown", reason)]
    assert asker.hub.calls == []


def test_a_repository_the_bridge_does_not_serve_is_none(asker):
    assert asker.read({"ref": MAIN, "repository": "garden-map-89ab0123"}, MAIN) == [("unknown", "no_repository")] * 2
    assert asker.hub.calls == [] and asker.git_calls == []


def test_a_repository_beside_a_link_changes_nothing(asker):
    asker.hub.pulls["12"] = ("OPEN", None)
    assert asker.read({"ref": pull(12), "repository": "garden-map-89ab0123"}) == [("open", None)]
    assert asker.git_calls == []


# ── how often, how many, how long ───────────────────────────────────────────────────────────────────────────────


def test_landed_is_kept_and_the_rest_is_asked_again_after_a_pause(asker):
    asker.hub.pulls = {"12": ("MERGED", MAIN), "13": ("OPEN", None)}
    first = asker.read(pull(12), pull(13), pull(14))
    calls = len(asker.hub.calls)
    asker.clock.now += landed.PAUSE_SECONDS - 1
    assert asker.read(pull(12), pull(13), pull(14)) == first and len(asker.hub.calls) == calls
    asker.clock.now += 1
    asker.hub.pulls = {"12": ("OPEN", None), "13": ("CLOSED", None), "14": ("OPEN", None)}
    assert asker.read(pull(12), pull(13), pull(14)) == [("landed", None), ("closed", None), ("open", None)]
    assert len(asker.hub.calls) == calls + 2


def test_what_waits_for_pull_requests_asks_about_all_of_them_in_one_read(asker):
    asker.hub.pulls = {"1": ("MERGED", MAIN), "2": ("OPEN", None), "3": ("CLOSED", None), "4": ("MERGED", SIDE)}
    links = [pull(number) for number in range(1, 6)]
    said = asker.fixes.answers([*links, f"{links[0]}/files", "https://example.org/pull/1"])
    assert said == {
        links[0]: landed.LANDED,
        links[1]: landed.OPEN,
        links[2]: landed.CLOSED,
        links[3]: landed.ELSEWHERE,  # the page is told `open`
        links[4]: landed.unknown("not_readable"),
        f"{links[0]}/files": landed.LANDED,
        "https://example.org/pull/1": landed.unknown("not_github"),
    }
    asked = len(asker.hub.calls)
    assert asker.fixes.answers(links) == {link: said[link] for link in links} and len(asker.hub.calls) == asked
    assert asker.read(links[3]) == [("open", None)] and asker.fixes.state(links[3]) == "open"
    assert len(asker.hub.calls) == asked
    assert asker.fixes.answers([]) == {} and asker.git_calls == []


def test_more_than_one_read_takes_are_told_as_later(asker):
    links = [pull(number) for number in range(1, landed.ASKED_MAX + 3)]
    said = asker.fixes.answers(links)
    assert [link for link in links if said[link] == landed.unknown("later")] == links[landed.ASKED_MAX :]


@pytest.mark.parametrize("same_for, pause", [(0, 15), (60, 15), (100, 25), (3600, 900), (10**6, 900)])
def test_what_stays_the_same_is_asked_about_less_and_less(same_for, pause):
    assert landed.next_pause(same_for) == pause


def test_two_links_to_one_pull_request_are_one_question(asker):
    asker.hub.pulls["12"] = ("OPEN", None)
    assert asker.read(pull(12), pull(12) + "/files", pull(12, "Sample-Org/Recipe-Box")) == [("open", None)] * 3
    assert len(asker.hub.calls) == 1


def test_a_read_asks_about_so_many_and_the_next_one_goes_on_from_there(asker):
    refs = [pull(n + 1) for n in range(wire.FIX_LINKS_MAX)]
    asker.hub.pulls = {str(n + 1): ("OPEN", None) for n in range(wire.FIX_LINKS_MAX)}
    first = asker.read(*refs)
    assert first == [("open", None)] * landed.ASKED_MAX + [("unknown", "later")] * (len(refs) - landed.ASKED_MAX)
    # Past the pause the first ones are due again too, and still those that were never asked come first.
    asker.clock.now += landed.PAUSE_SECONDS
    second = asker.read(*refs)
    assert second[landed.ASKED_MAX :] == [("open", None)] * (len(refs) - landed.ASKED_MAX)


def test_only_so_many_calls_run_at_once(asker):
    running, most, lock = 0, 0, threading.Lock()

    def during() -> None:
        nonlocal running, most
        with lock:
            running += 1
            most = max(most, running)
        time.sleep(0.01)
        with lock:
            running -= 1

    asker.hub.during = during
    asker.read(*(pull(n + 1) for n in range(20)))
    assert 1 < most <= landed.CALLS_AT_ONCE


def test_no_call_starts_that_could_end_past_the_read(asker, monkeypatch):
    monkeypatch.setattr(landed, "CALLS_AT_ONCE", 1)
    asker.hub.pulls = {"1": ("OPEN", None), "2": ("MERGED", MAIN), "3": ("OPEN", None)}

    def during() -> None:
        asker.clock.now += landed.CALL_SECONDS

    asker.hub.during = during
    # Three calls of ten seconds fill the read, and the third is what the second link's merge still needed.
    assert asker.read(pull(1), pull(2), pull(3)) == [("open", None), ("landed", None), ("unknown", "later")]
    assert len(asker.hub.calls) == 3 and asker.hub.timeouts == {landed.CALL_SECONDS}
    asker.hub.during = lambda: None
    assert asker.read(pull(3)) == [("open", None)], "`later` is not kept, so there is no pause to wait for"


@pytest.mark.parametrize("said", [(127, "not found"), (4, "gh auth login"), (1, "gh: API rate limit exceeded (HTTP 403)")])
def test_what_is_true_of_every_link_is_asked_once(asker, monkeypatch, said):
    monkeypatch.setattr(landed, "CALLS_AT_ONCE", 1)
    asker.hub.fails = {str(n + 1): said for n in range(30)}
    answers = asker.read(*(pull(n + 1) for n in range(30)))
    assert len(set(answers)) == 1 and answers[0][0] == "unknown" and len(asker.hub.calls) == 1


def test_a_second_page_waits_for_the_first_and_asks_nothing_twice(asker):
    asker.hub.pulls["12"] = ("OPEN", None)
    inside, go, answers = threading.Event(), threading.Event(), []

    def during() -> None:
        inside.set()
        assert go.wait(5)

    asker.hub.during = during
    pages = [threading.Thread(target=lambda: answers.append(asker.read(pull(12))), daemon=True) for _ in range(2)]
    pages[0].start()
    assert inside.wait(5)
    pages[1].start()
    go.set()
    for page in pages:
        page.join(5)
    assert answers == [[("open", None)]] * 2 and len(asker.hub.calls) == 1


def test_a_page_that_cannot_wait_longer_is_told_what_is_kept(asker, monkeypatch):
    asker.hub.pulls = {"12": ("OPEN", None), "13": ("OPEN", None)}
    asker.read(pull(12))
    monkeypatch.setattr(landed, "READ_SECONDS", landed.CALL_SECONDS)  # no time to wait for another read
    with asker.fixes._asking:
        assert asker.read(pull(12), pull(13)) == [("open", None), ("unknown", "later")]


def test_what_is_kept_has_an_end(asker, monkeypatch):
    monkeypatch.setattr(landed, "KEPT_MAX", 2)
    asker.hub.pulls = {str(n): ("MERGED", MAIN) for n in (1, 2, 3)}
    for n in (1, 2, 3):
        asker.read(pull(n))
    assert len(asker.fixes._answers) == 2
    assert asker.read(pull(1)) == [("landed", None)]


# ── the real `gh` runner ────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def fake_gh(tmp_path, monkeypatch):
    """Write a `gh` that is the only one there is."""
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setattr(merge, "GH_DIRS", ())
    (tmp_path / "bin").mkdir()

    def write(script: str) -> None:
        path = tmp_path / "bin" / "gh"
        path.write_text(f"#!/bin/sh\n{script}\n")
        path.chmod(0o755)

    return write


def test_no_gh_on_this_machine(fake_gh):
    assert Asker(gh=run_gh).read(pull(12)) == [("unknown", "no_gh")]


def test_a_signed_out_gh(fake_gh):
    fake_gh("echo 'To get started with GitHub CLI, please run:  gh auth login' >&2; exit 4")
    assert Asker(gh=run_gh).read(pull(12)) == [("unknown", "signed_out")]


def test_a_slow_gh_is_stopped(fake_gh, monkeypatch):
    monkeypatch.setattr(landed, "CALL_SECONDS", 0.2)
    fake_gh("exec /bin/sleep 30")
    began = time.monotonic()
    assert Asker(gh=run_gh).read(pull(12)) == [("unknown", "too_slow")]
    assert time.monotonic() - began < 10


def test_a_gh_that_answers(fake_gh):
    view = json.dumps({"number": 12, "state": "MERGED", "mergeCommit": {"oid": MAIN}})
    compared = json.dumps({"status": "identical", "base": MAIN})
    fake_gh(f"""case "$1" in pr) echo '{view}' ;; api) echo '{compared}' ;; esac""")
    assert Asker(gh=run_gh).read(pull(12)) == [("landed", None)]


def test_the_double_of_a_sealed_rack_is_a_gh(tmp_path, monkeypatch):
    """`scripts/review_double.py` `GH`: what a journey says of each pull request is what the bridge reads."""
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    import review_double

    env = review_double.double_workers(tmp_path, {"PATH": "/usr/bin:/bin"})
    monkeypatch.setenv("PATH", env["PATH"])
    says = {pull(12): "landed", pull(13): "open", pull(14): "closed"}
    (tmp_path / review_double.FOLDER / "pulls.json").write_text(json.dumps(says), encoding="utf-8")
    known = Asker(gh=run_gh).read(*says, commit(format(12, "040x")))
    assert known == [("landed", None), ("open", None), ("closed", None), ("landed", None)]
    strangers = Asker(gh=run_gh).read(pull(15), pull(12, "sample-org/tea"), commit(format(13, "040x")))
    assert strangers == [("unknown", "not_readable")] * 3


# ── the route ───────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def rack(tmp_path, monkeypatch):
    built, httpd = build_rack(tmp_path, monkeypatch)
    yield built
    httpd.shutdown()
    httpd.server_close()


def ask(rack, body: object, **kwargs) -> tuple[int, dict]:
    response, text = rack.call("POST", wire.FIXES_LANDED_ROUTE, body, **kwargs)
    assert response.getheader("Cache-Control") == "no-store"
    return response.status, json.loads(text)


@pytest.mark.parametrize("step", EXCHANGE["landed"], ids=lambda step: step["note"])
def test_the_exchange_replays_over_http(rack, step):
    said = {
        "15": (127, "not found"),
        "16": (4, "gh auth login"),
        "18": (1, "gh: TimeoutExpired"),
        "20": (1, "error connecting to api.github.com"),
    }
    # Another commit on the default branch, and the bare one of the exchange in a repository where it is not.
    apart = "sample-org/recipe-box-fork"

    def answering() -> LandedFixes:
        asker = Asker(origin=(0, f"https://github.com/{apart}"))
        hub = asker.hub
        hub.pulls = {"12": ("MERGED", MAIN), "13": ("OPEN", None), "14": ("CLOSED", None), "19": ("OPEN", None)}
        hub.fails = dict(said)

        def gh(argv: list[str], timeout: float) -> tuple[int, str]:
            on_default = not any(f"repos/{apart}/" in arg for arg in argv)
            if any(SHA in arg for arg in argv):
                return 0, json.dumps({"status": "behind" if on_default else "ahead", "base": SHA if on_default else MAIN})
            return hub(argv, timeout)

        asker.fixes._gh = gh
        return asker.fixes

    fixes, wanted = step["request"]["fixes"], step["reply"]["fixes"]
    if any(each["reason"] in ("no_gh", "signed_out") for each in wanted):
        # These are true of a whole read, so each link gets a read of its own.
        for fix, want in zip(fixes, wanted, strict=True):
            rack.handler.findings.landed = answering()
            if want["reason"] == "later":
                rack.handler.findings.landed._clock = iter([0.0, *[landed.READ_SECONDS] * 9]).__next__
            assert ask(rack, {"fixes": [fix]}) == (step["status"], {"fixes": [want]})
        return
    rack.handler.findings.landed = answering()
    assert ask(rack, step["request"]) == (step["status"], step["reply"])


def test_the_route_keeps_the_guards_of_a_finding(rack):
    asker = Asker()
    assert wire.FIXES_LANDED_ROUTE in rack.handler.POST_ROUTES
    rack.handler.findings.landed = asker.fixes
    body = {"fixes": [{"ref": pull(12)}]}
    assert ask(rack, body, headers=EVIL)[0] == 403
    assert ask(rack, body, pane="%99")[0] == 403, "a pane that names no live session"
    status, reply = ask(rack, {"fixes": [{"ref": "--web"}]})
    assert (status, reply["code"]) == (400, "invalid") and "--web" not in reply["error"]
    rack.switches.save({"set": {SHARED_MEMORY: False}})
    status, reply = ask(rack, body)
    assert (status, reply["code"], reply["feature"]) == (503, "off", wire.FIXES_FEATURE)
    assert asker.hub.calls == []


def test_the_most_links_of_the_longest_fit_in_a_body(rack):
    rack.handler.findings.landed = Asker().fixes
    refs = [f"https://git.example.org/{n:03d}/".ljust(2048, "x") for n in range(wire.FIX_LINKS_MAX)]
    status, reply = ask(rack, {"fixes": [{"ref": ref} for ref in refs]})
    assert status == 200 and {each["reason"] for each in reply["fixes"]} == {"not_github"}


def test_a_bridge_asks_nothing_until_a_page_does(rack, monkeypatch):
    calls: list = []
    monkeypatch.setattr(rack.handler.findings.landed, "_gh", lambda argv, timeout: calls.append(argv) or (1, "gh failed"))
    rack.call("GET", "/snapshot")
    rack.call("GET", "/findings")
    assert calls == []
    assert ask(rack, {"fixes": [{"ref": pull(12)}]})[1]["fixes"][0]["reason"] == "failed" and len(calls) == 1
