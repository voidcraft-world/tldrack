// Runs only in the trusted artifact wrapper; output HTML stays in the sandbox below.
(() => {
    'use strict';
    const decode = value => Uint8Array.from(atob(value), char => char.charCodeAt(0));
    const metadata = JSON.parse(new TextDecoder().decode(decode(document.body.dataset.metadata)));
    const bytes = decode(document.body.dataset.payload);
    const root = document.getElementById('preview');
    document.title = metadata.name;
    document.getElementById('name').textContent = metadata.name;
    // The download link is never a typed blob. A blob URL has THIS page's origin, so an HTML or SVG one
    // opened as a page (Open link in new tab) would run the output's script outside the sandbox below.
    const url = URL.createObjectURL(new Blob([bytes], { type: 'application/octet-stream' }));
    const download = document.getElementById('download');
    download.href = url;
    download.download = metadata.name;

    // The image-save channel: owned by artifact_page.py — see the note there.
    const SAVE_LIMIT = 16 * 1024 * 1024;
    const CLICK_WINDOW_MS = 60000;
    const CLICK_SAVES = 32;
    const CLICK_BYTES = 64 * 1024 * 1024;
    let click_until = 0;
    let click_saves = 0;
    let click_bytes = 0;
    // Armed once a window and never refilled inside one, so a page cannot stretch a click into more.
    function arm_click() {
        if (!navigator.userActivation?.isActive || Date.now() < click_until) return;
        click_until = Date.now() + CLICK_WINDOW_MS;
        click_saves = CLICK_SAVES;
        click_bytes = CLICK_BYTES;
    }
    function refuse_click(size) {
        arm_click();
        if (Date.now() >= click_until) return 'saving needs a click: press the button again';
        if (click_saves < 1 || size > click_bytes) return 'this click has saved its limit: press the button again in a minute';
        return '';
    }
    const starts_with = (view, offset, text) => [...text].every((char, i) => view[offset + i] === char.charCodeAt(0));
    function image_extension(view) {
        if (view.length < 12) return '';
        if (starts_with(view, 0, '\x89PNG\r\n\x1a\n')) return 'png';
        if (starts_with(view, 0, '\xff\xd8\xff')) return 'jpg';
        if (starts_with(view, 0, 'RIFF') && starts_with(view, 8, 'WEBP')) return 'webp';
        return '';
    }
    function save_name(name, extension) {
        const base = String(name ?? '').split(/[\\/]/).pop().replace(/\.[A-Za-z0-9]{1,5}$/, '');
        const clean = base.replace(/[^A-Za-z0-9._ -]/g, '_').replace(/^[. ]+/, '').slice(0, 120);
        return `${clean || 'image'}.${extension}`;
    }
    function refuse_save(data) {
        if (!(data.bytes instanceof ArrayBuffer) || !data.bytes.byteLength) return 'no image bytes were sent';
        if (data.bytes.byteLength > SAVE_LIMIT) return 'the image is larger than 16 MiB';
        if (!image_extension(new Uint8Array(data.bytes))) return 'only PNG, JPEG and WebP images can be saved';
        return refuse_click(data.bytes.byteLength);
    }
    function save_image(data, sandbox) {
        const error = refuse_save(data);
        const reply = { type: 'artifact-save-result', id: String(data.id ?? '').slice(0, 64), ok: !error };
        if (error) {
            reply.error = error;
        } else {
            click_saves -= 1;
            click_bytes -= data.bytes.byteLength;
            reply.name = save_name(data.name, image_extension(new Uint8Array(data.bytes)));
            const link = document.createElement('a');
            link.href = URL.createObjectURL(new Blob([data.bytes], { type: 'application/octet-stream' }));
            link.download = reply.name;
            link.click();
            setTimeout(() => URL.revokeObjectURL(link.href), 4000);
        }
        // The sandbox below has an opaque origin, so '*' is the only target that reaches it.
        sandbox.postMessage(reply, '*');
    }

    // ── the versions ── `now` is the version asked for, `before` the one CHANGES compares it with.
    const is_html = metadata.mime === 'text/html';
    const is_image = metadata.mime.startsWith('image/');
    const is_pdf = metadata.mime === 'application/pdf';
    const before_bytes = document.body.dataset.base && !is_pdf ? decode(document.body.dataset.base) : null;
    const text_of = data => new TextDecoder().decode(data);
    const element = (tag, class_name, text) => {
        const made = document.createElement(tag);
        if (class_name) made.className = class_name;
        if (text !== undefined) made.textContent = text;
        return made;
    };

    function html_pane(data, title) {
        const frame = document.createElement('iframe');
        frame.title = title;
        frame.className = 'pane';
        frame.setAttribute('sandbox', 'allow-scripts');
        // A later meta policy can only tighten this; output cannot relax it.
        const policy = document.body.dataset.policy.replace(/"/g, '&quot;');
        const picker = text_of(decode(document.body.dataset.picker));
        // The base: owned by artifact_page.py — see the note there.
        frame.srcdoc = '<!doctype html><base href="about:srcdoc"><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="'
            + policy + '"><scr' + 'ipt>' + picker + '</scr' + 'ipt>' + text_of(data);
        const pane = { node: frame, frame, loaded: null };
        // A page that reloads itself starts with a new picker, so it is told again.
        pane.loaded = new Promise(resolve => frame.addEventListener('load', () => {
            if (pane === now) tell_pointing();
            resolve();
        }));
        return pane;
    }
    function image_pane(data, title) {
        const node = element('div', 'pane');
        const image = document.createElement('img');
        const image_url = URL.createObjectURL(new Blob([data], { type: metadata.mime }));
        image.src = image_url;
        window.addEventListener('pagehide', () => URL.revokeObjectURL(image_url), { once: true });
        image.alt = title;
        image.draggable = false;
        node.append(image);
        return { node, image };
    }
    function text_pane(data) {
        const text = is_pdf ? 'Download this PDF to open it in your PDF reader.' : text_of(data);
        return { node: element(is_pdf ? 'p' : 'pre', 'pane', text), text };
    }
    const make_pane = (data, title) => is_html ? html_pane(data, title) : is_image ? image_pane(data, title) : text_pane(data);

    let now = null;
    let before = null;
    let diff_pane = null;
    let view = 'now';
    let pointing = false;
    now = make_pane(bytes, metadata.name);
    root.append(now.node);

    // ── the rack ── What it may ask and what it is told: owned by artifact_page.py — see the note there.
    const rack = window.parent && window.parent !== window ? window.parent : null;
    const can_point = () => !is_pdf && (view === 'now' || (view === 'changes' && is_html));
    function tell_rack(message) {
        rack?.postMessage(message, '*');
    }
    function tell_state() {
        tell_rack({ type: 'artifact-viewer', revision: metadata.revision, view, can_point: can_point(), pointing });
    }
    function tell_pointing() {
        now.frame?.contentWindow.postMessage({ type: 'artifact-point', on: pointing }, '*');
    }
    function set_pointing(on) {
        pointing = on && can_point();
        if (is_html) tell_pointing();
        else now.node.classList.toggle('pointing', pointing);
        tell_state();
    }
    const PLACE_TEXT = { kind: 16, tag: 40, quote: 1000, path: 1000, heading: 400 };
    function pick(place) {
        // The sandbox's page can post this without a press; only a press the browser saw counts.
        if (!pointing || !navigator.userActivation?.isActive || typeof place !== 'object' || place === null) return;
        const clean = {};
        for (const [name, limit] of Object.entries(PLACE_TEXT)) {
            if (typeof place[name] === 'string' && place[name]) clean[name] = place[name].slice(0, limit);
        }
        for (const name of ['x', 'y', 'line']) if (Number.isFinite(place[name])) clean[name] = place[name];
        tell_rack({ type: 'artifact-pick', place: clean });
    }

    function caret_offset(event) {
        const caret = document.caretPositionFromPoint?.(event.clientX, event.clientY);
        if (caret) return caret.offset;
        return document.caretRangeFromPoint?.(event.clientX, event.clientY)?.startOffset ?? 0;
    }
    function pick_line(event) {
        const selection = getSelection();
        const selected = selection.isCollapsed ? '' : selection.toString().trim();
        const offset = selected ? selection.getRangeAt(0).startOffset : caret_offset(event);
        const start = now.text.lastIndexOf('\n', offset - 1) + 1;
        const end = now.text.indexOf('\n', offset);
        const quote = selected || now.text.slice(start, end < 0 ? undefined : end).trim();
        selection.removeAllRanges();
        pick({ kind: 'text', quote, line: now.text.slice(0, start).split('\n').length });
    }
    function show_line(line) {
        const lines = now.text.split('\n');
        const at = Math.min(Math.max(line, 1), lines.length) - 1;
        const range = document.createRange();
        const start = lines.slice(0, at).reduce((sum, text) => sum + text.length + 1, 0);
        range.setStart(now.node.firstChild, start);
        range.setEnd(now.node.firstChild, start + lines[at].length);
        now.node.scrollTop += range.getBoundingClientRect().top - now.node.getBoundingClientRect().top - now.node.clientHeight / 2;
        getSelection().removeAllRanges();
        getSelection().addRange(range);
    }
    if (now.image) {
        now.image.addEventListener('click', event => {
            const rect = now.image.getBoundingClientRect();
            pick({ kind: 'spot', x: ((event.clientX - rect.left) / rect.width) * 100, y: ((event.clientY - rect.top) / rect.height) * 100 });
        });
    } else if (!is_html && !is_pdf) {
        now.node.addEventListener('mouseup', event => {
            if (pointing && event.button === 0) pick_line(event);
        });
    }
    if (rack) {
        window.addEventListener('keydown', event => {
            if (pointing && event.key === 'Escape') set_pointing(false);
        });
    }

    // ── CHANGES ──
    const DRAW_WAIT_MS = 300;
    const READ_WAIT_MS = 6000;
    const CONTEXT_LINES = 3;
    const SHOWN_TEXT = 600;
    const SHOWN_ROWS = 4000;
    const reads = new Map();
    const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
    function read_blocks(pane) {
        return new Promise((resolve, reject) => {
            const request = `${pane === now ? 'now' : 'before'}-${reads.size}-${Date.now()}`;
            reads.set(request, { source: pane.frame.contentWindow, resolve });
            pane.frame.contentWindow.postMessage({ type: 'artifact-read', request }, '*');
            setTimeout(() => {
                if (reads.delete(request)) reject(new Error('the page did not answer'));
            }, READ_WAIT_MS);
        });
    }
    function settle_read(source, data) {
        const read = reads.get(data.request);
        if (read?.source !== source || !Array.isArray(data.blocks)) return;
        reads.delete(data.request);
        read.resolve(data.blocks.slice(0, 5000).map(block => ({ text: String(block?.text ?? ''), mark: String(block?.mark ?? '') })));
    }
    function open_before() {
        if (before) return before;
        before = make_pane(before_bytes, `${metadata.name}, before`);
        before.node.classList.add('away');
        root.append(before.node);
        return before;
    }
    function count_of(found) {
        const counts = ['changed', 'added', 'removed'].map(kind => [kind, found.filter(item => item.kind === kind).length]);
        return counts.filter(([, count]) => count).map(([kind, count]) => `${count} ${kind}`).join(' · ');
    }
    const clipped = text => text.length > SHOWN_TEXT ? `${text.slice(0, SHOWN_TEXT)}…` : text;
    function add_words(node, was, is, ops) {
        for (const part of artifact_diff.words(was, is)) {
            if (ops.includes(part.op)) node.append(part.op === 'same' ? part.text : element(part.op === 'gone' ? 'del' : 'ins', '', part.text));
        }
    }

    const panel = element('aside', 'changes');
    let asked = 0;
    async function draw_page_changes() {
        const turn = asked += 1;
        panel.replaceChildren(element('p', '', 'Comparing…'));
        const old = open_before();
        try {
            await Promise.all([now.loaded, old.loaded]);
            await pause(DRAW_WAIT_MS);  // a page that draws itself has drawn by now
            const [was, is] = await Promise.all([read_blocks(old), read_blocks(now)]);
            if (turn !== asked || view !== 'changes') return;
            const key = block => block.text + (block.mark && `\u0000${block.mark}`);
            const found = artifact_diff.changes(was.map(key), is.map(key)).filter(item => item.kind !== 'same');
            const status = element('p', '', found.length ? count_of(found)
                : 'No text or picture changed. Style or script did: compare NOW with BEFORE.');
            status.setAttribute('role', 'status');
            const list = element('ol');
            for (const { kind, a, b } of found.slice(0, SHOWN_ROWS)) {
                const item = element('li', kind);
                const body = element(kind === 'removed' ? 'div' : 'button');
                body.append(element('small', '', kind.toUpperCase()));
                const text = element('span');
                if (kind === 'changed' && was[a].text === is[b].text) text.append(`${clipped(is[b].text)} (new picture)`);
                else if (kind === 'changed') add_words(text, clipped(was[a].text), clipped(is[b].text), ['same', 'gone', 'new']);
                else text.append(element(kind === 'added' ? 'ins' : 'del', '', clipped((kind === 'added' ? is[b] : was[a]).text)));
                body.append(text);
                if (kind !== 'removed') {
                    body.type = 'button';
                    body.addEventListener('click', () => now.frame.contentWindow.postMessage({ type: 'artifact-show', index: b }, '*'));
                }
                item.append(body);
                list.append(item);
            }
            panel.replaceChildren(status, list);
            const marks = found.filter(item => item.kind !== 'removed').map(({ kind, b }) => ({ index: b, kind }));
            now.frame.contentWindow.postMessage({ type: 'artifact-mark', marks }, '*');
        } catch {
            if (turn === asked) panel.replaceChildren(element('p', '', 'This page could not be compared. NOW and BEFORE still show both versions.'));
        }
    }
    function text_changes() {
        const was = text_of(before_bytes).split('\n');
        const is = now.text.split('\n');
        const steps = artifact_diff.changes(was, is);
        const near = new Set();
        steps.forEach((step, i) => {
            if (step.kind !== 'same') for (let at = i - CONTEXT_LINES; at <= i + CONTEXT_LINES; at += 1) near.add(at);
        });
        const pane = element('div', 'pane lines');
        const status = element('p', '', count_of(steps) ? `Lines: ${count_of(steps)}` : 'The two versions read the same.');
        status.setAttribute('role', 'status');
        pane.append(status);
        const row = (kind, number, fill) => {
            const line = element('div', kind);
            line.append(element('small', '', `${number} ${{ gone: '-', new: '+' }[kind] ?? ' '}`));
            const text = element('span');
            fill(text);
            line.append(text);
            pane.append(line);
        };
        let skipped = 0;
        let rows = 0;
        const fold = () => {
            if (skipped) pane.append(element('div', 'fold', `${skipped} unchanged line${skipped === 1 ? '' : 's'}`));
            skipped = 0;
        };
        for (const [i, { kind, a, b }] of steps.entries()) {
            if (!near.has(i)) {
                skipped += 1;
                continue;
            }
            fold();
            if ((rows += 1) > SHOWN_ROWS) {
                pane.append(element('div', 'fold', 'More changes than fit here. Compare NOW with BEFORE.'));
                break;
            }
            if (kind === 'same') row('same', b + 1, text => text.append(is[b]));
            if (kind === 'removed') row('gone', a + 1, text => text.append(was[a]));
            if (kind === 'added') row('new', b + 1, text => text.append(is[b]));
            if (kind === 'changed') {
                row('gone', a + 1, text => add_words(text, was[a], is[b], ['same', 'gone']));
                row('new', b + 1, text => add_words(text, was[a], is[b], ['same', 'new']));
            }
        }
        fold();
        return { node: pane };
    }

    // ── NOW, CHANGES, BEFORE ── A picture has no CHANGES list: its two versions are the comparison.
    const buttons = new Map();
    function show_view(next) {
        if (view === 'changes' && is_html) now.frame.contentWindow.postMessage({ type: 'artifact-mark', marks: [] }, '*');
        view = next;
        if (view === 'before') open_before();
        if (view === 'changes' && !is_html && !diff_pane) root.append((diff_pane = text_changes()).node);
        now.node.classList.toggle('away', !(view === 'now' || (view === 'changes' && is_html)));
        before?.node.classList.toggle('away', view !== 'before');
        diff_pane?.node.classList.toggle('away', view !== 'changes');
        panel.hidden = !(view === 'changes' && is_html);
        for (const [name, button] of buttons) button.setAttribute('aria-pressed', String(name === view));
        if (view === 'changes' && is_html) draw_page_changes();
        set_pointing(pointing);
    }
    if (before_bytes) {
        const views = document.getElementById('views');
        for (const name of is_image ? ['now', 'before'] : ['now', 'changes', 'before']) {
            const button = element('button', '', name.toUpperCase());
            button.type = 'button';
            button.setAttribute('aria-pressed', String(name === view));
            button.addEventListener('click', () => show_view(name));
            buttons.set(name, button);
            views.append(button);
        }
        views.hidden = false;
        panel.hidden = true;
        root.prepend(panel);
    }

    window.addEventListener('message', event => {
        const { data, source } = event;
        if (rack && source === rack) {
            if (data?.type === 'artifact-point') set_pointing(data.on === true);
            if (data?.type === 'artifact-show') {
                if (is_html && typeof data.path === 'string') now.frame.contentWindow.postMessage({ type: 'artifact-show', path: data.path }, '*');
                if (now.text && !is_pdf && Number.isFinite(data.line)) show_line(data.line);
            }
            return;
        }
        const pane = [now, before].find(one => one?.frame && one.frame.contentWindow === source);
        if (!pane) return;
        if (data?.type === 'artifact-save-click') arm_click();
        if (data?.type === 'artifact-save') save_image(data, source);
        if (data?.type === 'artifact-text') settle_read(source, data);
        if (pane !== now) return;
        if (data?.type === 'artifact-pick') pick(data.place);
        if (data?.type === 'artifact-point-end') set_pointing(false);
    });
    tell_state();
    window.addEventListener('pagehide', () => URL.revokeObjectURL(url), { once: true });
})();
