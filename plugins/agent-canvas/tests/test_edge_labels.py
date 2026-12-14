"""The mirror of Mermaid's edge-label lexer, held to what the vendored parser itself says."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from agent_canvas import vendor
from agent_canvas.edge_labels import LABEL_SHOWN, LEXER_RULES, refused_edge_label

#: Each source with the vendored parser's verdict on it, measured in a browser by
#: `fixtures/measure-edge-labels.mjs`: "ok", "lexical" (the lexer stopped) or "parse" (the grammar did).
MEASURED = json.loads((Path(__file__).parent / "fixtures" / "edge_labels.json").read_text(encoding="utf-8"))


def test_the_verdicts_were_measured_on_the_vendored_release():
    assert MEASURED["mermaid"] == vendor.MERMAID_VERSION, "re-run tests/fixtures/measure-edge-labels.mjs"
    assert {entry["verdict"] for entry in MEASURED["cases"]} == {"ok", "lexical", "parse"}


def test_the_vendored_lexer_still_has_the_rules_this_mirrors():
    bundle = gzip.decompress(vendor.MERMAID_BUNDLE.read_bytes())
    for rule in LEXER_RULES:
        assert rule.encode() in bundle, f"{rule} is gone: reread the lexer, then agent_canvas/edge_labels.py"


@pytest.mark.parametrize("entry", MEASURED["cases"], ids=lambda entry: entry["source"].replace("\n", "⏎")[:60])
def test_it_refuses_exactly_what_the_lexer_refuses(entry):
    # Never a diagram the parser draws, and never silent where the lexer stops in a label.
    assert (refused_edge_label(entry["source"]) is not None) == (entry["verdict"] == "lexical")


@pytest.mark.parametrize(
    ("source", "line", "kind", "label", "piped"),
    [
        ("flowchart TD\n  a --> b\n  b -.1.3.-> c", 3, "dotted", "1.3", '-.->|"1.3"|'),
        ("graph LR\n  a -- bake --check --> b", 2, "dash", "bake --check", '-->|"bake --check"|'),
        ("flowchart TD; a == x=1 ==> b", 1, "thick", "x=1", '==>|"x=1"|'),
        (
            "---\ntitle: t\n---\n%% a note\nflowchart TD\n  a -. see v1.2 now .-> b",
            6,
            "dotted",
            "see v1.2 now",
            '-.->|"see v1.2 now"|',
        ),
    ],
)
def test_it_says_where_what_and_how_to_write_it(source, line, kind, label, piped):
    refused = refused_edge_label(source)
    assert (refused.line, refused.kind, refused.label) == (line, kind, label)
    message = refused.message()
    assert message.startswith(f"line {line}: the edge label {label!r} holds ") and message.endswith(f"Write it in pipes: {piped}")


def test_the_message_stays_one_short_line_whatever_the_label_holds():
    long = refused_edge_label(f"flowchart TD\n  a -. {'word ' * 30}v1.2 .-> b").message()
    assert "\n" not in long and "…" in long and len(long) < LABEL_SHOWN * 2 + 140
    # A label holding a quote or a pipe cannot be pasted between `|"` and `"|`.
    assert refused_edge_label('flowchart TD\n  a -. say "hi" to v1.2 .-> b').message().endswith('-.->|"text"|')


@pytest.mark.parametrize(
    "source", ["", "   \n", "%% only a note", "pie title a -- b . =", 'flowchart TD\n  a["never closed -. x.y .-> b']
)
def test_it_says_nothing_where_it_cannot_follow(source):
    assert refused_edge_label(source) is None
