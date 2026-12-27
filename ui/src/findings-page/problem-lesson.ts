/**
 * MAKE A LESSON about one open problem: how its reading stands, where its lesson would be given, and the press. What can be
 * read, and what a press may answer: owned by `schemas/src/lessons.ts` — see the note there. The words of an attempt are those of
 * a run's (`agent-rack/lessons-view.ts`), and how a section asks and sends is `agent-rack/section-reads.ts`.
 *
 * WHERE IS ASKED ONCE, and only for a problem that can be read: the bridge may look into the repositories for it. A problem names
 * none, so what it suggests is shown beside the button, and the operator can choose another.
 *
 * NOTHING IS DRAWN THAT IS NOT KNOWN. A bridge from before this answers 404, or 400 `invalid` when it has lessons and knows no
 * problem. Both are `missing`: no button, and nothing more is asked. So is a bridge whose switch is off.
 *
 * Free of the DOM: it runs under bare `node --test`.
 */
import { FIXES_ROUTE, fix_suggest_reply_schema, fixes_query } from '@tldrack/schemas/fixes.ts';
import {
    LESSONS_ACTION_ROUTE,
    LESSONS_ROUTE,
    LESSON_PROBLEM_REPORTS,
    lesson_can_reflect,
    lesson_conflict_reply_schema,
    lesson_error_reply_schema,
    lesson_problem_reply_schema,
    lesson_reflect_problem_reply_schema,
    lessons_query,
    type LessonProblem,
    type LessonReflectProblem,
} from '@tldrack/schemas/lessons.ts';

import type { PollerIoDeps } from '../agent-rack/plugin-poller.ts';
import { create_section_reads, error_text, only, read_failure } from '../agent-rack/section-reads.ts';
import type { BaseUrl } from '../agent-rack/worktree-client.ts';

/** How often it is read again: an attempt that runs ends at any moment. */
export const LESSON_RUNS_POLL_MS = 5_000;
export const LESSON_RESTS_POLL_MS = 30_000;
/** The bridge looks into the repositories for it. */
const SUGGEST_TIMEOUT_MS = 30_000;

/** Where its lesson would be given. `repository` is null when the bridge cannot tell. */
type LessonPlace =
    | { status: 'asking' }
    | { status: 'ready'; repository: string | null; repositories: readonly string[] }
    | { status: 'failed'; error: string };

export interface ProblemLessonView {
    status: 'loading' | 'ready' | 'missing' | 'failed';
    error?: string;
    /** Null until it was read, and when the store has no such finding. */
    problem: LessonProblem | null;
    /** Null while there is nothing to press. */
    place: LessonPlace | null;
    pressing: boolean;
    /** What came of the last press, when that is not plain from `problem`. */
    said: string;
}

export interface ProblemLesson {
    view: () => ProblemLessonView;
    make: (repository: string) => Promise<void>;
    /** Ask again where it belongs. */
    ask_place: () => Promise<void>;
    refresh: () => void;
    dispose: () => void;
}

export interface ProblemLessonDeps extends PollerIoDeps {
    base_url: BaseUrl;
    on_change: () => void;
    visible: () => boolean;
    /** The problem's head. */
    id: string;
}

export const can_make = (problem: LessonProblem | null): problem is LessonProblem =>
    problem !== null && problem.reports >= LESSON_PROBLEM_REPORTS && lesson_can_reflect(problem);

const NO_ANSWER = 'No answer. It may have been started: look at what shows here before you press again.';
const OTHER_ANSWER = 'the bridge answered about another problem';

export function create_problem_lesson(deps: ProblemLessonDeps): ProblemLesson {
    let status: ProblemLessonView['status'] = 'loading';
    let error: string | undefined;
    let problem: LessonProblem | null = null;
    let place: LessonPlace | null = null;
    let pressing = false;
    let said = '';

    const pace = (): number => (problem?.reflection?.state === 'running' ? LESSON_RUNS_POLL_MS : LESSON_RESTS_POLL_MS);
    const reads = create_section_reads({
        ...deps,
        enabled: () => status !== 'missing',
        on_failure: () => {},
        refusals: lesson_error_reply_schema,
        pace,
        poll: () => void poll(),
        signature: () => JSON.stringify([status, error, problem]),
        forget: () => {},
        forget_count: () => {},
    });

    /** Draw what stands now. An attempt that began or ended changes how soon it is read again. */
    function settle(next: LessonProblem | null): void {
        const before = pace();
        problem = next;
        if (pace() !== before) reads.restart();
        if (can_make(problem) && place === null) void ask_place();
    }

    async function poll(): Promise<void> {
        const get = () => reads.read(LESSONS_ROUTE, lessons_query({ problem: deps.id }), lesson_problem_reply_schema);
        await reads.ask_quiet('poll', get, (result) => {
            error = undefined;
            if (result.kind === 'ok') {
                status = 'ready';
                settle(result.reply.problem);
            } else if (result.kind !== 'failed' || result.code === 'invalid') {
                status = 'missing';
                problem = null;
                reads.restart();
            } else {
                status = 'failed';
                ({ error } = result);
            }
        });
    }

    async function ask_place(): Promise<void> {
        if (!reads.may_ask() || place?.status === 'asking') return;
        place = { status: 'asking' };
        deps.on_change();
        const result = only(
            await reads.read(FIXES_ROUTE, fixes_query({ suggest: [deps.id] }), fix_suggest_reply_schema, {
                timeout_ms: SUGGEST_TIMEOUT_MS,
            }),
            ({ suggested }) => suggested.length === 1 && suggested[0]?.subject === deps.id,
            OTHER_ANSWER
        );
        if (reads.is_disposed()) return;
        if (result.kind === 'ok') {
            const { suggested, repositories } = result.reply;
            place = { status: 'ready', repository: suggested[0]?.repository ?? null, repositories };
        } else {
            place = { status: 'failed', error: result.kind === 'missing' ? 'this bridge cannot tell' : result.error };
        }
        deps.on_change();
    }

    /** What an answer to the press means. It returns how the reading stands, when the bridge said. */
    function read_answer(code: number, body: unknown): LessonProblem | null {
        const done = code === 200 ? lesson_reflect_problem_reply_schema.safeParse(body).data : undefined;
        if (done) {
            said = done.replayed ? 'It was pressed already.' : '';
            return done.problem;
        }
        const conflict = code === 409 ? lesson_conflict_reply_schema.safeParse(body).data : undefined;
        if (conflict && 'problem' in conflict) {
            said = 'Not started: it was read meanwhile. This is how it stands now.';
            return conflict.problem;
        }
        // A success that cannot be read is no refusal.
        const failure = read_failure(lesson_error_reply_schema, code === 200 ? 0 : code, body, NO_ANSWER);
        said = failure.status === 'unknown' ? failure.error : `Not started: ${failure.error}`;
        return null;
    }

    async function make(repository: string): Promise<void> {
        if (pressing || !can_make(problem) || !reads.may_ask()) return;
        const action: LessonReflectProblem = { action: 'reflect_problem', problem: problem.problem, repository, if_rev: problem.rev };
        pressing = true;
        said = '';
        deps.on_change();
        const posted = await reads.post(LESSONS_ACTION_ROUTE, action);
        pressing = false;
        if (posted === null || reads.is_disposed()) return;
        if ('unsent' in posted) said = `Not started: ${error_text(posted.unsent)}`;
        else problem = read_answer(posted.status, posted.body) ?? problem;
        // A read that was asked before the press may be older than its answer.
        reads.restart();
        deps.on_change();
    }

    return {
        view: () => ({
            status,
            ...(error === undefined ? {} : { error }),
            problem,
            place: can_make(problem) ? place : null,
            pressing,
            said,
        }),
        make,
        ask_place,
        refresh: reads.restart,
        dispose: reads.controls.dispose,
    };
}
