"""The shipped page script moving its one socket to another session, run in Node beside a stand-in for ttyd's client.

The stand-in does what ttyd 1.7.7's own does with a socket (`onSocketOpen`, `onSocketClose`, `sendData`): it is what the
script leans on. The real page, tmux and browser are `ui/tests/e2e/session-switch.e2e.ts`'s.
"""

import json
import shutil
import subprocess

import pytest

from tldrack.index_patch import configured_script

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

PAGE = r"""
const sockets = [], posts = [], overlays = [], listeners = {};
const asked = [], written = [];
let reloads = 0, resets = 0, clock = 1000;
Date.now = () => clock;
const timers = [];
const node = () => ({style:{setProperty(){}}, children:[], appendChild(c){c.parent=this;this.children.push(c);}, insertBefore(c){this.appendChild(c);},
    setAttribute(){}, removeAttribute(){}, replaceChildren(){}, contains(){return false;}, getBoundingClientRect(){return {bottom:0};},
    focus(){}, addEventListener(){}, remove(){}});
class Socket extends EventTarget {
    static OPEN = 1;
    constructor(url) { super(); this.url = url; this.readyState = 0; this.sent = []; this.closed = false; sockets.push(this); }
    send(data) { this.sent.push(typeof data === 'string' ? data : new TextDecoder().decode(data)); }
    close() { this.closed = true; this.readyState = 3; }
}
global.CloseEvent = class extends Event { constructor(type, init) { super(type); this.code = init.code; } };
const key_listeners = new Set(), data_listeners = new Set();
const on = (set) => (fn) => { set.add(fn); return {dispose(){ set.delete(fn); }}; };
const overlay = new (class { showOverlay(text) { overlays.push(text); } })();
const term = {options:{}, cols:80, rows:24, _addonManager:{_addons:[{instance:overlay}]}, onKey:on(key_listeners), onData:on(data_listeners),
    reset(){ resets++; }, write(data, done){ written.push(data); if (done) done(); }, focus(){}, attachCustomKeyEventHandler(){}};
const press = (keys) => { for (const key of keys) { for (const fn of key_listeners) fn({key}); for (const fn of data_listeners) fn(key); } };
global.window = {location:{href:'http://localhost:7681/?arg=attach%3Aa&fontSize=18', pathname:'/', set hash(value){ this.href = this.href.split('#')[0] + '#' + value; }, reload(){ reloads++; }}, WebSocket:Socket, term,
    parent:{postMessage(data){ posts.push(data); }}, innerHeight:800, dispatchEvent(){}, addEventListener(type, fn){ (listeners[type] ||= []).push(fn); }};
global.document = {createElement:node, head:node(), body:node(), documentElement:node(), addEventListener(){}};
global.setInterval = () => 0; global.clearInterval = () => {};
global.setTimeout = (fn, ms) => { timers.push({fn, at:clock + (ms || 0)}); return timers.length; };
global.fetch = window.fetch = async (url) => { asked.push(new URL(url).pathname); return new Response('{"token": "t"}', {status:String(url).endsWith('/token') ? 200 : 404}); };

// ttyd's client, as far as a socket goes. Its token fetch is the `tokens` it waits for.
const tokens = [];
const client = {
    disposables:[], reconnect:true,
    connect() {
        const socket = client.socket = new window.WebSocket('ws://localhost:7681/ws' + '?arg=attach%3Aa&fontSize=18', ['tty']);
        const hear = (type, fn) => { socket.addEventListener(type, fn); client.disposables.push({dispose(){ socket.removeEventListener(type, fn); }}); };
        hear('open', () => {
            socket.send(new TextEncoder().encode('{"AuthToken":""}'));
            if (client.opened) { term.reset(); overlay.showOverlay('Reconnected'); }
            client.opened = true;
            client.disposables.push(term.onData((data) => { if (socket.readyState === 1) socket.send(new TextEncoder().encode('0' + data)); }));
        });
        hear('close', ({code}) => {
            overlay.showOverlay('Connection Closed');
            for (const one of client.disposables.splice(0)) one.dispose();
            if (code !== 1000) tokens.push(client.connect);
        });
    },
};
const token = () => tokens.shift()();
const tick = () => { for (const {fn, at} of timers.splice(0)) at <= clock ? fn() : timers.push({fn, at}); };
const open = (socket) => { socket.readyState = 1; socket.dispatchEvent(new Event('open')); tick(); };
const says = (socket, text) => { const event = new Event('message'); event.data = new TextEncoder().encode('0' + text).buffer; socket.dispatchEvent(event); };
const drop = (socket, code) => { socket.readyState = 3; socket.dispatchEvent(new CloseEvent('close', {code})); };
const post = (data, origin = 'http://localhost:7682') => { for (const fn of listeners.message) fn({source:window.parent, origin, data}); };
const turn_to = (session, typed = true) => {
    post({type:'tldrack-terminal-switch', arg:'attach:' + session, typed});
};
const args = () => sockets.map((socket) => new URL(socket.url).searchParams.get('arg'));
const keys = (index) => sockets[index].sent.filter((data) => data[0] === '0').map((data) => data.slice(1)).join('');
"""

#: The page is up on session `a`, which has printed.
UP = "client.connect(); open(sockets[0]); says(sockets[0], 'a$ ');"


def page(steps: str, answer: str, end: str = "", before: str = ""):
    script = configured_script(7682, ("http://localhost:7682",)).rsplit("<script>", 1)[1].replace("</script>", "")
    ran = subprocess.run(
        [
            "node",
            "-e",
            f"{PAGE}\n{before}\n{script}\n{steps}\nprocess.stdout.write(JSON.stringify({answer}));process.exit(0);{end}",
        ],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert ran.returncode == 0, ran.stderr
    return json.loads(ran.stdout)


def test_a_switch_moves_the_one_socket_and_loads_nothing():
    said = page(
        UP + "turn_to('b'); token(); open(sockets[1]); says(sockets[1], 'b$ '); press('ls');",
        "{args:args(), closed:sockets.map(s=>s.closed), a:keys(0), b:keys(1), reloads, overlays, posts}",
    )
    assert said == {
        "args": ["attach:a", "attach:b"],
        "closed": [True, False],
        "a": "",
        "b": "ls",
        "reloads": 0,
        "overlays": [],
        "posts": [{"type": "tldrack-terminal-attached", "session": name} for name in "ab"],
    }


def test_the_last_session_is_wiped_before_the_next_one_answers():
    assert page(UP + "turn_to('b');", "[resets, sockets.length]") == [1, 1]


def test_keys_typed_too_early_reach_the_pressed_session_in_order():
    # Before there is a socket, before it is open, and before the session printed.
    steps = "turn_to('b'); press('ab'); token(); press('c'); open(sockets[1]); press('de');"
    assert page(UP + steps, "[keys(0), keys(1)]") == ["", ""], "a key went out before the session was there"
    assert page(UP + steps + "says(sockets[1], 'b$ '); press('f');", "[keys(0), keys(1)]") == ["", "abcdef"]


def test_without_a_press_no_early_key_is_kept():
    steps = "turn_to('b', false); press('ab'); token(); press('c'); open(sockets[1]); says(sockets[1], 'b$ '); press('d');"
    assert page(UP + steps, "[keys(0), keys(1)]") == ["", "d"]


@pytest.mark.parametrize("reached", ["", "token();", "token(); open(sockets[1]); press('y');"])
def test_a_second_switch_drops_the_keys_of_the_first(reached):
    # However far the way to `b` got, what was typed for it is not `c`'s, and `b` does not get it either.
    steps = f"turn_to('b'); press('x'); {reached} turn_to('c'); press('z'); token(); open(sockets.at(-1)); says(sockets.at(-1), 'c$ ');"
    said = page(
        UP + steps,
        "{last:args().at(-1), keys:sockets.map((_, i)=>keys(i)), open:sockets.filter(s=>!s.closed).length, tokens:tokens.length, overlays}",
    )
    assert said["last"] == "attach:c"
    assert said["keys"] == [""] * (len(said["keys"]) - 1) + ["z"]
    assert (said["open"], said["tokens"], said["overlays"]) == (1, 0, [])


def test_a_session_that_answers_late_gets_no_old_keys():
    steps = "turn_to('b'); press('rm'); token(); open(sockets[1]); clock += 3001; says(sockets[1], 'b$ '); press('l');"
    assert page(UP + steps, "keys(1)") == "l"
    # The same with nothing printed at all: what is typed from then on is sent.
    assert page(UP + steps.replace("says(sockets[1], 'b$ ')", "tick()"), "keys(1)") == "l"


def test_the_cursor_and_the_colours_of_the_last_session_go_with_it():
    # xterm's own reset leaves these. What it does clear is asked of the real one: session-switch.e2e.ts.
    own = "Object.assign(term.options, {cursorStyle:'block', cursorBlink:false});" + UP
    steps = own + "Object.assign(term.options, {cursorStyle:'bar', cursorBlink:true}); turn_to('b');"
    assert page(steps, "[term.options.cursorStyle, term.options.cursorBlink, written]") == [
        "block",
        False,
        ["\x1bc\x1b]104\x07\x1b]110\x07\x1b]111\x07\x1b]112\x07"],
    ]


def test_a_scroll_event_right_after_the_wipe_does_not_reach_xterm():
    # xterm would divide by the height of a row, which is 0 until the frame after a reset.
    element = "const heard = []; term.element = {addEventListener(type, fn, capture){ heard.push({type, fn, capture}); }};"
    scroll = "const scroll = (height) => { let stopped = false; term._core = {viewport:{_currentRowHeight:height}};"
    scroll += "for (const {fn} of heard) fn({stopImmediatePropagation(){ stopped = true; }}); return stopped; };"
    steps = element + scroll + UP + "turn_to('b'); token(); turn_to('c');"
    assert page(steps, "[heard.map(({type, capture}) => [type, capture]), scroll(0), scroll(17)]") == [
        [["scroll", True]],
        True,
        False,
    ]


def test_a_switch_that_fails_half_way_gives_its_keys_to_nobody():
    # The socket for `b` never opens. ttyd then waits for Enter, and the one it opens is `b`'s again.
    failed = UP + "turn_to('b'); press('rm x'); token(); press('y'); drop(sockets[1], 1006); press('z');"
    again = failed + "token(); open(sockets[2]); says(sockets[2], 'b$ '); press('k');"
    assert page(again, "[args(), keys(0), keys(1), keys(2)]") == [["attach:a", "attach:b", "attach:b"], "", "", "k"]
    # Turned back to `a` instead: nothing of what was typed for `b` comes along.
    back = failed + "turn_to('a'); token(); open(sockets.at(-1)); says(sockets.at(-1), 'a$ ');"
    assert page(back, "[keys(0), keys(1), keys(sockets.length - 1), reloads]") == ["", "", "", 1]


def test_a_session_that_ends_during_the_switch_takes_its_keys_with_it():
    ended = UP + "turn_to('b'); press('ls'); token(); open(sockets[1]); press('x'); drop(sockets[1], 1000);"
    back = ended + "turn_to('a');"
    assert page(back, "[keys(0), keys(1), reloads, sockets.length]") == ["", "", 1, 2]


def test_a_paste_during_a_switch_reaches_the_new_session_or_nobody():
    # A paste is terminal data and no key: with no socket yet it goes nowhere, and after that it waits like a key.
    paste = "const paste = (text) => { for (const fn of data_listeners) fn(text); };"
    steps = UP + paste + "turn_to('b'); paste('early'); token(); open(sockets[1]); paste('late'); const held = keys(1);"
    assert page(steps + "says(sockets[1], 'b$ ');", "[keys(0), held, keys(1)]") == ["", "", "late"]
    assert page(steps + "turn_to('c'); token(); open(sockets[2]); says(sockets[2], 'c$ ');", "[0,1,2].map(keys)") == ["", "", ""]


def test_a_dropped_socket_comes_back_to_the_session_the_page_shows():
    steps = "turn_to('b'); token(); open(sockets[1]); says(sockets[1], 'b$ '); drop(sockets[1], 1006); token();"
    assert page(UP + steps, "[args(), overlays, reloads]") == [["attach:a", "attach:b", "attach:b"], ["Connection Closed"], 0]


def test_with_no_socket_to_leave_the_page_is_loaded_again():
    # The session ended, and ttyd waits for Enter.
    ended = UP + "drop(sockets[0], 1000); turn_to('b');"
    assert page(ended, "[reloads, sockets.length]") == [1, 1]
    # It asks for `b` when it is there again, and a browser that let go of the load for the rack's own change is asked again.
    assert page(ended + "for (const fn of listeners.hashchange) fn();", "[new URL(window.location.href).hash, reloads]") == [
        "#arg=attach%3Ab",
        2,
    ]


def test_a_page_loaded_again_asks_for_the_session_in_its_fragment():
    address = "window.location.hash = 'arg=attach%3Ab';"
    assert page(UP, "[args(), posts[0].session]", before=address) == [["attach:b"], "b"]


def test_an_address_that_changes_before_the_message_does_not_pass_for_the_switch():
    # The rack changes the address and posts the message, and the first of the two can land first.
    address = UP + "window.location.hash = 'arg=attach%3Ab'; for (const fn of listeners.hashchange) fn();"
    # Until the message: still `a`, in name too, so a key goes where the screen says.
    assert page(address + "press('x');", "[args(), keys(0), reloads]") == [["attach:a"], "x", 0]
    switched = address + "turn_to('b'); press('y'); token(); open(sockets[1]); says(sockets[1], 'b$ ');"
    assert page(switched, "[args(), sockets[0].closed, keys(0), keys(1), posts.at(-1).session]") == [
        ["attach:a", "attach:b"],
        True,
        "",
        "y",
        "b",
    ]


def test_the_rack_changing_the_address_afterwards_is_no_second_switch():
    # The address says `b` late, when the page is on `c` already.
    steps = "turn_to('b'); token(); turn_to('c'); token(); open(sockets.at(-1)); window.location.hash = 'arg=attach%3Ab';"
    assert page(UP + steps + "for (const fn of listeners.hashchange) fn();", "[args().at(-1), reloads, tokens.length]") == [
        "attach:c",
        0,
        0,
    ]


def test_only_the_rack_may_switch():
    steps = "post({type:'tldrack-terminal-switch', arg:'attach:b', typed:true}, 'https://elsewhere.example');"
    assert page(UP + steps, "[resets, sockets[0].closed]") == [0, False]


def test_a_switch_asks_for_no_new_token_and_a_dropped_socket_does():
    ask = "const answers = []; const token_of = async () => (await (await window.fetch('http://localhost:7681/token')).json()).token;"
    steps = (
        ask
        + "answers.push(await token_of()); await 0; await 0; turn_to('b'); answers.push(await token_of()); token(); answers.push(await token_of());"
    )
    assert page(f"(async () => {{ {UP} {steps}", "answers.concat(asked.filter((path) => path === '/token').length)", "})()") == [
        "t",
        "t",
        "t",
        2,
    ]


def test_the_same_session_written_another_way_is_no_switch():
    assert page(UP + "turn_to('a');", "[reloads, resets, sockets[0].closed]") == [0, 0, False]
