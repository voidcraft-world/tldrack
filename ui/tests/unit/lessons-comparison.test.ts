/**
 * The comparison inside LESSONS: when `lessons-client.ts` asks for it and which answers it drops, and what
 * `lessons-view.ts` draws of the bridge's own replies. How it looks on the page: `components/lessons-comparison.spec.ts`.
 */
import { describe, test } from 'node:test';
import assert from 'node:assert/strict';

import type { LessonComparisonReply } from '@tldrack/schemas/lessons.ts';

import { create_lessons_owner, parse_lessons_command, type LessonsCommand, type LessonsComparison } from '../../src/agent-rack/lessons-client.ts';
import { comparison_rows, later_text, type ComparisonRow } from '../../src/agent-rack/lessons-view.ts';
import { COMPARED, report_of } from '../lesson-comparisons.ts';
import { reply } from '../lessons-exchange.ts';
import { section_rack } from '../section-rack.ts';

const ROUTE = '/lessons/comparison';
const COUNTS = reply('Four runs wait');
const NO_LESSONS = { lessons: [], next_before: null, unassigned: 0 };
const OFF = reply('So are the counts');
const [HERE, THERE] = COMPARED.too_few.repositories as [string, string];

/** Open on the drafts, every read answered. */
async function opened() {
    const r = section_rack('lead_lessons', create_lessons_owner);
    const act = (command: LessonsCommand) => r.act(command);
    const answer_poll = async () => {
        await r.answer('/lessons/counts', COUNTS);
        await r.answer('/lessons', NO_LESSONS);
    };
    await r.turn(true);
    await r.answer('/lessons/counts', COUNTS);
    await act({ do: 'open', tab: 'draft' });
    await answer_poll();
    return {
        ...r,
        act,
        answer_poll,
        asked: () => r.log.filter(({ path }) => path === ROUTE).map(({ query }) => query),
        comparison: (): LessonsComparison | null => r.view().list!.comparison,
    };
}

describe('when it is asked', () => {
    test('never while folded: not by the section, its polls or its tabs', async () => {
        const r = await opened();
        await r.poll();
        await r.answer_poll();
        await r.act({ do: 'open', tab: 'kept' });
        await r.answer_poll();
        assert.deepEqual([r.asked(), r.comparison()], [[], null]);
    });

    test('once per opening, and no poll asks again', async () => {
        const r = await opened();
        await r.act({ do: 'compare' });
        assert.deepEqual(r.comparison(), { status: 'loading', repositories: [], report: null });
        await r.act({ do: 'compare' });
        await r.answer(ROUTE, COMPARED.too_few);
        assert.deepEqual(r.comparison(), { status: 'ready', ...COMPARED.too_few });
        await r.poll();
        await r.answer_poll();
        assert.deepEqual(r.asked(), [{}]);
        await r.act({ do: 'uncompare' });
        assert.equal(r.comparison(), null);
        await r.act({ do: 'compare' });
        assert.equal(r.asked().length, 2, 'opened again, it is read again');
    });

    test('with the section folded or the feature off, a press asks nothing', async () => {
        const r = await opened();
        await r.act({ do: 'fold' });
        await r.act({ do: 'compare' });
        await r.turn(false);
        await r.act({ do: 'compare' });
        assert.deepEqual([r.asked(), r.owner.view()], [[], undefined]);
    });

    test('another repository by its key, with the choice still there; a late answer about the first is dropped', async () => {
        const r = await opened();
        await r.act({ do: 'compare' });
        await r.answer(ROUTE, COMPARED.too_few);
        await r.act({ do: 'compare', repository: THERE });
        await r.act({ do: 'compare', repository: HERE });
        assert.deepEqual(r.comparison(), { repository: HERE, status: 'loading', repositories: [HERE, THERE], report: null });
        await r.answer(ROUTE, { ...COMPARED.too_few, report: { ...report_of('first_steps'), repository: THERE } }, 200, { repo: THERE });
        assert.equal(r.comparison()!.status, 'loading');
        await r.answer(ROUTE, COMPARED.too_few, 200, { repo: HERE });
        assert.equal(r.comparison()!.report!.repository, HERE);
        assert.deepEqual(r.asked(), [{}, { repo: THERE }, { repo: HERE }]);
    });

    test('another tab leaves it, also while its answer is out; a fold does not', async () => {
        const r = await opened();
        await r.act({ do: 'compare' });
        await r.act({ do: 'open', tab: 'kept' });
        await r.answer(ROUTE, COMPARED.reached);
        assert.equal(r.comparison()!.status, 'ready');
        await r.act({ do: 'compare' });
        await r.act({ do: 'fold' });
        await r.answer(ROUTE, COMPARED.reached);
        assert.equal(r.view().list, null);
    });
});

describe('an answer that is none', () => {
    test('a bridge from before the route lacks the comparison alone, and the section goes on', async () => {
        const r = await opened();
        await r.act({ do: 'compare' });
        await r.answer(ROUTE, { error: 'not found' }, 404);
        assert.deepEqual(r.comparison(), { status: 'missing', repositories: [], report: null });
        assert.equal(r.view().count.status, 'ready');
        assert.equal(r.paces().length, 1, 'it is still polled');
        await r.poll();
        await r.answer_poll();
        assert.equal(r.view().list!.status, 'ready');
    });

    test('offline, broken and about another repository are failures that hold no figure', async () => {
        const r = await opened();
        const failed = async (error: RegExp) => {
            const { status, report, error: said } = r.comparison()!;
            assert.deepEqual([status, report], ['failed', null]);
            assert.match(said!, error);
            await r.act({ do: 'compare', repository: THERE });
        };
        await r.act({ do: 'compare' });
        await r.fail(ROUTE);
        await failed(/did not answer/);
        await r.answer(ROUTE, COMPARED.too_few);
        await failed(/another question/);
        const { steps: _, ...arm } = report_of('too_few').arms.given;
        const report = { ...report_of('too_few'), arms: { ...report_of('too_few').arms, given: arm } };
        await r.answer(ROUTE, { ...COMPARED.too_few, report });
        await failed(/cannot read/);
        await r.answer(ROUTE, { ok: false, error: 'the lesson store cannot be used right now' }, 500);
        await failed(/store cannot be used/);
    });

    test('switched off meanwhile: nothing held stays', async () => {
        const r = await opened();
        await r.act({ do: 'compare' });
        await r.answer(ROUTE, OFF, 503);
        assert.equal(r.comparison(), null);
        await r.turn(false);
        assert.equal(r.owner.view(), undefined);
    });
});

test('a press names a repository by its key or not at all', () => {
    for (const command of [{ do: 'compare' }, { do: 'compare', repository: HERE }, { do: 'uncompare' }] as const)
        assert.deepEqual(parse_lessons_command(JSON.stringify(command)), command);
    for (const command of [{ do: 'compare', repository: '/src/app' }, { do: 'compare', since: 1 }, { do: 'uncompare', repository: HERE }])
        assert.equal(parse_lessons_command(JSON.stringify(command)), null);
});

describe('what it draws', () => {
    const drawn = (rows: readonly ComparisonRow[]) =>
        Object.fromEntries(rows.map(({ label, cells }) => [label, cells.map(({ figure, note }) => (note ? `${figure} ${note}` : String(figure)))]));

    test('every figure is the bridge’s own', () => {
        for (const name of ['first_steps', 'too_few', 'out_of_reach', 'reached'] as const) {
            const { arms, state } = report_of(name);
            const ends = drawn(comparison_rows(report_of(name))!.ends);
            const of = (key: 'steps' | 'clean' | 'corrected' | 'unknown' | 'abandoned' | 'open') => [arms.given, arms.held_out].map((arm) => String(arm[key]));
            const all = { Steps: of('steps'), Clean: of('clean'), Corrected: of('corrected'), Unknown: of('unknown'), Abandoned: of('abandoned') };
            assert.deepEqual(ends, state === 'reached' ? all : { ...all, 'Still open': of('open') }, name);
        }
    });

    test('an arm with no step has counts of 0, and no figure where there is nothing to measure', () => {
        const { ends, beside } = comparison_rows(report_of('first_steps'))!;
        assert.deepEqual(drawn(ends).Steps, ['2', '0']);
        assert.deepEqual(drawn(beside), {
            Questions: ['0', '0'],
            'Hours to merge': ['1.5', '— none merged'],
            'Failing checks': ['1 of 1 step', '— no checks seen'],
            'Reported wrong': ['0', '— had none to report'],
        });
        for (const { cells } of [...ends, ...beside]) for (const { figure, note } of cells) assert.ok(typeof figure === 'number' || (figure === '—' && note));
    });

    test('before a worker has read a lesson there is no table: its zeros would say that no step was assigned', () => {
        assert.equal(comparison_rows(report_of('not_started')), null);
    });

    test('steps that finished after the result are said beside it', () => {
        assert.equal(later_text({ later: 0 }), null);
        assert.equal(later_text({ later: 1 }), '1 step finished after this result was reached and is not in it.');
        const reached: LessonComparisonReply = COMPARED.reached;
        assert.equal(later_text(reached.report!), `${reached.report!.later} steps finished after this result was reached and are not in it.`);
    });
});
