// Runs a plan page's own script against a small fake DOM and prints what it drew, as JSON.
// `node plan_page_harness.cjs <plan.html>`: used by tests/test_plan_page.py, which compares the chips'
// wave and status with plan_doc.py's. No browser, no dependency.
const { readFileSync } = require('node:fs');
const vm = require('node:vm');

const page = readFileSync(process.argv[2], 'utf8');
const between = (open, close) => {
    const start = page.indexOf(open);
    const end = page.indexOf(close, start + open.length);
    if (start < 0 || end < 0) throw new Error(`no ${open} in the page`);
    return page.slice(start + open.length, end);
};
const block = between('<script type="application/json" id="tldrack-plan">', '</script>');
const script = between('<!-- tldrack-plan:script -->\n<script>', '</script>\n<!-- /tldrack-plan:script -->');

const made = [];
function make(tag) {
    const node = {
        tag, className: '', children: [], attributes: {}, dataset: {}, listeners: {}, title: '', id: '',
        style: { vars: {}, setProperty(name, value) { this.vars[name] = value; } },
        append(...items) { this.children.push(...items); },
        replaceChildren(...items) { this.children = items; },
        setAttribute(name, value) { this.attributes[name] = String(value); },
        removeAttribute(name) { delete this.attributes[name]; },
        addEventListener(name, handler) { this.listeners[name] = handler; },
        set textContent(value) { this.children = [String(value)]; },
        get textContent() { return this.children.map((child) => (typeof child === 'string' ? child : child.textContent)).join(''); },
    };
    made.push(node);
    return node;
}

const root = make('main');
const island = make('script');
island.textContent = block;
const html = make('html');
made.length = 0; // from here on, only what the page's script creates
const document = {
    documentElement: html,
    createElement: make,
    getElementById: (id) => ({ 'tldrack-plan-root': root, 'tldrack-plan': island })[id] || null,
};

vm.runInNewContext(script, { document });

const classed = (name) => made.filter((node) => node.className.split(' ').includes(name));
const theme = classed('plan__theme')[0];
if (theme) theme.listeners.click();
process.stdout.write(JSON.stringify({
    error: classed('plan__error').map((node) => node.textContent)[0] || null,
    title: made.find((node) => node.tag === 'h1')?.textContent ?? null,
    stats: classed('stat').map((node) => node.textContent),
    segments: classed('seg').map((node) => node.className),
    chart: classed('chip').filter((node) => !node.className.includes('chip--inline'))
        .map((node) => ({ step: node.dataset.step, wave: Number(node.dataset.wave), status: node.dataset.status, hue: node.style.vars['--m'] })),
    ready: classed('chip--inline').map((node) => node.dataset.step),
    waves: classed('chart__wave').map((node) => node.textContent),
    cards: classed('step').map((node) => ({ id: node.id, text: node.textContent })),
    tables: made.filter((node) => node.tag === 'table').map((node) => node.textContent),
    links: made.filter((node) => node.tag === 'a' && !node.className.includes('chip')).map((node) => node.attributes.href),
    tags: [...new Set(made.map((node) => node.tag))].sort(),
    theme_after_click: html.attributes['data-theme'] ?? null,
    text: root.textContent,
}));
