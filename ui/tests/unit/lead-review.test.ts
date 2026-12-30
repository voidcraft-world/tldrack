import test, { describe } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { DECISION_SECRET_HEADER, LEAD_REVIEWS_MAX, type LeadEndedRun, type LeadReviewChoice, type LeadRun, type LeadRunReviews } from '@tldrack/schemas/lead.ts';
import type { SyncedPlan } from '@tldrack/schemas/plan.ts';

import { launch_lead, parse_lead_launch_request, parse_lead_state, post_lead_launch, type LeadLaunchRequest } from '../../src/agent-rack/lead-client.ts';
import { review_target_text, run_reviews } from '../../src/agent-rack/lead-review-view.ts';
import { followed_plan, plan_card, step_tooltip, type PlanCardModel } from '../../src/agent-rack/plan-client.ts';
import { parse_plan_list } from '../../src/agent-rack/plan-reads.ts';
import type { PlanBody } from '../../src/plans/plan-library.ts';
import {
    NO_REVIEWS,
    asked_reviews,
    lead_plan_request,
    picks_text,
    plan_tiles,
    repeats_max,
    review_choice,
    review_refusal,
    review_scope,
    reviewable_steps,
    type ReviewPicks,
} from '../../src/plans/plans-model.ts';

/** The schemas' own invented plan, launches and run states. */
const fixture = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/lead-reviews.json', import.meta.url), 'utf8')) as {
    plan: SyncedPlan;
    launches: { note: string; request: LeadLaunchRequest }[];
    plan_refusals: { why: string; choice: LeadReviewChoice; issue: string }[];
    states: { note: string; reviews: LeadRunReviews }[];
};
const { plan } = fixture;
const picks = (steps: string[], final = false, repeats = 0): ReviewPicks => ({ steps, final, repeats });
const launch_of = (note: string) => fixture.launches.find((launch) => launch.note === note)!.request;
const state_of = (note: string) => fixture.states.find((state) => state.note === note)!.reviews;
const run = (more: Partial<LeadRun> = {}): LeadRun => ({
    id: 'R1222-a592', title: 'Labels', state: 'open', lead_session: 'lead-one', lead_live: true, profile: null, plan_path: plan.path,
    plan_key: plan.key, created_at: 1, steps: [], decisions: [], ...more,
});

const SECRETS = ['a'.repeat(32), 'b'.repeat(32)];
let origins = 0;
/** A bridge that answers each launch in order, and hands out a new secret each time it is asked. The secret is cached per
 *  origin, so each has its own. */
function bridge(answers: { status: number; body: unknown }[], secret_status = 200) {
    origins += 1;
    const origin = `http://bridge-${origins}.test`;
    const launches: { headers: Record<string, string>; body: LeadLaunchRequest }[] = [];
    let handed = 0;
    const fetch_impl = async (input: unknown, init?: RequestInit): Promise<Response> => {
        const path = String(input).slice(origin.length);
        if (path === '/decision-secret') return Response.json({ secret: SECRETS[handed++] }, { status: secret_status });
        assert.equal(path, '/lead/launch');
        launches.push({ headers: init?.headers as Record<string, string>, body: JSON.parse(String(init?.body)) });
        const { status, body } = answers[launches.length - 1]!;
        return Response.json(body, { status });
    };
    return { base_url: (path: string) => `${origin}${path}`, fetch_impl: fetch_impl as typeof fetch, launches, handed: () => handed };
}
const started = (reviews?: unknown) => ({ status: 201, body: { ok: true, session: 'lead-one', profile: 'claude-1', run: null, ...(reviews ? { reviews } : {}) } });

describe('choosing the reviews of one launch', () => {
    test('nothing is chosen by default, and nothing chosen is manual only', () => {
        assert.deepEqual(NO_REVIEWS, picks([]));
        assert.equal(review_choice(NO_REVIEWS, plan), null);
        assert.equal(picks_text(NO_REVIEWS), 'none, manual only');
        for (const runner of [false, true]) {
            assert.ok(!('reviews' in lead_plan_request(plan.key, runner, undefined, review_choice(NO_REVIEWS, plan))));
        }
    });

    test('a plan that asks for reviews in its own text chooses none', () => {
        const asking = structuredClone(plan);
        asking.plan.title = 'Review every step and run a final audit';
        assert.equal(review_choice(NO_REVIEWS, asking), null);
        assert.equal(asked_reviews(NO_REVIEWS, { plan: asking, revision: 'r', state: 'current' }), null);
    });

    test('only a step this run can deliver is offered, and an operator’s gate is not one', () => {
        assert.deepEqual(reviewable_steps(plan).map(({ id }) => id), ['1.2', '1.3', '1.5']);
        const gated = structuredClone(plan);
        gated.plan.steps[1]!.gate = 'operator';
        assert.deepEqual(reviewable_steps(gated).map(({ id }) => id), ['1.3', '1.5']);
    });

    test('what a launch asks for is bound to one reading of the plan, and is held while the list says there is a newer one', () => {
        const ticked = picks(['1.2'], true);
        const of = (state: PlanBody['state'], whole: SyncedPlan | null = plan) => asked_reviews(ticked, { plan: whole, revision: 'r-1', state });
        const asked = of('current')!;
        assert.deepEqual([asked.choice, asked.refusal, asked.revision], [review_choice(ticked, plan), null, 'r-1']);
        // What was ticked stays in words, and cannot be confirmed: neither while the steps are read again nor when they do not come.
        assert.deepEqual(of('reading')!.scope, asked.scope);
        assert.match(of('reading')!.refusal!, /being read again/);
        assert.match(of('failed')!.refusal!, /did not load/);
        const moved = structuredClone(plan);
        moved.plan.steps[1]!.state = 'done';
        assert.match(of('current', moved)!.refusal!, /step 1\.2 is done/);
        assert.equal(of('reading', null), null, 'with no plan read there is nothing to tick');
    });

    test('every combination of both buttons and both modes sends exactly what was ticked', () => {
        const modes: [ReviewPicks, string[], boolean, number][] = [
            [picks(['1.2']), ['1.2'], false, 1],
            [picks(['1.3', '1.2'], false, 3), ['1.2', '1.3'], false, 5],
            [picks([], true), [], true, 1],
            [picks(['1.2', '1.3'], true, 2), ['1.2', '1.3'], true, 5],
        ];
        for (const runner of [false, true]) {
            for (const [ticked, steps, final, calls_max] of modes) {
                const request = lead_plan_request(plan.key, runner, { pair: { model: 'opus', worker_model: null } }, review_choice(ticked, plan));
                assert.deepEqual(request.reviews, { plan_version: plan.synced_at, steps, final, model: 'opus', calls_max, list_usd_max: 2, wait_seconds: 300 });
                assert.equal(request.runner_trial, runner ? true : undefined, 'a review asks for no runner, and the runner for no review');
                assert.deepEqual(parse_lead_launch_request(JSON.stringify(request)), request, 'the wire takes it whole');
            }
        }
        assert.deepEqual(lead_plan_request(plan.key, false, undefined, review_choice(picks(['1.2', '1.3'], true, 2), plan)), launch_of('both'));
        assert.deepEqual(lead_plan_request(plan.key, false, undefined, review_choice(picks([], true), plan)), launch_of('the final review alone'));
    });

    test('extra reviews never pass the run’s limit, and are only for steps', () => {
        assert.equal(repeats_max(picks(['1.2'])), LEAD_REVIEWS_MAX - 1);
        assert.equal(repeats_max(picks(['1.2', '1.3'], true)), 2);
        assert.equal(repeats_max(picks([], true)), 0);
        assert.equal(review_choice(picks([], true, 4), plan)!.calls_max, 1, 'left over from a step that was unticked');
        assert.equal(review_choice(picks(['1.2', '1.3', '1.5'], true, 4), plan)!.calls_max, LEAD_REVIEWS_MAX);
    });

    test('a step the plan finished, dropped or lost refuses the confirmation, and so does a stale mirror', () => {
        for (const { why, choice, issue } of fixture.plan_refusals) assert.equal(review_refusal(choice, plan), `Not ready: ${issue}.`, why);
        const ticked = picks(['1.2', '1.3']);
        assert.equal(review_refusal(review_choice(ticked, plan)!, plan), null);
        const moved = structuredClone(plan);
        moved.synced_at += 1;
        moved.plan.steps = moved.plan.steps.filter(({ id }) => id !== '1.3');
        assert.match(review_refusal(review_choice(ticked, plan)!, moved)!, /the plan has changed/);
        assert.match(review_refusal(review_choice(ticked, moved)!, moved)!, /the plan has no step 1\.3/);
    });
});

describe('what the confirmation says', () => {
    test('exactly which reviews may run, and the most they can use', () => {
        const { most, targets, terms } = review_scope(review_choice(picks(['1.3', '1.2'], true, 1), plan)!, plan);
        assert.equal(most, 'At most 4 reviews and $8.00 at list price, on top of the run’s own usage.');
        assert.deepEqual(targets, [
            'Step 1.2 · Invented step 1.2: once, when its work is delivered',
            'Step 1.3 · Invented step 1.3: once, when its work is delivered',
            'New commits on those steps: up to 1 more',
            'The whole run: once, before it ends',
        ]);
        const said = terms.join(' ');
        for (const part of ['model opus', '$2.00 at list price', 'waits at most 5 minutes', 'your own Claude login', 'A review past the plan’s limit is billed if extra usage is on in your Claude account', 'the rack refuses near the limit', 'switching extra usage off there is the sure way', 'never blocks']) assert.ok(said.includes(part), part);
    });

    test('one review reads as one, with no line for commits it cannot review', () => {
        const { most, targets } = review_scope(review_choice(picks([], true), plan)!, plan);
        assert.equal(most, 'At most 1 review and $2.00 at list price, on top of the run’s own usage.');
        assert.deepEqual(targets, ['The whole run: once, before it ends']);
        assert.equal(picks_text(picks(['1.2', '1.3'], true)), '2 steps + final review');
    });

    test('the most always is the calls times the price of one', () => {
        for (const { note, request } of fixture.launches.filter(({ request }) => request.reviews)) {
            const { calls_max, list_usd_max } = request.reviews!;
            assert.ok(review_scope(request.reviews!, plan).most.includes(`$${(calls_max * list_usd_max).toFixed(2)}`), note);
        }
    });
});

describe('sending the launch', () => {
    const asked = launch_of('both');

    test('every launch carries the decision secret, with reviews or without', async () => {
        const with_reviews = bridge([started(asked.reviews)]);
        assert.deepEqual(await post_lead_launch(with_reviews.base_url, asked, with_reviews.fetch_impl), { ok: true, session: 'lead-one', profile: 'claude-1', run: null });
        assert.equal(with_reviews.launches[0]!.headers[DECISION_SECRET_HEADER], SECRETS[0]);
        assert.deepEqual(with_reviews.launches[0]!.body, asked);

        for (const { note, request } of fixture.launches.filter(({ request }) => !request.reviews)) {
            const plain = bridge([started()]);
            const result = await post_lead_launch(plain.base_url, request, plain.fetch_impl);
            assert.ok(result.ok && result.unconfirmed === undefined, note);
            assert.equal(plain.launches[0]!.headers[DECISION_SECRET_HEADER], SECRETS[0], note);
        }
    });

    test('a restarted bridge’s refusal gets a fresh secret once, and a second refusal is said', async () => {
        const refused = { status: 403, body: { ok: false, error: 'wrong secret' } };
        const restarted = bridge([refused, started(asked.reviews)]);
        assert.ok((await post_lead_launch(restarted.base_url, asked, restarted.fetch_impl)).ok);
        assert.deepEqual(restarted.launches.map(({ headers }) => headers[DECISION_SECRET_HEADER]), SECRETS);
        const shut = bridge([refused, refused]);
        assert.deepEqual(await post_lead_launch(shut.base_url, asked, shut.fetch_impl), { ok: false, error: 'wrong secret' });
        assert.equal(shut.launches.length, 2);
    });

    test('a bridge with no secret to give starts nothing', async () => {
        const old = bridge([], 404);
        const result = await post_lead_launch(old.base_url, asked, old.fetch_impl);
        assert.deepEqual([result.ok, old.launches.length], [false, 0]);
    });

    test('an answer without the very reviews asked for is a started coordinator, not confirmed', async () => {
        const { reviews } = asked;
        const answers: [string, unknown][] = [
            ['an older bridge', undefined],
            ['more calls', { ...reviews, calls_max: 4 }],
            ['a step less', { ...reviews, steps: ['1.2'] }],
            ['another step', { ...reviews, steps: ['1.2', '1.5'] }],
            ['no final', { ...reviews, final: false }],
            ['one nobody can read', { steps: 'all' }],
        ];
        for (const [why, bound] of answers) {
            const old = bridge([started(bound)]);
            const result = await post_lead_launch(old.base_url, asked, old.fetch_impl);
            assert.ok(result.ok && /did not confirm/.test(result.unconfirmed ?? ''), why);
        }
    });

    test('the rack’s own launch path says so too, after it hands over the focus', async () => {
        const old = bridge([started()]);
        const order: string[] = [];
        await launch_lead(JSON.stringify(asked), {
            base_url: old.base_url, fetch_impl: old.fetch_impl,
            on_launched: (session) => order.push(session), on_failure: (message) => order.push(message),
        });
        assert.deepEqual([order[0], order.length], ['lead-one', 2]);
        assert.match(order[1]!, /^Coordinator started — The bridge did not confirm the reviews/);
    });

    test('a RESUME sends no reviews of its own, and one that names any is not sent', async () => {
        const resume = launch_of('manual only: a resume');
        const kept = bridge([started(asked.reviews)]);
        const result = await post_lead_launch(kept.base_url, resume, kept.fetch_impl);
        assert.ok(result.ok && result.unconfirmed === undefined);
        assert.deepEqual([kept.launches[0]!.body, kept.handed()], [resume, 1]);
        assert.equal(parse_lead_launch_request(JSON.stringify({ ...resume, reviews: asked.reviews })), null);
    });
});

describe('what a run’s reviews came to', () => {
    const lines_of = (note: string) => run_reviews(run({ reviews: state_of(note) })).lines.map((line) => [review_target_text(line), line.text]);

    test('manual only is said of a run that says so, and never of one that says nothing', () => {
        const states = parse_lead_state({ runs: [run({ reviews: null }), run(), { ...run(), reviews: { choice: 'all' } }] })!.runs.map(run_reviews);
        assert.deepEqual(states.map(({ state }) => state), ['manual', 'not_told', 'not_told']);
        assert.match(states[0]!.head, /Manual only/);
        assert.ok(!/manual/i.test(states[1]!.head));
    });

    test('a run that did not get the reviews its launch chose says so and why, and is not called manual only', () => {
        const why = 'they were chosen for another plan';
        const lost = run_reviews(run({ reviews: null, reviews_unbound: why }));
        assert.equal(lost.unbound, `The reviews chosen at the coordinator’s launch do not apply to this run: ${why}`);
        assert.deepEqual([lost.state, lost.lines], ['manual', []]);
        assert.ok(!/manual/i.test(lost.head));
        const kept = run_reviews(run({ reviews: state_of('nothing delivered yet'), reviews_unbound: why }));
        assert.deepEqual([kept.state, kept.lines.length, kept.unbound], ['chosen', 3, lost.unbound], 'an adopted run keeps its own');
        for (const none of [null, undefined]) assert.equal(run_reviews(run({ reviews: null, reviews_unbound: none })).unbound, null);
    });

    test('each chosen target has a line before it has a review', () => {
        assert.deepEqual(lines_of('nothing delivered yet'), [
            ['1.2', 'Waiting for its work'], ['1.3', 'Waiting for its work'], ['final', 'Waiting for the run’s last step'],
        ]);
    });

    test('a running one, a defect and a clean one are told apart, with what each used', () => {
        assert.deepEqual(lines_of('one finished with a defect, one running'), [['1.2', '1 confirmed defect · $0.42 at list price'], ['1.3', 'Running']]);
        assert.deepEqual(lines_of('a reservation whose audit is not stored yet'), [['final', 'Starting']]);
        assert.deepEqual(lines_of('a replaced commit used a second review, and its price was not reported'), [
            ['1.2', 'Clean: every claim held against its evidence · cost not known'],
            ['1.2', '1 confirmed defect · $0.42 at list price'],
            ['1.3', 'Waiting for its work'],
        ]);
    });

    test('one that did not run says why and that it used nothing; one cut short does not claim a cost', () => {
        assert.match(lines_of('no login: nothing sent, nothing used')[0]![1]!, /^Not run: no login has been added.* · nothing used$/);
        assert.match(lines_of('the final review found no call left')[2]![1]!, /this run has used all its reviews/);
        assert.match(lines_of('the evidence moved before sending')[0]![1]!, /^Incomplete: .* · nothing used$/);
        assert.match(lines_of('short of proof')[0]![1]!, /^Incomplete: some claims could not be proven.* · \$0\.40 at list price$/);
        assert.match(lines_of('the LEAD went on, and one lost its audit in a restart')[2]![1]!, /the coordinator went on before it ended · cost not known/);
    });

    test('use past the limit is said, and every state of the fixture reads', () => {
        const over = run_reviews(run({ reviews: state_of('use past the limit is shown, not hidden') }));
        assert.deepEqual([over.over, over.head], [true, '2 of 1 used, past the limit · opus · at most $2.00 at list price']);
        for (const { note, reviews } of fixture.states) {
            const { lines } = run_reviews(run({ reviews }));
            assert.ok(lines.length >= reviews.choice.steps.length + (reviews.choice.final ? 1 : 0), note);
            assert.equal(new Set(lines.map(({ key }) => key)).size, lines.length, note);
            assert.ok(lines.every(({ text }) => text && !text.includes('undefined')), note);
        }
    });

    test('they are on the plan and on the step, and stay on the plan when the run has ended', () => {
        const reviews = state_of('one finished with a defect, one running');
        const card = plan_card({ run: run({ reviews }), own_step: null, plan }) as PlanCardModel;
        assert.equal(card.reviewed!.id, 'R1222-a592');
        assert.match(step_tooltip(card.steps.find(({ id }) => id === '1.3')!), /review: pending/);
        assert.match(step_tooltip(card.steps.find(({ id }) => id === '1.2')!), /review: found defects/);
        assert.equal(card.steps.find(({ id }) => id === '1.5')!.review, null);

        const ended = { id: 'R-old', title: 'T', plan_path: '/p.html', plan_key: plan.key, ended_at: 9, reviews };
        const card_of = (runs: LeadRun[], ended_runs?: LeadEndedRun[]) => {
            const lead = parse_lead_state({ runs, ended_runs });
            const follower = followed_plan({ plans: [{ ...plan, followers: ['l-1'] }] }, lead, { lineage: { id: 'l-1' } });
            const list = parse_plan_list({ plans: [plan] })!;
            assert.ok(list.kind === 'full');
            const [closed, tile] = [undefined, new Map([[plan.key, { plan, revision: null, state: 'current' as const }]])].map(
                (opened) => plan_tiles(list.plans, lead, [], 0, opened).running[0]!.card as PlanCardModel);
            assert.deepEqual(closed!.reviewed, tile!.reviewed, 'a tile says them with its steps closed too');
            assert.deepEqual((plan_card(follower) as PlanCardModel).reviewed, runs.length ? null : tile!.reviewed, 'the rack says the same');
            return tile!;
        };
        assert.deepEqual([card_of([], [ended]).reviewed!.id, card_of([], [ended]).run], ['R-old', null]);
        assert.equal(card_of([run({ reviews: null })], [ended]).reviewed!.reviews, null, 'the open run speaks for itself');
        assert.equal(card_of([], [{ ...ended, plan_key: 'f'.repeat(16) }]).reviewed, null, 'another plan');
        assert.equal(card_of([], [{ ...ended, reviews: null, reviews_unbound: 'why' }]).reviewed!.reviews_unbound, 'why');
        assert.equal(card_of([], [{ id: 'broken' } as never, ended]).reviewed!.id, 'R-old');
        assert.equal(card_of([]).reviewed, null, 'an older bridge');
    });

    test('a report about earlier work says so, and is never good news', () => {
        const reviews = structuredClone(state_of('a replaced commit used a second review, and its price was not reported'));
        const line = () => run_reviews(run({ reviews })).lines.filter(({ step }) => step === '1.2');
        assert.deepEqual(line().map(({ tone }) => tone), ['good', 'warn']);
        Object.assign(reviews.summaries[1]!, { stale: true });
        assert.match(line()[1]!.text, /^1 confirmed defect .* · about earlier work: it has changed since$/);
        Object.assign(reviews.summaries[0]!, { stale: true });
        assert.deepEqual(line().map(({ tone, has_report }) => [tone, has_report]), [['warn', true], ['warn', true]]);
        Object.assign(reviews.summaries[1]!, { counts: (reviews.summaries[0] as { counts: object }).counts });
        assert.equal(line()[1]!.tone, 'quiet', 'the newer line speaks for the step');
        const card = plan_card({ run: run({ reviews }), own_step: null, plan }) as PlanCardModel;
        assert.match(step_tooltip(card.steps.find(({ id }) => id === '1.2')!), /review: about earlier work/);
    });
});
