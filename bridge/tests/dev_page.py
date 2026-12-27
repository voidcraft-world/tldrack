"""The page the route tests call from: the UI's dev server, as an operator lists it.

A handler a test builds has no ports, so it serves no page of its own, and a page on another local
port is refused unless settings name it (`tldrack/page_origins.py` owns why). These tests are about
what a route does once its guard has passed, so they build their handler with `DEV_SETTINGS` and
call it from `DEV_PAGE`. The guard's own tests are `test_page_origins.py`.
"""

from tldrack.decision_secret import SECRET_HEADER, DecisionSecret
from tldrack.settings import Settings

DEV_PAGE = "http://127.0.0.1:5173"
DEV_PAGES = frozenset({DEV_PAGE, "http://localhost:5173"})
DEV_SETTINGS = Settings(allowed_origins=DEV_PAGES)
#: The decision secret a test-built handler is given, and what the operator's page sends with it (decision_secret.py).
DEV_SECRET = DecisionSecret("s" * 43)
DEV_OPERATOR = {"Origin": DEV_PAGE, SECRET_HEADER: DEV_SECRET.value}
#: What reaches an operator's route and is not the operator's page: another page, a shell, and either half alone.
NOT_THE_OPERATOR = [
    {"Origin": "https://hostile.example", SECRET_HEADER: DEV_SECRET.value},
    {},
    {"Origin": DEV_PAGE},
    {SECRET_HEADER: DEV_SECRET.value},
    {"Origin": DEV_PAGE, SECRET_HEADER: "t" * 43},
]
NOT_THE_OPERATOR_IDS = ["another page", "a shell", "no secret", "no origin", "a wrong secret"]
