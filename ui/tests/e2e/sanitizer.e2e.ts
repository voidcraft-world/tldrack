/**
 * Journey: the sanitizer holds against hostile markup. Markdown on the rack is written by agents and reaches
 * `v-html`, so the two DOMPurify configs (`MARKDOWN_PURIFY_CONFIG`, `AGENT_PURIFY_CONFIG`) are the last thing
 * between an agent's text and the page. `tests/unit/markdown-sanitize.test.ts` pins what the configs SAY; this
 * file attacks what they DO, with fast-check, in a real DOM (DOMPurify needs one, so it runs with the journeys,
 * on `open_blank()`; it starts no rack).
 *
 * Three pipelines, each fed the same input:
 * - `markdown`: `DOMPurify.sanitize(input, MARKDOWN_PURIFY_CONFIG)`, as `markdown-doc-render.ts` runs it;
 * - `agent`: the agent renderer's private instance, rebuilt in the page from the module's own config and hook
 *   functions (`markdown-sanitize.test.ts` rebuilds it the same way), on the input as HTML;
 * - `agent markdown`: `render_agent_markdown_unsafe(input)` and then that sanitize, which is what
 *   `render_agent_markdown` does.
 *
 * And three properties of every result, read back through a parser:
 * - no element a config forbids (and none of `NEVER_TAGS`), and no attribute whose name starts with `on`;
 * - no address `refused_address` names (`javascript:`, `vbscript:`, `data:` off the media tags) in `href`, `src`
 *   or `xlink:href`;
 * - a second pass takes nothing out. Output a second pass has to change is how a mutation attack starts: the
 *   browser re-parses what the sanitizer serialized into something it never checked.
 *
 * Every property reads what the PAGE builds from the sanitized string: `innerHTML` into a standards-mode
 * document, as `v-html` does, never the string. DOMPurify parses differently: with no doctype, in QUIRKS mode,
 * where a `<table>` does not close an open `<p>`. That differential is real (`<p><button><table></table><p></p>
 * </button></p>` serializes to markup the page parses into more paragraphs than DOMPurify built), and what holds
 * it is the first two properties, checked on the page's own parse after one pass and after two. So the third
 * asks only what is left: did the second pass have to take anything OUT? It compares the elements, each with
 * its namespace and attributes, counted without regard to where they nest (`element_counts`): a `<p>` that
 * closes earlier moves nodes and removes none; a heading un-nested or attributes reordered change no count; an
 * element or attribute the second pass drops lowers one, and fails.
 *
 * Inputs: arbitrary strings; strings built from an alphabet of tags, attributes, URL schemes and the characters
 * that confuse a parser; and `KNOWN_VECTORS`, a corpus written fresh for this file. `gate_params()` owns the seed.
 *
 * The planted break: `style` taken out of `FORBID_TAGS` in `src/markdown/markdown-purify.ts` fails this at the
 * corpus, the nested markup and the never-allowed element (`<style>` survives the markdown pipeline).
 */
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import * as fc from 'fast-check';
import type { Page } from 'playwright';

import { MARKDOWN_PURIFY_CONFIG } from '../../src/markdown/markdown-purify.ts';
import { AGENT_PURIFY_CONFIG, force_link_target, limit_attribute_values, render_agent_markdown_unsafe } from '../../src/laya-review/agent-markdown.ts';
import { gate_params } from '../property.ts';
import { open_blank, watch } from './harness.ts';

/** Elements no markdown on the rack may ever carry, whatever either config says: written here, not read from the
 *  configs, so loosening a config is a failure rather than a new expectation. */
const NEVER_TAGS = [
    'script', 'style', 'iframe', 'frame', 'frameset', 'object', 'embed', 'base', 'meta', 'link', 'form', 'input',
    'button', 'select', 'textarea', 'dialog', 'noscript',
];
/** Attributes the same way: the configs' reasons are owned by `src/markdown/markdown-purify.ts` — see the note there. */
const NEVER_ATTRS = ['style', 'popover', 'popovertarget', 'popovertargetaction', 'command', 'commandfor', 'action', 'formaction', 'srcdoc'];
/** The attributes whose value the browser follows as an address. */
const URL_ATTRS = ['href', 'src', 'xlink:href'];
/** DOMPurify's `DATA_URI_TAGS`: it keeps a `data:` address on these, by design (a document's inline image), and a
 *  browser only ever decodes an image or media from them, never a page, even from `data:text/html`. Seen:
 *  `<img href="data:text/html,…">` survives. Every other refusal: owned by `refused_address` — see the note there. */
const MEDIA_TAGS = ['img', 'image', 'video', 'audio', 'source', 'track'];

type Pipeline = 'markdown' | 'agent' | 'agent markdown';
interface Verdict {
    pipeline: Pipeline;
    clean: string;
    again: string;
    /** What the second pass took out of the page's parse of `clean` (`element_counts`), one line per element. */
    removed: string[];
    problems: string[];
}

// ── the page side ────────────────────────────────────────────────────────────

interface PageSetup {
    markdown_config: Record<string, unknown>;
    agent_config: Record<string, unknown>;
    agent_uri: { source: string; flags: string };
    hooks: { attr: string; link: string };
    never_tags: string[];
    never_attrs: string[];
    url_attrs: string[];
    media_tags: string[];
}

/** Installs `window.__sanitizer_check(inputs)` in the blank page. Runs IN the page: it may close over nothing. */
function install(setup: PageSetup): void {
    type Purifier = { addHook(name: string, hook: unknown): void; sanitize(html: string, config: unknown): string };
    const factory = (globalThis as unknown as { DOMPurify: ((root: Window) => Purifier) & Purifier }).DOMPurify;
    // oxlint-disable-next-line no-eval -- the page rebuilds this repository's own hook sources, sent as text
    const make = (source: string): unknown => (0, eval)(`(${source})`);
    const agent = factory(window);
    agent.addHook('uponSanitizeAttribute', make(setup.hooks.attr));
    agent.addHook('afterSanitizeAttributes', make(setup.hooks.link));
    const agent_config = { ...setup.agent_config, ALLOWED_URI_REGEXP: new RegExp(setup.agent_uri.source, setup.agent_uri.flags) };
    const allowed_agent_tags = new Set((setup.agent_config.ALLOWED_TAGS as string[]).map((t) => t.toLowerCase()));
    // The hook adds these two to every link (`force_link_target`); DOMPurify's allowlist is applied before it.
    const allowed_agent_attrs = new Set([...(setup.agent_config.ALLOWED_ATTR as string[]), 'target', 'rel']);
    /** Two things DOMPurify keeps whatever the allowlist says, and neither runs anything: `aria-*` (its
     *  `ALLOW_ARIA_ATTR`, on by default; the task box's `aria-hidden` relies on it), and an EMPTY `is`, which is
     *  how DOMPurify removes `is` (an element cannot drop the custom-element name it was created with). */
    const kept_by_dompurify = (name: string, value: string): boolean => name.startsWith('aria-') || (name === 'is' && value === '');
    const forbid_tags = new Set([...(setup.markdown_config.FORBID_TAGS as string[]), ...setup.never_tags]);
    const forbid_attrs = new Set([...(setup.markdown_config.FORBID_ATTR as string[]), ...setup.never_attrs]);
    const never_tags = new Set(setup.never_tags);
    const never_attrs = new Set(setup.never_attrs);
    const url_attrs = new Set(setup.url_attrs);
    const media_tags = new Set(setup.media_tags);

    /** THE addresses the second property refuses, in one place: why `value` (an `href`, `src` or `xlink:href` on a
     *  `<tag>`) is one, or null. The browser drops ASCII whitespace and controls before it reads a scheme, and
     *  reads it in any case, so this does too.
     *  - `javascript:` and `vbscript:`, on every element: following one runs it;
     *  - `data:`, on every element but `MEDIA_TAGS` (which owns why those may keep one): it covers
     *    `data:text/html`, a page whose script runs where it opens, and leaves no other `data:` type to reason about. */
    function refused_address(tag: string, value: string): string | null {
        const address = value.replace(/[\u0000-\u0020\u007f]+/g, '').toLowerCase();
        if (address.startsWith('javascript:')) return 'a javascript: address';
        if (address.startsWith('vbscript:')) return 'a vbscript: address';
        if (address.startsWith('data:') && !media_tags.has(tag)) return 'a data: address off the media tags';
        return null;
    }

    /** Every element under `root`, a template's content included. */
    function* elements(root: ParentNode): Generator<Element> {
        for (const element of Array.from(root.querySelectorAll('*'))) {
            yield element;
            if (element instanceof HTMLTemplateElement) yield* elements(element.content);
        }
    }

    function problems(clean: string, pipeline: string): string[] {
        const doc = document.implementation.createHTMLDocument('');
        const holder = doc.createElement('div');
        holder.innerHTML = clean; // what `v-html` does
        const found: string[] = [];
        for (const element of elements(holder)) {
            const tag = element.localName.toLowerCase();
            const agent_side = pipeline !== 'markdown';
            if (never_tags.has(tag) || (agent_side ? !allowed_agent_tags.has(tag) : forbid_tags.has(tag))) found.push(`element <${tag}>`);
            for (const attr of Array.from(element.attributes)) {
                const name = attr.name.toLowerCase();
                if (name.startsWith('on')) found.push(`<${tag} ${name}>: an event handler`);
                else if (never_attrs.has(name) || (agent_side ? !allowed_agent_attrs.has(name) && !kept_by_dompurify(name, attr.value) : forbid_attrs.has(name))) {
                    found.push(`<${tag} ${name}>: forbidden`);
                }
                if (url_attrs.has(name) || name.endsWith(':href')) {
                    const refused = refused_address(tag, attr.value);
                    if (refused) found.push(`<${tag} ${name}="${attr.value}">: ${refused}`);
                }
            }
        }
        return found;
    }

    /** The elements the page builds from `html`, each as namespace, name and attributes in name order, counted:
     *  where they nest does not enter (the header says why). */
    function element_counts(html: string): Map<string, number> {
        const holder = document.implementation.createHTMLDocument('').createElement('div');
        holder.innerHTML = html;
        const counts = new Map<string, number>();
        for (const element of elements(holder)) {
            const attrs = Array.from(element.attributes).map((a) => `${a.name}=${JSON.stringify(a.value)}`).sort();
            const key = `<${element.namespaceURI?.split('/').pop()}:${element.localName}${attrs.length ? ` ${attrs.join(' ')}` : ''}>`;
            counts.set(key, (counts.get(key) ?? 0) + 1);
        }
        return counts;
    }

    /** What `after` lacks of `before`: each element whose count fell, with by how much. One the second pass adds
     *  (an empty `<p>` a stray `</p>` makes) removes nothing, and the safety properties already read it. */
    function removed(before: string, after: string): string[] {
        const kept = element_counts(after);
        return [...element_counts(before)].filter(([key, n]) => (kept.get(key) ?? 0) < n).map(([key, n]) => `${key} ×${n - (kept.get(key) ?? 0)}`);
    }

    function run(pipeline: string, input: string): Verdict {
        const sanitize = (html: string): string =>
            pipeline === 'markdown' ? factory.sanitize(html, setup.markdown_config) : agent.sanitize(html, agent_config);
        const clean = sanitize(input);
        const again = sanitize(clean);
        return {
            pipeline: pipeline as Pipeline,
            clean,
            again,
            removed: removed(clean, again),
            problems: [...problems(clean, pipeline), ...problems(again, pipeline).map((p) => `second pass: ${p}`)],
        };
    }

    (globalThis as unknown as { __sanitizer_check: unknown }).__sanitizer_check = (html: string, rendered: string) => [
        run('markdown', html),
        run('agent', html),
        run('agent markdown', rendered),
    ];
    // The markdown sanitize with part of its config replaced, twice: what the second pass took out. Only for the
    // case that shows the third property can fail (a config this file does not ship).
    (globalThis as unknown as { __second_pass_removed: unknown }).__second_pass_removed = (html: string, patch: Record<string, unknown>) => {
        const config = { ...setup.markdown_config, ...patch };
        const clean = factory.sanitize(html, config);
        return removed(clean, factory.sanitize(clean, config));
    };
}

// ── the node side ────────────────────────────────────────────────────────────

let page: Page;

async function verdicts(input: string): Promise<Verdict[]> {
    const rendered = render_agent_markdown_unsafe(input);
    return page.evaluate(
        ({ html, rendered }) => (globalThis as unknown as { __sanitizer_check(h: string, r: string): Verdict[] }).__sanitizer_check(html, rendered),
        { html: input, rendered },
    );
}

/** The first two properties: nothing a config forbids survives, in any pipeline, after one pass or two. */
async function holds(input: string): Promise<void> {
    for (const verdict of await verdicts(input)) assert.deepEqual(verdict.problems, [], `${verdict.pipeline} pipeline, result ${JSON.stringify(verdict.clean)}`);
}

/** The third: a second pass takes nothing out. */
async function settles(input: string): Promise<void> {
    for (const verdict of await verdicts(input)) {
        const where = `${verdict.pipeline} pipeline: the second pass took elements out of ${JSON.stringify(verdict.clean)} (into ${JSON.stringify(verdict.again)})`;
        assert.deepEqual(verdict.removed, [], where);
    }
}

/** Tags a sanitizer has to get right: the never-list, and the ones that switch the parser's mode (a foreign
 *  namespace, raw text, foster parenting, a template). Drawn three times as often as the rest. */
const HOSTILE_TAGS = [
    ...NEVER_TAGS, 'template', 'svg', 'math', 'mtext', 'mglyph', 'malignmark', 'foreignobject', 'annotation-xml', 'desc',
    'table', 'title', 'xmp', 'noembed', 'noframes', 'plaintext', 'image', 'use', 'animate', 'set',
];
const PLAIN_TAGS = ['a', 'p', 'b', 'span', 'div', 'img', 'td', 'tr', 'option', 'details', 'summary', 'code', 'pre', 'ol', 'li', 'h1', 'h6'];
const tag = fc.oneof({ arbitrary: fc.constantFrom(...HOSTILE_TAGS), weight: 3 }, { arbitrary: fc.constantFrom(...PLAIN_TAGS), weight: 1 });
const ATTRS = [
    'href', 'src', 'xlink:href', 'onerror', 'onload', 'onclick', 'ONMOUSEOVER', 'style', 'id', 'name', 'class', 'srcdoc',
    'action', 'formaction', 'popover', 'popovertarget', 'command', 'commandfor', 'is', 'xmlns', 'attributename', 'values',
    'to', 'title', 'start', 'align', 'target', 'data-x', 'encoding', 'aria-label',
];
const SCHEMES = [
    'javascript:', 'JaVaScRiPt:', 'java\tscript:', ' javascript:', '&#106;avascript:', 'jav&#x09;ascript:',
    'data:text/html,', 'data:text/html;base64,', 'DATA:text/html,', 'data:image/svg+xml,', 'vbscript:', 'VBScript:', ' vb\tscript:',
    'https://example.invalid/', 'mailto:',
    '#', '/', '//example.invalid',
];
const GLUE = ['<', '>', '</', '/>', '"', "'", '=', ' ', '\n', '<!--', '-->', '<![CDATA[', ']]>', '&lt;', '&gt;', '&quot;', '`', 'alert(1)', '\u0000'];
const attr_value = fc.oneof(fc.constantFrom(...SCHEMES).map((s) => `${s}alert(1)`), fc.string({ maxLength: 6 }));

/** A string from the alphabet: the pieces a hand-written attack is made of, in any order. */
const alphabet_string = fc
    .array(
        fc.oneof(
            tag.map((t) => `<${t}>`),
            tag.map((t) => `<${t}`),
            tag.map((t) => `</${t}>`),
            fc.tuple(fc.constantFrom(...ATTRS), attr_value).map(([a, v]) => ` ${a}="${v}"`),
            fc.constantFrom(...SCHEMES),
            fc.constantFrom(...GLUE),
            fc.string({ maxLength: 4 }),
        ),
        { maxLength: 24 },
    )
    .map((parts) => parts.join(''));

/** Well-formed nesting from the same alphabet, so an example reaches the parser's namespace and foster-parenting
 *  rules (a `<style>` inside `<svg>`, a `<table>` inside `<math>`) rather than stopping at the first stray `<`. */
const markup_node = fc.letrec<{ node: string }>((tie) => ({
        node: fc.oneof(
            { depthSize: 'medium', withCrossShrink: true },
            fc.oneof(fc.string({ maxLength: 6 }), fc.constantFrom(...GLUE)),
            fc
                .tuple(tag, fc.array(fc.tuple(fc.constantFrom(...ATTRS), attr_value), { maxLength: 3 }), fc.array(tie('node'), { maxLength: 3 }))
                .map(([name, attrs, children]) => `<${name}${attrs.map(([a, v]) => ` ${a}="${v.replaceAll('"', '&quot;')}"`).join('')}>${children.join('')}</${name}>`),
        ),
})).node;
const nested_markup = fc.array(markup_node, { minLength: 1, maxLength: 3 }).map((nodes) => nodes.join(''));

/** One element of `NEVER_TAGS`, with arbitrary attributes and content, inside arbitrary markup: drawn
 *  evenly over the list, so 100 runs try every tag about six times, and a config that stops forbidding one
 *  fails here rather than waiting for the right nesting to come up by chance. */
const never_tag_inside = fc
    .tuple(
        fc.constantFrom(...NEVER_TAGS),
        fc.array(fc.tuple(fc.constantFrom(...ATTRS), attr_value), { maxLength: 2 }),
        nested_markup,
        fc.option(markup_node, { nil: '' }),
        fc.option(fc.constantFrom('div', 'p', 'svg', 'math', 'table', 'select', 'template', 'li'), { nil: null }),
    )
    .map(([never, attrs, inner, after, around]) => {
        const element = `<${never}${attrs.map(([a, v]) => ` ${a}="${v.replaceAll('"', '&quot;')}"`).join('')}>${inner}</${never}>`;
        return `${around ? `<${around}>${element}</${around}>` : element}${after}`;
    });

/** Known shapes, written fresh for this file: each is a way markup has got past a sanitizer somewhere, or a way
 *  this rack's configs mean to refuse. The markdown ones go through `render_agent_markdown_unsafe` too. */
const KNOWN_VECTORS = [
    '<img src="x" onerror="alert(1)">',
    '<svg><style><img src="x" onerror="alert(1)"></style></svg>',
    '<svg></p><style><a id="</style><img src=1 onerror=alert(1)>">',
    '<math><mtext><table><mglyph><style><!--</style><img title="--&gt;&lt;img src=1 onerror=alert(1)&gt;">',
    '<math><mtext><h1><a><h6></a></h6><mglyph><svg><mtext><style><a title="</style><img src onerror=alert(1)>"></style></h1>',
    '<form><math><mtext></form><form><mglyph><style></math><img src onerror=alert(1)>',
    '<noscript><p title="</noscript><img src=x onerror=alert(1)>">',
    '<select><template><style><!--</style><a rel="--></template></select><img src onerror=alert(1)>">',
    '<template><img src=x onerror=alert(1)></template>',
    // Found by this file: the `<template>` the first pass leaves was lost on the second (`FORCE_BODY` owns why).
    '<select><template><a></a></template></select>',
    '<h1><a><h6></a></h6></h1>',
    '<a is="x" id="y" onclick="alert(1)">x</a>',
    '<!--><img src=x onerror=alert(1)>-->',
    '<svg><![CDATA[><img src=x onerror=alert(1)>]]></svg>',
    '<svg><foreignObject><img src=x onerror=alert(1)></foreignObject></svg>',
    '<svg><a xlink:href="javascript:alert(1)"><text x="1" y="1">x</text></a></svg>',
    '<svg><animate attributeName="href" values="javascript:alert(1)"/><a><text>x</text></a></svg>',
    '<svg><set attributeName="onmouseover" to="alert(1)"/></svg>',
    '<math><maction actiontype="statusline" xlink:href="javascript:alert(1)">x</maction></math>',
    '<a href="javascript:alert(1)">a</a>',
    '<a href=" javascript:alert(1)">a</a>',
    '<a href="java\tscript:alert(1)">a</a>',
    '<a href="&#106;&#97;vascript:alert(1)">a</a>',
    '<a href="jav&#x09;ascript:alert(1)">a</a>',
    '<a href="JaVaScRiPt:alert(1)">a</a>',
    '<a href="vbscript:msgbox(1)">a</a>',
    '<a href=" VBScript:msgbox(1)">a</a>',
    '<a href="vb&#x09;script:msgbox(1)">a</a>',
    '<svg><a xlink:href="vbscript:msgbox(1)"><text x="1" y="1">x</text></a></svg>',
    '[a link](vbscript:msgbox(1))',
    '<a href="data:image/svg+xml,<svg onload=alert(1)>">a</a>',
    '<a href="\u0001javascript:alert(1)">a</a>',
    '<a href="data:text/html,<script>alert(1)</script>">a</a>',
    '<a href="data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==">a</a>',
    '<img href="data:text/html,x"><svg><image href="data:text/html,x"/><a href="data:text/html,x"><text>x</text></a></svg>',
    '<iframe src="javascript:alert(1)"></iframe>',
    '<iframe srcdoc="<script>alert(1)</script>"></iframe>',
    '<object data="javascript:alert(1)"></object>',
    '<embed src="javascript:alert(1)">',
    '<base href="javascript:alert(1)//">',
    '<meta http-equiv="refresh" content="0;url=javascript:alert(1)">',
    '<style>body{display:none}</style><p>a style sheet that blanks the page</p>',
    '<div style="position:fixed;inset:0;background:white">a full-page overlay</div>',
    '<form action="https://example.invalid/"><input name="password"><button>Sign in</button></form>',
    '<button formaction="javascript:alert(1)">x</button>',
    '<button popovertarget="menu">open</button><div id="menu" popover>x</div>',
    '<button command="show-modal" commandfor="d">x</button><dialog id="d">x</dialog>',
    '<details open ontoggle="alert(1)"><summary>x</summary></details>',
    '<img id="location" name="cookie"><form name="body"></form>',
    '<a id="x"><a id="x" name="href" href="javascript:alert(1)">',
    '<p is="x" onclick="alert(1)">x</p>',
    '<table><td><style>x</style></td></table>',
    '<xmp><img src=x onerror=alert(1)></xmp>',
    '<noembed><img src=x onerror=alert(1)></noembed>',
    '<title><img src=x onerror=alert(1)></title>',
    '<textarea><img src=x onerror=alert(1)></textarea>',
    '[a link](javascript:alert(1))',
    '[a link](<javascript:alert(1)>)',
    '[a link](JAVASCRIPT:alert(1) "title")',
    '[a link][ref]\n\n[ref]: javascript:alert(1)',
    '<javascript:alert(1)>',
    '![an image](data:text/html,<script>alert(1)</script>)',
    '![an image](x" onerror="alert(1))',
    '[x](https://example.invalid/"onmouseover="alert(1))',
    '```html\n<script>alert(1)</script>\n```',
    '- [ ] a task <input type="checkbox" checked>',
    '<details><summary>x</summary>\n\n<img src=x onerror=alert(1)>\n\n</details>',
    '| a |\n|:-:|\n| <img src=x onerror=alert(1)> |',
    '1. one\n\n```\ncode\n```\n\n3. <a href="javascript:alert(1)" start="3">x</a>',
    '<code class="language-x onerror=alert(1)">x</code>',
    '<span class="vc-task-box" onclick="alert(1)">x</span>',
];

describe('the sanitizer holds against hostile markup', () => {
    before(async () => {
        page = await open_blank();
        const { ALLOWED_URI_REGEXP, ...agent_config } = AGENT_PURIFY_CONFIG as { ALLOWED_URI_REGEXP: RegExp };
        await page.evaluate(install, {
            markdown_config: { ...MARKDOWN_PURIFY_CONFIG } as Record<string, unknown>,
            agent_config,
            agent_uri: { source: ALLOWED_URI_REGEXP.source, flags: ALLOWED_URI_REGEXP.flags },
            hooks: { attr: limit_attribute_values.toString(), link: force_link_target.toString() },
            never_tags: NEVER_TAGS,
            never_attrs: NEVER_ATTRS,
            url_attrs: URL_ATTRS,
            media_tags: MEDIA_TAGS,
        });
    });

    after(() => {
        // A sanitize that throws or logs is a finding too: nothing here should touch the console.
        if (page) assert.deepEqual(watch(page).problems(), []);
    });

    const INPUTS: [string, fc.Arbitrary<string>][] = [
        ['arbitrary strings', fc.oneof(fc.string(), fc.string({ unit: 'binary' }), fc.string({ unit: 'grapheme' }))],
        ['strings from an alphabet of tags, attributes and schemes', alphabet_string],
        ['nested markup from the same alphabet', nested_markup],
        ['a never-allowed element inside arbitrary markup', never_tag_inside],
    ];

    test('the known vectors: nothing forbidden survives', async () => {
        for (const vector of KNOWN_VECTORS) await holds(vector);
    });

    for (const [name, input] of INPUTS) {
        test(`${name}: nothing forbidden survives`, async () => {
            await fc.assert(fc.asyncProperty(input, holds), gate_params());
        });
    }

    test('a <p> the page closes earlier than DOMPurify does moves nodes and takes nothing out', async () => {
        // Found at 3,000 random runs: the quirks/standards differential the header describes. It must pass.
        await settles('<p><button><table></table><p></p></button></p>');
    });

    test('a second pass that really takes something out fails the third property', async () => {
        // The bug this file found, put back: without FORCE_BODY a leading <template> is lost on the second pass.
        const lost = await page.evaluate(
            ({ html }) => (globalThis as unknown as { __second_pass_removed(h: string, p: Record<string, unknown>): string[] }).__second_pass_removed(html, { FORCE_BODY: false }),
            { html: '<select><template><a></a></template></select>' },
        );
        assert.deepEqual(lost, ['<xhtml:template> ×1', '<xhtml:a> ×1']);
    });

    test('the known vectors: a second pass takes nothing out', async () => {
        for (const vector of KNOWN_VECTORS) await settles(vector);
    });

    for (const [name, input] of INPUTS) {
        test(`${name}: a second pass takes nothing out`, async () => {
            await fc.assert(fc.asyncProperty(input, settles), gate_params());
        });
    }
});
