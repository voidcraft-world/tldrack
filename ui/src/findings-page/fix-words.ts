/**
 * What the page says of a fix job, where a problem and a lesson differ: RESOLVE ALL FIXED, or MARK ALL FIXED. FIX is one word for both.
 * Everything else of the two is one mechanism: owned by `fix-rows.ts`, `fix-jobs.ts` and `resolve-fixed.ts`.
 */
import type { FixOutcome, FixSubjectKind } from '@tldrack/schemas/fixes.ts';

import type { FixStage } from './fix-rows.ts';
import { counted } from './problems-view.ts';

type LeftWords = Readonly<Record<Exclude<FixOutcome, 'queued'>, string>>;

export interface FixWords {
    kind: FixSubjectKind;
    /** The press that starts a job, and what the job is called. */
    go: string;
    job: string;
    /** What each agent does, in the box that starts it, and what is left to the operator after an ordinary job. */
    does: string;
    leaves: string;
    /** Before the agent's own reason. */
    cannot: string;
    /** Why no job can be started on it now, by its stage. */
    taken: Readonly<Record<FixStage, string>>;
    /** Why a subject of a press got no job. */
    left: LeftWords;
    /** The press that settles every one whose pull request has landed. */
    settle: {
        all: string;
        about: string;
        /** On the button, over `count` of them. */
        press: (count: number) => string;
        doing: string;
        unread: string;
        /** What is recorded with each. */
        records: string;
        none: string;
        again: string;
        done: (done: number, of: number) => string;
        /** The press that goes on after a stop. */
        go_on: string;
    };
}

const LEFT: LeftWords = {
    off: 'its part of the rack is switched off',
    unknown_subject: 'it is not in the store any more',
    has_job: 'a fix job has it already',
    stale_rev: 'it changed since you read it',
    bad_state: 'it is settled, or grouped under another one',
    unknown_repository: 'the rack does not serve that repository now',
    full: 'there is no room for another fix on it',
};

export const PROBLEM_WORDS: FixWords = {
    kind: 'problem',
    go: 'FIX',
    job: 'fix job',
    does: 'It works in a new worktree and ends with a pull request.',
    leaves: 'Nothing is merged or resolved by it.',
    cannot: 'The agent could not fix it',
    taken: {
        todo: 'Its main report was not read.',
        working: 'A fix job has it already.',
        ready: 'It has a fix that waits for you.',
        done: 'It is resolved.',
    },
    left: LEFT,
    settle: {
        all: 'RESOLVE ALL FIXED',
        about: 'Shows every problem that waits with a fix. It resolves nothing yet.',
        press: (count) => `RESOLVE ${count}`,
        doing: 'Resolving',
        unread: 'Every finding has to be read before these can be resolved…',
        records: 'The fix is the reason that is recorded.',
        none: 'No problem waits with a fix.',
        again: 'Tick it to resolve it as it is now.',
        done: (done, of) => `Resolved ${done} of ${counted(of, 'problem')}.`,
        go_on: 'RESOLVE',
    },
};

export const LESSON_WORDS: FixWords = {
    kind: 'lesson',
    go: 'FIX',
    job: 'fix job',
    does: 'It turns the lesson into a script, a test, a hook or a skill, in a new worktree, and ends with a pull request.',
    leaves: 'You merge the pull request. The rack marks the lesson fixed after verifying the merge.',
    cannot: 'The agent could not fix it',
    taken: {
        todo: 'This bridge cannot fix it.',
        working: 'A fix job has it already.',
        ready: 'It has a pull request that waits for you.',
        done: 'It is fixed.',
    },
    left: {
        ...LEFT,
        bad_state: 'it is not kept or paused any more',
    },
    settle: {
        all: 'MARK ALL FIXED',
        about: 'Shows every lesson that waits with a pull request. It marks nothing yet.',
        press: (count) => `MARK ${count} FIXED`,
        doing: 'Marking',
        unread: 'Every lesson has to be read before these can be marked…',
        records: 'The pull request takes the place of the lesson, and no later step is given it.',
        none: 'No lesson waits with a pull request.',
        again: 'Tick it to mark it as it is now.',
        done: (done, of) => `Marked ${done} of ${counted(of, 'lesson')} fixed.`,
        go_on: 'MARK',
    },
};
