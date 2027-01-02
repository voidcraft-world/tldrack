import type { Target } from './erase-client.ts';
import { marker } from './erase-page.ts';

/** What the operator reads for each field that can be erased, in the order that the list has them. */
export const FIELD_NAMES: Record<Target['field'], string> = {
    title: 'Title',
    name: 'Name',
    text: 'Text',
    detail: 'Details',
    answer: 'Answer',
    outcome: 'Outcome',
    reason: 'Reason',
    how: 'How',
    limits: 'Weakest point',
    test: 'How to check',
    owner: 'Owner',
    conditions: 'Conditions',
    revisit: 'Revisit when',
    decision: 'Next decision',
    changes: 'What would change',
    unless: 'Stop if',
    intent: 'Intent',
    question: 'Question',
    check: 'Check',
    stop: 'Stop',
};

/** Nothing is left of the text but a marker and marks, or it is blank. */
export const is_marker = (text: string) => {
    const left = text.replace(marker, '');
    return !(left === text ? text.trim() : /[\p{L}\p{N}]/u.test(left));
};
