import assert from 'node:assert/strict';
import test from 'node:test';
import { map_change_schema, map_changes_reply_schema, type MapChange } from '@tldrack/schemas/map-catch-up.ts';
import fixture from '../../../schemas/tests/fixtures/project-map.json' with { type: 'json' };
import { preview_areas } from '../../src/project-map/preview-areas.ts';

const { project, records, sources, edges, read_at } = fixture.exchange[0].reply.page!;
const [idea, result] = records;
const file = { ...sources[2], latest: null };
const shared = 'press/queue.ts';

function event(rev: number, item: object, kind: MapChange['kind'], group: string | null = idea.id) {
    return map_change_schema.parse({
        id: 'map-' + rev,
        rev,
        previous: null,
        group,
        line: null,
        state: null,
        kind,
        activity: null,
        question: null,
        effective_at: null,
        observed_at: read_at,
        item,
    });
}

function check(rev: number, paths: string[] = [shared]) {
    const id = 'result-' + String(100 + rev).padStart(12, '0');
    const scope = paths.length ? { ...result.scope, paths } : null;
    const proof = { ...result.proof, digest: 'sha256:' + String(rev).padStart(64, '0') };
    return event(rev, { ...result, id, rev, scope, proof }, 'verified');
}

function batch(...changes: MapChange[]) {
    return map_changes_reply_schema.parse({
        project,
        changes,
        since: 0,
        rev: 20,
        reviewed_rev: 0,
        read_at,
        gap: false,
        total: changes.length,
        next_after: null,
        digest: [],
        latest_investigation: null,
        latest_recorded: null,
    });
}

test('one change spanning five provisional path groups is one check, even with two files in one group', () => {
    const wide = check(1, [shared, 'press/test.ts', 'ink/a', 'paper/b', 'fold/c', 'pack/d']);
    const view = preview_areas(batch(wide));
    assert.equal(view.touched, 5);
    assert.equal(view.total, 1);
    assert.equal(view.verified, 1);
    assert.equal(view.repeated, 0);
    for (const row of view.rows) {
        assert.equal(row.changes, 1);
        assert.deepEqual(
            row.trails.get(idea.id)?.entries.map((entry) => entry.change),
            [wide]
        );
    }
});

test('five verified results for one question keep observation order across pages and shared paths', () => {
    const checks = [5, 4, 3, 2, 1].map((rev) => check(rev));
    const view = preview_areas(batch(...checks));
    assert.equal(view.touched, 1);
    assert.equal(view.verified, 5);
    assert.equal(view.repeated, 1);
    const trail = view.rows[0].trails.get(idea.id)!;
    assert.deepEqual(
        trail.entries.map(({ change, check }) => [change.rev, check]),
        [
            [1, 1],
            [2, 2],
            [3, 3],
            [4, 4],
            [5, 5],
        ]
    );
    const split = preview_areas(batch(check(2, ['ink/test.ts']), check(1)));
    assert.equal(split.repeated, 1);
    assert.equal(split.rows.find((r) => r.path === 'ink/')!.trails.get(idea.id)!.entries[0].check, 2);
});

test('a new branch on the same file, a retry and a claim cannot supply a second check', () => {
    const opened = event(2, { ...idea, rev: 2, state: 'open', scope: { ...idea.scope, paths: [shared] } }, 'idea');
    const retry = event(3, sources[0], 'attempt');
    const claim = event(4, { ...result, rev: 4, proof: { kind: 'claim', pr: null } }, 'missing');
    const view = preview_areas(batch({ ...check(1), group: sources[0].id }, opened, retry, claim, check(5)));
    assert.equal(view.repeated, 0);
    assert.equal(view.verified, 2);
    assert.equal(view.rows[0].trails.size, 2);
    const branch = view.rows[0].trails.get(idea.id)!;
    assert.equal(branch.title, idea.title);
    assert.match(branch.entries[0].label, /New question/);
    assert.equal(branch.entries[1].check, 1);
    assert.equal(view.rows.at(-1)?.path, null);
});

test('confirmed contrary evidence follows its target, suggested links do not count', () => {
    const first = check(1);
    const next = { ...check(2), group: null };
    const edge = { ...edges[0], from_id: next.item.id, to_id: first.item.id, relation: 'contradicts' };
    const contrary = event(3, { ...edge, rev: 3 }, 'contrary', null);
    const hint = event(
        4,
        {
            ...edge,
            rev: 4,
            id: 'edge-000000000002',
            to_id: idea.id,
            standing: 'suggested',
            basis: 'shared_path',
            actor: { kind: 'bridge' },
        },
        'link'
    );
    const view = preview_areas(batch(hint, contrary, first, next));
    assert.equal(view.rows[0].contrary, 1);
    assert.equal(view.rows[0].trails.get(idea.id)?.entries.at(-1)?.change.id, contrary.id);
    assert.equal(view.rows.at(-1)?.contrary, 0);
    assert.equal(view.repeated, 0);
});

test('an uncovered file and a result without scoped paths remain visible but unassigned', () => {
    const missing = event(1, { ...file, coverage: { state: 'unavailable', reason: 'off' } }, 'missing', null);
    const result = check(2, []);
    const view = preview_areas(batch(missing, result));
    assert.equal(view.touched, 0);
    assert.equal(view.rows[0].changes, 2);
    assert.match(view.rows[0].trails.get(null)!.entries[0].label, /unavailable/);
    const covered = preview_areas(batch(event(1, file, 'source', null), result));
    assert.equal(covered.rows[0].path, 'src/');
    assert.equal(covered.rows[0].changes, 2);
});

test('exclude other projects, outside revisions, duplicate pages and digest copies from the loaded count', () => {
    const one = check(2);
    const other = check(3);
    other.item.project = 'prj-111111111111';
    const frozen = batch(one);
    const view = preview_areas({ ...frozen, since: 1, rev: 3, digest: [one], changes: [check(1), one, other, one, check(4)] });
    assert.equal(view.total, 1);
    assert.equal(view.verified, 1);
    assert.equal(view.repeated, 0);
    assert.equal(preview_areas(batch()).total, 0);
});

test('loss of proof supersedes the check without hiding its earlier citation', () => {
    const prior = check(1);
    const lost = event(3, { ...prior.item, rev: 3, proof: { kind: 'claim', pr: null } }, 'missing');
    const view = preview_areas(batch({ ...lost, previous: 1 }, check(2), prior));
    assert.equal(view.total, 3);
    assert.equal(view.verified, 1);
    assert.equal(view.repeated, 0);
    assert.match(view.rows[0].trails.get(idea.id)!.entries[0].label, /Earlier version/);
});

test('root files stay distinct and a question with later checks comes before activity', () => {
    const plain = { ...check(1, ['guide']), group: null };
    const first = check(2, ['guide']);
    const second = check(3, ['guide', 'guide/steps']);
    const view = preview_areas(batch(plain, first, second));
    assert.deepEqual(
        view.rows.map((row) => row.path),
        ['./guide', 'guide/']
    );
    assert.deepEqual([...view.rows[0].trails.keys()], [idea.id, null]);
    assert.equal(view.rows[0].trails.get(null)!.entries[0].check, null);
    assert.equal(view.rows[1].trails.get(idea.id)!.entries[0].check, 2);
});
