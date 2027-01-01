/** The words that the page has for the check of a question and for what it leads to (schemas/src/map-questions.ts). */
import type { MapQuestion } from '@tldrack/schemas/map-questions.ts';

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
