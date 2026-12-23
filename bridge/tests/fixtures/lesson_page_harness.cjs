// Runs the page of scripts/lesson_backtest.py against a small fake DOM: `node lesson_page_harness.cjs <page.html> <presses>`.
// A press is `[name, value]` for a choice or `[lesson id]` for the button that opens a result. Prints the page's text after
// each press, and what it would export. Used by tests/test_lesson_backtest.py. No browser, no dependency.
const { readFileSync } = require('node:fs');
const vm = require('node:vm');

const page = readFileSync(process.argv[2], 'utf8');
const inside = (open) => page.split(open)[1].split('</script>')[0];

class Node {
    constructor(tag) { Object.assign(this, { tag, children: [], on: {}, className: '' }); }
    append(...items) { this.children.push(...items); }
    replaceChildren(...items) { this.children = items; }
    addEventListener(name, act) { this.on[name] = act; }
    setAttribute() {}
    set textContent(text) { this.children = [String(text)]; }
    get textContent() { return this.children.map((child) => child.textContent ?? child).join(''); }
    all() { return this.children.flatMap((child) => (child instanceof Node ? [child, ...child.all()] : [])); }
}

const root = new Node('main');
const island = new Node('script');
island.textContent = inside('<script type="application/json" id="data">');
const document = {
    createElement: (tag) => new Node(tag),
    getElementById: (id) => (id === 'data' ? island : root),
    getElementsByName: (name) => root.all().filter((node) => node.name === name),
};
vm.runInNewContext(inside('<script>'), { document });

const drawn = () => ({ text: root.textContent, tags: [...new Set(root.all().map((node) => node.tag))] });
const seen = [drawn()];
for (const [name, value] of JSON.parse(process.argv[3])) {
    if (value === undefined) {
        const card = root.all().find((node) => node.className === 'card' && node.textContent.includes(`${name} from`));
        const button = card.all().find((node) => node.tag === 'button');
        if (button.disabled) throw new Error(`${name} cannot be opened yet`);
        button.on.click();
    } else {
        const input = document.getElementsByName(name)[value ? 0 : 1];
        if (input.disabled) throw new Error(`${name} is fixed`);
        input.on.change();
    }
    seen.push(drawn());
}
const text = root.all().find((node) => node.tag === 'textarea');
process.stdout.write(JSON.stringify({ seen, exported: text ? JSON.parse(text.value) : null }));
