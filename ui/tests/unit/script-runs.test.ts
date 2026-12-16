/**
 * SCRIPT RUNS (`script-runs-client.ts`, `script-run-timeline.ts`): the timeline's maths and words, the reads the
 * section makes and the ones it must never make, and the answers it must drop. Wire shapes come from the schemas'
 * own fixture (`schemas/tests/fixtures/script-run-trace.json`), which the bridge's tests replay too.
 *
 * The browser runs against a scripted fetch whose answers a test releases one at a time, so an answer can land after
 * the row closed; the transport the page really runs is then driven on a fake clock against a fake bridge, to count
 * every script-run request it sends.
 */
import { describe, mock, test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import type { ScriptRun, ScriptRunEvent } from '@tldrack/schemas/script-runs.ts';

import {
    SCRIPT_RUNNER_FEATURE,
    SCRIPT_RUNS_RING_POLL_MS,
    SCRIPT_RUNS_ROWS_PAGE,
    clock_offset,
    create_script_runs_browser,
    create_script_runs_owner,
    fetch_ring,
    fetch_source,
    fetch_trace,
    parse_ring,
    parse_script_runs_action,
    row_action,
    type ScriptRunsView,
} from '../../src/agent-rack/script-runs-client.ts';
import {
    GROUP_LOOK,
    TIMELINE_MIN_WIDTH_PCT,
    TIMELINE_TRACKS_MAX,
    bridge_now_s,
    bytes_text,
    current_call_text,
    deadline_fraction,
    display_group,
    format_ms,
    lane_layout,
    lane_ticks,
    lane_tracks,
    order_runs,
    ring_head,
    run_elapsed_s,
    run_state,
    script_name,
    state_look,
    target_text,
    touched,
} from '../../src/agent-rack/script-run-timeline.ts';
import { create_http_transport } from '../../src/agent-rack/rack-http-transport.ts';
import type { RackPayload } from '../../src/agent-rack/rack-transport.ts';
import type { FetchImpl } from '../../src/agent-rack/worktree-client.ts';
import { build_rack_payload } from '../../src/engine/terminal/rack-view.ts';

const BRIDGE = 'http://rack.test:7682';
const base_url = (path: string): string => `${BRIDGE}${path}`;

// ── wire fixtures ───────────────────────────────────────────────────────────

interface TraceFixture {
    ok: true;
    run: ScriptRun;
    events: ScriptRunEvent[];
}
const fixture = JSON.parse(
    readFileSync(new URL('../../../schemas/tests/fixtures/script-run-trace.json', import.meta.url), 'utf8'),
) as { list: { ok: true; runs: ScriptRun[]; max: number }; trace: TraceFixture; trace_ended: TraceFixture; trace_refused: TraceFixture; source: unknown };

/** The fixture's running run, `sr-4c1e9a0b7d22`: inside `wait_any` on two sessions, 12.5 s in. */
const RUNNING = fixture.list.runs.find((run) => run.outcome === null)!;
/** Its timed-out one, `sr-0d9e8f7a6b5c`. */
const TIMED_OUT = fixture.list.runs.find((run) => run.outcome === 'timeout')!;
/** The bridge's clock at the fixture's ring read. */
const BRIDGE_NOW_S = RUNNING.started_at + RUNNING.elapsed_s;

function clone<T>(value: T): T {
    return JSON.parse(JSON.stringify(value)) as T;
}

function ended(run: ScriptRun, outcome: ScriptRun['outcome'] = 'ok', final = true): ScriptRun {
    const copy = clone(run);
    copy.outcome = outcome;
    copy.seconds = 20;
    copy.ended_at = copy.started_at + 20;
    copy.context_bytes = 400;
    if (copy.trace) {
        copy.trace.current = null;
        copy.trace.in_flight = 0;
        copy.trace.final = final;
    }
    return copy;
}

function json(status: number, body: unknown, headers: Record<string, string> = {}): Response {
    return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } });
}

async function settle(): Promise<void> {
    for (let i = 0; i < 8; i++) await new Promise((resolve) => setImmediate(resolve));
}

// ── the timeline's words ────────────────────────────────────────────────────

describe('what a row says', () => {
    test('a wait is its own group; every group has a glyph, a word and its own hue', () => {
        assert.equal(display_group({ group: 'session', verb: 'wait_any' }), 'wait');
        assert.equal(display_group({ group: 'session', verb: 'wait' }), 'wait');
        assert.equal(display_group({ group: 'session', verb: 'status' }), 'session');
        assert.equal(display_group({ group: 'plan', verb: 'step' }), 'plan');
        const hues = Object.values(GROUP_LOOK).map((look) => look.hue);
        assert.equal(new Set(hues).size, hues.length, 'one hue per group');
        for (const look of Object.values(GROUP_LOOK)) assert.ok(look.glyph && look.word);
    });

    test('each run state has its own mark; the rack hues are the ones passed in', () => {
        const rack = { busy: '#58a6ff', done: '#2dd4bf' };
        assert.equal(state_look('running', rack).hue, rack.busy);
        assert.equal(state_look('ok', rack).hue, rack.done);
        const marks = (['running', 'ok', 'error', 'timeout', 'killed', 'lost'] as const).map((state) => state_look(state, rack).mark);
        assert.equal(new Set(marks).size, marks.length);
        assert.match(state_look('timeout', rack).hue, /fui-warn/);
        assert.match(state_look('error', rack).hue, /fui-bad/);
    });

    test('a run with no outcome is running; the bridge clock is the page clock plus the offset', () => {
        assert.equal(run_state(RUNNING), 'running');
        assert.equal(run_state(TIMED_OUT), 'timeout');
        assert.equal(bridge_now_s(1_000_000, 2.5), 1002.5);
    });

    test('durations, bytes and names read short', () => {
        assert.equal(format_ms(4), '4 ms');
        assert.equal(format_ms(1234), '1.2 s');
        assert.equal(format_ms(41_400), '41 s');
        assert.equal(format_ms(185_000), '3m 05s');
        assert.equal(bytes_text(null), '—');
        assert.equal(bytes_text(0), '0 B');
        assert.equal(bytes_text(1229), '1.2 KB');
        assert.equal(script_name(RUNNING), 'poll.mjs');
        assert.equal(script_name(TIMED_OUT), 'stdin');
    });

    test('a target is names only, in one line', () => {
        assert.equal(target_text({ sessions: ['rs-dev-a', 'rs-dev-b'], more: 3 }), 'rs-dev-a, rs-dev-b +3');
        assert.equal(target_text({ scope: 'rack', key: 'claims/rs-dev-b' }), 'claims/rs-dev-b');
        assert.equal(target_text({ scope: 'run', key: 'k' }), 'run:k');
        assert.equal(target_text({ scope: 'rack', prefix: 'observations/' }), 'observations/*');
        assert.equal(target_text({ plugin: 'worktree', path: 'state' }), 'worktree/state');
        assert.equal(target_text({ item: '3', of: 'rs-dev-b' }), '3 · of rs-dev-b');
        assert.equal(target_text(null), '');
    });

    test('a running row says the call it is inside, aged on the BRIDGE clock', () => {
        const current = RUNNING.trace!.current!;
        // The call started at since_at; 41 s later on the bridge's clock, whatever the page's clock says.
        assert.equal(current_call_text(current, current.since_at! + 41.2), 'wait_any · rs-dev-a, rs-dev-b · 41 s');
        assert.equal(current_call_text({ ...current, since_at: null }, 0), 'wait_any · rs-dev-a, rs-dev-b');
        assert.equal(run_elapsed_s(RUNNING, BRIDGE_NOW_S), RUNNING.elapsed_s);
        assert.equal(deadline_fraction(RUNNING, BRIDGE_NOW_S), RUNNING.elapsed_s / RUNNING.timeout_s);
        assert.equal(deadline_fraction(RUNNING, RUNNING.deadline_at + 99), 1, 'held at the deadline');
        assert.equal(run_elapsed_s(TIMED_OUT, 0), 3, 'an ended run is its reported length');
    });

    test('the clock offset comes from a running run, else the Date header, else none', () => {
        const page_ms = 1_000_000;
        const live = clock_offset({ runs: [RUNNING], unreadable: 0, date_s: null }, page_ms);
        assert.ok(Math.abs(live! - (BRIDGE_NOW_S - page_ms / 1000)) < 1e-6);
        assert.equal(clock_offset({ runs: [TIMED_OUT], unreadable: 0, date_s: 2000 }, page_ms), 1000);
        assert.equal(clock_offset({ runs: [TIMED_OUT], unreadable: 0, date_s: null }, page_ms), null);
    });
});

// ── the lane ────────────────────────────────────────────────────────────────

describe('the timeline lane', () => {
    test('calls made at once take separate tracks; a free track is reused; the cap holds', () => {
        assert.deepEqual(lane_tracks([[0, 10], [2, 5], [6, 8], [11, 12]]), [0, 1, 1, 0]);
        const crowd = Array.from({ length: TIMELINE_TRACKS_MAX + 3 }, (_, i) => [i, 100] as const);
        const tracks = lane_tracks(crowd);
        assert.equal(Math.max(...tracks), TIMELINE_TRACKS_MAX - 1, 'past the cap, the last track takes the rest');
    });

    test('ticks fall on round steps inside the lane', () => {
        const ticks = lane_ticks(12_500);
        assert.deepEqual(ticks.map((tick) => tick.label), ['5.0 s', '10 s']);
        assert.ok(ticks.every((tick) => tick.left_pct > 0 && tick.left_pct < 100));
        assert.deepEqual(lane_ticks(0), []);
    });

    test('a running fan-out: every call in order, and the wait it is inside as the long live bar', () => {
        const lane = lane_layout({ run: fixture.trace.run, events: fixture.trace.events, now_s: BRIDGE_NOW_S });
        assert.equal(lane.span_ms, RUNNING.elapsed_s * 1000);
        assert.deepEqual(lane.bars.map((bar) => bar.seq), [1, 2, 3, 4], 'start order');
        const wait = lane.bars.at(-1)!;
        assert.equal(wait.group, 'wait');
        assert.equal(wait.live, true);
        const widest = Math.max(...lane.bars.map((bar) => bar.width_pct));
        assert.equal(wait.width_pct, widest, 'the wait is the long bar');
        assert.ok(wait.left_pct + wait.width_pct <= 100 + 1e-9);
        for (const bar of lane.bars.slice(0, 3)) assert.ok(bar.width_pct >= TIMELINE_MIN_WIDTH_PCT, 'a 3 ms call is still a mark');
        assert.equal(lane.bars.some((bar) => bar.failed), false);
        // A burst of fast calls before the wait: each drawn mark is visible, none hidden under the wait's start.
        assert.deepEqual(lane.bars.map((bar) => bar.track), [0, 1, 2, 3]);
        assert.ok(lane.ticks.every((tick) => tick.left_pct < 85), 'the end label has room');
        assert.match(lane.bars[2]!.title, /memory\.set · claims\/rs-dev-b .* wrote rev 7/);
    });

    test('a timed-out run marks the call it died inside, on the bar itself', () => {
        const lane = lane_layout({ run: fixture.trace_ended.run, events: fixture.trace_ended.events, now_s: 0 });
        const died = lane.bars.find((bar) => bar.died)!;
        assert.equal(died.seq, fixture.trace_ended.run.trace!.died_in!.seq);
        assert.equal(died.failed, true, 'cut at the run end');
        assert.match(died.title, /cut: still running when the run ended/);
        assert.equal(lane.bars.some((bar) => bar.live), false);
    });

    test('a run that died inside a call past the kept events still marks it, as its own bar to the end', () => {
        const run = clone(fixture.trace_ended.run);
        run.trace!.died_in = { seq: 280, group: 'session', verb: 'capture', target: { session: 'rs-dev-b' }, start_ms: 2900, since_at: null };
        run.trace!.dropped = 80;
        const lane = lane_layout({ run, events: fixture.trace_ended.events, now_s: 0 });
        const died = lane.bars.filter((bar) => bar.died);
        assert.equal(died.length, 1);
        assert.equal(died[0]!.seq, 280);
        assert.equal(died[0]!.failed, true);
        assert.ok(Math.abs(died[0]!.left_pct + died[0]!.width_pct - 100) < 1, 'it runs to the end of the lane');
    });

    test('refused, errored and timed-out calls are each marked failed, with their code', () => {
        const lane = lane_layout({ run: fixture.trace_refused.run, events: fixture.trace_refused.events, now_s: 0 });
        const by_seq = new Map(lane.bars.map((bar) => [bar.seq, bar]));
        assert.equal(by_seq.get(1)!.failed, false);
        assert.equal(by_seq.get(2)!.failed, true);
        assert.match(by_seq.get(2)!.title, /refused \(not_lead\)/);
        assert.match(by_seq.get(3)!.title, /timeout/);
        assert.match(by_seq.get(4)!.title, /refused \(refused, HTTP 404\)/);
        assert.equal(lane.span_ms, 8 + 15_001, 'the lane holds every bar whole');
        assert.ok(lane.tracks >= 2, 'overlapping calls stack');
    });

    test('what it touched: the sessions, and each key with the revision written', () => {
        const got = touched(fixture.trace.events);
        assert.deepEqual(got.sessions, ['rs-dev-a']);
        assert.deepEqual(got.keys, [
            { scope: 'rack', key: 'claims/rs-dev-b', read: true, written: true, deleted: false, rev: 7, openable: true },
        ]);
        const more = touched([
            ...fixture.trace.events,
            { seq: 9, group: 'session', verb: 'wait_any', target: { sessions: ['rs-dev-a', 'rs-dev-b'] }, start_ms: 50, ms: 9, bytes: 10, outcome: 'ok' },
            { seq: 10, group: 'memory', verb: 'list', target: { scope: 'run', prefix: 'notes/' }, start_ms: 60, ms: 1, bytes: 2, outcome: 'ok' },
            { seq: 11, group: 'memory', verb: 'set', target: { scope: 'rack', key: 'denied' }, start_ms: 61, ms: 1, bytes: 0, outcome: 'refused', code: 'stale_rev' },
        ]);
        assert.deepEqual(more.sessions, ['rs-dev-a', 'rs-dev-b']);
        assert.deepEqual(more.keys.map((key) => [key.scope, key.key, key.openable]), [
            ['rack', 'claims/rs-dev-b', true],
            ['run', 'notes/*', false],
        ], 'a refused write touched nothing; a list is a prefix, never openable');
    });

    test('the head: running, this hour, and the share of bytes kept out of context', () => {
        const runs = [RUNNING, TIMED_OUT, ended(RUNNING)];
        const head = ring_head(runs, BRIDGE_NOW_S);
        assert.equal(head.running, 1);
        assert.equal(head.last_hour, 3);
        assert.equal(head.kept_bytes, 77 + RUNNING.trace!.totals.intermediate_bytes);
        assert.equal(head.context_bytes, 331 + 400);
        assert.ok(Math.abs(head.kept_share! - head.kept_bytes / (head.kept_bytes + head.context_bytes)) < 1e-9);
        assert.equal(ring_head([RUNNING], BRIDGE_NOW_S).kept_share, null, 'nothing ended: no share');
        assert.equal(ring_head(runs, BRIDGE_NOW_S + 7200).last_hour, 0);
        const newest = { ...TIMED_OUT, id: 'sr-000000000099', started_at: RUNNING.started_at + 100 };
        assert.deepEqual(order_runs([TIMED_OUT, newest, RUNNING]).map((run) => run.id), [RUNNING.id, newest.id, TIMED_OUT.id]);
    });
});

// ── reads ───────────────────────────────────────────────────────────────────

describe('the reads', () => {
    test('a ring entry this page cannot read is left out and counted', () => {
        const ring = parse_ring({ ...fixture.list, runs: [...fixture.list.runs, { id: 'sr-bad', session: 7 }] });
        assert.equal(ring?.runs.length, fixture.list.runs.length);
        assert.equal(ring?.unreadable, 1);
        assert.equal(parse_ring({ ok: true }), null);
    });

    test('the ring: 403 is off, 404 a bridge without the route, 5xx and silence keep the last', async () => {
        const reply = (status: number, body: unknown, headers: Record<string, string> = {}): FetchImpl => async () => json(status, body, headers);
        assert.deepEqual(await fetch_ring(base_url, reply(403, { ok: false, code: 'runner_off', error: 'off' })), { kind: 'off' });
        assert.deepEqual(await fetch_ring(base_url, reply(404, { error: 'unknown path' })), { kind: 'missing' });
        assert.equal((await fetch_ring(base_url, reply(500, { error: 'boom' }))).kind, 'failed');
        const not_json: FetchImpl = async () => new Response('<html>proxy error</html>', { status: 502 });
        assert.deepEqual(await fetch_ring(base_url, not_json), { kind: 'failed', error: 'the bridge answered 502' });
        assert.equal((await fetch_ring(base_url, () => Promise.reject(new Error('down')))).kind, 'failed');
        const ok = await fetch_ring(base_url, reply(200, fixture.list, { Date: 'Thu, 11 Jun 2026 12:00:00 GMT' }));
        assert.equal(ok.kind, 'ok');
        assert.equal(ok.kind === 'ok' && ok.reply.date_s, Date.parse('Thu, 11 Jun 2026 12:00:00 GMT') / 1000);
    });

    test('a trace and a source: off, gone and read, each by the run id alone', async () => {
        const asked: string[] = [];
        const reply = (status: number, body: unknown): FetchImpl => async (input) => {
            asked.push(String(input));
            return json(status, body);
        };
        const trace = await fetch_trace(base_url, RUNNING.id, reply(200, fixture.trace));
        assert.equal(trace.kind, 'ok');
        assert.equal(trace.kind === 'ok' && trace.reply.events.length, 3);
        assert.deepEqual(await fetch_trace(base_url, RUNNING.id, reply(403, { ok: false, code: 'runner_off', error: 'off' })), { kind: 'off' });
        assert.equal((await fetch_trace(base_url, RUNNING.id, reply(404, { ok: false, error: 'no run' }))).kind, 'gone');
        assert.deepEqual(await fetch_trace(base_url, RUNNING.id, reply(500, { ok: false, error: 'boom' })), { kind: 'failed', error: 'boom' });
        assert.equal((await fetch_source(base_url, RUNNING.id, reply(409, { ok: false, code: 'source_changed', error: 'changed' }))).kind, 'gone');
        const source = await fetch_source(base_url, RUNNING.id, reply(200, fixture.source));
        assert.equal(source.kind === 'ok' && source.reply.text.includes('rack.status'), true);
        // A source answer for another run is not this run's source.
        assert.equal((await fetch_source(base_url, TIMED_OUT.id, reply(200, fixture.source))).kind, 'failed');
        assert.equal((await fetch_trace(base_url, '../etc', reply(200, fixture.trace))).kind, 'gone', 'never sent');
        assert.deepEqual(asked.map((url) => new URL(url).search.startsWith('?run=sr-')), asked.map(() => true));
    });

    test('a press is one explicit word, or a row by its id', () => {
        for (const word of ['open', 'close', 'more', 'row-close', 'source-open', 'source-close']) assert.equal(parse_script_runs_action(word), word);
        assert.deepEqual(parse_script_runs_action(row_action(RUNNING.id)), { row: RUNNING.id });
        for (const word of ['toggle', 'row:../x', 'row:', undefined, 7, 'OPEN']) assert.equal(parse_script_runs_action(word), null);
    });
});

// ── the browser on a scripted bridge ────────────────────────────────────────

/** A bridge whose every answer the test controls: `ring`, `trace` and `source` are read at answer time, and `hold`
 *  keeps an answer back until `release()`. Every request is logged by path. */
function scripted() {
    const state = {
        ring: { status: 200, body: clone(fixture.list) as unknown },
        trace: { status: 200, body: clone(fixture.trace) as unknown },
        source: { status: 200, body: clone(fixture.source) as unknown },
        hold: false,
        held: [] as Array<() => void>,
        log: [] as string[],
    };
    const fetch_impl: FetchImpl = async (input) => {
        const url = new URL(String(input));
        state.log.push(url.pathname);
        const answer = (): Response => {
            if (url.pathname === '/script-runs') return json(state.ring.status, state.ring.body);
            if (url.pathname === '/script-runs/trace') return json(state.trace.status, state.trace.body);
            if (url.pathname === '/script-runs/source') return json(state.source.status, state.source.body);
            return json(404, {});
        };
        if (!state.hold) return answer();
        return new Promise((resolve) => state.held.push(() => resolve(answer())));
    };
    const release = async (): Promise<void> => {
        const held = state.held.splice(0);
        for (const go of held) go();
        await settle();
    };
    return { state, fetch_impl, release };
}

function browser_rig() {
    const bridge = scripted();
    const io = { interval: null as (() => void) | null, changes: 0, enabled: true, visible: true, refused: 0 };
    const browser = create_script_runs_browser({
        base_url,
        fetch_impl: bridge.fetch_impl,
        enabled: () => io.enabled,
        visible: () => io.visible,
        on_change: () => void (io.changes += 1),
        on_refused: () => void (io.refused += 1),
        now_ms: () => BRIDGE_NOW_S * 1000,
        set_interval: (fn) => {
            io.interval = fn;
            return 1 as unknown as ReturnType<typeof setInterval>;
        },
        clear_interval: () => void (io.interval = null),
    });
    const beat = async (n = 1): Promise<void> => {
        for (let i = 0; i < n; i++) {
            io.interval?.();
            await settle();
        }
    };
    const count = (path: string): number => bridge.state.log.filter((logged) => logged === path).length;
    return { bridge, io, browser, beat, count };
}

describe('the section on a scripted bridge', () => {
    test('folded with nothing running: ZERO trace or source requests, and the ring at its slow pace', async () => {
        const { bridge, browser, beat, count } = browser_rig();
        bridge.state.ring.body = { ...fixture.list, runs: [TIMED_OUT] };
        browser.start();
        await settle();
        await beat(60);
        assert.equal(count('/script-runs/trace'), 0);
        assert.equal(count('/script-runs/source'), 0);
        const rings = count('/script-runs');
        assert.ok(rings >= 60 / (SCRIPT_RUNS_RING_POLL_MS / 1000) && rings <= 60 / (SCRIPT_RUNS_RING_POLL_MS / 1000) + 1, `${rings} ring reads in 60 beats`);
        assert.equal(browser.view().open, false);
        assert.deepEqual(browser.view().runs, [], 'folded: no rows');
        assert.equal(browser.view().head.total, 1, 'the head still reads the ring');
        browser.dispose();
    });

    test('folded with a run going: still no trace request; open, the ring every beat', async () => {
        const { browser, beat, count } = browser_rig();
        browser.start();
        await settle();
        await beat(20);
        assert.equal(count('/script-runs/trace'), 0);
        assert.equal(browser.view().head.running, 1);
        browser.act('open');
        await settle();
        const before = count('/script-runs');
        await beat(5);
        assert.equal(count('/script-runs'), before + 5, 'open with a run going: every beat');
        assert.equal(count('/script-runs/trace'), 0, 'no row open: no trace');
        browser.dispose();
    });

    test('an open running row reads its trace at once and each beat, and stops once the run ended with its last word', async () => {
        const { bridge, browser, beat, count } = browser_rig();
        browser.start();
        await settle();
        browser.act('open');
        browser.act({ row: RUNNING.id });
        await settle();
        assert.equal(count('/script-runs/trace'), 1, 'at once');
        const row = browser.view().row!;
        assert.equal(row.status, 'ready');
        assert.equal(row.events.length, 3);
        assert.equal(row.run?.trace?.current?.verb, 'wait_any');
        await beat(3);
        assert.equal(count('/script-runs/trace'), 4, 'every beat while it runs');

        // It ends; the runner's last word is in.
        bridge.state.trace.body = { ...clone(fixture.trace), run: ended(RUNNING) };
        await beat(1);
        const at_end = count('/script-runs/trace');
        await beat(10);
        assert.equal(count('/script-runs/trace'), at_end, 'ended and final: no more reads');
        assert.equal(browser.view().row?.run?.outcome, 'ok');
        browser.dispose();
    });

    test('an ended run whose runner never said its last word is read a few more times, then left', async () => {
        const { bridge, browser, beat, count } = browser_rig();
        bridge.state.trace.body = { ...clone(fixture.trace), run: ended(RUNNING, 'killed', false) };
        browser.start();
        await settle();
        browser.act('open');
        browser.act({ row: RUNNING.id });
        await settle();
        await beat(20);
        assert.ok(count('/script-runs/trace') <= 4, `${count('/script-runs/trace')} reads`);
        browser.dispose();
    });

    test('folding closes the row: no trace request after it, and an answer still out is dropped', async () => {
        const { bridge, browser, beat, count, io } = browser_rig();
        browser.start();
        await settle();
        browser.act('open');
        bridge.state.hold = true;
        browser.act({ row: RUNNING.id });
        await settle();
        assert.equal(count('/script-runs/trace'), 1);
        browser.act('close');
        const changes = io.changes;
        await bridge.release();
        assert.equal(browser.view().row, null);
        assert.equal(io.changes, changes, 'the late answer changed nothing');
        bridge.state.hold = false;
        const folded_at = count('/script-runs/trace');
        await beat(20);
        assert.equal(count('/script-runs/trace'), folded_at);

        // Opened again, the old row is not back: rows open by a press, never by memory.
        browser.act('open');
        await settle();
        assert.equal(browser.view().row, null);
        browser.dispose();
    });

    test('a second row replaces the first, and the first one\'s late answer is dropped', async () => {
        const { bridge, browser } = browser_rig();
        browser.start();
        await settle();
        browser.act('open');
        bridge.state.hold = true;
        browser.act({ row: RUNNING.id });
        await settle();
        browser.act({ row: TIMED_OUT.id });
        await settle();
        bridge.state.trace.body = clone(fixture.trace_ended);
        await bridge.release();
        const row = browser.view().row!;
        assert.equal(row.id, TIMED_OUT.id);
        assert.equal(row.run?.outcome, 'timeout');
        assert.equal(row.run?.trace?.died_in?.verb, 'sessions');
        browser.dispose();
    });

    test('SOURCE is read once, on its press, and a close drops an answer still out', async () => {
        const { bridge, browser, beat, count } = browser_rig();
        browser.start();
        await settle();
        browser.act('open');
        browser.act({ row: RUNNING.id });
        await settle();
        await beat(3);
        assert.equal(count('/script-runs/source'), 0, 'never polled, never pre-read');
        browser.act('source-open');
        await settle();
        assert.equal(count('/script-runs/source'), 1);
        assert.equal(browser.view().row?.source.status, 'ready');
        assert.equal(browser.view().row?.source.text, (fixture.source as { text: string }).text);
        await beat(5);
        assert.equal(count('/script-runs/source'), 1, 'not polled');

        browser.act('source-close');
        bridge.state.hold = true;
        browser.act('source-open');
        await settle();
        browser.act('source-close');
        await bridge.release();
        assert.deepEqual(browser.view().row?.source, { open: false, status: 'idle' });

        bridge.state.hold = false;
        bridge.state.source = { status: 409, body: { ok: false, code: 'source_changed', error: "sr-4c1e9a0b7d22's copy of its script is not what it ran" } };
        browser.act('source-open');
        await settle();
        assert.equal(browser.view().row?.source.status, 'gone');
        assert.match(browser.view().row?.source.error ?? '', /not what it ran/);
        browser.dispose();
    });

    test('a row closes on its press; the switch going off mid-row rereads it and keeps what was drawn', async () => {
        const { bridge, browser, beat, count, io } = browser_rig();
        browser.start();
        await settle();
        browser.act('open');
        browser.act({ row: RUNNING.id });
        await settle();
        const off = { status: 403, body: { ok: false, code: 'runner_off', error: 'the script runner is off for this rack' } };
        bridge.state.trace = off;
        bridge.state.source = off;
        const refused = io.refused;
        await beat(1);
        browser.act('source-open');
        await settle();
        assert.ok(io.refused >= refused + 2, 'a trace and a source refused: the switch is reread');
        assert.equal(browser.view().row?.events.length, 3, 'what was drawn stays until the switch says off');
        assert.deepEqual(browser.view().row?.source, { open: true, status: 'idle' });
        browser.act('row-close');
        assert.equal(browser.view().row, null);
        const closed_at = count('/script-runs/trace');
        await beat(5);
        assert.equal(count('/script-runs/trace'), closed_at);
        browser.act('row-close');
        browser.dispose();
    });

    test('a run that left the ring reads as gone, and is not asked again', async () => {
        const { bridge, browser, beat, count } = browser_rig();
        bridge.state.trace = { status: 404, body: { ok: false, error: 'no run sr-4c1e9a0b7d22 in the recent runs' } };
        browser.start();
        await settle();
        browser.act('open');
        browser.act({ row: RUNNING.id });
        await settle();
        await beat(5);
        assert.equal(browser.view().row?.status, 'gone');
        assert.equal(count('/script-runs/trace'), 1);
        browser.dispose();
    });

    test('the list pages: one page of rows, MORE draws the next', async () => {
        const { bridge, browser } = browser_rig();
        const runs = Array.from({ length: 20 }, (_, i) => ({ ...TIMED_OUT, id: `sr-${String(i).padStart(12, '0')}`, started_at: TIMED_OUT.started_at + i }));
        bridge.state.ring.body = { ok: true, runs, max: 50 };
        browser.start();
        await settle();
        browser.act('open');
        await settle();
        assert.equal(browser.view().runs.length, SCRIPT_RUNS_ROWS_PAGE);
        assert.equal(browser.view().more, 20 - SCRIPT_RUNS_ROWS_PAGE);
        assert.equal(browser.view().runs[0]!.id, runs[19]!.id, 'newest first');
        browser.act('more');
        assert.equal(browser.view().runs.length, Math.min(20, 2 * SCRIPT_RUNS_ROWS_PAGE));
        browser.dispose();
    });

    test('a failed ring read keeps the rows and says why; a hidden page asks nothing', async () => {
        const { bridge, browser, beat, io } = browser_rig();
        browser.start();
        await settle();
        browser.act('open');
        await settle();
        bridge.state.ring = { status: 500, body: { ok: false, error: 'boom' } };
        await beat(1);
        assert.equal(browser.view().status, 'failed');
        assert.equal(browser.view().error, 'boom');
        assert.equal(browser.view().runs.length, fixture.list.runs.length, 'the last answer is kept');
        assert.ok(io.refused > 0, 'a failure rereads the switch');
        io.visible = false;
        const hidden_at = bridge.state.log.length;
        await beat(20);
        assert.equal(bridge.state.log.length, hidden_at);
        browser.dispose();
    });
});

// ── the owner and its switch ────────────────────────────────────────────────

/** A `/features` body with the runner's row, as the bridge's `view()` writes it (only the fields read here). */
function features(on: boolean | undefined): unknown {
    const rows = [{ key: 'shared_memory', on: false }];
    if (on !== undefined) rows.push({ key: SCRIPT_RUNNER_FEATURE, on });
    return { features: rows, error: null, builtins: [] };
}

function owner_rig(runner: boolean | undefined, ring: { status: number; body: unknown }) {
    const state = { runner, ring, visible: true, features: 0, runs: 0, intervals: [] as Array<() => void> };
    const owner = create_script_runs_owner({
        base_url,
        on_change: () => {},
        visible: () => state.visible,
        fetch_impl: async (input) => {
            const url = new URL(String(input));
            if (url.pathname === '/features') {
                state.features += 1;
                return json(200, features(state.runner));
            }
            state.runs += 1;
            if (url.pathname === '/script-runs') return json(state.ring.status, state.ring.body);
            return json(200, url.pathname.endsWith('/trace') ? fixture.trace : fixture.source);
        },
        set_interval: (fn) => {
            state.intervals.push(fn);
            return state.intervals.length as unknown as ReturnType<typeof setInterval>;
        },
        clear_interval: (handle) => void state.intervals.splice(Number(handle) - 1, 1, () => {}),
    });
    const beat = async (n = 1): Promise<void> => {
        for (let i = 0; i < n; i++) {
            const pending = Array.from(state.intervals);
            for (const fn of pending) fn();
            await settle();
        }
    };
    return { state, owner, beat };
}

const RING = { status: 200, body: fixture.list };

describe('the switch', () => {
    test('with the runner off or unknown: ZERO script-run requests, no section, presses do nothing', async () => {
        for (const runner of [false, undefined]) {
            const { state, owner, beat } = owner_rig(runner, RING);
            await settle();
            owner.act('open');
            owner.act(row_action(RUNNING.id));
            owner.act('source-open');
            await beat(30);
            await owner.tick();
            assert.equal(state.runs, 0, `runner ${String(runner)}: not one /script-runs* request`);
            assert.ok(state.features > 0, 'the switch itself is read');
            assert.equal(owner.view(), undefined);
            assert.equal(owner.on(), false);
            owner.dispose();
        }
    });

    test('a bridge without the route: no section, and it stops asking until the page comes back', async () => {
        // A page whose return the test can play: `page-return.ts` listens for `visibilitychange`.
        const saved = { document: globalThis.document, window: globalThis.window };
        const listeners: Array<() => void> = [];
        const target = { addEventListener: (_: string, fn: () => void) => void listeners.push(fn), removeEventListener: () => {} };
        Object.assign(globalThis, { document: { ...target, hidden: false }, window: { ...target } });
        try {
            const { state, owner, beat } = owner_rig(true, { status: 404, body: { error: 'unknown path /script-runs' } });
            await settle();
            await beat(30);
            assert.equal(owner.on(), true);
            assert.equal(owner.view(), undefined);
            assert.equal(state.runs, 1, 'one read, then quiet');
            for (const fn of listeners) fn(); // the page came back: try once more
            await settle();
            assert.equal(state.runs, 2);
            owner.dispose();
        } finally {
            Object.assign(globalThis, saved);
        }
    });

    test('on: the head draws from the first ring read; switched off, the section goes and the reads stop', async () => {
        const { state, owner, beat } = owner_rig(true, RING);
        await settle();
        assert.equal(owner.view()?.open, false);
        assert.equal(owner.view()?.head.running, 1);
        owner.act('open');
        owner.act(row_action(RUNNING.id));
        await settle();
        assert.equal(owner.view()?.row?.events.length, 3);
        state.runner = false;
        state.ring = { status: 403, body: { ok: false, code: 'runner_off', error: 'the script runner is off for this rack' } };
        await beat(1);
        await settle();
        assert.equal(owner.on(), false);
        assert.equal(owner.view(), undefined);
        const off_at = state.runs;
        await beat(30);
        assert.equal(state.runs, off_at);
        owner.dispose();
    });
});

// ── the transport the page runs ─────────────────────────────────────────────

function install_page(): { restore: () => void } {
    const saved = { document: globalThis.document, window: globalThis.window, fetch: globalThis.fetch };
    const target = { addEventListener: () => {}, removeEventListener: () => {} };
    Object.assign(globalThis, { document: { ...target, hidden: false, visibilityState: 'visible' }, window: { ...target } });
    return { restore: () => Object.assign(globalThis, saved) };
}

async function with_rack(
    runner: boolean,
    ring: unknown,
    body: (rack: { log: string[]; send: (value: string) => Promise<void>; last: () => RackPayload | null; run_for: (ms: number) => Promise<void> }) => Promise<void>,
): Promise<void> {
    const { restore } = install_page();
    mock.timers.enable({ apis: ['setInterval', 'setTimeout', 'Date'], now: BRIDGE_NOW_S * 1000 });
    const log: string[] = [];
    globalThis.fetch = (async (input: RequestInfo | URL) => {
        const url = new URL(String(input));
        log.push(url.pathname);
        if (url.pathname === '/snapshot') return json(200, { sessions: [] });
        if (url.pathname === '/features') return json(200, features(runner));
        if (url.pathname === '/script-runs') return json(200, ring);
        if (url.pathname === '/script-runs/trace') return json(200, fixture.trace);
        if (url.pathname === '/script-runs/source') return json(200, fixture.source);
        return new Response('{}', { status: 404 });
    }) as typeof fetch;
    const transport = create_http_transport({ ttyd_origin: 'http://rack.test:7681', bridge_origin: BRIDGE });
    let last: RackPayload | null = null;
    transport.subscribe((payload) => {
        last = payload;
    });
    const run_for = async (ms: number): Promise<void> => {
        for (let elapsed = 0; elapsed < ms; elapsed += 1000) {
            mock.timers.tick(1000);
            await settle();
        }
    };
    try {
        await settle();
        await body({
            log,
            send: async (value) => {
                transport.send('script_runs', undefined, value);
                await settle();
            },
            last: () => last,
            run_for,
        });
    } finally {
        transport.dispose();
        mock.timers.reset();
        restore();
    }
}

const reads = (log: string[], path: string): number => log.filter((logged) => logged === path).length;
const script_reads = (log: string[]): number => log.filter((logged) => logged.startsWith('/script-runs')).length;

describe('the rack transport and SCRIPT RUNS', () => {
    test('runner off: no section and not one script-run request, even when pressed', async () => {
        await with_rack(false, fixture.list, async ({ log, send, last, run_for }) => {
            await run_for(5000);
            await send('open');
            await send(row_action(RUNNING.id));
            await run_for(60_000);
            assert.ok(log.includes('/features'));
            assert.equal(script_reads(log), 0);
            assert.equal(last()?.script_runs, undefined);
            assert.equal(last()?.script_runner, undefined);
        });
    });

    test('runner on, folded, nothing running: the head only, ZERO trace requests', async () => {
        await with_rack(true, { ...fixture.list, runs: [TIMED_OUT] }, async ({ log, last, run_for }) => {
            await run_for(120_000);
            assert.equal(last()?.script_runner, true);
            assert.equal(last()?.script_runs?.open, false);
            assert.equal(last()?.script_runs?.head.total, 1);
            assert.equal(reads(log, '/script-runs/trace'), 0);
            assert.equal(reads(log, '/script-runs/source'), 0);
        });
    });

    test('runner on: a pressed row reads its trace through the transport; folding stops it', async () => {
        await with_rack(true, fixture.list, async ({ log, send, last, run_for }) => {
            await run_for(2000);
            await send('open');
            await send(row_action(RUNNING.id));
            assert.equal(last()?.script_runs?.row?.events.length, 3);
            await run_for(5000);
            const open_reads = reads(log, '/script-runs/trace');
            assert.ok(open_reads >= 5, `${open_reads} trace reads while it runs`);
            await send('close');
            await run_for(30_000);
            assert.equal(reads(log, '/script-runs/trace'), open_reads);
        });
    });
});

// ── the payload and the page ────────────────────────────────────────────────

describe('the payload and the page', () => {
    test('the payload carries the section only when the host has one, and the runner flag only when on', () => {
        const view: ScriptRunsView = {
            open: false, status: 'ready', head: ring_head([], 0), runs: [], more: 0, unreadable: 0, row: null, clock_offset_s: 0,
        };
        const base = { rows: [], focused: null, reachable: true, max_sessions: 10, attached: true };
        assert.equal('script_runs' in build_rack_payload(base), false);
        assert.deepEqual(build_rack_payload({ ...base, script_runs: view }).script_runs, view);
        assert.equal('script_runner' in build_rack_payload({ ...base, script_runner: false }), false);
        assert.equal(build_rack_payload({ ...base, script_runner: true }).script_runner, true);
    });

    test('unsafe markup in a script, a key or a session name is carried as text and drawn as text', async () => {
        const evil = '<img src=x onerror=alert(1)>';
        const { bridge, browser } = browser_rig();
        bridge.state.source.body = { ...(fixture.source as object), text: `// ${evil}\n</pre><script>alert(1)</script>` };
        browser.start();
        await settle();
        browser.act('open');
        browser.act({ row: RUNNING.id });
        await settle();
        browser.act('source-open');
        await settle();
        assert.equal(browser.view().row?.source.text, `// ${evil}\n</pre><script>alert(1)</script>`, 'untouched');
        browser.dispose();

        // The wire holds a key and a session to a name shape; whatever reaches the page, the components only
        // interpolate it.
        for (const file of ['ScriptRunsBar.vue', 'ScriptRunTimeline.vue']) {
            const source = readFileSync(new URL(`../../src/agent-rack/${file}`, import.meta.url), 'utf8');
            assert.doesNotMatch(source, /v-html|innerHTML|insertAdjacentHTML|outerHTML/, file);
        }
        const timeline = readFileSync(new URL('../../src/agent-rack/ScriptRunTimeline.vue', import.meta.url), 'utf8');
        for (const field of ['detail.source.text', 'key.key', 'session_label(name)']) assert.ok(timeline.includes(`{{ ${field} }}`), `${field} is interpolated`);
        const bar = readFileSync(new URL('../../src/agent-rack/ScriptRunsBar.vue', import.meta.url), 'utf8');
        for (const field of ['row.label', 'row.name']) assert.ok(bar.includes(`{{ ${field} }}`), `${field} is interpolated`);
    });
});
