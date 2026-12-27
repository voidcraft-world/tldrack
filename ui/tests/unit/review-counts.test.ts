/**
 * The rack's panel of counts (`review-counts.ts`): what it says of each number and of each missing one, what it asks and when
 * it stops, and that the whole rack, over the transport the page runs, asks no route that lists what is counted. The drawn
 * panel is `tests/components/review-counts.spec.ts`.
 */
import { describe, mock, test } from 'node:test';
import assert from 'node:assert/strict';

import type { FindingCounts } from '@tldrack/schemas/findings.ts';
import type { LessonCounts } from '@tldrack/schemas/lessons.ts';

import { create_http_transport } from '../../src/agent-rack/rack-http-transport.ts';
import type { RackPayload } from '../../src/agent-rack/rack-transport.ts';
import {
    REVIEW_COUNTS_POLL_MS,
    create_review_counts_owner,
    review_counts_text,
    type ReviewCountsView,
    type WaitingCount,
} from '../../src/agent-rack/review-counts.ts';
import { SECTION_SWITCHES } from '../../src/findings-page/page-tabs.ts';
import { section_rack, settle } from '../section-rack.ts';

const OLD_FINDINGS: FindingCounts = { open: 3, deferred: 1, resolved: 0, dismissed: 0 };
const problems = (open: number, fix_waits: number, came_back: number): FindingCounts => ({ ...OLD_FINDINGS, problems: { open, fix_waits, came_back } });
const lessons = (waiting: number, drafts: number, more: Partial<LessonCounts> = {}): LessonCounts => ({
    waiting, drafts, oldest_waiting_at: waiting ? 1_797_000_005 : null, paused: 0, expired: 0, ...more,
});
const ready = <Counts>(counts: Counts) => ({ status: 'ready', counts }) as const;
const OFF = { status: 'off' } as const;
const LOADING = { status: 'loading' } as const;

const said = (findings: ReviewCountsView['findings'], of_lessons: ReviewCountsView['lessons']) => {
    const { lines, note, warn } = review_counts_text({ findings, lessons: of_lessons });
    return { lines: lines.map(({ id, tab, text }) => `${id} ${tab}: ${text}`), note, warn };
};

describe('what the panel says', () => {
    test('each number that waits is a line with its tab, the most pressing first', () => {
        assert.deepEqual(said(ready(problems(4, 1, 2)), ready(lessons(1, 3))), {
            lines: [
                'came_back findings: 2 problems came back',
                'fix_waits findings: 1 fix to confirm',
                'open findings: 4 problems to review',
                'runs lessons: 1 run waits for a reflection',
                'drafts lessons: 3 lesson drafts to keep or drop',
            ],
            note: '',
            warn: false,
        });
        assert.deepEqual(said(ready(problems(1, 2, 1)), ready(lessons(2, 1, { stopped: 1 }))).lines, [
            'came_back findings: 1 problem came back',
            'fix_waits findings: 2 fixes to confirm',
            'open findings: 1 problem to review',
            'runs lessons: 2 runs wait for a reflection · 1 stopped at its cap',
            'drafts lessons: 1 lesson draft to keep or drop',
        ]);
    });

    test('nothing waiting is one quiet line, and what is off is said beside it', () => {
        assert.deepEqual(said(ready(problems(0, 0, 0)), ready(lessons(0, 0))), { lines: [], note: 'Nothing waits for you.', warn: false });
        assert.deepEqual(said(ready(problems(0, 0, 0)), OFF), { lines: [], note: 'Nothing waits for you. Lessons are off.', warn: false });
        assert.deepEqual(said(OFF, OFF), { lines: [], note: 'Findings and lessons are off.', warn: false });
    });

    test('a count that could not be read is told apart from 0 and from the other ways to have none', () => {
        const none: [string, WaitingCount<FindingCounts>, boolean][] = [
            ['loading', LOADING, false],
            ['missing', { status: 'missing' }, true],
            ['failed', { status: 'failed', error: 'answered 500 0 times' }, true],
            ['a bridge from before problems', ready(OLD_FINDINGS), true],
            ['off', OFF, false],
        ];
        const notes = none.map(([name, findings, warn]) => {
            const text = said(findings, ready(lessons(0, 0)));
            assert.deepEqual(text.lines, [], name);
            assert.equal(text.warn, warn, name);
            assert.doesNotMatch(text.note, /\d/, `${name}: no number, and no text of the bridge`);
            if (name !== 'off') assert.doesNotMatch(text.note, /Nothing waits/, name);
            return text.note;
        });
        assert.equal(new Set(notes).size, none.length, notes.join(' | '));
    });

    test('one number that is missing hides none that is there', () => {
        assert.deepEqual(said({ status: 'failed', error: 'x' }, ready(lessons(0, 2))), {
            lines: ['drafts lessons: 2 lesson drafts to keep or drop'],
            note: 'Findings could not be counted.',
            warn: true,
        });
    });
});

// ── asking ───────────────────────────────────────────────────────────────────

const ALL = SECTION_SWITCHES.map(({ key }) => key);
const switches = (on: readonly string[]) => ({ features: ALL.map((key) => ({ key, on: on.includes(key) })), error: null });

/** The owner over a scripted bridge (`section-rack.ts`), every switch still unread. */
function rack() {
    let runner_on = (): boolean => false;
    const r = section_rack('', (deps) => {
        const owner = create_review_counts_owner(deps);
        runner_on = owner.runner_on;
        return { ...owner, act: () => {} };
    });
    return {
        ...r,
        runner_on: () => runner_on(),
        /** The next answer about the switches. */
        switch_to: (on: readonly string[]) => r.answer('/features', switches(on)),
    };
}

describe('when the bridge is asked', () => {
    test('one read of the switches, then each count that is on, at once and every 15 seconds', async () => {
        const r = rack();
        assert.deepEqual(r.paths(), ['/features']);
        assert.equal(r.owner.view(), undefined, 'no panel before the switches were read');
        await r.switch_to(ALL);
        assert.deepEqual(r.view(), { findings: LOADING, lessons: LOADING });
        await r.answer('/findings/counts', problems(1, 0, 0));
        await r.answer('/lessons/counts', lessons(0, 2));
        assert.deepEqual(r.view(), { findings: ready(problems(1, 0, 0)), lessons: ready(lessons(0, 2)) });
        assert.deepEqual(new Set(r.paces()), new Set([REVIEW_COUNTS_POLL_MS]));
        assert.equal(REVIEW_COUNTS_POLL_MS, 15_000);
        await r.poll();
        await r.answer('/findings/counts', problems(2, 0, 0));
        await r.answer('/lessons/counts', lessons(0, 0));
        assert.deepEqual(r.view(), { findings: ready(problems(2, 0, 0)), lessons: ready(lessons(0, 0)) });
        assert.deepEqual([...new Set(r.paths())].sort(), ['/features', '/findings/counts', '/lessons/counts']);
    });

    test('what is off is not asked; with everything off there is no panel, and with any section on there is', async () => {
        for (const [on, view] of [
            [[], undefined],
            [['script_runner'], { findings: OFF, lessons: OFF }],
            [['adversarial_review'], { findings: OFF, lessons: OFF }],
            [['lead_lessons'], { findings: OFF, lessons: LOADING }],
        ] as const) {
            const r = rack();
            await r.switch_to(on);
            assert.deepEqual(r.owner.view(), view, on.join());
            assert.deepEqual(r.paths(1), (on as readonly string[]).includes('lead_lessons') ? ['/lessons/counts'] : [], on.join());
            assert.equal(r.runner_on(), (on as readonly string[]).includes('script_runner'));
        }
    });

    test('switched off, a count is forgotten, and the answer still out changes nothing', async () => {
        const r = rack();
        await r.switch_to(ALL);
        await r.answer('/findings/counts', problems(5, 0, 0));
        await r.answer('/lessons/counts', lessons(1, 0));
        await r.poll();
        await r.fail('/lessons/counts');
        await r.switch_to(['lead_lessons']); // a failed read rereads the switches
        assert.deepEqual(r.view(), { findings: OFF, lessons: { status: 'failed', error: 'the bridge did not answer' } });
        await r.answer('/findings/counts', problems(6, 0, 0));
        assert.deepEqual(r.view().findings, OFF);
        const from = r.log.length;
        await r.poll();
        assert.deepEqual(r.paths(from), ['/lessons/counts']);
    });

    test('an older bridge is said to have no such count, and never 0', async () => {
        const r = rack();
        await r.switch_to(ALL);
        await r.answer('/findings/counts', {}, 404);
        await r.answer('/lessons/counts', { waiting: 'many' });
        assert.equal(r.view().findings.status, 'missing');
        assert.equal(r.view().lessons.status, 'failed', 'an answer it cannot read is no number');
    });

    test('a hidden page rests and reads at once when it is come back to; a disposed one asks nothing', async () => {
        const r = rack();
        await r.switch_to(ALL);
        await r.answer('/findings/counts', problems(1, 0, 0));
        await r.answer('/lessons/counts', lessons(1, 0));
        r.page.hidden = true;
        let from = r.log.length;
        await r.poll();
        assert.deepEqual(r.paths(from), []);
        await r.come_back();
        assert.deepEqual(r.paths(from).sort(), ['/features', '/findings/counts', '/lessons/counts']);
        r.owner.dispose();
        from = r.log.length;
        await r.poll();
        assert.deepEqual(r.paths(from), []);
        assert.deepEqual(r.paces(), []);
    });
});

// ── the transport the page runs ─────────────────────────────────────────────

test('with every switch on, the rack asks for counts and review statuses, and for no list of what they count', async () => {
    const saved = { document: globalThis.document, window: globalThis.window, fetch: globalThis.fetch };
    const target = { addEventListener: () => {}, removeEventListener: () => {} };
    Object.assign(globalThis, { document: { ...target, hidden: false, visibilityState: 'visible' }, window: { ...target } });
    mock.timers.enable({ apis: ['setInterval', 'setTimeout', 'Date'], now: 1_797_000_600_000 });
    const asked: string[] = [];
    const answers: Record<string, unknown> = {
        '/snapshot': { sessions: [] },
        '/features': switches(ALL),
        '/findings/counts': problems(2, 0, 1),
        '/lessons/counts': lessons(0, 1),
        '/reviews/capability': { state: 'unavailable', reason: 'no_login' },
        '/reviews': { reviews: [], next_before: null },
    };
    globalThis.fetch = (async (input: RequestInfo | URL) => {
        const { pathname } = new URL(String(input));
        asked.push(pathname);
        return Response.json(answers[pathname] ?? {}, { status: pathname in answers ? 200 : 404 });
    }) as typeof fetch;
    const transport = create_http_transport({ ttyd_origin: 'http://counts-rack.test:7681', bridge_origin: 'http://counts-rack.test:7682' });
    let last: RackPayload | null = null;
    transport.subscribe((payload) => (last = payload));
    try {
        for (let second = 0; second < 60; second++) {
            await settle();
            mock.timers.tick(1000);
        }
        await settle();
        const payload = last as RackPayload | null;
        assert.deepEqual(payload?.review_counts, { findings: ready(problems(2, 0, 1)), lessons: ready(lessons(0, 1)) });
        assert.equal(payload?.script_runner, true);
        const parts = ['/findings', '/lessons', '/memory', '/reviews', '/script-runs', '/ledger'];
        const of_parts = [...new Set(asked.filter((path) => parts.some((part) => path === part || path.startsWith(`${part}/`))))].sort();
        // `/reviews` holds ids, counts and times, for the line under a session's row: owned by `review-client.ts`.
        assert.deepEqual(of_parts, ['/findings/counts', '/lessons/counts', '/reviews', '/reviews/capability']);
        const counted = asked.filter((path) => path === '/findings/counts').length;
        assert.ok(counted >= 4 && counted <= 5, `${counted} reads in a minute`);
    } finally {
        transport.dispose();
        mock.timers.reset();
        Object.assign(globalThis, saved);
    }
});
