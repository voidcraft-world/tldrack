"""`GET /plugin/worktree/state` over real HTTP: sent once, then 304 until it changes (`tldrack/revalidate.py`)."""

from __future__ import annotations

import json

import pytest
from test_memory_routes import EVIL, build_rack

from tldrack import revalidate

STATE = "/plugin/worktree/state"
PAGE = {"Origin": "http://127.0.0.1:7791"}


class Trees:
    """A plugin whose answer the test sets."""

    name = "worktree"

    def __init__(self) -> None:
        self.answer: tuple = (200, {"worktrees": [{"branch": "feat/soup"}]})

    def routes(self) -> list[str]:
        return [STATE]

    def handle_get(self, subpath: str, query: dict) -> tuple:
        return self.answer

    def handle_post(self, subpath: str, query: dict, body: dict | None) -> tuple:
        return self.answer


@pytest.fixture
def trees():
    return Trees()


@pytest.fixture
def rack(tmp_path, monkeypatch, trees):
    built, httpd = build_rack(tmp_path, monkeypatch, plugins={"worktree": trees})
    yield built
    httpd.shutdown()
    httpd.server_close()


def test_an_unchanged_answer_is_not_sent_again(rack, trees):
    first, body = rack.call("GET", STATE)
    etag = first.getheader("ETag")
    assert first.status == 200 and json.loads(body) == trees.answer[1]
    assert first.getheader("Content-Length") == str(len(body))

    again, nothing = rack.call("GET", STATE, headers={"If-None-Match": etag})
    assert (again.status, nothing) == (304, b"")
    assert again.getheader("ETag") == etag and again.getheader("Content-Length") is None


def test_a_changed_answer_is_sent_whole_under_a_new_tag(rack, trees):
    etag = rack.call("GET", STATE)[0].getheader("ETag")
    trees.answer = (200, {"worktrees": []})
    response, body = rack.call("GET", STATE, headers={"If-None-Match": etag})
    assert response.status == 200 and json.loads(body) == {"worktrees": []}
    assert response.getheader("ETag") != etag


def test_both_answers_say_what_a_browser_needs_to_ask_again(rack):
    """Chromium ignores an ETag on HTTP/1.0, and uses a kept answer without asking unless it says `no-cache`."""
    etag = rack.call("GET", STATE)[0].getheader("ETag")
    for headers in (PAGE, {**PAGE, "If-None-Match": etag}):
        response, _body = rack.call("GET", STATE, headers=headers)
        assert response.version == 11 and response.getheader("Connection") == "close"
        assert response.getheader("Cache-Control") == "private, no-cache"
        assert response.getheader("Access-Control-Allow-Origin") == PAGE["Origin"]
        assert response.getheader("Vary") == "Origin"
        assert "frame-ancestors" in response.getheader("Content-Security-Policy")


def test_a_tag_opens_nothing_the_origin_guard_shut(rack):
    etag = rack.call("GET", STATE)[0].getheader("ETag")
    response, _body = rack.call("GET", STATE, headers={**EVIL, "If-None-Match": etag})
    assert response.status == 403 and response.getheader("ETag") is None


def test_a_refusal_another_route_and_a_post_carry_no_tag(rack, trees):
    assert rack.call("GET", "/plugin/worktree/branches")[0].getheader("ETag") is None
    assert rack.call("POST", STATE, {})[0].getheader("ETag") is None
    trees.answer = (404, {"error": "unknown repository"})
    response, body = rack.call("GET", f"{STATE}?repo=nope", headers={"If-None-Match": "*"})
    assert response.status == 404 and json.loads(body) == trees.answer[1]
    assert response.getheader("ETag") is None


@pytest.mark.parametrize(
    ("header", "held"),
    [
        (None, False),
        ("", False),
        ('"other"', False),
        ('"tag"', True),
        ('W/"tag"', True),
        ('"other", "tag"', True),
        ("*", True),
        ("tag", False),
    ],
)
def test_if_none_match_is_a_list(header, held):
    assert revalidate.holds(header, '"tag"') is held
