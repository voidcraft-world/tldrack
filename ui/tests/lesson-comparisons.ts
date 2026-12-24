/** What the bridge answers for each state of the comparison (`schemas/tests/fixtures/lesson-comparisons.json`), for the page's tests. */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import type { LessonComparison, LessonComparisonReply } from '@tldrack/schemas/lessons.ts';

type Name = 'none' | 'not_started' | 'first_steps' | 'too_few' | 'out_of_reach' | 'reached';

export const { replies: COMPARED } = JSON.parse(
    // A path, not a URL: owned by `lessons-exchange.ts` — see the note there.
    readFileSync(join(import.meta.dirname, '../../schemas/tests/fixtures/lesson-comparisons.json'), 'utf8'),
) as { replies: Record<Name, LessonComparisonReply> };

export const report_of = (name: Exclude<Name, 'none'>): LessonComparison => COMPARED[name].report!;
