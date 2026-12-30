import test, { describe } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';

import { PLAN_ASK_ABOUT_MAX } from '@tldrack/schemas/plan.ts';

import { read_feature_switch } from '../../src/agent-rack/feature-switch.ts';
import { SCRIPT_RUNNER_FEATURE } from '../../src/agent-rack/launch-fork.ts';
import { parse_lead_launch_request, post_lead_launch } from '../../src/agent-rack/lead-client.ts';
import { post_plan_ask, post_plan_forget, type SyncedPlan } from '../../src/agent-rack/plan-client.ts';
import { parse_plan_list, type PlanListRow } from '../../src/agent-rack/plan-reads.ts';
import * as pages from '../../src/config/pages.ts';
import {
    NEW_SESSION,
    about_room,
    ago,
    ask_request,
    ask_targets,
    directory_label,
    initial_directory,
    initial_target,
    lead_plan_request,
    matching_directories,
    matching_plans,
    offers_lead_runner,
    place_of,
    plan_directories,
    plan_tiles,
    run_as_options,
    session_label,
    type PlanSessionRow,
    type RunAsProfile,
} from '../../src/plans/plans-model.ts';
import type { PlanBody } from '../../src/plans/plan-library.ts';
import type { LeadRun, LeadStep } from '@tldrack/schemas/lead.ts';
import type { Plan } from '@tldrack/schemas/plan.ts';

const BASE = (JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/plan-vectors.json', import.meta.url), 'utf8')) as { base: Plan }).base;
const NOW = 1_764_300_000;
const L1 = '11111111-1111-4111-8111-111111111111';

function synced(key: string, path: string, more: Partial<SyncedPlan> = {}): SyncedPlan {
    return {
        key, path, synced_at: NOW - 3 * 3600, followers: [], has_page: true, plan: structuredClone(BASE),
        view: {
            wave: { '1.1': 1, '1.2': 2, '2.1': 2, '2.2': 3 },
            status: { '1.1': 'done', '1.2': 'doing', '2.1': 'ready', '2.2': 'waiting' },
            progress: { done: 1, doing: 1, ready: 1, waiting: 1, dropped: 0, owed: 4 },
        },
        ...more,
    };
}

/** The light list's rows for these plans. */
function rows(...plans: SyncedPlan[]): PlanListRow[] {
    const read = parse_plan_list({ plans });
    assert.ok(read?.kind === 'full' && read.plans.length === plans.length);
    return read.plans;
}

function finished(key: string, path: string): SyncedPlan {
    const plan = synced(key, path, { synced_at: NOW - 9 * 86_400 });
    plan.view.status = { '1.1': 'done', '1.2': 'done', '2.1': 'done', '2.2': 'dropped' };
    plan.view.progress = { done: 3, doing: 0, ready: 0, waiting: 0, dropped: 1, owed: 3 };
    return plan;
}

function step(step_id: string, more: Partial<LeadStep> = {}): LeadStep {
    return {
        step_id, title: step_id, kind: 'change', lane: 'claude', state: 'working', parked: false, worker_session: null,
        worker_live: false, profile: null, branch: null, pr_url: null, ci: null, ...more,
    };
}

function run(key: string | null, more: Partial<LeadRun> = {}): LeadRun {
    return {
        id: 'R7', title: 'Wave 2', state: 'open', lead_session: 'lead-1', lead_live: true, profile: null, plan_path: '/p',
        plan_key: key, created_at: 0, steps: [], decisions: [], ...more,
    };
}

const A = 'aaaaaaaaaaaaaaaa';
const B = 'bbbbbbbbbbbbbbbb';
const SESSIONS: PlanSessionRow[] = [
    { session: 'lead-1', state: 'free', lead: { run: 'R7' } },
    { session: 'wt-r7-s2', state: 'busy', worker: { run: 'R7', step: 'S2' } },
    { session: 'vc-3', state: 'free', auto_name: 'docs-voice', lineage: { id: L1 } },
    { session: 'vc-9', state: 'unknown' },
];

describe('the PLANS page', () => {
    test('lists every plan, what is running apart from what is finished', () => {
        const plans = rows(synced(A, '/work/app/docs/plans/load.html'), finished(B, '/work/app/docs/plans/old.html'));
        const tiles = plan_tiles(plans, null, [], NOW);
        assert.deepEqual(tiles.running.map((tile) => tile.file), ['load.html']);
        assert.deepEqual(tiles.finished.map((tile) => tile.file), ['old.html']);
        const [tile] = tiles.running;
        assert.deepEqual([tile!.folder, tile!.pushed, tile!.card.done, tile!.card.owed], ['docs/plans', '3 h ago', 1, 4]);
        assert.deepEqual([tile!.moving, tiles.finished[0]!.moving], ['1 doing · 1 ready', '']);
        assert.equal(tiles.finished[0]!.pushed, '9 d ago');
    });

    test('a plan the operator marked complete is finished whatever its steps say, until it is reopened', () => {
        const groups = (completed_at: number | null) => {
            const tiles = plan_tiles(rows(synced(A, '/work/a.html', { completed_at }), { ...finished(B, '/work/b.html'), completed_at: null }), null, [], NOW);
            return [tiles.running.map((tile) => tile.file), tiles.finished.map((tile) => tile.file)];
        };
        assert.deepEqual(groups(NOW), [[], ['a.html', 'b.html']]);
        assert.deepEqual(groups(null), [['a.html'], ['b.html']]);
    });

    test('matches part of a title or any path segment without changing the original order', () => {
        const first = synced(A, '/work/first/docs/plans/load.html');
        const second = synced(B, '/work/second/docs/plans/load.html');
        second.plan.title = 'Render overview';
        const { running } = plan_tiles(rows(first, second), null, [], NOW);
        assert.deepEqual(matching_plans(running, '  OVERview '), [running[1]]);
        assert.deepEqual(matching_plans(running, 'FIRST/docs'), [running[0]]);
        assert.deepEqual(matching_plans(running, 'load.html'), running);
        assert.deepEqual(matching_plans(running, ' '), running);
        assert.deepEqual(matching_plans(running, 'absent'), []);
        assert.equal(running.length, 2);
    });

    test('groups plans by the directory the bridge names, a worktree\'s plan with its repository\'s', () => {
        const plans = rows(
            synced(A, '/work/web/docs/plans/new.html', { directory: '/work/web' }),
            { ...finished('cccccccccccccccc', '/work/api/docs/plans/old.html'), directory: '/work/api' },
            synced(B, '/trees/web/feat/docs/plans/side.html', { directory: '/work/web' }),
            synced('dddddddddddddddd', '/work/zoo/docs/plans/zoo.html', { directory: '/work/zoo' }),
        );
        const groups = plan_directories(plan_tiles(plans, null, [], NOW));
        // What is running comes first, then the name; inside a group the newest push stays first.
        assert.deepEqual(groups.map((group) => group.label), ['web', 'zoo', 'api']);
        assert.deepEqual(groups[0]!.running.map((tile) => tile.file), ['new.html', 'side.html']);
        assert.deepEqual([groups[2]!.running.length, groups[2]!.finished.length], [0, 1]);
        // A search keeps only the groups that hold a match, and finds a worktree's plan by its directory.
        const found = matching_directories(groups, '/work/web');
        assert.deepEqual(found.map((group) => [group.label, group.running.length]), [['web', 2]]);
        assert.deepEqual(matching_directories(groups, ''), groups);
        assert.deepEqual(matching_directories(groups, 'absent'), []);
    });

    test('two directories of one name are told apart, and an older bridge groups by the file\'s folder', () => {
        const of = (...directories: string[]): string[] =>
            plan_directories(
                plan_tiles(rows(...directories.map((directory, at) => synced(String(at).repeat(16), `${directory}/p.html`))), null, [], NOW)
            ).map((group) => `${group.label} ${group.path}`);
        assert.deepEqual(of('/a/web/app', '/a/api/app', '/a/tools'), ['api/app /a/api/app', 'tools /a/tools', 'web/app /a/web/app']);
        assert.deepEqual(of('/app', '/x/app'), ['/app /app', 'x/app /x/app']);
        assert.deepEqual(of(''), ['/ /']);
    });

    test('names who is on a plan: the run\'s lead and live workers, then whoever follows it', () => {
        const plans = rows(synced(A, '/work/app/docs/plans/load.html', { followers: [L1, 'gone-lineage'] }));
        const steps = [step('S2', { worker_session: 'wt-r7-s2', worker_live: true }), step('S3', { worker_session: 'wt-r7-s3', worker_live: false })];
        const [tile] = plan_tiles(plans, { runs: [run(A, { steps })] }, SESSIONS, NOW).running;
        assert.deepEqual(tile!.on_it, ['lead-1', 'wt-r7-s2', 'vc-3']);
        assert.equal(tile!.run?.id, 'R7');
        assert.equal(tile!.card.run?.id, 'R7');
    });

    test('an ended run, or a run on another plan, leaves START COORDINATOR open', () => {
        const plans = rows(synced(A, '/work/app/docs/plans/load.html'));
        assert.equal(plan_tiles(plans, { runs: [run(A, { state: 'ended' })] }, SESSIONS, NOW).running[0]!.run, null);
        assert.equal(plan_tiles(plans, { runs: [run(B)] }, SESSIONS, NOW).running[0]!.run, null);
    });

    test('a tile has no step until its plan is opened, then the whole card, and its row again when the steps did not load', () => {
        const [first, second] = [synced(A, '/work/load.html'), synced(B, '/work/other.html')];
        const tiles_of = (state: PlanBody['state'], plan: SyncedPlan | null = first) =>
            plan_tiles(rows(first, second), { runs: [run(A)] }, SESSIONS, NOW, new Map([[A, { plan, revision: 'r', state }]])).running;
        const [open, closed] = tiles_of('current');
        assert.deepEqual([open!.card.kind, closed!.card.kind], ['plan', 'unread']);
        assert.ok(open!.card.kind === 'plan' && open!.card.steps.length === BASE.steps.length);
        assert.deepEqual([closed!.card.title, closed!.card.done, closed!.card.owed], [BASE.title, 1, 4]);
        // The older steps stay while the newer are read, and go when that read fails: the list has said they are old.
        const cards = [tiles_of('reading'), tiles_of('reading', null), tiles_of('failed')].map(([tile]) => tile!.card);
        assert.deepEqual(cards.map((card) => (card.kind === 'unread' ? card.failed : card.kind)), ['plan', false, true]);
        assert.equal(cards[2]!.run?.id, 'R7');
    });

    test('with nothing mirrored there is nothing to list', () => {
        assert.deepEqual(plan_tiles(null, null, SESSIONS, NOW), { running: [], finished: [] });
    });

    test('a request can go to any live session but a worker, and a lead is marked', () => {
        assert.deepEqual(ask_targets(SESSIONS), [
            { session: 'vc-3', label: 'docs-voice (vc-3)', lead: false },
            { session: 'lead-1', label: 'lead-1', lead: true },
        ]);
        assert.equal(session_label({ session: 'vc-1' }), 'vc-1');
    });

    test('the picker starts on a new session unless the last pick is still on offer', () => {
        const targets = ask_targets(SESSIONS);
        assert.equal(initial_target(null, targets), NEW_SESSION);
        assert.equal(initial_target('vc-3', targets), 'vc-3');
        assert.equal(initial_target('vc-9', targets), NEW_SESSION);
        assert.equal(initial_target(NEW_SESSION, targets), NEW_SESSION);
        assert.ok(!/^[A-Za-z0-9_-]+$/.test(NEW_SESSION), 'no tmux session name can be the new-session value');
    });

    test('a press asks for a new session in a directory, or names a live one, never both', () => {
        assert.deepEqual(ask_request('new', '  a faster load ', NEW_SESSION, '/work/app'), { kind: 'new', about: 'a faster load', new_session: { cwd: '/work/app' } });
        assert.deepEqual(ask_request('import', 'docs/old.md', NEW_SESSION, null), { kind: 'import', path: 'docs/old.md', new_session: {} });
        assert.deepEqual(ask_request('new', 'x', 'vc-3', '/work/app'), { kind: 'new', about: 'x', session: 'vc-3' });
    });

    test('a request of paragraphs is sent as written, and the page counts its room instead of cutting it', () => {
        const paragraphs = 'Move parsing off the main thread.\n\nIt blocks the first paint:\n- the worker parses';
        assert.deepEqual(ask_request('new', `\n${paragraphs}\n\n`, 'vc-3', null), { kind: 'new', about: paragraphs, session: 'vc-3' });
        assert.deepEqual(about_room(`  ${paragraphs}\n`), { used: paragraphs.length, over: 0 });
        assert.deepEqual(about_room('x'.repeat(PLAN_ASK_ABOUT_MAX)), { used: PLAN_ASK_ABOUT_MAX, over: 0 });
        assert.deepEqual(about_room(`${'x'.repeat(PLAN_ASK_ABOUT_MAX + 12)}\n`), { used: PLAN_ASK_ABOUT_MAX + 12, over: 12 });
        assert.deepEqual(about_room(' \n '), { used: 0, over: 0 });
    });

    test('a new session starts in the last directory while it is still saved, else the default', () => {
        const state = {
            directories: [{ label: 'app', path: '/work/app' }, { label: 'site', path: '/work/site' }],
            default_path: '/work/app',
            bridge_path: '/work/app',
        };
        assert.equal(initial_directory(null, '/work/site'), null);
        assert.equal(initial_directory(state, null), '/work/app');
        assert.equal(initial_directory(state, '/work/site'), '/work/site');
        assert.equal(initial_directory(state, '/gone'), '/work/app');
        assert.equal(directory_label(state, '/work/site'), 'site');
        assert.equal(directory_label(null, '/work/site'), '/work/site');
    });

    test('a path reads as its file and the two folders above it', () => {
        assert.deepEqual(place_of('/work/app/docs/plans/load.html'), { file: 'load.html', folder: 'docs/plans' });
        assert.deepEqual(place_of('load.html'), { file: 'load.html', folder: '' });
    });

    test('a span of time in the shortest true words', () => {
        assert.deepEqual([5, 59, 60, 3599, 3600, 86_399, 86_400, 30 * 86_400].map(ago), [
            'just now', 'just now', '1 min ago', '59 min ago', '1 h ago', '23 h ago', '1 d ago', '30 d ago',
        ]);
        assert.equal(ago(Number.NaN), 'just now');
    });
});

interface Sent { url: string; body: unknown }
function fake_fetch(status: number, body: unknown, sent: Sent[]): typeof fetch {
    return (async (url: string, init?: RequestInit) => {
        if (url.endsWith('/decision-secret')) return Response.json({ secret: 's'.repeat(32) });
        sent.push({ url, body: JSON.parse(String(init?.body)) });
        return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
    }) as typeof fetch;
}
const base_url = (path: string): string => `http://127.0.0.1:7791${path}`;

describe('the PLANS page\'s verbs', () => {
    test('NEW PLAN sends two fields and gets back the line the bridge wrote', async () => {
        const sent: Sent[] = [];
        const result = await post_plan_ask(base_url, { kind: 'new', session: 'vc-3', about: 'a faster load' }, fake_fetch(200, { ok: true, session: 'vc-3', text: 'Write a tldrack plan…' }, sent));
        assert.deepEqual(result, { ok: true, session: 'vc-3', text: 'Write a tldrack plan…', started: false, profile: null, cwd: null });
        assert.deepEqual(sent, [{ url: 'http://127.0.0.1:7791/plan/ask', body: { kind: 'new', session: 'vc-3', about: 'a faster load' } }]);
    });

    test('a new session comes back started, with the account and the directory', async () => {
        const sent: Sent[] = [];
        const answer = { ok: true, session: 'vc-4', text: 'Write a tldrack plan…', started: true, profile: 'claude-a', cwd: '/work/app' };
        const result = await post_plan_ask(base_url, { kind: 'new', about: 'a faster load', new_session: { cwd: '/work/app' } }, fake_fetch(201, answer, sent));
        assert.deepEqual(result, { ok: true, session: 'vc-4', text: 'Write a tldrack plan…', started: true, profile: 'claude-a', cwd: '/work/app' });
        assert.deepEqual(sent[0]!.body, { kind: 'new', about: 'a faster load', new_session: { cwd: '/work/app' } });
        const none = await post_plan_ask(base_url, { kind: 'new', about: 'x', new_session: {} },
            fake_fetch(503, { ok: false, error: 'no account can start a session right now', text: 'Write…' }, []));
        assert.deepEqual(none, { ok: false, error: 'no account can start a session right now', text: 'Write…' });
    });

    test('a request that could not go in keeps its reason and its line, to copy', async () => {
        const held = await post_plan_ask(base_url, { kind: 'import', session: 'vc-3', path: 'docs/old.md' },
            fake_fetch(409, { ok: false, error: 'not put in vc-3: a draft is in the input box', text: 'Convert this plan…' }, []));
        assert.deepEqual(held, { ok: false, error: 'not put in vc-3: a draft is in the input box', text: 'Convert this plan…' });
        const gone = await post_plan_ask(base_url, { kind: 'new', session: 'gone', about: 'x y z' }, fake_fetch(404, { ok: false, error: 'no such live session', text: 'Write…' }, []));
        assert.deepEqual(gone, { ok: false, error: 'no such live session', text: 'Write…' });
    });

    test('an older bridge, or none, is said plainly', async () => {
        const older = await post_plan_ask(base_url, { kind: 'new', session: 'vc-3', about: 'x y z' }, fake_fetch(404, { error: 'not found' }, []));
        assert.deepEqual(older, { ok: false, error: 'Restart the bridge to use this', text: null });
        const down = await post_plan_ask(base_url, { kind: 'new', session: 'vc-3', about: 'x y z' }, (async () => { throw new Error('refused'); }) as typeof fetch);
        assert.deepEqual(down, { ok: false, error: 'the bridge did not answer', text: null });
    });

    test('FORGET names the plan by key', async () => {
        const sent: Sent[] = [];
        assert.deepEqual(await post_plan_forget(base_url, A, fake_fetch(200, { ok: true }, sent)), { ok: true });
        assert.deepEqual(sent, [{ url: 'http://127.0.0.1:7791/plan/forget', body: { key: A } }]);
        assert.deepEqual(await post_plan_forget(base_url, A, fake_fetch(404, { ok: false, error: 'no such plan on this bridge' }, [])), {
            ok: false, error: 'no such plan on this bridge',
        });
    });

    test('START COORDINATOR names the plan by its key, never by a path', async () => {
        const sent: Sent[] = [];
        const result = await post_lead_launch(base_url, { profile: 'auto', plan: A }, fake_fetch(201, { ok: true, session: 'lead-x', profile: 'claude', run: null }, sent));
        assert.equal(result.ok, true);
        assert.deepEqual(sent, [{ url: 'http://127.0.0.1:7791/lead/launch', body: { profile: 'auto', plan: A } }]);
        assert.equal(parse_lead_launch_request(JSON.stringify({ profile: 'auto', plan: '/work/app/docs/plan.html' })), null);
    });

    test('COORDINATOR+RUNNER sends the same plan with the opt-in, and a plain press never carries it', async () => {
        assert.deepEqual(lead_plan_request(A, false), { profile: 'auto', plan: A });
        assert.deepEqual(lead_plan_request(A, true), { profile: 'auto', plan: A, runner_trial: true });
        // What the page sends is what every hop's schema reads back: the plan and the opt-in ride one request.
        assert.deepEqual(parse_lead_launch_request(JSON.stringify(lead_plan_request(A, true))), lead_plan_request(A, true));
        const sent: Sent[] = [];
        const result = await post_lead_launch(base_url, lead_plan_request(A, true), fake_fetch(201, { ok: true, session: 'lead-x', profile: 'claude', run: null, runner_trial: true }, sent));
        assert.equal(result.ok, true);
        assert.deepEqual(sent, [{ url: 'http://127.0.0.1:7791/lead/launch', body: { profile: 'auto', plan: A, runner_trial: true } }]);
        // Switched off between the poll and the press: the bridge's own words reach the notice.
        const off = 'the script runner is off for this rack: switch it on in Settings first';
        assert.deepEqual(await post_lead_launch(base_url, lead_plan_request(A, true), fake_fetch(400, { ok: false, error: off }, [])), { ok: false, error: off });
    });

    test('RUN AS offers AUTO and the two strongest families, each with workers the bridge accepts', () => {
        const families = ['haiku', 'sonnet', 'opus', 'fable'];
        const lead = (worker_model: string | null) => ({ runs: [], models: { model: 'fable', worker_model, families } });
        const rows: PlanSessionRow[] = ['claude-opus-5-5', 'claude-opus-5-6', 'claude-fable-5-2', 'gpt-5-codex', null].map((model, n) => ({ session: `vc-${n}`, model }));
        const options = run_as_options(lead('opus'), rows);
        assert.deepEqual(options.map(({ label, workers, pair }) => [label, workers, pair]), [
            ['Auto', 'your default models', undefined],
            ['Fable 5.2', 'workers Opus 5.6', { model: 'fable', worker_model: 'opus' }],
            ['Opus 5.6', 'workers Opus 5.6', { model: 'opus', worker_model: 'opus' }],
        ]);
        // A weaker standing worker model is kept, a pinned id too, and a split switched off stays off.
        assert.deepEqual(run_as_options(lead('haiku'), []).map((row) => row.pair?.worker_model), [undefined, 'haiku', 'haiku']);
        assert.deepEqual(run_as_options(lead('claude-opus-5-5'), []).map((row) => row.pair?.worker_model), [undefined, 'claude-opus-5-5', 'claude-opus-5-5']);
        // A stronger one than Opus may lead becomes Opus, not Sonnet.
        assert.deepEqual(run_as_options(lead('fable'), []).map((row) => row.pair?.worker_model), [undefined, 'fable', 'opus']);
        assert.deepEqual(run_as_options(lead(null), []).map((row) => row.pair?.worker_model), [undefined, null, null]);
        // A bridge that keeps no pair has nothing to choose from.
        assert.deepEqual(run_as_options({ runs: [] }, rows).map((row) => row.id), ['auto']);
        // The pair survives every hop's schema, and AUTO sends none.
        const request = lead_plan_request(A, false, options[2]);
        assert.deepEqual(request, { profile: 'auto', plan: A, model: 'opus', worker_model: 'opus' });
        assert.deepEqual(parse_lead_launch_request(JSON.stringify(request)), request);
        assert.deepEqual(lead_plan_request(A, false, options[0]), { profile: 'auto', plan: A });
    });

    test('RUN AS names each Codex account that can launch, and sends its profile with no Claude model', () => {
        const lead = { runs: [], models: { model: 'fable', worker_model: 'opus', families: ['haiku', 'sonnet', 'opus', 'fable'] } };
        const profile = (id: string, more: Partial<RunAsProfile> = {}): RunAsProfile => ({ id, label: id.toUpperCase(), kind: 'codex', cli_found: true, ...more });
        const profiles = [profile('claude-a', { kind: 'claude' }), profile('cx'), profile('gone', { cli_found: false }), profile('off', { paused: true })];
        const options = run_as_options(lead, [], profiles);
        assert.deepEqual(options.map((row) => row.id), ['auto', 'fable', 'opus', 'profile:cx']);
        assert.deepEqual([options[3].label, options[3].workers], ['CX', 'Claude workers Opus']);
        // The bridge refuses a Claude model on a Codex coordinator, so neither key is sent, in the trial or out of it.
        assert.deepEqual(lead_plan_request(A, false, options[3]), { profile: 'cx', plan: A });
        assert.deepEqual(lead_plan_request(A, true, options[3]), { profile: 'cx', plan: A, runner_trial: true });
        assert.deepEqual(run_as_options({ runs: [] }, [], profiles).map((row) => row.id), ['auto', 'profile:cx']);
    });

    test('COORDINATOR+RUNNER is drawn only while the runner is on and the bridge launches a COORDINATOR', () => {
        const lead = { runs: [] };
        assert.equal(offers_lead_runner(lead, true), true);
        assert.equal(offers_lead_runner(lead, false), false);
        assert.equal(offers_lead_runner(null, true), false);
        assert.equal(offers_lead_runner(undefined, true), false);
    });

    test('the runner\'s switch is one row of /features, and no answer is not an off', async () => {
        const features = (body: unknown, status = 200): typeof fetch =>
            (async () => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })) as typeof fetch;
        const row = (on: boolean): unknown => ({ features: [{ key: 'shared_memory', on: true }, { key: SCRIPT_RUNNER_FEATURE, on }] });
        assert.equal(await read_feature_switch(base_url, SCRIPT_RUNNER_FEATURE, features(row(true))), true);
        assert.equal(await read_feature_switch(base_url, SCRIPT_RUNNER_FEATURE, features(row(false))), false);
        // A bridge that does not know the key: off. One that did not answer, or answered no list: null, the last answer holds.
        assert.equal(await read_feature_switch(base_url, SCRIPT_RUNNER_FEATURE, features({ features: [] })), false);
        assert.equal(await read_feature_switch(base_url, SCRIPT_RUNNER_FEATURE, features({ error: 'not found' }, 404)), null);
        assert.equal(await read_feature_switch(base_url, SCRIPT_RUNNER_FEATURE, features({ ok: true })), null);
        assert.equal(await read_feature_switch(base_url, SCRIPT_RUNNER_FEATURE, (async () => { throw new Error('refused'); }) as typeof fetch), null);
    });
});

describe('the app\'s pages', () => {
    test('every page in pages.ts has its file, is built, and ships', () => {
        const names: string[] = Object.values(pages);
        assert.ok(names.includes('plans.html'));
        const vite = readFileSync(new URL('../../vite.config.ts', import.meta.url), 'utf8');
        const shipped = (JSON.parse(readFileSync(new URL('../../package.json', import.meta.url), 'utf8')) as { files: string[] }).files;
        for (const name of names) {
            assert.ok(existsSync(new URL(`../../${name}`, import.meta.url)), `${name} is missing`);
            assert.ok(vite.includes(`page('${name}')`), `${name} is not a Vite input`);
            assert.ok(shipped.includes(name), `${name} is not in package.json files`);
        }
    });

    test('the PLANS button sits in the canvas pane beside TRAINING, not in the session list', () => {
        const pane = readFileSync(new URL('../../src/agent-rack/AgentCanvasPane.vue', import.meta.url), 'utf8');
        const training = pane.indexOf('@click="open_training"');
        const plans = pane.indexOf('@click="open_plans"');
        assert.ok(training >= 0 && plans > training);
        assert.equal(pane.slice(training, plans).split('<button').length, 2);
        const rack = readFileSync(new URL('../../src/agent-rack/AgentRackComponent.vue', import.meta.url), 'utf8');
        assert.equal(rack.includes('PLANS_PAGE'), false);
    });
});
