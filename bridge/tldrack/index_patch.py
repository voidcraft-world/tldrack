"""Patched ttyd index page: inject the rack's pane script.

ttyd serves a single self-contained index.html (~730 KB, everything inlined) and
has no on-disk copy — the only way to get it is to fetch it from a running ttyd.
On first run per (ttyd version, script revision) this module launches a scratch
ttyd on a random loopback port, fetches `/`, injects INJECTED_SCRIPT before the
final </body>, and caches the result under ~/.cache/tldrack/. main.py
then serves it via `ttyd -I <path>`.

Every failure degrades gracefully to ttyd's stock page: the terminal still works,
you only lose the live font size, the Shift+Enter newline, the hidden
scrollbar (see the style sheet in INJECTED_SCRIPT), copy-on-select, image attachments, ◧ DRAW,
◇ SKILLS, the buttons mounted plugins declare (pane_buttons.py), ⟳ SYNC, ⇡ DEPS, ✓ CHECKS, ⤒ TOP
and, on a LEAD's pane, its merge toggle and MAX WORKERS stepper.

Copy-on-select: a tmux copy reaches this page only as an OSC 52 escape, which
ttyd's xterm.js drops. The script handles it. Why, and the read-refusal rule:
owned by ui/src/engine/terminal/terminal-clipboard.ts — see the note there.

Contract with the page that frames ttyd (keep the string literals in sync):
  'tldrack-terminal-config'    ↔ ui/src/events/messages.ts MESSAGE_TERMINAL_CONFIG
  'tldrack-terminal-font-step' ↔ ui/src/events/messages.ts MESSAGE_TERMINAL_FONT_STEP
  'tldrack-terminal-key'       ↔ ui/src/events/messages.ts MESSAGE_TERMINAL_KEY
The two messages this page reads are also taken under their legacy names (LEGACY_MESSAGE_PREFIX: owned by
ui/src/events/messages.ts — see the note there), so a host one release behind keeps its font control and key bar.
The config message carries `font_size` (device px), applied live to xterm, and
Cmd/Ctrl + = / − / 0 are consumed here as font-size steps so they never trigger
browser page zoom while the terminal has focus.

Soft keys ('tldrack-terminal-key') back the REMOTE rack's on-screen key bar:
an Android keyboard has no Esc, Tab, Ctrl or arrows, and Claude Code needs Esc
and Ctrl-C constantly. **The message carries a TOKEN and this file owns the byte
sequence — never the other way round.** A caller-supplied byte string would be a
writable tty for whoever can post to this page, which is precisely the drive-by
RCE `-O` exists to stop. SOFT_KEYS is closed, and deliberately contains no Enter
and nothing printable — Up-then-Enter is "re-run the last command", so a table
with both would be command execution.

Who can post: only the frame that holds this page, and only from an origin this
bridge answers (`trusted_parents`, filled in per bridge by `configured_script`:
the rack page's own origins and the operator's). The page's response refuses any other parent already
(`frame-ancestors`); this check also covers a hostile frame BESIDE the terminal on
a page that frames it legitimately. Who may frame a bridge page: owned by
tldrack/framing.py — see the note there.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

import click

CACHE_DIR = Path.home() / ".cache" / "tldrack"
FETCH_TIMEOUT_SECONDS = 5.0
POLL_INTERVAL_SECONDS = 0.1

# Plain ES5-ish, runs as the last <script> in <body>: the message listener is
# registered at parse time, so it is guaranteed live before the iframe's `load`
# event fires in the parent (which is when the parent pushes config).
INJECTED_SCRIPT = r"""
<script>
/* tldrack patch — see bridge/tldrack/index_patch.py */
(function () {
    'use strict';
    var pending_font_size = null;
    var image_bridge_port = 7682;
    var trusted_parents = [];

    /* ttyd loads its addons but exposes none of them on window, so they are
       found by SHAPE on xterm's (unmangled) addon manager. Null when the
       private API drifts — every caller degrades. */
    function find_addon(term, has_shape) {
        try {
            var addons = term._addonManager._addons;
            for (var i = 0; i < addons.length; i++) {
                var inst = addons[i] && addons[i].instance;
                if (inst && has_shape(inst)) return inst;
            }
        } catch (err) { /* private API drifted */ }
        return null;
    }

    /* ttyd 1.7.x refits via a ResizeObserver on the terminal container — a
       fontSize change doesn't resize the container, so we must call the fit
       addon ourselves; without it, fall back to a resize event. */
    function find_fit_addon(term) {
        return find_addon(term, function (inst) {
            return typeof inst.fit === 'function' && typeof inst.proposeDimensions === 'function';
        });
    }

    /* Live font resize: set xterm's fontSize, then refit so cols/rows match
       the new glyph size (xterm's onResize tells ttyd, ttyd tells tmux).
       window.term may not exist yet when config arrives — the poll below
       applies the pending value once it does. */
    function apply_font_size() {
        var term = window.term;
        if (!term || !term.options || pending_font_size === null) return;
        if (term.options.fontSize === pending_font_size) return;
        term.options.fontSize = pending_font_size;
        var fit = find_fit_addon(term);
        if (fit) fit.fit();
        else window.dispatchEvent(new Event('resize'));
    }

    /* Soft-key table for the remote rack's on-screen key bar. CLOSED, and the
       sequences live HERE rather than in the message: accepting caller-supplied
       bytes would hand a writable tty to whoever can post to this page.

       No Enter, and nothing printable — see the module docstring. Up/Down are
       included because scrolling an agent's history is worth the residual
       annoyance risk; Enter alongside them would not be. */
    /* NOTE: INJECTED_SCRIPT is a RAW python string, so these escapes reach the
       browser verbatim and are interpreted by JS — single backslashes, not
       doubled. (Doubling them would send the literal text "\x1b".) */
    var SOFT_KEYS = {
        escape: '\x1b',
        tab: '\t',
        ctrl_c: '\x03',
        up: '\x1b[A',
        down: '\x1b[B'
    };

    function send_soft_key(token) {
        var term = window.term;
        if (!term || typeof term.input !== 'function') return;
        /* hasOwnProperty, not a bare lookup: a token of 'constructor' would
           otherwise pull a FUNCTION off Object.prototype and be sent as text. */
        if (!Object.prototype.hasOwnProperty.call(SOFT_KEYS, token)) return;
        term.input(SOFT_KEYS[token]);
        if (typeof term.focus === 'function') term.focus();
    }

    /* Only the frame that holds this page, on an origin this bridge answers, may
       drive it (module docstring). A plain string match: a browser spells an
       origin one way only, and the list is in that spelling. */
    function from_trusted_parent(event) {
        if (window.parent === window || event.source !== window.parent) return false;
        return trusted_parents.indexOf(String(event.origin)) !== -1;
    }

    window.addEventListener('message', function (event) {
        if (!from_trusted_parent(event)) return;
        var data = event.data;
        var type = data ? String(data.type) : '';
        /* 'voidcraft-…': the legacy names, read for one release (step 6.8); nothing here posts them. */
        if (type === 'tldrack-terminal-key' || type === 'voidcraft-terminal-key') {
            send_soft_key(data.key);
            return;
        }
        if (type !== 'tldrack-terminal-config' && type !== 'voidcraft-terminal-config') return;
        var font_size = Number(data.font_size);
        if (font_size >= 8 && font_size <= 120) {
            pending_font_size = Math.round(font_size);
            apply_font_size();
        }
    });

    /* Hide xterm's scrollbar. ttyd 1.7.7 ships
       `.xterm .xterm-viewport{overflow-y:scroll}` and no `color-scheme`, so
       every pane drew an always-on scrollbar in the LIGHT system theme — the
       white strip down the right edge of the agent rack. It can never scroll
       anything: tmux runs on the alternate screen, where xterm keeps no
       scrollback (tmux's own copy-mode is the history). Hiding it also zeroes
       xterm's measured scrollBarWidth, so the fit addon stops reserving 15 px
       for it. `color-scheme: dark` keeps any other native control dark. */
    (function inject_style() {
        var style = document.createElement('style');
        style.textContent = ':root { color-scheme: dark; }\n' +
                            '.xterm .xterm-viewport { scrollbar-width: none; }\n' +
                            '.xterm .xterm-viewport::-webkit-scrollbar { display: none; }\n';
        document.head.appendChild(style);
    })();

    /* Cmd/Ctrl + = / − / 0 → font-size step/reset, consumed here so the browser
       never sees its page-zoom shortcut while the terminal has focus. The parent
       owns the size: it clamps, persists, and pushes the new value back down via
       the config message above. */
    document.addEventListener('keydown', function (e) {
        if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
        var step;
        if (e.key === '=' || e.key === '+') step = 1;
        else if (e.key === '-' || e.key === '_') step = -1;
        else if (e.key === '0') step = 0;
        else return;
        e.preventDefault();
        e.stopImmediatePropagation();
        window.parent.postMessage({ type: 'tldrack-terminal-font-step', step: step }, '*');
    }, true);

    /* ── Copy on select: tmux copy-mode → OSC 52 → the clipboard ─────────
       OSC 52 decode: a port of ui/src/engine/terminal/terminal-clipboard.ts — see the note there. */
    var OSC52_SELECTION_RE = /^[cpqs0-7]*$/;

    function decode_osc52_write(data) {
        var sep = data.indexOf(';');
        if (sep < 0) return null;
        var selection = data.slice(0, sep);
        var payload = data.slice(sep + 1);
        if (!OSC52_SELECTION_RE.test(selection)) return null;
        if (payload === '' || payload === '?') return null;  // '?' is a READ request: never answered
        var binary;
        try { binary = atob(payload); } catch (err) { return null; }
        var bytes = new Uint8Array(binary.length);
        for (var i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
        return new TextDecoder('utf-8').decode(bytes);
    }

    function exec_command_copy(text, term) {
        var area = document.createElement('textarea');
        area.value = text;
        area.setAttribute('readonly', '');
        area.style.cssText = 'position:fixed;top:0;left:0;opacity:0;pointer-events:none;';
        document.body.appendChild(area);
        area.select();
        var ok = false;
        try { ok = document.execCommand('copy'); } catch (err) { ok = false; }
        document.body.removeChild(area);
        if (typeof term.focus === 'function') term.focus();
        return ok;
    }

    function write_clipboard(text, term, done) {
        var fallback = function () { done(exec_command_copy(text, term)); };
        try {
            navigator.clipboard.writeText(text).then(function () { done(true); }, fallback);
        } catch (err) {
            fallback();  // no navigator.clipboard at all (insecure origin)
        }
    }

    /* ttyd's own ✂ — the mark its native copy-on-select already flashes. */
    function show_copy_result(term, ok) {
        var overlay = find_addon(term, function (inst) {
            return typeof inst.showOverlay === 'function';
        });
        if (overlay) overlay.showOverlay(ok ? '✂' : '✂ blocked', ok ? 200 : 1200);
    }

    function install_osc52_copy(term) {
        if (!term.parser || typeof term.parser.registerOscHandler !== 'function') return;
        term.parser.registerOscHandler(52, function (data) {
            var text = decode_osc52_write(data);
            if (text !== null) {
                write_clipboard(text, term, function (ok) { show_copy_result(term, ok); });
            }
            return true;
        });
    }

    /* Clipboard images: the storage and delivery contract is owned by images.py.
       Capture at WINDOW before xterm's text-only paste listener consumes it.
       Only a real paste or file-picker change may read bytes; parent messages
       never trigger uploads or supply terminal input. */
    var image_busy = false;
    var image_button = null;
    var image_notice = null;

    function image_result(message) {
        if (image_notice) image_notice.textContent = message;
    }

    function attachment_url(path) {
        var url = new URL(window.location.href);
        // The tailnet mapping is owned by agent-rack/rack-remote.ts.
        // imageBridgePort supports nonstandard status-listener mappings.
        var override = Number(url.searchParams.get('imageBridgePort'));
        var loopback = ['localhost', '127.0.0.1', '[::1]'].indexOf(url.hostname) !== -1;
        url.port = String(override > 0 && override <= 65535 && override % 1 === 0
            ? override : loopback ? image_bridge_port : 8443);
        url.pathname = path;
        url.search = '';
        url.hash = '';
        return url.href;
    }

    /* The pane's terminal when a draft can be typed into it; else null, with the reason shown. */
    function writable_term() {
        var term = window.term;
        if (!term || typeof term.paste !== 'function' || term.options.disableStdin) {
            image_result('Terminal is not writable');
            return null;
        }
        return term;
    }

    /* Puts `text` in the draft of the terminal the press started on, without Enter. A slow answer
       (an upload, a plugin, a file picker) may land after the pane changed: that types nothing. */
    function paste_into(term, text, again) {
        if (term !== window.term || term.options.disableStdin) {
            throw new Error('Terminal changed; ' + again);
        }
        term.paste(text);
    }

    function upload_image(file, term) {
        return new Promise(function (resolve, reject) {
            if (!file.size || file.size > 8 * 1024 * 1024) {
                reject(new Error('Image is empty or exceeds 8 MB'));
                return;
            }
            var reader = new FileReader();
            reader.onerror = function () { reject(new Error('Could not read image')); };
            reader.onload = function () {
                fetch(attachment_url('/images'), {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    // The session rides along so the picture is on its canvas before the prompt
                    // is sent (session_images.py § A DRAFT); a pane that names none sends none.
                    body: JSON.stringify({ data: String(reader.result).split(',')[1], session: arg_session() || undefined }),
                    signal: AbortSignal.timeout(30000)
                }).then(function (response) {
                    return response.json().then(function (result) {
                        if (!response.ok) throw new Error(result.error || 'Image upload failed');
                        if (typeof result.paste !== 'string') throw new Error('Bridge returned no image path');
                        paste_into(term, result.paste, 'paste the image again');
                        resolve();
                    });
                }).catch(reject);
            };
            reader.readAsDataURL(file);
        });
    }

    function attach_images(files) {
        var term = writable_term();
        if (!term) return;
        if (image_busy) { image_result('Wait for the current image upload'); return; }
        image_busy = true;
        image_button.disabled = true;
        var uploaded = 0;
        var chain = Promise.resolve();
        files.forEach(function (file) {
            chain = chain.then(function () {
                image_result('Uploading image ' + (uploaded + 1) + '/' + files.length + '…');
                return upload_image(file, term).then(function () { uploaded++; });
            });
        });
        chain.then(function () {
            image_result(uploaded + ' image path(s) added to prompt');
            term.focus();
        }, function (error) {
            image_result((uploaded ? uploaded + ' added; ' : '') + error.message);
        }).then(function () { image_busy = false; image_button.disabled = false; });
    }

    /* The tmux session this page shows, from ttyd's ?arg= (`attach:` is the
       attach-only grammar, owned by main.py ttyd_session_script). */
    function arg_session() {
        var arg = new URL(window.location.href).searchParams.get('arg') || '';
        if (arg.indexOf('attach:') === 0) arg = arg.slice(7);
        return /^[A-Za-z0-9_-]{1,64}$/.test(arg) ? arg : null;
    }

    /* ◧ DRAW: why it pastes, and what, is owned by plugins/agent-canvas/agent_canvas/draw.py. */
    function request_drawing(button) {
        var term = writable_term();
        if (!term) return;
        var session = arg_session();
        if (!session) { image_result('No session named in this pane'); return; }
        button.disabled = true;
        fetch(attachment_url('/plugin/agent-canvas/draw') + '?session=' + encodeURIComponent(session), {
            signal: AbortSignal.timeout(10000)
        }).then(function (response) {
            return response.json().then(function (result) {
                if (!response.ok) throw new Error(result.error || 'Canvas plugin not answering');
                if (typeof result.paste !== 'string') throw new Error('Bridge returned no canvas request');
                paste_into(term, result.paste, 'press DRAW again');
                image_result('Canvas request added to prompt');
                term.focus();
            });
        }).catch(function (error) { image_result(error.message); })
            .finally(function () { button.disabled = false; });
    }

    /* A button a mounted plugin declared. What a plugin may and may not do with one is owned by
       tldrack/pane_buttons.py — see the note there. One of its rules is enforced here, because the
       plugin's answer never passes through the bridge's own code: a paste holding a control
       character is refused, so a plugin button fills the draft and can never send it. */
    var PLUGIN_PRESS_MS = 125000;  // a press may open a dialog that waits on the operator
    function press_plugin_button(button, entry) {
        var term = window.term;
        button.disabled = true;
        image_result(entry.label + '…');
        fetch(attachment_url(entry.route), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session: arg_session() }),
            signal: AbortSignal.timeout(PLUGIN_PRESS_MS)
        }).then(function (response) {
            return response.json().then(function (result) {
                if (!response.ok) throw new Error(result.error || entry.label + ' failed');
                var notice = typeof result.notice === 'string' ? result.notice.slice(0, 120) : '';
                if (result.cancelled === true || typeof result.paste !== 'string') {
                    image_result(notice);
                    return;
                }
                if (/[\x00-\x1f\x7f-\x9f]/.test(result.paste)) {
                    throw new Error(entry.label + ' answered with a control character');
                }
                if (!term || typeof term.paste !== 'function' || term.options.disableStdin) {
                    throw new Error('Terminal is not writable');
                }
                paste_into(term, result.paste, 'press ' + entry.label + ' again');
                image_result(notice || 'Added to prompt');
                term.focus();
            });
        }).catch(function (error) { image_result(error.message); })
            .finally(function () { button.disabled = false; });
    }

    /* GET /pane-buttons: drawn in the pane's own row, ahead of `before`. No answer: no buttons. */
    function draw_plugin_buttons(row, before, css) {
        fetch(attachment_url('/pane-buttons'), { signal: AbortSignal.timeout(10000) })
            .then(function (response) { return response.ok ? response.json() : {}; })
            .then(function (state) {
                (Array.isArray(state.buttons) ? state.buttons : []).forEach(function (entry) {
                    if (!entry || typeof entry.label !== 'string' || typeof entry.route !== 'string') return;
                    var button = document.createElement('button');
                    button.textContent = entry.label;
                    var title = typeof entry.title === 'string' && entry.title ? entry.title : entry.label;
                    button.title = title;
                    button.setAttribute('aria-label', title);
                    button.style.cssText = css;
                    button.addEventListener('click', function () { press_plugin_button(button, entry); });
                    row.insertBefore(button, before);
                });
            }).catch(function () {});
    }

    /* ◇ SKILLS: flips THIS pane's agent canvas to the skills audit and back. Nothing is typed.
       Why the view lives on the bridge: plugins/agent-canvas/agent_canvas/desk.py `set_view`. */
    function toggle_skills(button) {
        var session = arg_session();
        if (!session) { image_result('No session named in this pane'); return; }
        button.disabled = true;
        fetch(attachment_url('/plugin/agent-canvas/view'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session: session, view: 'toggle' }),
            signal: AbortSignal.timeout(10000)
        }).then(function (response) {
            return response.json().then(function (result) {
                if (!response.ok) throw new Error(result.error || 'Canvas plugin not answering');
                image_result(result.view === 'skills' ? 'Skills on the canvas' : 'Canvas back');
            });
        }).catch(function (error) { image_result(error.message); })
            .finally(function () { button.disabled = false; });
    }

    /* Starts an allow-listed skill in its OWN rack session, never in this pane: nothing is typed.
       What may run, and the one-session rule: plugins/claude-skills/claude_skills/run.py. */
    function start_skill(button, skill) {
        button.disabled = true;
        image_result('Starting ' + skill + '…');
        fetch(attachment_url('/plugin/claude-skills/run'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ skill: skill }),
            signal: AbortSignal.timeout(20000)
        }).then(function (response) {
            return response.json().then(function (result) {
                if (!response.ok) throw new Error(result.error || 'Skills plugin not answering');
                image_result(skill + (result.created ? ' started: see its row in the rack'
                    : ' is already running: see its row in the rack'));
            });
        }).catch(function (error) { image_result(error.message); })
            .finally(function () { button.disabled = false; });
    }

    /* A button that starts a skill is drawn only when this rack may run that skill. The allow-list
       is the operator's and is empty by default (plugins/claude-skills/claude_skills/run.py; it is
       served as `runnable` on GET /state), and /run refuses anything else, so a button drawn
       without asking would be a control that can only fail. No plugin, or no answer: no buttons. */
    function draw_runnable(controls, row, before, buttons) {
        fetch(attachment_url('/plugin/claude-skills/state'), { signal: AbortSignal.timeout(10000) })
            .then(function (response) { return response.ok ? response.json() : {}; })
            .then(function (state) {
                var keys = {};
                (Array.isArray(state.runnable) ? state.runnable : []).forEach(function (entry) {
                    if (entry && typeof entry.key === 'string') keys[entry.key] = true;
                });
                var drawn = 0;
                buttons.forEach(function (pair) {
                    if (keys[pair[0]] === true) { row.appendChild(pair[1]); drawn++; }
                });
                if (drawn) controls.insertBefore(row, before);
            }).catch(function () {});
    }

    /* ⟳ SYNC: armed — the first press only asks, a second within SYNC_ARM_MS starts sync-main —
       because the skill merges on GitHub. It replaced ⇄ MERGE PRS (its first half): two buttons
       would start two agents on main. Deploy and push wait for a press inside the session. */
    var SYNC_ARM_MS = 4000;
    var SYNC_LABEL = '⟳ SYNC';
    var sync_armed = null;
    function press_sync(button) {
        if (sync_armed === null) {
            button.textContent = 'CONFIRM SYNC?';
            image_result('Press again: merges the open PRs, pulls main, cleans up merged branches + worktrees');
            sync_armed = setTimeout(function () {
                sync_armed = null;
                button.textContent = SYNC_LABEL;
                image_result('');
            }, SYNC_ARM_MS);
            return;
        }
        clearTimeout(sync_armed);
        sync_armed = null;
        button.textContent = SYNC_LABEL;
        start_skill(button, 'sync-main');
    }

    /* A LEAD's limits, top left, on a lead's pane only; every other pane shows nothing there. Nothing is
       typed: the bridge restates both in the lead's next prompt hook. Loaded once the terminal opens and
       on focus, so two pages on one session agree. Both POSTs go through post_operator.
       - The merge setting: AUTO-MERGE or MANUAL-MERGE, in two hues so the state reads without reading the
         word. Its words and why the bridge is what merges: bridge/tldrack/lead/runs.py § THE MERGE SETTING.
       - MAX WORKERS − N +: the lead's worker ceiling. The lead keeps its run's cap at or under it:
         bridge/tldrack/lead/runs.py § THE WORKER CEILING. */
    var MERGE_HUES = { auto: '#5fc48a', manual: '#e0a650' };
    var MERGE_DIM = '#4d6466';
    var merge_box = null;
    var merge_words = {};
    var merge_states = null;
    var merge_value = null;
    var lead_busy = false;
    var ceiling_box = null;
    var ceiling_value = null;
    var ceiling_max = null;
    var ceiling_parts = null;

    function paint_merge() {
        if (!merge_box || !merge_states) return;
        Object.keys(merge_words).forEach(function (key) {
            var on = key === merge_value;
            merge_words[key].style.color = on ? MERGE_HUES[key] : MERGE_DIM;
            merge_words[key].style.fontWeight = on ? 'bold' : 'normal';
        });
        var state = merge_states[merge_value];
        merge_box.setAttribute('aria-checked', merge_value === 'auto' ? 'true' : 'false');
        merge_box.title = state ? state.title : '';
        merge_box.style.borderLeftColor = MERGE_HUES[merge_value] || MERGE_DIM;
        merge_box.style.display = 'flex';
    }

    function draw_ceiling(view) {
        // An older bridge sends no ceiling: no stepper, the merge toggle alone.
        if (typeof view.ceiling !== 'number' || typeof view.ceiling_max !== 'number') {
            ceiling_box.style.display = 'none';
            return;
        }
        ceiling_value = view.ceiling;
        ceiling_max = view.ceiling_max;
        ceiling_parts.value.textContent = String(ceiling_value);
        ceiling_parts.down.disabled = ceiling_value <= 1;
        ceiling_parts.up.disabled = ceiling_value >= ceiling_max;
        [ceiling_parts.down, ceiling_parts.up].forEach(function (button) {
            button.style.color = button.disabled ? MERGE_DIM : '#c6dddd';
            button.style.cursor = button.disabled ? 'default' : 'pointer';
        });
        var run = typeof view.run_cap === 'number'
            ? ' · the lead runs ' + view.run_cap + ' · ' + (view.worker_live || 0) + ' live'
            : ' · no run yet: the run starts at the ceiling';
        ceiling_box.title = 'MAX WORKERS: at most ' + ceiling_value + ' workers at once' + run +
            '. The lead keeps its cap at or under this; lowering it kills no worker, it only holds new spawns.';
        ceiling_box.style.display = 'flex';
    }

    function draw_merge(view) {
        rekey_button.style.display = view && view.lead && view.rekey === true ? 'block' : 'none';
        if (!view || !view.lead || !view.states || !MERGE_HUES[view.merge]) {
            merge_box.style.display = 'none';  // not a lead (any more), or an older bridge
            ceiling_box.style.display = 'none';
            return;
        }
        merge_states = view.states;
        merge_value = view.merge;
        if (!merge_box.children.length) {
            ['auto', 'manual'].forEach(function (key, index) {
                if (index) {
                    var bar = document.createElement('span');
                    bar.textContent = '|';
                    bar.style.color = '#2b4446';
                    merge_box.appendChild(bar);
                }
                var word = document.createElement('span');
                word.textContent = merge_states[key].label;
                merge_box.appendChild(word);
                merge_words[key] = word;
            });
        }
        paint_merge();
        draw_ceiling(view);
    }

    function load_merge() {
        var session = arg_session();
        if (!session || !merge_box) return;
        fetch(attachment_url('/lead/state') + '?session=' + encodeURIComponent(session), {
            signal: AbortSignal.timeout(10000)
        }).then(function (response) {
            if (!response.ok) { draw_merge(null); return; }
            return response.json().then(draw_merge);
        }).catch(function () { /* bridge down: the controls wait for the next focus */ });
    }

    /* One operator POST about this pane's lead: `done` takes the bridge's answer, redraws from it and says
       what changed. Each carries the per-launch decision secret, as an inbox answer does, so a lead's own
       shell cannot change its own limits or grant its own key (bridge/tldrack/decision_secret.py). Fetched
       per press: a restarted bridge mints a new one. */
    function post_operator(path, body, unsaved, done) {
        var session = arg_session();
        if (!session || lead_busy) return;
        lead_busy = true;
        body.lead = session;
        fetch(attachment_url('/decision-secret'), { signal: AbortSignal.timeout(10000) })
            .then(function (response) {
                return response.json().then(function (result) {
                    if (!response.ok || typeof result.secret !== 'string') throw new Error(result.error || 'No decision secret: restart the bridge');
                    return fetch(attachment_url(path), {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json', 'X-VC-Decision-Secret': result.secret },
                        body: JSON.stringify(body),
                        signal: AbortSignal.timeout(10000)
                    });
                });
            }).then(function (response) {
                return response.json().then(function (result) {
                    if (!response.ok) throw new Error(result.error || unsaved);
                    image_result(done(result));
                });
            }).catch(function (error) { image_result(error.message); })
            .finally(function () { lead_busy = false; });
    }

    function flip_merge() {
        if (!merge_states) return;
        post_operator('/lead/merge-mode', { merge: merge_value === 'auto' ? 'manual' : 'auto' },
            'Merge setting not saved: restart the bridge',
            function (view) {
                draw_merge(view);
                return merge_states[merge_value].label + " from the lead's next wake";
            });
    }

    function step_ceiling(delta) {
        var next = ceiling_value + delta;
        if (ceiling_value === null || next < 1 || next > ceiling_max) return;
        post_operator('/lead/ceiling', { parallel: next }, 'Worker ceiling not saved: restart the bridge',
            function (view) {
                draw_merge(view);
                var said = view.lowered_from
                    ? ': the run cap went ' + view.lowered_from + ' → ' + view.ceiling + ', no worker is killed'
                    : " from the lead's next wake";
                return 'MAX WORKERS ' + view.ceiling + said;
            });
    }

    /* REKEY, under the merge setting: drawn only while this lead's pane is refused for want of a lead key the
       CLI cannot bind by itself (bridge/tldrack/lead/keys.py § WHEN IT CHANGES). The press is the operator's
       authority, so it goes through post_operator like the two controls above; the lead's next `tldrack lead`
       call binds. Nothing is typed. */
    var rekey_button = null;

    function press_rekey() {
        post_operator('/lead/rekey', {}, 'REKEY not granted: restart the bridge', function (result) {
            rekey_button.style.display = 'none';
            return result.text;
        });
    }

    function install_merge_toggle() {
        rekey_button = document.createElement('button');
        rekey_button.textContent = 'REKEY';
        rekey_button.title = "This lead cannot bind its key by itself: let its pane bind one";
        rekey_button.style.cssText = 'position:fixed;left:8px;top:32px;z-index:20;display:none;padding:4px 8px;background:#091419;color:#e0a650;border:1px solid #2b4446;border-left:3px solid #e0a650;font:12px monospace;letter-spacing:0.06em;cursor:pointer;';
        rekey_button.addEventListener('click', press_rekey);
        document.body.appendChild(rekey_button);
        // One strip, top left: the merge switch, then the worker stepper. Hidden until the bridge says this
        // pane is a lead's (each part draws itself; an empty strip shows nothing).
        var strip = document.createElement('div');
        strip.style.cssText = 'position:fixed;left:8px;top:4px;z-index:20;display:flex;align-items:stretch;gap:6px;';
        var part = 'display:none;align-items:center;gap:6px;padding:4px 8px;background:#091419;border:1px solid #2b4446;font:12px monospace;letter-spacing:0.06em;white-space:nowrap;';
        merge_box = document.createElement('button');
        merge_box.setAttribute('role', 'switch');
        merge_box.setAttribute('aria-label', 'Merge setting');
        merge_box.style.cssText = part + 'border-left-width:3px;cursor:pointer;';
        merge_box.addEventListener('click', flip_merge);
        strip.appendChild(merge_box);

        ceiling_box = document.createElement('div');
        ceiling_box.setAttribute('role', 'group');
        ceiling_box.setAttribute('aria-label', 'Worker ceiling');
        ceiling_box.style.cssText = part + 'color:#8fb3b5;';
        var label = document.createElement('span');
        label.textContent = 'MAX WORKERS';
        function stepper(text, delta, name) {
            var button = document.createElement('button');
            button.textContent = text;
            button.setAttribute('aria-label', name);
            button.style.cssText = 'background:none;border:none;padding:0 4px;font:inherit;';
            button.addEventListener('click', function () { step_ceiling(delta); });
            return button;
        }
        var value = document.createElement('span');
        value.style.cssText = 'color:#e6f2f2;font-weight:bold;min-width:1ch;text-align:center;';
        ceiling_parts = { down: stepper('−', -1, 'Fewer workers'), value: value, up: stepper('+', 1, 'More workers') };
        [label, ceiling_parts.down, value, ceiling_parts.up].forEach(function (node) { ceiling_box.appendChild(node); });
        strip.appendChild(ceiling_box);

        document.body.appendChild(strip);
        window.addEventListener('focus', load_merge);
    }
    install_merge_toggle();

    function install_image_paste() {
        /* Two rows: this pane's tools on top; below, the buttons that start a repo agent in its own
           session, when the rack may run any (draw_runnable). */
        var controls = document.createElement('div');
        controls.style.cssText = 'position:fixed;right:8px;top:4px;z-index:20;display:flex;flex-direction:column;align-items:flex-end;gap:4px;max-width:90%;font:12px monospace;color:#c6dddd;';
        var pane_row = document.createElement('div');
        var agent_row = document.createElement('div');
        pane_row.style.cssText = 'display:flex;gap:8px;align-items:center;background:#091419;';
        agent_row.style.cssText = pane_row.style.cssText;
        image_notice = document.createElement('span');
        image_notice.setAttribute('role', 'status');
        image_notice.setAttribute('aria-live', 'polite');
        image_button = document.createElement('button');
        image_button.textContent = '+ IMAGE';
        image_button.title = 'Attach image — or paste or drop an image here (up to 8 MB)';
        image_button.setAttribute('aria-label', 'Attach image');
        image_button.style.cssText = 'font:inherit;color:inherit;background:transparent;border:1px solid #527476;padding:4px 8px;cursor:pointer;white-space:nowrap;';
        var draw_button = document.createElement('button');
        draw_button.textContent = '◧ DRAW';
        draw_button.title = 'Ask this agent to draw what it just did on its canvas. Pastes the request into your prompt: add a focus, then Enter';
        draw_button.setAttribute('aria-label', 'Ask the agent to draw on its canvas');
        draw_button.style.cssText = image_button.style.cssText;
        draw_button.addEventListener('click', function () { request_drawing(draw_button); });
        var skills_button = document.createElement('button');
        skills_button.textContent = '◇ SKILLS';
        skills_button.title = "Show every skill an agent here can call on this pane's canvas: project, global, synced, plugin, built-in. Press again for the canvas";
        skills_button.setAttribute('aria-label', 'Show the skills on the canvas');
        skills_button.style.cssText = image_button.style.cssText;
        skills_button.addEventListener('click', function () { toggle_skills(skills_button); });
        var sync_button = document.createElement('button');
        sync_button.textContent = SYNC_LABEL;
        sync_button.title = 'Start an agent that merges every open PR that can merge (resolving conflicts), pulls main, then cleans up the merged branches and worktrees (the Branch Harbor CLEANUP). It asks once before it deploys dev, fixes small gate failures and pushes. Press twice';
        sync_button.setAttribute('aria-label', 'Merge the open pull requests, pull main and clean up merged branches');
        sync_button.style.cssText = image_button.style.cssText;
        sync_button.addEventListener('click', function () { press_sync(sync_button); });
        // ⇡ DEPS needs no arm: the skill changes nothing until the operator approves its plan.
        var deps_button = document.createElement('button');
        deps_button.textContent = '⇡ DEPS';
        deps_button.title = 'Start an agent that audits every npm and Python dependency in the repo, shows one update plan, and applies only what you approve. It never commits or deploys';
        deps_button.setAttribute('aria-label', 'Audit and update the third-party dependencies');
        deps_button.style.cssText = image_button.style.cssText;
        deps_button.addEventListener('click', function () { start_skill(deps_button, 'deps-update'); });
        // ✓ CHECKS needs no arm: it edits the working tree only, never commits, pushes or deploys.
        var checks_button = document.createElement('button');
        checks_button.textContent = '✓ CHECKS';
        checks_button.title = 'Start an agent that runs every deploy check (verify --env dev --all: lint, typecheck, unit tests, duplication, ratchets), then fixes what fails. Pairs with deploy --quick. It never commits or deploys';
        checks_button.setAttribute('aria-label', 'Run every deploy check, then fix what fails');
        checks_button.style.cssText = image_button.style.cssText;
        checks_button.addEventListener('click', function () { start_skill(checks_button, 'ci-sweep'); });
        var picker = document.createElement('input');
        picker.type = 'file';
        picker.accept = 'image/png,image/jpeg,image/gif,image/webp';
        picker.multiple = true;
        picker.hidden = true;
        image_button.addEventListener('click', function () { picker.click(); });
        picker.addEventListener('change', function () {
            var files = Array.prototype.slice.call(picker.files || []);
            if (files.length) attach_images(files);
            picker.value = '';
        });
        pane_row.appendChild(image_notice);
        pane_row.appendChild(image_button);
        pane_row.appendChild(draw_button);
        pane_row.appendChild(skills_button);
        controls.appendChild(pane_row);
        controls.appendChild(picker);
        document.body.appendChild(controls);
        draw_plugin_buttons(pane_row, draw_button, image_button.style.cssText);
        draw_runnable(controls, agent_row, picker,
            [['sync-main', sync_button], ['deps-update', deps_button], ['ci-sweep', checks_button]]);
        window.addEventListener('paste', function (event) {
            if (!event.isTrusted || !event.clipboardData) return;
            var files = [];
            var items = event.clipboardData.items || [];
            for (var i = 0; i < items.length; i++) {
                if (items[i].kind !== 'file' || items[i].type.indexOf('image/') !== 0) continue;
                var file = items[i].getAsFile();
                if (file) files.push(file);
            }
            if (!files.length) return;
            event.preventDefault();
            event.stopImmediatePropagation();
            attach_images(files);
        }, true);
        /* A dropped file. The browser's own answer to a file dropped on this page is to OPEN it in
           place of the terminal, so every file drop is claimed here, picture or not; dragged text
           is left alone. Only a real drop reads bytes, as with a paste. */
        function drags_files(event) {
            var types = event.dataTransfer && event.dataTransfer.types;
            return !!types && Array.prototype.indexOf.call(types, 'Files') !== -1;
        }
        window.addEventListener('dragover', function (event) {
            if (!drags_files(event)) return;
            event.preventDefault();
            event.dataTransfer.dropEffect = 'copy';
        }, true);
        window.addEventListener('drop', function (event) {
            if (!drags_files(event)) return;
            event.preventDefault();
            event.stopImmediatePropagation();
            if (!event.isTrusted) return;
            var files = Array.prototype.filter.call(event.dataTransfer.files || [], function (file) {
                return file.type.indexOf('image/') === 0;
            });
            if (files.length) attach_images(files);
            else image_result('Drop a PNG, JPEG, GIF or WebP image');
        }, true);
    }
    install_image_paste();

    /* ⤒ TOP, top middle: jump to the first prompt of the conversation, then ⤓ END to come back.
       The agent draws on the alternate screen, so there is no tmux or xterm history to scroll
       (inject_style's note): the jump is the agent's OWN scroll key, typed as the keyboard would
       type it. Ctrl+Home and Ctrl+End are Claude Code's scroll:top and scroll:bottom; an agent
       that binds neither ignores the key. Not a SOFT_KEYS token: the press is a click in this
       page, never a message from the page that frames it.

       The label follows the last press, not the scroll position, which this page cannot read.
       After a wheel scroll back down, ⤓ END is one press that does nothing, then ⤒ TOP again. */
    var SCROLL_JUMPS = {
        top: { key: '\x1b[1;5H', label: '⤒ TOP', next: 'end',
               title: 'Jump to the top of the conversation: the first prompt (Ctrl+Home)',
               aria: 'Jump to the top of the conversation' },
        end: { key: '\x1b[1;5F', label: '⤓ END', next: 'top',
               title: 'Back to the latest message (Ctrl+End)',
               aria: 'Jump back to the latest message' }
    };

    function install_scroll_jump() {
        var button = document.createElement('button');
        var pending = 'top';
        function paint() {
            var jump = SCROLL_JUMPS[pending];
            button.textContent = jump.label;
            button.title = jump.title;
            button.setAttribute('aria-label', jump.aria);
        }
        button.style.cssText = 'position:fixed;left:50%;top:4px;transform:translateX(-50%);z-index:21;font:12px monospace;color:#c6dddd;background:#091419;border:1px solid #527476;padding:4px 8px;cursor:pointer;white-space:nowrap;';
        button.addEventListener('click', function () {
            var term = window.term;
            if (!term || typeof term.input !== 'function' || term.options.disableStdin) {
                image_result('Terminal is not writable');
                return;
            }
            term.input(SCROLL_JUMPS[pending].key);
            pending = SCROLL_JUMPS[pending].next;
            paint();
            if (typeof term.focus === 'function') term.focus();
        });
        paint();
        document.body.appendChild(button);
    }
    install_scroll_jump();

    /* Shift+Enter → newline for Claude Code: send backslash+CR (its universal
       line continuation). window.term is set when ttyd's client opens the
       terminal (after this script parses) — poll until it exists. */
    var poll = setInterval(function () {
        var term = window.term;
        if (!term || typeof term.attachCustomKeyEventHandler !== 'function') return;
        clearInterval(poll);
        apply_font_size();  // config usually lands before the WebSocket opens
        load_merge();
        install_osc52_copy(term);
        term.attachCustomKeyEventHandler(function (ev) {
            if (ev.key === 'Enter' && ev.shiftKey && !ev.ctrlKey && !ev.altKey && !ev.metaKey) {
                if (ev.type === 'keydown') {
                    if (typeof term.input === 'function') term.input('\\\r');
                    else if (typeof term.paste === 'function') term.paste('\n');
                }
                return false;
            }
            return true;
        });
    }, 250);
})();
</script>
"""


def ttyd_version() -> str:
    """Parse `ttyd --version` (stdout looks like 'ttyd version 1.7.7-unknown')."""
    result = subprocess.run(["ttyd", "--version"], capture_output=True, text=True, check=False)
    match = re.search(r"(\d+\.\d+\.\d+\S*)", result.stdout + result.stderr)
    return match.group(1) if match else "unknown"


def patch_index_html(html: str, status_port: int = 7682, trusted_parents: tuple[str, ...] = ()) -> str | None:
    """Inject INJECTED_SCRIPT before the LAST </body>. None if the marker is missing."""
    head, sep, tail = html.rpartition("</body>")
    if not sep:
        return None
    return head + configured_script(status_port, trusted_parents) + sep + tail


def configured_script(status_port: int, trusted_parents: tuple[str, ...] = ()) -> str:
    """INJECTED_SCRIPT for one bridge: its status port, and the origins whose frame may drive the
    page (`framing.framer_origins` of the served set: page_origins.py owns who is in it)."""
    if not isinstance(status_port, int) or not 1 <= status_port <= 65535:
        raise ValueError("invalid image bridge port")
    if any(
        not isinstance(origin, str) or not re.fullmatch(r"https?://[a-z0-9.\-]+(:[0-9]+)?", origin) for origin in trusted_parents
    ):
        raise ValueError("a trusted parent must be a plain http(s) origin")
    script = INJECTED_SCRIPT
    for marker, value in (
        ("var image_bridge_port = 7682;", f"var image_bridge_port = {status_port};"),
        ("var trusted_parents = [];", f"var trusted_parents = {json.dumps(sorted(trusted_parents))};"),
    ):
        if script.count(marker) != 1:
            raise ValueError(f"INJECTED_SCRIPT lost its marker: {marker}")
        script = script.replace(marker, value)
    return script


def fetch_stock_index() -> str | None:
    """Launch a scratch ttyd on an OS-chosen free loopback port and fetch `/`."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        scratch_port = sock.getsockname()[1]
    # `sh -c true` never actually runs — ttyd spawns the command per WebSocket
    # connection and we only issue a plain HTTP GET.
    proc = subprocess.Popen(
        ["ttyd", "-p", str(scratch_port), "-i", "127.0.0.1", "sh", "-c", "true"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + FETCH_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return None  # scratch ttyd died (port race lost, etc.)
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{scratch_port}/", timeout=1) as response:
                    return response.read().decode("utf-8")
            except (OSError, ValueError):
                time.sleep(POLL_INTERVAL_SECONDS)
        return None
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def get_patched_index_path(status_port: int = 7682, trusted_parents: tuple[str, ...] = ()) -> Path | None:
    """Best-effort path to the patched index, or None (caller then omits -I).

    Cache key includes the ttyd version and the configured script, so a script
    edit, a port change or a new allowed origin invalidates old caches automatically.
    """
    try:
        script_tag = hashlib.sha256(configured_script(status_port, trusted_parents).encode()).hexdigest()[:8]
        version = re.sub(r"[^A-Za-z0-9._-]", "_", ttyd_version())
        cache_path = CACHE_DIR / f"index-{version}-{script_tag}.html"
        if cache_path.is_file():
            return cache_path
        click.echo("tldrack: building patched ttyd index (first run for this ttyd/script version)…")
        stock = fetch_stock_index()
        if stock is None:
            click.echo(
                "tldrack: could not fetch ttyd's index page — serving the stock page (no key forwarding).",
                err=True,
            )
            return None
        patched = patch_index_html(stock, status_port, trusted_parents)
        if patched is None:
            click.echo("tldrack: unexpected ttyd index page (no </body>) — serving the stock page.", err=True)
            return None
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=CACHE_DIR, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(patched)
        os.replace(tmp_name, cache_path)  # atomic — concurrent bridges never see a torn file
        return cache_path
    except Exception as err:  # noqa: BLE001 — never block the terminal over the nicety
        click.echo(f"tldrack: index patching failed ({err}) — serving the stock page.", err=True)
        return None
