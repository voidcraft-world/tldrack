import assert from 'node:assert/strict';
import test from 'node:test';
import { map_select_reply_schema, map_tree_reply_schema, type MapTreeReply, type SourceRef } from '@tldrack/schemas/project-map.ts';
import fixture from '../../../schemas/tests/fixtures/project-map.json' with { type: 'json' };
import { path_evidence, unread_answers } from '../../src/project-map/evidence.ts';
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

test('a draft reads as IDEAS has it, and a step the lead gave up is beside the path with its reason', () => {
    const draft = { ...idea, id: 'idea-0000000000a2', rev: 1, state: 'proposed' as const };
    const given_up = page.sources.map((source) =>
        source.locator.kind === 'step' ? { ...source, abandoned: { at: source.observed_at, reason: 'Stuck ' + source.locator.step } } : source
    );
    const tree = map_tree_reply_schema.parse({
        page: { ...page, records: [...page.records, draft], sources: given_up },
        branches: [...branches, { id: draft.id, status: 'proposed', grounds: [] }],
    });
    const { rows, aside } = layout_branches(tree);
    assert.deepEqual(
        rows.filter((r) => r.record.kind === 'idea').map((r) => [r.column, r.label]).sort(),
        [[3, 'Draft'], [3, 'unknown']]
    );
    assert.deepEqual(aside.map(({ reason }) => reason), ['Stuck S1', 'Stuck S2', 'Stuck S3']);
    assert.ok(aside.some(({ linked }) => linked), 'a record here names it');
    assert.equal(rows.length, page.records.length + 1, 'a step is no event');
    assert.deepEqual(layout_branches(checked).aside, []);
    assert.equal(map_tree_reply_schema.safeParse({ ...tree, branches: [...branches, { id: draft.id, status: 'open', grounds: [] }] }).success, false);
});

test('a path counts its own sources and not the run’s, and the unread places are said apart', () => {
    const [a, b] = page.sources.filter((source) => source.locator.kind === 'report');
    const now = (source: SourceRef) => source;
    const gone = { ...a, latest: null, coverage: { state: 'missing', reason: 'removed' } } as SourceRef;
    assert.deepEqual(path_evidence([{ ...a, latest: a.revision }, { ...b, ...gone, id: b.id }], now), ['report · 1 covered, 1 missing removed']);
    assert.deepEqual(path_evidence([{ ...a, latest: null }], now), ['report · revision unconfirmed']);
    assert.deepEqual(path_evidence([a], () => ({ ...a, latest: 'sha256:' + '9'.repeat(64) })), ['report · revision changed']);
    assert.deepEqual(path_evidence([], now), []);
    assert.deepEqual(unread_answers(page), ['decision · partial · older unread']);
    assert.deepEqual(unread_answers({ ...page, coverage: page.coverage.map(({ kind }) => ({ kind, state: 'covered', reason: null })) }), []);
});
