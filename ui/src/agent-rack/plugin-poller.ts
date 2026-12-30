/**
 * One bridge plugin's `GET`, polled while somebody wants it, re-rendering the rack only on a
 * VISIBLE change. The dev-services readout and the DEVICES section both ride it.
 *
 * Every `on_change` re-renders the whole rack, and a host with a framed rack re-posts the payload
 * into the frame, so a poller that notified per answer would repaint every few seconds for text
 * nobody can see move. `signature` is the visible surface: two answers with one signature are one
 * answer.
 *
 * ONE READ AT A TIME, AND AT MOST ONE MORE. A timer's `tick` during a read is skipped: that read is as good. A `refresh` is
 * different. Something changed, so the read already on its way may have left the bridge before it, and one more follows
 * however many asked. The answer it superseded is dropped, so it cannot draw the old state over what an action just drew.
 * Never two in a row, though: while changes keep coming, every second answer is shown, each newer than the last.
 * `create_read_lane` is that rule alone, for a poller with a timer of its own (`worktree-client.ts`).
 *
 * A TIMER THAT RESTS. Where the bridge tells of every change, and a telling that got lost is found by a read that goes on
 * anyway (`rack-ingestor.ts` `vouches`), asking on a timer as well finds nothing. While `rests` says so, `poll` asks once in
 * `REST_MS` instead of each time: the backstop for what nobody thought of. A `refresh` never rests, and one that came while
 * nobody wanted the answer is still owed, so the next `poll` reads. The owner says no as long as what it holds is not whole:
 * a read that failed is tried again at the timer's own pace.
 *
 * It also owns whether the page may ask a plugin at all (`mounted_plugin_fetch`).
 *
 * Free of the DOM, like `worktree-client.ts`: every rack payload owner loads it, and it runs
 * under bare `node --test`.
 */
import { local_fetch } from '../engine/terminal/local-network-gate.ts';
import type { BaseUrl, FetchImpl } from './worktree-client.ts';

/** A rack poller's injectable I/O — the fakes a test hands in. */
export interface PollerIoDeps {
    fetch_impl?: FetchImpl;
    set_interval?: (fn: () => void, ms: number) => ReturnType<typeof setInterval>;
    clear_interval?: (handle: ReturnType<typeof setInterval>) => void;
}

/** That I/O with the real defaults filled in; the fetch default carries the local-network gate. */
export function poller_io(deps: PollerIoDeps): {
    do_fetch: FetchImpl;
    start_timer: (fn: () => void, ms: number) => ReturnType<typeof setInterval>;
    stop_timer: (handle: ReturnType<typeof setInterval>) => void;
} {
    return {
        do_fetch: deps.fetch_impl ?? ((...args) => local_fetch(...args)),
        start_timer: deps.set_interval ?? ((fn, ms) => setInterval(fn, ms)),
        stop_timer: deps.clear_interval ?? ((handle) => clearInterval(handle)),
    };
}

/** The longest a resting `poll` goes without a read. */
export const REST_MS = 60_000;

/** The same budget as the status poll; loopback answers in milliseconds. */
const STATE_TIMEOUT_MS = 2500;

/** `/plugin/<name>` and everything under it: a plugin's routes (`plugins/README.md` § The contract). */
const PLUGIN_ROUTE_RE = /^\/plugin\/([^/]+)(?:\/|$)/;

/** The plugin a request URL belongs to, or null for one of the bridge's own routes. */
export function plugin_of_url(input: Parameters<typeof fetch>[0]): string | null {
    const href = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    try {
        return PLUGIN_ROUTE_RE.exec(new URL(href, 'http://bridge.invalid').pathname)?.[1] ?? null;
    } catch {
        return null;
    }
}

/**
 * THE decision whether the page may ask a plugin anything: a fetch that sends a plugin's route
 * only while `mounted()` (the last `/snapshot`'s `plugins`) lists that plugin. Every other route
 * passes straight through.
 *
 * Why at the fetch, not in each poller's `wanted`: a section reads its plugin through more than
 * one client (the worktree poller, the REPO owner, the harbor poller under it), and a `wanted`
 * that one of them forgot is a request every few seconds that can only 404 and log a console
 * error. Every plugin client takes a `fetch_impl`, so the owner hands them all this one.
 *
 * A refused request answers here what the bridge itself answers for a plugin it does not mount:
 * a 404. Every client already reads that as "no plugin" (`fetch_plugin_state`), so a section
 * draws exactly what it draws for no data, and a plugin that appears in a later snapshot is read
 * on its owner's next tick.
 *
 * Unknown is not listed. The bridge omits `plugins` when it mounts none, and before the first
 * snapshot nothing is known, so neither sends a plugin request.
 */
export function mounted_plugin_fetch(fetch_impl: FetchImpl, mounted: () => readonly string[] | undefined): FetchImpl {
    return (input, init) => {
        const plugin = plugin_of_url(input);
        if (plugin !== null && !(mounted() ?? []).includes(plugin)) {
            return Promise.resolve(new Response(null, { status: 404, statusText: 'Not Found' }));
        }
        return fetch_impl(input, init);
    };
}

/**
 * `path`'s JSON through `parse`, or null when the plugin is not mounted (a 404) or the bridge
 * did not answer. Null grows no UI: an older bridge simply never had the surface.
 */
export async function fetch_plugin_state<T>(
    base_url: BaseUrl,
    path: string,
    parse: (body: unknown) => T | null,
    fetch_impl: FetchImpl = (...args) => local_fetch(...args)
): Promise<T | null> {
    try {
        const response = await fetch_impl(base_url(path), { signal: AbortSignal.timeout(STATE_TIMEOUT_MS) });
        if (!response.ok) return null;
        return parse(await response.json());
    } catch {
        return null;
    }
}

/** What a route says: its answer, null where this bridge has no such route (a 404), undefined when it did not answer. `read` is
 *  a client's own reader (`fetch_plugin_state`), whose null is either of the two. */
export async function fetch_or_absent<T>(
    read: (do_fetch: FetchImpl) => Promise<T | null>,
    do_fetch: FetchImpl = (...args) => local_fetch(...args)
): Promise<T | null | undefined> {
    let absent = false;
    const said = await read(async (...args) => {
        const response = await do_fetch(...args);
        absent = response.status === 404;
        return response;
    });
    return said ?? (absent ? null : undefined);
}

export interface ReadLaneDeps<T> {
    read: () => Promise<T>;
    show: (answer: T) => void;
    /** While false, `poll` and `refresh` send nothing. */
    wanted: () => boolean;
    /** While true, `poll` reads once in `REST_MS` (the file's header: a timer that rests). Default: never. */
    rests?: () => boolean;
}

export interface ReadLane {
    /** The timer's read: skipped during another. */
    poll: () => Promise<void>;
    /** Something changed: a read that begins from here on, if one is `wanted`. Resolves once it is shown. */
    refresh: () => Promise<void>;
    /** `refresh`, wanted or not: for an owner that reads after an action of its own. */
    demand: () => Promise<void>;
}

/** One read at a time, and at most one more: the file's header owns the rule. */
export function create_read_lane<T>(deps: ReadLaneDeps<T>): ReadLane {
    let in_flight = false;
    /** The read that is on its way, for a `refresh` to wait for. */
    let reading: Promise<void> = Promise.resolve();
    /** Something changed since the last read began. */
    let dirty = false;
    let demanded = false;
    /** When the last read began. */
    let read_at = -Infinity;
    const is_resting = (): boolean => !dirty && Date.now() - read_at < REST_MS && (deps.rests?.() ?? false);
    const owes_another = (): boolean => demanded || (dirty && deps.wanted());

    async function run(): Promise<void> {
        try {
            let dropped = false;
            do {
                dirty = false;
                demanded = false;
                read_at = Date.now();
                const answer = await deps.read();
                dropped = owes_another() && !dropped;
                if (!dropped) deps.show(answer);
            } while (owes_another());
        } finally {
            in_flight = false; // in the same step as the last look at `owes_another`, so no refresh falls between the two
        }
    }

    function begin(): Promise<void> {
        in_flight = true;
        reading = run();
        return reading;
    }

    async function poll(): Promise<void> {
        if (!in_flight && deps.wanted() && !is_resting()) await begin();
    }

    return {
        poll,
        refresh: async () => {
            dirty = true;
            await (in_flight ? reading : poll());
        },
        demand: async () => {
            demanded = true;
            await (in_flight ? reading : begin());
        },
    };
}

export interface PluginPollerDeps<T> extends PollerIoDeps {
    fetch: (do_fetch: FetchImpl) => Promise<T | null>;
    /** What the rack can SEE of an answer; equal signatures do not notify. */
    signature: (state: T | null) => string;
    on_change: () => void;
    /** Read on every tick: while false, the poller sends nothing at all. */
    wanted: () => boolean;
    poll_interval_ms: number;
}

export interface PluginPoller<T> {
    /** The last answer, or null (no plugin / not asked yet). */
    state: () => T | null;
    tick: () => Promise<void>;
    /** Something changed: read what is so NOW, after the read that is on its way if there is one (the file's header). While
     *  not `wanted` it sends nothing, and the owner's first tick after that reads it. Resolves once that read is shown. */
    refresh: () => Promise<void>;
    start: () => void;
    stop: () => void;
}

export function create_plugin_poller<T>(deps: PluginPollerDeps<T>): PluginPoller<T> {
    const { do_fetch, start_timer, stop_timer } = poller_io(deps);

    let state: T | null = null;
    let signature = '';
    let timer: ReturnType<typeof setInterval> | null = null;

    function show(next: T | null): void {
        const next_signature = deps.signature(next);
        if (next_signature === signature) return;
        signature = next_signature;
        state = next;
        deps.on_change();
    }

    const lane = create_read_lane<T | null>({ read: () => deps.fetch(do_fetch), show, wanted: deps.wanted });
    const tick = lane.poll;

    return {
        state: () => state,
        tick,
        refresh: lane.refresh,
        start: () => {
            if (timer !== null) return;
            void tick();
            timer = start_timer(() => void tick(), deps.poll_interval_ms);
        },
        stop: () => {
            if (timer !== null) stop_timer(timer);
            timer = null;
        },
    };
}
