/**
 * The SCRIPT RUNS view's pure half: one run's calls laid out as a timeline, and every word, mark and figure the
 * section draws, worked out from the trace's wire (`schemas/src/script-runs.ts`) with no DOM and no clock of its own.
 * `ScriptRunsBar.vue` and `ScriptRunTimeline.vue` only place what this file returns, so what a row SAYS is tested
 * here, under bare `node --test`.
 *
 * DISPLAY GROUPS. The wire groups calls by API (`session`, `memory`, `plan`, `lead`, `mission`, `plugin`). The view
 * splits `session.wait` and `session.wait_any` out as `wait`, because a wait is what a running script spends its time
 * in, and the whole point of the timeline is to show that: a wait gets its own hue, so a long violet bar reads as
 * "waiting" before any label is read. `plan` is the API over the session checklists (`rack.plan.step`).
 *
 * ONE LANE, STACKED. Time runs left to right from the run's start to its end (or now). Calls a script made at once
 * (`Promise.all`) overlap in time, so the lane is cut into tracks: a call takes the first track free at its start
 * (`lane_tracks`), and the lane is as tall as the most calls that were ever in flight together, up to
 * `TIMELINE_TRACKS_MAX`; past that the last track takes the rest and bars may overlap. A call too short to see keeps
 * `TIMELINE_MIN_WIDTH_PCT`, so a 2 ms status read is still a mark you can hover.
 *
 * TIMES ARE THE BRIDGE'S. A run's `started_at`, `deadline_at` and a call's `since_at` are the bridge's clock; the page
 * is drawn on the browser's. `clock_offset_s` (bridge minus page, measured at a ring read by the client) is added to
 * the page's `now` before any age is worked out, so a phone whose clock is a minute off still shows `41 s` in a wait.
 */
import type { ScriptRun, ScriptRunCall, ScriptRunEvent, ScriptRunGroup, ScriptRunTarget } from '@tldrack/schemas/script-runs.ts';

import { format_bytes } from '../utils/format-bytes.ts';

/** The list and its open timeline use the same rack context and send the same actions. */
export interface ScriptRunContext {
    /** Every live rack row: its tmux name → the name its row wears. */
    labels: Readonly<Record<string, string>>;
    /** The MEMORY section is drawn, so a rack-scope key can open in it. */
    memory_drawn: boolean;
    disabled?: boolean;
}

export interface ScriptRunEvents {
    act: [value: string];
    select: [session: string];
    open_key: [key: string];
}

// ── groups: glyph, word, hue ─────────────────────────────────────────────────

export const DISPLAY_GROUPS = ['session', 'wait', 'memory', 'plan', 'lead', 'mission', 'plugin'] as const;
export type DisplayGroup = (typeof DISPLAY_GROUPS)[number];

export interface GroupLook {
    glyph: string;
    /** The tooltip's word. */
    word: string;
    /** One hue per group, none of them a state hue (running, failed, timed out): a failure is marked on the bar. */
    hue: string;
}

export const GROUP_LOOK: Readonly<Record<DisplayGroup, GroupLook>> = {
    session: { glyph: '◉', word: 'session: status, list, capture', hue: '#9ddaff' },
    wait: { glyph: '⧖', word: 'wait: blocked until a session changes state', hue: '#baa4f2' },
    memory: { glyph: '▤', word: 'memory: shared-memory keys', hue: '#93ffd4' },
    plan: { glyph: '☑', word: 'plan: session checklists', hue: '#f0abfc' },
    lead: { glyph: '♛', word: 'lead: the LEAD run (reads and tells)', hue: '#fdba74' },
    mission: { glyph: '⚑', word: 'mission: mission status and notes', hue: '#a5b4fc' },
    plugin: { glyph: '⬡', word: 'plugin: a plugin route', hue: '#d6d3d1' },
};

const WAIT_VERBS: readonly string[] = ['wait', 'wait_any'];

export function display_group(call: { group: ScriptRunGroup; verb: string }): DisplayGroup {
    return call.group === 'session' && WAIT_VERBS.includes(call.verb) ? 'wait' : call.group;
}

// ── run states: mark, word, hue ──────────────────────────────────────────────

/** A run's state as drawn: the bridge's outcome, or `running` while it has none. */
export type RunState = 'running' | 'ok' | 'error' | 'timeout' | 'killed' | 'lost';

export interface StateLook {
    mark: string;
    word: string;
    /** A CSS colour. The rack's own hue for each meaning: busy for running, done for ok, warn for a deadline hit,
     *  bad for every failure. */
    hue: string;
}

/** `busy` and `done` are the rack rows' own colours (`config/terminal-status-flags.ts` defaults), passed in so this
 *  file stays free of the flags module and its storage reads. */
export function state_look(state: RunState, rack: { busy: string; done: string }): StateLook {
    switch (state) {
        case 'running':
            return { mark: '▶', word: 'running', hue: rack.busy };
        case 'ok':
            return { mark: '✓', word: 'ok', hue: rack.done };
        case 'error':
            return { mark: '✕', word: 'error: the script threw', hue: 'var(--fui-bad, #ff7b72)' };
        case 'timeout':
            return { mark: '⧗', word: 'timed out: killed at its deadline', hue: 'var(--fui-warn, #f8c146)' };
        case 'killed':
            return { mark: '■', word: 'killed: the CLI was interrupted', hue: 'var(--fui-bad, #ff7b72)' };
        case 'lost':
            return { mark: '?', word: 'lost: nobody reported how it ended', hue: 'var(--fui-bad, #ff7b72)' };
    }
}

export function run_state(run: Pick<ScriptRun, 'outcome'>): RunState {
    return run.outcome ?? 'running';
}

// ── words ────────────────────────────────────────────────────────────────────

/** `4 ms`, `1.2 s`, `41 s`, `3m 05s`. */
export function format_ms(ms: number): string {
    const safe = Math.max(0, Math.round(ms));
    if (safe < 1000) return `${safe} ms`;
    const seconds = safe / 1000;
    if (seconds < 10) return `${seconds.toFixed(1)} s`;
    if (seconds < 60) return `${Math.floor(seconds)} s`;
    const whole = Math.floor(seconds);
    return `${Math.floor(whole / 60)}m ${String(whole % 60).padStart(2, '0')}s`;
}

/** A byte figure as drawn: `0 B` for a real zero, `—` for none (`format_bytes` says nothing for a missing size). */
export function bytes_text(bytes: number | null | undefined): string {
    if (bytes === null || bytes === undefined) return '—';
    return bytes === 0 ? '0 B' : format_bytes(bytes);
}

/** The script's name as a row shows it: the file's last segment, or `stdin`. */
export function script_name(run: Pick<ScriptRun, 'source' | 'script_path'>): string {
    if (run.source === 'stdin' || !run.script_path) return 'stdin';
    const parts = run.script_path.split('/').filter(Boolean);
    return parts[parts.length - 1] ?? run.script_path;
}

/** A call's target in one short line: names only, which is all the wire holds. */
export function target_text(target: ScriptRunTarget | null): string {
    if (!target) return '';
    const parts: string[] = [];
    if (target.sessions) parts.push(target.sessions.join(', ') + (target.more ? ` +${target.more}` : ''));
    if (target.session) parts.push(target.session);
    if (target.key) parts.push(target.scope && target.scope !== 'rack' ? `${target.scope}:${target.key}` : target.key);
    else if (target.prefix !== undefined)
        parts.push(`${target.scope && target.scope !== 'rack' ? `${target.scope}:` : ''}${target.prefix}*`);
    else if (target.scope && !target.key) parts.push(`${target.scope}:*`);
    if (target.mission) parts.push(target.mission);
    if (target.plugin) parts.push(target.path ? `${target.plugin}/${target.path}` : target.plugin);
    if (target.step) parts.push(target.step);
    if (target.tell) parts.push(target.tell);
    if (target.question) parts.push(target.question);
    if (target.item) parts.push(target.item);
    if (target.of) parts.push(`of ${target.of}`);
    return parts.join(' · ');
}

/** `wait_any · rs-dev-a, rs-dev-b`: the verb and its target. */
export function call_text(call: { verb: string; target: ScriptRunTarget | null }): string {
    const target = target_text(call.target);
    return target ? `${call.verb} · ${target}` : call.verb;
}

/** How a call ended, as words: `ok`, `refused (not_lead)`, `timeout`, `cut at the run's end`. */
export function outcome_text(event: Pick<ScriptRunEvent, 'outcome' | 'code' | 'status'>): string {
    if (event.outcome === 'cut') return 'cut: still running when the run ended';
    const why = [event.code, event.status !== undefined ? `HTTP ${event.status}` : undefined].filter(Boolean).join(', ');
    return why && event.outcome !== 'ok' ? `${event.outcome} (${why})` : event.outcome;
}

/** The hover text of one call: verb, target, duration, bytes returned, outcome, the revision it wrote. */
export function event_title(event: ScriptRunEvent): string {
    const look = GROUP_LOOK[display_group(event)];
    return [
        `#${event.seq} ${event.group}.${event.verb}`,
        target_text(event.target),
        `at ${format_ms(event.start_ms)} for ${format_ms(event.ms)}`,
        `${bytes_text(event.bytes)} returned`,
        outcome_text(event),
        event.rev !== undefined ? `wrote rev ${event.rev}` : '',
        look.word,
    ]
        .filter(Boolean)
        .join(' · ');
}

export function failed(event: Pick<ScriptRunEvent, 'outcome'>): boolean {
    return event.outcome !== 'ok';
}

// ── time ─────────────────────────────────────────────────────────────────────

/** The bridge's clock now, from the page's: owned by the file header's TIMES ARE THE BRIDGE'S. */
export function bridge_now_s(page_now_ms: number, clock_offset_s: number): number {
    return page_now_ms / 1000 + clock_offset_s;
}

/** How long the run has gone (or went), in seconds: its reported length once ended, else now less its start, held
 *  at its deadline (the bridge's `elapsed_s` rule). */
export function run_elapsed_s(run: Pick<ScriptRun, 'seconds' | 'started_at' | 'timeout_s'>, now_s: number): number {
    if (run.seconds !== null) return run.seconds;
    return Math.max(0, Math.min(now_s, run.started_at + run.timeout_s) - run.started_at);
}

/** Elapsed against the deadline, 0 to 1. */
export function deadline_fraction(run: Pick<ScriptRun, 'seconds' | 'started_at' | 'timeout_s'>, now_s: number): number {
    return Math.min(1, run_elapsed_s(run, now_s) / Math.max(1, run.timeout_s));
}

/** How long the call it is inside has gone, in ms: from `since_at` on the bridge's clock; null without one. */
export function call_age_ms(call: Pick<ScriptRunCall, 'since_at'>, now_s: number): number | null {
    return call.since_at === null ? null : Math.max(0, (now_s - call.since_at) * 1000);
}

/** `wait_any · rs-dev-a, rs-dev-b · 41 s`: the line a running row shows under itself. */
export function current_call_text(call: ScriptRunCall, now_s: number): string {
    const age = call_age_ms(call, now_s);
    return age === null ? call_text(call) : `${call_text(call)} · ${format_ms(age)}`;
}

// ── the lane ─────────────────────────────────────────────────────────────────

/** Most tracks a lane is cut into (file header § ONE LANE, STACKED). */
export const TIMELINE_TRACKS_MAX = 6;
/** The narrowest bar, in percent of the lane: a call shorter than this is still a mark to hover or tap. */
export const TIMELINE_MIN_WIDTH_PCT = 0.8;

export interface LaneBar {
    /** The event's `seq`, or the in-flight call's. */
    seq: number;
    group: DisplayGroup;
    left_pct: number;
    width_pct: number;
    track: number;
    /** Did not end ok: refused, error, timeout, or cut at the run's end. */
    failed: boolean;
    /** The call the run is inside now: its bar runs to the lane's right edge and grows. */
    live: boolean;
    /** The call the run died inside. */
    died: boolean;
    title: string;
}

export interface LaneTick {
    left_pct: number;
    label: string;
}

export interface Lane {
    /** The lane's length, ms: the run's length, or now. */
    span_ms: number;
    tracks: number;
    bars: LaneBar[];
    ticks: LaneTick[];
}

/**
 * A track for each interval, in start order: the first whose last call ended at or before this one's start, else a
 * new one, up to `max`; past it, the last track. Inputs are `[start, end]` in ms, already in start order.
 */
export function lane_tracks(intervals: ReadonlyArray<readonly [number, number]>, max = TIMELINE_TRACKS_MAX): number[] {
    const ends: number[] = [];
    return intervals.map(([start, end]) => {
        const free = ends.findIndex((last) => last <= start);
        if (free >= 0) {
            ends[free] = end;
            return free;
        }
        if (ends.length < max) {
            ends.push(end);
            return ends.length - 1;
        }
        const last = ends.length - 1;
        ends[last] = Math.max(ends[last], end);
        return last;
    });
}

/** The share of the lane at its right end kept free of ticks, for the end label. */
export const TICK_END_CLEAR = 0.15;

/** Ticks at a round step (1, 2 or 5 times a power of ten, in ms) that puts about four on the lane. */
export function lane_ticks(span_ms: number): LaneTick[] {
    if (!(span_ms > 0)) return [];
    const rough = span_ms / 4;
    const power = 10 ** Math.floor(Math.log10(rough));
    const step = [1, 2, 5, 10].map((m) => m * power).find((candidate) => candidate >= rough) ?? 10 * power;
    const ticks: LaneTick[] = [];
    // The lane's end is labelled on its own (its length), so a tick too near it would print over that label.
    for (let at = step; at < span_ms * (1 - TICK_END_CLEAR); at += step)
        ticks.push({ left_pct: (at / span_ms) * 100, label: format_ms(at) });
    return ticks;
}

export interface LaneInput {
    run: Pick<ScriptRun, 'seconds' | 'started_at' | 'timeout_s' | 'trace'>;
    events: readonly ScriptRunEvent[];
    /** The bridge's clock now, epoch seconds. */
    now_s: number;
}

/** The run as one lane of bars: owned by the file header § ONE LANE, STACKED. */
export function lane_layout({ run, events, now_s }: LaneInput): Lane {
    const current = run.trace?.current ?? null;
    const died_seq = run.trace?.died_in?.seq ?? null;
    const run_ms = run_elapsed_s(run, now_s) * 1000;
    // A call may be stamped a hair past the run's own reported length: the lane holds every bar whole.
    const last_end = events.reduce((most, event) => Math.max(most, event.start_ms + event.ms), 0);
    const span_ms = Math.max(1, run_ms, last_end, current ? current.start_ms : 0);

    const calls: Array<{ seq: number; start: number; end: number; build: (track: number) => LaneBar }> = events.map((event) => ({
        seq: event.seq,
        start: event.start_ms,
        end: event.start_ms + event.ms,
        build: (track) => ({
            ...bar_box(event.start_ms, event.ms, span_ms),
            seq: event.seq,
            group: display_group(event),
            track,
            failed: failed(event),
            live: false,
            died: event.seq === died_seq,
            title: event_title(event),
        }),
    }));
    // The call it is inside now, unless the events already hold it (a report can race the list read).
    if (current && !events.some((event) => event.seq === current.seq)) {
        const ms = Math.max(0, span_ms - current.start_ms);
        calls.push({
            seq: current.seq,
            start: current.start_ms,
            end: span_ms,
            build: (track) => ({
                ...bar_box(current.start_ms, ms, span_ms),
                seq: current.seq,
                group: display_group(current),
                track,
                failed: false,
                live: true,
                died: false,
                title: `#${current.seq} ${current.group}.${current.verb} · ${target_text(current.target)} · in flight for ${format_ms(ms)}`,
            }),
        });
    }
    // The call it died inside, when the kept events do not hold it (it came after the first
    // SCRIPT_RUN_TRACE_EVENTS_MAX): drawn from its start to the run's end, marked, so a failure is never unmarked.
    const died_in = run.trace?.died_in ?? null;
    if (died_in && !calls.some((call) => call.seq === died_in.seq)) {
        const ms = Math.max(0, span_ms - died_in.start_ms);
        calls.push({
            seq: died_in.seq,
            start: died_in.start_ms,
            end: span_ms,
            build: (track) => ({
                ...bar_box(died_in.start_ms, ms, span_ms),
                seq: died_in.seq,
                group: display_group(died_in),
                track,
                failed: true,
                live: false,
                died: true,
                title: `#${died_in.seq} ${died_in.group}.${died_in.verb} · ${target_text(died_in.target)} · the run died inside it, ${format_ms(ms)} in`,
            }),
        });
    }
    calls.sort((a, b) => a.start - b.start || a.seq - b.seq);
    // Tracks by what is DRAWN: a 2 ms call is drawn TIMELINE_MIN_WIDTH_PCT wide, and a call that starts under that
    // mark takes the next track rather than hiding beneath it (a burst of fast reads before a long wait).
    const min_ms = (span_ms * TIMELINE_MIN_WIDTH_PCT) / 100;
    const tracks = lane_tracks(calls.map((call) => [call.start, Math.max(call.end, call.start + min_ms)] as const));
    const bars = calls.map((call, i) => call.build(tracks[i]));
    return { span_ms, tracks: Math.max(1, ...tracks.map((track) => track + 1)), bars, ticks: lane_ticks(span_ms) };
}

function bar_box(start_ms: number, ms: number, span_ms: number): { left_pct: number; width_pct: number } {
    const left = Math.min(100, (start_ms / span_ms) * 100);
    const width = Math.max(TIMELINE_MIN_WIDTH_PCT, (ms / span_ms) * 100);
    // A bar at the right edge stays inside the lane.
    return {
        left_pct: Math.min(left, 100 - TIMELINE_MIN_WIDTH_PCT),
        width_pct: Math.min(width, 100 - Math.min(left, 100 - TIMELINE_MIN_WIDTH_PCT)),
    };
}

// ── what it touched ──────────────────────────────────────────────────────────

export interface TouchedKey {
    scope: 'rack' | 'run' | 'session';
    /** The key, or a prefix ending `*` for a list. */
    key: string;
    read: boolean;
    written: boolean;
    deleted: boolean;
    /** The revision the last write made. */
    rev: number | null;
    /** A whole key in the rack scope: the one kind the MEMORY section can open. */
    openable: boolean;
}

export interface Touched {
    /** Session names, in first-touch order. */
    sessions: string[];
    keys: TouchedKey[];
}

/** Every session and memory key the kept events name. Dropped events are not here: the view says `+N more calls`. */
export function touched(events: readonly ScriptRunEvent[]): Touched {
    const sessions: string[] = [];
    const keys = new Map<string, TouchedKey>();
    const add_session = (name: string | undefined): void => {
        if (name && !sessions.includes(name)) sessions.push(name);
    };
    for (const event of events) {
        const target = event.target;
        if (!target) continue;
        add_session(target.session);
        for (const name of target.sessions ?? []) add_session(name);
        if (event.group === 'plan' || event.group === 'lead') add_session(target.of);
        if (event.group !== 'memory' || event.outcome !== 'ok') continue;
        const scope = target.scope ?? 'rack';
        const key = target.key ?? (target.prefix !== undefined ? `${target.prefix}*` : '*');
        const id = `${scope}\u0000${key}`;
        const entry = keys.get(id) ?? {
            scope,
            key,
            read: false,
            written: false,
            deleted: false,
            rev: null,
            openable: scope === 'rack' && target.key !== undefined,
        };
        if (event.verb === 'get' || event.verb === 'list') entry.read = true;
        if (event.verb === 'set') {
            entry.written = true;
            entry.deleted = false;
            entry.rev = event.rev ?? entry.rev;
        }
        if (event.verb === 'delete') entry.deleted = true;
        keys.set(id, entry);
    }
    return { sessions, keys: [...keys.values()] };
}

// ── the head ─────────────────────────────────────────────────────────────────

export interface RingHead {
    running: number;
    /** Runs started in the last hour, running ones included. */
    last_hour: number;
    /** Bytes the ring's ended runs kept in the script, and put in the agent's context. */
    kept_bytes: number;
    context_bytes: number;
    /** kept ÷ (kept + context), 0 to 1; null while no ended run reported both. */
    kept_share: number | null;
    total: number;
}

export const HOUR_S = 3600;

/** The collapsed head's readout over the whole ring. */
export function ring_head(runs: readonly ScriptRun[], now_s: number): RingHead {
    let kept = 0;
    let context = 0;
    let measured = 0;
    for (const run of runs) {
        if (run.outcome === null || run.context_bytes === null || run.trace === null) continue;
        kept += run.trace.totals.intermediate_bytes;
        context += run.context_bytes;
        measured += 1;
    }
    return {
        running: runs.filter((run) => run.outcome === null).length,
        last_hour: runs.filter((run) => run.started_at >= now_s - HOUR_S).length,
        kept_bytes: kept,
        context_bytes: context,
        kept_share: measured && kept + context > 0 ? kept / (kept + context) : null,
        total: runs.length,
    };
}

/** Running first, then newest first; stable for runs that started together. */
export function order_runs<T extends Pick<ScriptRun, 'outcome' | 'started_at'>>(runs: readonly T[]): T[] {
    return runs
        .map((run, i) => ({ run, i }))
        .sort((a, b) => Number(b.run.outcome === null) - Number(a.run.outcome === null) || b.run.started_at - a.run.started_at || a.i - b.i)
        .map(({ run }) => run);
}
