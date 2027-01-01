/**
 * The findings page's problems (`problems-view.ts`): what is one row, in which order, what a search finds, and what a press
 * sends. The records come from the schemas' own exchange, and every text in them is invented.
 */
import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { FINDING_GROUP_MAX, finding_action_schema, type FindingPageReply, type FindingRecord } from '@tldrack/schemas/findings.ts';

import type { FindingsOutcome } from '../../src/agent-rack/findings-client.ts';
import {
    PROBLEM_VIEWS,
    at_least,
    change_since,
    decide_problem,
    default_head,
    fix_text,
    found_by,
    group_problems,
    in_view,
    is_only_in_pulls,
    offered_reason,
    only_in_pulls,
    outcome_line,
    presses_for,
    problem_with,
    problems_in,
    review_of,
    revs_of,
    search_problems,
    seen_in_pulls,
    title_of,
    ungroup_action,
    type ProblemViewId,
} from '../../src/findings-page/problems-view.ts';

const { steps } = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/findings-exchange.json', import.meta.url), 'utf8')) as {
    steps: { read?: string; reply: unknown }[];
};
const [BASE] = (steps.find(({ read }) => read === 'limit=2')!.reply as FindingPageReply).findings as [FindingRecord];

const id_of = (seq: number): string => `f-${seq.toString(16).padStart(12, '0')}`;
/** One open report, `seq` seconds into an invented day unless it says otherwise. */
function finding(seq: number, more: Partial<FindingRecord> = {}): FindingRecord {
    const at = more.created_at ?? 1000 + seq;
    return {
        ...BASE, id: id_of(seq), seq, rev: 1, state: 'open', repeats: 0, same_as: null, fix: null, decided_at: null,
        created_at: at, updated_at: at, seen_at: at, description: `Bug ${seq}`, impact: 'It reads wrong', next_check: 'Look again', evidence: [{ text: 'Seen once' }], ...more,
    };
}
const newest_first = (...findings: FindingRecord[]): FindingRecord[] => findings.sort((a, b) => b.seq - a.seq);
const PULL = 'https://github.com/example/shop/pull/12';
const claimed = (at: number) => ({ ref: PULL, at, by: 'agent' as const });
const view = (id: ProblemViewId) => PROBLEM_VIEWS.find((one) => one.id === id)!;
const only = (...findings: FindingRecord[]) => {
    const problems = problems_in(newest_first(...findings));
    assert.equal(problems.length, 1);
    return problems[0]!;
};
/** One bug, reported 25 times: 24 findings, of which one was repeated. */
const TWENTY_FIVE = Array.from({ length: 24 }, (_, i) => finding(i + 1, i === 0 ? { repeats: 1 } : { same_as: id_of(1) }));

describe('grouping', () => {
    test('25 reports of one bug are one problem, its head first and then the newest', () => {
        const problem = only(...TWENTY_FIVE);
        assert.equal(problem.reports, 25);
        assert.deepEqual(problem.findings.slice(0, 3).map(({ seq }) => seq), [1, 24, 23]);
        assert.deepEqual([problem.id, problem.first, problem.last, problem.headless], [id_of(1), 1001, 1024, false]);
    });

    test('what only looks alike stays apart, and so does everything from an older bridge', () => {
        const same = { description: 'The same words' };
        assert.equal(problems_in([finding(2, same), finding(1, same)]).length, 2);
        const { same_as: _, fix: _fix, decided_at: _at, seen_at: _seen, ...old } = finding(1);
        const [problem] = problems_in([old]);
        assert.deepEqual([problem!.knows_groups, problem!.settled, problem!.by_agent], [false, null, false]);
        const made = decide_problem(problem!, 'dismiss', 'Not a bug');
        assert.deepEqual(made, { ok: true, action: { action: 'dismiss', id: old.id, if_rev: 1, reason: 'Not a bug' } });
    });

    test('a link is followed to its end, a loop ends, and a head that was not read is said', () => {
        const chain = only(finding(1), finding(2, { same_as: id_of(1) }), finding(3, { same_as: id_of(2) }));
        assert.equal(chain.id, id_of(1));
        assert.equal(problems_in([finding(2, { same_as: id_of(1) }), finding(1, { same_as: id_of(2) })]).flatMap(({ findings }) => findings).length, 2);
        const headless = only(finding(5, { same_as: id_of(1) }), finding(6, { same_as: id_of(1) }));
        assert.deepEqual([headless.id, headless.headless, presses_for(headless)], [id_of(1), true, []]);
        assert.equal(decide_problem(headless, 'resolve', 'Done').ok, false);
    });

    test('a session is one place however often it reported, and a problem is found by any of its findings', () => {
        const elsewhere = { lineage: 'c0c0c0c0-0000-4000-8000-00000000000c', label: 'other' };
        const problem = only(finding(1), finding(2, { same_as: id_of(1) }), finding(3, { same_as: id_of(1), source: elsewhere, author: { kind: 'agent', name: 'other', lineage: elsewhere.lineage } }));
        assert.equal(problem.places.length, 2);
        assert.equal(problem_with([problem], id_of(3)), problem);
        assert.equal(problem_with([problem], id_of(9)), null);
        assert.equal(problem_with([problem], null), null);
    });
});

describe('where it was found', () => {
    const AUDIT = 'audit-0123456789ab';
    const reviewer = { kind: 'reviewer' as const, name: 's1', audit_id: AUDIT };
    const reviewed = (seq: number, more: Partial<FindingRecord> = {}) => finding(seq, { author: reviewer, submission_id: `${AUDIT}.concern-3`, pull: PULL, ...more });

    test('a session, the worker of a LEAD step and a review are told apart', () => {
        const agent = { author: { kind: 'agent' as const, lineage: BASE.source.lineage, name: 's1' } };
        const found = [{ ...agent, run: null }, { ...agent, run: { id: 'r0101-abcd', step: null } }, { ...agent, run: { id: 'r0101-abcd', step: 's3' } }, { author: reviewer }].map((more) => found_by(only(finding(1, more))));
        assert.deepEqual(found, ['session', 'session', 'worker', 'review']);
    });

    test('it is only in pull requests when reviews alone reported it, each in one, and nobody repeated it', () => {
        const joined = { same_as: id_of(1) };
        assert.equal(is_only_in_pulls(only(reviewed(1), reviewed(2, joined))), true);
        assert.deepEqual(seen_in_pulls(only(reviewed(1), reviewed(2, joined))), [PULL]);
        assert.equal(is_only_in_pulls(only(reviewed(1), finding(2, joined))), false);
        assert.equal(is_only_in_pulls(only(reviewed(1), reviewed(2, { ...joined, pull: null }))), false);
        assert.equal(is_only_in_pulls(only(reviewed(1, { repeats: 1 }))), false);
    });

    test('of one that came back only what was reported since it was resolved counts', () => {
        const NEXT = 'https://github.com/example/shop/pull/13';
        const solved = reviewed(1, { state: 'resolved', decided_at: 1005 });
        const again = (created_at: number) => reviewed(2, { same_as: id_of(1), pull: NEXT, created_at });
        const back = only(solved, again(1009));
        assert.equal(back.standing, 'came_back');
        assert.deepEqual([only_in_pulls(back), seen_in_pulls(back)], [[NEXT], [NEXT, PULL].sort()]);
        const by_agent = finding(1, { state: 'resolved', decided_at: 1005, repeats: 3 });
        assert.deepEqual(only_in_pulls(only(by_agent, again(1009))), [NEXT]);
        assert.deepEqual(only_in_pulls(only({ ...solved, repeats: 1, seen_at: 1008 }, again(1009))), []);
        assert.deepEqual(only_in_pulls(only({ ...solved, state: 'open' }, again(1009))).sort(), [PULL, NEXT]);
    });

    test('a resolve takes only the reports of its own finding, and only while it stands', () => {
        const NEXT = 'https://github.com/example/shop/pull/13';
        const joined = { same_as: id_of(1) };
        // The one that was resolved was seen elsewhere, and was joined to one that nobody resolved and that is older than that.
        const solved = { ...joined, state: 'resolved' as const, decided_at: 1005 };
        assert.deepEqual(only_in_pulls(only(reviewed(1, { pull: NEXT }), reviewed(2, solved))), [NEXT]);
        assert.deepEqual(only_in_pulls(only(reviewed(1, { pull: NEXT }), finding(2, { ...solved, repeats: 2 }))), [NEXT]);
        // REOPEN said that the fix was wrong, and then a review saw it too: it is still where a session saw it.
        assert.deepEqual(only_in_pulls(only(finding(1, { decided_at: 1005 }), reviewed(2, { ...joined, created_at: 1009 }))), []);
        // Each was resolved, and nothing came after: then every report counts.
        assert.deepEqual(only_in_pulls(only(reviewed(1, { state: 'resolved', decided_at: 1005 }), reviewed(2, { ...solved, pull: NEXT }))).sort(), [PULL, NEXT]);
    });

    test('its review is that of the report being read, else of another, else of a repeat, and nothing else leads anywhere', () => {
        const other = { ...reviewer, audit_id: 'audit-ba9876543210' };
        const two = only(reviewed(1), reviewed(2, { same_as: id_of(1), author: other, submission_id: null }));
        assert.deepEqual(review_of(two, id_of(1), []), { id: AUDIT, concern: 'concern-3' });
        assert.deepEqual(review_of(two, id_of(2), []), { id: other.audit_id, concern: null });
        const by_session = only(finding(1, { author: { kind: 'agent', lineage: BASE.source.lineage, name: 's1' } }));
        assert.equal(review_of(by_session, id_of(1), []), null);
        const repeat = { kind: 'repeated' as const, rev: 2, at: 2000, actor: reviewer, source: BASE.source, description: 'Again', evidence: [{ text: 'Seen' }], submission_id: `${AUDIT}.concern-1` };
        assert.deepEqual(review_of(by_session, id_of(1), [repeat] as never), { id: AUDIT, concern: 'concern-1' });
        assert.equal(review_of(only(reviewed(1, { author: { ...reviewer, audit_id: 'audit-1' } as never })), id_of(1), []), null);
    });

    test('a problem is called by the first sentence of its main report', () => {
        const rest = 'The second charge is never given back, and it shows up only in the report of the month, which nobody reads before it ends.';
        assert.deepEqual(title_of(only(finding(1, { description: `The card is charged twice at a retry. ${rest}` }))), ['The card is charged twice at a retry.', rest]);
    });
});

describe('order and counts', () => {
    const came_back = finding(1, { state: 'resolved', rev: 3, decided_at: 2000, seen_at: 3000, repeats: 1 });
    const fix_waits = finding(2, { fix: claimed(5000) });
    const once = finding(3);
    const often = finding(4, { repeats: 6 });
    const deferred = finding(5, { state: 'deferred', decided_at: 4000 });
    const solved = finding(6, { state: 'resolved', decided_at: 4000, fix: claimed(3500) });
    const solved_later = finding(7, { state: 'resolved', decided_at: 6000 });
    const dismissed = finding(8, { state: 'dismissed', decided_at: 4000 });
    const problems = problems_in(newest_first(came_back, fix_waits, once, often, deferred, solved, solved_later, dismissed));

    test('what a session resolved says so, until it is open again', () => {
        const by_agent = (more: Partial<FindingRecord>) => problems_in([finding(9, { decided_at: 4000, ...more })])[0]!.by_agent;
        assert.deepEqual([by_agent({ state: 'resolved', decided_by: 'agent' }), by_agent({ state: 'resolved' }), by_agent({})], [true, false, false]);
    });

    test('what came back is first, then a fix that waits, then the open by number of reports', () => {
        assert.deepEqual(in_view(problems, view('waiting')).map(({ id }) => id), [came_back, fix_waits, often, once].map(({ id }) => id));
        assert.deepEqual(in_view(problems, view('waiting')).map(({ standing }) => standing), ['came_back', 'fix_waits', 'open', 'open']);
    });

    test('what an agent works on is in FIXING alone, and what its fix made ready is first', () => {
        const stages = new Map([[often.id, { stage: 'working' }], [once.id, { stage: 'ready' }], [solved.id, { stage: 'done' }]] as const);
        const listed = (id: ProblemViewId, order: 'default' | 'recent' = 'default') => in_view(problems, view(id), order, stages).map((one) => one.id);
        assert.deepEqual(listed('fixing'), [often.id]);
        assert.deepEqual(listed('waiting'), [once, came_back, fix_waits].map(({ id }) => id));
        assert.deepEqual(listed('waiting', 'recent')[0], came_back.id);
        assert.deepEqual([listed('all').length, listed('solved').length, in_view(problems, view('fixing')).length], [8, 2, 0]);
    });

    test('each problem is in one view beside ALL, and the solved are listed by when', () => {
        const count = (id: ProblemViewId) => in_view(problems, view(id)).length;
        assert.deepEqual(['waiting', 'deferred', 'solved', 'dismissed', 'all'].map((id) => count(id as ProblemViewId)), [4, 1, 2, 1, 8]);
        assert.deepEqual(in_view(problems, view('solved')).map(({ id, settled }) => [id, settled]), [[solved_later.id, 6000], [solved.id, 4000]]);
    });

    test('most recent ranks by the last report across groups, ahead of status, decisions and fix dates', () => {
        const member = finding(9, { same_as: once.id, seen_at: 3100, repeats: 1 });
        const grouped = problems_in(newest_first(member, once, often, fix_waits, came_back, solved_later));
        const recent = (id: ProblemViewId) => in_view(grouped, view(id), 'recent').map(({ id }) => id);
        assert.deepEqual(recent('waiting'), [once.id, came_back.id, often.id, fix_waits.id]);
        assert.deepEqual(recent('all'), [once.id, came_back.id, solved_later.id, often.id, fix_waits.id]);
        assert.equal(grouped[0]!.id, came_back.id);
    });

    test('a count from a list that was not read to its end says so', () => {
        assert.deepEqual([at_least(12, true), at_least(12, false), at_least(0, false)], ['12', '12+', '0+']);
    });
});

describe('search', () => {
    const problems = problems_in(newest_first(
        finding(1, { description: 'The Label is dropped', evidence: [{ text: 'Seen in the preview', link: 'https://example.test/run/77' }] }),
        finding(2, { same_as: id_of(1), next_check: 'Rename a second board' }),
        finding(3, { description: 'The clock is late', fix: claimed(1) }),
    ));
    const hits = (query: string) => search_problems(problems, query).map(({ id }) => id).sort();

    test('every word has to be there, in any report, in any case', () => {
        assert.deepEqual(hits('LABEL'), [id_of(1)]);
        assert.deepEqual(hits('  label   second  '), [id_of(1)]);
        assert.deepEqual(hits('label clock'), []);
        assert.deepEqual(hits('run/77'), [id_of(1)]);
        assert.deepEqual(hits('shop/pull/12'), [id_of(3)]);
        assert.deepEqual(hits(BASE.source.label.toUpperCase()), [id_of(1), id_of(3)]);
    });
    test('nothing asked finds them all, and what is no pattern is text', () => {
        assert.equal(hits(' ').length, 2);
        assert.deepEqual(hits('.*'), []);
    });
});

describe('a decision about all of a problem', () => {
    test('names every finding at the rev that was read, and the wire takes it', () => {
        const made = decide_problem(only(...TWENTY_FIVE), 'defer', '  After the release ');
        assert.ok(made.ok && made.action.action === 'defer');
        assert.deepEqual([made.action.id, made.action.if_rev, made.action.reason, made.action.group], [id_of(1), 1, 'After the release', true]);
        assert.equal(made.action.members!.length, 23);
        assert.ok(finding_action_schema.safeParse(made.action).success);
        const alone = decide_problem(only(finding(1)), 'defer', 'Later');
        assert.deepEqual(alone.ok && 'members' in alone.action && alone.action.members, []);
    });

    test('RESOLVE takes the fix that waits as its reason, and nothing else does', () => {
        const waits = only(finding(1), finding(2, { same_as: id_of(1), fix: claimed(5000) }));
        assert.equal(offered_reason(waits), `Fixed by ${PULL}`);
        const made = decide_problem(waits, 'resolve', ' ');
        assert.equal(made.ok && 'reason' in made.action && made.action.reason, `Fixed by ${PULL}`);
        const written = decide_problem(waits, 'resolve', 'I saw it work');
        assert.equal(written.ok && 'reason' in written.action && written.action.reason, 'I saw it work');
        assert.deepEqual(decide_problem(waits, 'dismiss', ''), { ok: false, error: 'Write a reason first.' });
        assert.deepEqual(decide_problem(only(finding(1)), 'resolve', ''), { ok: false, error: 'Write a reason first.' });
    });

    test('a fix that did not hold is not offered again, and a newer one is', () => {
        const back = (fix_at: number) => only(finding(1, { state: 'resolved', decided_at: 2000, fix: claimed(fix_at) }), finding(2, { same_as: id_of(1), created_at: 3000, seen_at: 3000 }));
        assert.equal(back(1500).standing, 'came_back');
        assert.equal(offered_reason(back(1500)), null);
        assert.equal(offered_reason(back(3500)), `Fixed by ${PULL}`);
        assert.equal(offered_reason(only(finding(1, { fix: claimed(1500), decided_at: 2000 }))), null, 'reopened after the fix');
        const long = { ...claimed(5000), ref: `https://example.test/${'a'.repeat(2025)}` };
        assert.equal(offered_reason(only(finding(1, { fix: long }))), null, 'too long to be a reason');
    });

    test('only what applies can be pressed, and says how many reports it is about', () => {
        const repeat_alone = only(finding(1, { state: 'resolved', decided_at: 2000, seen_at: 3000, repeats: 1 }));
        assert.equal(repeat_alone.standing, 'came_back');
        assert.deepEqual(presses_for(repeat_alone), [{ decision: 'reopen', enters: 1 }]);
        const mixed = only(finding(1, { state: 'resolved', decided_at: 2000 }), finding(2, { same_as: id_of(1), created_at: 3000 }));
        assert.deepEqual(presses_for(mixed), [
            { decision: 'resolve', enters: 1 }, { decision: 'defer', enters: 1 }, { decision: 'dismiss', enters: 1 }, { decision: 'reopen', enters: 1 },
        ]);
    });

    test('what moved since it was read is said by kind', () => {
        const read = revs_of(only(finding(1), finding(2, { same_as: id_of(1) }), finding(3, { same_as: id_of(1) })));
        assert.equal(change_since(read, only(finding(1), finding(2, { same_as: id_of(1) }), finding(3, { same_as: id_of(1) }))), null);
        const now = only(finding(1, { rev: 2 }), finding(3, { same_as: id_of(1) }), finding(4, { same_as: id_of(1) }), finding(5, { same_as: id_of(1) }));
        assert.equal(change_since(read, now), '2 reports joined, 1 report left, 1 report changed');
    });
});

describe('grouping by the operator', () => {
    const big = only(finding(1), finding(2, { same_as: id_of(1), rev: 4 }));
    const small = only(finding(7, { rev: 3 }));
    const older = only(finding(3));

    test('the most reported keeps its name, then the oldest, and the others join it at the rev that was read', () => {
        assert.equal(default_head([small, big]), big.id);
        assert.equal(default_head([small, older]), older.id);
        assert.equal(default_head([]), null);
        assert.deepEqual(group_problems([small, big], big.id), { ok: true, command: { do: 'group', under: big.id, findings: [{ id: small.id, if_rev: 3 }] } });
        // A head brings what is under it, so only the head is sent.
        assert.deepEqual(group_problems([small, big], small.id), { ok: true, command: { do: 'group', under: small.id, findings: [{ id: big.id, if_rev: 1 }] } });
    });

    test('one alone, one that was not read whole, an older bridge and too many are refused here', () => {
        const headless = only(finding(9, { same_as: id_of(8) }));
        const { same_as: _, ...old } = finding(6);
        const full = only(...Array.from({ length: FINDING_GROUP_MAX }, (_, i) => finding(100 + i, i ? { same_as: id_of(100) } : {})));
        for (const [selected, error] of [
            [[big], /two or more/], [[small, headless], /not read whole/], [[small, only(old)], /cannot group/], [[small, full], /at most 100/],
        ] as const) {
            const made = group_problems(selected, small.id === selected[0].id ? small.id : big.id);
            assert.match(made.ok ? '' : made.error, error);
        }
    });

    test('a report is taken out at its own rev', () => {
        assert.deepEqual(ungroup_action(finding(2, { rev: 4 })), { action: 'ungroup', id: id_of(2), if_rev: 4 });
    });
});

describe('what is said', () => {
    test('a pull request is named shortly, and anything else is not guessed at', () => {
        assert.equal(fix_text(PULL), 'example/shop#12');
        assert.equal(fix_text(`${PULL}/files`), 'example/shop#12');
        assert.equal(fix_text('https://example.test/pull/12'), 'https://example.test/pull/12');
        assert.equal(fix_text('a'.repeat(40)), 'a'.repeat(12));
        assert.equal(fix_text(`https://github.com/example/shop/commit/${'a'.repeat(40)}`), 'example/shop@aaaaaaa');
    });

    test('a link that opens something else is never named after the pull request it starts with', () => {
        for (const ref of [
            `${PULL}/../../../../other/tool/pull/9`,
            `${PULL}/%2e%2e/%2E%2E/%2e%2e/%2e%2e/other/tool/pull/9`,
            `${PULL}/..%2f..%2f..%2f..%2fother/tool/pull/9`,
            'https://github.com/../shop/pull/12',
            'https://github.com.example.test/example/shop/pull/12',
            'https://GitHub.com/example/shop/pull/12',
        ]) assert.equal(fix_text(ref), ref);
        assert.equal(fix_text(`${PULL}#issuecomment-1`), 'example/shop#12');
    });

    test('only a stored press reads as one', () => {
        const head = { target: id_of(1), rev: 1 };
        const error = 'the reason why';
        const lines: [FindingsOutcome, string][] = [
            [{ ...head, action: 'resolve', status: 'sending' }, 'Sending…'],
            [{ ...head, action: 'resolve', status: 'done', id: id_of(1), state: 'resolved' }, 'Recorded: Resolved.'],
            [{ ...head, action: 'ungroup', status: 'done', id: id_of(1), state: 'open' }, 'Taken out. It is a problem of its own now.'],
            [{ ...head, action: 'link', status: 'done', id: id_of(1), state: 'open' }, 'Fix linked. It resolves nothing until you do.'],
            [{ ...head, action: 'link', status: 'done', id: id_of(1), state: 'open', batch: { done: 3, of: 3 } }, 'Grouped: 3 joined it.'],
            [{ ...head, action: 'link', status: 'sending', batch: { done: 1, of: 3 } }, 'Grouping 2 of 3…'],
            [{ ...head, action: 'link', status: 'refused', error, batch: { done: 1, of: 3 } }, '1 of 3 joined, then it stopped. Not recorded: the reason why'],
            [{ ...head, action: 'resolve', status: 'group_conflict', error, current: [] }, 'Not recorded: the reason why'],
            [{ ...head, action: 'resolve', status: 'unknown', error }, 'Not confirmed: the reason why'],
        ];
        for (const [outcome, line] of lines) assert.equal(outcome_line(outcome), line);
    });
});
