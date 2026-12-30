/**
 * One grade on one listed turn, and its undo: what the review page's two lists (`LayaRecentList.vue`, `LayaVotesList.vue`)
 * do on a press. The verdict's encoding: owned by `recent-model.ts` `answer_request` — see the note there. Each list keeps
 * where its cursor goes next.
 *
 * A CHANGED MIND takes the live answer back first: the log keeps both, as the deck's UNDO does. A REFERENCE THAT MOVED is
 * asked again once, with the fresh card's: the verdict is the operator's own words, and only its agree/flip encoding moves
 * with the reference. ANSWERED ELSEWHERE (the deck, another tab, the phone) is shown as it is.
 */
import { nextTick, ref, type Ref } from 'vue';
import type { ReviewAnswerRequest, ReviewRecentRow } from '@tldrack/schemas/laya-review.ts';

import { fail_text, post_review_answer, post_review_undo } from '../decide/laya-review-client.ts';
import { answer_request, operator_verdict, with_answer, type RecentVerdict } from './recent-model.ts';

type LiveAnswer = NonNullable<ReviewRecentRow['operator']>;

export interface RowGradesDeps<Row extends ReviewRecentRow> {
    rows: Ref<Row[]>;
    surface: () => string;
    /** The door each grade names in the operator's log, for a list whose turns are no fair sample (`review_log.py`: VIA). */
    via?: ReviewAnswerRequest['via'];
    in_flight: Ref<boolean>;
    status_line: Ref<{ ok: boolean; text: string } | null>;
    /** What holds the drawn grade group: a grade pressed from the keyboard finds its button there again once the cursor moved. */
    host: () => HTMLElement | null;
}

export function use_row_grades<Row extends ReviewRecentRow>({ rows, surface, via, in_flight, status_line, host }: RowGradesDeps<Row>) {
    const undo_stack = ref<{ answer_id: string; key: string }[]>([]);

    /** The same grade button on the group's new place, once it has mounted (its Teleport is `defer`). */
    async function restore_focus(verdict: RecentVerdict): Promise<void> {
        await nextTick();
        host()?.querySelector<HTMLButtonElement>(`.lr-grades [data-verdict="${verdict}"]`)?.focus({ preventScroll: true });
    }

    /** `before` is read as the answer lands and before any row takes it (the answer can move the row out of what is shown);
     *  `then` gets it back with the answer, the buttons still held. */
    async function grade<Before>(
        row: Row,
        verdict: RecentVerdict,
        before: () => Before,
        then: (was: Before, answer: LiveAnswer) => Promise<void> | void
    ): Promise<void> {
        if (in_flight.value || operator_verdict(row) === verdict) return;
        // The group is drawn on the cursor turn, so moving the cursor re-creates it: focus would fall to <body>.
        const refocus = (document.activeElement as HTMLElement | null)?.closest('.lr-grades') ? verdict : null;
        in_flight.value = true;
        status_line.value = null;
        try {
            if (row.operator) {
                const undone = await post_review_undo({ surface: surface(), answer_id: row.operator.answer_id });
                if (!undone.ok && undone.code !== 'already_undone' && undone.code !== 'unknown_answer') {
                    status_line.value = { ok: false, text: fail_text(undone) };
                    return;
                }
                undo_stack.value = undo_stack.value.filter((item) => item.answer_id !== row.operator?.answer_id);
                rows.value = with_answer(rows.value, row.key, null);
            }
            let reference = row.reference_open;
            for (let attempt = 0; attempt < 2; attempt++) {
                const request = answer_request(row, surface(), verdict, reference);
                if (!request) return;
                const got = await post_review_answer(via ? { ...request, via } : request);
                if (got.ok && got.data.answer) {
                    const answer = got.data.answer;
                    const was = before();
                    rows.value = with_answer(rows.value, row.key, answer);
                    undo_stack.value = [...undo_stack.value, { answer_id: answer.answer_id, key: row.key }];
                    await then(was, answer);
                    return;
                }
                if (!got.ok && got.code === 'reference_changed' && got.body?.card) {
                    reference = got.body.card.reference.open;
                    continue;
                }
                if (!got.ok && got.code === 'already_answered' && got.body?.answer) {
                    rows.value = with_answer(rows.value, row.key, got.body.answer);
                }
                status_line.value = { ok: false, text: got.ok ? got.data.message : fail_text(got) };
                return;
            }
        } finally {
            in_flight.value = false;
            if (refocus) void restore_focus(refocus);
        }
    }

    /** Take this list's last answer back. `then` gets the key it was on, for the cursor. */
    async function undo(then: (key: string) => void): Promise<void> {
        const top = undo_stack.value.at(-1);
        if (!top || in_flight.value) return;
        in_flight.value = true;
        try {
            const got = await post_review_undo({ surface: surface(), answer_id: top.answer_id });
            if (got.ok || got.code === 'already_undone' || got.code === 'unknown_answer') {
                undo_stack.value = undo_stack.value.slice(0, -1);
                rows.value = with_answer(rows.value, top.key, null);
                then(top.key);
                status_line.value = { ok: true, text: 'Answer taken back' };
            } else {
                status_line.value = { ok: false, text: fail_text(got) };
            }
        } finally {
            in_flight.value = false;
        }
    }

    return { undo_stack, grade, undo };
}
