import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { agent_message_source, render_agent_markdown_unsafe } from '../../src/laya-review/agent-markdown.ts';
import { complete_cut_json, json_as_markdown, open_envelopes, read_cut_json } from '../../src/laya-review/envelope-json.ts';

// A report the harness wrapped in JSON, decoded on the Laya review page (envelope-json.ts owns the format and why).

const FENCE = '```';
const TABLE = '| lane | state |\n|---|---|\n| docs | merged |';
const peer = (body: string, attrs = ' teammate_id="docs-lane" color="blue"') => `<teammate-message${attrs}>\n${body}\n</teammate-message>`;
const idle = (result: string) => JSON.stringify({ type: 'idle_notification', from: 'docs-lane', idleReason: 'available', result });
const task = (result: string) => `<task-notification>\n<task-id>t1</task-id>\n<status>completed</status>\n<summary>Workflow "sweep" completed</summary>\n<result>${result}</result>\n</task-notification>`;
const html = (text: string) => render_agent_markdown_unsafe(agent_message_source(text, null, { whole: true }).source);
/** What the harness leaves of a long result: its first `keep` characters, then its own line saying so. */
const cut = (json: string, keep: number) => `${json.slice(0, keep)}\n... (truncated ${json.length - keep} chars, full result in /tmp/result.json)`;

describe('open_envelopes', () => {
    it('returns a message with nothing to decode as the same string', () => {
        const plain_body = peer('Lint is clean.\n\nNothing else to report.');
        for (const t of ['', 'plain words', `a table\n\n${TABLE}`, 'mentions </teammate-message> mid-line', plain_body, peer('[1] ran the tests'), peer('{not json}')]) {
            assert.equal(open_envelopes(t), t);
        }
    });

    it('decodes an idle notification: its fields on one line, its result as the markdown it is', () => {
        const message = `Another agent sent a message:\n${peer(idle(`Both lanes landed.\n\n${TABLE}`))}`;
        assert.equal(
            open_envelopes(message),
            'Another agent sent a message:\n<teammate-message teammate_id="docs-lane" color="blue">\n\n'
                + 'type `idle_notification` · from `docs-lane` · idleReason `available`\n\n'
                + `Both lanes landed.\n\n${TABLE}\n\n</teammate-message>`,
        );
    });

    it('renders the table that was one escaped line before', () => {
        const message = peer(idle(`Both lanes landed.\n\n${TABLE}`));
        assert.doesNotMatch(render_agent_markdown_unsafe(message), /<table>/);
        const out = html(message);
        assert.match(out, /<table>[\s\S]*<td>merged<\/td>[\s\S]*<\/table>/);
        assert.match(out, /<p>Both lanes landed\.<\/p>/);
        // The envelope's own tags still print, as text.
        assert.match(out, /&lt;teammate-message teammate_id=&quot;docs-lane&quot; color=&quot;blue&quot;&gt;/);
        assert.match(out, /&lt;\/teammate-message&gt;/);
    });

    it('renders a table that is the first thing in the result (a tag line straight above would swallow it)', () => {
        assert.match(html(peer(idle(TABLE))), /<table>/);
    });

    it('decodes every envelope in a message and leaves a plain one between them alone', () => {
        const middle = peer('Starting on the schemas next.', ' teammate_id="schemas-lane" color="green" summary="next > schemas"');
        const message = [peer(idle(`first\n\n${TABLE}`)), middle, peer(idle('second\n\n- one\n- two'), ' teammate_id="ui-lane"')].join('\n\n');
        const out = open_envelopes(message);
        assert.ok(out.includes(middle));
        assert.ok(out.includes(`first\n\n${TABLE}`));
        assert.ok(out.includes('second\n\n- one\n- two'));
        assert.equal(out.split('idle_notification').length - 1, 2);
        assert.doesNotMatch(out, /\\n/);
    });

    it('leaves an envelope quoted inside a code fence as the example it is', () => {
        const message = `The format:\n\n${FENCE}\n${peer(idle('x\ny'))}\n${FENCE}\n\nand a real one:\n\n${peer(idle('real\nreport'))}`;
        const out = open_envelopes(message);
        assert.ok(out.includes(`${FENCE}\n${peer(idle('x\ny'))}\n${FENCE}`));
        assert.ok(out.includes('real\nreport'));
    });

    it('leaves an envelope with no closer, and one whose JSON is cut with no cut line, as written', () => {
        const open_only = `<teammate-message teammate_id="a">\n${idle('x\ny')}`;
        assert.equal(open_envelopes(open_only), open_only);
        const broken = peer(idle('x\ny').slice(0, -9));
        assert.equal(open_envelopes(broken), broken);
    });

    it('decodes a task notification’s JSON result under bold paths', () => {
        const result = JSON.stringify({ reports: [{ key: 'lint', text: `## Lint\n\n${TABLE}` }, { key: 'types', text: 'No errors.\nNothing to do.' }] });
        const out = open_envelopes(task(result));
        assert.ok(out.includes('<result>\n\n**reports › 1** · key `lint`\n\n**reports › 1 › text**\n\n## Lint\n\n'));
        assert.ok(out.includes('**reports › 2** · key `types`\n\n**reports › 2 › text**\n\nNo errors.\nNothing to do.\n\n</result>'));
        assert.match(html(task(result)), /<table>/);
    });

    it('reads a result to its LAST closer: a report may quote the tag', () => {
        const out = open_envelopes(task(JSON.stringify({ text: 'It printed </result> twice.\nThen stopped.' })));
        assert.ok(out.includes('<result>\n\nIt printed </result> twice.\nThen stopped.\n\n</result>\n</task-notification>'));
    });

    it('decodes a result the harness cut, and prints the harness’s cut line under it', () => {
        const result = JSON.stringify({ reports: [{ key: 'lint', text: `## Lint\n\n${TABLE}\n\nAnd a long tail that the harness will cut somewhere in here.` }, { key: 'types', text: 'never reached\nat all' }] });
        const keep = result.indexOf('somewhere');
        const out = open_envelopes(task(cut(result, keep)));
        assert.ok(out.includes(`${TABLE}\n\nAnd a long tail that the harness will cut`));
        assert.ok(out.includes(`\n\n... (truncated ${result.length - keep} chars, full result in /tmp/result.json)\n\n</result>`));
        assert.ok(!out.includes('never reached'));
        assert.match(html(task(cut(result, keep))), /<table>/);
    });

    it('leaves a result that is not JSON, and a <result> outside a task notification, as written', () => {
        for (const t of [task('[Workflow: sweep] done, 3 of 3'), task('All checks passed.'), `The agent said <result>${JSON.stringify({ text: 'a\nb' })}</result> inline.`]) {
            assert.equal(open_envelopes(t), t);
        }
    });

    it('is what every mode of agent_message_source reads from', () => {
        const message = peer(idle(`Both lanes landed.\n\n${TABLE}`));
        assert.ok(agent_message_source(message, null).source.includes(TABLE));
        assert.ok(agent_message_source(message, 6).source.includes(TABLE));
    });
});

describe('read_cut_json', () => {
    it('reads a whole object or array, and nothing else', () => {
        assert.deepEqual(read_cut_json(' {"a":1} '), { value: { a: 1 }, trailer: null });
        assert.deepEqual(read_cut_json('[1,"two"]'), { value: [1, 'two'], trailer: null });
        for (const body of ['', 'words', '"a string"', '12', '[1] ran', '{"a":', '{"a":1} trailing']) assert.equal(read_cut_json(body), null);
    });

    it('completes a cut body only when the harness’s cut line says it was cut', () => {
        assert.equal(read_cut_json('{"a":"one","b":"tw'), null);
        assert.deepEqual(read_cut_json('{"a":"one","b":"tw\n... (truncated 40 chars, full result in /tmp/r.json)'), {
            value: { a: 'one', b: 'tw' },
            trailer: '... (truncated 40 chars, full result in /tmp/r.json)',
        });
        // Cut before any value was whole: an empty object, which decodes to nothing, so the envelope stays as written.
        const nothing_whole = '{"a\n... (truncated 40 chars, full result in /tmp/r.json)';
        assert.deepEqual(read_cut_json(nothing_whole)?.value, {});
        assert.equal(open_envelopes(task(nothing_whole)), task(nothing_whole));
    });
});

describe('complete_cut_json', () => {
    const completes = (source: string, expected: unknown) => {
        const completed = complete_cut_json(source);
        assert.notEqual(completed, null, source);
        assert.deepEqual(JSON.parse(completed as string), expected, source);
    };

    it('closes a string value where it was cut, and every container open around it', () => {
        completes('{"a":"hel', { a: 'hel' });
        completes('[{"k":"v"},{"text":"half a para', [{ k: 'v' }, { text: 'half a para' }]);
        completes('{"a":["x","y', { a: ['x', 'y'] });
    });

    it('drops an escape the cut split, and keeps a whole one', () => {
        completes('{"a":"line\\', { a: 'line' });
        completes('{"a":"snow \\u26', { a: 'snow ' });
        completes('{"a":"snow \\u2603', { a: 'snow ☃' });
        completes('{"a":"back\\\\', { a: 'back\\' });
        completes('{"a":"q \\"', { a: 'q "' });
    });

    it('falls back to the last whole value when the cut is anywhere else', () => {
        completes('{"a":1,"b', { a: 1 });
        completes('{"a":1,"b"', { a: 1 });
        completes('{"a":1,"b":', { a: 1 });
        completes('{"a":1,', { a: 1 });
        completes('{"a":1,"b":12', { a: 1 });
        completes('{"a":1,"b":tru', { a: 1 });
        completes('[{"k":"v"},{"x', [{ k: 'v' }, {}]);
        completes('{"a":{"b":[', { a: { b: [] } });
        completes('{"a":[1,2],"b":{"c":null},', { a: [1, 2], b: { c: null } });
    });

    it('passes a whole text through, and has nothing for one with no value in it', () => {
        completes('{"a":[1,{"b":"c"}]}', { a: [1, { b: 'c' }] });
        assert.equal(complete_cut_json(''), null);
        assert.equal(complete_cut_json('12'), null);
    });
});

describe('json_as_markdown', () => {
    it('prints the top object’s one text with no label, under its short fields', () => {
        assert.equal(json_as_markdown({ type: 'note', count: 3, ok: true, text: 'one\ntwo' }), 'type `note` · count `3` · ok `true`\n\none\ntwo');
    });

    it('labels each text when there are several, and says nothing for empty values', () => {
        assert.equal(
            json_as_markdown({ summary: 'first\nline', detail: 'second\nline', note: '', gone: null, none: [], empty: {}, blank: ' \n ' }),
            '**summary**\n\nfirst\nline\n\n**detail**\n\nsecond\nline',
        );
        assert.equal(json_as_markdown({}), '');
    });

    it('treats a long single line as text and a short one as a field', () => {
        const long = 'word '.repeat(30).trim();
        assert.equal(json_as_markdown({ a: 'short', b: long }), `a \`short\`\n\n${long}`);
    });

    it('prints an array’s short values alone, and its objects under their position', () => {
        assert.equal(json_as_markdown(['a', 2]), '`a` · `2`');
        assert.equal(json_as_markdown({ tags: ['a', 'b'], runs: [{ id: 7, log: 'x\ny' }] }), '**tags** · `a` · `b`\n\n**runs › 1** · id `7`\n\n**runs › 1 › log**\n\nx\ny');
    });

    it('keeps a key and a value from reading as markdown', () => {
        assert.equal(json_as_markdown({ __init__: 'a `tick` b', 'a|b': ' padded ' }), '\\_\\_init\\_\\_ `` a `tick` b `` · a\\|b `  padded  `');
        const out = render_agent_markdown_unsafe(json_as_markdown({ __init__: '**not bold**', '<b>': 'x' }));
        assert.match(out, /__init__ <code>\*\*not bold\*\*<\/code>/);
        assert.doesNotMatch(out, /<strong>|<b>/);
    });

    it('closes a fence a text left open, so the next section is not taken for code', () => {
        const out = json_as_markdown({ a: `start\n${FENCE}ts\nconst x = 1;`, b: `after\n\n${TABLE}` });
        assert.ok(out.includes(`const x = 1;\n${FENCE}\n\n**b**`));
        assert.match(render_agent_markdown_unsafe(out), /<table>/);
    });

    it('prints what is nested past a report’s shape as one JSON block', () => {
        let deep: Record<string, unknown> = { leaf: 'x\ny' };
        for (let i = 0; i < 9; i++) deep = { n: deep };
        const out = json_as_markdown(deep as Parameters<typeof json_as_markdown>[0]);
        assert.match(out, /^\*\*n › n › n › n › n › n › n › n\*\*\n\n```json\n\{\n {2}"n": \{/);
        assert.ok(out.endsWith('\n```'));
    });
});
