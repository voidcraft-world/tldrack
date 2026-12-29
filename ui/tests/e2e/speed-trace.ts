/**
 * One Chrome trace, read into what each journey waited for. The browser speed case (`speed-browser.ts`) records it; the tests in
 * `tests/unit/speed-trace.test.ts` hold the arithmetic with an invented one.
 *
 * WHAT TIES A TRACE TO A PRESS. The page marks each journey twice in its own timeline: `speed:press:<id>` at the trusted input
 * event's own time, and `speed:painted:<id>` in the frame after its content was drawn. Both are in the trace, so a journey is the
 * span between two marks of one id, and no clock is compared with another. One without its pair is `unpaired`, never guessed.
 *
 * WHAT IS COUNTED, on the main threads the journey's pages run on, cut to the journey's span:
 *
 * - `network`: the time during which at least one request was open, one that was asked before the press included: a late answer is the
 *   same wait whoever asked. Open is not the same as waited for, so `requests` names each. A stream never ends, so it is no wait;
 * - `layout` and `paint`: Chrome's own events of those kinds, less what is nested in them;
 * - `script`: the rest of what a task spent in JavaScript, garbage collection and compiling included;
 * - `vue`, `three`, `parse`: the shares of `script` that the CPU profile's samples give to Vue's runtime and to the components'
 *   own code (`*.vue`), to three.js, and to `JSON.parse` with zod. A sample belongs to the file its innermost function came from,
 *   by the build's source maps. Without maps they stay 0 and `mapped` is false;
 * - `busy`: every task, whatever it did.
 *
 * They overlap on purpose: a request can be open while a script runs. Only the main thread's own parts add up.
 */
import { SourceMap } from 'node:module';

export interface TraceEvent {
    name: string;
    cat?: string;
    ph: string;
    pid: number;
    tid: number;
    /** Microseconds. */
    ts: number;
    dur?: number;
    id?: string;
    args?: Record<string, any>;
}

export const PARTS = ['network', 'script', 'vue', 'three', 'parse', 'layout', 'paint', 'busy'] as const;
export type Part = (typeof PARTS)[number];

export interface LongTask {
    /** Milliseconds after the press. */
    at_ms: number;
    ms: number;
    /** Where most of its samples were: `<function> <file>`. */
    mostly: string | null;
}

export interface Journey {
    id: string;
    wall_ms: number;
    parts: Record<Part, number>;
    /** Every request that was open in the span. `at_ms` is below 0 for one that was asked before the press. */
    requests: { path: string; at_ms: number; ms: number }[];
    long_tasks: LongTask[];
}

export interface TraceReading {
    journeys: Journey[];
    /** Ids with one mark of the two. */
    unpaired: string[];
    /** Whether the source maps named any function's file. */
    mapped: boolean;
    main_threads: number;
}

export const PRESS_MARK = 'speed:press:';
export const PAINTED_MARK = 'speed:painted:';
/** What the browser itself calls a long task. */
export const LONG_TASK_MS = 50;

const LAYOUT = new Set(['Layout', 'UpdateLayoutTree', 'RecalculateStyles', 'IntersectionObserverController::computeIntersections', 'HitTest', 'ScheduleStyleRecalculation']);
const PAINT = new Set(['PrePaint', 'Paint', 'PaintImage', 'Layerize', 'Commit', 'UpdateLayer', 'UpdateLayerTree', 'CompositeLayers', 'Decode Image']);
const SCRIPT = new Set([
    'EvaluateScript', 'FunctionCall', 'EventDispatch', 'TimerFire', 'FireAnimationFrame', 'FireIdleCallback', 'RunMicrotasks', 'XHRReadyStateChange',
    'v8.callFunction', 'v8.run', 'v8.compile', 'v8.compileModule', 'v8.evaluateModule', 'v8.parseOnBackground', 'V8.GC_MC_BACKGROUND_MARKING', 'MinorGC', 'MajorGC',
    'V8.GCScavenger', 'V8.GCIncrementalMarking', 'V8.GCFinalizeMC', 'ResizeObserverController::gatherObservations',
]);
/** A whole task of the main thread, under the name each Chrome version gives it. */
const TASK = new Set(['RunTask', 'ThreadControllerImpl::RunTask']);

type Kind = 'script' | 'layout' | 'paint' | null;
const kind_of = (name: string): Kind => (LAYOUT.has(name) ? 'layout' : PAINT.has(name) ? 'paint' : SCRIPT.has(name) ? 'script' : null);
const thread_of = ({ pid, tid }: { pid: number; tid: number }): string => `${pid}/${tid}`;

interface Span {
    from: number;
    to: number;
}

/** The length of the union of `spans` within `window`. */
export function union_within(spans: readonly Span[], window: Span): number {
    const cut = spans
        .map(({ from, to }) => ({ from: Math.max(from, window.from), to: Math.min(to, window.to) }))
        .filter(({ from, to }) => to > from)
        .sort((a, b) => a.from - b.from);
    let total = 0;
    let end = -Infinity;
    for (const { from, to } of cut) {
        if (to <= end) continue;
        total += to - Math.max(from, end);
        end = to;
    }
    return total;
}

/** The spans of each kind that no other kind is nested in: a layout that a script forced is layout, and not script twice. */
export function own_spans(events: readonly TraceEvent[]): { kind: Exclude<Kind, null>; from: number; to: number }[] {
    const known = events
        .flatMap((event) => {
            const kind = event.ph === 'X' && event.dur ? kind_of(event.name) : null;
            return kind ? [{ kind, from: event.ts, to: event.ts + event.dur! }] : [];
        })
        .sort((a, b) => a.from - b.from || b.to - a.to);
    const found: { kind: Exclude<Kind, null>; from: number; to: number }[] = [];
    const open: { kind: Exclude<Kind, null>; to: number; at: number }[] = [];
    const add = (kind: Exclude<Kind, null>, from: number, to: number): void => {
        if (to > from) found.push({ kind, from, to });
    };
    const close_until = (time: number): void => {
        while (open.length && open.at(-1)!.to <= time) {
            const done = open.pop()!;
            add(done.kind, done.at, done.to);
            const outer = open.at(-1);
            if (outer) outer.at = Math.max(outer.at, done.to);
        }
    };
    for (const { kind, from, to } of known) {
        close_until(from);
        const outer = open.at(-1);
        if (outer) {
            add(outer.kind, outer.at, from);
            outer.at = from;
        }
        open.push({ kind, to: outer ? Math.min(to, outer.to) : to, at: from });
    }
    close_until(Infinity);
    return found;
}

interface Sample {
    ts: number;
    us: number;
    file: string;
    name: string;
}

/** Reads a built file's position as its source's. */
export type Locate = (url: string, line: number, column: number) => string | null;

/** `Locate` over the build's maps: `map_of` gives the parsed map of a script's URL, or null. */
export function source_locator(map_of: (url: string) => object | null): Locate {
    const maps = new Map<string, SourceMap | null>();
    return (url, line, column) => {
        if (!maps.has(url)) {
            const payload = map_of(url);
            maps.set(url, payload ? new SourceMap(payload as ConstructorParameters<typeof SourceMap>[0]) : null);
        }
        const entry = maps.get(url)?.findEntry(line, column);
        return entry && 'originalSource' in entry ? entry.originalSource : null;
    };
}

/** Which part of the script a source file is, or null for the page's own TypeScript and for what has no map. */
export function part_of(file: string, name: string): 'vue' | 'three' | 'parse' | null {
    if (/\/node_modules\/(@vue|vue)\//.test(file) || file.endsWith('.vue')) return 'vue';
    if (file.includes('/node_modules/three/')) return 'three';
    if (file.includes('/node_modules/zod/') || (file === '' && /^(parse|json)$/.test(name))) return 'parse';
    return null;
}

/** The profile's samples of each thread. A chunk names the profile it belongs to, and the profile's first event its thread. */
function samples_of(events: readonly TraceEvent[], locate: Locate): { by_thread: Map<string, Sample[]>; mapped: boolean } {
    const by_thread = new Map<string, Sample[]>();
    const profiles = new Map<string, { thread: string; at: number; nodes: Map<number, { file: string; name: string }> }>();
    let mapped = false;
    for (const event of events) {
        const key = `${event.pid}/${event.id}`;
        if (event.name === 'Profile') {
            profiles.set(key, { thread: thread_of(event), at: event.args?.data?.startTime ?? event.ts, nodes: new Map() });
        } else if (event.name === 'ProfileChunk') {
            const profile = profiles.get(key);
            const data = event.args?.data;
            if (!profile || !data) continue;
            for (const node of data.cpuProfile?.nodes ?? []) {
                const { url = '', lineNumber = 0, columnNumber = 0, functionName = '' } = node.callFrame ?? {};
                const source = url ? locate(url, lineNumber, columnNumber) : null;
                mapped ||= source !== null;
                profile.nodes.set(node.id, { file: source ?? url, name: functionName });
            }
            const deltas: number[] = data.timeDeltas ?? [];
            const samples = by_thread.get(profile.thread) ?? [];
            by_thread.set(profile.thread, samples);
            for (const [index, id] of (data.cpuProfile?.samples ?? []).entries()) {
                profile.at += deltas[index] ?? 0;
                const before = samples.at(-1);
                if (before) before.us = Math.max(0, profile.at - before.ts);
                samples.push({ ts: profile.at, us: 0, ...(profile.nodes.get(id) ?? { file: '', name: '' }) });
            }
        }
    }
    return { by_thread, mapped };
}

const IDLE_FRAMES = new Set(['(idle)', '(program)', '(root)']);

function mostly(samples: readonly Sample[], task: Span): string | null {
    const spent = new Map<string, number>();
    for (const { ts, us, file, name } of samples) {
        if (ts < task.from || ts >= task.to || IDLE_FRAMES.has(name)) continue;
        const where = `${name || '(anonymous)'} ${file.replace(/^.*\/node_modules\//, '').replace(/^.*\/(src|assets)\//, '$1/')}`.trim();
        spent.set(where, (spent.get(where) ?? 0) + us);
    }
    return [...spent].sort((a, b) => b[1] - a[1])[0]?.[0] ?? null;
}

const ms = (us: number): number => Math.round(us) / 1000;

/** Read `events`, a trace's `traceEvents`. */
export function read_trace(events: readonly TraceEvent[], locate: Locate = () => null): TraceReading {
    const ordered = [...events].sort((a, b) => a.ts - b.ts);
    const press = new Map<string, TraceEvent>();
    const painted = new Map<string, TraceEvent>();
    const mains = new Set<string>();
    const by_thread = new Map<string, TraceEvent[]>();
    const requests = new Map<string, { path: string; from: number; to: number | null; stream: boolean }>();
    for (const event of ordered) {
        if (event.name.startsWith(PRESS_MARK)) press.set(event.name.slice(PRESS_MARK.length), event);
        else if (event.name.startsWith(PAINTED_MARK)) painted.set(event.name.slice(PAINTED_MARK.length), event);
        else if (event.ph === 'M' && event.name === 'thread_name' && event.args?.name === 'CrRendererMain') mains.add(thread_of(event));
        else if (event.ph === 'X') {
            const thread = thread_of(event);
            const known = by_thread.get(thread);
            if (known) known.push(event);
            else by_thread.set(thread, [event]);
        }
        const data = event.args?.data;
        const key = `${event.pid}/${data?.requestId}`;
        if (event.name === 'ResourceSendRequest') {
            requests.set(key, { path: path_of(data.url), from: event.ts, to: null, stream: false });
        } else if (event.name === 'ResourceReceiveResponse' && data?.mimeType === 'text/event-stream') {
            const request = requests.get(key);
            if (request) request.stream = true;
        } else if (event.name === 'ResourceFinish') {
            const request = requests.get(key);
            if (request) request.to = event.ts;
        }
    }
    const { by_thread: samples, mapped } = samples_of(ordered, locate);
    const threads = [...mains].map((thread) => {
        const own = by_thread.get(thread) ?? [];
        return { spans: own_spans(own), tasks: own.filter(({ name }) => TASK.has(name)).map(({ ts, dur }) => ({ from: ts, to: ts + (dur ?? 0) })), samples: samples.get(thread) ?? [] };
    });

    const journeys = [...press].flatMap(([id, { ts: from }]): Journey[] => {
        const end = painted.get(id);
        if (!end || end.ts < from) return [];
        const window = { from, to: end.ts };
        const parts = Object.fromEntries(PARTS.map((part) => [part, 0])) as Record<Part, number>;
        const long_tasks: LongTask[] = [];
        for (const { spans, tasks, samples: taken } of threads) {
            for (const kind of ['script', 'layout', 'paint'] as const) parts[kind] += union_within(spans.filter((span) => span.kind === kind), window);
            parts.busy += union_within(tasks, window);
            for (const sample of taken) {
                const part = sample.ts >= window.from && sample.ts < window.to ? part_of(sample.file, sample.name) : null;
                if (part) parts[part] += Math.min(sample.us, window.to - sample.ts);
            }
            for (const task of tasks) {
                if (task.to - task.from < LONG_TASK_MS * 1000 || task.to <= window.from || task.from >= window.to) continue;
                long_tasks.push({ at_ms: ms(task.from - window.from), ms: ms(task.to - task.from), mostly: mostly(taken, task) });
            }
        }
        // One with no end was still open when the trace stopped, or its page is gone. It waited to the end of the span it began in, and
        // says nothing of a later one.
        const asked = [...requests.values()].filter(({ stream, from: began, to }) => !stream && began < window.to && (to ?? (began >= from ? window.to : 0)) > from);
        parts.network = union_within(asked.map(({ from: began, to }) => ({ from: began, to: to ?? window.to })), window);
        return [{
            id,
            wall_ms: ms(window.to - window.from),
            parts: Object.fromEntries(PARTS.map((part) => [part, ms(parts[part])])) as Record<Part, number>,
            requests: asked.map(({ path, from: began, to }) => ({ path, at_ms: ms(began - window.from), ms: ms((to ?? window.to) - began) })),
            long_tasks: long_tasks.sort((a, b) => a.at_ms - b.at_ms),
        }];
    });
    const read = new Set(journeys.map(({ id }) => id));
    const unpaired = [...new Set([...press.keys(), ...painted.keys()])].filter((id) => !read.has(id));
    return { journeys, unpaired, mapped, main_threads: mains.size };
}

function path_of(url: unknown): string {
    try {
        return new URL(String(url)).pathname;
    } catch {
        return '';
    }
}
