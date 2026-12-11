/**
 * The rack's MEMORY section: the rack scope of shared memory (`GET /memory`), read only while the section is open
 * and the page is on screen. What a record is, the bounds and the paging rule: owned by
 * `schemas/src/shared-memory.ts` — see the note there. This file decides when to ask and what a late answer is worth.
 *
 * TWO GATES, BOTH BEFORE ANY REQUEST.
 *
 *   the switch  Shared memory is an experimental part the operator switches on (`bridge/tldrack/features.py`,
 *               key `shared_memory`). The page reads it from `GET /features`, the row the Settings page draws,
 *               and gives the answer `settings/features-client.ts` `parse_features` gives for that key (a test
 *               holds the two together); it reads the one row itself so this lazy chunk does not drag the
 *               Settings page's schema and request chain into the rack's preload list. Off, or a bridge that
 *               does not know the key (older, or from before the switch existed), grows no section and sends
 *               no memory request. A failed read keeps the last answer: a bridge that hiccups does not fold an
 *               open section.
 *   the head    The section starts collapsed on every page load. Collapsed, hidden, or switched off, the browser
 *               sends nothing; open, it reads the first page at once and again every MEMORY_BROWSER_POLL_MS.
 *
 * A LATE ANSWER IS DROPPED, NEVER MERGED. Every open, close, view change and dispose starts a new generation, and
 * a reply is folded in only when it was asked in the generation that is still current. So a reply that lands after
 * the section closed, after OBSERVATIONS became ALL, or after the page (or the bridge it reads) went away, changes
 * nothing. A page switches bridge by building a new transport, which disposes this one.
 *
 * An older bridge with the switch but not the route answers 404: the section says so and stops asking until it is
 * opened again. Any other failure is said in one line and the next poll tries again; it also rereads the switch at
 * once, so a section whose bridge was switched off since the last read goes away now, not a minute later.
 *
 * OFF THE FIRST PAINT. The rack page loads this module with a dynamic `import()` once it is up
 * (`rack-http-transport.ts`), and the section's component the same way (`AgentRackComponent.vue`), so an
 * experimental part that is off by default adds nothing to the bytes every rack load waits for
 * (`scripts/bundle_size.py`). `create_memory_owner` is the one thing the transport holds, and the component
 * imports only types from here: a value import would make this chunk a static dependency of both, and every
 * file it needs a name in the rack's preload list.
 *
 * Values are drawn as text, never as markup (`SharedMemoryBar.vue` uses interpolation only): a record is whatever
 * some session wrote.
 *
 * Free of the DOM, like `devices-client.ts`: it runs under bare `node --test`.
 */
import {
    MEMORY_BROWSER_POLL_MS,
    MEMORY_EMPTY_PAGES,
    MEMORY_PAGE_SIZE,
    MEMORY_ROUTE,
    memory_can_page_more,
    memory_error_reply_schema,
    memory_list_reply_schema,
    memory_page_merge,
    memory_query,
    type MemoryListReply,
    type MemoryPageState,
    type MemoryRecord,
    type MemoryValue,
} from '@tldrack/schemas/shared-memory.ts';

import { watch_page_return } from './page-return.ts';
import { create_plugin_poller, fetch_plugin_state, type PluginPoller } from './plugin-poller.ts';
import { poller_io, type BaseUrl, type FetchImpl, type PollerIoDeps } from './worktree-client.ts';

/** The switch's key in `GET /features`. */
export const SHARED_MEMORY_FEATURE = 'shared_memory';

/** Where the operator's own findings live: OBSERVATIONS shows these, ALL every key. */
export const OBSERVATIONS_PREFIX = 'observations/';

/**
 * How soon the rack notices the switch moved on the Settings page. Coming back to the rack rereads it at once
 * (`page-return.ts`), which is how a switch flipped in another tab usually arrives; this is the backstop.
 */
export const MEMORY_SWITCH_POLL_MS = 30_000;

/** Loopback answers in milliseconds; a phone over a tailnet gets the status poll's budget. */
const MEMORY_TIMEOUT_MS = 2500;

/** The preview's length, in characters, before it is cut with `…`. */
export const MEMORY_PREVIEW_CHARS = 140;

/** An error sentence, as drawn. */
const ERROR_CHARS = 200;

// ── the switch ───────────────────────────────────────────────────────────────

/** A `/features` body whose envelope holds a row list, or null: an answer that is not one keeps the last. */
function features_body(body: unknown): { features: unknown[] } | null {
    const rows = typeof body === 'object' && body !== null ? (body as { features?: unknown }).features : undefined;
    return Array.isArray(rows) ? { features: rows } : null;
}

/** Is shared memory on? Only a row that says so: off, absent (a bridge that does not know the key) or no list is no. */
export function memory_switch_on(body: unknown): boolean {
    const row = features_body(body)?.features.find(
        (candidate) => typeof candidate === 'object' && candidate !== null && (candidate as { key?: unknown }).key === SHARED_MEMORY_FEATURE,
    );
    return (row as { on?: unknown } | undefined)?.on === true;
}

export interface MemorySwitchDeps extends PollerIoDeps {
    base_url: BaseUrl;
    on_change: () => void;
    /** The page is on screen; read every tick. */
    wanted: () => boolean;
    poll_interval_ms?: number;
}

export type MemorySwitch = PluginPoller<boolean>;

/** `GET /features`, read down to the one answer the rack needs. A failed read keeps the last answer (file header). */
export function create_memory_switch(deps: MemorySwitchDeps): MemorySwitch {
    const poller: MemorySwitch = create_plugin_poller<boolean>({
        ...deps,
        fetch: async (do_fetch) => {
            const view = await fetch_plugin_state(deps.base_url, '/features', features_body, do_fetch);
            return view === null ? poller.state() : memory_switch_on(view);
        },
        signature: (on) => (on === true ? 'on' : 'off'),
        poll_interval_ms: deps.poll_interval_ms ?? MEMORY_SWITCH_POLL_MS,
    });
    return poller;
}

// ── one page ─────────────────────────────────────────────────────────────────

export type MemoryFetchResult =
    | { kind: 'ok'; reply: MemoryListReply }
    /** 404: a bridge from before the route. */
    | { kind: 'missing' }
    | { kind: 'failed'; error: string };

export interface MemoryPageRequest {
    prefix: string;
    before?: number;
}

/** One page of the rack scope, newest first. Never throws. */
export async function fetch_memory_page(
    base_url: BaseUrl,
    request: MemoryPageRequest,
    fetch_impl: FetchImpl,
): Promise<MemoryFetchResult> {
    const query = memory_query({ scope: 'rack', prefix: request.prefix, limit: MEMORY_PAGE_SIZE, before: request.before });
    let response: Response;
    try {
        response = await fetch_impl(base_url(`${MEMORY_ROUTE}?${query}`), { signal: AbortSignal.timeout(MEMORY_TIMEOUT_MS) });
    } catch {
        return { kind: 'failed', error: 'the bridge did not answer' };
    }
    if (response.status === 404) return { kind: 'missing' };
    let body: unknown = null;
    try {
        body = await response.json();
    } catch {
        body = null;
    }
    if (!response.ok) {
        const refusal = memory_error_reply_schema.safeParse(body);
        const said = refusal.success ? refusal.data.error.trim() : '';
        return { kind: 'failed', error: (said || `the bridge answered ${response.status}`).slice(0, ERROR_CHARS) };
    }
    const parsed = memory_list_reply_schema.safeParse(body);
    return parsed.success ? { kind: 'ok', reply: parsed.data } : { kind: 'failed', error: 'the bridge sent a list this page cannot read' };
}

// ── what the section draws ───────────────────────────────────────────────────

export type MemoryListing = 'observations' | 'all';

/**
 *   idle     collapsed: nothing held, nothing asked.
 *   loading  open, the first page not back yet.
 *   ready    open, `rows` is the answer (empty is an answer: nothing recorded).
 *   missing  this bridge has no `/memory` route.
 *   failed   the last read failed; `error` says why, and `rows` keeps what was read before it.
 */
export type MemoryStatus = 'idle' | 'loading' | 'ready' | 'missing' | 'failed';

export interface MemoryRow {
    key: string;
    /** The key as listed: under OBSERVATIONS, without the prefix every key there shares. */
    label: string;
    rev: number;
    /** The writing session's name when it wrote: a label, since names change. */
    author: string;
    /** Epoch seconds of the write. */
    updated_at: number;
    /** One line: whitespace folded, cut at MEMORY_PREVIEW_CHARS. */
    preview: string;
    /** The whole value: a string as written, anything else as indented JSON. Drawn as text. */
    text: string;
}

/** The payload's `memory` key. Present only while the switch is on (`RackPayload.memory`). */
export interface MemoryView {
    open: boolean;
    listing: MemoryListing;
    status: MemoryStatus;
    rows: MemoryRow[];
    /** MORE may fetch an older page (`memory_can_page_more`). */
    more: boolean;
    /** A MORE is out. */
    more_loading: boolean;
    error?: string;
}

/** A value as a reader sees it whole. */
export function memory_text(value: MemoryValue): string {
    return typeof value === 'string' ? value : JSON.stringify(value, null, 2);
}

/** A value on one line. */
export function memory_preview(value: MemoryValue): string {
    const line = (typeof value === 'string' ? value : JSON.stringify(value)).replace(/\s+/g, ' ').trim();
    return line.length > MEMORY_PREVIEW_CHARS ? `${line.slice(0, MEMORY_PREVIEW_CHARS - 1)}…` : line;
}

export function memory_row(record: MemoryRecord, listing: MemoryListing): MemoryRow {
    return {
        key: record.key,
        label: memory_key_label(record.key, listing),
        rev: record.rev,
        author: record.author.name,
        updated_at: record.updated_at,
        preview: memory_preview(record.value),
        text: memory_text(record.value),
    };
}

/** The key without the listing's prefix: under OBSERVATIONS every key starts with it. */
export function memory_key_label(key: string, listing: MemoryListing): string {
    return listing === 'observations' && key.startsWith(OBSERVATIONS_PREFIX) ? key.slice(OBSERVATIONS_PREFIX.length) : key;
}

// ── the section's owner ──────────────────────────────────────────────────────

/** What the rack sends as the `'memory'` action's value. Explicit, never a toggle: a relayed press lands once. */
export const MEMORY_ACTIONS = ['open', 'close', 'observations', 'all', 'more'] as const;
export type MemoryAction = (typeof MEMORY_ACTIONS)[number];

export function parse_memory_action(value: unknown): MemoryAction | null {
    return MEMORY_ACTIONS.find((action) => action === value) ?? null;
}

export interface MemoryBrowserDeps extends PollerIoDeps {
    base_url: BaseUrl;
    on_change: () => void;
    /** The switch is on. Read before every request. */
    enabled: () => boolean;
    /** The page is on screen. Read before every request. */
    visible: () => boolean;
    /** Something worth rereading the switch for: a memory read failed. */
    on_failure?: () => void;
    poll_interval_ms?: number;
}

export interface MemoryBrowser {
    /** The section as drawn. */
    view: () => MemoryView;
    act: (action: MemoryAction) => void;
    /** Reread the first page now, if the section is open and may ask. The timer and a page return call it. */
    tick: () => Promise<void>;
    /** Fold the section and forget what it held: the switch went off. */
    reset: () => void;
    dispose: () => void;
}

export function create_memory_browser(deps: MemoryBrowserDeps): MemoryBrowser {
    const { do_fetch, start_timer, stop_timer } = poller_io(deps);
    const interval_ms = deps.poll_interval_ms ?? MEMORY_BROWSER_POLL_MS;

    let open = false;
    let listing: MemoryListing = 'observations';
    let status: MemoryStatus = 'idle';
    let pages: MemoryPageState = MEMORY_EMPTY_PAGES;
    let error: string | undefined;
    /** Owned by the file header's A LATE ANSWER IS DROPPED. */
    let generation = 0;
    /** The generation whose head read is out, so a tick does not stack a second one; a new generation asks anew. */
    let head_out: number | null = null;
    let tail_out: number | null = null;
    let timer: ReturnType<typeof setInterval> | null = null;
    let disposed = false;
    /** The rows of the last `pages` drawn: the payload is rebuilt on every snapshot, the rows only when a read moved them. */
    let drawn: { pages: MemoryPageState; rows: MemoryRow[] } = { pages, rows: [] };

    /** What a poll could change on screen. A reread that matches it does not repaint the rack (`plugin-poller.ts` owns why). */
    function signature(): string {
        return JSON.stringify([status, error ?? '', pages.next_before, pages.records.map((record) => [record.key, record.rev])]);
    }

    function rows(): MemoryRow[] {
        if (drawn.pages !== pages) drawn = { pages, rows: pages.records.map((record) => memory_row(record, listing)) };
        return drawn.rows;
    }

    function prefix(): string {
        return listing === 'observations' ? OBSERVATIONS_PREFIX : '';
    }

    function may_ask(): boolean {
        return open && !disposed && status !== 'missing' && deps.enabled() && deps.visible();
    }

    function settle(mine: number, result: MemoryFetchResult, at: 'head' | 'tail'): boolean {
        if (mine !== generation || disposed) return false;
        if (result.kind === 'ok') {
            pages = memory_page_merge(pages, result.reply, at);
            if (at === 'head') {
                status = 'ready';
                error = undefined;
            }
        } else if (result.kind === 'missing') {
            status = 'missing';
            pages = MEMORY_EMPTY_PAGES;
            error = undefined;
            stop();
        } else {
            status = 'failed';
            error = result.error;
            deps.on_failure?.();
        }
        return true;
    }

    async function tick(): Promise<void> {
        if (!may_ask() || head_out === generation) return;
        const mine = generation;
        head_out = mine;
        const before = signature();
        const result = await fetch_memory_page(deps.base_url, { prefix: prefix() }, do_fetch);
        if (head_out === mine) head_out = null;
        if (settle(mine, result, 'head') && signature() !== before) deps.on_change();
    }

    async function more(): Promise<void> {
        if (!may_ask() || tail_out === generation || status !== 'ready' || !memory_can_page_more(pages)) return;
        const mine = generation;
        tail_out = mine;
        deps.on_change(); // MORE shows it is out
        const result = await fetch_memory_page(deps.base_url, { prefix: prefix(), before: pages.next_before ?? undefined }, do_fetch);
        if (tail_out === mine) tail_out = null;
        settle(mine, result, 'tail');
        if (!disposed) deps.on_change();
    }

    function stop(): void {
        if (timer !== null) stop_timer(timer);
        timer = null;
    }

    /** A new generation with nothing held: what open, close and a listing change all start from. */
    function restart(next_open: boolean): void {
        generation += 1;
        head_out = null;
        tail_out = null;
        open = next_open;
        pages = MEMORY_EMPTY_PAGES;
        error = undefined;
        status = next_open ? 'loading' : 'idle';
        stop();
        if (next_open) {
            timer = start_timer(() => void tick(), interval_ms);
            void tick();
        }
    }

    function act(action: MemoryAction): void {
        if (disposed) return;
        switch (action) {
            case 'open':
                if (open) return;
                restart(true);
                break;
            case 'close':
                if (!open) return;
                restart(false);
                break;
            case 'observations':
            case 'all':
                if (listing === action) return;
                listing = action;
                if (open) restart(true);
                break;
            case 'more':
                void more();
                return;
        }
        deps.on_change();
    }

    return {
        view: () => ({
            open,
            listing,
            status,
            rows: open ? rows() : [],
            more: open && status === 'ready' && memory_can_page_more(pages),
            more_loading: tail_out !== null && tail_out === generation,
            ...(error !== undefined ? { error } : {}),
        }),
        act,
        tick,
        reset: () => {
            if (open) restart(false);
        },
        dispose: () => {
            disposed = true;
            generation += 1;
            stop();
        },
    };
}

// ── the one thing the transport holds ────────────────────────────────────────

export interface MemoryOwnerDeps extends PollerIoDeps {
    base_url: BaseUrl;
    on_change: () => void;
    /** The page is on screen. Absent: the document says (`document.hidden`). */
    visible?: () => boolean;
}

export interface MemoryOwner {
    /** The payload's `memory`: undefined while the switch is not on (`RackPayload.memory`). */
    view: () => MemoryView | undefined;
    /** A `'memory'` press; a value that is not one of MEMORY_ACTIONS, or a press while off, does nothing. */
    act: (value: unknown) => void;
    dispose: () => void;
}

/** The switch and the section together, started: both gates in the file header. */
export function create_memory_owner(deps: MemoryOwnerDeps): MemoryOwner {
    const visible = deps.visible ?? (() => !document.hidden);
    const on = (): boolean => memory_switch.state() === true;
    const memory_switch = create_memory_switch({
        ...deps,
        on_change: () => {
            if (!on()) browser.reset();
            deps.on_change();
        },
        wanted: visible,
    });
    const browser = create_memory_browser({
        ...deps,
        visible,
        enabled: on,
        on_failure: () => void memory_switch.tick(),
    });
    // Coming back reads at once: the other half of resting while hidden (`page-return.ts` owns why).
    const stop_return = watch_page_return((how) => {
        if (how !== 'visible') return;
        void memory_switch.tick();
        void browser.tick();
    });
    memory_switch.start();
    return {
        view: () => (on() ? browser.view() : undefined),
        act: (value) => {
            const action = parse_memory_action(value);
            if (action !== null && on()) browser.act(action);
        },
        dispose: () => {
            stop_return();
            memory_switch.stop();
            browser.dispose();
        },
    };
}
