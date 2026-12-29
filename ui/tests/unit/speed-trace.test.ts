/**
 * What `tests/e2e/speed-trace.ts` reads from a trace, over invented ones: a wait is tied to its own two marks, nested time is counted
 * once, and each part of a wait is what caused it. A real trace is read by `typing.e2e.ts` and `page-loads.e2e.ts`.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { PAINTED_MARK, PARTS, PRESS_MARK, own_spans, part_of, read_trace, source_locator, union_within, type TraceEvent } from '../e2e/speed-trace.ts';

const MAIN = { pid: 1, tid: 10 };
const ms = (value: number): number => value * 1000;

const task = (name: string, from: number, took: number, where = MAIN): TraceEvent => ({ ...where, ph: 'X', name, ts: ms(from), dur: ms(took) });
const mark = (name: string, at: number, where = MAIN): TraceEvent => ({ ...where, ph: 'I', name, ts: ms(at) });
const main_thread = (where = MAIN): TraceEvent => ({ ...where, ph: 'M', name: 'thread_name', ts: 0, args: { name: 'CrRendererMain' } });
const wait = (id: string, from: number, to: number): TraceEvent[] => [mark(PRESS_MARK + id, from), mark(PAINTED_MARK + id, to)];
const request = (requestId: string, path: string, from: number, to: number | null, mimeType = 'application/json'): TraceEvent[] => [
    { ...mark('ResourceSendRequest', from), args: { data: { requestId, url: `http://127.0.0.1:1${path}?full=1` } } },
    { ...mark('ResourceReceiveResponse', from + 1), args: { data: { requestId, mimeType } } },
    ...(to === null ? [] : [{ ...mark('ResourceFinish', to), args: { data: { requestId } } }]),
];
/** A CPU profile with one sample each millisecond from `from`: each of `stack` is a function's name and its script. */
const profile = (from: number, stack: readonly (readonly [name: string, url: string])[], where = MAIN): TraceEvent[] => [
    { ...where, ph: 'P', name: 'Profile', id: '0x1', ts: ms(from), args: { data: { startTime: ms(from) } } },
    {
        // The chunks come from a thread of the profiler's own.
        ...where, tid: 99, ph: 'P', name: 'ProfileChunk', id: '0x1', ts: ms(from) + 1,
        args: { data: {
            cpuProfile: {
                nodes: stack.map(([functionName, url], id) => ({ id, callFrame: { functionName, url, lineNumber: 0, columnNumber: id } })),
                samples: stack.map((_, id) => id),
            },
            timeDeltas: stack.map((_, id) => (id === 0 ? 0 : 1000)),
        } },
    },
];

test('a union counts what overlaps once, and only within the window', () => {
    const spans = [{ from: 5, to: 20 }, { from: 0, to: 10 }, { from: 12, to: 14 }, { from: 40, to: 90 }];
    assert.equal(union_within(spans, { from: 2, to: 50 }), 18 + 10);
    assert.equal(union_within(spans, { from: 21, to: 30 }), 0);
});

test('a layout that a script forced is layout, and the script is what is left on both sides', () => {
    const spans = own_spans([task('FunctionCall', 0, 30), task('Layout', 10, 5), task('RunTask', 0, 40), task('Paint', 32, 4)]);
    assert.deepEqual(spans.map(({ kind, from, to }) => [kind, from / 1000, to / 1000]), [['script', 0, 10], ['layout', 10, 15], ['script', 15, 30], ['paint', 32, 36]]);
});

test('each wait is its own two marks, and a long task belongs to those it overlapped', () => {
    const { journeys, unpaired, main_threads } = read_trace([
        main_thread(),
        ...wait('key-1', 0, 30), ...wait('key-2', 100, 260), ...wait('key-3', 400, 420),
        task('RunTask', 5, 10), task('FunctionCall', 5, 10),
        task('RunTask', 110, 120), task('FunctionCall', 112, 100), task('Layout', 215, 10), task('Paint', 226, 3),
        ...profile(112, [['stall', 'inline'], ['stall', 'inline'], ['other', 'inline']]),
    ]);
    assert.equal(main_threads, 1);
    assert.deepEqual(unpaired, []);
    assert.deepEqual(journeys.map(({ id, wall_ms, long_tasks }) => [id, wall_ms, long_tasks]), [
        ['key-1', 30, []],
        ['key-2', 160, [{ at_ms: 10, ms: 120, mostly: 'stall inline' }]],
        ['key-3', 20, []],
    ]);
    assert.deepEqual(journeys[1]!.parts, { network: 0, script: 100, vue: 0, three: 0, parse: 0, layout: 10, paint: 3, busy: 120 });
    assert.deepEqual(journeys[2]!.parts, Object.fromEntries(PARTS.map((part) => [part, 0])));
});

test('a wait without one of its marks is named and never guessed', () => {
    const { journeys, unpaired } = read_trace([main_thread(), mark(`${PRESS_MARK}lost`, 1), mark(`${PAINTED_MARK}stray`, 2), ...wait('whole', 3, 4), ...wait('backwards', 9, 5)]);
    assert.deepEqual(journeys.map(({ id }) => id), ['whole']);
    assert.deepEqual(unpaired.sort(), ['backwards', 'lost', 'stray']);
});

test('a late answer is network, by name, and the same wait spent reading it is parsing', () => {
    const late = read_trace([main_thread(), ...wait('update', 0, 1000), ...request('1', '/plans', 0, 20), ...request('2', '/lead/state', 0, 980), task('RunTask', 981, 15), task('RunMicrotasks', 981, 15)]);
    assert.deepEqual(late.journeys[0]!.requests, [{ path: '/plans', at_ms: 0, ms: 20 }, { path: '/lead/state', at_ms: 0, ms: 980 }]);
    assert.deepEqual([late.journeys[0]!.parts.network, late.journeys[0]!.parts.busy], [980, 15]);

    const maps = source_locator(() => null);
    const zod = Array.from({ length: 900 }, (): [string, string] => ['run', 'http://127.0.0.1:1/assets/node_modules/zod/core.js']);
    const parsing = read_trace([main_thread(), ...wait('update', 0, 1000), ...request('1', '/plans', 0, 20), ...request('2', '/lead/state', 0, 20), task('RunTask', 20, 900), task('RunMicrotasks', 20, 900), ...profile(20, zod)], maps);
    const { parts } = parsing.journeys[0]!;
    assert.deepEqual([parts.network, parts.busy, parts.script], [20, 900, 900]);
    assert.ok(parts.parse > 850, `${parts.parse} ms of parsing`);
});

test('a request asked before the press is the wait it ends in, and one with no end is no later wait', () => {
    const { journeys } = read_trace([
        main_thread(), ...wait('press', 100, 500), ...wait('later', 600, 700),
        ...request('1', '/lead/state', 50, 450), ...request('2', '/gone', 300, null), ...request('3', '/events', 0, null, 'text/event-stream'), ...request('4', '/early', 0, 90),
    ]);
    assert.deepEqual(journeys[0]!.requests, [{ path: '/lead/state', at_ms: -50, ms: 400 }, { path: '/gone', at_ms: 200, ms: 200 }]);
    assert.equal(journeys[0]!.parts.network, 400);
    assert.deepEqual([journeys[1]!.requests, journeys[1]!.parts.network], [[], 0]);
});

test('every page of the pair counts, and no other thread does', () => {
    const board = { pid: 2, tid: 20 };
    const { journeys, main_threads } = read_trace([
        main_thread(), main_thread(board), ...wait('tabs', 0, 100),
        task('RunTask', 10, 20), task('RunTask', 15, 20, board), task('RunTask', 0, 100, { pid: 1, tid: 11 }),
    ]);
    assert.deepEqual([main_threads, journeys[0]!.parts.busy], [2, 40]);
});

test('a function is read by its own source file through the map, and a build without maps says so', () => {
    // One segment: the first column of the first line is the first line of the one source.
    const map = { version: 3, file: 'a.js', sources: ['../../src/plans/PlansPage.vue'], names: [], mappings: 'AAAA', sourceRoot: '' };
    const locate = source_locator((url) => (url.endsWith('/a.js') ? map : null));
    assert.equal(locate('http://127.0.0.1:1/assets/a.js', 0, 0), '../../src/plans/PlansPage.vue');
    assert.equal(locate('http://127.0.0.1:1/assets/b.js', 0, 0), null);
    const events = [main_thread(), ...wait('update', 0, 10), task('RunTask', 0, 10), ...profile(1, [['setup', 'http://127.0.0.1:1/assets/a.js'], ['setup', 'http://127.0.0.1:1/assets/a.js'], ['(idle)', '']])];
    const read = read_trace(events, locate);
    assert.equal(read.mapped, true);
    assert.equal(read.journeys[0]!.parts.vue, 2);
    assert.deepEqual([read_trace(events).mapped, read_trace(events).journeys[0]!.parts.vue], [false, 0]);
});

test('each library is known by its folder', () => {
    assert.deepEqual(
        [['/x/node_modules/@vue/runtime-core/a.js', ''], ['/x/node_modules/three/build/three.js', ''], ['/x/node_modules/zod/v4/core.js', ''], ['', 'parse'], ['src/plans/state.ts', 'parse'], ['', 'draw']].map(([file, name]) => part_of(file!, name!)),
        ['vue', 'three', 'parse', 'parse', null, null],
    );
});
