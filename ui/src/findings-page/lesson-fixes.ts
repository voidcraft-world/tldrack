/**
 * A lesson as the subject of a fix job (`fix-rows.ts`), and MARK FIXED over one or many (`ResolveFixed.vue`). A claim is some
 * session's word that a pull request turns the lesson into code, and `applied` is the operator's: owned by
 * `schemas/src/lessons.ts` — see the notes there.
 *
 * ONE THAT CAME BACK IS TO DO AGAIN, by the bridge's word (`back`) and never by what this page would make of its counts. Its fix is
 * the change that did not hold, until a newer claim waits. A bridge from before that says no `back`: such a lesson stays done.
 *
 * A bridge from before a lesson could be applied sends no `claim`. Then nothing is offered, and nothing is said of its fix.
 *
 * Pure: it runs under bare `node --test`.
 */
import { fix_lesson_standing } from '@tldrack/schemas/fixes.ts';
import type { LessonRecord } from '@tldrack/schemas/lessons.ts';

import type { LessonsCommand, LessonsOutcome } from '../agent-rack/lessons-client.ts';
import { came_back_text, lesson_line, outcome_text, recurring_text, standing_word } from '../agent-rack/lessons-view.ts';
import type { FixSubject } from './fix-rows.ts';
import type { FixedRow } from './resolve-fixed.ts';
import { send_in_turn, type SendJob, type SendSettled, type SentInTurn, type TurnRules } from './send-in-turn.ts';

/** A claim that the operator has not answered: on a kept or paused lesson, or newer than the change that did not hold. */
const has_claim_that_waits = ({ state, claim, back }: LessonRecord): boolean =>
    Boolean(claim) && (state === 'kept' || state === 'paused' || back === 'applied_fix_waits');

/** `now` is this browser's clock in whole seconds, and only words a lesson as expired. */
export function lesson_subject(lesson: LessonRecord, now: number): FixSubject {
    const { id, rev, state, claim, applied, back } = lesson;
    const is_kept = state === 'kept' || state === 'paused';
    const is_known = claim !== undefined;
    const waits = has_claim_that_waits(lesson);
    const change = (waits ? claim : applied) ?? null;
    return {
        id,
        names: [id],
        line: lesson_line(lesson),
        about: recurring_text(lesson) ?? lesson.repository,
        rev,
        revs: { [id]: rev },
        changed: (read) => (read[id] === rev ? null : 'the lesson changed'),
        standing: fix_lesson_standing(lesson),
        word: standing_word(lesson, now),
        beside: came_back_text(lesson, String) === null ? '' : ' · came back',
        rest: back || (is_kept && is_known) ? 'todo' : applied ? 'done' : null,
        settled: !back && (state === 'retired' || state === 'dropped'),
        settled_at: null, // only the operator marks a lesson fixed
        startable: is_known,
        fix: change && { ref: change.link, at: change.at },
        waits,
        settles: waits,
    };
}
export const lesson_subjects = (lessons: readonly LessonRecord[], now: number): FixSubject[] =>
    lessons.map((lesson) => lesson_subject(lesson, now));

/** MARK FIXED, at the rev that was read and with the change it is claimed to have become. Null: it has none that waits. */
export function make_applied(lesson: LessonRecord): LessonsCommand | null {
    const { id, rev, claim } = lesson;
    return claim && has_claim_that_waits(lesson) ? { do: 'send', action: { action: 'applied', id, if_rev: rev, link: claim.link } } : null;
}

const LESSONS_TURN: TurnRules<LessonsOutcome> = {
    is_stored: ({ status }) => status === 'done',
    why: outcome_text,
    // About this lesson and no other: it moved, it is gone, or it is settled.
    passes_over: (outcome) =>
        outcome.status === 'conflict' ||
        (outcome.status === 'refused' && (outcome.code === 'unknown_lesson' || outcome.code === 'bad_transition')),
};

/** Mark the rows that are ticked, one press each. When it stops: owned by `send-in-turn.ts`. */
export function mark_ticked(
    rows: readonly FixedRow[],
    lessons: readonly LessonRecord[],
    send: SendSettled<LessonsCommand, LessonsOutcome>,
    on_row?: (row: FixedRow) => boolean | void
): Promise<SentInTurn<FixedRow>> {
    const by_id = new Map(lessons.map((lesson) => [lesson.id, lesson]));
    const jobs = rows.flatMap((row): SendJob<FixedRow, LessonsCommand>[] => {
        const lesson = row.ticked ? by_id.get(row.id) : undefined;
        const command = lesson && make_applied(lesson);
        return command ? [{ key: row, commands: [command] }] : [];
    });
    return send_in_turn(jobs, send, LESSONS_TURN, on_row);
}
