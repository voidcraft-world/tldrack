/**
 * Many presses from one: each job's commands are sent one after another, each once the one before it is settled, at the revs
 * that were on screen when the operator pressed (`grouping-file.ts`, `resolve-fixed.ts`).
 *
 * IT STOPS AT THE FIRST JOB THAT IS NOT STORED WHOLE: whatever stopped it may be true of the next one too, and after no
 * answer nobody knows what was stored. A caller may pass over a job instead, when the refusal was about that one alone.
 *
 * Pure: it runs under bare `node --test`.
 */
import type { FindingsCommand, FindingsOutcome } from '../agent-rack/findings-client.ts';
import { outcome_line } from './problems-view.ts';

/** One press, until it is settled; null when it was not sent. */
export type SendSettled = (command: FindingsCommand) => Promise<FindingsOutcome | null>;

export interface SendJob<Key> {
    key: Key;
    commands: readonly FindingsCommand[];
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
const stored_whole = (outcome: FindingsOutcome | null): boolean =>
    outcome?.status === 'done' && (!outcome.batch || outcome.batch.done === outcome.batch.of);

/** Sends one job. What came of the command that was not stored, or `stored`. */
async function send_job(commands: readonly FindingsCommand[], send: SendSettled): Promise<FindingsOutcome | null | 'stored'> {
    for (const command of commands) {
        const outcome = await send(command);
        if (!stored_whole(outcome)) return outcome;
    }
    return 'stored';
}

export async function send_in_turn<Key>(
    jobs: readonly SendJob<Key>[],
    send: SendSettled,
    {
        on_job = () => {},
        passes_over = () => false,
    }: { on_job?: (key: Key) => void; passes_over?: (outcome: FindingsOutcome) => boolean } = {}
): Promise<SentInTurn<Key>> {
    const done: Key[] = [];
    const passed: Key[] = [];
    for (const { key, commands } of jobs) {
        on_job(key);
        const outcome = await send_job(commands, send);
        if (outcome === 'stored') done.push(key);
        else if (outcome !== null && passes_over(outcome)) passed.push(key);
        else {
            const why = outcome === null || outcome.status === 'done' ? NOT_SENT : outcome_line(outcome);
            return { of: jobs.length, done, passed, stopped: { key, why } };
        }
    }
    return { of: jobs.length, done, passed, stopped: null };
}
