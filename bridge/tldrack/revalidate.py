"""A large polled answer is sent again only when it changed: an `ETag`, and 304 to a browser that holds it.

`GET /plugin/worktree/state` is hundreds of kilobytes on a busy machine, every rack page asks for it each 5 s, and most
answers are the one before. The answer is still built each time: what a 304 saves is sending it.

── WHY THE PAGE DOES NOTHING ──────────────────────────────────────────────
`Cache-Control: no-cache` lets the browser keep the answer and makes it ask before every use. It sends `If-None-Match`
itself, and hands the page a plain 200 out of its cache when the bridge says 304. A page that set the header by hand would
need it allowed in a preflight from every other origin; one the browser adds is never preflighted.

── WHY THESE ANSWERS SAY HTTP/1.1 ─────────────────────────────────────────
Chromium ignores an `ETag` on an HTTP/1.0 response, which is what Python's server sends unless told otherwise: with 1.0 it
asks for the whole answer every time. So these answers say 1.1, with `Connection: close`, because the listener still
serves one request per connection.
"""

from __future__ import annotations

import hashlib

#: The plugin routes answered this way: large, polled, and usually the same as last time.
REVALIDATED_ROUTES = frozenset({"/plugin/worktree/state"})

#: Kept by the browser that asked, never by a proxy, and never used without asking first.
CACHE_CONTROL = "private, no-cache"


def etag_of(body: bytes) -> str:
    """The entity tag of exactly these bytes."""
    return f'"{hashlib.blake2b(body, digest_size=16).hexdigest()}"'


def holds(if_none_match: str | None, etag: str) -> bool:
    """Does the request's `If-None-Match` name `etag`? The header is a list, and a proxy may have weakened a tag."""
    named = [tag.strip().removeprefix("W/") for tag in (if_none_match or "").split(",")]
    return etag in named or named == ["*"]
