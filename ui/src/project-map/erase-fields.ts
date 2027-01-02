import type { Target } from './erase-client.ts';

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
