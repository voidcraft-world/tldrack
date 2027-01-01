import assert from 'node:assert/strict';
import test from 'node:test';
import { map_runs_reply_schema, map_select_reply_schema } from '@tldrack/schemas/project-map.ts';
import fixture from '../../../schemas/tests/fixtures/project-map.json' with { type: 'json' };
import { feature_switch_on } from '../../src/agent-rack/feature-switch.ts';
import { open_project_map, session_run, take_map_run } from '../../src/agent-rack/map-open.ts';
import { PROJECT_MAP_FEATURE } from '../../src/agent-rack/use-feature-switch.ts';
import { set_bridge_origin } from '../../src/config/bridge-origin.ts';
import { PICK_PROJECT } from '../../src/project-map/address.ts';
import { keep_shown_project, shown_project, load_rack_run } from '../../src/project-map/selection.ts';

const exchange = fixture.exchange.filter(({ status }) => status === 200);
const {
    project,
    runs: [match, other],
} = map_runs_reply_schema.parse(exchange.find(({ request }) => request.op === 'runs')!.reply);
const selection = { project: project.id, ref: match.record!.id, known_at: null };
const signal = new AbortController().signal;
set_bridge_origin('https://rack.test');

test('only an explicit on shows the launcher, and conflicting identities open the picker', () => {
    for (const body of [null, {}, { features: [] }, { features: [{ key: 'project_map', on: false }] }])
        assert.equal(feature_switch_on(body, PROJECT_MAP_FEATURE), false);
    assert.equal(feature_switch_on({ features: [{ key: 'project_map', on: true }] }, PROJECT_MAP_FEATURE), true);
    const lead = { run: match.run, open_decisions: 0 };
    const worker = { run: other.run, step: 'S2' };
    assert.equal(session_run({ lead }), match.run);
    assert.equal(session_run({ worker }), other.run);
    assert.equal(session_run({ lead, worker }), null);
    assert.equal(session_run(null), null);
    const ended = { run: null, last_run: match.run, open_decisions: 0 };
    assert.equal(session_run({ lead: ended }), match.run, 'a run that ended, from its lead');
    assert.equal(session_run({ lead: { ...ended, run: other.run } }), other.run, 'the open run first');
    assert.equal(session_run({ lead: { run: null, open_decisions: 0 } }), null, 'a lead that never led');
});

test('a press transfers just one run to the named window, and a blocked popup keeps focus', (t) => {
    const location = new URL('https://rack.test/sub/index.html?private=1#pane');
    const storage = new Map<string, string>();
    const sessionStorage = {
        setItem: storage.set.bind(storage),
        getItem: (key: string) => storage.get(key) ?? null,
        removeItem: storage.delete.bind(storage),
    };
    const popup = { sessionStorage, location, focus: t.mock.fn() };
    const open = t.mock.fn((): typeof popup | null => popup);
    const focus = t.mock.fn();
    const event = { currentTarget: { focus } } as unknown as MouseEvent;
    for (const [key, value] of Object.entries({ window: { location, open }, sessionStorage })) {
        const before = Object.getOwnPropertyDescriptor(globalThis, key);
        Object.defineProperty(globalThis, key, { configurable: true, value });
        t.after(() => {
            if (before) Object.defineProperty(globalThis, key, before);
            else Reflect.deleteProperty(globalThis, key);
        });
    }
    assert.ok(open_project_map(event, match.run));
    assert.deepEqual(open.mock.calls[0].arguments, ['https://rack.test/sub/map.html', 'tldrack-project-map']);
    assert.equal(take_map_run(), match.run);
    assert.equal(take_map_run(), null);
    assert.ok(open_project_map(event, other.run));
    assert.ok(open_project_map(event, 'a path or title'));
    assert.equal(take_map_run(), null);
    assert.equal(focus.mock.callCount(), 0);
    keep_shown_project(project.id);
    assert.equal(shown_project(), project.id);
    keep_shown_project(null);
    assert.equal(shown_project(), null);
    Object.defineProperty(globalThis, 'sessionStorage', { configurable: true, get() { throw new Error('storage blocked'); } });
    keep_shown_project(project.id);
    assert.equal(shown_project(), null);
    assert.equal(take_map_run(), null);
    open.mock.mockImplementation(() => null);
    assert.equal(open_project_map(event, match.run), false);
    assert.equal(focus.mock.callCount(), 1);
    open.mock.mockImplementation(() => { throw new Error('window inaccessible'); });
    assert.equal(open_project_map(event, match.run), false);
    assert.equal(focus.mock.callCount(), 2);
});

test('only the destination reads runs, staying within the chosen project through pagination', async (t) => {
    const projects = [project, { ...project, id: 'prj-aaaaaaaaaaaa' }];
    const pages = exchange
        .filter(({ request }) => request.op === 'select' && request.ref === match.source)
        .map(({ reply }) => ({ ...map_select_reply_schema.parse(reply), selection }));
    pages[1].absent.push({ id: selection.ref, state: 'elsewhere', reason: null });
    const replies = [
        { projects },
        { projects },
        { project, runs: [other], next_before: other.source },
        { project, runs: [match], next_before: null },
        ...pages,
    ];
    const requests: object[] = [];
    t.mock.method(globalThis, 'fetch', async (_url: string, init: RequestInit) => {
        requests.push(JSON.parse(String(init.body)));
        return Response.json(replies.shift());
    });
    assert.equal((await load_rack_run(null, match.run, signal)).landing, 'choose');
    assert.deepEqual(requests, [{ op: 'projects' }]);
    const view = await load_rack_run(project.id, match.run, signal);
    assert.deepEqual(view.selection, selection);
    assert.equal(view.record?.id, match.record!.id);
    assert.equal(view.pages, 2);
    assert.deepEqual(requests.slice(2, 4), [
        { op: 'runs', project: project.id },
        { op: 'runs', project: project.id, before: other.source },
    ]);
    assert.equal(replies.length, 0);
});

test('missing, ambiguous and result-free runs never substitute the newest record', async (t) => {
    const replies = [
        { projects: [project] },
        { project, runs: [match], next_before: null },
        { projects: [project] },
        { project, runs: [match, { ...other, run: match.run }], next_before: null },
        { projects: [project] },
        { project, runs: [match, other], next_before: null },
    ];
    t.mock.method(globalThis, 'fetch', async () => Response.json(replies.shift()));
    const missing = await load_rack_run(null, other.run, signal);
    assert.equal(missing.landing, 'missing');
    assert.deepEqual(missing.selection, PICK_PROJECT);
    assert.deepEqual(missing.searched, project);
    assert.equal((await load_rack_run(null, match.run, signal)).landing, 'ambiguous');
    const unresolved = await load_rack_run(null, other.run, signal);
    assert.deepEqual(unresolved.runs, [match, other]);
    assert.equal(unresolved.record, null);
    assert.equal(unresolved.selection.project, project.id);
});

test('a project removed while choosing cannot fall back to the remaining one', async (t) => {
    const fetch = t.mock.method(globalThis, 'fetch', async () => Response.json({ projects: [project] }));
    await assert.rejects(load_rack_run('prj-aaaaaaaaaaaa', match.run, signal), { code: 'unknown_project' });
    assert.equal(fetch.mock.callCount(), 1);
});

test('with several projects a press keeps the one already shown only when it holds the run', async (t) => {
    const elsewhere = { ...project, id: 'prj-aaaaaaaaaaaa' };
    const projects = [elsewhere, project];
    const ask = async (shown: string | null, rows: object[], run: string) => {
        const requests: { op: string; project?: string }[] = [];
        t.mock.method(globalThis, 'fetch', async (_url: string, init: RequestInit) => {
            const request = JSON.parse(String(init.body));
            requests.push(request);
            return Response.json(request.op === 'projects' ? { projects } : { project, runs: rows, next_before: null });
        });
        const view = await load_rack_run(null, run, signal, shown);
        return { view, searched: requests.flatMap((request) => request.project ?? []) };
    };
    const kept = await ask(project.id, [match, other], other.run);
    assert.equal(kept.view.selection.project, project.id);
    assert.equal(kept.view.landing, undefined);
    assert.deepEqual(kept.searched, [project.id], 'no other project is read');
    for (const rows of [[match], [other, { ...match, run: other.run }]]) {
        const { view, searched } = await ask(project.id, rows, other.run);
        assert.equal(view.landing, 'choose');
        assert.deepEqual(view.selection, PICK_PROJECT);
        assert.deepEqual(searched, [project.id]);
    }
    for (const shown of [null, 'prj-bbbbbbbbbbbb']) {
        const { view, searched } = await ask(shown, [match], match.run);
        assert.equal(view.landing, 'choose', 'a project that is off, or none, is never guessed at');
        assert.deepEqual(searched, []);
    }
});
