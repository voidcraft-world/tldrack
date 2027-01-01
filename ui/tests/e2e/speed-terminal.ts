/**
 * The browser half of the `terminals` speed case: from the operator's press to the terminal that shows the right session, and to the first
 * key that its process read. `scripts/speed_terminal.py` starts it on a busy rack and owns what is measured and why. This file owns how.
 *
 *     node --import ./tests/register.mjs tests/e2e/speed-terminal.ts <config.json>    # run by the case, never by hand
 *
 * THE PRESS is a real one, timed from the trusted event's own clock. The clock therefore starts before anything of the page runs, and
 * nothing here polls before it.
 *
 * THE KEYS start as soon as the press is handled, one letter each `key_ms`, for as long as nobody has answered: an operator who types
 * at once. Each goes where the browser sends it, which is the rack's page until the new terminal takes the keyboard. No window of
 * `WINDOW` letters is ever typed twice, so what a pane read says which keys those were (`match_keys`). `key` is when the process read
 * the first one that reached it. The key before that one did not reach it, so `key_step`, the time between the two, is how coarse
 * the answer is.
 *
 * WHO ANSWERS. Every pane a key could reach runs `speed_keys.py`, which logs each key it reads and shows the letters. So a
 * local echo, a loaded frame or an optimistic row proves nothing here: a time counts once the target's own log has the letters
 * and the target's own screen, by pane and token, is in the terminal. A letter in any other log is a wrong-pane key.
 *
 * TWO WAYS TO A SESSION, timed alike: ttyd's page is loaded for it, or the page that is there is switched to it
 * (`multi-terminal-layout.ts` `terminal_src`). A switched page is `loaded` when it hears of the session.
 *
 * WHAT IS PAINTED is timed at the animation frame after the one that first holds it, as in `speed-browser.ts`.
 *
 * ONE CLOCK. The page, the terminal's frame, this process and the stand-ins each keep their own. All are put on `time.time_ns`'s,
 * after each sample (`clock_error`: what that can be wrong by).
 */
import { spawnSync } from 'node:child_process';
import { chmodSync, existsSync, mkdirSync, readFileSync, readdirSync, renameSync, statSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { chromium, type Browser, type BrowserContext, type Frame, type Locator, type Page } from 'playwright';

import { RACK_PREFS_KEY } from '../../src/config/rack-prefs.ts';
import { arg_of, check_scene, type Scene } from './speed-browser.ts';

const STAND_IN = fileURLToPath(new URL('./speed_keys.py', import.meta.url));

/** Between two keys: how finely the first accepted one is told. */
export const KEY_MS = 20;
/** Keys that follow the first answer, so that one lost after it is seen. */
const KEYS_AFTER = 10;
/** What a key that was sent may take to be read before it counts as lost. */
const ARRIVE_MS = 200;
const WINDOW = 4;
const ALPHABET = 'abcdefghijklmnop';
const PAUSE_MS = 250;

export type Path = 'switch_cold' | 'switch_return' | 'new' | 'tree';
/** Launches that a route of the bridge answers, and that route. */
const ROUTES: Partial<Record<Path, string>> = { new: '/spawn', tree: '/plugin/worktree/create' };

/** Time the press that actually starts the session. The same driver runs against older checkouts
 *  where the profile itself expanded into HERE and the island. */
export async function launch_button(page: Page, path: 'new' | 'tree'): Promise<Locator> {
    const chip = page.getByTitle(/^Start a new INVENTED session/);
    const options = { timeout: 15_000 };
    if (!(await chip.isVisible())) await page.getByRole('button', { name: /^New session in / }).first().click(options);
    if (await chip.getAttribute('aria-expanded', options) !== null) {
        await chip.click(options);
        if (path === 'new') return page.getByRole('button', { name: 'HERE', exact: true });
    } else {
        if (path === 'new') return chip;
        await page.locator('.rack__tile').filter({ has: chip }).locator('.rack__more').click(options);
    }
    return page.locator('.rack__fork-island');
}

const pause = (ms: number): Promise<void> => new Promise((later) => setTimeout(later, ms));

async function until<T>(what: string, look: () => T | Promise<T>, limit: number, every = 50): Promise<NonNullable<T>> {
    for (const deadline = Date.now() + limit; ; await pause(every)) {
        const found = await look();
        if (found) return found;
        if (Date.now() > deadline) throw new Error(`${what}: not within ${limit} ms`);
    }
}

// -- the keys ------------------------------------------------------------------------------------

/** Letters for as long as anyone asks, with no `WINDOW` of them twice, over all the samples of one process. */
export function letter_source(random: () => number = Math.random): () => string {
    const used = new Set<string>();
    let tail = '';
    return () => {
        const from = Math.floor(random() * ALPHABET.length);
        for (let turn = 0; turn < ALPHABET.length; turn += 1) {
            const next = tail + ALPHABET[(from + turn) % ALPHABET.length]!;
            if (next.length === WINDOW && used.has(next)) continue;
            if (next.length === WINDOW) used.add(next);
            tail = next.slice(1 - WINDOW);
            return next.at(-1)!;
        }
        throw new Error('no letters are left that were not typed in this order before');
    };
}

export interface Sent {
    letter: string;
    at: number;
}

export interface Read {
    letters: string;
    at: number;
}

export interface Matched {
    /** The place of the first key that was read, and when that was. */
    first: number;
    at: number;
    /** Keys from that one on that were never read. */
    lost: number;
}

/** Which of the keys `sent` a process read, or null when what it read is not of them. The letters may have gaps, and the reading with the
 *  fewest is taken. A key is never read before it was sent, give or take `slack` ms between two clocks. */
export function match_keys(sent: readonly Sent[], read: readonly Read[], slack = 5): Matched | null {
    const came = read.flatMap(({ letters, at }) => [...letters].map((letter) => ({ letter, at })));
    if (came.length < WINDOW) return null;
    let best: Matched | null = null;
    for (let first = 0; first < sent.length; first += 1) {
        let at = first;
        const all = came.every((one, index) => {
            while (at < sent.length && (sent[at]!.letter !== one.letter)) {
                if (index === 0) return false; // the first key is this one or none
                at += 1;
            }
            at += 1;
            return at <= sent.length && sent[at - 1]!.at <= one.at + slack;
        });
        if (all && (!best || sent.length - first - came.length < best.lost)) best = { first, at: came[0]!.at, lost: sent.length - first - came.length };
    }
    return best;
}

/** What a stand-in shows of what it read: the last ones (`speed_keys.py` `SHOWN`). */
const SHOWN = 24;

/** Whether `shown` is what a stand-in that read `read` had on its screen at some time. */
export function is_answer(shown: string, read: string): boolean {
    return shown.length > 0 && (shown.length < SHOWN ? read.startsWith(shown) : read.includes(shown));
}

// -- in the page -----------------------------------------------------------------------------------

/** What a document says, as it happens, `at` on its own clock. A terminal says when its document, or its visit to this session, `began`,
 *  which tells it from the one that was in the same frame before. */
type Said =
    | { kind: 'pressed'; at: number }
    | { kind: 'aimed'; at: number; src: string }
    | { kind: 'answered'; at: number; path: string }
    | { kind: 'loaded'; at: number; began: number }
    | { kind: 'focused'; at: number; began: number }
    | { kind: 'shown'; at: number; began: number; pane: string; token: string }
    | { kind: 'replied'; at: number; began: number; letters: string };
type Event_ = Said & { frame: Frame };

/** ttyd's page, as far as it is read: xterm's own buffer, because the terminal draws on a canvas. */
interface Terminal {
    term?: { buffer: { active: { baseY: number; getLine: (row: number) => { translateToString: (trim: boolean) => string } | undefined } } };
}

/** Runs in every document before its own scripts, so it uses nothing of this file. It reads and never writes. */
function recorder(): void {
    const say = (window as unknown as { terminal_say: (said: object) => void }).terminal_say;
    const epoch = (at: number): number => performance.timeOrigin + at;
    if (window === window.top) {
        window.addEventListener('pointerdown', (event) => { if (event.isTrusted) say({ kind: 'pressed', at: epoch(event.timeStamp) }); }, { capture: true, passive: true });
        new MutationObserver((changes) => {
            for (const { target } of changes) {
                if (target instanceof HTMLIFrameElement && target.matches('.rack-window__term')) say({ kind: 'aimed', at: epoch(performance.now()), src: target.src });
            }
        }).observe(document, { subtree: true, attributes: true, attributeFilter: ['src'] });
        new PerformanceObserver((list) => {
            for (const { name, startTime, duration } of list.getEntries()) {
                const { pathname } = new URL(name);
                if (pathname === '/spawn' || pathname === '/plugin/worktree/create') say({ kind: 'answered', path: pathname, at: epoch(startTime + duration) });
            }
        }).observe({ type: 'resource' });
        return;
    }
    if (!new URLSearchParams(location.search).has('arg')) return;
    let began = performance.timeOrigin;
    const tell = (said: object): void => say({ ...said, at: epoch(performance.now()), began });
    document.addEventListener('DOMContentLoaded', () => tell({ kind: 'loaded' }));
    let focused = false;
    let shown = false;
    let visit = 0;
    // Before the page's own listener, so what the terminal shows of the last session is wiped before the next look.
    window.addEventListener('message', ({ data }) => {
        if (data?.type !== 'tldrack-terminal-switch') return;
        [began, focused, shown] = [epoch(performance.now()), false, false];
        tell({ kind: 'loaded' });
        const mine = (visit += 1);
        requestAnimationFrame(() => look(mine));
    });
    const look = (mine: number): void => {
        if (mine !== visit) return;
        if (!focused && document.hasFocus() && document.activeElement?.classList.contains('xterm-helper-textarea')) {
            focused = true;
            tell({ kind: 'focused' });
        }
        const buffer = (window as unknown as Terminal).term?.buffer.active;
        const row = (index: number): string => buffer?.getLine(buffer.baseY + index)?.translateToString(true) ?? '';
        const named = /^stand-in (\d+) ([0-9a-f]{16})$/.exec(row(0));
        if (named && !shown) {
            shown = true;
            requestAnimationFrame(() => { if (mine === visit) tell({ kind: 'shown', pane: named[1], token: named[2] }); });
        }
        const letters = named && /^read ([a-p]+)$/.exec(row(1))?.[1];
        if (letters) requestAnimationFrame(() => { if (mine === visit) tell({ kind: 'replied', letters }); }); // the last thing to see
        else requestAnimationFrame(() => look(mine));
    };
    requestAnimationFrame(() => look(0));
}

/** What `page` and its frames said, oldest first, from now on. Call it before the first navigation. */
export async function record_terminals(page: Page): Promise<Event_[]> {
    const heard: Event_[] = [];
    await page.exposeBinding('terminal_say', ({ frame }, said: Said) => void heard.push({ ...said, frame }));
    await page.addInitScript(recorder);
    return heard;
}

// -- the panes -------------------------------------------------------------------------------------

interface Line {
    kind: 'began' | 'ready' | 'read' | 'cleared';
    /** In ms since 1970. */
    at: number;
    token?: string;
    letters?: string;
}

/** The stand-ins of the sealed rack at `root`, and their logs. */
export class StandIns {
    private readonly root: string;
    readonly folder: string;
    private readonly start: string;

    /** `python`: what runs the stand-ins. */
    constructor(root: string, python: string) {
        this.root = root;
        this.folder = join(root, 'review-double', 'keys');
        mkdirSync(this.folder, { recursive: true });
        this.start = `exec '${python}' -I '${STAND_IN}' '${this.folder}'`;
    }

    /** From now on the `claude` of a rack with doubles is the stand-in. What the bridge asks of a CLI without a terminal is still answered
     *  by the double of `scripts/review_double.py`. */
    replace_claude(): void {
        const [cli, asked] = ['claude', 'claude-asked'].map((name) => join(this.root, 'review-double', 'bin', name)) as [string, string];
        if (!existsSync(asked)) renameSync(cli, asked);
        writeFileSync(`${cli}.part`, `#!/bin/sh\n[ -t 0 ] && ${this.start}\nexec '${asked}' "$@"\n`);
        chmodSync(`${cli}.part`, 0o700);
        renameSync(`${cli}.part`, cli);
    }

    private tmux(...asked: string[]): string {
        const { TMUX: _live, ...env } = process.env;
        const ran = spawnSync('tmux', asked, { encoding: 'utf8', timeout: 10_000, env: { ...env, TMUX_TMPDIR: join(this.root, 'tmux') } });
        if (ran.status !== 0) throw new Error(`tmux ${asked[0]}: ${ran.stderr || ran.error}`);
        return ran.stdout;
    }

    /** Keys for `session` that come from no page. */
    send(session: string, ...keys: string[]): void {
        this.tmux('send-keys', '-t', `=${session}:`, ...keys);
    }

    /** The pane of `session`, by its number. */
    pane(session: string): string {
        return this.tmux('list-panes', '-t', `=${session}:`, '-F', '#{pane_id}').trim().slice(1);
    }

    /** The directory that `session` was started in. */
    directory(session: string): string {
        return this.tmux('display-message', '-p', '-t', `=${session}:`, '#{session_path}').trim();
    }

    /** Turn the shell of `session` into a stand-in. */
    async take(session: string): Promise<void> {
        this.send(session, this.start, 'Enter');
        const pane = this.pane(session);
        await until(`${session} is a stand-in`, () => this.log(pane).some(({ kind }) => kind === 'ready'), 20_000);
    }

    log(pane: string): Line[] {
        const path = join(this.folder, `${pane}.jsonl`);
        const lines = existsSync(path) ? readFileSync(path, 'utf8').split('\n').slice(0, -1) : [];
        return lines.map((line) => JSON.parse(line) as Line).map((line) => ({ ...line, at: line.at / 1e6 }));
    }

    logs(): Map<string, Line[]> {
        return new Map(readdirSync(this.folder).filter((name) => name.endsWith('.jsonl')).map((name) => [name.slice(0, -6), this.log(name.slice(0, -6))]));
    }

    /** Forget what the stand-in of `session` read, so that its next answer is of the next keys. A session that is none is left alone. */
    async clear(session: string): Promise<string> {
        const pane = this.pane(session);
        const count = this.log(pane).length;
        if (!count) return pane;
        this.send(session, 'C-u');
        await until(`${session} forgot its keys`, () => this.log(pane).slice(count).some(({ kind }) => kind === 'cleared'), 5_000);
        return pane;
    }

    /** Each one that starts from now on waits this long before it takes its terminal. */
    delay(ms: number): void {
        writeFileSync(join(this.folder, 'delay'), String(ms / 1000));
    }
}

// -- the clocks ------------------------------------------------------------------------------------

/** `Date.now` with a fraction, on `time.time_ns`'s clock: it changes at a whole ms, and the wait for that change is under one. */
let base = 0;
const set_wall = (): void => {
    const now = Date.now();
    while (Date.now() === now);
    base = Date.now() - performance.now();
};
const wall = (): number => base + performance.now();

/** What to add to a time of `frame` to have it on this process's clock, and what that may be wrong by. */
async function clock_of(frame: Frame): Promise<{ offset: number; error: number }> {
    let best = { offset: 0, error: Infinity };
    for (let trip = 0; trip < 10; trip += 1) {
        const from = wall();
        const there = await frame.evaluate(() => performance.timeOrigin + performance.now());
        const upto = wall();
        if (upto - from < 2 * best.error) best = { offset: (from + upto) / 2 - there, error: (upto - from) / 2 };
    }
    return best;
}

// -- one sample ------------------------------------------------------------------------------------

/** The moments of one press, in order, each on one clock. `answered` and `checked_out` are a launch's own. */
export interface Moments {
    pressed: number;
    answered?: number;
    checked_out?: number;
    aimed: number;
    loaded: number;
    focused: number;
    shown: number;
    key: number;
    replied: number;
}

/** The waits that `moments` are made of, in ms. `answer` to `content` follow one another and add up to `shown`. `focus` and `accept` follow
 *  the frame's load and end at `key`. A moment that came before the one ahead of it took nothing. */
export function parts_of(moments: Moments): Record<string, number> {
    const parts: Record<string, number> = {};
    const chain = (from: number, steps: [string, number | undefined][]): void => {
        let last = from;
        for (const [name, at] of steps) {
            if (at === undefined) continue;
            parts[name] = Math.max(0, at - last);
            last = Math.max(last, at);
        }
    };
    const { pressed, answered, checked_out, aimed, loaded, focused, shown, key, replied } = moments;
    chain(pressed, [['answer', answered], ['checkout', checked_out], ['aim', aimed], ['frame', loaded], ['content', shown]]);
    chain(loaded, [['focus', focused], ['accept', key]]);
    return { shown: shown - pressed, key: key - pressed, reply: replied - pressed, ...parts };
}

export interface Opened {
    session: string;
    moments: Moments;
    parts: Record<string, number>;
    keys: { sent: number; early: number; lost: number; wrong_pane: number };
    /** Between the first key that was read and the one before it. */
    key_step: number;
    clock_error: number;
}

/** A sample that has no time, and the keys it still accounts for. */
export class Missed extends Error {
    readonly wrong_pane: number;
    readonly sent: number;
    constructor(why: string, sent: number, wrong_pane: number) {
        super(why);
        [this.sent, this.wrong_pane] = [sent, wrong_pane];
    }
}

/** When the last file of the checkout in `folder` was made, in ms since 1970: git writes a new tree's files once. */
function last_file_of(folder: string): number {
    const files = readdirSync(folder, { recursive: true, withFileTypes: true }).filter((one) => one.isFile());
    return Math.max(...files.map((one) => statSync(join(one.parentPath, one.name)).birthtimeMs));
}

export interface Press {
    page: Page;
    heard: Event_[];
    stand_ins: StandIns;
    path: Path;
    /** What is pressed. It must be there. */
    button: Locator;
    /** The session it must open; null: one that is not in `known`. */
    session: string | null;
    known?: readonly string[];
    letters: () => string;
    limit_ms: number;
    /** Between two keys. */
    key_ms?: number;
}

/** Press, type from then on, and say when the right terminal was painted and when its process read the first key. */
export async function open_terminal({ page, heard, stand_ins, path, button, session, known = [], letters, limit_ms, key_ms = KEY_MS }: Press): Promise<Opened> {
    // A switch targets the exact tmux pane cleared before the press. Looking it up again after the
    // measurement can lose its identity on a failed tmux read and count all its keys as misdirected.
    const cleared = session ? await stand_ins.clear(session) : null;
    await button.click({ trial: true, timeout: 15_000 });
    await button.hover({ timeout: 15_000 });
    const before = new Map([...stand_ins.logs()].map(([pane, lines]) => [pane, lines.length]));
    set_wall();
    heard.length = 0;
    const sent: Sent[] = [];
    await page.mouse.down();
    await page.mouse.up();

    const pressing: Promise<void>[] = [];
    const began = performance.now();
    /** What was said since the press, without the terminal that was there before it. */
    const said = (): Event_[] => {
        const from = heard.findLast(({ kind }) => kind === 'pressed')?.at ?? Infinity;
        return heard.filter((event) => !('began' in event) || event.began >= from);
    };
    const replied = (): boolean => said().some(({ kind }) => kind === 'replied');
    for (let after = 0; after < KEYS_AFTER && performance.now() - began < limit_ms; after += replied() ? 1 : 0) {
        await pause(Math.max(0, began + sent.length * key_ms - performance.now()));
        const letter = letters();
        sent.push({ letter, at: wall() });
        pressing.push(page.keyboard.press(letter).catch(() => undefined)); // the browser answers once a page took it: never waited for here
    }
    await Promise.race([Promise.all(pressing), pause(2_000)]);
    await pause(ARRIVE_MS);

    const events = said();
    const aims = events.filter((event) => event.kind === 'aimed');
    const target = session ?? aims.map(({ src }) => arg_of(src)).find((name) => name !== null && !known.includes(name)) ?? null;
    let pane = '';
    try {
        pane = cleared ?? (target ? stand_ins.pane(target) : '');
    } catch { /* it is not there: said below */ }
    const fresh = new Map([...stand_ins.logs()].map(([name, lines]) => [name, lines.slice(before.get(name) ?? 0)]));
    const read_by = (name: string): Read[] => (fresh.get(name) ?? []).filter(({ kind }) => kind === 'read').map(({ letters: came, at }) => ({ letters: came!, at }));
    const wrong_pane = [...fresh.keys()].filter((name) => name !== pane).flatMap(read_by).reduce((total, { letters: came }) => total + came.length, 0);
    const miss = (why: string): Missed => new Missed(`${path}: ${why}`, sent.length, wrong_pane);

    if (!target || !pane) throw miss('no terminal of the right session was opened');
    if (aims.some(({ src }) => arg_of(src) !== target)) {
        const from = events.find(({ kind }) => kind === 'pressed')?.at ?? NaN;
        const way = aims.map(({ src, at }) => `${arg_of(src)} at ${Math.round(at - from)} ms`).join(', ');
        throw miss(`the terminal was not only pointed at ${target}: ${way}`);
    }
    const last = <K extends Said['kind']>(kind: K): Extract<Event_, { kind: K }> | undefined => events.findLast((event): event is Extract<Event_, { kind: K }> => event.kind === kind);
    const found = { pressed: last('pressed'), aimed: last('aimed'), loaded: last('loaded'), focused: last('focused'), shown: last('shown'), replied: last('replied') };
    const absent = Object.entries(found).filter(([, event]) => !event).map(([name]) => name);
    if (absent.length) throw miss(`within ${limit_ms} ms there was no ${absent.join(', ')}`);
    const { pressed, aimed, loaded, focused, shown, replied: reply } = found as { [K in keyof typeof found]: NonNullable<(typeof found)[K]> };

    const token = stand_ins.log(pane).findLast(({ kind }) => kind === 'began')?.token;
    if (shown.pane !== pane || shown.token !== token) throw miss('the terminal showed another process than the one of its session');
    const matched = match_keys(sent, read_by(pane));
    if (!matched) throw miss('what its process read is not what was typed');
    if (!is_answer(reply.letters, read_by(pane).map(({ letters: came }) => came).join(''))) throw miss('its answer shows other letters than it read');

    const frames = [await clock_of(page.mainFrame()), await clock_of(shown.frame)] as const;
    const on = (event: Event_): number => event.at + frames[event.frame === page.mainFrame() ? 0 : 1].offset;
    const route = ROUTES[path];
    const answer = events.find((event) => event.kind === 'answered' && event.path === route);
    if (route && !answer) throw miss(`${route} has no answer`);
    const moments: Moments = {
        pressed: on(pressed),
        ...(answer ? { answered: on(answer) } : {}),
        ...(path === 'tree' ? { checked_out: last_file_of(stand_ins.directory(target)) } : {}),
        aimed: on(aimed),
        loaded: on(loaded),
        focused: on(focused),
        shown: on(shown),
        key: matched.at,
        replied: on(reply),
    };
    return {
        session: target,
        moments,
        parts: parts_of(moments),
        keys: { sent: sent.length, early: matched.first, lost: matched.lost, wrong_pane },
        key_step: matched.first ? sent[matched.first]!.at - sent[matched.first - 1]!.at : sent[0]!.at - moments.pressed,
        clock_error: Math.max(...frames.map(({ error }) => error)),
    };
}

// -- the case --------------------------------------------------------------------------------------

/** What `scripts/speed_terminal.py` writes for one run. */
interface Config {
    url: string;
    /** The rack's root. */
    root: string;
    /** The bridge's own Python. */
    python: string;
    browser: { channel?: string; executablePath?: string };
    /** The stand-in that every wait starts from, and those that are switched to. */
    home: string;
    targets: string[];
    /** Live rows, and every linked tree as the plugin lists it, before anything is launched. */
    rows: number;
    trees: string[];
    counts: Counts;
    /** The 3D view on, off, or both: both unless a shorter case names one. */
    scenes?: readonly Scene[];
}

/** `rounds`: fresh pages for each scene. In each, every target is opened twice, and each launch is made `launches` times. `key_ms`: between
 *  two keys. Fewer keys say what typing adds to the times (`speed_terminal.py` § THE COST OF THE PROBE). */
interface Counts {
    key_ms: number;
    rounds: number;
    launches: number;
}

/** One line of stdout, as `speed_browser.py` `keep` takes them. `launched` is this case's own: its session, and its tree, are to go. */
type Finding =
    | { kind: 'up'; browser: string; renderer: string; viewport: string }
    | { kind: 'sample'; metric: string; value: number }
    | { kind: 'miss'; metric: string; why: string }
    | { kind: 'count'; counter: string; n: number }
    | { kind: 'launched'; session: string; tree: string | null }
    | { kind: 'done' };

const say = (finding: Finding): void => void process.stdout.write(`${JSON.stringify(finding)}\n`);

const VIEWPORT = { width: 1600, height: 1000 };
const SCENES: readonly Scene[] = ['3d', 'flat'];
const LIMITS: Record<Path, number> = { switch_cold: 15_000, switch_return: 15_000, new: 30_000, tree: 60_000 };

interface Snapshot {
    sessions: { session: string; live?: boolean }[];
}
interface Trees {
    worktree_trees: { path: string; branch?: string | null }[];
}

/** One fresh page of the rack, and what it is asked to open. */
class Visit {
    private readonly page: Page;
    private readonly heard: Event_[];
    private readonly stand_ins: StandIns;
    private readonly config: Config;
    private readonly scene: Scene;
    private readonly letters: () => string;

    private constructor(page: Page, heard: Event_[], stand_ins: StandIns, config: Config, scene: Scene, letters: () => string) {
        [this.page, this.heard, this.stand_ins, this.config, this.scene, this.letters] = [page, heard, stand_ins, config, scene, letters];
    }

    static async open(context: BrowserContext, stand_ins: StandIns, config: Config, scene: Scene, letters: () => string): Promise<Visit> {
        const page = await context.newPage();
        const visit = new Visit(page, await record_terminals(page), stand_ins, config, scene, letters);
        await page.goto(config.url, { waitUntil: 'commit' });
        await until('every row is there', async () => (await page.locator('.rack__list li.row--session').count()) >= config.rows, 30_000);
        await visit.go_home();
        await check_scene(page, scene);
        await pause(2_000); // what a page fetches late is not in the first wait
        return visit;
    }

    /** The scene must still be what it was said to be. */
    close(): Promise<void> {
        return check_scene(this.page, this.scene);
    }

    private row(session: string): Locator {
        const name = this.page.locator('.row__name', { hasText: new RegExp(`^${session}$`) });
        // The status mark, never the name: `harness.ts` `select_row` owns why.
        return this.page.locator('.rack__list li.row--session').filter({ has: name }).locator('.mark [role="img"]').first();
    }

    private async read<T>(path: string): Promise<T> {
        return (await (await fetch(new URL(path, this.config.url), { signal: AbortSignal.timeout(30_000) })).json()) as T;
    }

    /** Every linked tree that the plugin lists. */
    private async trees(): Promise<string[]> {
        return (await this.read<Trees>('/plugin/worktree/state')).worktree_trees.map(({ path }) => path).toSorted();
    }

    private async live(): Promise<string[]> {
        return (await this.read<Snapshot>('/snapshot')).sessions.filter(({ live }) => live !== false).map(({ session }) => session);
    }

    /** The terminal every wait begins in is a stand-in's, with the keyboard: a key that stays behind is seen. Not timed. */
    private async go_home(): Promise<void> {
        const pane = this.stand_ins.pane(this.config.home);
        await this.row(this.config.home).click({ timeout: 15_000 });
        // Asked of the terminal itself: the rack may have gone there by itself when a launch was taken back, and then no new one loads.
        await until('the first terminal is there', async () => {
            const frame = this.page.frames().find((one) => arg_of(one.url()) === this.config.home);
            return frame?.evaluate((named) => {
                const buffer = (window as unknown as Terminal).term?.buffer.active;
                return buffer?.getLine(buffer.baseY)?.translateToString(true).startsWith(named);
            }, `stand-in ${pane} `).catch(() => false); // it is navigating
        }, 15_000);
        await pause(PAUSE_MS);
    }

    private async sample(path: Path, press: Pick<Press, 'button' | 'session' | 'known'>): Promise<void> {
        const { page, heard, stand_ins, letters } = this;
        const tell = (keys: Opened['keys']): void => {
            for (const [name, n] of Object.entries(keys)) say({ kind: 'count', counter: `keys_${name}`, n });
        };
        try {
            const opened = await open_terminal({ page, heard, stand_ins, letters, path, limit_ms: LIMITS[path], key_ms: this.config.counts.key_ms, ...press });
            tell(opened.keys);
            for (const [part, value] of Object.entries(opened.parts)) say({ kind: 'sample', metric: `${path}_${part}_${this.scene}`, value });
            say({ kind: 'sample', metric: 'key_step', value: opened.key_step });
            say({ kind: 'sample', metric: 'clock_error', value: opened.clock_error });
        } catch (error) {
            const why = (error instanceof Error ? error.message : String(error)).split('\n')[0]!;
            if (error instanceof Missed) tell({ sent: error.sent, early: 0, lost: 0, wrong_pane: error.wrong_pane });
            say({ kind: 'miss', metric: `${path}_key_${this.scene}`, why });
        }
    }

    async switches(path: 'switch_cold' | 'switch_return'): Promise<void> {
        for (const [index, session] of this.config.targets.entries()) {
            await this.sample(path, { button: this.row(session), session });
            await pause(PAUSE_MS + 37 * (index % 7)); // never in step with a poll of the page
        }
    }

    async launch(path: 'new' | 'tree', turn: number): Promise<void> {
        this.heard.length = 0;
        await this.go_home();
        const { page } = this;
        const button = await launch_button(page, path);
        const known = await this.live();
        await pause(137 * (turn % 7));
        await this.sample(path, { button, session: null, known });
        const left = (await this.live()).filter((session) => !known.includes(session));
        // Its tree is asked of its own session: the plugin lists the trees it saw up to four seconds ago.
        const made = left.map((session) => ({ session, tree: path === 'tree' ? this.stand_ins.directory(session) : null }));
        for (const one of made) say({ kind: 'launched', ...one });
        await until('the rack is as it was before the launch', async () => {
            const [live, trees] = [await this.live(), await this.trees()];
            const gone = made.every(({ tree }) => tree === null || !existsSync(tree));
            return gone && live.length === known.length && trees.join() === this.config.trees.join();
        }, 60_000, 200);
    }
}

async function run_case(config: Config): Promise<void> {
    const stand_ins = new StandIns(config.root, config.python);
    stand_ins.replace_claude();
    await Promise.all([config.home, ...config.targets].map((session) => stand_ins.take(session)));
    const letters = letter_source();
    // This Mac may let one test browser run at a time, and then a launch waits for its turn.
    const browser = await chromium.launch({ ...config.browser, timeout: 600_000 });
    try {
        say({ kind: 'up', browser: browser.version(), renderer: await renderer_of(browser), viewport: `${VIEWPORT.width}x${VIEWPORT.height}` });
        const scenes = config.scenes ?? SCENES;
        for (let round = 0; round < config.counts.rounds; round += 1) {
            for (const scene of round % 2 ? scenes.toReversed() : scenes) {
                const storage = [{ name: RACK_PREFS_KEY, value: JSON.stringify({ office: scene === '3d' }) }];
                const storageState = { cookies: [], origins: [{ origin: new URL(config.url).origin, localStorage: storage }] };
                const context = await browser.newContext({ viewport: VIEWPORT, storageState });
                const visit = await Visit.open(context, stand_ins, config, scene, letters);
                await visit.switches('switch_cold');
                await visit.switches('switch_return');
                for (let turn = 0; turn < config.counts.launches; turn += 1) {
                    await visit.launch('new', turn);
                    await visit.launch('tree', turn);
                }
                await visit.close();
                await context.close();
            }
        }
        say({ kind: 'done' });
    } finally {
        await browser.close();
    }
}

/** What Chrome draws WebGL with, in its own words. */
async function renderer_of(browser: Browser): Promise<string> {
    const page = await browser.newPage();
    try {
        return await page.evaluate(() => {
            const gl = document.createElement('canvas').getContext('webgl2');
            const info = gl?.getExtension('WEBGL_debug_renderer_info');
            return String(gl?.getParameter(info?.UNMASKED_RENDERER_WEBGL ?? gl.RENDERER) ?? 'no WebGL');
        });
    } finally {
        await page.close();
    }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
    await run_case(JSON.parse(readFileSync(process.argv[2]!, 'utf8')) as Config);
}
