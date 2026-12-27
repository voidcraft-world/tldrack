/**
 * Many presses from one: each job's commands are sent one after another, each once the one before it is settled, at the revs
 * that were on screen when the operator pressed (`grouping-file.ts`, `problem-fixes.ts`, `lesson-fixes.ts`).
 *
 * IT STOPS AT THE FIRST JOB THAT IS NOT STORED WHOLE: whatever stopped it may be true of the next one too, and after no
 * answer nobody knows what was stored. A caller may pass over a job instead, when the refusal was about that one alone.
 *
 * Pure: it runs under bare `node --test`.
 */
import type { FindingsCommand, FindingsOutcome } from '../agent-rack/findings-client.ts';
import { outcome_line } from './problems-view.ts';

/** One press, until it is settled; null when it was not sent. */
export type SendSettled<Command = FindingsCommand, Outcome = FindingsOutcome> = (command: Command) => Promise<Outcome | null>;

export interface SendJob<Key, Command = FindingsCommand> {
    key: Key;
    commands: readonly Command[];
}

/** What an outcome means to those that go in turn. */
export interface TurnRules<Outcome> {
    is_stored: (outcome: Outcome) => boolean;
    /** It in one line. */
    why: (outcome: Outcome) => string;
    /** It was about that one job alone, so the next one is sent. */
    passes_over?: (outcome: Outcome) => boolean;
}

/** What came of them. */
export interface SentInTurn<Key> {
    of: number;
    /** Stored whole. */
    done: readonly Key[];
    /** Left as they are, and the next one was sent. */
    passed: readonly Key[];
    /** Where it stopped, and why. Nothing after it was sent. */
    stopped: { key: Key; why: string } | null;
}

const NOT_SENT = 'This page was hidden or the section went away, so no more was sent.';

/** The client may stop within a batch without a refusal. Then its last link is stored, and the rest was not sent. */
export const FINDINGS_TURN: TurnRules<FindingsOutcome> = {
    is_stored: ({ status, batch }) => status === 'done' && (!batch || batch.done === batch.of),
    why: (outcome) => (outcome.status === 'done' ? NOT_SENT : outcome_line(outcome)),
};

export async function send_in_turn<Key, Command, Outcome>(
    jobs: readonly SendJob<Key, Command>[],
    send: SendSettled<Command, Outcome>,
    { is_stored, why, passes_over = () => false }: TurnRules<Outcome>,
    /** Told before each. False: nobody waits for it any more, so it is not sent. */
    on_job: (key: Key) => boolean | void = () => {}
): Promise<SentInTurn<Key>> {
    /** Sends one job. What came of the command that was not stored, or `stored`. */
    async function send_job(commands: readonly Command[]): Promise<Outcome | null | 'stored'> {
        for (const command of commands) {
            const outcome = await send(command);
            if (outcome === null || !is_stored(outcome)) return outcome;
        }
        return 'stored';
    }

    const done: Key[] = [];
    const passed: Key[] = [];
    for (const { key, commands } of jobs) {
        const outcome = on_job(key) === false ? null : await send_job(commands);
        if (outcome === 'stored') done.push(key);
        else if (outcome !== null && passes_over(outcome)) passed.push(key);
        else return { of: jobs.length, done, passed, stopped: { key, why: outcome === null ? NOT_SENT : why(outcome) } };
    }
    return { of: jobs.length, done, passed, stopped: null };
}
