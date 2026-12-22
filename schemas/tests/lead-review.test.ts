import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import * as lead from '../src/lead.ts';
import { type SyncedPlan, synced_plan_schema } from '../src/plan.ts';
import { REVIEW_LIST_USD_MAX, REVIEW_TIMEOUT_SECONDS } from '../src/reviews.ts';

/**
 * tests/fixtures/lead-reviews.json holds an invented plan, the launches that may be sent, the choices and launches that
 * may not, and what a run then shows. Every reader and writer of a run's reviews is held to it.
 */
const fixture = JSON.parse(readFileSync(new URL('./fixtures/lead-reviews.json', import.meta.url), 'utf8')) as {
    plan: SyncedPlan;
    launches: Array<{ note: string; request: { plan?: string; reviews?: lead.LeadReviewChoice } }>;
    invalid_choices: Array<{ why: string; reviews: unknown }>;
    invalid_launches: Array<{ why: string; request: unknown }>;
    plan_refusals: Array<{ why: string; choice: lead.LeadReviewChoice; issue: string }>;
    states: Array<{ note: string; reviews: lead.LeadRunReviews }>;
    invalid_states: Array<{ why: string; reviews: unknown }>;
};
const { plan, launches } = fixture;
const { lead_launch_request_schema, lead_launch_response_schema, lead_run_reviews_schema, lead_run_schema } = lead;

const accepts = (schema: { safeParse(value: unknown): { success: boolean } }, value: unknown) => schema.safeParse(value).success;
const chosen = launches.flatMap(({ note, request }) => (request.reviews === undefined ? [] : [{ note, choice: request.reviews }]));
const run = {
    id: 'R1222-a592', title: 'Labels', state: 'open', lead_session: 'lead-one', lead_live: true, profile: null,
    plan_path: plan.path, created_at: 1766400000, steps: [], decisions: [],
};
const launched = { ok: true, session: 'lead-one', profile: 'claude-1', run: null };

describe('the reviews a launch asks for', () => {
    it('parses every launch whole, with and without a choice', () => {
        for (const { note, request } of launches) assert.deepEqual(lead_launch_request_schema.parse(request), request, note);
        const modes = chosen.map(({ choice }) => [choice.steps.length > 0, choice.final]);
        for (const mode of [[true, false], [false, true], [true, true]]) assert.ok(modes.some((m) => m[0] === mode[0] && m[1] === mode[1]), String(mode));
    });

    it('adds no choice to a launch that names none', () => {
        for (const { note, request } of launches.filter(({ request }) => request.reviews === undefined)) {
            assert.ok(!('reviews' in lead_launch_request_schema.parse(request)), note);
        }
    });

    it('refuses the whole launch for a choice that is malformed, over a limit or brings a rule', () => {
        const base = { profile: 'auto', plan: plan.key };
        assert.ok(accepts(lead_launch_request_schema, { ...base, reviews: chosen[0]!.choice }));
        for (const { why, reviews } of fixture.invalid_choices) assert.ok(!accepts(lead_launch_request_schema, { ...base, reviews }), why);
        for (const value of [Number.NaN, Number.POSITIVE_INFINITY]) {
            for (const name of ['plan_version', 'calls_max', 'list_usd_max', 'wait_seconds']) {
                assert.ok(!accepts(lead_launch_request_schema, { ...base, reviews: { ...chosen[0]!.choice, [name]: value } }), `${name} ${value}`);
            }
        }
    });

    it('refuses a choice on a resume, and one of no named plan', () => {
        for (const { why, request } of fixture.invalid_launches) assert.ok(!accepts(lead_launch_request_schema, request), why);
    });

    it('holds the limits the operator approved', () => {
        assert.deepEqual([lead.LEAD_REVIEWS_MAX, REVIEW_LIST_USD_MAX, lead.LEAD_REVIEW_WAIT_SECONDS], [5, 2, 300]);
        assert.deepEqual(lead.lead_review_model_schema.options, ['opus']);
        assert.ok(REVIEW_TIMEOUT_SECONDS < lead.LEAD_REVIEW_WAIT_SECONDS, 'an audit ends inside the longest wait');
    });
});

describe('a choice against the mirrored plan', () => {
    it('fits when every id is a step this run can still deliver', () => {
        assert.deepEqual(synced_plan_schema.parse(plan), plan, 'the plan needs no field for a review');
        for (const { note, choice } of chosen) assert.equal(lead.lead_review_choice_issue(choice, plan), null, note);
    });

    it('is refused for a changed plan, an unknown id and a step nobody will deliver', () => {
        for (const { why, choice, issue } of fixture.plan_refusals) {
            assert.ok(accepts(lead.lead_review_choice_schema, choice), `${why}: the wire alone cannot tell`);
            assert.equal(lead.lead_review_choice_issue(choice, plan), issue, why);
        }
    });
});

describe('the reviews a run shows', () => {
    it('parses every state whole, on the run', () => {
        const seen = new Set<string>();
        for (const { note, reviews } of fixture.states) {
            const parsed = lead_run_reviews_schema.safeParse(reviews);
            assert.ok(parsed.success, `${note}: ${parsed.error?.message ?? ''}`);
            assert.deepEqual(parsed.data, reviews, note);
            assert.deepEqual(lead_run_schema.parse({ ...run, reviews }).reviews, reviews, note);
            for (const { state } of reviews.summaries) seen.add(state);
        }
        assert.deepEqual([...seen].sort(), ['finished', 'incomplete', 'pending', 'skipped']);
    });

    it('refuses a summary that contradicts itself or the choice', () => {
        for (const { why, reviews } of fixture.invalid_states) assert.ok(!accepts(lead_run_reviews_schema, reviews), why);
    });

    it('drops text a newer bridge puts beside a summary', () => {
        const { reviews } = fixture.states.find(({ reviews: { summaries } }) => summaries.length > 0)!;
        const noisy = { ...reviews, summaries: reviews.summaries.map((summary) => ({ ...summary, description: 'private' })) };
        assert.deepEqual(lead_run_reviews_schema.parse(noisy), reviews);
    });

    it('tells manual only from not told, and never loses the run', () => {
        assert.equal(lead_run_schema.parse({ ...run, reviews: null }).reviews, null);
        assert.equal(lead_run_schema.parse(run).reviews, undefined);
        const unreadable = lead_run_schema.parse({ ...run, reviews: fixture.invalid_states[0]!.reviews });
        assert.deepEqual([unreadable.id, unreadable.reviews], [run.id, undefined]);
    });
});

describe('why a run did not get the reviews its launch chose', () => {
    const unbound = (more: object) => lead_run_schema.parse({ ...run, reviews: null, ...more }).reviews_unbound;

    it('is the bridge\'s own words, null when there is nothing to say, and absent on an older bridge', () => {
        assert.equal(unbound({ reviews_unbound: 'they were chosen for another plan' }), 'they were chosen for another plan');
        assert.equal(unbound({ reviews_unbound: null }), null);
        assert.equal(unbound({}), undefined);
    });

    it('is still said when it cannot be read, and never loses the run', () => {
        for (const odd of ['', 'x'.repeat(201), 7, { why: 'other' }]) assert.match(unbound({ reviews_unbound: odd })!, /cannot read/);
    });
});

describe('a report about earlier work', () => {
    it('is said on a report alone, and one that cannot be read is taken as said', () => {
        const [finished] = fixture.states.find(({ note }) => note.startsWith('use past the limit'))!.reviews.summaries;
        const stale = (more: object) => (lead.lead_review_summary_schema.parse({ ...finished, ...more }) as { stale?: true }).stale;
        assert.deepEqual([stale({}), stale({ stale: true }), stale({ stale: 'yes' })], [undefined, true, true]);
    });
});

describe('an ended run', () => {
    it('is what its reviews need, beside the open runs, and absent on an older bridge', () => {
        const { reviews } = fixture.states[0]!;
        const ended = { id: run.id, title: run.title, plan_path: plan.path, plan_key: plan.key, ended_at: 1766400900, reviews, reviews_unbound: null };
        assert.deepEqual(lead.lead_state_schema.parse({ runs: [run], ended_runs: [{ ...ended, steps: [] }] }).ended_runs, [ended]);
        assert.equal(lead.lead_state_schema.parse({ runs: [] }).ended_runs, undefined);
        assert.equal(accepts(lead.lead_ended_run_schema, { ...ended, ended_at: null }), false);
    });
});

describe('the answer to a launch', () => {
    it('echoes the choice that was bound', () => {
        for (const { note, choice } of chosen) assert.deepEqual(lead_launch_response_schema.parse({ ...launched, reviews: choice }).reviews, choice, note);
    });

    it('is still a started lead when it names none, or one nobody can read', () => {
        assert.equal(lead_launch_response_schema.parse(launched).reviews, undefined);
        const parsed = lead_launch_response_schema.parse({ ...launched, reviews: { steps: 'all' } });
        assert.deepEqual([parsed.session, parsed.reviews], ['lead-one', undefined]);
    });
});
