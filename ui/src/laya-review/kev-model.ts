/**
 * KEV ≠ LAYA: what the review page says of each turn, of the score and of an empty list. Pure, so it runs under bare
 * `node --test`; `LayaKevList.vue` owns only the fetches and the DOM. What is compared, what counts, the agreed sample and
 * the score itself: owned by plugins/laya/laya_bridge/kev_votes.py — see the note there.
 *
 * THE CHECKMARK IS ALL THAT IS SHOWN of either answer: ✅ or "not ✅", never a ⚠️, for which Kev has no tested cut.
 *
 * AN AGREED TURN IS NAMED ONLY AFTER ITS GRADE. The list mixes in a few turns where both gave the same answer. Ungraded, such
 * a row is drawn like every other, in the same words and colours; `kev_result` says what it was once it has a grade.
 */
import type { KevDifferenceRow, KevLiveStatus, KevScore } from '@tldrack/schemas/laya-review.ts';

import { WORK_DONE_EMOJI } from '../config/terminal-status-flags.ts';
import { operator_verdict } from './recent-model.ts';

type Answers = Pick<KevDifferenceRow, 'laya_checked' | 'kev' | 'p' | 'done_threshold'>;

export interface ShownAnswer {
    who: 'Laya' | 'Kev';
    text: string;
    title: string;
}

function shown_answer(who: ShownAnswer['who'], checked: boolean, p: number, cut: number | null): ShownAnswer {
    const text = checked ? WORK_DONE_EMOJI.done : `not ${WORK_DONE_EMOJI.done}`;
    const rule = cut === null ? `it had no ${WORK_DONE_EMOJI.done} cut then` : `${WORK_DONE_EMOJI.done} is under ${cut.toFixed(2)}`;
    return { who, text, title: `${who}: ${checked ? 'the work is done' : 'not surely done'} · open-work score ${p.toFixed(3)}, ${rule}` };
}

/** Both answers, always in this order. */
export function both_answers(row: Answers): [ShownAnswer, ShownAnswer] {
    return [
        shown_answer('Laya', row.laya_checked, row.p, row.done_threshold),
        shown_answer('Kev', row.kev.checked, row.kev.p, row.kev.cut),
    ];
}

/** What the grade made of the two answers; null while the turn has none. */
export function kev_result(row: Pick<KevDifferenceRow, 'laya_checked' | 'kev' | 'operator'>): string | null {
    if (operator_verdict(row) === null) return null;
    const agreed = row.laya_checked === row.kev.checked;
    const is_open = row.operator?.open;
    if (typeof is_open !== 'boolean') return agreed ? 'both agreed · not counted' : 'not counted';
    const kev_right = row.kev.checked !== is_open;
    if (agreed) return kev_right ? 'both agreed · both right' : 'both agreed · both wrong';
    return kev_right ? 'Kev right' : 'Laya right';
}

// ── the score ────────────────────────────────────────────────────────────────

export interface ScoreText {
    differ: string;
    /** The agreed sample's half; null before one of it is graded. */
    agreed: string | null;
    title: string;
}

/** `Kev right 12 · Laya right 7`, then `both right 5 · both wrong 1`. Null while nothing is graded. */
export function score_text(score: KevScore): ScoreText | null {
    const { differ, agreed } = score;
    const graded = differ.kev_right + differ.laya_right;
    const sampled = agreed.both_right + agreed.both_wrong;
    if (graded + sampled === 0) return null;
    return {
        differ: `Kev right ${differ.kev_right} · Laya right ${differ.laya_right}`,
        agreed: sampled ? `both right ${agreed.both_right} · both wrong ${agreed.both_wrong}` : null,
        title:
            `You graded ${graded} of the ${differ.turns} turns where they differ, and ${sampled} of ${agreed.turns} sampled where they agree` +
            ` (${score.turns} compared). Both answers are in sight while you grade, so this is a guide and no proof.`,
    };
}

/** What stands in the score's place before the first grade. */
export function no_score_text(score: KevScore | null): string {
    if (score === null) return 'The score cannot be read now';
    return `Nothing graded yet · ${score.turns} ${score.turns === 1 ? 'turn' : 'turns'} compared, ${score.differ.turns} differ`;
}

// ── an empty list ────────────────────────────────────────────────────────────

/** Why the list has no turn, and what fills it. `status` null: the bridge did not say what Kev is doing. */
export function kev_empty(score: KevScore | null, status: KevLiveStatus | null): { head: string; why: string } {
    if (score === null)
        return { head: 'THE VOTES CANNOT BE READ', why: 'The bridge could not read the saved votes. Nothing was lost by asking.' };
    const off = status?.state === 'off' ? ' Kev is off: turn it on with the Kev button beside Settings on the rack.' : '';
    if (score.turns === 0) {
        return { head: 'NOTHING TO COMPARE YET', why: `Kev votes on each agent turn that finishes while it is on.${off}` };
    }
    // The score outlives the list: a turn whose text has aged out leaves the list and keeps its grade in the score.
    if (score.differ.turns > 0)
        return { head: 'NOTHING LEFT TO SHOW', why: `The text of every turn where they differed has aged out.${off}` };
    const turns = score.turns === 1 ? 'the one turn' : `all ${score.turns} turns`;
    return { head: 'NO DIFFERENCE YET', why: `Kev and Laya gave the same answer on ${turns} compared so far.${off}` };
}

// ── the cursor ───────────────────────────────────────────────────────────────

/** The next turn with no grade after `id`, else the first one before it; null when every listed turn has one. */
export function next_ungraded<Row extends Pick<KevDifferenceRow, 'decision_id' | 'operator'>>(
    rows: readonly Row[],
    id: string | null
): Row | null {
    const at = rows.findIndex((row) => row.decision_id === id);
    const from_here = [...rows.slice(at + 1), ...rows.slice(0, at + 1)];
    return from_here.find((row) => row.decision_id !== id && operator_verdict(row) === null) ?? null;
}
