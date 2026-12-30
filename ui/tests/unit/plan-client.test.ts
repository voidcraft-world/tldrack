import test, { describe } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
    followed_by_live,
    followed_key,
    followed_plan,
    handle_plan_action,
    parse_plan_complete,
    plan_card,
    plan_page_url,
    pr_label,
    step_tooltip,
    type PlanCardModel,
    type PlansState,
    type RunCardModel,
    type SyncedPlan,
    type UnreadCardModel,
} from '../../src/agent-rack/plan-client.ts';
import { parse_plan_list, parse_plans_state } from '../../src/agent-rack/plan-reads.ts';
import type { PlansInPart } from '../../src/agent-rack/plan-poller.ts';
import { LEAD_DECISIONS_SLOT_ID, NEXT_STEP_SLOT_ID, PLAN_SLOT_ID } from '../../src/agent-rack/agent-canvas.ts';
import { parse_session_row } from '../../src/engine/terminal/terminal-status-logic.ts';
import { build_rack_rows, type RackSession } from '../../src/engine/terminal/multi-terminal-layout.ts';
import { build_rack_payload } from '../../src/engine/terminal/rack-view.ts';
import type { LeadRun, LeadState, LeadStep } from '@tldrack/schemas/lead.ts';
import type { Plan } from '@tldrack/schemas/plan.ts';

// The plan the bridge's checker and the schema both test against (schemas/tests/fixtures).
const { base: BASE, mirror_max: MIRROR_MAX } = JSON.parse(
    readFileSync(new URL('../../../schemas/tests/fixtures/plan-vectors.json', import.meta.url), 'utf8'),
) as { base: Plan; mirror_max: number };
const KEY = '0123456789abcdef';
const LINEAGE = '11111111-1111-4111-8111-111111111111';

function synced(overrides: Partial<SyncedPlan> = {}): SyncedPlan {
    return {
        key: KEY,
        path: '/work/app/docs/plan.html',
        synced_at: 1764300000.5,
        followers: [],
        has_page: true,
        plan: structuredClone(BASE),
        view: {
            wave: { '1.1': 1, '1.2': 2, '2.1': 2, '2.2': 3 },
            status: { '1.1': 'done', '1.2': 'doing', '2.1': 'ready', '2.2': 'waiting' },
            progress: { done: 1, doing: 1, ready: 1, waiting: 1, dropped: 0, owed: 4 },
        },
        ...overrides,
    };
}

function run_step(step_id: string, title: string, state: LeadStep['state'], more: Partial<LeadStep> = {}): LeadStep {
    return {
        step_id, title, kind: 'change', lane: 'claude', state, parked: false, worker_session: null,
        worker_live: false, profile: null, branch: null, pr_url: null, ci: null, ...more,
    };
}

function run(steps: LeadStep[], more: Partial<LeadRun> = {}): LeadRun {
    return {
        id: 'R7', title: 'Wave 2', state: 'open', lead_session: 'lead-1', lead_live: true, profile: null,
        plan_path: '/work/app/docs/plan.html', plan_key: KEY, created_at: 0, steps, decisions: [], ...more,
    };
}

const PLANS: PlansState = { plans: [synced()] };

describe('GET /plans', () => {
    test('a plan this page cannot read is dropped alone', () => {
        const state = parse_plans_state({ plans: [synced(), { ...synced(), key: 'nope' }, 7] });
        assert.equal(state?.plans.length, 1);
        assert.equal(parse_plans_state({ plans: 'x' }), null);
        assert.equal(parse_plans_state(null), null);
    });

    test('every plan of a full mirror is read, the one pushed longest ago too', () => {
        const mirrored = Array.from({ length: MIRROR_MAX }, (_, at) => synced({ key: at.toString(16).padStart(16, '0') }));
        const state = parse_plans_state({ plans: mirrored });
        assert.deepEqual(
            state?.plans.map((plan) => plan.key),
            mirrored.map((plan) => plan.key),
        );
    });

    test('the page url stays on the bridge, reloads on a new push and can open at a step', () => {
        const url = new URL(plan_page_url('http://127.0.0.1:7791/', synced()));
        assert.equal(url.origin, 'http://127.0.0.1:7791');
        assert.equal(url.pathname, '/plan/page');
        assert.equal(url.searchParams.get('plan'), KEY);
        assert.equal(url.searchParams.get('at'), '1764300000');
        assert.equal(new URL(plan_page_url('http://127.0.0.1:7791', synced(), '2.1')).hash, '#step-2-1');
    });
});

describe('which plan a row follows', () => {
    const lead: LeadState = { runs: [run([run_step('S3', '2.1 · Move parsing', 'working')])] };

    test('a lead and its worker follow their run\'s plan', () => {
        const as_lead = followed_plan(PLANS, lead, { lead: { run: 'R7', open_decisions: 0 } });
        assert.equal(as_lead?.plan?.key, KEY);
        assert.equal(as_lead?.own_step, null);
        const as_worker = followed_plan(PLANS, lead, { worker: { run: 'R7', step: 'S3' } });
        assert.equal(as_worker?.plan?.key, KEY);
        assert.equal(as_worker?.own_step, 'S3');
    });

    test('a run whose document is not a tldrack plan is still followed, with no plan', () => {
        const prose: LeadState = { runs: [run([], { plan_key: null, plan_path: '/tmp/plan.md' })] };
        const found = followed_plan(PLANS, prose, { lead: { run: 'R7', open_decisions: 0 } });
        assert.equal(found?.run?.id, 'R7');
        assert.equal(found?.plan, null);
    });

    test('any other session follows the plan it last pushed, by lineage', () => {
        const plans: PlansState = { plans: [synced({ followers: [LINEAGE] })] };
        assert.equal(followed_plan(plans, null, { lineage: { id: LINEAGE } })?.plan?.key, KEY);
        assert.equal(followed_plan(plans, null, { lineage: { id: '22222222-2222-4222-8222-222222222222' } }), null);
        assert.equal(followed_plan(plans, null, {}), null);
        assert.equal(followed_plan(undefined, undefined, { lineage: { id: LINEAGE } }), null);
    });

    test('a row whose run the page has not heard of yet follows nothing', () => {
        assert.equal(followed_plan(PLANS, { runs: [] }, { lead: { run: 'R7', open_decisions: 0 } }), null);
    });

    // What the rack holds of a new bridge's plans (`plan-poller.ts`): rows, and one plan whole.
    const OTHER = 'fedcba9876543210';
    const listed = parse_plan_list({ plans: [synced({ followers: [LINEAGE], completed_at: null }), synced({ key: OTHER })] });
    const in_part = (opened: SyncedPlan | null, opened_failed = false): PlansInPart => ({
        plans: listed?.kind === 'full' ? listed.plans : [], opened, opened_failed,
    });
    const rows = {
        lead: { lead: { run: 'R7', open_decisions: 0 } },
        worker: { worker: { run: 'R7', step: 'S3' } },
        follower: { lineage: { id: LINEAGE } },
    };

    test('of plans in part: the opened one whole, the same card as from every plan whole', () => {
        const whole = synced({ followers: [LINEAGE], completed_at: null });
        for (const row of Object.values(rows)) {
            assert.equal(followed_key(in_part(null), lead, row), KEY);
            const card = plan_card(followed_plan(in_part(whole), lead, row));
            assert.equal(card?.kind, 'plan');
            assert.deepEqual(card, plan_card(followed_plan({ plans: [whole] }, lead, row)));
        }
        const at_work = { runs: [run([run_step('S3', '2.1 · Move parsing', 'working', { plan_step: '2.1' })])] };
        const [first] = (plan_card(followed_plan(in_part(whole), at_work, rows.worker)) as PlanCardModel).now;
        assert.deepEqual([first?.id, first?.run?.own], ['2.1', true]);
    });

    test('its body not here yet: the same head and no step, never the body of another plan and never a run with no plan', () => {
        const whole = plan_card(followed_plan({ plans: [synced({ completed_at: null })] }, lead, rows.lead)) as PlanCardModel;
        for (const [plans, failed] of [[in_part(null), false], [in_part(synced({ key: OTHER })), false], [in_part(null, true), true]] as const) {
            for (const row of Object.values(rows)) assert.equal(followed_plan(plans, lead, row)?.plan, null);
            const { plan, ...head } = plan_card(followed_plan(plans, lead, rows.lead)) as UnreadCardModel;
            const { title, done, owed, run: of_run, reviewed, completed_at, offers_completed } = whole;
            assert.deepEqual(head, { kind: 'unread', failed, title, done, owed, run: of_run, reviewed, completed_at, offers_completed });
            assert.deepEqual(Object.keys(plan).sort(), ['has_page', 'key', 'path', 'synced_at']);
        }
    });

    test('what the live rows follow: each plan once, by the row that reported last, and none of a row that ended', () => {
        const row = (more: object, age_seconds: number | null, live = true) => ({ ...more, age_seconds, live });
        const other = { lineage: { id: 'other' } };
        const plans = { ...in_part(null), plans: in_part(null).plans.map((plan) => (plan.key === OTHER ? { ...plan, followers: ['other'] } : plan)) };
        assert.deepEqual(followed_by_live(plans, lead, [row(rows.lead, 90), row(other, 30), row(rows.worker, 5), row({}, 1)]), [KEY, OTHER]);
        assert.deepEqual(followed_by_live(plans, lead, [row(rows.lead, null), row(other, 30)]), [OTHER, KEY]);
        assert.deepEqual(followed_by_live(plans, lead, [row(rows.lead, 1, false), row(other, 30)]), [OTHER]);
    });

    test('a run that ended leaves its lead on the plan it last pushed, and a forgotten plan leaves a run on its own steps', () => {
        const former = { ...rows.lead, ...rows.follower };
        assert.equal(followed_key(in_part(null), { runs: [] }, former), KEY);
        const forgotten: PlansInPart = { plans: [], opened: null, opened_failed: false };
        assert.equal(followed_key(forgotten, lead, rows.lead), null);
        assert.equal(plan_card(followed_plan(forgotten, lead, rows.lead))?.kind, 'run');
        assert.equal(plan_card(followed_plan(forgotten, lead, rows.follower)), null);
    });
});

describe('the PLAN card', () => {
    test('draws the plan as the bridge worked it out: the count, the bar, phases by wave', () => {
        const card = plan_card({ run: null, own_step: null, plan: synced() }) as PlanCardModel;
        assert.equal(card.kind, 'plan');
        assert.deepEqual([card.title, card.done, card.owed, card.waves], ['A faster first load', 1, 4, 3]);
        assert.deepEqual(card.steps.map((step) => `${step.id}:${step.status}:w${step.wave}:h${step.hue}`), [
            '1.1:done:w1:h0', '1.2:doing:w2:h1', '2.1:ready:w2:h1', '2.2:waiting:w3:h1',
        ]);
        assert.deepEqual(card.phases.map((phase) => [phase.id, phase.waves.map((wave) => wave.map((step) => step.id))]), [
            ['1', [['1.1'], ['1.2'], []]],
            ['2', [[], ['2.1'], ['2.2']]],
        ]);
        assert.equal(card.run, null);
    });

    test('NOW names what is held and by whom, then what could start', () => {
        const card = plan_card({ run: null, own_step: null, plan: synced() }) as PlanCardModel;
        assert.deepEqual(card.now.map((step) => [step.id, step.status, step.note]), [['1.2', 'doing', 'wt-budget'], ['2.1', 'ready', '']]);
        assert.equal(card.more, 0);
        assert.equal(card.steps[0]!.note, '2026-11-20 · PR #1');
        assert.equal(card.steps[3]!.gate, true);
    });

    test('under a lead each step carries its run step, and the opened worker\'s own step leads', () => {
        const steps = [
            run_step('S2', '1.2 · A budget', 'published', { plan_step: '1.2', worker_session: 'wt-r7-s2', pr_url: 'https://github.com/o/r/pull/12', ci: 'passing' }),
            run_step('S3', '2.1 · Move parsing', 'working', { plan_step: '2.1', worker_session: 'wt-r7-s3' }),
            run_step('S9', 'Tidy the docs', 'closed'),
        ];
        const card = plan_card({ run: run(steps), own_step: 'S3', plan: synced() }) as PlanCardModel;
        assert.deepEqual(card.run, { id: 'R7', title: 'Wave 2', closed: 1, total: 3 });
        assert.deepEqual(card.now.map((step) => step.id), ['2.1', '1.2']);
        assert.equal(card.now[0]!.run?.own, true);
        const budget = card.steps[1]!;
        assert.deepEqual([budget.run?.step_id, budget.run?.state, budget.run?.pr_url, budget.run?.ci], ['S2', 'published', 'https://github.com/o/r/pull/12', 'passing']);
        assert.equal(card.steps[0]!.run, null);
    });

    test('a step re-run after an abandoned try shows the try in flight', () => {
        const steps = [
            run_step('S3', '2.1', 'abandoned', { plan_step: '2.1' }),
            run_step('S5', '2.1 again', 'working', { plan_step: '2.1', worker_session: 'wt-r7-s5' }),
        ];
        const card = plan_card({ run: run(steps), own_step: null, plan: synced() }) as PlanCardModel;
        assert.equal(card.steps[2]!.run?.step_id, 'S5');
    });

    test('a long list is cut and counted', () => {
        const plan = synced();
        plan.plan.steps = Array.from({ length: 12 }, (_, index) => ({
            id: `1.${index}`, phase: '1', title: `Step ${index}`, model: 'opus', after: [], state: 'todo' as const,
        }));
        plan.view.wave = Object.fromEntries(plan.plan.steps.map((step) => [step.id, 1]));
        plan.view.status = Object.fromEntries(plan.plan.steps.map((step) => [step.id, 'ready' as const]));
        const card = plan_card({ run: null, own_step: null, plan }) as PlanCardModel;
        assert.equal(card.now.length, 8);
        assert.equal(card.more, 4);
    });

    test('a lead on a document that is not a tldrack plan gets its run\'s steps', () => {
        const steps = [run_step('S1', 'First', 'closed'), run_step('S2', 'Second', 'working', { worker_session: 'wt-r7-s2' }), run_step('S3', 'Third', 'abandoned')];
        const card = plan_card({ run: run(steps, { plan_key: null, plan_path: '/tmp/plan.md' }), own_step: 'S2', plan: null }) as RunCardModel;
        assert.equal(card.kind, 'run');
        assert.deepEqual(card.run, { id: 'R7', title: 'Wave 2', closed: 1, total: 2, plan_path: '/tmp/plan.md' });
        assert.deepEqual(card.steps.map((step) => [step.step_id, step.state, step.own]), [['S1', 'closed', false], ['S2', 'working', true], ['S3', 'abandoned', false]]);
    });

    test('a row that follows nothing has no card', () => {
        assert.equal(plan_card(null), null);
        assert.equal(plan_card({ run: null, own_step: null, plan: null }), null);
    });

    test('a chip says everything in its tooltip', () => {
        const steps = [run_step('S2', '1.2', 'working', { plan_step: '1.2', parked: true })];
        const card = plan_card({ run: run(steps), own_step: null, plan: synced() }) as PlanCardModel;
        assert.equal(step_tooltip(card.steps[1]!), '1.2 · A budget per stage · Opus · wave 2 · doing · wt-budget · S2 working (parked)');
        assert.equal(step_tooltip(card.steps[3]!), '2.2 · Pick the default · Opus · wave 3 · with the operator · waiting');
    });

    test('a pull request reads as its number', () => {
        assert.equal(pr_label('https://github.com/o/r/pull/412'), 'PR #412');
        assert.equal(pr_label('https://example.com/changes/abc/'), 'abc');
    });
});

describe('MARK COMPLETE and REOPEN', () => {
    const card_of = (more: Partial<SyncedPlan>) => plan_card({ run: null, own_step: null, plan: synced(more) }) as PlanCardModel;

    test('the card offers the mark, then its undo, and nothing where neither means anything', () => {
        assert.equal(card_of({}).offers_completed, null, 'a bridge that keeps no mark');
        assert.equal(card_of({ completed_at: null }).offers_completed, true);
        assert.equal(card_of({ completed_at: 5 }).offers_completed, false);
        const { view } = synced();
        const all_done = { ...view, progress: { ...view.progress, done: 4 } };
        assert.equal(card_of({ completed_at: null, view: all_done }).offers_completed, null, 'its steps say it already');
        assert.equal(card_of({ completed_at: 5, view: all_done }).offers_completed, false, 'a mark can always be cleared');
    });

    test('a marked plan offers no step to start, and still shows the one being worked', () => {
        assert.deepEqual(card_of({ completed_at: null }).now.map((step) => step.id), ['1.2', '2.1']);
        assert.deepEqual(card_of({ completed_at: 5 }).now.map((step) => step.id), ['1.2']);
    });

    test('the value that crossed a transport is read strictly', () => {
        assert.deepEqual(parse_plan_complete(JSON.stringify({ key: KEY, completed: false, more: 1 })), { key: KEY, completed: false });
        for (const bad of [undefined, 'null', '{', '[]', JSON.stringify({ key: KEY }), JSON.stringify({ key: '../x', completed: true }), JSON.stringify({ key: KEY, completed: 'true' })]) {
            assert.equal(parse_plan_complete(bad), null);
        }
    });

    test('a press posts the state asked for, says a refusal, and reads the plans again', async () => {
        const events: string[] = [];
        const answers = [Response.json({ ok: true }), Response.json({ ok: false, error: 'no such plan on this bridge' }, { status: 404 })];
        const deps = {
            base_url: (path: string) => `http://rack.test${path}`,
            launch_notice: { show: (message: string) => events.push(message) },
            refresh_plans: () => events.push('tick'),
            fetch_impl: (async (url: unknown, init?: RequestInit) => {
                events.push(`${String(url)} ${String(init?.body)}`);
                return answers.shift()!;
            }) as typeof fetch,
        };
        const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
        assert.equal(handle_plan_action('plan_complete', JSON.stringify({ key: KEY, completed: true }), deps), true);
        await settle();
        assert.deepEqual(events.splice(0), [`http://rack.test/plan/complete {"key":"${KEY}","completed":true}`, 'tick']);
        handle_plan_action('plan_complete', JSON.stringify({ key: KEY, completed: false }), deps);
        await settle();
        assert.deepEqual(events.splice(0).slice(1), ['Plan not reopened: no such plan on this bridge', 'tick']);
        assert.equal(handle_plan_action('plan_complete', 'nonsense', deps), true);
        assert.equal(handle_plan_action('select', KEY, deps), false);
        await settle();
        assert.deepEqual(events, []);
    });
});

describe('the payload', () => {
    test('carries the plans, and a worker row its run and step', () => {
        const row = { ...parse_session_row({ session: 'w-1', state: 'busy', worker: { run: 'R7', step: 'S3' }, lineage: { id: LINEAGE } })!, display: 'busy' as const };
        const payload = build_rack_payload({ rows: [row], focused: 'w-1', reachable: true, max_sessions: 20, plans: PLANS });
        assert.deepEqual(payload.sessions[0]!.worker, { run: 'R7', step: 'S3' });
        assert.equal(payload.plans?.plans.length, 1);
        assert.equal('plans' in build_rack_payload({ rows: [row], focused: 'w-1', reachable: true, max_sessions: 20 }), false);
    });

    test('the plan card has its own slot in the canvas pane', () => {
        assert.equal(new Set([LEAD_DECISIONS_SLOT_ID, PLAN_SLOT_ID, NEXT_STEP_SLOT_ID]).size, 3);
    });

    // The session list stays a list: with no canvas pane the card is not drawn, never moved under the row.
    test('the plan card is drawn in the canvas pane or not at all', () => {
        const source = readFileSync(new URL('../../src/agent-rack/AgentRackComponent.vue', import.meta.url), 'utf8');
        const at = source.search(/<PlanCard\s+:card/);
        const teleport = source.slice(source.lastIndexOf('<Teleport', at), at + 120);
        assert.match(teleport, /v-if="row\.focused && plan_view && plan_target"/);
        assert.doesNotMatch(teleport, /row__card|:disabled/);
    });

    test('a lead with no run yet gets one line pointing at PLANS, and only in the canvas pane', () => {
        const source = readFileSync(new URL('../../src/agent-rack/AgentRackComponent.vue', import.meta.url), 'utf8');
        assert.match(source, /<Teleport v-else-if="row\.focused && plan_pick && plan_target" defer :to="plan_target">\s*<PlanPick \/>/);
        assert.match(source, /return !!data\?\.plans && !!row\?\.lead && !row\.lead\.run && !plan_view\.value;/);
        const pick = readFileSync(new URL('../../src/agent-rack/PlanPick.vue', import.meta.url), 'utf8');
        assert.match(pick, /PLANS_PAGE/);
    });
});

describe('a dedicated planner handing off to a live coordinator', () => {
    const planner: RackSession = { session: 'renamed', live: true, state: 'free', lineage: { id: LINEAGE, purpose: 'plan' } };
    const lead: RackSession = {
        session: 'lead-1', live: true, state: 'busy', lineage: { id: 'leader' }, lead: { run: 'R7', open_decisions: 0 },
    };
    const worker: RackSession = { session: 'child', live: true, state: 'attention', lineage: { id: 'child', parent_id: 'leader' } };
    const plan = synced({ followers: ['leader', LINEAGE, 'follower'] });
    function layout(sessions: RackSession[], runs = [run([])], plans = [plan]) {
        return build_rack_rows({ sessions, plans: { plans }, lead: { runs }, max_sessions: 10, focused: 'child' })
            .filter((row) => row.kind === 'session');
    }

    test('the planner comes first, keeps the coordinator’s subtree intact and leaves no ghost when closed', () => {
        const linked = layout([worker, lead, planner]);
        assert.deepEqual(linked.map((row) => [row.session, row.depth]), [['renamed', 0], ['lead-1', 1], ['child', 2]]);
        assert.deepEqual(linked.map((row) => row.plan_handoff), [true, undefined, undefined]);
        assert.equal(linked[0].attention_count, 1);
        assert.equal(linked[2].focused, true);
        assert.deepEqual(lead.lineage, { id: 'leader' });
        assert.deepEqual(layout([worker, lead]).map((row) => [row.session, row.depth]), [['lead-1', 0], ['child', 1]]);
    });

    test('no handoff on a stale poll, another plan or a coordinator that already has a parent', () => {
        const pair = [planner, lead];
        for (const rows of [
            layout(pair, []), layout(pair, [run([])], []), layout(pair, [run([], { plan_key: null })]),
            layout(pair, [run([], { state: 'ended' })]), layout(pair, [run([], { lead_live: false })]),
            layout(pair, [run([], { lead_session: 'former' })]), layout(pair, [run([], { id: 'R8' })]),
            layout(pair, [run([], { plan_key: 'aaaaaaaaaaaaaaaa' })]),
            layout([planner, { ...lead, live: false }]), layout([{ ...planner, live: false }, lead]),
            layout([planner, { ...lead, lineage: { id: 'leader', parent_id: 'other' } }]),
        ]) assert.ok(!rows.some((row) => row.plan_handoff));
    });

    test('never choose an ordinary follower, reused name, duplicate identity or ambiguous planner', () => {
        for (const authors of [
            [{ ...planner, lineage: { id: LINEAGE } }],
            [{ ...planner, lineage: { id: 'different', purpose: 'plan' as const } }],
            [planner, { ...planner, session: 'copy' }],
            [planner, { ...planner, session: 'another', lineage: { id: 'follower', purpose: 'plan' as const } }],
        ]) assert.equal(layout([lead, ...authors]).find((row) => row.session === lead.session)?.depth, 0);
    });
});
