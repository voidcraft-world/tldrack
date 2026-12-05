// Runs images.js against a fake page and plays `GET /session-images` answers into it.
// Prints what the strip drew after each answer, and how long it waits before it asks again.
// usage: node image-strip-harness.cjs <path to images.js>
'use strict';
const fs = require('node:fs');
const vm = require('node:vm');

function element(tag) {
    const node = {
        tag, children: [], attrs: {}, listeners: {}, hidden: false, open: false, scrollTop: 0, scrollHeight: 999,
        append(...nodes) { this.children.push(...nodes); },
        replaceChildren(...nodes) { this.children = nodes; },
        setAttribute(name, value) { this.attrs[name] = value; },
        removeAttribute(name) { delete this[name]; },
        addEventListener(name, handler) { this.listeners[name] = handler; },
        showModal() { this.open = true; },
        close() { this.open = false; this.listeners.close?.(); },
    };
    return node;
}

const body = element('body');
const waits = [];
const asked = [];
let answers = [];
globalThis.document = { hidden: false, body, createElement: element };
globalThis.setTimeout = (_callback, wait) => { waits.push(wait); };
globalThis.fetch = async (url) => {
    asked.push(url);
    const answer = answers.shift();
    if (answer === 'down') throw new Error('connection refused');
    return { ok: answer.status === 200, status: answer.status, json: async () => answer.body };
};
vm.runInThisContext(fs.readFileSync(process.argv[2], 'utf8'));

const root = element('section');
root.hidden = true;
let changes = 0;
const strip = create_image_strip(root, 'vc 1&x', () => { changes += 1; });
const dialog = body.children[0];
const large = dialog.children[1];

const shots = () => (root.children[1]?.children || []).map((node) => (node.tag === 'small'
    ? { time: node.textContent !== '' }
    : { label: node.children[1].textContent, cls: node.className, src: node.children[0].src, title: node.title,
        aria: node.attrs['aria-label'] }));
const state = () => ({ hidden: root.hidden, count: strip.count(), changes, wait: waits.at(-1),
    head: root.children[0]?.textContent ?? null, shots: shots() });

const A = 'a'.repeat(24), B = 'b'.repeat(24), C = 'c'.repeat(24), D = `draft-${'d'.repeat(16)}`;
const listing = {
    images: [
        { id: A, n: 1, at: 1796378400, bytes: 2048 },
        { id: B, n: 2, at: 1796378400, bytes: 10 },
        { id: C, n: null, at: 1796378500 },
        { id: '../../spawn', n: 3, at: 1796378500 },
        null,
    ],
    drafts: [{ id: D, at: 1796378600, bytes: 4096 }, { id: 'draft-bad' }],
    more: true,
};

(async () => {
    const played = {};
    answers = [{ status: 200, body: listing }, { status: 200, body: { ...listing, more: false } }, { status: 404 }, 'down', 'down'];
    await strip.start();
    played.first = state();
    played.scrolled = root.children[1].scrollTop;
    await strip.start();
    played.same = state();
    await strip.start();
    played.absent = state();
    await strip.start();
    played.down = state();
    document.hidden = true;
    await strip.start();
    played.down_hidden = state();

    // A press enlarges; the pane's other face hides the strip and closes the picture.
    root.children[1].children[2].listeners.click();
    played.opened = { open: dialog.open, src: large.src, alt: large.alt, caption: dialog.children[0].children[0].textContent };
    dialog.listeners.click({ target: large });
    played.pressed_picture = dialog.open;
    dialog.listeners.click({ target: dialog });
    played.pressed_backdrop = { open: dialog.open, src: large.src ?? null };
    root.children[1].children[5].listeners.click();
    strip.set_shown(false);
    played.other_face = { hidden: root.hidden, open: dialog.open };
    strip.set_shown(true);
    played.back = root.hidden;
    dialog.children[0].children[1].listeners.click();

    answers = [{ status: 200, body: { images: 'nonsense', more: false } }, { status: 500 }];
    await strip.start();
    played.empty = state();
    await strip.start();
    played.error = state();
    played.asked = [...new Set(asked)];
    process.stdout.write(JSON.stringify(played));
})();
