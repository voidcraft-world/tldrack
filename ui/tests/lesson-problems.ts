/** The exchange about problems (`schemas/tests/fixtures/lesson-problems.json`), as the page's tests replay it. */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import type { LessonDetailReply, LessonPageReply, LessonProblem } from '@tldrack/schemas/lessons.ts';

const { steps } = JSON.parse(readFileSync(join(import.meta.dirname, '../../schemas/tests/fixtures/lesson-problems.json'), 'utf8')) as {
    steps: { note: string; status?: number; reply?: unknown }[];
};

/** What the bridge answered at the step with this note. */
export function answer(note: string): { status: number; body: unknown } {
    const found = steps.find((one) => one.note === note);
    assert.ok(found?.status, `the exchange has a step "${note}" with an answer`);
    return { status: found.status, body: found.reply };
}
const problem_at = (note: string): LessonProblem => (answer(note).body as { problem: LessonProblem }).problem;

export const TWO_REPORTS = problem_at('A problem with two reports, never read');
/** Its first attempt, which is queued. */
export const QUEUED = problem_at('MAKE A LESSON');
export const NEVER_READ: LessonProblem = { ...TWO_REPORTS, reports: 3 };
/** Its attempt was cut off, and it can be pressed again. */
export const CUT_OFF: LessonProblem = {
    ...QUEUED,
    reports: 4,
    reflection: { ...QUEUED.reflection!, state: 'failed', reason: 'interrupted', ended_at: QUEUED.reflection!.started_at + 40 },
};
export const TAUGHT = problem_at('The problem that has its lesson');
export const READING: LessonProblem = {
    ...QUEUED,
    reflection: { ...QUEUED.reflection!, sent_at: QUEUED.reflection!.started_at, packet_digest: TAUGHT.reflection!.packet_digest },
    session: 'vc-7',
};
export const DRAFT_OF_A_PROBLEM = answer('The draft of a problem').body as LessonDetailReply;
export const TAUGHT_AGAIN = (answer('The lesson that two problems taught').body as LessonPageReply).lessons[0]!;
export const CAME_BACK = (answer('The applied lesson that came back').body as LessonDetailReply).lesson!;
