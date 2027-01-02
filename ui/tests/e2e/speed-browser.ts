/**
 * The browser half of the `browser` speed case: Chrome on a busy rack that `scripts/speed_browser.py` owns, driven by real input and
 * timed from inside its pages. That file says what is measured and why. This one owns how.
 *
 *     node --import ./tests/register.mjs tests/e2e/speed-browser.ts <config.json>    # run by the case, never by hand
 *
 * It starts no rack and stops none: the config names one that is up. Each finding is one JSON line on stdout (`Finding`).
 *
 * HOW A WAIT IS TIMED. `recorder` runs in every page and frame before its own scripts. A press is timed from the trusted input
 * event's own clock, which the browser stamps when the input arrives, so a busy main thread cannot hide the wait before its handler.
 * The end is the animation frame AFTER the one that first holds the wanted content: by then that content was drawn. It adds at most
 * one frame to every number, the same on both sides of a comparison. Keys and wheel turns come at their own pace (`paced`), so a
 * page that hangs is not spared the ones that would have come meanwhile. A load is timed from the navigation's start. All times are
 * `performance.timeOrigin + performance.now()`, so a press in the rack and a paint in another frame are on one clock.
 *
 * TWO TABS ARE TWO TABS. Playwright tells every page that it is focused and visible, and switches off Chrome's own rest for a tab in
 * the background. A rack stops its polls while `document.hidden`, so a pair of tabs measured that way is a pair nobody has.
 * `real_visibility` undoes the first and `LAUNCH` the second, and `check_background` refuses to measure when the tab behind
 * does not say that it is hidden. PLAYBOOKS is opened by its button in the rack, as the operator opens it: such a tab shares
 * the rack's process, and so its main thread.
 *
 * THE 3D VIEW is stated in every context (`open_context`), on or off, and never left to a default. `check_scene` then looks for it in
 * the page, at a layout's start and at its end, and a page that draws the other one ends the run.
 *
 * ONE BROWSER for a whole run, a fresh context for each layout: an empty cache and empty storage, which is what makes a load cold.
 *
 * TRACES are recorded in passes of their own, after every number that is compared was taken without one.
 */
import { spawnSync } from 'node:child_process';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { basename, join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { gzipSync } from 'node:zlib';
import { chromium, type Browser, type BrowserContext, type CDPSession, type Frame, type Page } from 'playwright';

import { PLANS_PAGE, PLAYBOOKS_PAGE } from '../../src/config/pages.ts';
import { RACK_PREFS_KEY } from '../../src/config/rack-prefs.ts';
import { PAINTED_MARK, PARTS, PRESS_MARK, read_trace, source_locator, type Locate, type Part, type TraceReading } from './speed-trace.ts';

/** How long anything may take to be drawn before it is a miss. */
const WAIT_MS = 15_000;
const TRACE_CATEGORIES = ['devtools.timeline', 'disabled-by-default-devtools.timeline', 'blink.user_timing', 'loading', 'v8.execute', 'v8', 'disabled-by-default-v8.cpu_profiler'];

// -- in the page ----------------------------------------------------------------------------------

/** What a page must show, by name. `arg` is what the name leaves open. */
export type Look = 'row_focused' | 'plan_card' | 'lead_card';

/** One wait for a press: its id, and what ends it. With no look the press alone is timed, for content in a document of its own. */
export type Wait = readonly [id: string, look: Look | null, arg: string];

/** What the pages of one rack show when they are whole. */
export interface Expected {
    rows: number;
    plans: number;
}

export interface Timed {
    pressed: number;
    painted: number;
}

/** One answer of `/plans` that a page read: when it was parsed, and what ran in the same turn after it (`Refresh.script`). */
export interface PlansAnswer {
    parsed: number;
    script: number;
    bytes: number;
}

/** One refresh of the PLANS page: when its first request left, when the last body was parsed, and the frame after the update. */
export interface Refresh {
    began: number;
    painted: number;
    /** What ran in the same turn after each body was parsed: its validation, and Vue's update after the last. */
    script: number;
    requests: { path: string; ms: number; bytes: number }[];
}

interface Recorder {
    document: Document;
    /** The page was whole before this looked: when it became so is not known. */
    late: boolean;
    /** The next press starts every one of these. */
    arm: (waits: readonly Wait[]) => void;
    pressed: (id: string) => number | null;
    timed: (id: string) => Promise<Timed>;
    mark: (id: string, pressed: number, painted: number) => void;
    loaded: () => number | null;
    /** When the 3D view's canvas was there. */
    scene: () => number | null;
    terminal: (of?: string) => number | null;
    type: (ids: string[], text: string) => void;
    typed: () => (Timed | null)[];
    wheel: (ids: string[]) => void;
    wheeled: () => (Timed | null)[];
    frames: (on: boolean) => number[];
    blocked: (since: number) => { ms: number; count: number };
    refreshes: () => Refresh[];
    plans_answers: (since: number) => PlansAnswer[];
    now: () => number;
}

declare global {
    interface Window {
        __speed?: Recorder;
    }
}

/** Runs in every document before its own scripts, so it can use nothing of this file. */
function recorder({ rows, plans, press_mark, painted_mark, prefs_key }: Expected & { press_mark: string; painted_mark: string; prefs_key: string }): void {
    // By document, not by window: `record_opened` owns why.
    if (window.__speed?.document === document) return;
    if (location.href === 'about:blank' && window.opener) {
        // A tab that a page opened. Its window outlives this blank document, and Chrome runs no start script for the next one. So the
        // page's own first request, which nothing it draws can come before, puts this there.
        const own = window.fetch;
        window.fetch = (...asked) => {
            window.fetch = own;
            recorder({ rows, plans, press_mark, painted_mark, prefs_key });
            return own.apply(window, asked);
        };
        return;
    }
    interface Terminal {
        onRender: (heard: () => void) => { dispose: () => void };
        buffer: { active: { baseY: number; cursorY: number; viewportY: number; length: number; getLine: (row: number) => { translateToString: (trim: boolean) => string } | undefined } };
    }
    const epoch = (at: number): number => performance.timeOrigin + at;
    const terminal = (): Terminal | undefined => (window as unknown as { term?: Terminal }).term;
    const mark = (name: string, at: number): void => void performance.mark(name, { startTime: Math.max(0, at) });
    /** `done` in the frame after this one: what is in the document now was drawn by then. */
    const after_frame = (done: (at: number) => void): void => void requestAnimationFrame(() => done(performance.now()));
    const once = (holds: () => boolean, done: (at: number) => void): void => {
        const look = (): void => void requestAnimationFrame(() => (holds() ? after_frame(done) : look()));
        look();
    };
    const text_of = (selector: string): string => document.querySelector(selector)?.textContent ?? '';
    const looks: Record<string, (arg: string) => boolean> = {
        row_focused: (arg) => text_of('.rack__list li.row--focused .row__name').trim() === arg,
        // With its chart: the card's head may be there before the plan's steps are.
        plan_card: (arg) => text_of('.canvas .plan.rack-card').includes(arg) && document.querySelector('.canvas .plan.rack-card .plan__chart') !== null,
        lead_card: (arg) => text_of('.canvas .lead.rack-card').includes(arg),
    };

    // A press that something waits for.
    let armed: string[] = [];
    const pressed = new Map<string, number>();
    const waits = new Map<string, Promise<Timed>>();
    let keys: { ids: string[]; text: string; at: number[]; painted: number[] } | null = null;
    let wheels: { ids: string[]; at: number[]; painted: number[] } | null = null;
    const press = (event: Event): void => {
        if (!event.isTrusted) return;
        if (event.type === 'keydown' && keys && keys.at.length < keys.ids.length) {
            mark(press_mark + keys.ids[keys.at.length], event.timeStamp);
            keys.at.push(event.timeStamp);
        } else if (event.type === 'wheel' && wheels && wheels.at.length < wheels.ids.length) {
            mark(press_mark + wheels.ids[wheels.at.length], event.timeStamp);
            wheels.at.push(event.timeStamp);
        } else if (event.type === 'pointerdown') {
            for (const id of armed) {
                mark(press_mark + id, event.timeStamp);
                pressed.set(id, event.timeStamp);
            }
            armed = [];
        }
    };
    for (const type of ['pointerdown', 'keydown', 'wheel']) window.addEventListener(type, press, { capture: true, passive: true });

    // Whole pages, and a terminal's first right content. Each watches from its document's start.
    let loaded: number | null = null;
    let shown: number | null = null;
    let scene: number | null = null;
    const path = location.pathname;
    const whole: Record<string, () => boolean> = {
        '/': () => document.querySelectorAll('.rack__list li.row--session').length >= rows,
        '/plans.html': () => document.querySelectorAll('.plans__tile').length >= plans,
        '/playbooks.html': () => document.querySelector('.vue-flow__node') !== null,
        '/plan/page': () => (document.body?.innerText.length ?? 0) > 200,
    };
    let session = (new URLSearchParams(location.hash.slice(1)).get('arg') ?? new URLSearchParams(location.search).get('arg'))?.replace(/^attach:/, '');
    const rows_of = (term: Terminal): string => {
        const { active } = term.buffer;
        return Array.from({ length: active.length }, (_, row) => active.getLine(row)?.translateToString(true) ?? '').join('\n');
    };
    /** `pane-<session>` is what the case made that session's shell print, so another session's screen never passes for it. */
    const watch_terminal = (mine: string): void => {
        once(
            () => { const term = terminal(); return session !== mine || (!!term?.buffer && rows_of(term).includes(`pane-${mine}`)); },
            (at) => { if (session === mine) shown ??= at; },
        );
    };
    if (session) {
        watch_terminal(session);
        // The page may stay for the next session (`multi-terminal-layout.ts` `terminal_src`): what it showed before is no answer.
        window.addEventListener('message', ({ data }) => {
            if (data?.type !== 'tldrack-terminal-switch') return;
            [session, shown] = [String(data.arg).replace(/^attach:/, ''), null];
            watch_terminal(session);
        });
    } else if (whole[path]) once(whole[path], (at) => (loaded = at));
    if (path === '/') {
        // Never looked for with the view off: a look in every frame would be in the numbers of a page that has none.
        const prefs = JSON.parse(localStorage.getItem(prefs_key) ?? '{}') as { office?: boolean };
        if (prefs.office) once(() => (document.querySelector('.office__stage canvas')?.getBoundingClientRect().height ?? 0) > 0, (at) => (scene = at));
    }

    let stop_echo: (() => void) | null = null;
    /** After each time the terminal drew: which of the typed characters are on the cursor's line now. */
    const echo = (): void => {
        const term = terminal();
        if (!term || !keys) return;
        const { active } = term.buffer;
        const line = active.getLine(active.baseY + active.cursorY)?.translateToString(true) ?? '';
        let count = keys.text.length;
        while (count > 0 && !line.includes(keys.text.slice(0, count))) count -= 1;
        const now_shown = keys;
        if (count > now_shown.painted.length) {
            const from = now_shown.painted.length;
            for (let index = from; index < count; index += 1) now_shown.painted[index] = NaN;
            after_frame((at) => {
                for (let index = from; index < count; index += 1) {
                    now_shown.painted[index] = at;
                    mark(painted_mark + now_shown.ids[index], at);
                }
            });
        }
    };
    /** After each time the terminal drew: the text moved, so every wheel turn before now was answered. */
    let top = '';
    const moved = (): void => {
        const term = terminal();
        if (!term || !wheels) return;
        const text = rows_of(term);
        if (text === top) return;
        top = text;
        const turned = wheels;
        const from = turned.painted.length;
        const upto = turned.at.length;
        for (let index = from; index < upto; index += 1) turned.painted[index] = NaN;
        after_frame((at) => {
            for (let index = from; index < upto; index += 1) {
                turned.painted[index] = at;
                mark(painted_mark + turned.ids[index], at);
            }
        });
    };
    const pairs = (found: { at: number[]; painted: number[]; ids: string[] } | null): (Timed | null)[] =>
        (found?.ids ?? []).map((_, index) => {
            const { at, painted } = found!;
            return painted[index] >= at[index] ? { pressed: epoch(at[index]), painted: epoch(painted[index]) } : null;
        });

    let gaps: number[] | null = null;
    const tasks: { at: number; ms: number }[] = [];
    try {
        new PerformanceObserver((list) => tasks.push(...list.getEntries().map(({ startTime, duration }) => ({ at: startTime, ms: duration })))).observe({ type: 'longtask', buffered: true });
    } catch { /* a browser that times no long tasks: `blocked` says 0 of 0, and the case checks the browser by name */ }

    // The PLANS page's refresh. It draws each answer in the turn of the event loop that parsed it. So the second frame after the
    // last body is the one after the update, and a message sent at a body arrives once the script that followed it is over.
    // The rack reads `/plans` too, on its own clock: there only the message is used.
    const updates: { path: string; url: string; parsed: number; script: number; painted: number }[] = [];
    if (path === '/plans.html' || path === '/') {
        const json = Response.prototype.json;
        Response.prototype.json = function (this: Response) {
            const body = json.call(this);
            if (!this.url) return body; // made by the page itself: a switched terminal's token (`index_patch.py` `install_switch`)
            void body.then(() => {
                const update = { path: new URL(this.url).pathname, url: this.url, parsed: performance.now(), script: NaN, painted: NaN };
                updates.push(update);
                const { port1, port2 } = new MessageChannel();
                port1.onmessage = () => { update.script = performance.now() - update.parsed; port1.close(); };
                port2.postMessage(null);
                requestAnimationFrame(() => after_frame((painted) => (update.painted = painted)));
            }, () => undefined);
            return body;
        };
    }
    performance.setResourceTimingBufferSize?.(5_000);

    window.__speed = {
        document,
        late: whole[path]?.() ?? false,
        arm(wanted) {
            armed = wanted.map(([id]) => id);
            for (const [id, look, arg] of wanted) {
                if (look === null) continue;
                waits.set(id, new Promise((done) => once(() => pressed.has(id) && looks[look](arg), (at) => {
                    mark(painted_mark + id, at);
                    done({ pressed: epoch(pressed.get(id)!), painted: epoch(at) });
                })));
            }
        },
        pressed: (id) => (pressed.has(id) ? epoch(pressed.get(id)!) : null),
        timed: (id) => waits.get(id)!,
        mark(id, from, to) {
            if (from) mark(press_mark + id, from - performance.timeOrigin);
            if (to) mark(painted_mark + id, to - performance.timeOrigin);
        },
        loaded: () => (loaded === null ? null : epoch(loaded)),
        scene: () => (scene === null ? null : epoch(scene)),
        terminal: (of = session) => (shown === null || of !== session ? null : epoch(shown)),
        type(ids, text) {
            stop_echo?.();
            keys = { ids, text, at: [], painted: [] };
            const heard = terminal()!.onRender(echo);
            stop_echo = () => heard.dispose();
        },
        typed: () => pairs(keys),
        wheel(ids) {
            stop_echo?.();
            wheels = { ids, at: [], painted: [] };
            top = rows_of(terminal()!);
            const heard = terminal()!.onRender(moved);
            stop_echo = () => heard.dispose();
        },
        wheeled: () => pairs(wheels),
        frames(on) {
            const found = gaps ?? [];
            gaps = on ? [] : null;
            if (on) {
                let last: number | null = null;
                const mine = gaps!;
                const step = (at: number): void => {
                    if (gaps !== mine) return;
                    if (last !== null) mine.push(at - last);
                    last = at;
                    requestAnimationFrame(step);
                };
                requestAnimationFrame(step);
            }
            return found;
        },
        blocked(since) {
            const mine = tasks.filter(({ at, ms }) => epoch(at + ms) >= since);
            return { ms: mine.reduce((total, { ms }) => total + ms - 50, 0), count: mine.length };
        },
        refreshes() {
            const read = performance.getEntriesByType('resource') as PerformanceResourceTiming[];
            const at_origin = read.filter(({ initiatorType, name }) => initiatorType === 'fetch' && name.startsWith(location.origin));
            const starts = at_origin.filter(({ name }) => new URL(name).pathname === '/plans').map(({ startTime }) => startTime);
            return starts.flatMap((began, index) => {
                // The timing of a request is there only once it has ended. So a refresh is read when no answer of it can still
                // come: the next one began, or it is older than the page waits for an answer (`plugin-poller.ts`).
                const upto = starts[index + 1] ?? Infinity;
                if (upto === Infinity && performance.now() < began + 3_000) return [];
                // Its requests leave together, `/plans` first. The page's other reads are on clocks of their own.
                const mine = at_origin.filter(({ startTime }) => startTime >= began && startTime < began + 5)
                    .map(({ name, duration, encodedBodySize }) => ({ path: new URL(name).pathname, ms: duration, bytes: encodedBodySize }));
                const paths = new Set(mine.map(({ path }) => path));
                const drawn = updates.filter((update) => paths.has(update.path) && update.parsed >= began && update.parsed < upto && update.painted);
                if (!drawn.length) return [];
                return [{
                    began: epoch(began),
                    painted: epoch(Math.max(...drawn.map(({ painted }) => painted))),
                    script: drawn.reduce((total, { script }) => total + script, 0),
                    requests: mine,
                }];
            });
        },
        plans_answers(since) {
            const read = performance.getEntriesByType('resource') as PerformanceResourceTiming[];
            return updates.filter((update) => update.path === '/plans' && epoch(update.parsed) >= since).map(({ url, parsed, script }) => {
                // The last request of that name to end before its body was parsed.
                const from = read.filter(({ name, responseEnd }) => name === url && responseEnd <= parsed + 1).at(-1);
                return { parsed: epoch(parsed), script, bytes: from?.encodedBodySize ?? NaN };
            });
        },
        now: () => epoch(performance.now()),
    };
}

const recorder_argument = (expected: Expected) => ({ ...expected, press_mark: PRESS_MARK, painted_mark: PAINTED_MARK, prefs_key: RACK_PREFS_KEY });

/** Put the recorder in every page `context` opens from now on. */
export async function record_pages(context: BrowserContext, expected: Expected): Promise<void> {
    await context.addInitScript(recorder, recorder_argument(expected));
}

// -- a wait ---------------------------------------------------------------------------------------

/** `what` within the limit, or an error that names it. */
async function within<T>(what: string, wait: Promise<T>, limit = WAIT_MS): Promise<T> {
    let timer: NodeJS.Timeout | undefined;
    try {
        return await Promise.race([wait, new Promise<never>((_, refuse) => { timer = setTimeout(() => refuse(new Error(`${what}: not within ${limit} ms`)), limit); })]);
    } finally {
        clearTimeout(timer);
    }
}

/** The first answer of `look`. The pages keep their own times, so how often this asks is in no number. Not often: each asking costs
 *  the page a little of the main thread that is measured. */
async function until<T>(what: string, look: () => Promise<T | null | undefined | false>, limit = WAIT_MS, every = 50): Promise<T> {
    const deadline = Date.now() + limit;
    for (;;) {
        const found = await look().catch(() => null); // a frame that is navigating has no answer yet
        if (found !== null && found !== undefined && found !== false) return found;
        if (Date.now() > deadline) throw new Error(`${what}: not within ${limit} ms`);
        await new Promise((later) => setTimeout(later, every));
    }
}

const pause = (ms: number): Promise<void> => new Promise((later) => setTimeout(later, ms));

/** `act` `count` times, one each `pace_ms`, whether or not the page has taken the last one: a hand does not wait for a page. Playwright
 *  answers an input once the page has handled it, so to await each would hold the next back for as long as the page hangs, and
 *  leave that wait out of every number. */
async function paced(count: number, pace_ms: number, act: (index: number) => Promise<void>): Promise<void> {
    const began = performance.now();
    const sent: Promise<void>[] = [];
    for (let index = 0; index < count; index += 1) {
        await pause(Math.max(0, began + index * pace_ms - performance.now()));
        sent.push(act(index));
        sent.at(-1)!.catch(() => undefined); // told below, once all are out
    }
    await Promise.all(sent);
    await pause(Math.max(0, began + count * pace_ms - performance.now()));
}

/** From the press that `act` makes in `page` to the frame after each look is drawn. A wait without a look gives its press alone. */
export async function press_to_paint(page: Page, waits: readonly Wait[], act: () => Promise<void>): Promise<Timed[]> {
    await page.evaluate((wanted) => window.__speed!.arm(wanted), waits);
    await act();
    return Promise.all(waits.map(async ([id, look]) => {
        if (look !== null) return within(id, page.evaluate((one) => window.__speed!.timed(one), id));
        const pressed = await until(`the press of ${id}`, () => page.evaluate((one) => window.__speed!.pressed(one), id));
        return { pressed, painted: NaN };
    }));
}

/** Type `text` in the focused terminal `frame`, a key each `pace_ms`: each key to the frame after its character was drawn, or null. */
export async function type_to_echo(page: Page, frame: Frame, id: string, text: string, pace_ms: number): Promise<(Timed | null)[]> {
    const ids = [...text].map((_, index) => `${id}-${index + 1}`);
    await frame.evaluate(([all, whole]) => window.__speed!.type(all, whole), [ids, text] as const);
    await paced(text.length, pace_ms, (index) => page.keyboard.press(text[index]!));
    const typed = (): Promise<(Timed | null)[]> => frame.evaluate(() => window.__speed!.typed());
    await until(`${id} echoed`, async () => (await typed()).every(Boolean)).catch(() => undefined); // what never came is null, and a miss
    return typed();
}

/** The first `count` refreshes that the PLANS page `page` begins from now on, each marked for a trace as `<id>-<n>`. Each is asked for
 *  as the operator does who comes back to the tab: the list rests while nothing changes (`src/plans/plans-feed.ts`). A page from
 *  before that ignores it, and refreshes by its timer. */
export async function next_refreshes(page: Page, id: string, count: number): Promise<Refresh[]> {
    // From now on: the page's first one runs while its own code still loads.
    // A page just opened reads its list once more when its stream's first counts come. A refresh asked for beside that read would end at it.
    await until('PLANS reads nothing', () => page.evaluate(() => {
        const read = performance.getEntriesByType('resource').filter(({ name }) => new URL(name).pathname === '/plans');
        return read.length > 0 && performance.now() - read.at(-1)!.startTime > 1_000;
    }));
    const since = await page.evaluate(() => window.__speed!.now());
    let found: Refresh[] = [];
    for (let asked = 1; asked <= count; asked += 1) {
        await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
        found = await until(`${asked} of ${count} refreshes of PLANS`, async () => {
            const all = (await page.evaluate(() => window.__speed!.refreshes())).filter(({ began }) => began >= since);
            return all.length >= asked && all.slice(0, count);
        }, WAIT_MS, 500);
    }
    for (const [index, { began, painted }] of found.entries()) {
        await page.evaluate(([one, from, to]) => window.__speed!.mark(one, from, to), [`${id}-${index + 1}`, began, painted] as const);
    }
    return found;
}

/** Record a trace while `work` runs, and read it. `keep`: where its bytes go. */
export async function record_trace(browser: Browser, work: () => Promise<void>, { locate, keep }: { locate?: Locate; keep?: string } = {}): Promise<TraceReading> {
    await browser.startTracing(undefined, { categories: TRACE_CATEGORIES });
    let body: Buffer;
    try {
        await work();
    } finally {
        body = await browser.stopTracing();
    }
    if (keep) writeFileSync(keep, gzipSync(body), { mode: 0o600 });
    return read_trace((JSON.parse(body.toString()) as { traceEvents: Parameters<typeof read_trace>[0] }).traceEvents, locate);
}

/** Wait until the recorder is in `page`, a tab that another page opened at `path`. The tab's own first request puts it there
 *  (`recorder`), and this does for a page that made none yet. One that was whole before it is refused: its number would say when this
 *  looked. */
export async function record_opened(page: Page, path: string, expected: Expected): Promise<void> {
    await until(`${path} opened`, async () => {
        if (new URL(page.url()).pathname !== `/${path}`) return false;
        await page.evaluate(recorder, recorder_argument(expected));
        return page.evaluate((wanted) => location.pathname === wanted && window.__speed?.document === document, `/${path}`);
    });
    if (await page.evaluate(() => window.__speed!.late)) throw new Error(`${path} was drawn before it was watched`);
}

// -- the browser ----------------------------------------------------------------------------------

const VIEWPORT = { width: 1600, height: 1000 };
/** The rack's 3D view: on, as an operator has it until they switch it off, or off. */
/** The session a terminal's address names. Written here and not taken from the rack, so that the harness is the same file on both
 *  sides of a comparison: the fragment is the later word (`multi-terminal-layout.ts` `terminal_arg_of`), and older code has none. */
export function arg_of(src: string): string | null {
    if (!URL.canParse(src)) return null;
    const { hash, searchParams } = new URL(src);
    return (new URLSearchParams(hash.slice(1)).get('arg') ?? searchParams.get('arg'))?.replace(/^attach:/, '') ?? null;
}

export type Scene = '3d' | 'flat';

/** A fresh context for the rack at `url`, with its 3D view on or off and the recorder in every page. */
export async function open_context(browser: Browser, url: string, scene: Scene, expected: Expected): Promise<BrowserContext> {
    const prefs = JSON.stringify({ office: scene === '3d' });
    const context = await browser.newContext({
        viewport: VIEWPORT,
        storageState: { cookies: [], origins: [{ origin: new URL(url).origin, localStorage: [{ name: RACK_PREFS_KEY, value: prefs }] }] },
    });
    await record_pages(context, expected);
    return context;
}

/** The rack `page`, whole, draws its 3D view exactly when `scene` says so. */
export async function check_scene(page: Page, scene: Scene): Promise<void> {
    if (scene === '3d') await page.locator('.office__stage canvas').waitFor({ state: 'visible', timeout: WAIT_MS });
    else if (await page.locator('.office').count()) throw new Error('the 3D view is drawn, and it was switched off');
}

/** Chrome keeps its own rest for a tab in the background: module docstring § TWO TABS ARE TWO TABS. */
const LAUNCH = { ignoreDefaultArgs: ['--disable-background-timer-throttling', '--disable-backgrounding-occluded-windows', '--disable-renderer-backgrounding'] };

/** Let `page` be hidden when it is behind another. Playwright keeps the emulation on in a session of its own and offers no switch, so
 *  this reaches for that session. A Playwright that keeps it elsewhere fails here, and one that ignores it at `check_background`. */
async function real_visibility(page: Page): Promise<void> {
    const inside = page as unknown as { _connection: { toImpl: (page: Page) => { delegate: { _mainFrameSession: { _client: { send: (method: string, params: object) => Promise<void> } } } } } };
    await inside._connection.toImpl(page).delegate._mainFrameSession._client.send('Emulation.setFocusEmulationEnabled', { enabled: false });
}

async function check_background(front: Page, behind: Page): Promise<void> {
    await front.bringToFront();
    await until('the tab in front is visible and the one behind is hidden', async () => {
        const states = await Promise.all([front, behind].map((page) => page.evaluate(() => document.visibilityState)));
        return states.join() === 'visible,hidden';
    });
}

export async function page_counters(session: CDPSession): Promise<Record<string, number>> {
    const { metrics } = await session.send('Performance.getMetrics');
    return Object.fromEntries(metrics.map(({ name, value }) => [name, value]));
}

// -- the case -------------------------------------------------------------------------------------

/** What `scripts/speed_browser.py` writes for one run. */
interface Config {
    url: string;
    /** The build's source maps, beside scripts of the same names. */
    maps: string;
    /** Where this run's private files go: `<folder>/<prefix><name>`. */
    keep: string;
    browser: { channel?: string; executablePath?: string };
    expected: Expected;
    /** Plain rows, each of whose shells printed `pane-<session>`. */
    rows: string[];
    lead: string;
    /** What the LEAD's two cards say. */
    plan_title: string;
    decision_title: string;
    /** The plan on the PLANS page that has a page of its own. */
    page_title: string;
    /** The LEAD's plan and one that no row follows, as they are pushed to the bridge: `rack_plan` moves each in turn. */
    moved: Record<'opened' | 'closed', { path: string; plan: { title: string } }>;
    /** The session with a short prompt that is typed in, and the one with a long history that is scrolled. */
    typist: string;
    scrolled: string;
    counts: Counts;
    /** The same, for the passes that are traced. */
    traced: Counts;
    /** What a shorter case leaves out: the layouts it goes through, those with a trace, and the parts of each. All of them unless named. */
    layouts?: readonly (readonly [Tabs, Scene])[];
    traced_layouts?: readonly (readonly [Tabs, Scene])[];
    parts?: readonly string[];
}

/** How often each journey is made in one layout. `presses` is a plain row and then the LEAD's, `turns` the wheel's each way. */
interface Counts {
    cold: number;
    warm: number;
    presses: number;
    keys: number;
    plans: number;
    turns: number;
    moves: number;
    watch_ms: number;
    /** How often PLANS is refreshed while it is open. 0 leaves out that and its scroll. */
    refreshes: number;
    /** How often PLAYBOOKS is opened. The last one stays. */
    boards: number;
}

/** One line of stdout. */
type Finding =
    | { kind: 'up'; browser: string; renderer: string; viewport: string }
    | { kind: 'sample'; metric: string; value: number }
    | { kind: 'miss'; metric: string; why: string }
    | { kind: 'count'; counter: string; n: number }
    | { kind: 'done' };

const say = (finding: Finding): void => void process.stdout.write(`${JSON.stringify(finding)}\n`);

type Tabs = 'alone' | 'pair';

/** Between two keys: a fast typist's pace, and not a multiple of a frame. */
const KEY_MS = 85;
const TURN_MS = 45;
/** A page is left alone this long after a load, so what it fetches late counts among its bytes and not in the next wait. */
const SETTLE_MS = 2_000;
/** Longer than the rack's own poll of `/plans` (`plan-poller.ts`), and shorter than two. */
const RACK_POLL_MS = 5_000;

const span = ({ pressed, painted }: Timed): number => {
    if (!(painted > pressed)) throw new Error('its content was there before the press');
    return painted - pressed;
};

/** One layout of tabs, with the 3D view on or off, in a context of its own. */
class Layout {
    readonly suffix: string;
    private rack!: Page;
    private board: Page | null = null;
    private cdp = new Map<Page, CDPSession>();
    private serial = 0;
    private heap = 0;
    private memory = 0;
    private readonly browser: Browser;
    private readonly config: Config;
    private readonly tabs: Tabs;
    private readonly scene: Scene;
    private readonly counts: Counts;
    private readonly trace: Locate | null;

    /** `trace`: the pass that is recorded. Its numbers are kept apart and compared with nothing but this layout's own. */
    constructor(browser: Browser, config: Config, tabs: Tabs, scene: Scene, trace: Locate | null = null) {
        [this.browser, this.config, this.tabs, this.scene, this.trace] = [browser, config, tabs, scene, trace];
        this.counts = trace ? config.traced : config.counts;
        this.suffix = `${tabs}_${scene}`;
    }

    private sample(metric: string, value: number): void {
        const name = `${metric}_${this.suffix}`;
        if (!this.trace) say({ kind: 'sample', metric: name, value });
        else if (TRACED.has(metric)) say({ kind: 'sample', metric: `traced_${name}`, value });
    }

    /** Run one journey: what it does not deliver is a miss of `metrics`, and the next one still runs. */
    private async journey(metrics: string[], run: () => Promise<void>): Promise<void> {
        try {
            await run();
        } catch (error) {
            say({ kind: 'count', counter: 'missing_journeys', n: 1 });
            const why = (error instanceof Error ? error.message : String(error)).split('\n')[0]!;
            const [metric] = this.trace ? metrics.filter((name) => TRACED.has(name)).map((name) => `traced_${name}`) : metrics;
            if (metric) say({ kind: 'miss', metric: `${metric}_${this.suffix}`, why });
        }
    }

    private id(name: string): string {
        this.serial += 1;
        return `${name}-${this.serial}`;
    }

    private context(): Promise<BrowserContext> {
        return open_context(this.browser, this.config.url, this.scene, this.config.expected);
    }

    private async tab(context: BrowserContext): Promise<Page> {
        const page = await context.newPage();
        await this.adopt(page);
        return page;
    }

    private async adopt(page: Page): Promise<void> {
        await real_visibility(page);
        const session = await page.context().newCDPSession(page);
        await session.send('Performance.enable', { timeDomain: 'timeTicks' });
        this.cdp.set(page, session);
    }

    private async counters(page: Page): Promise<Record<string, number>> {
        return page_counters(this.cdp.get(page)!);
    }

    // -- load

    private async whole_page(page: Page): Promise<number> {
        return until('the page is whole', () => page.evaluate(() => window.__speed?.loaded()));
    }

    /** One load: the navigation's start to every row, and to the terminal's first right content. */
    private async load(page: Page, metric: 'load_cold' | 'load_warm', go: () => Promise<unknown>): Promise<void> {
        const id = this.id(metric);
        await go();
        const painted = await this.whole_page(page);
        const began = await page.evaluate(() => performance.timeOrigin);
        await page.evaluate(([one, from, to]) => window.__speed!.mark(one, from, to), [id, began, painted] as const);
        this.sample(metric, painted - began);
        const frame = await this.terminal(page);
        const shown = await until('the terminal shows its session', () => frame.evaluate(() => window.__speed?.terminal()));
        if (metric === 'load_cold') this.sample('load_terminal', shown - began);
        if (metric === 'load_cold' && this.scene === '3d') this.sample('load_scene', (await until('the 3D view is there', () => page.evaluate(() => window.__speed!.scene()))) - began);
        await pause(SETTLE_MS);
        this.sample('load_blocked', (await page.evaluate((since) => window.__speed!.blocked(since), began)).ms);
    }

    private async terminal(page: Page, session?: string): Promise<Frame> {
        return until(`the terminal of ${session ?? 'any session'}`, async () => {
            const frame = await (await page.locator('iframe.rack-window__term').elementHandle({ timeout: 1_000 }))?.contentFrame();
            const arg = frame ? arg_of(frame.url()) : undefined;
            return arg && (session === undefined || arg === session) ? frame : null;
        });
    }

    private async loads(): Promise<void> {
        for (let round = 0; round < this.counts.cold; round += 1) {
            await this.journey(['load_cold'], async () => {
                const context = await this.context();
                try {
                    const page = await this.tab(context);
                    const bytes = { script: 0, transfer: 0 };
                    const kinds = new Map<string, string>();
                    const network = this.cdp.get(page)!;
                    network.on('Network.responseReceived', ({ requestId, type }) => kinds.set(requestId, type));
                    network.on('Network.dataReceived', ({ requestId, dataLength }) => { if (kinds.get(requestId) === 'Script') bytes.script += dataLength; });
                    network.on('Network.loadingFinished', ({ encodedDataLength }) => { bytes.transfer += encodedDataLength; });
                    await network.send('Network.enable');
                    await this.load(page, 'load_cold', () => page.goto(this.config.url, { waitUntil: 'commit' }));
                    this.sample('load_script_kb', bytes.script / 1024);
                    this.sample('load_transfer_kb', bytes.transfer / 1024);
                } finally {
                    await context.close();
                }
            });
        }
        await this.rack.bringToFront();
        for (let round = 0; round < this.counts.warm; round += 1) {
            await this.journey(['load_warm'], () => this.load(this.rack, 'load_warm', () => this.rack.reload({ waitUntil: 'commit' })));
        }
    }

    // -- a row, and the LEAD's cards

    private row(session: string) {
        const name = this.rack.locator('.row__name', { hasText: new RegExp(`^${session}$`) });
        // The status mark, never the name: `harness.ts` `select_row` owns why.
        return this.rack.locator('.rack__list li.row--session').filter({ has: name }).locator('.mark [role="img"]').first();
    }

    /** Press `session`'s row, and wait until its own terminal is there. */
    private async open_row(session: string, id: string, waits: readonly Wait[]): Promise<Timed[]> {
        const row = this.row(session);
        await row.scrollIntoViewIfNeeded({ timeout: WAIT_MS });
        const timed = await press_to_paint(this.rack, [[id, 'row_focused', session], ...waits], () => row.click({ timeout: WAIT_MS }));
        const frame = await this.terminal(this.rack, session);
        const painted = await until(`the terminal shows ${session}`, () => frame.evaluate((of) => window.__speed?.terminal(of), session));
        return [...timed, { pressed: timed[0]!.pressed, painted }];
    }

    private async cards(): Promise<void> {
        const { rows, lead, plan_title, decision_title } = this.config;
        // The rack opens on a row of its own choice. From the LEAD's, every press below opens another one.
        await this.open_row(lead, this.id('open'), []);
        await pause(150);
        const since = await this.rack.evaluate(() => window.__speed!.now());
        for (let round = 0; round < this.counts.presses; round += 1) {
            await this.journey(['cards_row'], async () => {
                const id = this.id('cards_row');
                const [row, terminal] = await this.open_row(rows[round % rows.length]!, id, []);
                this.sample('cards_row', span(row!));
                this.sample('cards_terminal', span(terminal!));
                await this.rack.evaluate(([one, from, to]) => window.__speed!.mark(one, from, to), [id.replace('row', 'terminal'), terminal!.pressed, terminal!.painted] as const);
            });
            await pause(150);
            await this.journey(['lead_card', 'plans_card'], async () => {
                const plan = this.id('plans_card');
                const card = this.id('lead_card');
                const [, planned, decided] = await this.open_row(lead, this.id('cards_lead_row'), [[plan, 'plan_card', plan_title], [card, 'lead_card', decision_title]]);
                this.sample('plans_card', span(planned!));
                this.sample('lead_card', span(decided!));
            });
            await pause(150);
        }
        this.sample('cards_blocked', (await this.rack.evaluate((from) => window.__speed!.blocked(from), since)).ms);
    }

    /** What a plan that moves costs the rack while the LEAD's row is open: that row's own plan, then one that no row follows. Each is
     *  pushed as `tldrack plan` pushes it, and every answer of `/plans` in the window after it is counted: the window is longer than
     *  the rack's poll, so it holds the one that brings the change. */
    private async rack_plan(): Promise<void> {
        await this.open_row(this.config.lead, this.id('open'), []);
        for (let round = 0; round < this.counts.moves; round += 1) {
            for (const [script, kb, { path, plan }] of [
                ['rack_plan_opened_script', 'rack_plan_opened_kb', this.config.moved.opened],
                ['rack_plan_closed_script', 'rack_plan_closed_kb', this.config.moved.closed],
            ] as const) {
                await this.journey([script], async () => {
                    const since = await this.rack.evaluate(() => window.__speed!.now());
                    // The LEAD's title keeps its words, which the PLAN card is looked for by.
                    const body = JSON.stringify({ path, plan: { ...plan, title: `${plan.title} ·${this.id('moved')}` } });
                    const pushed = await fetch(new URL('/plan', this.config.url), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body });
                    if (!pushed.ok) throw new Error(`the plan was not taken: ${pushed.status}`);
                    await pause(RACK_POLL_MS);
                    const answers = await this.rack.evaluate((from) => window.__speed!.plans_answers(from), since);
                    if (!answers.length) throw new Error('the rack did not read its plans');
                    this.sample(script, answers.reduce((total, answer) => total + answer.script, 0));
                    this.sample(kb, answers.reduce((total, { bytes }) => total + bytes, 0) / 1024);
                });
            }
        }
    }

    // -- PLANS

    private async plans(): Promise<void> {
        for (let round = 0; round < this.counts.plans; round += 1) {
            const last = round === this.counts.plans - 1;
            await this.journey(['plans_list'], async () => {
                await this.rack.bringToFront();
                const button = this.rack.getByRole('group', { name: 'View controls' }).getByRole('button', { name: 'PLANS' });
                const id = this.id('plans_list');
                const opened = this.rack.waitForEvent('popup', { timeout: WAIT_MS });
                opened.catch(() => undefined);
                const [press] = await press_to_paint(this.rack, [[id, null, '']], () => button.click({ timeout: WAIT_MS }));
                const page = await opened;
                try {
                    await record_opened(page, PLANS_PAGE, this.config.expected);
                    await this.adopt(page);
                    const painted = await this.whole_page(page);
                    await page.evaluate(([one, from, to]) => window.__speed!.mark(one, from, to), [id, press!.pressed, painted] as const);
                    this.sample('plans_list', painted - press!.pressed);
                    await this.plan_body(page);
                    if (last && this.counts.refreshes) await this.plans_at_work(page);
                } finally {
                    this.cdp.delete(page);
                    await page.close();
                }
            });
        }
        await this.rack.bringToFront();
    }

    private async plan_body(page: Page): Promise<void> {
        const id = this.id('plans_body');
        const title = page.locator('.plans__tile button.plan__title', { hasText: this.config.page_title });
        const [press] = await press_to_paint(page, [[id, null, '']], () => title.click({ timeout: WAIT_MS }));
        const painted = await until('the plan shows its page', async () => {
            const frame = page.frames().find((one) => new URL(one.url(), 'http://none').pathname === '/plan/page');
            return frame?.evaluate(() => window.__speed?.loaded());
        });
        await page.evaluate(([one, from, to]) => window.__speed!.mark(one, from, to), [id, press!.pressed, painted] as const);
        this.sample('plans_body', painted - press!.pressed);
        await page.getByRole('button', { name: 'Close ✕' }).click({ timeout: WAIT_MS });
    }

    /** The open list: what each refresh costs, then how it scrolls. */
    private async plans_at_work(page: Page): Promise<void> {
        const since = await page.evaluate(() => window.__speed!.now());
        for (const { began, painted, script, requests } of await next_refreshes(page, this.id('plans_update'), this.counts.refreshes)) {
            this.sample('plans_update', painted - began);
            this.sample('plans_script', script);
            this.sample('plans_payloads', requests.length);
            this.sample('plans_payload_kb', requests.reduce((total, { bytes }) => total + bytes, 0) / 1024);
        }
        await this.scroll_page(page, { x: VIEWPORT.width / 2, y: VIEWPORT.height / 2 }, 'plans_gap', () => page.evaluate(() => {
            const moved = [document.scrollingElement, ...document.querySelectorAll('*')].map((element) => element?.scrollTop ?? 0);
            return Math.max(...moved);
        }));
        this.sample('plans_blocked', (await page.evaluate((from) => window.__speed!.blocked(from), since)).ms);
    }

    // -- typing and scrolling

    private async focus_terminal(session: string): Promise<Frame> {
        await this.open_row(session, this.id('open'), []);
        const frame = await this.terminal(this.rack, session);
        await frame.locator('.xterm').click({ timeout: WAIT_MS });
        await until('the terminal has the keyboard', () => frame.evaluate(() => document.activeElement?.classList.contains('xterm-helper-textarea') === true));
        return frame;
    }

    private async typing(): Promise<void> {
        await this.journey(['typing_echo'], async () => {
            const frame = await this.focus_terminal(this.config.typist);
            const since = await this.rack.evaluate(() => window.__speed!.now());
            // A line at a time, short enough never to wrap, and each line's text its own.
            const line = 25;
            for (let done = 0; done < this.counts.keys; done += line) {
                const text = Array.from({ length: Math.min(line, this.counts.keys - done) }, (_, index) => 'abcdefghjkmnpqrstuvwxyz'[(done + index * 7) % 23]).join('');
                const typed = await type_to_echo(this.rack, frame, this.id('typing_echo'), text, KEY_MS);
                for (const [index, key] of typed.entries()) {
                    if (key) this.sample('typing_echo', span(key));
                    else throw new Error(`key ${done + index + 1} was never drawn`);
                }
                await this.rack.keyboard.press('Control+U');
                await pause(200);
            }
            this.sample('typing_blocked', (await this.rack.evaluate((from) => window.__speed!.blocked(from), since)).ms);
        });
    }

    /** Turn the wheel at `at`, down and up again, and sample the gap before each frame meanwhile. */
    private async scroll_page(page: Page, at: { x: number; y: number }, metric: string, where: () => Promise<number>): Promise<void> {
        await page.mouse.move(at.x, at.y);
        const id = this.id(metric);
        const before = await where();
        let furthest = before;
        const [from] = await page.evaluate(() => { window.__speed!.frames(true); return [window.__speed!.now()]; });
        for (const way of [1, -1]) {
            await paced(this.counts.turns, TURN_MS, () => page.mouse.wheel(0, way * 90));
            furthest = Math.max(furthest, await where());
        }
        const gaps = await page.evaluate(([one, began]) => { window.__speed!.mark(one, began, window.__speed!.now()); return window.__speed!.frames(false); }, [id, from!] as const);
        if (furthest <= before) throw new Error('the wheel moved nothing');
        for (const gap of gaps) this.sample(metric, gap);
    }

    private async scrolling(): Promise<void> {
        await this.journey(['scroll_gap'], async () => {
            const since = await this.rack.evaluate(() => window.__speed!.now());
            const list = this.rack.locator('.rack__list').first();
            const box = await until('the list of rows', () => list.boundingBox());
            await list.evaluate((element) => { let up: Element | null = element; while (up) { up.scrollTop = 0; up = up.parentElement; } });
            await this.scroll_page(this.rack, { x: box.x + box.width / 2, y: VIEWPORT.height / 2 }, 'scroll_gap', () => list.evaluate((element) => {
                let found = 0;
                for (let up: Element | null = element; up; up = up.parentElement) found = Math.max(found, up.scrollTop);
                return found;
            }));
            this.sample('scroll_blocked', (await this.rack.evaluate((from) => window.__speed!.blocked(from), since)).ms);
        });
        await this.journey(['scroll_terminal'], async () => {
            const frame = await this.focus_terminal(this.config.scrolled);
            const ids = Array.from({ length: this.counts.turns }, () => this.id('scroll_terminal'));
            await frame.evaluate((all) => window.__speed!.wheel(all), ids);
            await paced(ids.length, 3 * TURN_MS, () => this.rack.mouse.wheel(0, -90));
            const turned = (): Promise<(Timed | null)[]> => frame.evaluate(() => window.__speed!.wheeled());
            await until('the terminal answered each turn', async () => (await turned()).every(Boolean)).catch(() => undefined);
            for (const [index, turn] of (await turned()).entries()) {
                if (turn) this.sample('scroll_terminal', span(turn));
                else throw new Error(`turn ${index + 1} moved nothing`);
            }
            // Out of tmux's history and back to an empty line, or the next one to open this session finds it scrolled.
            await this.rack.keyboard.press('q');
            await this.rack.keyboard.press('Control+U');
        });
    }

    // -- the tabs, with nobody at the keys

    private async process_times(): Promise<{ gpu: number; pids: number[] }> {
        const session = await this.browser.newBrowserCDPSession();
        try {
            const { processInfo } = await session.send('SystemInfo.getProcessInfo');
            const of = (type: string) => processInfo.filter((one) => one.type === type);
            return { gpu: of('GPU').reduce((total, { cpuTime }) => total + cpuTime, 0), pids: [...of('renderer'), ...of('GPU')].map(({ id }) => id) };
        } finally {
            await session.detach();
        }
    }

    /** `front` in front, watched for a while: its frames, the main threads of every tab, and the GPU process. */
    private async watched(front: Page, metric: 'tabs' | 'tabs_board'): Promise<void> {
        await this.journey([`${metric}_gap`], async () => {
            const pages = [this.rack, ...(this.board ? [this.board] : [])];
            const behind = pages.find((page) => page !== front);
            if (behind) await check_background(front, behind);
            // A tab that the rack opened runs on the rack's main thread, and each of the two reports that whole thread.
            const shared = this.board !== null && (await this.board.evaluate(() => window.opener !== null));
            const counted = shared ? [this.rack] : pages;
            const read = () => Promise.all(counted.map((page) => this.counters(page)));
            const [before, gpu] = [await read(), (await this.process_times()).gpu];
            const id = this.id(metric);
            const from = await front.evaluate(() => { window.__speed!.frames(true); return window.__speed!.now(); });
            await pause(this.counts.watch_ms);
            const gaps = await front.evaluate(([one, began]) => { window.__speed!.mark(one, began, window.__speed!.now()); return window.__speed!.frames(false); }, [id, from] as const);
            const [after, later] = [await read(), await this.process_times()];
            for (const gap of gaps) this.sample(`${metric}_gap`, gap);
            const took = after.map((each, index) => ({ task: each.TaskDuration! - before[index]!.TaskDuration!, wall: each.Timestamp! - before[index]!.Timestamp! }));
            this.sample(`${metric}_main_thread`, took.reduce((total, { task, wall }) => total + (task * 1000) / wall, 0));
            this.sample(`${metric}_gpu_process`, ((later.gpu - gpu) * 1000) / took[0]!.wall);
        });
    }

    /** The most that Chrome's pages and its GPU process hold, and the rack's own heap, as of now. */
    private async weigh(): Promise<void> {
        const { pids } = await this.process_times();
        const listed = spawnSync('ps', ['-o', 'rss=', '-p', pids.join(',')], { encoding: 'utf8' }).stdout ?? '';
        this.memory = Math.max(this.memory, listed.split('\n').reduce((total, line) => total + (Number(line) || 0), 0) / 1024);
        this.heap = Math.max(this.heap, (await this.counters(this.rack)).JSHeapUsedSize! / 1024 / 1024);
    }

    // -- a whole layout

    async run(): Promise<void> {
        const context = await this.context();
        try {
            this.rack = await this.tab(context);
            await this.rack.goto(this.config.url, { waitUntil: 'commit' });
            await this.whole_page(this.rack);
            await this.terminal(this.rack);
            await check_scene(this.rack, this.scene);
            if (this.tabs === 'pair') await this.open_board();
            await this.rack.bringToFront();
            const wanted = this.config.parts;
            const parts = ([
                ['load', () => this.loads()],
                ['cards', () => this.cards()],
                // No trace of it: it waits for polls, and its number is told by the page.
                ...(this.trace ? [] : [['rack_plan', () => this.rack_plan()] as [string, () => Promise<void>]]),
                ['plans', () => this.plans()],
                ['typing', () => this.typing()],
                ['scroll', () => this.scrolling()],
                ['tabs', () => this.watch_tabs()],
            ] as [string, () => Promise<void>][]).filter(([name]) => !wanted || wanted.includes(name));
            for (const [name, part] of parts) {
                await this.whole_page(this.rack);
                if (this.trace) await this.traced(name, part);
                else {
                    await part();
                    await this.weigh();
                }
            }
            await check_scene(this.rack, this.scene);
            this.sample('memory_processes', this.memory);
            this.sample('memory_heap', this.heap);
        } finally {
            await context.close();
        }
    }

    private async open_board(): Promise<void> {
        const button = this.rack.getByRole('group', { name: 'View controls' }).getByRole('button', { name: 'PLAYBOOKS' });
        for (let left = this.counts.boards; left > 0; left -= 1) {
            const opened = this.rack.waitForEvent('popup', { timeout: WAIT_MS });
            opened.catch(() => undefined);
            const [press] = await press_to_paint(this.rack, [[this.id('board_open'), null, '']], () => button.click({ timeout: WAIT_MS }));
            const board = await opened;
            const watched = await record_opened(board, PLAYBOOKS_PAGE, this.config.expected).then(() => true, (error: Error) => {
                if (!error.message.includes('before it was watched')) throw error; // when this board came is nobody's number
                return false;
            });
            if (watched) this.sample('board_open', (await this.whole_page(board)) - press!.pressed);
            if (left > 1) {
                await board.close();
                await this.rack.bringToFront();
                continue;
            }
            await this.adopt(board);
            this.board = board;
            await check_background(this.rack, board);
        }
    }

    private async watch_tabs(): Promise<void> {
        await this.watched(this.rack, 'tabs');
        if (this.board) await this.watched(this.board, 'tabs_board');
        await this.rack.bringToFront();
    }

    /** `part` under a trace. The file is kept whole, and what it says of each journey beside it. */
    private async traced(workload: string, part: () => Promise<void>): Promise<void> {
        const stem = `${this.config.keep}${this.suffix}-${workload}`;
        const reading = await record_trace(this.browser, part, { locate: this.trace!, keep: `${stem}.trace.json.gz` });
        writeFileSync(`${stem}.json`, JSON.stringify(reading, null, 1), { mode: 0o600 });
        // A trace that lacks what a part is read from would say 0 of it, so it is no reading: each must have named a source file,
        // seen tasks, and found both marks of every journey.
        const readable = reading.mapped && reading.unpaired.length === 0 && reading.journeys.length > 0 && reading.journeys.every(({ parts }) => parts.busy > 0);
        say({ kind: 'count', counter: readable ? 'traces_readable' : 'traces_unreadable', n: 1 });
        for (const { id, wall_ms, parts } of reading.journeys) {
            const metric = id.replace(/(-\d+)+$/, '');
            const home = Object.entries(PART_OF).find(([, ids]) => ids.includes(metric))?.[0];
            // A window that is watched has no end of its own: its parts are per second. A wait's are whole.
            const scale = WINDOWS.has(metric) ? 1000 / wall_ms : 1;
            if (home) for (const name of PARTS) say({ kind: 'sample', metric: `part_${home}_${name satisfies Part}_${this.suffix}`, value: parts[name] * scale });
        }
    }
}

/** The metrics that the traced pass repeats, to say what a trace itself costs. */
const TRACED = new Set(['load_cold', 'load_warm', 'cards_row', 'cards_terminal', 'plans_card', 'lead_card', 'plans_list', 'plans_update', 'typing_echo', 'scroll_gap', 'tabs_gap']);
/** Which journeys' parts each reported component is made of. */
const PART_OF: Record<string, string[]> = {
    load: ['load_cold'],
    cards: ['cards_terminal'],
    plans: ['plans_update'],
    lead: ['lead_card'],
    typing: ['typing_echo'],
    scroll: ['scroll_gap'],
    tabs: ['tabs'],
};
const WINDOWS = new Set(['scroll_gap', 'tabs']);

/** The build's own maps, by the script's file name. */
const locator_of = (folder: string): Locate => source_locator((url) => {
    const path = join(folder, 'assets', `${basename(new URL(url).pathname)}.map`);
    return existsSync(path) ? (JSON.parse(readFileSync(path, 'utf8')) as object) : null;
});

async function run_case(config: Config): Promise<void> {
    const browser = await chromium.launch({ ...LAUNCH, ...config.browser });
    try {
        const page = await browser.newPage();
        const renderer = await page.evaluate(() => {
            const gl = document.createElement('canvas').getContext('webgl2');
            const named = gl?.getExtension('WEBGL_debug_renderer_info');
            return gl ? String(gl.getParameter(named ? named.UNMASKED_RENDERER_WEBGL : gl.RENDERER)) : 'no WebGL';
        });
        await page.close();
        say({ kind: 'up', browser: browser.version(), renderer, viewport: `${VIEWPORT.width}x${VIEWPORT.height}` });
        const layouts = config.layouts ?? ([['alone', '3d'], ['alone', 'flat'], ['pair', '3d'], ['pair', 'flat']] as const);
        for (const [index, [tabs, scene]] of layouts.entries()) {
            await new Layout(browser, config, tabs, scene).run();
            if (layouts[index + 1]?.[0] !== tabs) say({ kind: 'count', counter: `runs_${tabs}`, n: 1 });
        }
        const locate = locator_of(config.maps);
        for (const [tabs, scene] of config.traced_layouts ?? ([['alone', '3d'], ['alone', 'flat'], ['pair', '3d']] as const)) await new Layout(browser, config, tabs, scene, locate).run();
        say({ kind: 'done' });
    } finally {
        await browser.close();
    }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
    await run_case(JSON.parse(readFileSync(process.argv[2]!, 'utf8')) as Config);
}
