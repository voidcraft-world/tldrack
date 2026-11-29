"""The page the route tests call from: the UI's dev server, as an operator lists it.

A handler a test builds has no ports, so it serves no page of its own, and a page on another local
port is refused unless settings name it (`tldrack/page_origins.py` owns why). These tests are about
what a route does once its guard has passed, so they build their handler with `DEV_SETTINGS` and
call it from `DEV_PAGE`. The guard's own tests are `test_page_origins.py`.
"""

from tldrack.settings import Settings

DEV_PAGE = "http://127.0.0.1:5173"
DEV_PAGES = frozenset({DEV_PAGE, "http://localhost:5173"})
DEV_SETTINGS = Settings(allowed_origins=DEV_PAGES)
