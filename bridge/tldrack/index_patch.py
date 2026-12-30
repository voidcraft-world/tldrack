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
◇ SKILLS, PLAYBOOKS, the buttons mounted plugins declare (pane_buttons.py), ✓ CHECKS, ⤒ TOP,
the mark on a FOR YOU task's text and, on a LEAD's pane, its merge toggle and MAX WORKERS stepper.

Copy-on-select: a tmux copy reaches this page only as an OSC 52 escape, which
ttyd's xterm.js drops. The script handles it. Why, and the read-refusal rule:
owned by ui/src/engine/terminal/terminal-clipboard.ts — see the note there.

Contract with the page that frames ttyd (keep the string literals in sync):
  'tldrack-terminal-config'    ↔ ui/src/events/messages.ts MESSAGE_TERMINAL_CONFIG
  'tldrack-terminal-fx'        ↔ ui/src/events/messages.ts MESSAGE_TERMINAL_FX
  'tldrack-terminal-font-step' ↔ ui/src/events/messages.ts MESSAGE_TERMINAL_FONT_STEP
  'tldrack-terminal-key'       ↔ ui/src/events/messages.ts MESSAGE_TERMINAL_KEY
  'tldrack-terminal-find'      ↔ ui/src/events/messages.ts MESSAGE_TERMINAL_FIND
  'tldrack-terminal-attached'  ↔ ui/src/events/messages.ts MESSAGE_TERMINAL_ATTACHED
  'tldrack-terminal-switch'    ↔ ui/src/events/messages.ts MESSAGE_TERMINAL_SWITCH
The config and key messages are also taken under their legacy names (LEGACY_MESSAGE_PREFIX: owned by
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

A find ('tldrack-terminal-find') carries a FOR YOU task's text and its session. The same rule
holds: the text is compared with the screen and never typed, and the keys a find types to page
back are two fixed scroll keys of this file's own (FIND_KEYS, where the find's note is).

A SESSION SWITCH KEEPS THIS PAGE. Loading it again was most of what a switch took: 800 KB parsed, a
token, a renderer. So the page says 'tldrack-terminal-attached' each time its socket opens, and a rack
that heard it posts 'tldrack-terminal-switch' with the next session's `?arg=`. The page then ends its
socket, and ttyd's own client opens the next one for that session: one page and one socket, as before.
How: the note at `install_switch`. The rack also writes the session in the FRAGMENT of the frame's address
(`#arg=…`, ui/src/engine/terminal/multi-terminal-layout.ts `terminal_src`), so that a page that is loaded
again asks for the right one. The message is what switches, because it is there about 12 ms sooner. A page
that never says it is attached (a stock ttyd, an older bridge) is loaded again on each switch.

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
_CONTROLS_CSS = Path(__file__).with_name("pane_controls.css").read_text(encoding="utf-8")
INJECTED_SCRIPT = (
    "<style>"
    + _CONTROLS_CSS
    + "</style>"
    + r"""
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

    /* The typefaces the build ships: xterm measures and draws a family only once this document has it.
       Why the files have fixed names, and what a missing glyph does: owned by
       ui/src/engine/terminal/terminal-fonts.ts — see the note there. A closed list, so the URL
       picks one of these files and never names one. No build or an older one is a 404: Menlo stays. */
    var WEB_FONTS = ['JetBrains Mono', 'IBM Plex Mono', 'Atkinson Hyperlegible Mono'];
    var web_font_ready = false;

    function picked_web_font(search) {
        var stack = new URLSearchParams(search).get('fontFamily') || '';
        var first = stack.split(',')[0].trim().replace(/^["']|["']$/g, '');
        return WEB_FONTS.indexOf(first) === -1 ? null : first;
    }

    function load_web_font() {
        var family = picked_web_font(window.location.search);
        if (!family || typeof FontFace !== 'function') return;
        var file = '/fonts/' + family.toLowerCase().replace(/ /g, '-') + '-';
        Promise.all(['400', '700'].map(function (weight) {
            var face = new FontFace(family, 'url(' + attachment_url(file + weight + '.woff2') + ')', { weight: weight });
            return face.load();
        })).then(function (faces) {
            faces.forEach(function (face) { document.fonts.add(face); });
            web_font_ready = true;
            apply_web_font();
        }).catch(function () { /* the stack's next family is already on screen */ });
    }

    /* xterm measured the fallback, and setting an option to its own value is a no-op: step off it and back. */
    function apply_web_font() {
        var term = window.term;
        if (!web_font_ready || !term || !term.options) return;
        var stack = term.options.fontFamily;
        term.options.fontFamily = 'monospace';
        term.options.fontFamily = stack;
        if (typeof term.clearTextureAtlas === 'function') term.clearTextureAtlas();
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

    /* Terminal FX is opt-in. Only a normalised vertical position or a binary
       command result leaves this frame. Never forward terminal text, OSC data
       or input. Coalesce fast writes and pointer moves to one post per paint. */
    var fx_parent = null;
    var fx_stop = null;
    function update_fx() {
        if (fx_stop) fx_stop();
        fx_stop = null;
        var term = window.term;
        if (!fx_parent || !term || !term.element) return;
        var target = fx_parent.origin;
        var pending = {};
        var frame = 0;
        var subscriptions = [];
        function queue(key, value) {
            pending[key] = value;
            if (frame) return;
            frame = requestAnimationFrame(function () {
                frame = 0;
                pending.type = 'tldrack-terminal-fx';
                window.parent.postMessage(pending, target);
                pending = {};
            });
        }
        function pointer(event) {
            if (event.pointerType !== 'touch') queue('focus', event.clientY / window.innerHeight);
        }
        function leave() { queue('focus', null); }
        function cursor() {
            var screen = term.element.querySelector('.xterm-screen');
            var buffer = term.buffer && term.buffer.active;
            if (!screen || !buffer || !term.rows || buffer.baseY !== buffer.viewportY) return null;
            var box = screen.getBoundingClientRect();
            return (box.top + box.height * (buffer.cursorY + 0.5) / term.rows) / window.innerHeight;
        }
        if (fx_parent.focus) {
            term.element.addEventListener('pointermove', pointer);
            term.element.addEventListener('pointerleave', leave);
        }
        if (fx_parent.heat && typeof term.onWriteParsed === 'function') {
            subscriptions.push(term.onWriteParsed(function () { queue('heat', cursor()); }));
        }
        if (fx_parent.result && term.parser && typeof term.parser.registerOscHandler === 'function') {
            /* Shell integration reports OSC 133 D with an exit code. Leave the
               marker available to other xterm addons and ignore unmarked text. */
            subscriptions.push(term.parser.registerOscHandler(133, function (data) {
                if (/^D;[0-9]{1,3}$/.test(data)) {
                    queue('result', Number(data.slice(2)) === 0 ? 'ok' : 'error');
                    queue('row', cursor());
                }
                return false;
            }));
        }
        fx_stop = function () {
            if (frame) cancelAnimationFrame(frame);
            term.element.removeEventListener('pointermove', pointer);
            term.element.removeEventListener('pointerleave', leave);
            subscriptions.forEach(function (s) { s.dispose(); });
        };
    }

    window.addEventListener('message', function (event) {
        if (!from_trusted_parent(event)) return;
        var data = event.data;
        var type = data ? String(data.type) : '';
        /* The session rides along so a find posted across a session switch never runs in the
           pane the frame was leaving. */
        if (type === 'tldrack-terminal-find') {
            if (typeof data.text === 'string' && data.session === arg_session()) start_find(data.text);
            return;
        }
        if (type === 'tldrack-terminal-switch') {
            if (typeof data.arg === 'string' && data.arg) switch_session(data.arg, data.typed === true);
            return;
        }
        /* 'voidcraft-…': the legacy names, read for one release (step 6.8); nothing here posts them. */
        if (type === 'tldrack-terminal-key' || type === 'voidcraft-terminal-key') {
            send_soft_key(data.key);
            return;
        }
        if (type !== 'tldrack-terminal-config' && type !== 'voidcraft-terminal-config') return;
        if (data.fx !== undefined) {
            var fx = data.fx;
            fx_parent = fx && (fx.focus === true || fx.heat === true || fx.result === true)
                ? { origin: event.origin, focus: fx.focus === true, heat: fx.heat === true, result: fx.result === true }
                : null;
            update_fx();
        }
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

    /* What each part of this page does to forget the session it showed. */
    var switch_hooks = [];
    function on_switch(hook) { switch_hooks.push(hook); }

    /* Counts the sessions this page has shown. A switch keeps the page AND its terminal, so the visit
       a press was made in is what tells a late answer from one that is still wanted. */
    var visit = 0;

    /* Puts `text` in the draft of the session the press was made in, without Enter. A slow answer
       (an upload, a plugin, a file picker) may land after the pane changed: that types nothing. */
    function paste_into(term, asked_in, text, again) {
        if (term !== window.term || asked_in !== visit || term.options.disableStdin) {
            throw new Error('Terminal changed; ' + again);
        }
        term.paste(text);
    }

    function upload_image(file, term, asked_in) {
        return new Promise(function (resolve, reject) {
            if (!file.size || file.size > 8 * 1024 * 1024) {
                reject(new Error('Image is empty or exceeds 8 MB'));
                return;
            }
            var reader = new FileReader();
            reader.onerror = function () { reject(new Error('Could not read image')); };
            reader.onload = function () {
                if (asked_in !== visit) { reject(new Error('Terminal changed; paste the image again')); return; }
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
                        paste_into(term, asked_in, result.paste, 'paste the image again');
                        resolve();
                    });
                }).catch(reject);
            };
            reader.readAsDataURL(file);
        });
    }

    /* `asked_in`: the visit the operator chose the files in. */
    function attach_images(files, asked_in) {
        var term = writable_term();
        if (!term) return;
        if (asked_in !== visit) { image_result('Terminal changed; attach the image again'); return; }
        if (image_busy) { image_result('Wait for the current image upload'); return; }
        image_busy = true;
        image_button.disabled = true;
        var uploaded = 0;
        var chain = Promise.resolve();
        files.forEach(function (file) {
            chain = chain.then(function () {
                image_result('Uploading image ' + (uploaded + 1) + '/' + files.length + '…');
                return upload_image(file, term, asked_in).then(function () { uploaded++; });
            });
        });
        chain.then(function () {
            image_result(uploaded + ' image path(s) added to prompt');
            term.focus();
        }, function (error) {
            image_result((uploaded ? uploaded + ' added; ' : '') + error.message);
        }).then(function () { image_busy = false; image_button.disabled = false; });
    }

    /* What this page asks ttyd for: what its address named when it was loaded, where the fragment is the
       later word (module docstring), and from then on only what the rack's message says. The address is
       not read again for it: the rack changes it beside the message, and a page that took the new address
       for the session it shows would call the switch done and stay, keys and all, on the old one. */
    var shown_arg = address_arg();
    function address_arg() {
        var url = new URL(window.location.href);
        return new URLSearchParams(url.hash.slice(1)).get('arg') || url.searchParams.get('arg') || '';
    }
    function pane_arg() { return shown_arg; }

    /* The tmux session this page shows (`attach:` is the attach-only grammar, owned by
       main.py ttyd_session_script). */
    function arg_session() {
        var arg = pane_arg();
        if (arg.indexOf('attach:') === 0) arg = arg.slice(7);
        return /^[A-Za-z0-9_-]{1,64}$/.test(arg) ? arg : null;
    }

    /* ◧ DRAW: why it pastes, and what, is owned by plugins/agent-canvas/agent_canvas/draw.py. */
    function request_drawing(button) {
        var term = writable_term();
        if (!term) return;
        var session = arg_session();
        if (!session) { image_result('No session named in this pane'); return; }
        var asked_in = visit;
        button.disabled = true;
        fetch(attachment_url('/plugin/agent-canvas/draw') + '?session=' + encodeURIComponent(session), {
            signal: AbortSignal.timeout(10000)
        }).then(function (response) {
            return response.json().then(function (result) {
                if (!response.ok) throw new Error(result.error || 'Canvas plugin not answering');
                if (typeof result.paste !== 'string') throw new Error('Bridge returned no canvas request');
                paste_into(term, asked_in, result.paste, 'press DRAW again');
                image_result('Canvas request added to prompt');
                term.focus();
            });
        }).catch(function (error) { image_result(error.message); })
            .finally(function () { button.disabled = false; });
    }

    // ttyd has no icon library. Only the built-in controls get a fixed SVG path.
    var icons = {
        top: 'M5 4h14M6 13l6-6 6 6M12 7v14',
        end: 'M5 20h14M6 11l6 6 6-6M12 17V3',
        image: 'M3 4h18v16H3zM3 17l6-6 5 5 3-3 4 4M16 8h1v1h-1z',
        draw: 'M4 20l1-5L17 3l4 4L9 19zM14 6l4 4M13 20h8',
        skills: 'M12 2l10 10-10 10L2 12zM7 12l5 5 5-5',
        playbooks: 'M3 3h7v6H3zM14 15h7v6h-7zM6.5 9v9H14',
        checks: 'M4 12l5 5L20 6',
        gear: 'M9.6 2h4.8l.5 2.6 2.1 1.2 2.5-.8 2.4 4.1-2 1.9v2l2 1.9-2.4 4.1-2.5-.8-2.1 1.2-.5 2.6H9.6l-.5-2.6L7 18.2l-2.5.8-2.4-4.1 2-1.9v-2l-2-1.9L4.5 5l2.5.8 2.1-1.2zM12 8a4 4 0 1 0 0 8 4 4 0 1 0 0-8'
    };
    function set_icon(button, name) {
        var ink = name === 'gear' ? 'fill-rule="evenodd"' :
            'fill="none" stroke="black" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"';
        var svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path ' + ink + ' d="' + icons[name] + '"/></svg>';
        button.setAttribute('data-icon', name);
        button.style.setProperty('--icon', 'url("data:image/svg+xml,' + encodeURIComponent(svg) + '")');
    }

    function append_node(parent, tag, class_name, text) {
        var node = document.createElement(tag);
        node.className = class_name;
        if (text) node.textContent = text;
        parent.appendChild(node);
        return node;
    }

    var tools = append_node(document.body, 'div', 'rack-tools');
    var gear = append_node(tools, 'button', 'rack-gear');
    var menu = append_node(document.body, 'section', 'rack-picker');
    var choices = [];
    var options_box;
    var hidden_prefix = 'tldrack.terminal.hidden.';

    // Preferences only hide controls. The bridge still decides which controls exist, and
    // each has its own key so changing one pane cannot overwrite another pane's choices.
    function offer_control(button, id, title) {
        var label = append_node(options_box, 'label', '', title || id.charAt(0).toUpperCase() + id.slice(1));
        var input = append_node(label, 'input', '');
        input.type = 'checkbox';
        input.setAttribute('role', 'switch');
        var key = hidden_prefix + id;
        function show(visible) {
            input.checked = visible;
            button.hidden = !visible;
        }
        function save(visible) {
            show(visible);
            try {
                if (visible) window.localStorage.removeItem(key);
                else window.localStorage.setItem(key, '1');
            } catch (_) { image_result('Button preferences apply to this pane only. Browser storage unavailable.'); }
        }
        input.addEventListener('change', function () { save(input.checked); });
        choices.push({ label: label, save: save });
        var visible = true;
        try { visible = window.localStorage.getItem(key) !== '1'; } catch (_) {}
        show(visible);
        window.addEventListener('storage', function (event) {
            if (event.key === key || event.key === null) show(event.newValue !== '1');
        });
        return label;
    }

    /* A panel under the buttons that `opener` opens and closes. Escape, a press outside it, or the focus going elsewhere
       closes it too. Answers what closes it and gives `opener` the focus back. */
    function install_panel(opener, panel, opened) {
        panel.hidden = true;
        opener.setAttribute('aria-controls', panel.id);
        opener.setAttribute('aria-expanded', 'false');
        function position() {
            if (panel.hidden) return;
            // Keep what is in it stationary while the rows above it shrink.
            var top = Math.min(tools.getBoundingClientRect().bottom + 6, Math.max(40, window.innerHeight - 240));
            panel.style.setProperty('--top', top + 'px');
        }
        function dismiss() {
            panel.hidden = true;
            opener.setAttribute('aria-expanded', 'false');
        }
        function close_panel() {
            dismiss();
            opener.focus();
        }
        on_switch(dismiss);
        opener.addEventListener('click', function () {
            if (!panel.hidden) { dismiss(); return; }
            panel.hidden = false;
            opener.setAttribute('aria-expanded', 'true');
            position();
            opened();
        });
        window.addEventListener('resize', position);
        function dismiss_outside(event) {
            if (!panel.hidden && !panel.contains(event.target) && event.target !== opener) dismiss();
        }
        document.addEventListener('pointerdown', dismiss_outside, true);
        document.addEventListener('focusin', dismiss_outside);
        document.addEventListener('keydown', function (event) {
            if (panel.hidden || event.key !== 'Escape') return;
            event.preventDefault();
            event.stopPropagation();
            close_panel();
        }, true);
        return close_panel;
    }

    function install_picker() {
        gear.title = 'Customize terminal buttons';
        gear.setAttribute('aria-label', gear.title);
        set_icon(gear, 'gear');
        menu.id = 'rack-picker';
        menu.setAttribute('aria-label', 'Terminal buttons');
        var head = append_node(menu, 'header', '', 'Terminal buttons');
        var close = append_node(head, 'button', '', '×');
        close.setAttribute('aria-label', 'Close button settings');
        options_box = append_node(menu, 'div', 'rack-choices');
        var foot = append_node(menu, 'footer', '');
        [false, true].forEach(function (visible) {
            var button = append_node(foot, 'button', '', visible ? 'Show all' : 'Hide all');
            button.addEventListener('click', function () {
                choices.forEach(function (choice) {
                    if (!choice.label.hidden) choice.save(visible);
                });
            });
        });
        close.addEventListener('click', install_panel(gear, menu, function () { close.focus(); }));
    }
    install_picker();

    /* A button a mounted plugin declared. What a plugin may and may not do with one is owned by
       tldrack/pane_buttons.py — see the note there. One of its rules is enforced here, because the
       plugin's answer never passes through the bridge's own code: a paste holding a control
       character is refused, so a plugin button fills the draft and can never send it. */
    var PLUGIN_PRESS_MS = 125000;  // a press may open a dialog that waits on the operator
    function press_plugin_button(button, entry) {
        var term = window.term;
        var asked_in = visit;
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
                paste_into(term, asked_in, result.paste, 'press ' + entry.label + ' again');
                image_result(notice || 'Added to prompt');
                term.focus();
            });
        }).catch(function (error) { image_result(error.message); })
            .finally(function () { button.disabled = false; });
    }

    /* GET /pane-buttons: drawn in the pane's own row, ahead of `before`. No answer: no buttons. */
    function draw_plugin_buttons(row, before) {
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
                    button.className = 'rack-control';
                    offer_control(button, 'plugin:' + entry.route, entry.label);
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
        var asked_in = visit;
        button.disabled = true;
        fetch(attachment_url('/plugin/agent-canvas/view'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session: session, view: 'toggle' }),
            signal: AbortSignal.timeout(10000)
        }).then(function (response) {
            return response.json().then(function (result) {
                if (!response.ok) throw new Error(result.error || 'Canvas plugin not answering');
                if (asked_in !== visit) return;
                button.setAttribute('aria-pressed', String(result.view === 'skills'));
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

    /* ✓ CHECKS starts a skill, so it is drawn only when this rack may run that skill. The allow-list
       is the operator's and is empty by default (plugins/claude-skills/claude_skills/run.py; it is
       served as `runnable` on GET /state), and /run refuses anything else, so a button drawn
       without asking would be a control that can only fail. No plugin, or no answer: no button. */
    function draw_checks(controls, row, before, button) {
        fetch(attachment_url('/plugin/claude-skills/state'), { signal: AbortSignal.timeout(10000) })
            .then(function (response) { return response.ok ? response.json() : {}; })
            .then(function (state) {
                var runs = (Array.isArray(state.runnable) ? state.runnable : []).some(function (entry) {
                    return entry && entry.key === 'ci-sweep';
                });
                if (!runs) return;
                row.appendChild(button);
                offer_control(button, 'checks');
                controls.insertBefore(row, before);
            }).catch(function () {});
    }

    /* PLAYBOOKS: the playbooks of this rack, a green dot on one that is running. A press opens it on the board, in the one
       PLAYBOOKS window, with this pane's directory marked there. RUN is on the board, where the notes are: nothing here
       starts a run, and nothing is typed. With no playbook yet the board is still a press away, and offers its starters.
       The page's name, its window's and the words of its address: owned by ui/src/playbooks/run-address.ts — see the note there.

       Drawn only while the operator has the `playbooks` switch on (features.py), read again when this page gets the focus.
       A read that fails keeps the last answer. Never on `visibilitychange`: a browser fires that at a page it is taking
       away too, as the rack does with a closed session's. Any listener for it, even an empty one, lets ttyd's cancelled
       /token fetch run its error handler there, and the console then has an error that nothing is wrong behind. */
    var PLAYBOOK_ID_RE = /^P-[0-9a-f]{8}$/;
    var playbooks_button = null;
    var pane_directory = null;

    function read_json(path) {
        return fetch(attachment_url(path), { signal: AbortSignal.timeout(10000) }).then(function (response) {
            return response.json().then(function (body) {
                if (!response.ok) throw new Error((body && body.error) || 'The bridge did not answer');
                return body;
            });
        });
    }

    /* In a linked worktree it is the main checkout: that is the directory an operator saves, and a playbook's step names. */
    function directory_of(row) {
        var tree = row && row.work_tree;
        var directory = tree && typeof tree.main === 'string' ? tree.main : row && row.cwd;
        return typeof directory === 'string' ? directory : null;
    }

    function open_playbooks(id) {
        var words = [];
        if (id) words.push('playbook=' + id);
        if (pane_directory) words.push('directory=' + encodeURIComponent(pane_directory));
        var board = window.open(attachment_url('/playbooks.html') + (words.length ? '#' + words.join('&') : ''), 'tldrack-playbooks');
        if (board) board.focus();
        else image_result('Your browser blocked the PLAYBOOKS window. Allow it for this page');
    }

    function install_playbooks() {
        var panel = append_node(document.body, 'section', 'rack-picker rack-playbooks');
        panel.id = 'rack-playbooks';
        panel.setAttribute('aria-label', 'Playbooks');
        append_node(panel, 'header', '', 'Playbooks');
        var status = append_node(panel, 'p', '');
        status.setAttribute('role', 'status');
        var rows = append_node(panel, 'div', 'rack-books');
        var foot = append_node(panel, 'footer', '');
        var board = append_node(foot, 'button', '', 'Open the board');
        var last_read = 0;
        var close_panel = install_panel(playbooks_button, panel, function () {
            board.focus();
            load();
        });
        function offer(button, id) {
            button.addEventListener('click', function () {
                close_panel();
                open_playbooks(id);
            });
        }
        offer(board, null);

        /* The directory is read before the list is drawn, so that a press opens its window at once: a browser blocks one
           that comes later. */
        function load() {
            var read = ++last_read;
            var session = arg_session();
            pane_directory = null;
            rows.replaceChildren();
            status.textContent = 'Reading…';
            var place = !session ? null : read_json('/snapshot').then(function (body) {
                return directory_of(body.sessions.filter(function (row) { return row && row.session === session; })[0]);
            }).catch(function () { return null; });  // the board opens all the same, with nothing marked
            Promise.all([read_json('/playbooks'), place]).then(function (both) {
                if (read !== last_read) return;
                var body = both[0];
                pane_directory = both[1];
                var listed = (Array.isArray(body.playbooks) ? body.playbooks : []).filter(function (row) {
                    return row && PLAYBOOK_ID_RE.test(row.id) && typeof row.title === 'string';
                });
                status.textContent = listed.length ? '' : 'No playbooks yet. The board has two to start from.';
                listed.forEach(function (row) {
                    var button = append_node(rows, 'button', row.open_run ? 'running' : '', row.title);
                    if (row.open_run) button.setAttribute('aria-label', row.title + ', running');
                    button.title = row.open_run ? 'Running: open it on the board' : 'Open it on the board, ready to RUN';
                    offer(button, row.id);
                });
            }).catch(function (error) {
                if (read === last_read) status.textContent = error.message;
            });
        }
        function load_switch() {
            read_json('/features').then(function (body) {
                if (!Array.isArray(body.features)) return;
                var on = body.features.some(function (row) { return row && row.key === 'playbooks' && row.on === true; });
                if (!on && !panel.hidden) close_panel();
                playbooks_button.available(on);
            }).catch(function () {});
        }
        window.addEventListener('focus', load_switch);
        on_switch(function () { last_read++; });  // an answer about the last session's directory is dropped
        load_switch();
    }

    /* A LEAD's limits, top left, on a lead's pane only; every other pane shows nothing there. Nothing is
       typed: the bridge restates both in the lead's next prompt hook. Loaded once the terminal opens and
       on focus, so two pages on one session agree. Both POSTs go through post_operator.
       - The merge setting: AUTO-MERGE or MANUAL-MERGE, in two hues so the state reads without reading the
         word. Its words and why the bridge is what merges: bridge/tldrack/lead/runs.py § THE MERGE SETTING.
       - MAX WORKERS − N +: the lead's worker ceiling. The lead keeps its run's cap at or under it:
         bridge/tldrack/lead/runs.py § THE WORKER CEILING. */
    var MERGE_HUES = { auto: '#5fc48a', manual: '#e0a650' };
    var MERGE_DIM = '#8da1a6';
    // One that is not always there. Availability and the saved hidden flag are independent, including on a focus refresh.
    function optional_control(tag, id, name) {
        var node = document.createElement(tag);
        node.className = 'rack-control rack-' + id;
        var label = offer_control(node, id, name);
        node.available = function (enabled) {
            label.hidden = !enabled;
            node.style.display = enabled ? 'flex' : 'none';
        };
        node.available(false);
        return node;
    }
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
        merge_box.available(true);
    }

    function draw_ceiling(view) {
        // An older bridge sends no ceiling: no stepper, the merge toggle alone.
        if (typeof view.ceiling !== 'number' || typeof view.ceiling_max !== 'number') {
            ceiling_box.available(false);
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
            ? ' · the coordinator runs ' + view.run_cap + ' · ' + (view.worker_live || 0) + ' live'
            : ' · no run yet: the run starts at the ceiling';
        ceiling_box.title = 'MAX WORKERS: at most ' + ceiling_value + ' workers at once' + run +
            '. Lowering the cap pauses new launches. Running workers continue.';
        ceiling_box.available(true);
    }

    function draw_merge(view) {
        rekey_button.available(view && view.lead && view.rekey === true);
        if (!view || !view.lead || !view.states || !MERGE_HUES[view.merge]) {
            merge_box.available(false);  // not a lead (any more), or an older bridge
            ceiling_box.available(false);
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
        var asked_in = visit;
        if (!session || !merge_box) return;
        fetch(attachment_url('/lead/state') + '?session=' + encodeURIComponent(session), {
            signal: AbortSignal.timeout(10000)
        }).then(function (response) {
            return response.ok ? response.json() : null;
        }).then(function (view) {
            if (asked_in === visit) draw_merge(view);
        }).catch(function () { /* bridge down: the controls wait for the next focus */ });
    }

    /* One operator POST about this pane's lead: `done` takes the bridge's answer, redraws from it and says
       what changed. Each carries the per-launch decision secret, as an inbox answer does, so a lead's own
       shell cannot change its own limits or grant its own key (bridge/tldrack/decision_secret.py). Fetched
       per press: a restarted bridge mints a new one. */
    function post_operator(path, body, unsaved, done) {
        var session = arg_session();
        if (!session || lead_busy) return;
        var asked_in = visit;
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
                    if (asked_in === visit) image_result(done(result));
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
                return merge_states[merge_value].label + " from the coordinator's next wake";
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
                    : " from the coordinator's next wake";
                return 'MAX WORKERS ' + view.ceiling + said;
            });
    }

    /* REKEY, beside the merge setting: drawn only while this lead's pane is refused for want of a lead key the
       CLI cannot bind by itself (bridge/tldrack/lead/keys.py § WHEN IT CHANGES). The press is the operator's
       authority, so it goes through post_operator like the two controls above; the lead's next `tldrack lead`
       call binds. Nothing is typed. */
    var rekey_button = null;

    function press_rekey() {
        post_operator('/lead/rekey', {}, 'REKEY not granted: restart the bridge', function (result) {
            rekey_button.available(false);
            return result.text;
        });
    }

    function install_merge_toggle() {
        var strip = append_node(tools, 'div', 'rack-lead');
        merge_box = optional_control('button', 'merge', 'Merge mode');
        merge_box.setAttribute('role', 'switch');
        merge_box.setAttribute('aria-label', 'Merge setting');
        merge_box.addEventListener('click', flip_merge);
        strip.appendChild(merge_box);

        ceiling_box = optional_control('div', 'limit', 'Max workers');
        ceiling_box.setAttribute('role', 'group');
        ceiling_box.setAttribute('aria-label', 'Worker ceiling');
        var label = document.createElement('span');
        label.textContent = 'MAX WORKERS';
        function stepper(text, delta, name) {
            var button = document.createElement('button');
            button.textContent = text;
            button.setAttribute('aria-label', name);
            button.addEventListener('click', function () { step_ceiling(delta); });
            return button;
        }
        var value = document.createElement('span');
        value.style.cssText = 'color:#e6f2f2;font-weight:bold;min-width:1ch;text-align:center;';
        ceiling_parts = { down: stepper('−', -1, 'Fewer workers'), value: value, up: stepper('+', 1, 'More workers') };
        [label, ceiling_parts.down, value, ceiling_parts.up].forEach(function (node) { ceiling_box.appendChild(node); });
        strip.appendChild(ceiling_box);

        rekey_button = optional_control('button', 'rekey', 'Rekey');
        rekey_button.textContent = 'REKEY';
        rekey_button.title = "Let this coordinator bind a key from its pane";
        rekey_button.addEventListener('click', press_rekey);
        strip.appendChild(rekey_button);
        window.addEventListener('focus', load_merge);
        // Hidden until the new session's own answer: another lead's setting must never be the one that is pressed.
        on_switch(function () { draw_merge(null); load_merge(); });
    }

    function install_image_paste() {
        /* Two rows: this pane's tools on top; below, the button that starts a repo agent in its own
           session, when the rack may run it (draw_checks). */
        var controls = append_node(tools, 'div', 'rack-actions');
        var pane_row = append_node(controls, 'div', 'rack-row rack-pane');
        var agent_row = document.createElement('div');
        agent_row.className = 'rack-row rack-jobs';
        image_notice = append_node(tools, 'span', 'rack-notice');
        image_notice.setAttribute('role', 'status');
        image_notice.setAttribute('aria-live', 'polite');
        function action(name, title, aria, press) {
            var button = document.createElement('button');
            button.className = 'rack-control';
            button.textContent = name.toUpperCase();
            set_icon(button, name);
            button.title = title;
            button.setAttribute('aria-label', aria);
            button.addEventListener('click', function () { press(button); });
            return button;
        }
        function pane_action(name, title, aria, press) {
            var button = action(name, title, aria, press);
            pane_row.appendChild(button);
            offer_control(button, name);
            return button;
        }
        image_button = pane_action('image', 'Attach image — or paste or drop an image here (up to 8 MB)',
            'Attach image', function () { picked_in = visit; picker.click(); });
        var draw_button = pane_action('draw',
            'Ask this agent to draw what it just did on its canvas. Pastes the request into your prompt: add a focus, then Enter',
            'Ask the agent to draw on its canvas', request_drawing);
        var skills_button = pane_action('skills',
            "Show every skill an agent here can call on this pane's canvas: project, global, synced, plugin, built-in. Press again for the canvas",
            'Show the skills on the canvas', toggle_skills);
        on_switch(function () { skills_button.removeAttribute('aria-pressed'); });
        playbooks_button = optional_control('button', 'playbooks', 'Playbooks');
        playbooks_button.textContent = 'PLAYBOOKS';
        playbooks_button.title = 'The procedures you repeat. Pick one to open it on its board: it runs only when you press RUN there';
        set_icon(playbooks_button, 'playbooks');
        pane_row.appendChild(playbooks_button);
        install_playbooks();
        var checks_button = action('checks',
            'Start an agent that runs every deploy check (verify --env dev --all: lint, typecheck, unit tests, duplication, ratchets), then fixes what fails. Pairs with deploy --quick. It never commits or deploys',
            'Run every deploy check, then fix what fails', function (button) { start_skill(button, 'ci-sweep'); });
        var picked_in = 0;  // the file dialog stays open over a switch
        var picker = document.createElement('input');
        picker.type = 'file';
        picker.accept = 'image/png,image/jpeg,image/gif,image/webp';
        picker.multiple = true;
        picker.hidden = true;
        picker.addEventListener('change', function () {
            var files = Array.prototype.slice.call(picker.files || []);
            if (files.length) attach_images(files, picked_in);
            picker.value = '';
        });
        controls.appendChild(picker);
        draw_plugin_buttons(pane_row, draw_button);
        draw_checks(controls, agent_row, picker, checks_button);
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
            attach_images(files, visit);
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
            if (files.length) attach_images(files, visit);
            else image_result('Drop a PNG, JPEG, GIF or WebP image');
        }, true);
    }

    /* ⤒ TOP, top middle: jump to the first prompt of the conversation, then ⤓ END to come back.
       The agent draws on the alternate screen, so there is no tmux or xterm history to scroll
       (inject_style's note): the jump is the agent's OWN scroll key, typed as the keyboard would
       type it. Ctrl+Home and Ctrl+End are Claude Code's scroll:top and scroll:bottom; an agent
       that binds neither ignores the key. Not a SOFT_KEYS token: the press is a click in this
       page, never a message from the page that frames it.

       The label follows the last press, not the scroll position, which this page cannot read.
       After a wheel scroll back down, ⤓ END is one press that does nothing, then ⤒ TOP again. */
    var SCROLL_JUMPS = {
        top: { key: '\x1b[1;5H', label: 'TOP', next: 'end',
               title: 'Jump to the top of the conversation: the first prompt (Ctrl+Home)',
               aria: 'Jump to the top of the conversation' },
        end: { key: '\x1b[1;5F', label: 'END', next: 'top',
               title: 'Back to the latest message (Ctrl+End)',
               aria: 'Jump back to the latest message' }
    };

    var show_scroll_jump = function () {};

    function install_scroll_jump() {
        var button = document.createElement('button');
        var pending = 'top';
        show_scroll_jump = function (name) { pending = name; paint(); };
        function paint() {
            var jump = SCROLL_JUMPS[pending];
            set_icon(button, pending);
            button.textContent = jump.label;
            button.title = jump.title;
            button.setAttribute('aria-label', jump.aria);
        }
        button.className = 'rack-control rack-jump';
        offer_control(button, 'jump', 'Top / End');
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
        tools.appendChild(button);
    }
    /* ── A session switch in place ────────────────────────────────────────
       What it is for: the module docstring. ttyd's client can already open a second socket on the same
       terminal: it does when a socket drops. So a switch tells it that this one did, and the socket it
       then opens is for the session this page was switched to last. The token it asks for first is the one
       it already has: the same ttyd is still there, or the socket could not open either.

       ONE SESSION AT A TIME. The socket that is left takes no key from the moment of the switch, and
       ttyd's listeners on it are gone before the next one exists. What it printed is wiped twice: at
       once, and again behind whatever of it xterm had not drawn yet.

       WHAT A SESSION LEAVES IN THE TERMINAL goes with it. xterm's reset clears the screen, the scrollback,
       the selection, every mode and the mouse reporting. It does not clear the colours a program set
       (OSC 4, 10, 11, 12), nor the shape and the blink of its cursor, which xterm keeps with its options:
       WIPE and `cursor` put those back.

       KEYS TYPED BEFORE THE SESSION ANSWERS are kept, and sent once it prints: before that, the pane
       belongs to the shell that starts it. The ones typed while there is no socket are kept only when the
       rack says `typed`, which it does when the operator pressed this session's row. So keys meant for a
       session that ended still go nowhere. They wait in the one switch, or in the one
       socket opened for it, and the next switch drops both: there is no path to another session. A
       session that takes longer than KEYS_WAIT_MS gets none of them, because typing that old would be
       sent blind.

       NO SOCKET TO LEAVE (ttyd asks for Enter after a session ended, or is between two tries): the page
       is loaded again, and its address says for which session. The rack's own change of the address comes
       later, and a browser may drop the load for it, so the load is asked for again then. */
    var KEYS_WAIT_MS = 3000;
    var DATA = 48;     // '0', ttyd's first byte of keys going up and of output coming down
    var Socket = window.WebSocket;
    var live = null;   // the socket in use: { socket, from, keys, answered }
    var next = null;   // a switch that has no socket yet: { keys, at, stop }
    var quiet = null;  // the switch that ttyd's overlay says nothing about
    var WIPE = '\x1bc\x1b]104\x07\x1b]110\x07\x1b]111\x07\x1b]112\x07';
    var cursor = null; // its shape and blink before any session printed

    function first_byte(data) {
        if (data instanceof ArrayBuffer) return new Uint8Array(data)[0];
        return ArrayBuffer.isView(data) ? data[0] : -1;
    }

    /* 'Connection Closed' and 'Reconnected' are news about a dropped socket, not about a switch. */
    function quiet_overlay(term) {
        var overlay = find_addon(term, function (inst) { return typeof inst.showOverlay === 'function'; });
        if (!overlay) return;
        if (overlay.overlayNode) overlay.overlayNode.remove();
        if (Object.prototype.hasOwnProperty.call(overlay, 'showOverlay')) return;
        var show = overlay.showOverlay;
        overlay.showOverlay = function () { if (!quiet) show.apply(overlay, arguments); };
    }

    /* xterm's reset sets the height of its rows to 0 until the next frame. A scroll event that lands before
       that divides by it, and the buffer is then at row NaN, where nothing can be drawn. The event only tells
       of the scroll position that the reset took away, and the next frame sets the new one. */
    var guarded = null;
    function guard_scroll(term) {
        if (guarded === term || !term.element) return;
        guarded = term;
        term.element.addEventListener('scroll', function (event) {
            var viewport = term._core && term._core.viewport;
            if (viewport && viewport._currentRowHeight === 0) event.stopImmediatePropagation();
        }, true);
    }

    /* `onKey`, not `onData`: xterm's own answers to what the last session asked it are data too. */
    function begin_switch(term, keep) {
        var keys = [];
        var typed = keep ? term.onKey(function (event) { keys.push(event.key); }) : null;
        return { keys: keys, at: Date.now(), stop: function () { if (typed) typed.dispose(); } };
    }

    function open_socket(url, protocols) {
        var address = new URL(url, window.location.href);
        if (pane_arg()) address.searchParams.set('arg', pane_arg());
        var socket = protocols === undefined ? new Socket(address.href) : new Socket(address.href, protocols);
        var from = next;
        var mine = { socket: socket, from: from, keys: [], answered: false };
        next = null;
        live = mine;
        var send = socket.send;
        var until = (from ? from.at : Date.now()) + KEYS_WAIT_MS;
        function answer() {
            if (mine.answered || mine !== live) return;
            var keys = Date.now() < until ? mine.keys : [];
            mine.answered = true;
            mine.keys = [];
            keys.forEach(function (key) { send.call(socket, key); });
        }
        socket.send = function (data) {
            if (mine !== live) return;
            if (!mine.answered && first_byte(data) === DATA) mine.keys.push(data);
            else send.call(socket, data);
        };
        socket.addEventListener('open', function () {
            if (mine !== live) return;
            if (from) {
                var fit = window.term && find_fit_addon(window.term);
                if (fit) fit.fit();  // ttyd heard no resize while it had no socket
                var encoder = new TextEncoder();
                from.stop();
                mine.keys = from.keys.map(function (key) { return encoder.encode('0' + key); });
            }
            // A command that prints nothing still gets what is typed after this.
            setTimeout(answer, Math.max(0, until - Date.now()));
            setTimeout(function () {  // after ttyd's own handler, which gives the terminal the keyboard
                if (mine !== live) return;
                quiet = null;
                if (window.parent !== window) {
                    window.parent.postMessage({ type: 'tldrack-terminal-attached', session: arg_session() }, '*');
                }
            }, 0);
        });
        socket.addEventListener('message', function (event) {
            if (first_byte(event.data) !== DATA) return;
            if (!cursor && window.term) cursor = { style: window.term.options.cursorStyle, blink: window.term.options.cursorBlink };
            answer();
        });
        socket.addEventListener('close', function () {
            if (mine !== live) return;
            live = null;
            quiet = null;
            if (from) from.stop();
        });
        return socket;
    }

    var loading = false;
    function load_again() {
        loading = true;
        window.location.hash = 'arg=' + encodeURIComponent(pane_arg());
        window.location.reload();
    }

    function switch_session(arg, typed) {
        if (arg === pane_arg()) return;
        shown_arg = arg;
        var term = window.term;
        var left = live;
        var waiting = next;
        visit++;
        switch_hooks.forEach(function (hook) { hook(); });
        live = null;
        if (waiting) waiting.stop();
        if (!term || (!left && !waiting)) { load_again(); return; }
        next = quiet = begin_switch(term, typed);
        quiet_overlay(term);
        guard_scroll(term);
        term.reset();
        term.write(WIPE, function () {  // behind all of the last session, before any of the next
            if (!cursor) return;
            term.options.cursorStyle = cursor.style;
            term.options.cursorBlink = cursor.blink;
        });
        if (typed) term.focus();
        if (!left) return;  // two switches in a row: the socket ttyd is about to open is for this one
        if (left.from) left.from.stop();
        left.socket.dispatchEvent(new CloseEvent('close', { code: 4000 }));
        left.socket.close();
    }

    function install_switch() {
        var token_path = window.location.pathname.replace(/\/+$/, '') + '/token';  // as ttyd's client spells it
        window.WebSocket = new Proxy(Socket, {
            construct: function (_socket, args) { return open_socket(args[0], args[1]); }
        });
        var ask = window.fetch;
        var token = null;
        window.fetch = function (input, options) {
            if (typeof input !== 'string' || new URL(input, window.location.href).pathname !== token_path) return ask.call(window, input, options);
            if (next && token !== null) return Promise.resolve(new Response(token));
            return ask.call(window, input, options).then(function (response) {
                if (response.ok) response.clone().text().then(function (text) { token = text; }, function () {});
                return response;
            });
        };
        window.addEventListener('hashchange', function () {
            if (!live && !next && loading && address_arg() === shown_arg) window.location.reload();
        });
        on_switch(function () { clear_find(); image_result(''); show_scroll_jump('top'); });
    }

    /* ── Find on screen: where a FOR YOU task was asked ───────────────────
       The rack's FOR YOU card posts 'tldrack-terminal-find' with a task's text. This page looks
       for that text on the terminal's screen, pages back through the conversation with the
       agent's own scroll keys until it shows, and marks it.

       THE TEXT IS ONLY COMPARED with what the screen holds: never typed, pasted or set as markup.
       The keys a find types are the two in FIND_KEYS, fixed here, and they scroll an agent's view
       and nothing else. Page Up is Claude Code's scroll:pageUp, half a screen in its full-screen
       rendering, so a task wrapped over a page's edge is whole on the next; an agent that binds
       neither key ignores it, the screen does not move, and the find stops there (module docstring).

       HOW IT MATCHES. The agent's renderer wraps the reply again, indents it and swaps Markdown's
       marks for its own, so both sides are reduced to their letters and digits, lower-cased, and
       the screen's rows are read as one stream. A match that opens a row's text beats one inside a
       sentence (a task is a list item), and the lowest one wins: the latest time it was asked. A
       task whose whole text is not there (a link drawn without its address) is found by the
       longest start of it that opens a row, FIND_HEAD characters or more.

       WHY AN OVERLAY. xterm draws its own decorations on the normal buffer only, and tmux runs on
       the alternate one. So the mark is boxes of this page's own, laid over the cells and laid
       again on every render, until a key is pressed or FIND_MARK_MS passes. */
    var FIND_KEYS = { page_up: '\x1b[5~', end: '\x1b[1;5F' };
    var FIND_MIN = 3;
    var FIND_HEAD = 16;
    var FIND_PAGES = 80;
    var FIND_TOP_ROWS = 3;
    var FIND_POLL_MS = 60;
    var FIND_STILL_MS = 300;
    var FIND_SETTLE_MS = 1500;
    var FIND_KEY_WAIT_MS = 700;
    var FIND_RUN_MS = 20000;
    var FIND_MARK_MS = 20000;
    var find_state = null;
    var find_layer = null;
    var find_noticed = false;

    function squash(text) {
        return String(text).toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '');
    }

    /* The visible rows as one string of letters and digits, with the cell each one sits in and
       whether it opens its row. Read cell by cell: a wide glyph is one character over two cells. */
    function screen_stream(term) {
        var buffer = term.buffer.active;
        var text = '';
        var cells = [];
        var cell;
        for (var row = 0; row < term.rows; row++) {
            var line = buffer.getLine(buffer.viewportY + row);
            var opens = true;
            if (!line) continue;
            for (var col = 0; col < term.cols; col++) {
                cell = line.getCell(col, cell);
                var width = cell ? cell.getWidth() : 0;
                var kept = width ? squash(cell.getChars()) : '';
                for (var i = 0; i < kept.length; i++) {
                    cells.push({ row: row, col: col, width: width, opens: opens });
                    opens = false;
                }
                text += kept;
            }
        }
        return { text: text, cells: cells };
    }

    function last_match(stream, needle, opening) {
        var found = -1;
        for (var at = stream.text.indexOf(needle); at !== -1; at = stream.text.indexOf(needle, at + 1)) {
            if (opening && !stream.cells[at].opens) continue;
            if (found === -1 || stream.cells[at].opens || !stream.cells[found].opens) found = at;
        }
        return found === -1 ? null : { start: found, length: needle.length };
    }

    function locate(stream, needle) {
        if (needle.length < FIND_MIN) return null;
        var hit = last_match(stream, needle, false);
        /* By halving: wherever a start of the task opens a row, every shorter start does too. */
        var low = FIND_HEAD;
        var high = needle.length - 1;
        while (!hit && low <= high) {
            var middle = (low + high) >> 1;
            var part = last_match(stream, needle.slice(0, middle), true);
            if (part) low = middle + 1;
            else high = middle - 1;
        }
        return hit || (high >= FIND_HEAD ? last_match(stream, needle.slice(0, high), true) : null);
    }

    /* One box per row the match touches, from its first cell there to its last. */
    function match_boxes(stream, hit) {
        var boxes = [];
        if (!hit) return boxes;
        for (var i = hit.start; i < hit.start + hit.length; i++) {
            var cell = stream.cells[i];
            var box = boxes[boxes.length - 1];
            if (!box || box.row !== cell.row) boxes.push(box = { row: cell.row, col: cell.col, width: 0 });
            box.width = cell.col + cell.width - box.col;
        }
        return boxes;
    }
    /* end of the find's pure half: tests/test_index_patch.py runs everything above under node. */

    function draw_boxes(term, boxes) {
        var screen = term.element && term.element.querySelector('.xterm-screen');
        if (!screen) return;
        if (!find_layer || find_layer.parentNode !== screen) find_layer = append_node(screen, 'div', 'rack-find');
        while (find_layer.firstChild) find_layer.removeChild(find_layer.firstChild);
        var cell_width = screen.clientWidth / term.cols;
        var cell_height = screen.clientHeight / term.rows;
        boxes.forEach(function (box) {
            var mark = append_node(find_layer, 'div', 'rack-find-box');
            mark.style.left = box.col * cell_width + 'px';
            mark.style.top = box.row * cell_height + 'px';
            mark.style.width = box.width * cell_width + 'px';
            mark.style.height = cell_height + 'px';
        });
    }

    function find_notice(message) {
        if (!message && !find_noticed) return;
        find_noticed = !!message;
        image_result(message);
    }

    function clear_find() {
        var run = find_state;
        find_state = null;
        if (!run) return;
        clearTimeout(run.timer);
        if (run.render) run.render.dispose();
        if (find_layer) while (find_layer.firstChild) find_layer.removeChild(find_layer.firstChild);
    }

    /* Found: keep the mark on the text while the screen moves under it. */
    function hold_mark(run, term) {
        var queued = false;
        function lay() {
            queued = false;
            if (find_state !== run) return;
            var stream = screen_stream(term);
            draw_boxes(term, match_boxes(stream, locate(stream, run.needle)));
        }
        run.held = true;
        lay();
        if (run.pages) show_scroll_jump('end');
        if (typeof term.onRender === 'function') {
            run.render = term.onRender(function () {
                if (queued) return;
                queued = true;
                requestAnimationFrame(lay);
            });
        }
        run.timer = setTimeout(function () { if (find_state === run) clear_find(); }, FIND_MARK_MS);
    }

    function find_key(run, term, name) {
        run.before = screen_stream(term).text;
        run.key_at = Date.now();
        run.key = name;
        term.input(FIND_KEYS[name]);
    }

    function find_missed(run, term) {
        if (run.pages && term) term.input(FIND_KEYS.end);
        clear_find();
        find_notice(run.pages ? 'Not found in this conversation' : 'Not on screen');
    }

    /* One poll of a run. First the screen has to hold still for FIND_STILL_MS, because a pane just
       opened is drawn in pieces and a key typed between two of them is typed for nothing. Then:
       back to the latest message once, in case the view was left scrolled, and a page up at a
       time, each read only once its redraw holds still too. A key the screen does not answer
       within FIND_KEY_WAIT_MS did nothing: for the first that means the view was at the end
       already, for a page up that it is at the top (or the agent has no such key), and the
       search is over. A screen that never holds still (a working agent's counters) is read at
       that wait instead, and FIND_PAGES bounds the run. */
    function find_poll(run) {
        if (find_state !== run) return;
        var term = window.term;
        var now = Date.now();
        var stream = term && term.buffer && term.element ? screen_stream(term) : null;
        function again() { run.timer = setTimeout(function () { find_poll(run); }, FIND_POLL_MS); }
        if (now > run.deadline) { find_missed(run, stream && term); return; }
        if (!stream || !stream.text) { again(); return; }
        var hit = locate(stream, run.needle);
        if (hit) {
            /* Paged to, a task shows first at the top edge, under this pane's own buttons: one
               more page brings it down, and the mark follows it there. */
            if (run.pages && !run.lowered && stream.cells[hit.start].row < FIND_TOP_ROWS) {
                run.lowered = true;
                term.input(FIND_KEYS.page_up);
            }
            hold_mark(run, term);
            return;
        }
        var still = stream.text === run.last;
        run.last = stream.text;
        if (!still || !run.still_at) run.still_at = now;
        if (!run.key) {
            if (!run.seen_at) run.seen_at = now;
            if (now - run.still_at < FIND_STILL_MS && now - run.seen_at < FIND_SETTLE_MS) { again(); return; }
            if (typeof term.input !== 'function' || term.options.disableStdin) { find_missed(run, null); return; }
            find_key(run, term, 'end');
        } else {
            var moved = stream.text !== run.before;
            if (!(moved && still) && now - run.key_at < FIND_KEY_WAIT_MS) { again(); return; }
            if ((!moved && run.key === 'page_up') || run.pages >= FIND_PAGES) { find_missed(run, term); return; }
            run.pages += 1;
            find_key(run, term, 'page_up');
        }
        again();
    }

    function start_find(text) {
        clear_find();
        find_notice('');
        var needle = squash(text).slice(0, 400);
        if (needle.length < FIND_MIN) return;
        find_state = { needle: needle, pages: 0, deadline: Date.now() + FIND_RUN_MS, timer: null };
        find_poll(find_state);
    }

    document.addEventListener('keydown', function () {
        if (find_state && find_state.held) clear_find();
    }, true);

    install_scroll_jump();
    install_image_paste();
    load_web_font();
    install_merge_toggle();
    install_switch();

    /* Shift+Enter → newline for Claude Code: send backslash+CR (its universal
       line continuation). window.term is set when ttyd's client opens the
       terminal (after this script parses) — poll until it exists. */
    var poll = setInterval(function () {
        var term = window.term;
        if (!term || typeof term.attachCustomKeyEventHandler !== 'function') return;
        clearInterval(poll);
        apply_font_size();  // config usually lands before the WebSocket opens
        apply_web_font();
        load_merge();
        install_osc52_copy(term);
        update_fx();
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
)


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
