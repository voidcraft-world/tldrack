/**
 * One bridge port's ingestion loop: `GET /snapshot` (with the legacy `/status`
 * fallback), the SSE accelerator, the per-session tracker ladder, and the
 * activity ring buffer. Everything that TALKS to a tldrack and nothing
 * that talks to a browser.
 *
 * ITS ENVIRONMENT IS INJECTED: the base URL, the "is the operator looking"
 * test and the flags all arrive through `RackIngestorDeps`. That is what lets
 * one loop serve the HTTP transport (`agent-rack/rack-http-transport.ts`) and a
 * host's own payload owner alike, and what lets it run under `node --test`
 * against fakes.
 *
 * WHAT STAYS OUT, and why:
 *
 * - **Notifications.** Rendering one reaches `Notification`, `document.hidden`
 *   and `AudioContext`. The ingestor hands the caller the outstanding SET
 *   (`on_notice`) and lets a document decide whether it is the one that
 *   renders it.
 * - **Subscriber fan-out.** Who wants which session is the caller's business;
 *   this emits per-session state and lets the caller route it.
 *
 * ONE PORT PER INGESTOR, each with its own timer. One shared interval across
 * every port would make `tick_in_flight` global, and a slow bridge would stall
 * every other one. Ports are independent; so are these.
 */

import {
    advance_tracker,
    derive_effective_state,
    display_state,
    is_live,
    // Aliased: the ingestor exposes its own `mark_seen(session)`, and the pure
    // one takes a tracker. Same concept, different altitude.
    mark_seen as clear_done_pending,
    new_tracker,
    parse_launch_pick,
    parse_plugin_names,
    parse_profiles,
    parse_session_row,
    parse_session_rows,
    parse_transition_entry,
    parse_usage_limits,
    type BridgeIdentity,
    type LaunchPick,
    type ProfileInfo,
    type PortSnapshot,
    type PortSnapshotRow,
    type SessionStatus,
    type SessionTracker,
    type TerminalDisplayState,
    type TransitionEntry,
    type UsageLimits,
} from './terminal-status-logic.ts';
import { create_change_tracker, parse_change_counts } from './change-hints.ts';
import { local_event_source, local_fetch } from './local-network-gate.ts';
import { next_step_mode_schema, type NextStepMode } from '@tldrack/schemas/next-step.ts';
import type { ChangeCounts, ChangeDomain } from '@tldrack/schemas/rack-events.ts';
import { settings_open_requests_schema, type SettingsOpenRequest } from '@tldrack/schemas/settings.ts';

const FETCH_TIMEOUT_MS = 2500;

/** `/snapshot`'s envelope as it arrives — one shape for the poll and the SSE frame. */
interface SnapshotBody {
    sessions?: unknown;
    bridge?: unknown;
    usage_limits?: unknown;
    profiles?: unknown;
    launch_pick?: unknown;
    closed?: unknown;
    restorable?: unknown;
    next_step?: unknown;
    plugins?: unknown;
    for_you_rev?: unknown;
    session_inspector?: unknown;
    incident_capture?: unknown;
    changes?: unknown;
    settings_requests?: unknown;
}

/** Every top-level key beside `sessions`, parsed once. Null is "absent or malformed": each
 *  is additive on the bridge, and its absence is a capability signal, never a zero. */
interface SnapshotExtras {
    bridge: BridgeIdentity | null;
    usage: UsageLimits | null;
    profiles: ProfileInfo[] | null;
    launch_pick: LaunchPick | null;
    /** How many recent closes `POST /reopen` can bring back (`agent-rack/closed-client.ts`). */
    closed: number | null;
    /** How many sessions from before a reboot `POST /restore` can bring back (`agent-rack/closed-client.ts`). */
    restorable: number | null;
    /** The suggester's mode while it is on (`tldrack/next_step.py`). */
    next_step_mode: NextStepMode | null;
    /** The mounted plugins' names (`parse_plugin_names`). */
    plugins: string[] | null;
    for_you_rev: string | null;
    diagnostics: NonNullable<PortSnapshot['diagnostics']>['mode'] | null;
    /** The count of each domain's changes (`change-hints.ts`). */
    changes: ChangeCounts | null;
    /** The open requests of agents to change settings. */
    settings_requests: SettingsOpenRequest[];
}

const NO_EXTRAS: SnapshotExtras = {
    bridge: null,
    usage: null,
    profiles: null,
    launch_pick: null,
    closed: null,
    restorable: null,
    next_step_mode: null,
    plugins: null,
    for_you_rev: null,
    diagnostics: null,
    changes: null,
    settings_requests: [],
};

/** The open requests to change settings. Anything malformed reads as none: the rack then reads no list. */
function parse_settings_requests(value: unknown): SettingsOpenRequest[] {
    return settings_open_requests_schema.safeParse(value).data ?? [];
}

/** An additive count key: a positive integer, else null (absent at 0 on the bridge). */
function positive_count(value: unknown): number | null {
    return typeof value === 'number' && Number.isInteger(value) && value > 0 ? value : null;
}

function parse_snapshot_extras(body: SnapshotBody): SnapshotExtras {
    const next_step = next_step_mode_schema.safeParse(body.next_step);
    const live = body.session_inspector === true;
    const capture = body.incident_capture === true;
    return {
        bridge: parse_bridge(body.bridge),
        usage: parse_usage_limits(body.usage_limits),
        profiles: parse_profiles(body.profiles),
        launch_pick: parse_launch_pick(body.launch_pick),
        closed: positive_count(body.closed),
        restorable: positive_count(body.restorable),
        next_step_mode: next_step.success ? next_step.data.mode : null,
        plugins: parse_plugin_names(body.plugins),
        for_you_rev: typeof body.for_you_rev === 'string' && /^[0-9a-f]{16}\d{8}$/.test(body.for_you_rev) ? body.for_you_rev : null,
        diagnostics: live && capture ? 'both' : live ? 'live' : capture ? 'capture' : null,
        changes: parse_change_counts(body.changes),
        settings_requests: parse_settings_requests(body.settings_requests),
    };
}
/** Client-side ticker cache size — also the /activity fetch limit. */
const ACTIVITY_LOG_CAP = 50;
/**
 * Consecutive answers that must omit a session before its tracker is dropped.
 *
 * Not tuning — it is what stops a single flaky `tmux ls` on the bridge from
 * resetting the whole rack's state. See the long note in `process`.
 */
const TRACKER_ABSENCE_GRACE = 3;

/** The longest a resting poll goes without one pass. Why it is not "never": `should_poll`. */
export const HIDDEN_HEARTBEAT_MS = 30_000;

/**
 * How long after it first reads that a turn is over the page asks again, instead of waiting for its timer.
 *
 * A finish commits on its second observation (`advance_tracker`). The `Stop` hook's push is the first, 20 ms after the hook. The
 * second came with whatever was next: on a quiet rack the timer's poll, 1.2 s later in the middle and 3 s at the worst.
 *
 * THE SECOND OBSERVATION STAYS, AND STAYS A READ OF ITS OWN. A turn that ends may begin again at once: a prompt the operator
 * queued is submitted by itself. On a busy rack that is one finish in forty, most of them busy again within a third of a
 * second, and later restarts come at an even, low rate. So this waits out that burst and no longer: shorter would paint a
 * finish that was none, longer only delays the real ones. Only a turn's end is asked about. A session gone missing or a state
 * guessed from the pane's title flickers at the pace of tmux, and keeps the timer's.
 */
export const TURN_END_CONFIRM_MS = 500;

/** How long a stream the browser gave up on stays closed before the poll opens another (`reopen_stream`). */
export const STREAM_REOPEN_MS = 60_000;
/** `EventSource.CLOSED`, by its value: bare `node --test` has no `EventSource`. */
const STREAM_CLOSED = 2;

/** How one `/snapshot` came to be read. */
interface Observation {
    /** The stream brought it unasked. */
    pushed: boolean;
    /** `refresh` asked for it, so it may be only a moment after the last one: `repeats_observation`. */
    early: boolean;
}

/** What `should_poll` weighs. */
export interface PollRest {
    /** Nobody can see the page (`RackIngestorDeps.is_hidden`). */
    hidden: boolean;
    /** The SSE stream is connected, switched on, and the bridge is not a legacy one. */
    stream_open: boolean;
    /** The last pass reached the bridge, and no tracker is waiting on another observation. */
    settled: boolean;
    since_poll_ms: number;
}

/**
 * Should this TIMED tick poll `/snapshot`, or may it rest?
 *
 * THE COST. The stream delivers the same document the poll fetches (`ingest_sse_snapshot`), so
 * a page nobody is looking at was asking the bridge every 3 s, each answer a `tmux` subprocess
 * there, for state it had already been pushed.
 *
 * WHY IT CANNOT SIMPLY STOP. The bridge pushes when a HOOK changes something. Four things reach
 * a page only through the poll, and a hidden page still owes them: its tab title counts the
 * waiting agents, and a ✅ must be latched while the operator is away, not when they return.
 *
 *   1. The debounce's second observation. A downgrade commits, and an attention notice fires,
 *      after `debounce_polls` observations; a push is one. Resting through the next would hold
 *      a finished agent at `busy`, and then commit it on the return poll with the operator
 *      watching, which is exactly the ✅ that gets dropped. So nothing rests until every
 *      tracker is `settled`: the tick after a push that moved a state still polls.
 *   2. What no hook reports: a session killed from a terminal (`live` is `tmux ls` at answer
 *      time), a `busy` going stale by age, a hookless agent's pane-title state.
 *   3. Whether the stream is still alive. An `EventSource` whose connection died silently (a
 *      sleeping laptop, a dropped tailnet) still reads "open", and its keep-alive comments are
 *      invisible to script.
 *   4. A legacy bridge's `/snapshot` re-probe, which counts timed ticks.
 *
 * So a rest is a slower poll, never none: at most `HIDDEN_HEARTBEAT_MS` passes between two
 * passes, which bounds 2 and 3 (an unreachable pass un-settles the loop and the full cadence
 * returns), and 4 never rests at all. Measured against the CLOCK, not in ticks: a browser may
 * already run a hidden page's timers about once a minute, and "every tenth tick" would then mean
 * ten minutes. Coming back polls at once; the page's owner does that (`agent-rack/page-return.ts`).
 */
export function should_poll(rest: PollRest): boolean {
    if (!rest.hidden || !rest.stream_open || !rest.settled) return true;
    return rest.since_poll_ms >= HIDDEN_HEARTBEAT_MS;
}

/** Has this tracker seen its state as often as the debounce asks, with no downgrade pending? */
export function tracker_settled(tracker: SessionTracker, debounce_polls: number): boolean {
    return tracker.downgrade_candidate === null && tracker.committed_polls >= debounce_polls;
}

/** Did this observation say, for the first time, that a turn is over? Then one more is owed soon (`TURN_END_CONFIRM_MS`).
 *  `reported` is the bridge's own word: a state the page worked out from a title or an age is not one. */
export function turn_end_unconfirmed(tracker: SessionTracker, reported: SessionStatus['state'] | undefined): boolean {
    const candidate = tracker.downgrade_candidate;
    return candidate !== null && candidate === reported && (candidate === 'free' || candidate === 'background');
}

/**
 * Does `state` only say again what the last observation of `tracker` said?
 *
 * A debounce takes two observations for two moments. A pass that `RackIngestor.refresh` asked for can follow the one before
 * it by a few ms, so it brings news and is never the second word on anything: not on a turn's end, whose half second
 * (`TURN_END_CONFIRM_MS`) it would cut to nothing, nor on a notice or on a session gone missing.
 */
export function repeats_observation(tracker: SessionTracker, state: SessionTracker['committed']): boolean {
    return state === (tracker.downgrade_candidate ?? tracker.committed);
}

/** A command pushed FROM the bridge TO this app (bridge: POST /focus). */
export type BridgeCommandTarget = 'world' | 'rack';
export interface BridgeCommand {
    action: 'focus_session';
    session: string;
    /** `world` = a host's framed rack, `rack` = the rack page. The words are the bridge's. */
    target: BridgeCommandTarget;
}

/** The outstanding rack after one tick, in the shape a caller that renders
 *  banners needs, so this module never learns that notifications exist. Waits only: a finished
 *  turn is never a ping (`tldrack/notify.py` property 6 owns why). */
export interface RackNoticeSets {
    attention: { session: string; message: string | null }[];
}

/**
 * Only the flags this loop actually reads. A narrow structural type rather than
 * the whole `TERMINAL_STATUS_FLAGS` blob: `TERMINAL_STATUS_FLAGS` satisfies it,
 * and a caller pushing flags across a boundary has a short list to carry.
 */
export interface IngestorFlags {
    poll_interval_ms: number;
    debounce_polls: number;
    hide_dead_sessions: boolean;
    snapshot_reprobe_ticks: number;
    sse_enabled: boolean;
    busy_stale_after_s: number;
    title_hint_enabled: boolean;
    fake_cwds: Record<string, string>;
    fake_background: Record<string, number | null>;
}

export interface RackIngestorDeps {
    /** `path` → absolute URL. Loopback beside the bridge, the remote origin for a rack pointed at another machine. */
    base_url: (path: string) => string;
    /**
     * A GETTER, never a captured value. `TERMINAL_STATUS_FLAGS` is a live object:
     * a page, a host or a seeder changes it, and none of that would reach a
     * snapshot taken at construction.
     */
    flags: () => IngestorFlags;
    /**
     * Is the operator looking at this session right now? Decides done-vs-seen, so a
     * session that finishes under your eyes never latches a `done` highlight.
     * Per-DOCUMENT truth, which is exactly why it is injected.
     */
    is_watching: (session: string) => boolean;
    /**
     * Can nobody see this page right now? Per-document truth, injected like `is_watching`.
     * Omit it and the timed poll never rests, which is every owner that has not asked for the
     * rest (`should_poll` owns what it is).
     */
    is_hidden?: () => boolean;
    /**
     * Does this owner show `display`, so that a finish should reach it soon (`TURN_END_CONFIRM_MS`)? Omit it and a finish waits
     * for the timer's poll. An owner that shows only the bridge's own `state` has the finish from the first push, and
     * one more read would bring it nothing.
     */
    confirm_turn_ends?: boolean;
    /**
     * Sessions to keep advancing even when the snapshot omits them: the
     * caller's per-session subscribers. They advance toward `unknown` and do
     * not freeze at their last state. Also the probe list for the legacy
     * ladder. Return nothing when there are none.
     */
    tracked_sessions: () => Iterable<string>;
    /**
     * May we fall back to the pre-snapshot `GET /status` route?
     *
     * A POLICY, not a shape difference. The remote path answers **false** on
     * purpose: a bridge old enough to lack `/snapshot` also predates the Origin
     * guard that makes remote access safe at all, so talking to one over a
     * network is the thing to refuse, not the thing to support. Do not
     * "simplify" this to a constant.
     */
    allow_legacy_fallback: boolean;
    /**
     * Last chance to add rows the bridge has not caught up with yet — i.e. the
     * `+ NEW` optimistic row.
     *
     * `?arg=<name>` under ttyd's `-a` creates the tmux session, but only once the
     * iframe has loaded and its socket has connected, so for at least one poll
     * the snapshot has no such row. Without this the focus re-adopt would yank
     * the pane back to some other session and the new one would never be created
     * at all. Applied BEFORE filtering and tracking, so the pending name also
     * reaches `known_sessions()` and cannot be handed out twice.
     */
    augment_sessions?: (sessions: SessionStatus[]) => SessionStatus[];
    /** `pushed`: the stream brought it unasked. False for each poll. */
    on_snapshot: (snapshot: PortSnapshot, pushed: boolean) => void;
    /** Per-session state, for surfaces that subscribe to one terminal. */
    on_session?: (session: string, display: TerminalDisplayState, status: SessionStatus | null) => void;
    on_activity?: (entries: TransitionEntry[]) => void;
    on_command?: (command: BridgeCommand) => void;
    /** What this domain answers may have changed: read it again (`change-hints.ts`). A hint, so it carries no content, and
     *  the caller's own poll of that domain stays. How slow it may be: `vouches`. */
    on_changed?: (domain: ChangeDomain) => void;
    /** The whole outstanding set, once per tick. Omit to raise nothing — which
     *  is what every surface that is not the elected notifier should do. */
    on_notice?: (sets: RackNoticeSets) => void;
    fetch_impl?: typeof fetch;
    event_source?: (url: string) => EventSource | null;
    set_interval?: (fn: () => void, ms: number) => ReturnType<typeof setInterval>;
    clear_interval?: (handle: ReturnType<typeof setInterval>) => void;
    set_timeout?: (fn: () => void, ms: number) => ReturnType<typeof setTimeout>;
    clear_timeout?: (handle: ReturnType<typeof setTimeout>) => void;
    /** The clock `should_poll` measures a rest against. */
    now?: () => number;
}

export interface RackIngestor {
    /**
     * Open the SSE stream WITHOUT starting the poll.
     *
     * These are two lifecycles on purpose. A bridge `command` (`POST /focus`)
     * needs only the stream. It is push-only by design, because replaying a
     * missed command later would move the operator long after they asked, and
     * a host may hold that subscription for its whole lifetime. Fused with the
     * poll, one visit to a rack would leave a 3 s `/snapshot` poll running for
     * as long as the host lives.
     */
    start_stream: () => void;
    /** Begin polling (and ensure the stream). Safe to call repeatedly. */
    start_polling: () => void;
    /** Stop polling but KEEP the stream — the state a port is in when only a
     *  command subscriber is left. */
    stop_polling: () => void;
    /** Tear down both. */
    stop: () => void;
    is_polling: () => boolean;
    /** One pass, out of band. `start()` calls it so the first data is immediate. */
    tick: () => Promise<void>;
    /** Something the bridge knows of changed: a pass that begins from here on. One already on its way may have left the
     *  bridge before the change, so one more follows it, however many asked. It confirms nothing: `repeats_observation`. */
    refresh: () => void;
    /**
     * Put `augment_sessions`' rows as they are NOW into the last answer, with no request: the `+ NEW` row at the press, and
     * its removal when the launch failed. No tracker takes a step and `on_snapshot` is not called, because the bridge said
     * nothing new. Does nothing before the first answer, or while the bridge does not answer.
     */
    reaugment: () => void;
    /** Null until this port's first poll lands. Synchronous by design — two
     *  callers pull it rather than subscribe. */
    last_snapshot: () => PortSnapshot | null;
    /**
     * Every session name the bridge reported, **dead rows included and
     * unfiltered** — the `+ NEW` collision set.
     *
     * Deliberately NOT `last_snapshot().sessions`: `hide_dead_sessions` (on by
     * default) drops `live: false` rows at ingestion, so the snapshot is
     * live-only. A collision set taken from there can hand `+ NEW` a name the
     * bridge still has a store row for. Harmless today, because `tmux new -A`
     * attaches only to a session that is alive, but the margin is free and the
     * failure it guards (silently landing inside a running agent) is the worst
     * one this surface has.
     */
    known_sessions: () => string[];
    /** Clear a session's done highlight: the operator demonstrably looked at it. */
    mark_seen: (session: string) => void;
    /** Live tracker view, for a caller deriving its own rollups. */
    trackers: () => ReadonlyMap<string, SessionTracker>;
    is_sse_connected: () => boolean;
    /**
     * Will `on_changed` name every change of this domain, one whose hint was lost included? Then the caller's own poll of it may
     * rest (`agent-rack/plugin-poller.ts` § A TIMER THAT RESTS). True while the bridge counts the domain and this loop reads the
     * counts: a lost hint is found by the next `/snapshot`, a poll interval later, with the stream up or down. So it is false
     * from the first poll that failed.
     */
    vouches: (domain: ChangeDomain) => boolean;
}

/** Additive `bridge` key of /snapshot — older bridges don't send it, and a
 *  malformed object is treated as absent rather than trusted. */
function parse_bridge(value: unknown): BridgeIdentity | null {
    if (typeof value !== 'object' || value === null) return null;
    const bridge = value as BridgeIdentity;
    if (typeof bridge.pid !== 'number') return null;
    if (typeof bridge.launched_by !== 'object' || bridge.launched_by === null) return null;
    if (typeof bridge.launched_by.kind !== 'string') return null;
    return bridge;
}

/** `fake_background` is empty unless a seeder set it; see the flag. An
 *  own-key check, for the reason `fake_cwds` is typeof-guarded below — a
 *  session named `constructor` must not read Object.prototype as a seed. */
function seeded_background(status: SessionStatus | null, fakes: Record<string, number | null>): SessionStatus | null {
    if (!status || !Object.hasOwn(fakes, status.session)) return status;
    return { ...status, state: 'background', background_jobs: fakes[status.session] };
}

export function create_rack_ingestor(deps: RackIngestorDeps): RackIngestor {
    // The DEFAULTS carry the local-network gate; the injected forms do not, so
    // a test's fake fetch stays a fake fetch. Every real caller builds a
    // loopback URL from `deps.base_url`, and `local_fetch` passes a
    // non-loopback one straight through, so a remote origin is unaffected.
    // See `local-network-gate.ts`.
    const do_fetch = deps.fetch_impl ?? ((...args: Parameters<typeof fetch>) => local_fetch(args[0] as string, args[1]));
    const start_timer = deps.set_interval ?? ((fn, ms) => setInterval(fn, ms));
    const stop_timer = deps.clear_interval ?? ((handle) => clearInterval(handle));
    const open_event_source = deps.event_source ?? ((url: string) => local_event_source(url));
    const start_timeout = deps.set_timeout ?? ((fn: () => void, ms: number) => setTimeout(fn, ms));
    const stop_timeout = deps.clear_timeout ?? ((handle: ReturnType<typeof setTimeout>) => clearTimeout(handle));
    const now = deps.now ?? (() => Date.now());

    const trackers = new Map<string, SessionTracker>();
    /** Consecutive answers that did not mention a tracked session — see the
     *  grace in `process`. Cleared the moment it shows up again. */
    const absences = new Map<string, number>();
    /** The last answer's rows as the bridge gave them, and those with the owner's own rows added (`augment_sessions`). */
    let bridge_sessions: SessionStatus[] = [];
    let raw_sessions: SessionStatus[] = [];
    let last_snapshot: PortSnapshot | null = null;
    /** /snapshot 404'd (older bridge) — use per-session /status until a re-probe succeeds. */
    let legacy = false;
    let ticks_since_probe = 0;
    /** Suppress notifications on the very first processed tick: entry must not
     *  replay the current rack state as a burst of alerts. */
    let first_tick_done = false;
    let activity_log: TransitionEntry[] = [];
    let sse: EventSource | null = null;
    let sse_connected = false;
    let timer: ReturnType<typeof setInterval> | null = null;
    /** The read that a turn's end is owed, while one is (`TURN_END_CONFIRM_MS`). */
    let confirm_timer: ReturnType<typeof setTimeout> | null = null;
    let tick_in_flight = false;
    /** `refresh` was called since the pass on its way began. */
    let tick_owed = false;
    let stopped = false;
    /** When the last pass began, by `now`. */
    let last_poll_ms = -Infinity;
    /** When the stream last broke, by `now`. */
    let stream_lost_ms = -Infinity;
    const changes = create_change_tracker((domain) => deps.on_changed?.(domain));
    /** Snapshots the stream has delivered. Why a poll counts them: `poll`. */
    let pushes = 0;

    // ── SSE push (GET /events): an ACCELERATOR, never a replacement ─────────
    //
    // Snapshot frames are ingested the instant a hook fires instead of on the
    // next poll, but the poll keeps its full cadence regardless: the tracker's
    // downgrade debounce counts OBSERVATIONS, and older bridges have no
    // /events at all. The one exception, a hidden page's rest: `should_poll`. A turn's
    // end asks for its second observation early: `TURN_END_CONFIRM_MS`.

    function open_sse(): void {
        if (sse || !deps.flags().sse_enabled) return;
        const stream = open_event_source(deps.base_url('/events'));
        if (!stream) return;
        sse = stream;
        stream.onopen = () => {
            sse_connected = true;
        };
        // EventSource reconnects on its own; while it's down (or the bridge
        // predates /events and keeps 404ing) the poll carries everything.
        // Deliberately NOT marked unreachable here: the poll is the authority on
        // that, and a single reconnect blip must not flash the rack to STALE.
        stream.onerror = () => {
            sse_connected = false;
            stream_lost_ms = now();
            changes.stream_lost();
        };
        stream.addEventListener('snapshot', (event) => {
            ingest_sse_snapshot((event as MessageEvent).data as string);
        });
        stream.addEventListener('activity', (event) => {
            ingest_sse_activity((event as MessageEvent).data as string);
        });
        stream.addEventListener('command', (event) => {
            ingest_sse_command((event as MessageEvent).data as string);
        });
        stream.addEventListener('changed', (event) => {
            ingest_sse_changed((event as MessageEvent).data as string);
        });
    }

    /**
     * An `EventSource` comes back by itself from a broken connection, and never from an answer that is not a stream:
     * the 503 of a bridge whose stream slots are all taken closes it for good. The poll carries such a page, and
     * this gives it another chance at a slot, so a rack with one tab too many is not without hints until a reload.
     */
    function reopen_stream(): void {
        if (sse?.readyState !== STREAM_CLOSED || now() - stream_lost_ms < STREAM_REOPEN_MS) return;
        sse.close();
        sse = null;
        open_sse();
    }

    function ingest_sse_snapshot(data: string): void {
        if (!deps.flags().sse_enabled) return; // live-tunable kill switch
        try {
            const body = JSON.parse(data) as SnapshotBody;
            const sessions = parse_session_rows(body.sessions);
            legacy = false;
            const extras = parse_snapshot_extras(body);
            pushes += 1;
            process(sessions, true, extras, { pushed: true, early: false });
            changes.counts(extras.changes, true);
        } catch {
            // malformed frame — the next poll corrects
        }
    }

    function ingest_sse_activity(data: string): void {
        if (!deps.flags().sse_enabled) return;
        try {
            const entry = parse_transition_entry(JSON.parse(data));
            if (!entry) return;
            activity_log = [entry, ...activity_log].slice(0, ACTIVITY_LOG_CAP);
            deps.on_activity?.(activity_log);
        } catch {
            // malformed frame — ignore
        }
    }

    function ingest_sse_changed(data: string): void {
        if (!deps.flags().sse_enabled) return;
        try {
            changes.hint(JSON.parse(data));
        } catch {
            // malformed frame — the counts of the next snapshot find what it was about
        }
    }

    /** The one SSE frame that makes the app ACT rather than repaint, so an
     *  unknown action or a malformed session name is dropped, never guessed at. */
    function ingest_sse_command(data: string): void {
        if (!deps.flags().sse_enabled) return;
        try {
            const body = JSON.parse(data) as { action?: unknown; session?: unknown; target?: unknown };
            if (body.action !== 'focus_session') return;
            if (typeof body.session !== 'string' || !/^[A-Za-z0-9_-]+$/.test(body.session)) return;
            // ABSENT means `world` — that is every frame an older bridge sends.
            // An unknown value is dropped rather than guessed at.
            if (body.target !== undefined && body.target !== 'world' && body.target !== 'rack') return;
            deps.on_command?.({
                action: 'focus_session',
                session: body.session,
                target: body.target === 'rack' ? 'rack' : 'world',
            });
        } catch {
            // malformed frame — commands are fire-and-forget, nothing to correct
        }
    }

    /** Replace the ticker cache from GET /activity (the bridge's ring buffer is
     *  the source of truth). Seeds on subscribe, and is the poll-time refresh
     *  while the SSE stream is down. Older bridges 404 → ticker stays empty. */
    async function refresh_activity(): Promise<void> {
        try {
            const res = await do_fetch(deps.base_url(`/activity?limit=${ACTIVITY_LOG_CAP}`), {
                signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
            });
            if (!res.ok) return;
            const body = (await res.json()) as { entries?: unknown[] };
            const entries = (Array.isArray(body.entries) ? body.entries : [])
                .map(parse_transition_entry)
                .filter((entry): entry is TransitionEntry => entry !== null);
            const signature = `${entries.length}:${entries[0]?.ts ?? 0}`;
            const current = `${activity_log.length}:${activity_log[0]?.ts ?? 0}`;
            if (signature === current) return;
            activity_log = entries;
            deps.on_activity?.(activity_log);
        } catch {
            // unreachable — the ticker keeps its last entries
        }
    }

    // ── the poll ladder ────────────────────────────────────────────────────

    /**
     * One answer of the bridge, unless the stream overtook it.
     *
     * A push that lands while a poll is on its way is as a rule the newer of the two, and applying the poll last takes
     * the rack back in time: a session that just started reads as dead, so the pane goes to another one and what the
     * operator types with it, and a finished row works again. Such an answer is dropped whole. The push already said that
     * the bridge is there. It may still have been the older one, so the next timed tick asks again and never rests.
     */
    async function poll(early: boolean): Promise<void> {
        const pushes_when_asked = pushes;
        let overtaken = false;
        const flags = deps.flags();
        let sessions: SessionStatus[] | null = null;
        let reachable = false;
        let extras: SnapshotExtras = NO_EXTRAS;

        const want_snapshot = !legacy || ticks_since_probe >= flags.snapshot_reprobe_ticks;
        if (want_snapshot) {
            ticks_since_probe = 0;
            try {
                const res = await do_fetch(deps.base_url('/snapshot'), {
                    signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
                });
                if (res.ok) {
                    const body = (await res.json()) as SnapshotBody;
                    sessions = parse_session_rows(body.sessions);
                    extras = parse_snapshot_extras(body);
                    reachable = true;
                    legacy = false;
                    overtaken = pushes !== pushes_when_asked;
                } else if (res.status === 404 && deps.allow_legacy_fallback) {
                    legacy = true; // pre-snapshot bridge — fall through to /status
                }
            } catch {
                // unreachable — handled below
            }
        } else {
            ticks_since_probe += 1;
        }

        if (sessions === null && legacy && deps.allow_legacy_fallback) {
            const named = [...deps.tracked_sessions()];
            // With no session subscribers a legacy bridge would look permanently
            // unreachable — probe the default-session endpoint just for liveness.
            const probes: (string | null)[] = named.length > 0 ? named : [null];
            const rows = await Promise.all(
                probes.map(async (session): Promise<SessionStatus | null> => {
                    try {
                        const query = session === null ? '' : `?session=${encodeURIComponent(session)}`;
                        const res = await do_fetch(deps.base_url(`/status${query}`), {
                            signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
                        });
                        if (!res.ok) return null;
                        // Seeded with the name asked for; the body's own `session` wins.
                        const body = (await res.json()) as Record<string, unknown>;
                        const row = parse_session_row({ session: session ?? '', ...body });
                        return row ? { ...row, title: null, attached: false } : null;
                    } catch {
                        return null;
                    }
                })
            );
            const hits = rows.filter((r): r is SessionStatus => r !== null);
            reachable = hits.length > 0;
            sessions = named.length > 0 ? hits : hits.filter((r) => r.state !== 'unknown');
        }

        if (overtaken) {
            // Its `changes` go with it: asked before a restart, they would name the bridge's last life as a new one.
            last_poll_ms = -Infinity;
        } else {
            process(sessions ?? [], reachable, extras, { pushed: false, early });
            // Only what `/snapshot` itself answered counts: a poll that failed says nothing about changes.
            if (reachable && !legacy) changes.counts(extras.changes, false);
        }
        // Ticker fallback while the SSE stream is down — otherwise entries only
        // ever arrive by push.
        if (!sse_connected && deps.on_activity) await refresh_activity();
    }

    /**
     * Advance every tracker one observation and publish the result.
     *
     * `hide_dead_sessions` is applied HERE rather than at the fetch, so
     * `raw_sessions` keeps the unfiltered list that `known_sessions()` needs.
     */
    function process(incoming: SessionStatus[], reachable: boolean, extras: SnapshotExtras, { pushed, early }: Observation): void {
        const { bridge, usage, profiles, launch_pick, closed, restorable, next_step_mode, plugins } = extras;
        const flags = deps.flags();
        bridge_sessions = incoming;
        raw_sessions = deps.augment_sessions ? deps.augment_sessions(incoming) : incoming;
        const visible = flags.hide_dead_sessions ? raw_sessions.filter(is_live) : raw_sessions;

        const by_name = new Map<string, SessionStatus | null>(visible.map((s) => [s.session, s]));
        // Tracked sessions missing from the snapshot (or an unreachable bridge)
        // still advance their trackers — toward 'unknown'.
        for (const session of deps.tracked_sessions()) {
            if (!by_name.has(session)) by_name.set(session, null);
        }

        const suppress = !first_tick_done;
        const rows: PortSnapshotRow[] = [];
        // Collected across the loop and delivered ONCE below: N agents blocking
        // together must produce one summary, not N racing banners.
        const wants_you: { session: string; message: string | null }[] = [];
        let turn_end_seen = false;
        let turn_end_open = false;

        for (const [session, listed] of by_name) {
            const status = seeded_background(listed, flags.fake_background);
            const effective =
                status && reachable
                    ? derive_effective_state(status, {
                          busy_stale_after_s: flags.busy_stale_after_s,
                          title_hint_enabled: flags.title_hint_enabled,
                      })
                    : 'unknown';
            const previous = trackers.get(session) ?? new_tracker();
            const repeats = early && repeats_observation(previous, effective);
            const tracker = repeats
                ? previous
                : advance_tracker(previous, effective, {
                      debounce_polls: flags.debounce_polls,
                      watching: deps.is_watching(session),
                      quiet: status?.quiet === true,
                  }).tracker;
            trackers.set(session, tracker);
            if (turn_end_unconfirmed(tracker, status?.state)) {
                if (repeats) turn_end_open = true;
                else turn_end_seen = true;
            }

            // The notifier wants the CURRENT outstanding set (so it can retract
            // once everything resolves), but membership must still respect the
            // debounce — `attention` commits INSTANTLY on the upgrade branch, so
            // testing `display === 'attention'` alone would alert on the very
            // first poll and reintroduce exactly the flicker `debounce_polls`
            // exists to absorb.
            if (!suppress) {
                const display = display_state(tracker);
                if (display === 'attention' && tracker.committed_polls >= flags.debounce_polls) {
                    wants_you.push({ session, message: status?.message ?? null });
                }
            }

            deps.on_session?.(session, display_state(tracker), status ?? null);
            if (status) {
                // fake_cwds is empty unless a seeder set it; see the flag.
                // typeof-guarded rather than `?? status.cwd`, because a session
                // legitimately named `constructor` (or `toString`) would otherwise
                // pull a FUNCTION off Object.prototype and blow up path splitting.
                const override = flags.fake_cwds[session];
                const cwd = typeof override === 'string' ? override : status.cwd;
                rows.push({ ...status, cwd, display: display_state(tracker) });
            }
        }

        // ── dropping trackers for sessions that vanished ────────────────────
        //
        // A tracker holds state that exists NOWHERE else — `done_pending` above
        // all, which is the only record that an agent finished while you were
        // away. Dropping one and rebuilding it from `new_tracker()` therefore
        // loses information rather than merely resetting a cache:
        //
        //   • `done_pending` is lost, so a `done` row silently reverts to `free`
        //     and the operator never learns that session finished.
        //   • `committed_polls` restarts, re-arming the attention notification's
        //     debounce so a blocked agent can re-alert.
        //   • the downgrade debounce restarts mid-transition.
        //
        // Two guards, because a session can appear to vanish two different ways:
        //
        // 1. **The bridge did not answer at all.** An unreachable tick calls
        //    `process([], false, …)`, and with `tracked_sessions()` empty that
        //    would wipe EVERY tracker on a single dropped poll. Silence is not
        //    evidence of absence: the same rule the satellite watchdog keeps in
        //    `companion/lifecycle-logic.ts`.
        //
        // 2. **The bridge answered, but the answer flickered.** `live` is
        //    computed as "this session is in `list_tmux_sessions()` right now"
        //    (`snapshot.py::merge_snapshot`), so one `tmux ls` that times out or
        //    loses a race reports the whole rack dead for one tick — and with
        //    `hide_dead_sessions` on by default those rows are filtered out
        //    upstream of here, so they simply are not in `by_name`. One flaky
        //    subprocess would reset every session's state. Hence the grace: an
        //    absence has to persist before it is believed.
        //
        // A tracker that outlives its session by a few ticks costs one map entry
        // and nothing else — `rows` is built from `by_name`, never from here.
        if (reachable) {
            for (const session of trackers.keys()) {
                if (by_name.has(session)) {
                    absences.delete(session);
                    continue;
                }
                const before = absences.get(session) ?? 0;
                const missed = early && before > 0 ? before : before + 1;
                if (missed < TRACKER_ABSENCE_GRACE) {
                    absences.set(session, missed);
                    continue;
                }
                absences.delete(session);
                trackers.delete(session);
            }
        }

        // ONE delivery per tick, after every session has been advanced.
        if (!suppress) deps.on_notice?.({ attention: wants_you });

        first_tick_done = true;
        // Every observation settles what the last one left open, so what is open now was first seen just now. Only an early
        // one can leave it open, and then the read that is planned for it stands.
        if (turn_end_seen || !turn_end_open) cancel_confirm();
        if ((turn_end_seen || turn_end_open) && confirm_timer === null) confirm_soon();
        rows.sort((a, b) => a.session.localeCompare(b.session));
        last_snapshot = { reachable, sessions: rows, bridge, usage_limits: usage };
        // Absent, never `[]`, on a bridge without `/spawn` — see PortSnapshot.
        if (profiles !== null) last_snapshot.profiles = profiles;
        if (launch_pick !== null) last_snapshot.launch_pick = launch_pick;
        if (closed !== null) last_snapshot.closed = closed;
        if (restorable !== null) last_snapshot.restorable = restorable;
        if (next_step_mode !== null) last_snapshot.next_step_mode = next_step_mode;
        if (plugins !== null) last_snapshot.plugins = plugins;
        if (extras.settings_requests.length) last_snapshot.settings_requests = extras.settings_requests;
        if (extras.for_you_rev) last_snapshot.for_you_rev = extras.for_you_rev;
        if (extras.diagnostics) {
            const ended = extras.diagnostics === 'live' ? [] : raw_sessions.filter((row) => row.live === false).map((row) => row.session);
            last_snapshot.diagnostics = { mode: extras.diagnostics, ended };
        }
        deps.on_snapshot(last_snapshot, pushed);
    }

    function reaugment(): void {
        if (!last_snapshot?.reachable || !deps.augment_sessions) return;
        raw_sessions = deps.augment_sessions(bridge_sessions);
        const reported = new Set(bridge_sessions.map((row) => row.session));
        const added = raw_sessions.filter((row) => !reported.has(row.session));
        const sessions = last_snapshot.sessions.filter((row) => reported.has(row.session));
        // A row nobody reported has no history: it reads as a new tracker does until the bridge lists it.
        sessions.push(...added.map((row) => ({ ...row, display: display_state(trackers.get(row.session) ?? new_tracker()) })));
        sessions.sort((a, b) => a.session.localeCompare(b.session));
        last_snapshot = { ...last_snapshot, sessions };
    }

    async function tick(): Promise<void> {
        if (stopped || tick_in_flight) return; // slow bridge — skip, don't stack
        tick_in_flight = true;
        try {
            do {
                const early = tick_owed;
                tick_owed = false;
                last_poll_ms = now();
                await poll(early);
            } while (tick_owed && !stopped);
        } finally {
            tick_in_flight = false;
        }
    }

    function refresh(): void {
        tick_owed = true;
        void tick();
    }

    function cancel_confirm(): void {
        if (confirm_timer !== null) stop_timeout(confirm_timer);
        confirm_timer = null;
    }

    /**
     * Read once more, `TURN_END_CONFIRM_MS` from now. At most one such read is planned, and any observation before it takes
     * its place, but for one that `refresh` asked for (`repeats_observation`). A read that is on its way when the time comes may have been asked before the turn ended, and is dropped
     * then (`poll`), so this waits again rather than count on it. Nobody waits for a paint of a hidden page: its timer's
     * tick does this, as it always did.
     */
    function confirm_soon(): void {
        if (!deps.confirm_turn_ends || timer === null || legacy || deps.is_hidden?.()) return;
        confirm_timer = start_timeout(() => {
            confirm_timer = null;
            if (tick_in_flight) confirm_soon();
            else void tick();
        }, TURN_END_CONFIRM_MS);
    }

    /** `PollRest.settled`. A session in its absence grace is waiting on an observation too. */
    function settled(): boolean {
        if (!last_snapshot?.reachable || absences.size > 0) return false;
        const { debounce_polls } = deps.flags();
        for (const tracker of trackers.values()) {
            if (!tracker_settled(tracker, debounce_polls)) return false;
        }
        return true;
    }

    /** The timer's tick. `tick()` itself never rests: a caller that asks for a pass gets one. */
    function timed_tick(): void {
        reopen_stream();
        const rest: PollRest = {
            hidden: deps.is_hidden?.() ?? false,
            stream_open: sse_connected && deps.flags().sse_enabled && !legacy,
            settled: settled(),
            since_poll_ms: now() - last_poll_ms,
        };
        if (should_poll(rest)) void tick();
    }

    return {
        start_stream: () => {
            stopped = false;
            open_sse();
        },
        start_polling: () => {
            stopped = false;
            open_sse();
            if (timer !== null) return;
            // setInterval, NOT the render loop: browsers throttle a hidden tab's
            // intervals to ~1/min, which only DELAYS alerts. A rAF-driven poll
            // would stop entirely.
            timer = start_timer(timed_tick, deps.flags().poll_interval_ms);
            void tick(); // don't make the first subscriber wait a full interval
        },
        stop_polling: () => {
            if (timer === null) return;
            stop_timer(timer);
            timer = null;
            cancel_confirm();
        },
        stop: () => {
            stopped = true;
            cancel_confirm();
            if (timer !== null) {
                stop_timer(timer);
                timer = null;
            }
            sse?.close();
            sse = null;
            sse_connected = false;
        },
        is_polling: () => timer !== null,
        tick,
        refresh,
        reaugment,
        last_snapshot: () => last_snapshot,
        known_sessions: () => raw_sessions.map((s) => s.session),
        mark_seen: (session) => {
            const tracker = trackers.get(session);
            if (!tracker?.done_pending) return;
            const cleared = clear_done_pending(tracker);
            trackers.set(session, cleared);
            deps.on_session?.(session, display_state(cleared), find_row(session));
        },
        trackers: () => trackers,
        is_sse_connected: () => sse_connected,
        vouches: (domain) => timer !== null && !legacy && last_snapshot?.reachable === true && changes.vouches(domain),
    };

    function find_row(session: string): SessionStatus | null {
        return last_snapshot?.sessions.find((s) => s.session === session) ?? null;
    }
}
