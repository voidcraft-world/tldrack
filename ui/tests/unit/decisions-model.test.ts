import test, { describe } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import type { Decision, LeadRun } from '../../src/agent-rack/lead-client.ts';
import * as pages from '../../src/config/pages.ts';
import { decision_counts, decision_groups, decisions_title, display_groups } from '../../src/decisions/decisions-model.ts';

function decision(key: string, over: Partial<Decision> = {}): Decision {
    return {
        key, source: 'lead', session: 'lead-a', run_id: 'R1', title: 'Which store?', detail: '',
        options: null, opened_at: 100, defer_until: null, deferred: false, blocking: false,
        assumption: 'the simpler one', state: 'open', steps: ['S2'],
        ...over,
    };
}

function run(id: string, over: Partial<LeadRun> = {}): LeadRun {
    return {
        id, title: `Run ${id}`, state: 'open', lead_session: `lead-${id}`, lead_live: true, profile: null,
        plan_path: null, created_at: 1, steps: [], decisions: [],
        ...over,
    };
}

describe('which runs the DECISIONS window lists', () => {
    test('only a run with something waiting NOW, with exactly the decisions its card would draw', () => {
        const state = { runs: [
            run('R1', { decisions: [
                decision('a'),
                decision('b', { deferred: true, defer_until: 999 }),
                decision('c', { state: 'answered' }),
            ] }),
            run('R2', { decisions: [decision('d', { deferred: true, defer_until: 999 })] }),
            run('R3'),
        ] };
        const groups = decision_groups(state, []);
        assert.deepEqual(groups.map((group) => [group.run.id, group.decisions.map((row) => row.key)]), [['R1', ['a']]]);
        assert.deepEqual(decision_groups(null, []), []);
        assert.deepEqual(decision_groups({ runs: [] }, []), []);
    });

    test('a run whose lead is running comes first, then the newest run', () => {
        const waiting = [decision('x')];
        const state = { runs: [
            run('old-dead', { lead_live: false, created_at: 50, decisions: waiting }),
            run('old-live', { created_at: 10, decisions: waiting }),
            run('new-dead', { lead_live: false, created_at: 90, decisions: waiting }),
            run('new-live', { created_at: 70, decisions: waiting }),
        ] };
        assert.deepEqual(decision_groups(state, []).map((group) => group.run.id), ['new-live', 'old-live', 'new-dead', 'old-dead']);
        // The same input in another order lands the same way: nothing shuffles between polls.
        assert.deepEqual(decision_groups({ runs: state.runs.toReversed() }, []).map((group) => group.run.id),
            ['new-live', 'old-live', 'new-dead', 'old-dead']);
    });

    test('a lead is named the way its rack row prints it', () => {
        const state = { runs: [
            run('R1', { lead_session: 'lead-one', decisions: [decision('a')] }),
            run('R2', { lead_session: 'lead-two', created_at: 0, decisions: [decision('b')] }),
            run('R3', { lead_session: null, lead_live: false, decisions: [decision('c')] }),
        ] };
        const sessions = [{ session: 'lead-one', auto_name: 'Sidebar rework' }, { session: 'other' }];
        assert.deepEqual(decision_groups(state, sessions).map((group) => group.lead), ['Sidebar rework', 'lead-two', null]);
    });
});

describe('what the window says of itself', () => {
    test('the counts and the title follow what waits, and say nothing before the first answer', () => {
        const groups = decision_groups({ runs: [
            run('R1', { decisions: [decision('a', { blocking: true, assumption: null }), decision('b')] }),
            run('R2', { decisions: [decision('c')] }),
        ] }, []);
        assert.deepEqual(decision_counts(groups), { waiting: 3, blocking: 1, held: 0 });
        assert.equal(decisions_title(groups), 'Decisions · 3 waiting · 1 blocking');
        assert.equal(decisions_title(groups.slice(1)), 'Decisions · 1 waiting');
        assert.equal(decisions_title([]), 'Decisions · nothing waiting');
        assert.equal(decisions_title(null), 'Decisions · tldrack');
    });
});

describe('the door to the window', () => {
    test('POP OUT is on the card, the rack opens the page by its name, and the window\'s own card has no POP OUT', () => {
        assert.equal(pages.DECISIONS_PAGE, 'decisions.html');
        const read = (path: string): string => readFileSync(new URL(`../../src/${path}`, import.meta.url), 'utf8');
        const card = read('agent-rack/LeadDecisionsCard.vue');
        assert.match(card, /v-if="!reader"[\s\S]{0,400}emit\('pop_out'\)[\s\S]{0,40}>\s*POP OUT\s*</);
        const rack = read('agent-rack/AgentRackComponent.vue');
        assert.match(rack, /@pop_out="open_decisions_window"/);
        assert.match(rack, /new URL\(DECISIONS_PAGE, window\.location\.href\)/);
        assert.match(read('decisions/DecisionsPage.vue'), /<LeadDecisionsCard\s+reader\s/);
    });

    test('the window answers through the rack\'s own verbs: it posts nothing of its own', () => {
        const window_page = readFileSync(new URL('../../src/decisions/DecisionsPage.vue', import.meta.url), 'utf8');
        assert.match(window_page, /post_decision\(base_url, request\)/);
        assert.equal(/\bfetch\(/.test(window_page), false, 'every request goes through a client that owns its route');
        assert.equal(window_page.includes('X-VC-Decision-Secret'), false);
    });
});

describe('a held run on the DECISIONS window (bridge/tldrack/lead/runs.py § A HELD RUN)', () => {
    const hold = { at: 1, by: 'lead-R2', reason: 'operator: stop', waiting: { events: 1, questions: 0, blocking: 0, decisions: 0 } };

    test('blocking only keeps holds, the full counts and the original order when cleared', () => {
        const groups = decision_groups({ runs: [
            run('R1', { decisions: [decision('a'), decision('b', { blocking: true }), decision('c', { blocking: true, deferred: true })] }),
            run('R2', { hold, decisions: [decision('d')] }),
            run('R3', { decisions: [decision('e')] }),
        ] }, []);
        const filtered = display_groups(groups, true);
        assert.deepEqual(filtered.map((group) => group.decisions.map((row) => row.key)), [['b'], [], []]);
        assert.equal(filtered[1].hold, hold);
        assert.deepEqual(decision_counts(groups), { waiting: 4, blocking: 1, held: 1 });
        assert.equal(decisions_title(groups), 'Decisions · 4 waiting · 1 blocking · 1 held');
        assert.equal(display_groups(groups, false), groups);
        assert.deepEqual(display_groups([], true), []);
    });

    test('is its own entry with nothing else waiting, wherever its lead session went, and counted in the title', () => {
        const groups = decision_groups({ runs: [
            run('R1', { decisions: [decision('a')] }),
            run('R2', { hold, lead_live: false, lead_session: 'lead-long-gone' }),
            run('R3', { hold, state: 'ended' }),
            run('R4'),
        ] }, []);
        assert.deepEqual(groups.map((group) => [group.run.id, group.hold?.reason ?? null]), [['R1', null], ['R2', 'operator: stop']]);
        assert.deepEqual(decision_counts(groups), { waiting: 1, blocking: 0, held: 1 });
        assert.equal(decisions_title(groups), 'Decisions · 1 waiting · 1 held');
        assert.equal(decisions_title(groups.slice(1)), 'Decisions · 1 held');
    });
});
