import assert from 'node:assert/strict';
import test, { type TestContext } from 'node:test';
import { DECISION_SECRET_HEADER } from '@tldrack/schemas/decision-secret.ts';
import { MAP_PAGE_MAX, map_runs_reply_schema, map_select_reply_schema } from '@tldrack/schemas/project-map.ts';
import fixture from '../../../schemas/tests/fixtures/project-map.json' with { type: 'json' };
import { set_bridge_origin } from '../../src/config/bridge-origin.ts';
import { map_call, MapFailure } from '../../src/project-map/client.ts';
import { record_words } from '../../src/project-map/record-words.ts';
import type { MapAddress } from '../../src/project-map/address.ts';
import { load_map, map_navigation, timeline_selection } from '../../src/project-map/selection.ts';
import { read_source, revision_status, select_result } from '../../src/project-map/evidence.ts';

set_bridge_origin('https://bridge.test');
const exchange = fixture.exchange.filter(({ status }) => status === 200);
const runs = map_runs_reply_schema.parse(exchange.find(({ request }) => request.op === 'runs')!.reply);
const [first, second] = exchange
    .filter(({ request }) => request.op === 'select' && request.ref === runs.runs[0].source)
    .map(({ reply }) => map_select_reply_schema.parse(reply));
const { project } = first;
const report = first.records.find((item) => item.kind === 'result' && item.proof.kind === 'report')!;
const merge = first.records.find((item) => item.kind === 'result' && item.proof.kind === 'merge')!;
const source = first.sources.find((entry) => entry.locator.kind === 'report')!;
const signal = new AbortController().signal;

function serve(t: TestContext, ...replies: Response[]) {
    const calls: RequestInit[] = [];
    t.mock.method(globalThis, 'fetch', async (_url: string, init: RequestInit) => {
        calls.push(init);
        return replies.shift()!;
    });
    return calls;
}

test('a bridge restart renews the decision secret once for enrollment and never sends it on reads', async (t) => {
    const old = 'a'.repeat(32);
    const fresh = 'b'.repeat(32);
    const repository = 'paper-01234567';
    const saved = { ...project, kind: 'project', enabled: true, rev: 1, repository, standing: null, enrolled_at: 1 };
    const calls = serve(
        t,
        Response.json({ secret: old }),
        new Response(null, { status: 403 }),
        Response.json({ secret: fresh }),
        Response.json({ ok: true, project: saved }),
        Response.json({ projects: [project] })
    );
    assert.deepEqual((await map_call({ op: 'enroll', repository, label: project.label, anew: false }, signal)).project, saved);
    await map_call({ op: 'projects' }, signal);
    assert.deepEqual(
        calls.map(({ headers }) => new Headers(headers).get(DECISION_SECRET_HEADER)),
        [null, old, null, fresh, null]
    );
    assert.equal(calls[1].body, calls[3].body);
});

test('a late picker cannot start a run read and an unknown project never falls back to the first', async (t) => {
    const controller = new AbortController();
    const calls = serve(t, Response.json({ projects: [project] }), Response.json({ projects: [] }));
    const pending = load_map(first.selection, controller.signal);
    controller.abort();
    await assert.rejects(pending, { name: 'AbortError' });
    await assert.rejects(load_map(first.selection, signal), { code: 'unknown_project' });
    assert.equal(calls.length, 2);
});

test('comparison links request only the ordinary selection and skip the run index', async (t) => {
    const selection = { project: project.id, ref: report.id, known_at: null };
    const calls = serve(t, Response.json({ projects: [project] }), Response.json({ ...first, selection, next_before: null }));
    const view = await load_map({ ...selection, reading: true }, signal);
    assert.equal(view.record?.id, report.id);
    assert.deepEqual(view.runs, []);
    assert.deepEqual(JSON.parse(String(calls[1].body)), { op: 'select', ...selection, limit: MAP_PAGE_MAX });
});

test('an older card keeps the requested time and the first revision through pagination', async (t) => {
    const selection = { project: project.id, ref: second.records[0].id, known_at: first.read_at };
    const calls = serve(
        t,
        Response.json({ projects: [project] }),
        Response.json(runs),
        Response.json({ ...first, selection, absent: [{ id: selection.ref, state: 'elsewhere', reason: null }] }),
        Response.json({ ...second, selection })
    );
    const view = await load_map(selection, signal);
    assert.equal(view.record?.id, selection.ref);
    assert.equal(view.runs[1].record, null);
    assert.ok(view.more);
    const request = JSON.parse(String(calls[2].body));
    assert.equal(request.rev, undefined);
    assert.equal(request.known_at, selection.known_at);
    assert.deepEqual(JSON.parse(String(calls[3].body)), { ...request, rev: first.rev, before: first.next_before });
});

test('a contrary claim stays beside its report, a plan is context, a changed file is stale', () => {
    const card = select_result(report, first);
    assert.equal(card.conflicts[0].label, 'Conflict');
    assert.equal(card.conflicts[0].other?.kind, 'result');
    const file = card.sources.find(({ source }) => source?.locator.kind === 'file')!.source!;
    assert.match(revision_status(file), /Stale/);
    const change = select_result(merge, first);
    assert.equal(change.next[0].other?.kind, 'idea');
    const plan = change.sources.find(({ plan }) => plan)!.source!;
    assert.match(revision_status(plan, { ...plan, coverage: { state: 'missing', reason: 'removed' } }), /missing · removed/);
    assert.match(revision_status(plan), /unconfirmed/);
});

test('bad replies and wrong source identities cannot supply text or an empty project', async (t) => {
    const untrusted = 'untrusted wording';
    const calls = serve(
        t,
        Response.json({ projects: [], unknown: untrusted }),
        Response.json({ error: untrusted }, { status: 500 }),
        Response.json({ ok: false, code: 'unplaced', reason: 'moved', error: untrusted }, { status: 409 }),
        Response.json({
            project,
            source: { ...source, locator: { ...source.locator, step: 'S9' } },
            excerpt: { text: untrusted, cut: false },
        })
    );
    for (const code of ['fault', 'fault', 'unplaced']) {
        await assert.rejects(
            map_call({ op: 'projects' }, signal),
            (error) => error instanceof MapFailure && error.code === code && !error.message.includes(untrusted)
        );
    }
    await assert.rejects(read_source(project.id, source.id, source, signal), { code: 'unknown_ref' });
    await assert.rejects(map_call({ op: 'source', project: project.id, source: 'invalid' }, signal), { code: 'invalid' });
    assert.equal(calls.length, 4);
});

test('a checked source can return a new revision without replacing the citation', async (t) => {
    const excerpt = { text: 'A second measurement', cut: false };
    const current = { ...source, latest: 'sha256:' + 'a'.repeat(64) };
    serve(t, Response.json({ project, source: current, excerpt }));
    const checked = await read_source(project.id, source.id, source, signal);
    assert.deepEqual(checked.excerpt, excerpt);
    assert.match(revision_status(source, checked.source), /Stale/);
    assert.equal(revision_status(source), '');
});

test('an operator refusal at the secret endpoint sends no map request', async (t) => {
    set_bridge_origin('https://refused.test');
    t.after(() => set_bridge_origin('https://bridge.test'));
    const calls = serve(t, new Response(null, { status: 403 }));
    await assert.rejects(map_call({ op: 'enrolled' }, signal), { code: 'not_operator' });
    assert.equal(calls.length, 1);
    assert.equal(calls[0].body, undefined);
});

test('an idea cites its origin even when the pinned result is its only other evidence', () => {
    const idea = first.records.find((record) => record.kind === 'idea')!;
    if (idea.kind !== 'idea') throw new Error('expected an idea');
    assert.equal(record_words({ ...idea, state: 'proposed' }), 'idea · Draft');
    assert.equal(record_words(report), 'report');
    assert.equal(record_words(merge), 'merge');
    const card = select_result({ ...idea, origin: source.id, evidence: [report.id] }, first);
    assert.deepEqual(card.sources.map(({ id }) => id), [report.id, source.id]);
});

function panel_stack() {
    const entries: unknown[] = [];
    return {
        entries,
        get state() { return entries.at(-1); },
        pushState(state: unknown) { entries.push(structuredClone(state)); },
        replaceState(state: unknown) { entries[entries.length - 1] = structuredClone(state); },
        back() { entries.pop(); },
    };
}

test('one project history restores the exact cell, cutoff, decision and links, never in a restricted view', () => {
    const stack = panel_stack();
    const overview = { project: project.id, ref: null, known_at: null };
    let address: MapAddress = overview;
    const nav = map_navigation(() => address, stack);
    const cell = { id: 'feature-000000000001', days: 7, column: 'prior' } as const;
    nav.select_cell({ ...cell, column: 'current' });
    nav.select_cell(cell);
    nav.select_feature(cell.id);
    nav.scrub({ feature: null, cutoff: 42, known_only: true });
    nav.show_goal();
    nav.show_goal('goal-000000000001');
    nav.compare_checks(true);
    nav.show_goal('goal-000000000002');
    nav.reset();
    nav.restore();
    assert.equal(nav.goal.value, 'goal-000000000002');
    assert.ok(nav.comparing.value);
    stack.back();
    nav.restore();
    assert.equal(nav.goal.value, undefined);
    assert.equal(nav.comparing.value, false);
    assert.equal(nav.timeline.value?.cutoff, 42);
    assert.deepEqual(nav.cell.value, cell);
    nav.select_decision(report.id, null);
    nav.select_decision(report.id, null, source.id);
    assert.equal(nav.timeline.value?.citation, source.id);
    stack.back();
    nav.restore();
    assert.deepEqual(timeline_selection(project.id, null, nav.timeline.value), {
        op: 'timeline_at', project: project.id, ref: report.id, file: null, cutoff: 42, feature: null, known_at: 42,
    });
    stack.back();
    nav.restore();
    assert.equal(nav.timeline.value?.ref, null);
    assert.equal(nav.timeline.value?.cutoff, 42);
    for (const restricted of [
        { ...overview, project: 'prj-0000000000ff' }, { ...overview, pilot: true }, { ...overview, ref: report.id, reading: true },
    ]) {
        address = restricted;
        nav.restore();
        if (address.reading || address.pilot) {
            nav.select_feature(null);
            nav.show_goal();
            assert.equal(nav.goal.value, undefined);
        }
        assert.equal(nav.timeline.value, undefined);
        assert.equal(nav.cell.value, undefined);
    }
    address = overview;
    stack.back();
    nav.restore();
    assert.deepEqual(nav.cell.value, cell);
    nav.select_cell();
    nav.restore();
    assert.deepEqual(stack.entries, []);
    address = { ...overview, ref: report.id };
    nav.inspect_link();
    nav.reset();
    nav.restore();
    assert.equal(nav.inspecting.value, true);
    nav.inspect_link();
    nav.restore();
    assert.equal(nav.inspecting.value, false);
});

test('scene picks reuse the grid cell and timeline read, never push duplicate entries or carry evidence', () => {
    const stack = panel_stack();
    const nav = map_navigation(() => ({ project: project.id, ref: null, known_at: null }), stack);
    const pick = { feature: 'feature-000000000001', entry: 'entry-000000000001' };
    nav.pick_scene(pick, 7);
    const cell = nav.cell.value;
    nav.pick_scene({ ...pick }, 7);
    assert.equal(stack.entries.length, 1);
    assert.deepEqual(cell, { id: pick.feature, days: 7, column: 'both' });
    nav.select_feature(pick.feature);
    assert.deepEqual(nav.scene.value, pick);
    nav.scrub({ feature: pick.feature, cutoff: 42, known_only: false });
    const read = nav.timeline.value;
    nav.pick_scene(pick, 7);
    assert.equal(nav.timeline.value, read);
    nav.pick_scene({ feature: 'feature-000000000002' }, 7);
    assert.equal(nav.timeline.value?.cutoff, 42);
    assert.equal(stack.entries.length, 2);
    nav.reset();
    nav.restore();
    assert.equal(nav.scene.value?.feature, 'feature-000000000002');
    nav.focus_tree();
    assert.equal(nav.scene.value, undefined);
    nav.select_cell();
    assert.equal(nav.cell.value, undefined);
    assert.equal(nav.timeline.value?.cutoff, 42);
    stack.back();
    nav.restore();
    assert.equal(nav.timeline.value?.cutoff, 42);
    stack.back();
    nav.restore();
    assert.deepEqual(nav.scene.value, pick);
    const detail = map_navigation(() => ({ project: project.id, ref: report.id, known_at: null }), {
        state: null,
        back: assert.fail,
        pushState: () => assert.fail(),
        replaceState: (state) => assert.deepEqual(state.panels.scene, pick),
    });
    detail.pick_scene(pick, 7);
    assert.equal(detail.cell.value, undefined);
});

test('a grid pick keeps the timeline date and Back restores the previous feature at that date', () => {
    const stack = panel_stack();
    const nav = map_navigation(() => ({ project: project.id, ref: null, known_at: null }), stack);
    const cell = { id: 'feature-000000000001', days: 7, column: 'prior' } as const;
    nav.select_cell(cell);
    nav.select_feature(cell.id);
    nav.scrub({ feature: cell.id, cutoff: 42, known_only: true });
    const other = 'feature-000000000002';
    nav.select_cell({ ...cell, id: other });
    assert.equal(nav.timeline.value?.feature, other);
    assert.equal(nav.timeline.value?.cutoff, 42);
    assert.equal(nav.timeline.value?.known_only, true);
    stack.back();
    nav.restore();
    assert.deepEqual(nav.cell.value, cell);
    assert.equal(nav.timeline.value?.feature, cell.id);
    assert.equal(nav.timeline.value?.cutoff, 42);
});
