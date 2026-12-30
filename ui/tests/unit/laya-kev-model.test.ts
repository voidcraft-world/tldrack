/** KEV ≠ LAYA's words and cursor (`kev-model.ts`), over the invented rows the contract's fixture holds. */
import { readFileSync } from 'node:fs';
import { describe, test } from 'node:test';
import assert from 'node:assert/strict';

import { kevDifferenceRowSchema, type KevDifferenceRow, type KevScore } from '@tldrack/schemas/laya-review.ts';

import { both_answers, kev_empty, kev_result, next_ungraded, no_score_text, score_text } from '../../src/laya-review/kev-model.ts';
import { laya_review_href, view_from_search } from '../../src/laya-review/open.ts';

const FIXTURE = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/kev-votes.json', import.meta.url), 'utf8'));
const ROW: KevDifferenceRow = kevDifferenceRowSchema.parse(FIXTURE.list_reply.rows[0]);

function row(laya: boolean, kev: boolean, open?: boolean | null, id = ROW.decision_id): KevDifferenceRow {
    const answer = open === null ? 'skip' : 'agree';
    const operator = open === undefined ? null : ({ answer_id: 'a_0123456789abcdef', key: ROW.key, answer, open } as KevDifferenceRow['operator']);
    return { ...ROW, decision_id: id, laya_checked: laya, kev: { ...ROW.kev, checked: kev }, operator };
}
const score = (differ: [number, number, number], agreed: [number, number, number], turns = 40): KevScore => ({
    turns,
    differ: { turns: differ[0], kev_right: differ[1], laya_right: differ[2] },
    agreed: { turns: agreed[0], both_right: agreed[1], both_wrong: agreed[2] },
});

describe('a turn', () => {
    test('shows both answers as a checkmark or not, and never a warning', () => {
        assert.deepEqual(both_answers(row(true, false)).map(({ who, text }) => `${who} ${text}`), ['Laya ✅', 'Kev not ✅']);
        assert.deepEqual(both_answers(row(false, true)).map(({ who, text }) => `${who} ${text}`), ['Laya not ✅', 'Kev ✅']);
        for (const { text, title } of both_answers(row(false, false))) assert.doesNotMatch(text + title, /⚠/);
        assert.match(both_answers({ ...row(false, true), done_threshold: null })[0].title, /no ✅ cut then/);
    });

    test('says nothing about agreement before its grade', () => {
        assert.equal(kev_result(row(true, true)), null);
        assert.equal(kev_result(row(true, false)), null);
    });

    test('says who was right after it', () => {
        assert.equal(kev_result(row(true, false, false)), 'Laya right');
        assert.equal(kev_result(row(true, false, true)), 'Kev right');
        assert.equal(kev_result(row(false, true, false)), 'Kev right');
        assert.equal(kev_result(row(false, true, true)), 'Laya right');
        assert.equal(kev_result(row(true, true, false)), 'both agreed · both right');
        assert.equal(kev_result(row(true, true, true)), 'both agreed · both wrong');
        assert.equal(kev_result(row(true, false, null)), 'not counted');
        assert.equal(kev_result(row(false, false, null)), 'both agreed · not counted');
    });
});

describe('the score line', () => {
    test('names who was right where they differ, then the agreed sample', () => {
        const text = score_text(score([23, 12, 7], [8, 5, 1]));
        assert.equal(text?.differ, 'Kev right 12 · Laya right 7');
        assert.equal(text?.agreed, 'both right 5 · both wrong 1');
        assert.match(text?.title ?? '', /19 of the 23 turns .* 6 of 8 sampled .*40 compared.*no proof/);
        assert.equal(score_text(score([3, 1, 0], [1, 0, 0]))?.agreed, null, 'no half before one of it is graded');
    });

    test('is a plain line before the first grade', () => {
        assert.equal(score_text(score([3, 0, 0], [1, 0, 0])), null);
        assert.equal(no_score_text(score([3, 0, 0], [1, 0, 0], 14)), 'Nothing graded yet · 14 turns compared, 3 differ');
        assert.equal(no_score_text(score([0, 0, 0], [0, 0, 0], 1)), 'Nothing graded yet · 1 turn compared, 0 differ');
        assert.match(no_score_text(null), /cannot be read/);
    });

    test('agrees with the hand-counted set both languages read', () => {
        assert.equal(score_text(FIXTURE.score.score)?.differ, 'Kev right 3 · Laya right 2');
        assert.equal(score_text(FIXTURE.score.score)?.agreed, 'both right 1 · both wrong 1');
    });
});

test('an empty list says why, and how to turn Kev on only while it is off', () => {
    const none = score([0, 0, 0], [0, 0, 0], 0);
    const off = { state: 'off', why: null, memory_bytes: null } as const;
    assert.equal(kev_empty(none, null).head, 'NOTHING TO COMPARE YET');
    assert.doesNotMatch(kev_empty(none, { ...off, state: 'on' }).why, /turn it on/);
    assert.match(kev_empty(none, off).why, /turn it on with the Kev button/);
    assert.match(kev_empty(score([0, 0, 0], [0, 0, 0], 9), null).why, /all 9 turns/);
    assert.match(kev_empty(score([2, 1, 1], [1, 1, 0], 9), null).why, /aged out/);
    assert.equal(kev_empty(null, null).head, 'THE VOTES CANNOT BE READ');
});

test('the cursor goes to the next ungraded turn below, then back to the first one above', () => {
    const rows = [row(true, false, undefined, 'a'), row(true, false, false, 'b'), row(true, false, undefined, 'c')];
    const next = (id: string | null, of = rows) => next_ungraded(of, id)?.decision_id ?? null;
    assert.deepEqual([next(null), next('a'), next('c')], ['a', 'c', 'a']);
    assert.equal(next('a', rows.slice(0, 2)), null, 'the turn just graded is not its own next');
});

test('the view has a link of its own, which carries nothing of the RECENT list', () => {
    const session = { name: 'invented-session', since: null };
    assert.equal(laya_review_href(undefined, 'kev', { order: 'edge', session, stratum: 'sample' }), '/review.html?view=kev');
    assert.equal(view_from_search('?view=kev'), 'kev');
    assert.equal(view_from_search('?view=other'), 'deck');
});
