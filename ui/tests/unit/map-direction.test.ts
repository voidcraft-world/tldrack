import assert from 'node:assert/strict';
import test, { type TestContext } from 'node:test';
import { DECISION_SECRET_HEADER } from '@tldrack/schemas/decision-secret.ts';
import { map_direction_reply_schema, map_direction_counts, type MapDirectionReply, type MapEntry } from '@tldrack/schemas/map-direction.ts';
import { map_features_reply_schema, map_preview_features_request_schema } from '@tldrack/schemas/map-features.ts';
import { set_bridge_origin } from '../../src/config/bridge-origin.ts';
import { MapFailure } from '../../src/project-map/client.ts';
import {
    accept_features,
    cell_entries,
    depth_strip,
    direction_rows,
    evidence_groups,
    feature_names,
    load_direction,
    load_features,
    more_history,
    preview_features,
} from '../../src/project-map/direction.ts';
import direction from '../../../schemas/tests/fixtures/map-direction.json' with { type: 'json' };
import features from '../../../schemas/tests/fixtures/map-features.json' with { type: 'json' };

set_bridge_origin('https://direction.test');
const page = map_direction_reply_schema.parse(direction.exchange[1].reply);
const project = page.project.id;
const signal = new AbortController().signal;
const index = new Map(page.entries.map((e) => [e.id, e]));
const [hull, sail] = page.features;

function serve(t: TestContext, ...answers: unknown[]) {
    const sent: Record<string, unknown>[] = [];
    const secret = 'e'.repeat(32);
    t.mock.method(globalThis, 'fetch', async (url: string, init: RequestInit) => {
        if (url.endsWith('/decision-secret')) return Response.json({ secret });
        const body = JSON.parse(String(init.body));
        sent.push(body);
        const operator = ['project_direction', 'feature_history', 'commit_features'].includes(body.op);
        assert.equal(new Headers(init.headers).get(DECISION_SECRET_HEADER), operator ? secret : null);
        return Response.json(answers.shift());
    });
    return sent;
}

// Same four decisions. Each takes a new question in one feature, or the next place on just one question.
function distribute(wide: boolean): MapDirectionReply {
    const empty = map_direction_reply_schema.parse(direction.exchange[0].reply);
    const entries: MapEntry[] = empty.features.map((feature, i) => ({
        ...page.entries[3],
        id: 'entry-' + String(i).padStart(12, '0'),
        features: [{ feature: wide ? feature.id : hull.id, by: 'path' }],
        questions: [{ ref: 'question-' + (wide ? i : 0), place: wide ? 1 : i + 1 }],
    }));
    const rows = empty.features.map((row) => {
        const held = entries.filter((e) => e.features[0].feature === row.id);
        return {
            ...row,
            mapped: true,
            touch: held.length ? 'new' : null,
            first_at: held[0]?.at ?? null,
            last_at: held.at(-1)?.at ?? null,
            current: { ...row.current, ...map_direction_counts(held), entries: held.map((e) => e.id) },
            own_and_below: { ...row.own_and_below, current: { ...row.own_and_below.current, ...map_direction_counts(held) } },
        };
    });
    return map_direction_reply_schema.parse({
        ...empty,
        entries,
        features: rows,
        questions: entries.slice(0, wide ? 4 : 1).map((e) => ({ ref: e.questions[0].ref, kind: 'decision', title: e.title })),
        totals: { ...empty.totals, current: map_direction_counts(entries) },
        breadth: { ...empty.breadth, current: wide ? 4 : 1, of: 4 },
    });
}

test('equal work spreads across four first touches or deepens one question three times', () => {
    const wide = distribute(true);
    const deep = distribute(false);
    assert.equal(wide.totals.current.decisions, deep.totals.current.decisions);
    assert.equal(wide.breadth.current, 4);
    assert.equal(wide.totals.current.further, 0);
    assert.equal(deep.breadth.current, 1);
    assert.equal(deep.totals.current.further, 3);
    assert.equal(direction_rows(wide, 'order', false).filter((row) => row.mark === 'First').length, 4);
    assert.equal(direction_rows({ ...deep, partial: true }, 'order', false)[0].mark, 'First known');
    const names = new Map(wide.questions.map((q) => [q.ref, q.title]));
    assert.equal(depth_strip(deep.entries, names)[0].sequence, 'decision 1 → decision 2 → decision 3 → decision 4');
    assert.deepEqual(
        depth_strip(wide.entries, names).map((trail) => trail.sequence),
        Array(4).fill('decision 1')
    );
});

test('a selected period has only its contributors, even after sorting shared entries or showing unassigned alone', () => {
    const rows = direction_rows(page, 'name', false);
    const wind = rows.find((r) => r.id === sail.id)!;
    const current = cell_entries(wind, 'current', index);
    assert.deepEqual(
        current.map((e) => e.id),
        sail.current.entries
    );
    assert.deepEqual(
        cell_entries(wind, 'prior', index).map((e) => e.id),
        sail.prior.entries
    );
    assert.equal(cell_entries(wind, 'both', index).length, 6);
    assert.deepEqual(
        cell_entries(wind, 'depth', index).map((e) => e.kind),
        ['experiment', 'experiment', 'decision', 'verification']
    );
    const groups = evidence_groups(current, page.questions);
    assert.equal(groups['Verified changes'].length, 1);
    assert.equal(groups.Reviews.length, 1);
    assert.equal(groups['Plans & steps'].length > 0, true);
    assert.deepEqual(groups['Last activity'], [current.at(-1)]);
    assert.equal(direction_rows(page, 'recent', false)[0].id, sail.id);
    const only = direction_rows(page, 'name', true);
    assert.equal(only.length, 1);
    assert.deepEqual(cell_entries(only[0], 'current', index), [page.entries.at(-1)]);
    assert.equal(rows.find((row) => row.name === 'Flag')?.mark, 'Outside scope');
    assert.equal(rows.find((row) => row.name === 'Flags')?.current.unproven_merges, 1);
    assert.equal(page.breadth.unproven_only.current, 1);
});

test('no merge index is unknown everywhere and cannot become a quiet feature', async (t) => {
    const none = structuredClone(page);
    for (const row of [...none.features, ...none.features.map((each) => each.own_and_below), none.unassigned]) row.current.unproven_merges = null;
    none.breadth.unproven_only.current = null;
    serve(t, none, page, page);
    const result = await load_direction(project, 14, signal);
    assert.equal(result.breadth.unproven_only.current, null);
    assert.ok(direction_rows(result, 'order', false).every((row) => row.current.unproven_merges === null));
    await assert.rejects(load_direction(project, 7, signal), MapFailure);
    await assert.rejects(load_direction('prj-000000000001', 14, signal), MapFailure);
});

test('history pins feature, version, revision, coverage and cutoff, refuses repeats and excludes unproven from verified', async (t) => {
    const [, , , , first, next, loose] = direction.exchange;
    const sent = serve(t, first.reply, next.reply, next.reply, loose.reply, loose.reply, { ...loose.reply, rev: 1 });
    const initial = await more_history(page, hull.id, signal);
    const all = await more_history(page, hull.id, signal, initial);
    assert.equal(all.entries.length, 6);
    assert.equal(sent[1].after, initial.next_after);
    assert.equal(sent[1].cutoff, page.cutoff);
    assert.equal(sent[1].version, page.version);
    assert.equal(evidence_groups(all.entries, all.questions)['Verified changes'].length, 2);
    await assert.rejects(more_history(page, hull.id, signal, all), MapFailure);
    await assert.rejects(more_history(page, hull.id, signal), MapFailure);
    assert.equal((await more_history(page, null, signal)).entries.length, 1);
    await assert.rejects(more_history(page, null, signal), { code: 'stale_rev' });
});

const { features: split, overrides, if_version } = map_preview_features_request_schema.parse(features.exchange[4].request);
const proposal = { project, features: split, overrides, if_version };

test('preview pages for a split have no write, acceptance reuses the reviewed list and press', async (t) => {
    const sent = serve(t, ...[5, 6, 7, 7].map((i) => features.exchange[i].reply));
    const first = await preview_features(proposal, signal);
    const all = await preview_features(proposal, signal, first);
    assert.equal(all.affected.length, 3);
    assert.equal(feature_names(all.affected[0].before, all.removed), 'Unassigned');
    assert.equal(feature_names(all.affected[0].after, all.features), 'Sails');
    assert.equal(sent[1].before, first.next_before);
    assert.equal(sent[1].rev, first.rev);
    assert.deepEqual(
        sent.map((r) => r.op),
        ['preview_features', 'preview_features']
    );
    for (let i = 0; i < 2; i++) assert.equal(await accept_features(proposal, 'same-press', signal), 2);
    assert.deepEqual(sent[2], { op: 'commit_features', ...proposal, press: 'same-press' });
    assert.deepEqual(sent[2], sent[3]);
});

test('refuse a different project, rules that changed and invalid patterns before accepting anything', async (t) => {
    const list = features.exchange[8].reply;
    const sent = serve(t, list, list, features.exchange[1].reply, features.exchange[2].reply);
    assert.equal((await load_features(project, 2, signal)).features[0].name, 'Till');
    await assert.rejects(load_features(project, 1, signal), MapFailure);
    await assert.rejects(preview_features(proposal, signal), MapFailure);
    await assert.rejects(accept_features(proposal, 'some-press', signal), MapFailure);
    await assert.rejects(
        preview_features({ ...proposal, features: [{ id: 'new-1', name: 'Outside', globs: ['../*'] }], overrides: [] }, signal),
        MapFailure
    );
    assert.equal(sent.length, 4);
});

test('the page takes a list with parents, its preview and its receipt', async (t) => {
    const step = (note: string) => features.exchange.find((one) => one.note === note)!;
    const [tried, saved] = [step('The list as a tree, under a feature that is new'), step('The tree is accepted')];
    const tree = map_preview_features_request_schema.parse(tried.request);
    const flat = map_features_reply_schema.parse(step('The flat list from before the tree').reply);
    const [top, under] = flat.features;
    serve(t, tried.reply, saved.reply, { ...flat, version: 3, latest: 3, features: [top, { ...under, parent: top.id }], overrides: [] });
    const asked = { project, features: tree.features, overrides: tree.overrides, if_version: tree.if_version };
    assert.equal((await preview_features(asked, signal)).features[2].parent, 'new-1');
    assert.equal(await accept_features(asked, 'press-tree', signal), 3);
    assert.equal((await load_features(project, 3, signal)).features[1].parent, top.id);
});
