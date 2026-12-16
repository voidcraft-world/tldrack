/**
 * The rack's SCRIPT RUNS section: what each `tldrack run` script is doing, live, read from the bridge's ring
 * (`GET /script-runs`), one run's trace (`GET /script-runs/trace?run=`) and the script it ran
 * (`GET /script-runs/source?run=`). The wire, its bounds and why it never holds a value: owned by
 * `schemas/src/script-runs.ts` — see the note there. What a row says and how a run becomes a timeline: owned by
 * `script-run-timeline.ts`. This file decides WHEN to ask, and what a late answer is worth.
 *
 * THE SWITCH FIRST, THEN THE RING. The runner is experimental and off on every install until the operator switches
 * it on for their own rack (`bridge/tldrack/features.py`, key `script_runner`; `rack_script/trial.py` owns who may
 * then run). The page reads that switch from `GET /features` (`feature-switch.ts`) and asks nothing of
 * `/script-runs*` unless it says on: with the runner off the page sends ZERO script-run requests and grows no
 * section. A bridge that does not know the switch is off; one that knows it but refuses the ring (403, switched off
 * since the last read) or predates the route (404) is no section too, and the switch is reread at once.
 *
 * WHAT IS ASKED, AND WHEN. Nothing at all while the page is hidden.
 *
 *   the ring    The head is a readout (running, runs this hour, bytes kept out of context), so the ring is read
 *               every RING_POLL_MS while the switch is on, folded or not: one small metadata list. Open with a
 *               run going, every TICK_MS, so the running row's current call and deadline move.
 *   one trace   Only while that run's row is open, and only one row is open at a time. Read at once, then every
 *               TICK_MS while the run goes; it stops once the run has ended and its runner's last word is in
 *               (or FINAL_GRACE_TICKS after its end, for a runner that never said it). Folded: no trace request,
 *               ever, since folding closes the row.
 *   the source  Only on SOURCE, once per open, by the explicit read. Never polled.
 *
 * The ring holds at most `SCRIPT_RUNS_RECENT_MAX` runs and has no cursor, so it is read whole and paged on the
 * page: ROWS_PAGE rows, and MORE draws the next page.
 *
 * A LATE ANSWER IS DROPPED, NEVER MERGED, as in the MEMORY section (`shared-memory-client.ts` owns the rule). A row
 * open, a row close, a fold and a dispose each start a new row generation; a trace or source answer is folded in only
 * when it was asked in the generation still current. A ring answer feeds the head as well as the rows, so it is
 * dropped only after the switch went off or the transport was disposed (a page switches bridge by building a new
 * transport, which disposes this one).
 *
 * THE BRIDGE'S CLOCK. Ages are worked out on the bridge's clock (`script-run-timeline.ts` § TIMES ARE THE BRIDGE'S).
 * The offset is measured at each ring read: from a running run's `started_at + elapsed_s` when one is going (exact
 * to the millisecond), else from the reply's `Date` header, else the last offset holds.
 *
 * `on()` is the page's one readable "the runner is on for this rack": the LAUNCH fork's RUNNER is drawn from it
 * (`RackPayload.script_runner`).
 *
 * OFF THE FIRST PAINT: loaded by dynamic `import()` from `rack-http-transport.ts`, and its components from
 * `AgentRackComponent.vue`, for the reason `shared-memory-client.ts` gives (OFF THE FIRST PAINT there).
 *
 * Free of the DOM, like `devices-client.ts`: it runs under bare `node --test`.
 */
import {
    SCRIPT_RUN_ID_RE,
    SCRIPT_RUN_SOURCE_ROUTE,
    SCRIPT_RUN_TRACE_ROUTE,
    SCRIPT_RUNS_ROUTE,
    script_run_refusal_schema,
    script_run_schema,
    script_run_source_reply_schema,
    script_run_trace_reply_schema,
    type ScriptRun,
    type ScriptRunEvent,
} from '@tldrack/schemas/script-runs.ts';

import { create_feature_switch } from './feature-switch.ts';
import { SCRIPT_RUNNER_FEATURE } from './launch-fork.ts';
import { watch_page_return } from './page-return.ts';
import { order_runs, ring_head, type RingHead } from './script-run-timeline.ts';
import { poller_io, type BaseUrl, type FetchImpl, type PollerIoDeps } from './worktree-client.ts';

/** `SCRIPT_RUNNER_FEATURE`, the switch's key in `GET /features`: owned by `launch-fork.ts` — see the note there. */
export { SCRIPT_RUNS_ROUTE, SCRIPT_RUN_TRACE_ROUTE, SCRIPT_RUN_SOURCE_ROUTE, SCRIPT_RUNNER_FEATURE };
/** The owner's one clock: the fastest anything is read. */
export const SCRIPT_RUNS_TICK_MS = 1_000;
/** How often the ring is read when nothing open is moving. */
export const SCRIPT_RUNS_RING_POLL_MS = 5_000;
/** Rows a page of the list draws; MORE draws the next. */
export const SCRIPT_RUNS_ROWS_PAGE = 8;
/** Trace reads after a run's end while its runner's last word is not in (file header). */
export const SCRIPT_RUN_FINAL_GRACE_TICKS = 3;
/** Loopback answers in milliseconds; a phone over a tailnet gets the status poll's budget. */
const SCRIPT_RUNS_TIMEOUT_MS = 2500;
/** An error sentence, as drawn. */
const ERROR_CHARS = 200;

// ── reads ────────────────────────────────────────────────────────────────────

export interface RingReply {
    runs: ScriptRun[];
    /** Entries this page could not read and left out, never guessed. */
    unreadable: number;
    /** The reply's `Date` header, epoch seconds, when the page may read it. */
    date_s: number | null;
}

/** `ok`; `off` (403: the switch went off since it was read); `missing` (404: a bridge from before the route);
 *  `failed`: keep the last answer. */
export type RingRead = { kind: 'ok'; reply: RingReply } | { kind: 'off' } | { kind: 'missing' } | { kind: 'failed'; error: string };

/** The ring's body, each run read alone: a run this page cannot read is left out and counted. */
export function parse_ring(body: unknown): Omit<RingReply, 'date_s'> | null {
    const listed = typeof body === 'object' && body !== null ? (body as { runs?: unknown }).runs : undefined;
    if (!Array.isArray(listed)) return null;
    const runs: ScriptRun[] = [];
    for (const raw of listed) {
        const parsed = script_run_schema.safeParse(raw);
        if (parsed.success) runs.push(parsed.data);
    }
    return { runs, unreadable: listed.length - runs.length };
}

async function get_json(fetch_impl: FetchImpl, url: string): Promise<{ response: Response; body: unknown } | { failed: string }> {
    let response: Response;
    try {
        response = await fetch_impl(url, { signal: AbortSignal.timeout(SCRIPT_RUNS_TIMEOUT_MS) });
    } catch {
        return { failed: 'the bridge did not answer' };
    }
    let body: unknown = null;
    try {
        body = await response.json();
    } catch {
        body = null;
    }
    return { response, body };
}

function refusal_text(status: number, body: unknown): { code: string | undefined; error: string } {
    const refusal = script_run_refusal_schema.safeParse(body);
    const said = refusal.success ? refusal.data.error.trim() : '';
    return {
        code: refusal.success ? refusal.data.code : undefined,
        error: (said || `the bridge answered ${status}`).slice(0, ERROR_CHARS),
    };
}

/** The whole ring, newest first. Never throws. */
export async function fetch_ring(base_url: BaseUrl, fetch_impl: FetchImpl): Promise<RingRead> {
    const got = await get_json(fetch_impl, base_url(SCRIPT_RUNS_ROUTE));
    if ('failed' in got) return { kind: 'failed', error: got.failed };
    const { response, body } = got;
    if (response.status === 403) return { kind: 'off' };
    if (response.status === 404) return { kind: 'missing' };
    if (!response.ok) return { kind: 'failed', error: refusal_text(response.status, body).error };
    const ring = parse_ring(body);
    if (ring === null) return { kind: 'failed', error: 'the bridge sent a list this page cannot read' };
    const date = Date.parse(response.headers.get('Date') ?? '');
    return { kind: 'ok', reply: { ...ring, date_s: Number.isFinite(date) ? date / 1000 : null } };
}

export type RunRead<T> =
    | { kind: 'ok'; reply: T }
    /** The switch went off between two reads. */
    | { kind: 'off' }
    /** The run left the ring, the copy of its script is gone or changed, or the bridge predates the route. */
    | { kind: 'gone'; error: string }
    | { kind: 'failed'; error: string };

async function fetch_run_read<T>(
    base_url: BaseUrl,
    route: string,
    run: string,
    parse: (body: unknown) => T | null,
    fetch_impl: FetchImpl
): Promise<RunRead<T>> {
    if (!SCRIPT_RUN_ID_RE.test(run)) return { kind: 'gone', error: 'not a run id' };
    const got = await get_json(fetch_impl, base_url(`${route}?run=${encodeURIComponent(run)}`));
    if ('failed' in got) return { kind: 'failed', error: got.failed };
    const { response, body } = got;
    if (!response.ok) {
        const { code, error } = refusal_text(response.status, body);
        if (response.status === 403 && code === 'runner_off') return { kind: 'off' };
        if (response.status === 404 || response.status === 409) return { kind: 'gone', error };
        return { kind: 'failed', error };
    }
    const reply = parse(body);
    return reply === null ? { kind: 'failed', error: 'the bridge sent an answer this page cannot read' } : { kind: 'ok', reply };
}

export interface TraceReply {
    run: ScriptRun;
    events: ScriptRunEvent[];
}

export function fetch_trace(base_url: BaseUrl, run: string, fetch_impl: FetchImpl): Promise<RunRead<TraceReply>> {
    return fetch_run_read(
        base_url,
        SCRIPT_RUN_TRACE_ROUTE,
        run,
        (body) => {
            const parsed = script_run_trace_reply_schema.safeParse(body);
            return parsed.success ? { run: parsed.data.run, events: parsed.data.events } : null;
        },
        fetch_impl
    );
}

export interface SourceReply {
    bytes: number;
    truncated: boolean;
    text: string;
}

export function fetch_source(base_url: BaseUrl, run: string, fetch_impl: FetchImpl): Promise<RunRead<SourceReply>> {
    return fetch_run_read(
        base_url,
        SCRIPT_RUN_SOURCE_ROUTE,
        run,
        (body) => {
            const parsed = script_run_source_reply_schema.safeParse(body);
            return parsed.success && parsed.data.run === run
                ? { bytes: parsed.data.bytes, truncated: parsed.data.truncated, text: parsed.data.text }
                : null;
        },
        fetch_impl
    );
}

/**
 * The bridge's clock minus the page's, in seconds, at a ring read made at `page_now_ms` (file header § THE BRIDGE'S
 * CLOCK): a run still going before its deadline says the bridge's now exactly; else the `Date` header; else null.
 */
export function clock_offset(reply: RingReply, page_now_ms: number): number | null {
    const live = reply.runs.find((run) => run.outcome === null && run.elapsed_s < run.timeout_s);
    if (live) return live.started_at + live.elapsed_s - page_now_ms / 1000;
    return reply.date_s === null ? null : reply.date_s - page_now_ms / 1000;
}

// ── what the section draws ───────────────────────────────────────────────────

/**
 *   loading  open, the first answer not back yet.
 *   ready    the answer is in.
 *   failed   the last read failed; `error` says why, and what was read before it is kept.
 *   gone     (a row, a source) the bridge has no such run any more, or no faithful copy of its script.
 */
export type ReadStatus = 'idle' | 'loading' | 'ready' | 'failed' | 'gone';

export interface ScriptSourceView {
    open: boolean;
    status: ReadStatus;
    text?: string;
    bytes?: number;
    truncated?: boolean;
    error?: string;
}

/** The open row: its run as the trace read has it, its events, and its source on demand. */
export interface ScriptRunDetail {
    id: string;
    status: ReadStatus;
    /** The run as the last trace read had it; the ring's copy until the first trace read lands. */
    run: ScriptRun | null;
    events: ScriptRunEvent[];
    error?: string;
    source: ScriptSourceView;
}

/** The payload's `script_runs`. Present only while the runner is on (`RackPayload.script_runs`). Plain data: it
 *  crosses a postMessage boundary to a framed rack. */
export interface ScriptRunsView {
    open: boolean;
    /** The ring read's state; a folded section shows the head from the last answer. */
    status: ReadStatus;
    error?: string;
    head: RingHead;
    /** Open only: running first, then newest first, one page at a time. */
    runs: ScriptRun[];
    /** Rows past the page drawn. */
    more: number;
    /** Ring entries this page could not read. */
    unreadable: number;
    /** The open row, if one is. */
    row: ScriptRunDetail | null;
    /** The bridge's clock minus the page's, seconds (file header § THE BRIDGE'S CLOCK). */
    clock_offset_s: number;
}

/** What the rack sends as the `'script_runs'` action's value. Explicit, never a toggle: a relayed press lands once.
 *  `row:<run id>` opens that row (and closes any other). */
export const SCRIPT_RUNS_ACTIONS = ['open', 'close', 'more', 'row-close', 'source-open', 'source-close'] as const;
export type ScriptRunsAction = (typeof SCRIPT_RUNS_ACTIONS)[number] | { row: string };

export function parse_script_runs_action(value: unknown): ScriptRunsAction | null {
    if (typeof value !== 'string') return null;
    if (value.startsWith('row:')) {
        const id = value.slice(4);
        return SCRIPT_RUN_ID_RE.test(id) ? { row: id } : null;
    }
    return SCRIPT_RUNS_ACTIONS.find((action) => action === value) ?? null;
}

/** The action value that opens `run`'s row. */
export function row_action(run: string): string {
    return `row:${run}`;
}

// ── the section's owner ──────────────────────────────────────────────────────

export interface ScriptRunsBrowserDeps extends PollerIoDeps {
    base_url: BaseUrl;
    on_change: () => void;
    /** The switch is on. Read before every request. */
    enabled: () => boolean;
    /** The page is on screen. Read before every request. */
    visible: () => boolean;
    /** The bridge said off, or a read failed: worth rereading the switch for. */
    on_refused?: () => void;
    /** The page's clock, ms. */
    now_ms?: () => number;
}

export interface ScriptRunsBrowser {
    view: () => ScriptRunsView;
    act: (action: ScriptRunsAction) => void;
    /** One beat of the clock: reads whatever is due. The timer and a page return call it. */
    tick: (force_ring?: boolean) => Promise<void>;
    /** Start the clock (the switch went on). */
    start: () => void;
    /** The ring has answered since the switch went on: until then there is nothing to draw. */
    served: () => boolean;
    /** Fold, forget every answer and stop the clock: the switch went off. */
    reset: () => void;
    dispose: () => void;
}

interface OpenRow {
    id: string;
    status: ReadStatus;
    reply: TraceReply | null;
    error?: string;
    /** Trace reads since the reply first said the run ended. */
    after_end: number;
    source: ScriptSourceView;
}

const EMPTY_HEAD: RingHead = ring_head([], 0);

export function create_script_runs_browser(deps: ScriptRunsBrowserDeps): ScriptRunsBrowser {
    const { do_fetch, start_timer, stop_timer } = poller_io(deps);
    const now_ms = deps.now_ms ?? (() => Date.now());
    const ring_every = Math.max(1, Math.round(SCRIPT_RUNS_RING_POLL_MS / SCRIPT_RUNS_TICK_MS));

    let open = false;
    let shown = SCRIPT_RUNS_ROWS_PAGE;
    let ring: RingReply | null = null;
    let ring_status: ReadStatus = 'idle';
    let ring_error: string | undefined;
    let offset_s = 0;
    let row: OpenRow | null = null;
    /** Owned by the file header's A LATE ANSWER IS DROPPED: `ring_generation` for the ring, `row_generation` for a
     *  row's trace and source. */
    let ring_generation = 0;
    let row_generation = 0;
    let ring_out = false;
    /** The bridge answered 404 for the ring: it predates the route. Nothing more is asked until the page comes
     *  back or the switch moves, so a bridge mid-upgrade is found without a request every beat. */
    let missing = false;
    let trace_out: number | null = null;
    let source_out: number | null = null;
    let beats = 0;
    let timer: ReturnType<typeof setInterval> | null = null;
    let disposed = false;

    function may_ask(): boolean {
        return !disposed && deps.enabled() && deps.visible();
    }

    function running(): boolean {
        return (ring?.runs ?? []).some((run) => run.outcome === null);
    }

    function row_wants_trace(open_row: OpenRow): boolean {
        if (open_row.status === 'gone') return false;
        const run = open_row.reply?.run;
        if (!run) return true;
        if (run.outcome === null) return true;
        return run.trace?.final !== true && open_row.after_end < SCRIPT_RUN_FINAL_GRACE_TICKS;
    }

    async function read_ring(): Promise<void> {
        if (ring_out || missing || !may_ask()) return;
        const mine = ring_generation;
        ring_out = true;
        const asked_at = now_ms();
        const read = await fetch_ring(deps.base_url, do_fetch);
        ring_out = false;
        if (mine !== ring_generation || disposed) return;
        if (read.kind === 'off' || read.kind === 'missing') {
            if (read.kind === 'missing') {
                missing = true;
                // Nothing this bridge served can stand: the section goes away.
                forget();
                deps.on_change();
            }
            deps.on_refused?.();
            return;
        }
        if (read.kind === 'failed') {
            ring_status = 'failed';
            ring_error = read.error;
            deps.on_refused?.();
        } else {
            ring = read.reply;
            ring_status = 'ready';
            ring_error = undefined;
            offset_s = clock_offset(read.reply, asked_at) ?? offset_s;
        }
        deps.on_change();
    }

    async function read_trace(): Promise<void> {
        const open_row = row;
        if (!open_row || !open || !may_ask() || trace_out === row_generation || !row_wants_trace(open_row)) return;
        const mine = row_generation;
        trace_out = mine;
        const read = await fetch_trace(deps.base_url, open_row.id, do_fetch);
        if (trace_out === mine) trace_out = null;
        if (mine !== row_generation || disposed || row !== open_row) return;
        if (read.kind === 'off') {
            deps.on_refused?.();
            return;
        }
        if (read.kind === 'ok') {
            if (read.reply.run.outcome !== null) open_row.after_end += 1;
            open_row.reply = read.reply;
            open_row.status = 'ready';
            open_row.error = undefined;
        } else {
            open_row.status = read.kind === 'gone' ? 'gone' : open_row.reply ? 'ready' : 'failed';
            open_row.error = read.error;
        }
        deps.on_change();
    }

    async function read_source(): Promise<void> {
        const open_row = row;
        if (!open_row || !open_row.source.open || !may_ask() || source_out === row_generation) return;
        const mine = row_generation;
        source_out = mine;
        open_row.source = { open: true, status: 'loading' };
        deps.on_change();
        const read = await fetch_source(deps.base_url, open_row.id, do_fetch);
        if (source_out === mine) source_out = null;
        if (mine !== row_generation || disposed || row !== open_row || !open_row.source.open) return;
        if (read.kind === 'off') {
            open_row.source = { open: true, status: 'idle' };
            deps.on_refused?.();
        } else if (read.kind === 'ok') {
            open_row.source = { open: true, status: 'ready', ...read.reply };
        } else {
            open_row.source = { open: true, status: read.kind, error: read.error };
        }
        deps.on_change();
    }

    async function tick(force_ring = false): Promise<void> {
        if (!may_ask()) return;
        if (force_ring) missing = false;
        beats += 1;
        const ring_due = force_ring || beats % ring_every === 0 || (open && running());
        await Promise.all([ring_due ? read_ring() : undefined, read_trace()]);
    }

    function stop(): void {
        if (timer !== null) stop_timer(timer);
        timer = null;
    }

    function close_row(): void {
        row_generation += 1;
        trace_out = null;
        source_out = null;
        row = null;
    }

    function act(action: ScriptRunsAction): void {
        if (disposed) return;
        if (typeof action === 'object') {
            if (!open || row?.id === action.row) return;
            close_row();
            row = { id: action.row, status: 'loading', reply: null, after_end: 0, source: { open: false, status: 'idle' } };
            deps.on_change();
            void read_trace();
            return;
        }
        switch (action) {
            case 'open':
                if (open) return;
                open = true;
                shown = SCRIPT_RUNS_ROWS_PAGE;
                if (ring_status === 'idle') ring_status = 'loading';
                deps.on_change();
                void read_ring();
                return;
            case 'close':
                if (!open) return;
                open = false;
                close_row();
                deps.on_change();
                return;
            case 'more':
                if (!open) return;
                shown += SCRIPT_RUNS_ROWS_PAGE;
                deps.on_change();
                return;
            case 'row-close':
                if (!row) return;
                close_row();
                deps.on_change();
                return;
            case 'source-open':
                if (!row || row.source.open) return;
                row.source = { open: true, status: 'idle' };
                void read_source();
                return;
            case 'source-close':
                if (!row || !row.source.open) return;
                // A source read still out is dropped: its answer finds the source closed.
                source_out = null;
                row.source = { open: false, status: 'idle' };
                deps.on_change();
                return;
        }
    }

    /** Fold and drop every answer: what the switch going off and a bridge without the route both leave. */
    function forget(): void {
        ring_generation += 1;
        ring_out = false;
        close_row();
        open = false;
        ring = null;
        ring_status = 'idle';
        ring_error = undefined;
    }

    function detail(): ScriptRunDetail | null {
        if (!row) return null;
        const { id } = row;
        const ring_copy = ring?.runs.find((run) => run.id === id) ?? null;
        return {
            id,
            status: row.status,
            run: row.reply?.run ?? ring_copy,
            events: row.reply?.events ?? [],
            ...(row.error !== undefined ? { error: row.error } : {}),
            source: { ...row.source },
        };
    }

    return {
        view: () => {
            const ordered = order_runs(ring?.runs ?? []);
            return {
                open,
                status: ring_status,
                ...(ring_error !== undefined ? { error: ring_error } : {}),
                head: ring ? ring_head(ring.runs, now_ms() / 1000 + offset_s) : EMPTY_HEAD,
                runs: open ? ordered.slice(0, shown) : [],
                more: open ? Math.max(0, ordered.length - shown) : 0,
                unreadable: ring?.unreadable ?? 0,
                row: open ? detail() : null,
                clock_offset_s: offset_s,
            };
        },
        act,
        tick,
        start: () => {
            if (timer !== null || disposed) return;
            timer = start_timer(() => void tick(), SCRIPT_RUNS_TICK_MS);
            void tick(true);
        },
        served: () => ring !== null,
        reset: () => {
            stop();
            missing = false;
            forget();
        },
        dispose: () => {
            disposed = true;
            ring_generation += 1;
            close_row();
            stop();
        },
    };
}

// ── the one thing the transport holds ────────────────────────────────────────

export interface ScriptRunsOwnerDeps extends PollerIoDeps {
    base_url: BaseUrl;
    on_change: () => void;
    /** The page is on screen. Absent: the document says (`document.hidden`). */
    visible?: () => boolean;
    now_ms?: () => number;
}

export interface ScriptRunsOwner {
    /** The payload's `script_runs`: undefined while the runner is off or the bridge does not serve the ring. */
    view: () => ScriptRunsView | undefined;
    /** The runner is on for this rack: its switch says so (file header). */
    on: () => boolean;
    /** A `'script_runs'` press; a value that is not one (`parse_script_runs_action`), or a press while off, does nothing. */
    act: (value: unknown) => void;
    /** Ask now, whatever the clock says: the page came back. */
    tick: () => Promise<void>;
    dispose: () => void;
}

/** The switch and the section together, started: the switch first, everything else only while it says on. */
export function create_script_runs_owner(deps: ScriptRunsOwnerDeps): ScriptRunsOwner {
    const visible = deps.visible ?? (() => !document.hidden);
    const on = (): boolean => runner_switch.state() === true;
    const runner_switch = create_feature_switch({
        ...deps,
        key: SCRIPT_RUNNER_FEATURE,
        wanted: visible,
        on_change: () => {
            if (on()) browser.start();
            else browser.reset();
            deps.on_change();
        },
    });
    const browser = create_script_runs_browser({
        ...deps,
        visible,
        enabled: on,
        on_refused: () => void runner_switch.tick(),
    });
    async function tick(): Promise<void> {
        await runner_switch.tick();
        await browser.tick(true);
    }
    // Coming back reads at once: the other half of resting while hidden (`page-return.ts` owns why).
    const stop_return = watch_page_return((how) => {
        if (how === 'visible') void tick();
    });
    runner_switch.start();
    return {
        view: () => (on() && browser.served() ? browser.view() : undefined),
        on,
        act: (value) => {
            const action = parse_script_runs_action(value);
            if (action !== null && on()) browser.act(action);
        },
        tick,
        dispose: () => {
            stop_return();
            runner_switch.stop();
            browser.dispose();
        },
    };
}
