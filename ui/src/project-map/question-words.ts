/** The words that the page has for the check of a question, for what it leads to and for what came back of it (schemas/src/map-questions.ts). */
import type { MapCameBack, MapCaseRead, MapQuestion } from '@tldrack/schemas/map-questions.ts';
import { GROUP_WORDS, case_words } from './case-client.ts';

export const CHECKS: Record<MapQuestion['check']['kind'], string> = {
    test: 'Check',
    repeat: 'Repeat under these conditions',
    compare: 'Compare against',
    weakest: 'What the check needs to cover',
    proof: 'Recover or repeat',
};
export const OUTCOMES: Record<MapQuestion['outcomes'][number]['leads_to'], string> = {
    change: 'Change course',
    replace: 'Replace the prior choice',
    reopen: 'Reopen the question',
    settle: 'Consider settling the idea',
    decline: 'Consider declining it',
    keep: 'Keep the current choice',
};

/** One reading of the operator, with the case as it was when they read it. `goal`: the one in sight, so that a case of another goal says so. */
export function read_words({ goal, reading }: MapCaseRead, here?: string): string {
    const away = here !== undefined && goal !== here ? ' of another goal' : '';
    return `${GROUP_WORDS[reading.verdict]} “${case_words(reading.case)}”${away}`;
}

const CAME_BACK = {
    read: 'You read it, so there is nothing to run again. What follows is yours to decide.',
    unread: 'Read it against a case before you run the check again.',
    open: 'What you read does not hold now or measured something else, so the check is still open.',
};
/**
 * What came back of the check that the operator approved for a question. `state`: a reading of it holds, or it waits to be read, or neither, and only
 * then is the check still one to run.
 */
export function came_back_words({ came_back }: MapQuestion): (MapCameBack & { state: keyof typeof CAME_BACK; said: string }) | undefined {
    if (!came_back) return undefined;
    const reads = came_back.results.flatMap(({ readings }) => readings);
    const holds = reads.some(({ reading }) => reading.verdict !== 'elsewhere' && !reading.stale.length);
    const state = holds ? 'read' : came_back.results.some(({ readings }) => !readings.length) ? 'unread' : 'open';
    return { ...came_back, state, said: CAME_BACK[state] };
}
