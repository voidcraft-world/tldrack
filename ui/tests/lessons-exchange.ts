/** The schemas' own exchange (`schemas/tests/fixtures/lessons-exchange.json`), as the page's tests replay it. */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import type { LessonAction, LessonEntry, LessonRecord, LessonRun } from '@tldrack/schemas/lessons.ts';

export interface ExchangeStep {
    note: string;
    act?: LessonAction;
    read?: string;
    count?: string;
    off?: boolean;
    status: number;
    reply: unknown;
}

export const { steps } = JSON.parse(
    // A path, not a URL: the component tests' DOM brings a URL class of its own, which `node:fs` refuses.
    readFileSync(join(import.meta.dirname, '../../schemas/tests/fixtures/lessons-exchange.json'), 'utf8'),
) as { steps: ExchangeStep[] };

/** The step whose note starts so. */
export function step(note: string): ExchangeStep {
    const found = steps.find((one) => one.note.startsWith(note));
    assert.ok(found, `the exchange has a step "${note}"`);
    return found;
}
export const reply = <T>(note: string): T => step(note).reply as T;

export const DRAFT = reply<{ lesson: LessonRecord }>('The draft, what its run tried').lesson;
export const KEPT = reply<{ lesson: LessonRecord }>('KEEP with an edited lesson').lesson;
export const HISTORY = reply<{ history: LessonEntry[] }>('The lesson with its whole history').history;
export const WAITING_RUN = reply<{ runs: LessonRun[] }>('The runs that wait').runs[0]!;
