"""Execute the shipped clipboard transport in Node, with no browser/server."""

import json
import subprocess

import pytest

from tldrack.index_patch import configured_script, patch_index_html

HARNESS = r"""
const config = JSON.parse(process.argv[1]);
const listeners = {}, uploads = [], pasted = [], typed = [], elements = [];
function element() {
    const node = {style:{setProperty(k,v){this[k]=v;}}, attrs:{}, listeners:{}, children:[],
        appendChild(child){ child.parent = this; this.children.push(child); },
        insertBefore(child, before){
            child.parent = this;
            const at = this.children.indexOf(before);
            this.children.splice(at === -1 ? this.children.length : at, 0, child);
        }, setAttribute(k, v){this.attrs[k] = v;}, removeAttribute(k){delete this.attrs[k];},
        addEventListener(type, fn){this.listeners[type] = fn;}};
    elements.push(node); return node;
}
global.window = {location:{href:config.url || 'http://localhost:7681/?arg=codex'},
    term:{options:{disableStdin:!!config.readonly},paste(text){pasted.push(text);},
        input(text){typed.push(text);},focus(){},
        attachCustomKeyEventHandler(){}},
    addEventListener(type, fn){(listeners[type] ||= []).push(fn);}};
global.document = {createElement:element, head:element(), body:element(),
    addEventListener:window.addEventListener, documentElement:element()};
const prefs = new Map(Object.entries(config.saved || {}));
if (!config.block_storage) window.localStorage = {
    getItem(key){return prefs.get(key) ?? null;},
    setItem(key,value){prefs.set(key,value);}, removeItem(key){prefs.delete(key);}
};
const intervals = [];
global.setInterval = (fn) => { intervals.push(fn); return 1; };
global.clearInterval = () => {};
global.FileReader = class {
    readAsDataURL(file){ this.result = 'data:image/png;base64,aW1hZ2U='; this.onload(); }
};
global.fetch = async (url, options) => {
    // The skills plugin's allow-list (index_patch.py `draw_runnable`): a read, never an upload.
    if (String(url).endsWith('/plugin/claude-skills/state')) {
        if (config.no_skills_plugin) throw new Error('connection refused');
        return {ok:true, json:async()=>({runnable:(config.runnable || []).map(key=>({key, skill:key, session:key}))})};
    }
    // What mounted plugins declared (index_patch.py `draw_plugin_buttons`): also a read.
    if (String(url).endsWith('/pane-buttons')) {
        if (config.no_pane_buttons) throw new Error('connection refused');
        return {ok:true, json:async()=>({buttons:config.pane_buttons || [], refused:[]})};
    }
    const secret = options && options.headers && options.headers['X-VC-Decision-Secret'];
    uploads.push({url, body:options === undefined || options.body === undefined ? null : JSON.parse(options.body),
        ...(secret ? {secret} : {})});
    if (config.changed) window.term = {};
    return {ok:!config.fail, json:async()=>config.fail ? {error:'Disk full'}
        : config.reply ? config.reply
        : {paste:config.draw ? 'Draw it ' : '/tmp/image.png '}};
};
"""

PROBE = r"""
let claimed = false, stopped = false, drop_effect = null;
const file = {type:'image/png', size:config.oversize ? 9000000 : 10};
const item = {kind:'file',type:'image/png',getAsFile:()=>file};
const event = {isTrusted:!config.synthetic,clipboardData:{items:config.text ? [] : [item, ...(config.multiple ? [item] : [])]},
    preventDefault(){claimed=true;},stopImmediatePropagation(){stopped=true;}};
if (config.draw) elements.find(e=>e.textContent === 'DRAW').listeners.click();
else if (config.skills) elements.find(e=>e.textContent === 'SKILLS').listeners.click();
else if (config.sync) {
    const button = elements.find(e=>e.textContent === 'SYNC');
    for (let press = 0; press < config.sync; press++) button.listeners.click();
}
else if (config.top) {
    // One reference: the label changes with each press.
    const button = elements.find(e=>e.textContent === 'TOP');
    for (let press = 0; press < config.top; press++) button.listeners.click();
}
else if (config.press) {
    // A plugin's button exists only once GET /pane-buttons has answered.
    setTimeout(()=>elements.find(e=>e.textContent === config.press).listeners.click(), 5);
}
else if (config.deps) elements.find(e=>e.textContent === 'DEPS').listeners.click();
else if (config.checks) elements.find(e=>e.textContent === 'CHECKS').listeners.click();
else if (config.opens) {
    // The terminal opens: the poll runs once, which loads a lead's merge toggle; `flip` presses it.
    for (const fn of intervals) fn();
    setTimeout(()=>{
        if (config.flip) elements.find(e=>e.attrs['aria-label'] === 'Merge setting').listeners.click();
        // `step`: press the MAX WORKERS stepper's − or + (lead/runs.py § THE WORKER CEILING).
        if (config.step) elements.find(e=>e.attrs['aria-label'] === (config.step < 0 ? 'Fewer workers' : 'More workers')).listeners.click();
        // `rekey`: press REKEY, drawn only while the bridge says this lead's pane wants one (lead/keys.py).
        if (config.rekey) elements.find(e=>e.textContent === 'REKEY').listeners.click();
    }, 5);
}
else if (config.messages) {
    // Who posts: the frame that holds this page (`parent`), or any other window, from `origin`.
    window.parent = config.top_level ? window : {};
    window.dispatchEvent = () => {};
    global.Event = class {};
    for (const message of config.messages) {
        const source = message.parent ? window.parent : {};
        for (const fn of listeners.message || []) fn({source, origin:message.origin, data:message.data});
    }
}
else if (config.drop) {
    // What the operator drags onto the pane: a picture, another kind of file, or text.
    const files = {image:[file, file], pdf:[{type:'application/pdf', size:10}], text:[]}[config.drop];
    const dropped = {isTrusted:!config.synthetic,
        dataTransfer:{types:config.drop === 'text' ? ['text/plain'] : ['Files'], files},
        preventDefault(){claimed=true;},stopImmediatePropagation(){stopped=true;}};
    for (const fn of listeners.dragover || []) fn(dropped);
    drop_effect = dropped.dataTransfer.dropEffect || null;
    for (const fn of listeners.drop || []) fn(dropped);
}
else for (const fn of listeners.paste || []) fn(event);
const options = () => elements.filter(e=>e.attrs.role === 'switch' && e.type === 'checkbox' && !e.parent.hidden);
setTimeout(()=>{
    for (const title of config.hide || []) {
        const input = options().find(e=>e.parent.textContent === title);
        input.checked = false;
        input.listeners.change();
    }
    if (config.bulk) elements.find(e=>e.textContent === config.bulk).listeners.click();
    if (config.storage) for (const fn of listeners.storage) fn(config.storage);
}, 10);
const on_page = (node) => { while (node.parent) node = node.parent; return node === document.body; };
// The answer is the end: a timer the page left armed (SYNC's 4 seconds) must not hold node open.
setTimeout(()=>process.stdout.write(JSON.stringify({claimed,stopped,drop_effect,uploads,pasted,typed,
    font_size:window.term?.options?.fontSize ?? null,
    saved:Object.fromEntries(prefs),
    choices:Object.fromEntries(options().map(e=>[e.parent.textContent, e.checked])),
    hidden:elements.filter(e=>e.hidden && e.className?.includes('rack-control') && on_page(e)).map(e=>e.textContent || e.attrs['aria-label']).filter(Boolean),
    drawn:elements.filter(e=>e.textContent && on_page(e) && !e.hidden).map(e=>e.textContent),
    pane_row:(elements.find(e=>e.textContent === 'IMAGE').parent?.children || [])
        .filter(e=>e.listeners.click).map(e=>({text:e.textContent, title:e.title, label:e.attrs['aria-label']})),
    notices:elements.map(e=>e.textContent).filter(Boolean),
    checked:elements.filter(e=>e.attrs['aria-checked'] === 'true').map(e=>e.attrs['aria-label']),
    toggle:(()=>{ const t = elements.find(e=>e.attrs['aria-label'] === 'Merge setting');
        return t && {display:t.style.display, title:t.title,
            words:t.children.filter(c=>c.textContent !== '|').map(c=>({text:c.textContent, color:c.style.color}))}; })(),
    stepper:(()=>{ const g = elements.find(e=>e.attrs['aria-label'] === 'Worker ceiling');
        return g && {display:g.style.display, title:g.title, text:g.children.map(c=>c.textContent),
            disabled:g.children.filter(c=>c.disabled).map(c=>c.attrs['aria-label'])}; })(),
    rekey:elements.find(e=>e.textContent === 'REKEY')?.style.display ?? null}), ()=>process.exit(0)), 20);
"""


def run_paste(trusted_parents=(), **config):
    script = configured_script(7792, tuple(trusted_parents)).split("<script>", 1)[1].split("</script>", 1)[0]
    result = subprocess.run(
        ["node", "-e", HARNESS + script + PROBE, json.dumps(config)], capture_output=True, text=True, check=True, timeout=10
    )
    return json.loads(result.stdout)


def test_image_paste_transports_bytes_and_inserts_path_without_enter():
    result = run_paste(multiple=True)
    assert result["claimed"] and result["stopped"]
    upload = {"url": "http://localhost:7792/images", "body": {"data": "aW1hZ2U=", "session": "codex"}}
    assert result["uploads"] == [upload] * 2, "each upload names the pane's session (session_images.py § A DRAFT)"
    assert result["pasted"] == ["/tmp/image.png "] * 2


def test_a_dropped_picture_is_uploaded_like_a_pasted_one():
    result = run_paste(drop="image")
    assert result["claimed"] and result["stopped"] and result["drop_effect"] == "copy"
    assert [upload["body"] for upload in result["uploads"]] == [{"data": "aW1hZ2U=", "session": "codex"}] * 2
    assert result["pasted"] == ["/tmp/image.png "] * 2


def test_a_dropped_file_never_replaces_the_terminal_and_only_a_real_picture_drop_uploads():
    other = run_paste(drop="pdf")
    assert other["claimed"] and other["stopped"], "unclaimed, the browser opens the file in place of the terminal"
    assert other["uploads"] == [] and "Drop a PNG, JPEG, GIF or WebP image" in other["notices"]
    synthetic = run_paste(drop="image", synthetic=True)
    assert synthetic["claimed"] and synthetic["uploads"] == synthetic["pasted"] == []
    text = run_paste(drop="text")
    assert not text["claimed"] and not text["stopped"] and text["drop_effect"] is None
    assert text["uploads"] == []


@pytest.mark.parametrize("config", [{"text": True}, {"synthetic": True}])
def test_text_paste_and_synthetic_events_are_untouched(config):
    result = run_paste(**config)
    assert not result["claimed"] and not result["stopped"]
    assert result["uploads"] == result["pasted"] == []


@pytest.mark.parametrize(
    "config,message",
    [
        ({"fail": True}, "Disk full"),
        ({"oversize": True}, "Image is empty or exceeds 8 MB"),
        ({"readonly": True}, "Terminal is not writable"),
    ],
)
def test_failure_is_visible_and_never_types_into_terminal(config, message):
    result = run_paste(**config)
    assert result["pasted"] == []
    assert message in result["notices"]


def test_remote_upload_uses_viewed_host_and_mapped_port():
    result = run_paste(url="https://mac.tail.example/?arg=codex")
    assert result["uploads"][0]["url"] == "https://mac.tail.example:8443/images"
    result = run_paste(url="https://mac.tail.example/?imageBridgePort=9443")
    assert result["uploads"][0]["url"] == "https://mac.tail.example:9443/images"
    assert result["uploads"][0]["body"] == {"data": "aW1hZ2U="}, "a pane that names no session sends none"


def test_patch_has_the_configured_status_port():
    assert "var image_bridge_port = 7792;" in patch_index_html("<body></body>", 7792)
    with pytest.raises(ValueError):
        configured_script("7792;alert(1)")


def test_patch_has_the_operators_origins_and_nothing_that_could_leave_the_script():
    patched = patch_index_html("<body></body>", 7792, ("https://rack.example", "https://mac.tail.example:8443"))
    assert 'var trusted_parents = ["https://mac.tail.example:8443", "https://rack.example"];' in patched
    for bad in ("https://x</script><script>alert(1)//", 'https://x";alert(1)//', "javascript:alert(1)", "https://[fd7a::1]"):
        with pytest.raises(ValueError):
            configured_script(7792, (bad,))


KEY = {"type": "tldrack-terminal-key", "key": "ctrl_c"}


RACK_PAGE = "http://localhost:7682"


def test_soft_keys_come_only_from_the_frame_that_holds_the_page_on_a_trusted_origin():
    sent = [
        (RACK_PAGE, True),  # the rack page
        ("https://rack.example", True),  # an origin the operator allowed
        ("http://127.0.0.1:5173", True),  # a page on another local port: a preview, a docs server
        ("http://[::1]:7682", True),  # the bridge binds 127.0.0.1: a page there is another process's
        ("https://localhost:7682", True),  # another scheme is another origin
        ("https://evil.example", True),  # a hostile parent (its frame-ancestors refusal is the first lock)
        (RACK_PAGE, False),  # a frame BESIDE the terminal, even on the rack's own origin
        ("http://localhost.evil.example", True),
        ("https://rack.example:8443", True),  # another port is another origin
        ("null", True),
    ]
    result = run_paste(
        trusted_parents=[RACK_PAGE, "https://rack.example"],
        messages=[{"origin": origin, "parent": parent, "data": KEY} for origin, parent in sent],
    )
    assert result["typed"] == ["\x03"] * 2


def test_a_page_nobody_frames_takes_no_posts_and_config_obeys_the_same_rule():
    rack = {"trusted_parents": [RACK_PAGE]}
    assert run_paste(top_level=True, messages=[{"origin": RACK_PAGE, "parent": True, "data": KEY}], **rack)["typed"] == []
    config = {"type": "tldrack-terminal-config", "font_size": 30}
    assert run_paste(messages=[{"origin": "https://evil.example", "parent": True, "data": config}], **rack)["font_size"] is None
    assert run_paste(messages=[{"origin": RACK_PAGE, "parent": True, "data": config}], **rack)["font_size"] == 30
    assert run_paste(messages=[{"origin": RACK_PAGE, "parent": True, "data": config}])["font_size"] is None, (
        "a page built with no list trusts no parent"
    )


def test_a_host_one_release_behind_still_drives_the_font_and_the_key_bar():
    # Legacy (step 6.8): the names before 0.1.0 are read for one release.
    legacy = [
        {"type": "voidcraft-terminal-config", "font_size": 24},
        {"type": "voidcraft-terminal-key", "key": "escape"},
        {"type": "other-terminal-key", "key": "ctrl_c"},
    ]
    result = run_paste(
        trusted_parents=[RACK_PAGE],
        messages=[{"origin": RACK_PAGE, "parent": True, "data": data} for data in legacy],
    )
    assert result["font_size"] == 24
    assert result["typed"] == ["\x1b"]


@pytest.mark.parametrize("url", ["http://localhost:7681/?arg=codex", "http://localhost:7681/?arg=attach:codex"])
def test_draw_asks_the_canvas_plugin_for_this_sessions_request_and_pastes_it_without_enter(url):
    result = run_paste(draw=True, url=url)
    assert result["uploads"] == [{"url": "http://localhost:7792/plugin/agent-canvas/draw?session=codex", "body": None}]
    assert result["pasted"] == ["Draw it "]


@pytest.mark.parametrize(
    "config,message",
    [
        ({"url": "http://localhost:7681/"}, "No session named in this pane"),
        ({"url": "http://localhost:7681/?arg=a%20b"}, "No session named in this pane"),
        ({"readonly": True}, "Terminal is not writable"),
        ({"fail": True}, "Disk full"),
        ({"changed": True}, "Terminal changed; press DRAW again"),
    ],
)
def test_draw_never_types_without_a_session_a_plugin_answer_or_the_same_terminal(config, message):
    result = run_paste(draw=True, **config)
    assert result["pasted"] == []
    assert message in result["notices"]


@pytest.mark.parametrize("view,notice", [("skills", "Skills on the canvas"), ("canvas", "Canvas back")])
def test_skills_flips_this_panes_canvas_and_never_types(view, notice):
    result = run_paste(skills=True, url="http://localhost:7681/?arg=attach:codex", reply={"view": view})
    assert result["uploads"] == [
        {"url": "http://localhost:7792/plugin/agent-canvas/view", "body": {"session": "codex", "view": "toggle"}}
    ]
    assert result["pasted"] == []
    assert notice in result["notices"]


@pytest.mark.parametrize(
    "config,message",
    [
        ({"url": "http://localhost:7681/"}, "No session named in this pane"),
        ({"fail": True}, "Disk full"),
    ],
)
def test_skills_says_why_when_it_cannot_flip(config, message):
    result = run_paste(skills=True, **config)
    assert result["pasted"] == []
    assert message in result["notices"]


def test_sync_does_nothing_on_one_press():
    result = run_paste(sync=1)
    assert result["uploads"] == [] and result["pasted"] == []
    assert "CONFIRM SYNC?" in result["notices"]


@pytest.mark.parametrize(
    "created,notice",
    [
        (True, "sync-main started: see its row in the rack"),
        (False, "sync-main is already running: see its row in the rack"),
    ],
)
def test_sync_starts_its_own_session_on_the_second_press_and_never_types(created, notice):
    result = run_paste(sync=2, reply={"skill": "sync-main", "session": "sync-main", "created": created})
    assert result["uploads"] == [{"url": "http://localhost:7792/plugin/claude-skills/run", "body": {"skill": "sync-main"}}]
    assert result["pasted"] == []
    assert notice in result["notices"]


def test_sync_failure_is_visible():
    assert "Disk full" in run_paste(sync=2, fail=True)["notices"]


def test_merge_prs_has_no_button_of_its_own():
    # SYNC runs merge-prs as its first half; a second button would race a second agent on main.
    assert "⇄ MERGE PRS" not in run_paste(sync=1)["notices"]


@pytest.mark.parametrize(
    "created,notice",
    [
        (True, "deps-update started: see its row in the rack"),
        (False, "deps-update is already running: see its row in the rack"),
    ],
)
def test_deps_starts_its_own_session_on_one_press_and_never_types(created, notice):
    result = run_paste(deps=True, reply={"skill": "deps-update", "session": "deps-update", "created": created})
    assert result["uploads"] == [{"url": "http://localhost:7792/plugin/claude-skills/run", "body": {"skill": "deps-update"}}]
    assert result["pasted"] == []
    assert notice in result["notices"]


def test_deps_failure_is_visible():
    assert "Disk full" in run_paste(deps=True, fail=True)["notices"]


def test_checks_starts_the_ci_sweep_on_one_press_and_never_types():
    result = run_paste(checks=True, reply={"skill": "ci-sweep", "session": "ci-sweep", "created": True})
    assert result["uploads"] == [{"url": "http://localhost:7792/plugin/claude-skills/run", "body": {"skill": "ci-sweep"}}]
    assert result["pasted"] == []
    assert "ci-sweep started: see its row in the rack" in result["notices"]


STATES = {
    "auto": {"label": "AUTO-MERGE", "title": "auto title"},
    "manual": {"label": "MANUAL-MERGE", "title": "manual title"},
}


def lead_view(merge="manual", lead=True, ceiling=None, **extra):
    # The fake bridge answers every fetch alike, so this also serves as GET /decision-secret's answer.
    view = {"session": "codex", "lead": lead, "merge": merge, "states": STATES, "secret": "s3cret", **extra}
    if ceiling is not None:  # an older bridge sends none
        view.update(ceiling=ceiling, ceiling_max=8)
    return view


def test_a_leads_pane_draws_the_merge_toggle_with_the_current_word_bright():
    result = run_paste(opens=True, url="http://localhost:7681/?arg=attach:codex", reply=lead_view("manual"))
    assert result["uploads"] == [{"url": "http://localhost:7792/lead/state?session=codex", "body": None}]
    toggle = result["toggle"]
    assert toggle["display"] == "flex" and toggle["title"] == "manual title"
    (auto, manual) = toggle["words"]
    assert (auto["text"], manual["text"]) == ("AUTO-MERGE", "MANUAL-MERGE")
    assert manual["color"] != auto["color"], "the current word is the bright one"
    assert result["checked"] == [] and result["pasted"] == []


def test_the_two_states_wear_two_hues():
    auto = run_paste(opens=True, reply=lead_view("auto"))["toggle"]["words"][0]["color"]
    manual = run_paste(opens=True, reply=lead_view("manual"))["toggle"]["words"][1]["color"]
    assert auto != manual
    assert run_paste(opens=True, reply=lead_view("auto"))["checked"] == ["Merge setting"]


@pytest.mark.parametrize("reply", [lead_view(lead=False), {"error": "x"}, {}])
def test_any_other_pane_shows_nothing_top_left(reply):
    result = run_paste(opens=True, reply=reply)
    assert result["toggle"]["display"] == "none" and result["toggle"]["words"] == []


def test_one_click_flips_it_for_this_session_with_the_decision_secret_and_never_types():
    result = run_paste(opens=True, flip=True, reply=lead_view("manual"))
    assert result["uploads"][1] == {"url": "http://localhost:7792/decision-secret", "body": None}
    assert result["uploads"][2] == {
        "url": "http://localhost:7792/lead/merge-mode",
        "body": {"lead": "codex", "merge": "auto"},
        "secret": "s3cret",
    }
    assert result["pasted"] == [] and result["typed"] == []


def test_no_secret_no_flip():
    view = lead_view("manual")
    del view["secret"]
    result = run_paste(opens=True, flip=True, reply=view)
    assert [u["url"] for u in result["uploads"]][-1] == "http://localhost:7792/decision-secret"
    assert "No decision secret: restart the bridge" in result["notices"]


def test_a_flip_confirms_through_the_notice():
    # The fake bridge answers every fetch alike: the flip's answer says AUTO-MERGE.
    result = run_paste(opens=True, flip=True, reply=lead_view("auto"))
    assert result["uploads"][2]["body"] == {"lead": "codex", "merge": "manual"}
    assert "AUTO-MERGE from the coordinator's next wake" in result["notices"]


def test_no_session_in_the_url_draws_no_toggle():
    result = run_paste(opens=True, url="http://localhost:7681/", reply=lead_view())
    # Never shown: it keeps the `display:none` it was created with (the fake parses no cssText).
    assert result["uploads"] == [] and result["toggle"].get("display") != "flex" and result["toggle"]["words"] == []


def test_a_leads_pane_draws_the_max_workers_stepper_beside_the_toggle():
    result = run_paste(opens=True, reply=lead_view(ceiling=5, run_cap=3, worker_live=2))
    stepper = result["stepper"]
    assert stepper["display"] == "flex" and stepper["text"] == ["MAX WORKERS", "−", "5", "+"]
    assert "at most 5 workers" in stepper["title"] and "the coordinator runs 3 · 2 live" in stepper["title"]
    assert stepper["disabled"] == []


@pytest.mark.parametrize(("ceiling", "disabled"), [(1, ["Fewer workers"]), (8, ["More workers"])])
def test_the_stepper_stops_at_its_bounds(ceiling, disabled):
    assert run_paste(opens=True, reply=lead_view(ceiling=ceiling))["stepper"]["disabled"] == disabled


def test_an_older_bridge_or_another_pane_draws_no_stepper():
    assert run_paste(opens=True, reply=lead_view())["stepper"]["display"] == "none", "no ceiling: the toggle alone"
    assert run_paste(opens=True, reply=lead_view(lead=False, ceiling=3))["stepper"]["display"] == "none"


@pytest.mark.parametrize(("step", "sent"), [(-1, 3), (1, 5)])
def test_a_step_posts_the_new_ceiling_with_the_decision_secret_and_never_types(step, sent):
    result = run_paste(opens=True, step=step, reply=lead_view(ceiling=4))
    assert result["uploads"][1] == {"url": "http://localhost:7792/decision-secret", "body": None}
    assert result["uploads"][2] == {
        "url": "http://localhost:7792/lead/ceiling",
        "body": {"parallel": sent, "lead": "codex"},
        "secret": "s3cret",
    }
    assert result["pasted"] == [] and result["typed"] == []


def test_a_step_says_when_the_run_cap_followed_it_down():
    # The fake bridge answers every fetch alike: this is also the POST's answer.
    lowered = run_paste(opens=True, step=-1, reply=lead_view(ceiling=2, run_cap=2, lowered_from=3))
    assert "MAX WORKERS 2: the run cap went 3 → 2, no worker is killed" in lowered["notices"]
    raised = run_paste(opens=True, step=1, reply=lead_view(ceiling=6, run_cap=2, lowered_from=None))
    assert "MAX WORKERS 6 from the coordinator's next wake" in raised["notices"]


def test_rekey_shows_only_while_the_bridge_says_the_lead_wants_one():
    assert run_paste(opens=True, reply=lead_view(rekey=True))["rekey"] == "flex"
    assert run_paste(opens=True, reply=lead_view())["rekey"] == "none"
    assert run_paste(opens=True, reply=lead_view(lead=False, rekey=True))["rekey"] == "none", "not a lead's pane"


def test_rekey_posts_through_the_operator_door_then_hides_and_never_types():
    # It shares post_operator with the toggle and the stepper: the decision secret, then the grant.
    # The fake bridge answers every fetch alike: `text` is the grant's answer.
    result = run_paste(opens=True, rekey=True, reply=lead_view(rekey=True, text="codex may bind a lead key"))
    assert result["uploads"][1] == {"url": "http://localhost:7792/decision-secret", "body": None}
    assert result["uploads"][2] == {"url": "http://localhost:7792/lead/rekey", "body": {"lead": "codex"}, "secret": "s3cret"}
    assert result["rekey"] == "none" and "codex may bind a lead key" in result["notices"]
    assert result["pasted"] == [] and result["typed"] == []


SKILL_BUTTONS = {"SYNC", "DEPS", "CHECKS"}


def test_no_skill_button_is_drawn_until_the_operator_allows_a_skill():
    drawn = set(run_paste(text=True)["drawn"])
    assert not drawn & SKILL_BUTTONS and {"IMAGE", "DRAW", "SKILLS"} <= drawn


def test_only_the_runnable_skills_get_a_button():
    assert set(run_paste(text=True, runnable=["deps-update"])["drawn"]) & SKILL_BUTTONS == {"DEPS"}
    assert set(run_paste(text=True, runnable=["sync-main", "ci-sweep", "something-else"])["drawn"]) & SKILL_BUTTONS == {
        "SYNC",
        "CHECKS",
    }


def test_no_skills_plugin_means_no_skill_buttons_and_the_pane_still_works():
    result = run_paste(no_skills_plugin=True)
    assert not set(result["drawn"]) & SKILL_BUTTONS and result["pasted"] == ["/tmp/image.png "]


CTRL_HOME, CTRL_END = "\x1b[1;5H", "\x1b[1;5F"


def test_top_types_the_agents_own_scroll_keys_and_flips_to_end():
    one = run_paste(top=1)
    assert one["typed"] == [CTRL_HOME] and "END" in one["drawn"] and "TOP" not in one["drawn"]
    two = run_paste(top=2)
    assert two["typed"] == [CTRL_HOME, CTRL_END] and "TOP" in two["drawn"]
    assert one["uploads"] == one["pasted"] == []


def test_top_on_a_read_only_pane_says_so_and_stays_top():
    result = run_paste(top=1, readonly=True)
    assert result["typed"] == [] and "TOP" in result["drawn"]
    assert "Terminal is not writable" in result["notices"]


# What a mounted plugin declared, as GET /pane-buttons serves it (pane_buttons.py owns the contract).
SAMPLE = {"plugin": "sample", "label": "+ SAMPLE", "title": "Attach a sample", "route": "/plugin/sample/pick"}


def test_a_plugins_button_is_drawn_after_image_and_before_draw():
    row = run_paste(text=True, pane_buttons=[SAMPLE])["pane_row"]
    assert [button["text"] for button in row] == ["IMAGE", "+ SAMPLE", "DRAW", "SKILLS"]
    assert row[1]["title"] == row[1]["label"] == "Attach a sample"


@pytest.mark.parametrize("config", [{}, {"no_pane_buttons": True}, {"pane_buttons": [{"label": 7}, None, {"label": "x"}]}])
def test_no_declared_button_draws_none_and_the_pane_still_works(config):
    result = run_paste(**config)
    assert [button["text"] for button in result["pane_row"]] == ["IMAGE", "DRAW", "SKILLS"]
    assert result["pasted"] == ["/tmp/image.png "]


@pytest.mark.parametrize("url", ["http://localhost:7681/?arg=codex", "http://localhost:7681/?arg=attach:codex"])
def test_a_plugin_button_posts_this_panes_session_to_its_route_and_pastes_without_enter(url):
    reply = {"paste": "'/tmp/a file' ", "notice": "Sample added"}
    result = run_paste(press="+ SAMPLE", pane_buttons=[SAMPLE], url=url, reply=reply)
    assert result["uploads"] == [{"url": "http://localhost:7792/plugin/sample/pick", "body": {"session": "codex"}}]
    assert result["pasted"] == ["'/tmp/a file' "] and result["typed"] == []
    assert "Sample added" in result["notices"]


@pytest.mark.parametrize(
    "config,message",
    [
        ({"reply": {"cancelled": True}}, None),
        ({"reply": {"cancelled": True, "paste": "x "}}, None),
        ({"reply": {"notice": "Nothing to attach"}}, "Nothing to attach"),
        ({"reply": {"paste": "echo hi\r"}}, "+ SAMPLE answered with a control character"),
        ({"reply": {"paste": "a\nb"}}, "+ SAMPLE answered with a control character"),
        ({"reply": {"paste": "\x1b[A"}}, "+ SAMPLE answered with a control character"),
        ({"reply": {"paste": "x "}, "readonly": True}, "Terminal is not writable"),
        ({"reply": {"paste": "x "}, "changed": True}, "Terminal changed; press + SAMPLE again"),
        ({"fail": True}, "Disk full"),
    ],
)
def test_a_plugin_button_never_types_on_a_cancel_a_refusal_or_an_answer_that_could_press_enter(config, message):
    result = run_paste(press="+ SAMPLE", pane_buttons=[SAMPLE], **config)
    assert result["pasted"] == [] and result["typed"] == []
    if message:
        assert message in result["notices"]


def test_picker_remembers_only_available_buttons_and_never_runs_them():
    config = dict(text=True, pane_buttons=[SAMPLE], runnable=["deps-update"])
    result = run_paste(**config, hide=["Image", "+ SAMPLE", "Deps"])
    assert set(result["choices"]) == {"Top / End", "Image", "Draw", "Skills", "+ SAMPLE", "Deps"}
    assert set(result["hidden"]) == {"IMAGE", "+ SAMPLE", "DEPS"}
    assert not result["uploads"] and not result["typed"] and not result["pasted"]
    assert run_paste(**config, saved=result["saved"])["hidden"] == result["hidden"]
    restored = run_paste(**config, saved=result["saved"], bulk="Show all")
    assert restored["saved"] == {} and restored["hidden"] == []


def test_hidden_lead_controls_do_not_override_availability_or_lose_their_preferences():
    config = dict(opens=True, reply=lead_view(ceiling=3, rekey=True))
    lead = run_paste(**config, bulk="Hide all")
    assert not any(lead["choices"].values())
    assert {"Merge setting", "Worker ceiling", "REKEY", "TOP"} <= set(lead["hidden"])
    other = run_paste(text=True, saved=lead["saved"], bulk="Show all")
    assert set(other["choices"]) == {"Top / End", "Image", "Draw", "Skills"}
    assert set(run_paste(**config, saved=other["saved"])["hidden"]) == {"Merge setting", "Worker ceiling", "REKEY"}


def test_hidden_sync_disarms_and_other_panes_follow_storage_events():
    result = run_paste(sync=1, runnable=["sync-main"], hide=["Sync"])
    assert result["hidden"] == ["SYNC"] and not result["uploads"]
    key = next(iter(result["saved"]))
    other = run_paste(text=True, runnable=["sync-main"], storage={"key": key, "newValue": "1"})
    assert other["hidden"] == ["SYNC"] and other["choices"]["Sync"] is False


def test_visibility_works_without_storage_and_hiding_image_keeps_paste():
    result = run_paste(block_storage=True, hide=["Image"])
    assert result["hidden"] == ["IMAGE"] and not result["saved"]
    saved = run_paste(text=True, hide=["Image"])["saved"]
    assert run_paste(saved=saved)["pasted"] == ["/tmp/image.png "]


def test_terminal_fx_requires_a_trusted_parent_and_reports_only_positions_and_results():
    script = configured_script(7792, (RACK_PAGE,)).split("<script>", 1)[1].split("</script>", 1)[0]
    probe = r"""
    const assert = require('node:assert/strict');
    let draw, parsed, osc;
    const events = {}, posts = [];
    const subscription = (off) => ({dispose:off});
    global.requestAnimationFrame = fn => { draw = fn; return 1; };
    global.cancelAnimationFrame = () => { draw = null; };
    window.innerHeight = 100;
    window.parent = {postMessage:(data,origin)=>posts.push({data,origin})};
    Object.assign(window.term,{
        element:{
            addEventListener:(type,fn)=>events[type]=fn,
            removeEventListener:type=>delete events[type],
            querySelector:()=>({getBoundingClientRect:()=>({top:5,height:80})})
        },
        rows:4, buffer:{active:{cursorY:2,baseY:0,viewportY:0}},
        onWriteParsed(fn){parsed = fn;return subscription(()=>parsed=null);},
        parser:{registerOscHandler(id,fn){
            assert.equal(id,133);
            osc = fn;return subscription(()=>osc=null);
        }}
    });
    const send = (source,origin,fx) => {
        for (const fn of listeners.message) fn({source,origin,data:{type:'tldrack-terminal-config',fx}});
    };
    const origin = 'http://localhost:7682';
    const fx = {focus:true,heat:true,result:true};
    send({},origin,fx);
    send(window.parent,'https://other.example',fx);
    send(window.parent,origin,{heat:1,focus:'yes'});
    assert.equal(parsed,undefined);
    assert.deepEqual(events,{});
    send(window.parent,origin,fx);
    osc('D;1;other');
    assert.equal(draw,undefined);
    events.pointermove({clientY:25});
    parsed();
    assert.equal(osc('D;1'),false);
    draw();
    assert.deepEqual(posts,[{origin,data:{type:'tldrack-terminal-fx',heat:.55,focus:.25,result:'error',row:.55}}]);
    parsed();
    send(window.parent,origin,null);
    assert.equal(draw,null);
    assert.equal(parsed,null);
    assert.equal(osc,null);
    assert.deepEqual(events,{});
    assert.deepEqual(typed,[]);
    """
    subprocess.run(["node", "-e", HARNESS + script + probe, "{}"], check=True, timeout=10)
