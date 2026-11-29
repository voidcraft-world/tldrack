"""framing.py: a bridge page may be framed only by a page that may call the bridge."""

from tldrack import framing, page_origins


def test_only_its_own_origin_by_default():
    assert framing.frame_ancestors(()) == "frame-ancestors 'self'"


def test_no_page_on_another_local_port_is_named():
    policy = framing.frame_ancestors(page_origins.served_origins((7681, 7682), ()))
    assert policy == (
        "frame-ancestors 'self' http://127.0.0.1:7681 http://127.0.0.1:7682 http://localhost:7681 http://localhost:7682"
    )
    assert "*" not in policy, "no wildcard port: a page on another local port frames nothing"


def test_the_operators_origins_are_added_sorted_and_once():
    allowed = {"https://rack.example", "https://mac.tail.example:8443", "http://localhost:5173"}
    assert framing.frame_ancestors(allowed) == (
        "frame-ancestors 'self' http://localhost:5173 https://mac.tail.example:8443 https://rack.example"
    )


def test_what_csp_cannot_spell_is_left_out_and_named():
    allowed = {"https://[fd7a:115c::1]", "https://rack.example", "https://rack.example/path", "https://a;b.example"}
    assert framing.framer_origins(allowed) == ("https://rack.example",)
    assert framing.unframeable(allowed) == ("https://[fd7a:115c::1]", "https://a;b.example", "https://rack.example/path")
    assert ";" not in framing.frame_ancestors(allowed), "an entry can never add a directive of its own"
