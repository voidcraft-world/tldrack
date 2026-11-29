"""page_origins.py: which browser pages this bridge answers, and the three places that read the set."""

import pytest

from dev_page import DEV_PAGE, DEV_SETTINGS
from tldrack import framing, main, page_origins
from tldrack.icons import SessionIconStore
from tldrack.index_patch import configured_script
from tldrack.models import SessionModelStore
from tldrack.page_origins import RefusedPages, origin_served, own_origins, refused_local_page, served_origins
from tldrack.settings import Settings

RACK = frozenset({"http://localhost:7681", "http://127.0.0.1:7681", "http://localhost:7682", "http://127.0.0.1:7682"})


def test_the_bridges_own_pages_are_its_two_ports_under_both_names():
    assert own_origins(7681, 7682) == RACK
    assert own_origins(7681, 7681) == {"http://localhost:7681", "http://127.0.0.1:7681"}
    assert own_origins(80) == {"http://localhost", "http://127.0.0.1"}, "a browser leaves a default port out"


@pytest.mark.parametrize("ports", [(), (None, None), (0,), (65536,), (True,), ("7682",), (7682.0,)])
def test_what_is_no_port_names_no_page(ports):
    assert own_origins(*ports) == frozenset()


def test_the_operators_origins_join_the_set():
    assert served_origins((7681, 7682), {"https://rack.example"}) == RACK | {"https://rack.example"}
    assert served_origins((None, None), ()) == frozenset(), "a handler with no ports serves no page of its own"


def test_no_origin_is_a_native_client():
    assert origin_served(None) and origin_served(None, RACK)


def test_a_page_on_another_local_port_is_refused():
    for origin in sorted(RACK):
        assert origin_served(origin, RACK), origin
    for origin in (
        "http://localhost:5173",  # a dev server, an agent's preview
        "http://127.0.0.1:8888",  # a notebook
        "http://localhost",  # the default port
        "https://localhost:7682",  # another scheme is another origin: neither listener speaks TLS
        "http://[::1]:7682",  # both listeners bind 127.0.0.1: a page here is another process's
        "http://LOCALHOST:7682",  # a browser never spells it so: compared as the plain string
        "http://localhost:7682/",
        "http://localhost.evil.example:7682",
        "https://evil.example",
        "null",  # a sandboxed frame, a data: URL
        "",
    ):
        assert not origin_served(origin, RACK), origin


def test_only_a_refused_local_page_is_named_and_in_the_spelling_settings_take():
    assert refused_local_page("http://localhost:5173", RACK) == "http://localhost:5173"
    assert refused_local_page("HTTP://LocalHost:5173", RACK) == "http://localhost:5173"
    assert refused_local_page("http://[::1]:5173", RACK) == "http://[::1]:5173"
    assert refused_local_page("http://127.0.0.1:80", RACK) == "http://127.0.0.1"
    # Served, absent, hosted, or text that is no origin: nothing a page sent is written to the log.
    for origin in (
        "http://localhost:7682",
        None,
        "https://evil.example",
        "null",
        "http://localhost:5173/\x1b[2J",
        "http://localhost:5173/path",
        "http://user@localhost:5173",
        "http://localhost:99999",
    ):
        assert refused_local_page(origin, RACK) is None, origin


def test_each_refused_page_is_named_once_and_the_log_is_bounded():
    seen = RefusedPages(limit=2)
    assert seen.first("http://localhost:5173") and not seen.first("http://localhost:5173")
    assert seen.first("http://localhost:5174")
    assert not seen.first("http://localhost:5175"), "a page can send any port it likes"


def test_the_line_names_the_page_the_file_and_the_change():
    line = page_origins.refusal_line("http://localhost:5173", "/cfg/settings.json")
    assert '"http://localhost:5173"' in line and "allowed_origins" in line and "/cfg/settings.json" in line


# --- the three readers of the one set ---------------------------------------------


def build(tmp_path, **kwargs):
    return main.build_status_handler(
        store=main.StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="test",
        control=main.ShutdownControl("status-only"),
        **kwargs,
    )


def spawn_from(cls, origin):
    """POST /spawn's guard, the first thing the route asks: the status it answers, None when it passes."""
    handler = object.__new__(cls)
    handler.headers = {} if origin is None else {"Origin": origin}
    sent = []
    handler._send_json = lambda status, body: sent.append(status)
    return None if handler._origin_allowed() else sent[0]


def test_the_handler_answers_its_own_two_ports_and_the_operators_origins(tmp_path):
    hosted = Settings(allowed_origins=frozenset({"https://rack.example"}))
    cls = build(tmp_path, bridge_info={"pid": 1, "started_at": 0.0, "port": 7781, "status_port": 7791}, settings=hosted)
    for origin in (None, "http://localhost:7791", "http://127.0.0.1:7781", "https://rack.example"):
        assert spawn_from(cls, origin) is None, origin
    for origin in ("http://localhost:5173", "http://localhost:7682", "http://[::1]:7791", "https://evil.example"):
        assert spawn_from(cls, origin) == 403, origin
    assert framing.frame_ancestors(cls.ALLOWED_ORIGINS) == cls.FRAME_POLICY
    assert "http://localhost:7791" in cls.FRAME_POLICY and "*" not in cls.FRAME_POLICY


def test_a_refused_local_page_is_logged_once_with_the_fix_and_a_site_never(tmp_path, capsys):
    cls = build(tmp_path, bridge_info={"pid": 1, "started_at": 0.0, "port": 7781, "status_port": 7791})
    for _ in range(3):
        assert spawn_from(cls, "http://localhost:5173") == 403
    assert spawn_from(cls, "https://evil.example") == 403
    logged = capsys.readouterr().err
    assert logged.count("http://localhost:5173") == 2, "once, in one line that names it twice"
    assert "allowed_origins" in logged and "settings.json" in logged
    assert "evil.example" not in logged


def test_a_handler_with_no_ports_answers_the_operators_origins_only(tmp_path):
    cls = build(tmp_path, bridge_info={"pid": 1, "started_at": 0.0}, settings=DEV_SETTINGS)
    assert spawn_from(cls, DEV_PAGE) is None and spawn_from(cls, None) is None
    assert spawn_from(cls, "http://localhost:7682") == 403


def test_the_terminal_page_trusts_the_same_set_and_no_pattern():
    script = configured_script(7682, framing.framer_origins(served_origins((7681, 7682), {"https://rack.example"})))
    listed = (
        'var trusted_parents = ["http://127.0.0.1:7681", "http://127.0.0.1:7682", '
        '"http://localhost:7681", "http://localhost:7682", "https://rack.example"];'
    )
    assert listed in script
    assert "LOOPBACK_ORIGIN" not in script, "no test that passes any local port"
