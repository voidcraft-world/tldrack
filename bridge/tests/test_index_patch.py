import base64
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tldrack.index_patch import INJECTED_SCRIPT, patch_index_html


def test_injects_before_last_body_close():
    html = "<html><body><div></body>oops</div><body>x</body></html>"
    patched = patch_index_html(html)
    assert patched is not None
    assert patched.count(INJECTED_SCRIPT) == 1
    # Injected before the LAST </body>, everything after it untouched.
    assert patched.endswith(INJECTED_SCRIPT + "</body></html>")


def test_returns_none_without_body_close():
    assert patch_index_html("<html><body>no closing tag</html>") is None


def test_realistic_page_shape():
    html = "<!doctype html><html><head><title>ttyd</title></head><body><script>app()</script></body></html>"
    patched = patch_index_html(html)
    assert patched is not None
    assert "tldrack patch" in patched
    assert patched.index("app()") < patched.index("tldrack patch")


def test_the_script_runs_nothing_while_its_page_is_taken_away():
    # Why: index_patch.py, the note on PLAYBOOKS. The browser fires each of these at a page it is leaving.
    for event in ("visibilitychange", "pagehide", "beforeunload", "unload"):
        assert f"'{event}'" not in INJECTED_SCRIPT, event


# ── Copy on select (OSC 52) ──────────────────────────────────────────────
# The script's decode is an ES5 port of ui/src/engine/terminal/terminal-clipboard.ts.
# These vectors mirror ui/tests/unit/terminal-clipboard.test.ts and RUN the
# port under node, so the two cannot drift apart unseen.


def _slice(start_marker: str, end_marker: str) -> str:
    start = INJECTED_SCRIPT.find(start_marker)
    end = INJECTED_SCRIPT.find(end_marker, start)
    assert start != -1 and end != -1, f"anchor missing: {start_marker!r} … {end_marker!r}"
    return INJECTED_SCRIPT[start:end]


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


UTF8_SAMPLE = "╭─ ✂ copied 👾\n│ line two"

OSC52_VECTORS = [
    (f"c;{_b64('git status')}", "git status"),
    (f"c;{_b64(UTF8_SAMPLE)}", UTF8_SAMPLE),
    (f";{_b64('a')}", "a"),
    (f"p;{_b64('b')}", "b"),
    (f"cs0;{_b64('c')}", "c"),
    ("c;?", None),  # a READ request — never answered
    (";?", None),
    ("c;", None),
    ("c", None),
    (f"x;{_b64('a')}", None),
    ("c;not*base64!", None),
]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_osc52_decode_port_matches_the_front_end_vectors():
    decode_src = _slice("var OSC52_SELECTION_RE", "function exec_command_copy")
    program = (
        decode_src
        + "\nconst inputs = JSON.parse(process.argv[1]);"
        + "\nprocess.stdout.write(JSON.stringify(inputs.map(decode_osc52_write)));"
    )
    inputs = [data for data, _ in OSC52_VECTORS]
    result = subprocess.run(
        ["node", "-e", program, json.dumps(inputs)],
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    assert json.loads(result.stdout) == [expected for _, expected in OSC52_VECTORS]


def test_osc52_handler_is_installed_and_never_writes_to_the_pty():
    poll = _slice("var poll = setInterval", "}, 250);")
    assert "install_osc52_copy(term);" in poll
    handler = _slice("function install_osc52_copy", "/* Clipboard images:")
    assert "registerOscHandler(52," in handler
    # A clipboard escape must only ever reach the clipboard — never typed back into the shell.
    for forbidden in ("term.input", "term.paste", "postMessage"):
        assert forbidden not in handler


# ── The bundled typefaces ────────────────────────────────────────────────


def test_the_bundled_fonts_are_the_ones_the_build_ships():
    owner = Path(__file__).resolve().parents[2] / "ui/src/engine/terminal/terminal-fonts.ts"
    declared = re.search(r"BUNDLED_TERMINAL_FONTS = \[(.*?)\]", owner.read_text(encoding="utf-8"), re.DOTALL)
    listed = re.search(r"var WEB_FONTS = \[(.*?)\]", INJECTED_SCRIPT, re.DOTALL)
    assert declared and listed
    names = re.findall(r"'([^']+)'", declared.group(1))
    assert names
    assert re.findall(r"'([^']+)'", listed.group(1)) == names


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_only_a_bundled_family_at_the_head_of_the_stack_is_fetched():
    source = _slice("var WEB_FONTS", "function load_web_font")
    searches = {
        "?fontFamily=%22JetBrains%20Mono%22%2C%20Menlo%2C%20monospace": "JetBrains Mono",
        "?arg=a&fontFamily=IBM+Plex+Mono": "IBM Plex Mono",
        "?fontFamily=Menlo%2C%20%22JetBrains%20Mono%22": None,
        "?fontFamily=..%2F..%2Fsnapshot": None,
        "?fontFamily=": None,
        "": None,
    }
    program = source + "\nprocess.stdout.write(JSON.stringify(JSON.parse(process.argv[1]).map(picked_web_font)));"
    result = subprocess.run(
        ["node", "-e", program, json.dumps(list(searches))], capture_output=True, text=True, timeout=20, check=True
    )
    assert json.loads(result.stdout) == list(searches.values())


# ── Find on screen (a FOR YOU task's text) ───────────────────────────────
# The pure half of the find runs under node against a screen built from rows of text.

FAKE_TERM = r"""
function fake_term(rows, cols) {
    const lines = rows.map((row) => {
        const cells = [];
        for (const ch of Array.from(row)) {
            const wide = /\p{Extended_Pictographic}|[\u3000-\u9fff]/u.test(ch);
            cells.push({ ch, width: wide ? 2 : 1 });
            if (wide) cells.push({ ch: '', width: 0 });
        }
        return { getCell: (x) => ({ getChars: () => (cells[x] ? cells[x].ch : ''), getWidth: () => (cells[x] ? cells[x].width : 1) }) };
    });
    return { rows: rows.length, cols, buffer: { active: { viewportY: 0, getLine: (y) => lines[y] } } };
}
"""

FIND_VECTORS = [
    # A rendered list item: the box covers the text, not the mark before it.
    (
        ["⏺ Two things left.", "", "  FOR YOU", "  ☐ Pull main in the main checkout", "  ☐ Restart the dev server"],
        "Pull main in the main checkout",
        [{"row": 3, "col": 4, "width": 30}],
    ),
    # Wrapped again, indented, and Markdown's marks gone: one box per row.
    (
        ["  - [ ] Run npm ci in ui/ and", "    restart"],
        "Run `npm ci` in **ui/** and restart",
        [{"row": 0, "col": 8, "width": 21}, {"row": 1, "col": 4, "width": 7}],
    ),
    # The lowest match that opens a row beats one inside a sentence, above or below it.
    (
        ["I will Pull main later", "☐ Pull main", "☐ Pull main", "then Pull main again"],
        "Pull main",
        [{"row": 2, "col": 2, "width": 9}],
    ),
    (["please Pull main now"], "pull MAIN", [{"row": 0, "col": 7, "width": 9}]),
    # A wide glyph is one character over two cells.
    (["✅ 日本 Pull main"], "Pull main", [{"row": 0, "col": 8, "width": 9}]),
    # A link drawn without its address: the longest start that opens a row.
    (
        ["☐ Read the release notes and sign off"],
        "Read the [release notes](https://example.test/notes) and sign off",
        [{"row": 0, "col": 2, "width": 22}],
    ),
    # …and never a start inside a sentence, or one too short to mean the task.
    (["see: Read the release notes and sign off"], "Read the [release notes](https://example.test/n) and sign off", []),
    (["☐ Read the docs"], "Read the [release notes](https://example.test/notes) and sign off", []),
    (["nothing here"], "Pull main", []),
    (["☐ ok go"], "ok", []),
]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_find_locates_a_task_on_a_rendered_screen():
    find_src = _slice("var FIND_KEYS", "/* end of the find's pure half")
    program = (
        find_src
        + FAKE_TERM
        + "\nconst vectors = JSON.parse(process.argv[1]);"
        + "\nprocess.stdout.write(JSON.stringify(vectors.map(([rows, text]) => {"
        + "\n    const stream = screen_stream(fake_term(rows, 48));"
        + "\n    return match_boxes(stream, locate(stream, squash(text)));"
        + "\n})));"
    )
    result = subprocess.run(
        ["node", "-e", program, json.dumps([[rows, text] for rows, text, _ in FIND_VECTORS])],
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    assert json.loads(result.stdout) == [boxes for _, _, boxes in FIND_VECTORS]


def test_find_compares_its_text_and_types_only_its_own_scroll_keys():
    listener = _slice("window.addEventListener('message'", "/* Hide xterm's scrollbar")
    assert "data.session === arg_session()" in listener
    find = _slice("var FIND_KEYS", "install_scroll_jump();")
    # The task's text reaches the screen search and nothing that writes: every key typed is a FIND_KEYS entry.
    assert re.findall(r"term\.input\(([^)]*)\)", find) == ["FIND_KEYS[name]", "FIND_KEYS.end", "FIND_KEYS.page_up"]
    for forbidden in ("term.paste", "innerHTML", "postMessage", "fetch("):
        assert forbidden not in find
    keys = re.search(r"var FIND_KEYS = \{([^}]*)\}", find)
    assert keys and "\\r" not in keys[1] and "\\n" not in keys[1]


# The run itself: a fake agent's screen that answers the two scroll keys, and a clock the test turns.
# What the script takes from its page comes first, because the script's last line is a listener.
FIND_RUN_PAGE = r"""
let now = 0;
let timers = [];
const window = {};
const document = { addEventListener() {} };
const setTimeout = (fn, ms) => { const timer = { at: now + ms, fn }; timers.push(timer); return timer; };
const clearTimeout = (timer) => { timers = timers.filter((other) => other !== timer); };
const requestAnimationFrame = (fn) => fn();
Date.now = () => now;
let notice = '';
const image_result = (message) => { notice = message; };
let jump = null;
const show_scroll_jump = (name) => { jump = name; };
function append_node(parent, tag, class_name) {
    const node = {
        class_name, style: {}, children: [], parentNode: parent,
        get firstChild() { return node.children[0] || null; },
        removeChild(child) { node.children.splice(node.children.indexOf(child), 1); },
    };
    parent.children.push(node);
    return node;
}
"""

FIND_RUN_HARNESS = r"""
/* `lines` drawn `rows` at a time from `top`. Page Up is half a screen, as Claude Code's is. */
function agent(lines, top, answers, read_only) {
    const rows = 20;
    const end = lines.length - rows;
    const screen = { children: [], clientWidth: 480, clientHeight: 200 };
    const term = fake_term([], 48);
    term.rows = rows;
    term.keys = [];
    term.options = { disableStdin: !!read_only };
    term.element = { querySelector: () => screen };
    term.onRender = () => ({ dispose() {} });
    const drawn = lines.map((line) => fake_term([line], 48).buffer.active.getLine(0));
    term.buffer.active.getLine = (y) => drawn[term.top + y];
    term.top = top === 'end' ? end : top;
    term.input = (key) => {
        term.keys.push(key === FIND_KEYS.page_up ? 'up' : key === FIND_KEYS.end ? 'end' : 'OTHER');
        if (!answers) return;
        term.top = key === FIND_KEYS.page_up ? Math.max(0, term.top - rows / 2) : end;
    };
    term.marked = () => (screen.children[0] ? screen.children[0].children : []).map((box) => {
        const row = parseFloat(box.style.top) / (screen.clientHeight / rows);
        return [row, lines[term.top + row]];
    });
    return term;
}

function run(term, text) {
    now = 0; timers = []; notice = ''; jump = null;
    window.term = term;
    start_find(text);
    for (let turns = 0; turns < 5000 && find_state && !find_state.held && timers.length; turns++) {
        const next = timers.reduce((first, timer) => (timer.at < first.at ? timer : first));
        timers = timers.filter((timer) => timer !== next);
        now = next.at;
        next.fn();
    }
    return { keys: term.keys.join(' '), marked: term.marked(), notice, jump, held: !!(find_state && find_state.held) };
}

const numbered = (word, count) => Array.from({ length: count }, (_, index) => word + ' ' + (index + 1));
const ASK = '  - [ ] Check the new login flow';
const long_talk = [...numbered('earlier', 30), ASK, ...numbered('line', 199)];
process.stdout.write(JSON.stringify({
    on_screen: run(agent([...numbered('line', 30), ASK, 'done'], 'end', true), 'Check the new login flow'),
    asked_earlier: run(agent(long_talk, 'end', true), 'Check the new login flow'),
    left_scrolled_up: run(agent([...numbered('line', 199), ASK, 'done'], 0, true), 'Check the new login flow'),
    nowhere: run(agent(long_talk, 'end', true), 'This was never asked'),
    deaf_agent: run(agent(long_talk, 'end', false), 'Check the new login flow'),
    read_only: run(agent(long_talk, 'end', true, true), 'Check the new login flow'),
}));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_find_pages_back_to_a_task_and_says_when_it_is_nowhere():
    program = FIND_RUN_PAGE + _slice("var FIND_KEYS", "install_scroll_jump();") + FAKE_TERM + FIND_RUN_HARNESS
    result = subprocess.run(["node", "-e", program], capture_output=True, text=True, timeout=20, check=True)
    ran = json.loads(result.stdout)
    ask = "  - [ ] Check the new login flow"
    # Already on the screen: marked where it is, and nothing typed.
    assert ran["on_screen"] == {"keys": "", "marked": [[18, ask]], "notice": "", "jump": None, "held": True}
    # Asked 199 lines ago: End once, half a screen at a time to it, and one page more because it
    # showed first on the top row, under the pane's buttons. The jump button offers the way back.
    assert ran["asked_earlier"] == {
        "keys": "end " + " ".join(["up"] * 19),
        "marked": [[10, ask]],
        "notice": "",
        "jump": "end",
        "held": True,
    }
    # The view was left at the top and the task is at the end: End alone finds it.
    assert ran["left_scrolled_up"] == {"keys": "end", "marked": [[18, ask]], "notice": "", "jump": None, "held": True}
    # Nowhere: every page read up to the top, then back to the latest message, and it says so.
    nowhere = ran["nowhere"]
    assert nowhere["keys"] == "end " + " ".join(["up"] * 22) + " end"
    assert (nowhere["marked"], nowhere["notice"], nowhere["held"]) == ([], "Not found in this conversation", False)
    # An agent with no such keys: one page asked for, nothing moves, the search stops.
    assert ran["deaf_agent"]["keys"] == "end up end"
    assert ran["deaf_agent"]["notice"] == "Not found in this conversation"
    # A read-only terminal is read and never typed into.
    assert (ran["read_only"]["keys"], ran["read_only"]["notice"]) == ("", "Not on screen")
