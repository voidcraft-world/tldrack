/**
 * MAKE A LESSON's client (`problem-lesson.ts`): when the bridge is asked how a problem's reading stands, where its lesson would
 * go, and what each answer to a press means. The replies are the schemas' own exchange; every text is invented.
 */
import { describe, test } from 'node:test';
import assert from 'node:assert/strict';

import { lesson_problem_reply_schema, type LessonProblem } from '@tldrack/schemas/lessons.ts';

import {
    LESSON_RESTS_POLL_MS, LESSON_RUNS_POLL_MS, can_make, create_problem_lesson, type ProblemLesson,
} from '../../src/findings-page/problem-lesson.ts';
import { CUT_OFF, NEVER_READ, QUEUED, READING, TAUGHT, TWO_REPORTS, answer } from '../lesson-problems.ts';

const HERE = NEVER_READ.problem;
const SHOP = 'shop-0123abcd';
const settle = (): Promise<void> => new Promise((resolve) => setTimeout(resolve, 5));

interface Bridge {
    problem: LessonProblem | null;
    /** In place of what it holds: an answer to the next reads, or a lost one. */
    reads: (() => Response) | null;
    place: () => Response;
    press: () => Response | Promise<Response>;
    asked: string[];
    sent: unknown[];
    visible: boolean;
}
const suggests = (repository: string | null, subject = HERE) => () => Response.json({ suggested: [{ subject, repository }], repositories: [SHOP, 'tides-0123abcd'] });
const lost = (): Response => { throw new TypeError('Failed to fetch'); };
const as_said = (note: string) => () => Response.json(answer(note).body, { status: answer(note).status });

let origins = 0;
async function open(set: Partial<Bridge> = {}): Promise<{ bridge: Bridge; lesson: ProblemLesson; tick: (ms?: number) => Promise<void> }> {
    const bridge: Bridge = { problem: NEVER_READ, reads: null, place: suggests(SHOP), press: lost, asked: [], sent: [], visible: true, ...set };
    // The decision secret is kept for each bridge, so each test has one of its own.
    const origin = `http://bridge-${(origins += 1)}.test`;
    let timer: { run: () => void; every: number } | null = null;
    const lesson = create_problem_lesson({
        id: HERE,
        base_url: (path) => origin + path,
        on_change: () => {},
        visible: () => bridge.visible,
        set_interval: (run, every) => { timer = { run, every }; return 1 as never; },
        clear_interval: () => { timer = null; },
        fetch_impl: async (input, init) => {
            const { pathname, search } = new URL(String(input));
            if (pathname === '/decision-secret') return Response.json({ secret: 'c'.repeat(64) });
            if (pathname === '/lessons/action') {
                bridge.sent.push(JSON.parse(String(init!.body)));
                return bridge.press();
            }
            bridge.asked.push(`${pathname}${search}`);
            if (pathname === '/fixes') return bridge.place();
            return bridge.reads?.() ?? Response.json(lesson_problem_reply_schema.parse({ problem: bridge.problem }));
        },
    });
    lesson.refresh();
    await settle();
    return { bridge, lesson, tick: async (ms) => { if (timer && (ms === undefined || timer.every === ms)) timer.run(); await settle(); } };
}
const reads_of = ({ asked }: Bridge): string[] => asked.filter((url) => url.startsWith('/lessons'));
const places_of = ({ asked }: Bridge): string[] => asked.filter((url) => url.startsWith('/fixes'));

describe('what can be pressed', () => {
    test('three reports, and no reading that runs or that gave an answer', () => {
        assert.deepEqual([null, TWO_REPORTS, NEVER_READ, QUEUED, READING, CUT_OFF, TAUGHT].map(can_make), [false, false, true, false, false, true, false]);
    });

    test('where it belongs is asked once, and only for one that can be pressed', async () => {
        const { bridge, lesson, tick } = await open({ problem: TWO_REPORTS });
        assert.deepEqual([lesson.view().place, places_of(bridge)], [null, []]);
        bridge.problem = NEVER_READ;
        await tick();
        await tick();
        assert.deepEqual(places_of(bridge), [`/fixes?suggest=${HERE}`]);
        assert.deepEqual(lesson.view().place, { status: 'ready', repository: SHOP, repositories: [SHOP, 'tides-0123abcd'] });
    });

    test('an answer about another problem is none, and it can be asked again', async () => {
        const { bridge, lesson } = await open({ place: suggests(SHOP, 'f-ffffffffffff') });
        assert.deepEqual(lesson.view().place, { status: 'failed', error: 'the bridge answered about another problem' });
        bridge.place = suggests(null);
        await lesson.ask_place();
        assert.equal(lesson.view().place?.status, 'ready');
    });
});

describe('the reads', () => {
    test('one that runs is read every few seconds, and one that rests is not', async () => {
        const { bridge, lesson, tick } = await open({ problem: READING });
        assert.equal(lesson.view().problem?.session, 'vc-7');
        bridge.problem = TAUGHT;
        await tick(LESSON_RUNS_POLL_MS);
        assert.equal(lesson.view().problem?.reflection?.state, 'lesson');
        const before = reads_of(bridge).length;
        await tick(LESSON_RUNS_POLL_MS);
        assert.equal(reads_of(bridge).length, before, 'the pace changed');
        await tick(LESSON_RESTS_POLL_MS);
        assert.equal(reads_of(bridge).length, before + 1);
        bridge.visible = false;
        await tick();
        assert.equal(reads_of(bridge).length, before + 1, 'a hidden page asks nothing');
    });

    test('a bridge that knows no problem is asked once, whatever it says of it', async () => {
        for (const [status, body] of [[404, {}], [400, { ok: false, code: 'invalid', error: 'no such question' }], [503, { ok: false, code: 'off', error: 'lessons are off' }]] as const) {
            const { bridge, lesson, tick } = await open({ reads: () => Response.json(body, { status }) });
            await tick();
            lesson.refresh();
            await settle();
            assert.deepEqual([lesson.view().status, lesson.view().problem, bridge.asked.length], ['missing', null, 1], String(status));
        }
    });

    test('a read that fails is said, keeps what was read, and is over with the next', async () => {
        const { bridge, lesson, tick } = await open({ problem: TAUGHT });
        bridge.reads = () => Response.json({ ok: false, error: 'the store cannot be used' }, { status: 500 });
        await tick();
        assert.deepEqual([lesson.view().status, lesson.view().error, lesson.view().problem?.rev], ['failed', 'the store cannot be used', 2]);
        bridge.reads = null;
        await tick();
        assert.deepEqual([lesson.view().status, lesson.view().error], ['ready', undefined]);
    });
});

describe('a press', () => {
    test('names the problem, the repository and the attempt that was read, once', async () => {
        let done: (answer: Response) => void = () => {};
        const { bridge, lesson } = await open({ problem: CUT_OFF, press: () => new Promise((resolve) => { done = resolve; }) });
        const first = lesson.make(SHOP);
        const second = lesson.make(SHOP);
        await settle();
        assert.equal(lesson.view().pressing, true);
        bridge.problem = QUEUED;
        done(as_said('MAKE A LESSON')());
        await Promise.all([first, second]);
        assert.deepEqual(bridge.sent, [{ action: 'reflect_problem', problem: HERE, repository: SHOP, if_rev: 1 }]);
        assert.deepEqual([lesson.view().pressing, lesson.view().problem?.reflection?.state, lesson.view().said], [false, 'running', '']);
        await lesson.make(SHOP);
        assert.equal(bridge.sent.length, 1, 'one that runs is not pressed again');
    });

    test('says what came of it when it started nothing', async () => {
        const said = async (press: Bridge['press'], after: LessonProblem | null = NEVER_READ): Promise<string> => {
            const { bridge, lesson } = await open({ press });
            bridge.problem = after;
            await lesson.make(SHOP);
            return lesson.view().said;
        };
        assert.match(await said(as_said('A press that did not see that'), CUT_OFF), /^Not started: it was read meanwhile/);
        assert.equal(await said(as_said('A second press gets the attempt that runs, by any finding in the problem'), QUEUED), 'It was pressed already.');
        assert.match(await said(as_said('Two reports are too few')), /^Not started: a lesson is made/);
        assert.match(await said(lost), /^No answer\. It may have been started/);
        assert.match(await said(() => Response.json({ ok: true })), /^No answer\./, 'an answer that cannot be read says nothing');
    });

    test('a page that went away draws nothing', async () => {
        const { bridge, lesson, tick } = await open({ press: as_said('MAKE A LESSON') });
        const pressed = lesson.make(SHOP);
        lesson.dispose();
        await pressed;
        const before = bridge.asked.length;
        await tick();
        assert.equal(bridge.asked.length, before);
    });
});
