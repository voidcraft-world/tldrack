// Runs drafts.js and kit.js, the page's real scripts, against a fake page and plays `GET /frag` answers into it.
// A "reload" is a second page over the same storage. Prints what each question held at each point.
// usage: node canvas-drafts-harness.cjs <assets directory>
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = ['drafts.js', 'kit.js'].map((name) => fs.readFileSync(path.join(process.argv[2], name), 'utf8')).join('\n');

/** Only what kit.js asks of a node to draw questions. Selectors: `.class` and `tag`, which is all it uses there. */
class Node {
    constructor(tag) {
        Object.assign(this, { tag, className: '', dataset: {}, listeners: {}, parent: null, nodes: [], own: '', value: '', style: {} });
    }
    get classList() {
        const names = () => new Set(this.className.split(' ').filter(Boolean));
        const put = (set) => { this.className = [...set].join(' '); };
        return {
            add: (name) => put(names().add(name)),
            remove: (name) => { const set = names(); set.delete(name); put(set); },
            toggle: (name, on) => { const set = names(); if (on) set.add(name); else set.delete(name); put(set); },
            contains: (name) => names().has(name),
        };
    }
    get textContent() { return this.own + this.nodes.map((node) => node.textContent).join(''); }
    set textContent(text) { this.nodes = []; this.own = String(text); }
    get childNodes() { return this.nodes; }
    get children() { return this.nodes; }
    get firstChild() { return this.nodes[0]; }
    get lastChild() { return this.nodes.at(-1); }
    append(...nodes) { nodes.forEach((node) => { node.parent = this; this.nodes.push(node); }); }
    prepend(...nodes) { nodes.forEach((node) => { node.parent = this; }); this.nodes.unshift(...nodes); }
    replaceChildren(...nodes) { this.nodes = []; this.own = ''; this.append(...nodes); }
    remove() { this.parent.nodes = this.parent.nodes.filter((node) => node !== this); }
    setAttribute(name, value) { this[name] = value; }
    addEventListener(name, handler) { this.listeners[name] = handler; }
    fire(name) { this.listeners[name]?.({ preventDefault() {} }); }
    matches(selector) { return selector.startsWith('.') ? this.classList.contains(selector.slice(1)) : this.tag === selector; }
    querySelectorAll(selector) {
        return this.nodes.flatMap((node) => [...(node.matches(selector) ? [node] : []), ...node.querySelectorAll(selector)]);
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; }
    closest(selector) { return this.matches(selector) ? this : (this.parent?.closest(selector) ?? null); }
}

const settle = () => new Promise((resolve) => { setImmediate(resolve); });

/** One life of the page. `frag` is what the bridge answers; `sent` collects the replies. */
async function open_page(storage, frag) {
    const ids = {};
    const body = Object.assign(new Node('body'), { dataset: { session: 'vc-1', framers: '', mermaid: '' } });
    const page = { frag, sent: [], root: null, next: null };
    const window = { addEventListener() {}, get localStorage() { if (!storage) throw new Error('blocked'); return storage; } };
    window.top = window.parent = window;
    vm.runInNewContext(source, {
        window, location: { origin: 'http://127.0.0.1:7682' }, clearTimeout() {},
        document: {
            currentScript: null, body, hidden: false,
            getElementById: (id) => (ids[id] ??= new Node('div')),
            createElement: (tag) => new Node(tag),
        },
        create_artifact_shelf: () => ({ update() {}, set_external() {} }),
        create_image_strip: () => ({ start() {}, set_shown() {}, count: () => 0 }),
        setTimeout: (callback, wait) => { if (wait === 1000) page.next = callback; return 1; },
        fetch: async (_url, init) => {
            if (init) page.sent.push(JSON.parse(init.body).answers);
            return { ok: true, json: async () => (init ? { delivered: true } : page.frag) };
        },
    });
    await settle();
    page.root = ids['vc-canvas'];
    page.poll = async (next) => { page.frag = next; page.next(); await settle(); };
    page.button = (text) => page.root.querySelectorAll('button').find((node) => node.textContent.endsWith(text));
    page.press = (text) => page.button(text).fire('click');
    page.type = (at, text) => { const input = page.root.querySelectorAll('input')[at]; input.value = text; input.fire('input'); };
    page.look = () => ({
        chosen: page.root.querySelectorAll('button').filter((node) => node.classList.contains('is-chosen')).map((node) => node.lastChild.textContent),
        typed: page.root.querySelectorAll('input').map((node) => (node.type === 'checkbox' ? node.checked : node.value)),
        selected: page.root.querySelectorAll('select').map((node) => node.value),
        ranked: page.root.querySelectorAll('.rank__label').map((node) => node.textContent),
        state: page.root.querySelector('.choice__state')?.textContent ?? null,
    });
    return page;
}

const store = { type: 'choice', q: 'Which store?', options: ['Files', 'Database'] };
const checks = { type: 'choice', q: 'Which checks?', multi: true, options: ['Lint', 'Types', { label: 'DELETE LOGS', risk: 'destructive', does: 'rm logs' }] };
const scope = { type: 'form', q: 'Scope', fields: [
    { type: 'text', name: 'name', label: 'Name', default: 'rack' },
    { type: 'select', name: 'layout', label: 'Layout', options: ['under', 'column'] },
    { type: 'toggle', name: 'loud', label: 'Loud' },
    { type: 'rank', name: 'order', label: 'Order', options: ['a', 'b', 'c'] },
] };
const doc = (rev, blocks, more = {}) => ({
    key: '1-2', view: 'canvas', kind: 'doc', rev, doc: { blocks }, questions: blocks.map((_, at) => ({ id: `q${at + 1}` })), answered: null, queued: null, ...more,
});
const memory = () => {
    const held = new Map();
    return { getItem: (key) => held.get(key) ?? null, setItem: (key, value) => held.set(key, value), raw: () => JSON.parse([...held.values()][0] ?? '{}') };
};

(async () => {
    const played = {};
    const storage = memory();
    const asked = [store, checks, scope];
    const fill = (page) => {
        page.press('Database');
        page.press('Types');
        page.press('DELETE LOGS');
        page.press('DELETE LOGS');
        page.type(1, 'and the docs');
        page.type(2, 'desk');
        const select = page.root.querySelector('select');
        select.value = 'column';
        select.fire('change');
        const toggle = page.root.querySelectorAll('input')[3];
        toggle.checked = true;
        toggle.fire('change');
        page.root.querySelectorAll('.rank__move').at(-2).fire('click');
    };
    let page = await open_page(storage, doc('r1', asked));
    played.empty = page.look();
    fill(page);
    played.filled = page.look();

    page = await open_page(storage, doc('r1', asked));
    played.reloaded = page.look();
    // The session is gone for one poll, then the agent rewrites the canvas: one question reworded, one added first.
    await page.poll({ rev: null, gone: true, view: 'canvas' });
    await page.poll(doc('r2', [{ type: 'choice', q: 'New?', options: ['Yes'] }, { ...store, q: 'Which store, then?' }, checks, scope]));
    played.rewritten = page.look();
    played.other_session = (await open_page(storage, { ...doc('r1', asked), key: '9-9' })).look();

    page.press('SEND ANSWERS');
    await settle();
    played.sent = page.sent;
    played.after_send = storage.raw();
    played.asked_again = (await open_page(storage, doc('r3', asked))).look();

    // One lone question sends on a press; only its text box can hold a draft.
    page = await open_page(storage, doc('r4', [store]));
    page.type(0, 'neither');
    played.lone = (await open_page(storage, doc('r4', [store]))).look();

    page = await open_page(null, doc('r1', asked));
    fill(page);
    await page.poll(doc('r2', asked));
    played.blocked = page.look();

    const broken = memory();
    broken.setItem('tldrack:canvas-drafts', '{"1-2":{"at":1e15,"answers":7},"x":null}');
    played.broken = (await open_page(broken, doc('r1', asked))).look();
    process.stdout.write(JSON.stringify(played));
})();
