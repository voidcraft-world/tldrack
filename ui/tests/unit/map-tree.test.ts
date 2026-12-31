import assert from 'node:assert/strict';
import test from 'node:test';
import { map_select_reply_schema, map_tree_reply_schema, type MapTreeReply } from '@tldrack/schemas/project-map.ts';
import fixture from '../../../schemas/tests/fixtures/project-map.json' with { type: 'json' };
import { layout_branches, source_label, summary } from '../../src/project-map/tree-layout.ts';

const sample = map_select_reply_schema.parse(fixture.exchange.find(({ request }) => request.op === 'select')!.reply);
const [asked, claim, idea, merge, answer, report] = sample.records;
const selection = { ...sample.selection, ref: report.id };
const page = { ...sample, selection, next_before: null };
const branches = [asked, idea, answer].map(({ id }) => ({
    id,
    status: id === answer.id ? 'settled' : 'unknown',
    grounds: id === answer.id ? [id] : [],
}));
const checked = map_tree_reply_schema.parse({ page, branches });

test('a diamond and loop keep a single event per id and only declared joins', () => {
    const follows = page.edges.find((edge) => edge.relation === 'follows')!;
    const extra = [
        { ...follows, id: 'edge-000000000001', from_id: claim.id, to_id: report.id },
        { ...follows, id: 'edge-000000000002', from_id: idea.id, to_id: claim.id },
    ];
    const tree = map_tree_reply_schema.parse({ page: { ...page, edges: [...page.edges, ...extra] }, branches });
    const { rows, links } = layout_branches(tree);
    assert.deepEqual(
        rows.map((r) => r.id),
        [report, answer, merge, idea, claim, asked].map((r) => r.id)
    );
    assert.deepEqual(
        rows.filter((r) => r.selected).map((r) => r.id),
        [report.id]
    );
    assert.deepEqual(
        rows.map((r) => r.column),
        [2, 1, 2, 3, 2, 3]
    );
    assert.equal(links.filter((link) => link.label.startsWith('follows')).length, 5);
    assert.ok(links.some((link) => link.suggested && link.target === asked.id));
    assert.ok(!links.some((link) => link.source === answer.id || link.target === answer.id));
    assert.deepEqual(
        rows.filter((r) => r.label === 'unknown').map((r) => r.id),
        [idea.id, asked.id]
    );
    assert.equal(rows[0].citations[0].locator.kind, 'report');
    assert.match(source_label(rows[0].citations[0]), /^report · /);
    assert.equal(summary(report), report.kind === 'result' ? report.outcome : '');
    assert.equal(summary(answer), answer.kind === 'decision' ? answer.answer : '');
    assert.equal(summary(idea), 'Two presses of one sheet look the same.');
});

test('shared decisions show every named step exactly once, ignoring suggested membership', () => {
    const steps = page.sources.filter((source) => source.locator.kind === 'step');
    const edges = steps.map((step, i) => ({
        ...page.edges[0],
        id: 'edge-00000000000' + i,
        from_id: answer.evidence[0],
        to_id: step.id,
        standing: i === 2 ? 'suggested' : 'exact',
        basis: i === 2 ? 'shared_terms' : 'stored_id',
    }));
    const result = layout_branches(map_tree_reply_schema.parse({ page: { ...page, edges: [...page.edges, ...edges] }, branches }));
    assert.deepEqual(
        result.links.filter((l) => l.shared && l.source === answer.id).map((l) => l.target),
        [report.id, merge.id]
    );
    assert.deepEqual(result.rows.find((row) => row.id === answer.id)?.shared, steps.slice(0, 2).map(source_label));
});

test('a parked idea stays set aside, with a reason and an empty questions column', () => {
    const tree = map_tree_reply_schema.parse(fixture.exchange.find((x) => x.request.op === 'tree')!.reply);
    const { rows } = layout_branches(tree);
    assert.deepEqual(
        rows.map((r) => r.column),
        [2, 1]
    );
    assert.equal(rows[1].label, 'Set aside');
    assert.equal(summary(rows[1].record), rows[1].grounds[0].reason);
    assert.equal(rows[1].citations.length, 1);
});

test('a hundred repeated undated questions with long names have distinct positions, stable by revision', () => {
    const repeated = Array.from({ length: 125 }, (_, i) => ({
        ...asked,
        id: 'decision-' + (i + 100).toString(16).padStart(12, '0'),
        rev: i + 100,
        title: 'Q'.repeat(200),
    })).reverse();
    const tree: MapTreeReply = map_tree_reply_schema.parse({
        page: { ...page, rev: 300, records: [...repeated, ...page.records] },
        branches: [...checked.branches, ...repeated.map(({ id }) => ({ id, status: 'unknown', grounds: [] }))],
    });
    const { rows } = layout_branches(tree);
    assert.equal(new Set(rows.map((r) => r.column + '-' + r.row)).size, 131);
    assert.equal(rows.at(-1)?.record.rev, 224);
    assert.equal(rows.at(-1)?.record.title.length, 200);
});
