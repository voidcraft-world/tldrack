/** MODELS DISAGREE's words, parts and cursor (`votes-model.ts`), over the invented rows the contract's fixture holds. */
import { readFileSync } from 'node:fs';
import { describe, test } from 'node:test';
import assert from 'node:assert/strict';

import { votesListSchema, type VotesRow, type VotesScore } from '@tldrack/schemas/laya-review.ts';

import {
    all_answers,
    grade_text,
    graded_text,
    sending_text,
    stays_in_sight,
    in_sections,
    next_ungraded,
    no_score_text,
    score_lines,
    sections_at,
    vote_result,
    votes_empty,
    type Voters,
} from '../../src/laya-review/votes-model.ts';
import { laya_review_href, view_from_search } from '../../src/laya-review/open.ts';

const FIXTURE = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/votes.json', import.meta.url), 'utf8'));
const LIST = votesListSchema.parse(FIXTURE.list_reply);
const ROW = LIST.rows[0]!;

const quiet = { why: null, since: null, waiting: null, dropped: null, last_vote_at: null };
type States = [NonNullable<Voters>['kev']['state'], NonNullable<Voters>['opus']['state']];
const voters = (...[kev, opus]: States): Voters => ({
    kev: { state: kev, ...quiet, memory_bytes: null },
    opus: { state: opus, ...quiet, calls_today: 0, votes_today: 0 },
});
const BOTH_ON = voters('waiting_for_batch', 'waiting_for_batch');

/** `null`: that voter has no answer. `open` undefined: not graded; null: a skip. */
function row(laya: boolean, kev: boolean | null, opus: boolean | null, open?: boolean | null, more: Partial<VotesRow> = {}): VotesRow {
    const answer = open === null ? 'skip' : 'agree';
    const operator = open === undefined ? null : ({ answer_id: 'a_0123456789abcdef', key: ROW.key, answer, open } as VotesRow['operator']);
    return {
        ...ROW,
        laya_checked: laya,
        kev: kev === null ? null : { ...ROW.kev!, checked: kev },
        opus: opus === null ? null : { ...ROW.opus!, checked: opus },
        waiting: [],
        operator,
        ...more,
    };
}
const line = (of: VotesRow, now: Voters = BOTH_ON) => all_answers(of, now).map(({ who, text }) => `${who} ${text}`);

describe('a turn', () => {
    test('shows every answer in one plain form, and never a warning', () => {
        assert.deepEqual(line(row(true, true, false)), ['Laya ✅', 'Kev ✅', 'Opus not ✅']);
        assert.deepEqual(line(row(false, true, null, undefined, { waiting: ['opus'] })), ['Laya not ✅', 'Kev ✅', 'Opus waiting']);
        assert.deepEqual(line(row(false, null, true)), ['Laya not ✅', 'Kev not asked', 'Opus ✅']);
        for (const { text, title } of all_answers(row(false, false, false), BOTH_ON)) assert.doesNotMatch(text + title, /⚠/);
        assert.match(all_answers(row(false, true, true, undefined, { done_threshold: null }), BOTH_ON)[0]!.title, /no ✅ cut then/);
    });

    test('does not name a voter that cannot run here, unless it answered', () => {
        assert.deepEqual(line(row(true, null, false), voters('unavailable', 'voting')), ['Laya ✅', 'Opus not ✅']);
        assert.deepEqual(line(row(true, false, null), voters('voting', 'unavailable')), ['Laya ✅', 'Kev not ✅']);
        assert.deepEqual(line(row(true, false, true), voters('unavailable', 'unavailable')), ['Laya ✅', 'Kev not ✅', 'Opus ✅']);
        assert.deepEqual(line(row(true, null, false), null), ['Laya ✅', 'Kev not asked', 'Opus not ✅']);
    });

    test('says nothing about agreement before its grade, and who was right after it', () => {
        assert.equal(vote_result(row(true, true, true)), null);
        assert.equal(vote_result(row(true, false, null)), null);
        assert.equal(vote_result(row(true, false, null, false)), 'Laya right');
        assert.equal(vote_result(row(true, true, false, true)), 'Opus right');
        assert.equal(vote_result(row(true, true, false, false)), 'Laya and Kev right');
        assert.equal(vote_result(row(true, null, false, true)), 'Opus right');
        assert.equal(vote_result(row(true, true, null, false)), 'both agreed · both right');
        assert.equal(vote_result(row(true, true, true, true)), 'all agreed · all wrong');
        assert.equal(vote_result(row(true, false, true, null)), 'not counted');
        assert.equal(vote_result(row(false, false, false, null)), 'all agreed · not counted');
    });
});

describe('the order', () => {
    const turn = (id: string, group: VotesRow['group'], open?: boolean) => row(true, true, false, open, { decision_id: id, group });
    const parts = (rows: VotesRow[]) => in_sections(rows, sections_at(rows)).map((part) => [part.head, part.rows.map((r) => r.decision_id).join('')]);

    test('what local models called done and Opus did not stands first, then the rest, then what is graded', () => {
        const rows = [turn('g', 'missed', true), turn('a', 'differ'), turn('b', 'missed'), turn('c', 'agreed'), turn('d', 'missed'), turn('e', 'differ')];
        assert.deepEqual(parts(rows), [
            ['LOCAL MODELS SAID ✅, OPUS DID NOT', 'bd'],
            ['MORE TURNS TO GRADE', 'ace'],
            ['GRADED', 'g'],
        ]);
    });

    test('a list of one kind has no heading, but for the missed ones', () => {
        assert.deepEqual(parts([turn('a', 'differ'), turn('b', 'agreed')]), [[null, 'ab']]);
        assert.deepEqual(parts([turn('a', 'missed')]), [['LOCAL MODELS SAID ✅, OPUS DID NOT', 'a']]);
        assert.deepEqual(parts([]), []);
    });

    test('a turn keeps its place while it is graded', () => {
        const rows = [turn('a', 'missed'), turn('b', 'differ')];
        const graded = [turn('a', 'missed', true), rows[1]!];
        assert.equal(in_sections(graded, sections_at(rows))[0]?.rows[0]?.decision_id, 'a');
    });
});

describe('what a graded turn says', () => {
    const rows = LIST.rows.slice(0, 5).map((row) => ({ ...row, operator: null }));
    const graded = (answer: Partial<NonNullable<VotesRow['operator']>>) => ({ band: 'done' as const, operator: { answer_id: 'a', answer: 'agree', open: false, ...answer } as VotesRow['operator'] });

    test('the grade in words, without the mark of its button', () => {
        assert.equal(grade_text(rows[0]!), null);
        const said = [graded({}), graded({ needs: 'read' }), graded({ open: true, needs: 'running' }), graded({ open: true, needs: 'you' }), graded({ open: true }), graded({ answer: 'skip', open: null })];
        assert.deepEqual(said.map(grade_text), ['DONE', 'READ', 'RUNNING', 'NEEDS YOU', 'OPEN', 'SKIP'].map((word) => `✓ You: ${word}`));
        assert.deepEqual((['you', 'done'] as const).map(sending_text), ['Sending NEEDS YOU…', 'Sending DONE…']);
    });

    test('how many are graded and how many wait', () => {
        assert.equal(graded_text(rows), `0 graded · ${rows.length} to grade`);
        assert.equal(graded_text([...rows, graded({})]), `1 graded · ${rows.length} to grade`);
    });

    test('it stays in sight above a next one that is near below it', () => {
        const [a, b, , , e] = rows.map(({ decision_id }) => decision_id) as [string, string, string, string, string];
        assert.deepEqual([stays_in_sight(rows, a, b), stays_in_sight(rows, a, e), stays_in_sight(rows, b, a)], [true, false, false]);
    });
});

describe('the score', () => {
    type Pair = [turns: number, differ: number, laya: number, other: number, agreed: number, right: number, wrong: number];
    const NONE: Pair = [0, 0, 0, 0, 0, 0, 0];
    const pair = ([turns, differ, laya_right, , agreed, both_right, both_wrong]: Pair) => ({
        turns,
        differ: { turns: differ, laya_right },
        agreed: { turns: agreed, both_right, both_wrong },
    });
    const score = (kev: Pair, opus: Pair, all = [0, 0, 0, 0, 0]): VotesScore => {
        const [turns = 0, differ = 0, laya_right = 0, kev_right = 0, opus_right = 0] = all;
        const two = pair(kev);
        const other = pair(opus);
        return {
            kev: { ...two, differ: { ...two.differ, kev_right: kev[3] } },
            opus: { ...other, differ: { ...other.differ, opus_right: opus[3] } },
            all: { turns, differ: { turns: differ, laya_right, kev_right, opus_right }, agreed: { turns: 0, all_right: 0, all_wrong: 0 } },
        };
    };
    const texts = (of: VotesScore) => score_lines(of).map(({ text }) => text);

    test('leads with all three once one of theirs is graded, and says the rest in sentences', () => {
        const [top] = score_lines(LIST.score!);
        assert.equal(top?.text, 'Right: Laya 1 · Kev 3 · Opus 3');
        assert.match(top?.title ?? '', /^Laya, Kev, Opus: 10 turns .* differ on 6\..* 2 sampled .* 1 right and 1 wrong\..*no proof/);
        assert.deepEqual(texts(score([9, 4, 1, 2, 0, 0, 0], [9, 5, 2, 3, 0, 0, 0], [7, 3, 1, 1, 1])), [
            'Right: Laya 1 · Kev 1 · Opus 1',
            'Right: Laya 2 · Opus 3',
            'Right: Laya 1 · Kev 2',
        ]);
    });

    test('has a line with one voter alone, Opus as well as Kev', () => {
        assert.deepEqual(texts(score(NONE, [9, 4, 1, 2, 3, 1, 0])), ['Right: Laya 1 · Opus 2']);
        assert.deepEqual(texts(score([9, 4, 0, 1, 3, 1, 0], NONE)), ['Right: Laya 0 · Kev 1']);
    });

    test('has none before a disagreement is graded', () => {
        assert.deepEqual(texts(score([14, 4, 0, 0, 5, 0, 0], NONE)), []);
        assert.deepEqual(texts(score([14, 4, 0, 0, 5, 1, 0], NONE)), [], 'an agreed one alone says nothing of who was right');
        assert.equal(no_score_text(score(NONE, NONE)), 'No score yet: it counts the disagreements you grade');
        assert.match(no_score_text(null), /cannot be read/);
    });

    test('an empty list says why, and how to turn a voter on only while none is', () => {
        const nothing = score(NONE, NONE);
        assert.equal(votes_empty(nothing, null).head, 'NOTHING TO SHOW YET');
        assert.match(votes_empty(nothing, voters('off', 'off')).why, /Kev and Opus are off: turn one on with the Votes button/);
        assert.match(votes_empty(nothing, voters('unavailable', 'off')).why, / Opus is off: turn it on with the Votes button/);
        assert.match(votes_empty(nothing, BOTH_ON).why, /^Kev and Opus answer/);
        assert.doesNotMatch(votes_empty(nothing, voters('unavailable', 'off')).why, /Kev/, 'no word of a voter that cannot run here');
        for (const now of [null, BOTH_ON, voters('off', 'voting'), voters('unavailable', 'voting')])
            assert.doesNotMatch(votes_empty(nothing, now).why, /Votes button/);
        assert.match(votes_empty(score(NONE, [9, 0, 0, 0, 0, 0, 0]), null).why, /same answer on every turn/);
        assert.match(votes_empty(score(NONE, [9, 2, 1, 1, 1, 1, 0]), null).why, /aged out/);
        assert.equal(votes_empty(null, null).head, 'THE VOTES CANNOT BE READ');
    });
});

test('the cursor goes to the next ungraded turn below, then back to the first one above', () => {
    const rows = (['a', 'b', 'c'] as const).map((id) => row(true, false, null, id === 'b' ? false : undefined, { decision_id: id }));
    const next = (id: string | null, of = rows) => next_ungraded(of, id)?.decision_id ?? null;
    assert.deepEqual([next(null), next('a'), next('c')], ['a', 'c', 'a']);
    assert.equal(next('a', rows.slice(0, 2)), null, 'the turn just graded is not its own next');
});

test('the view has a link of its own, and the one from before Opus still opens it', () => {
    const session = { name: 'invented-session', since: null };
    assert.equal(laya_review_href(undefined, 'votes', { order: 'edge', session, stratum: 'sample' }), '/review.html?view=votes');
    assert.equal(view_from_search('?view=votes'), 'votes');
    assert.equal(view_from_search('?view=kev'), 'votes');
    assert.equal(view_from_search('?view=other'), 'deck');
});
