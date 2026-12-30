import test from 'node:test';
import assert from 'node:assert/strict';
import {
    HIDDEN_HEARTBEAT_MS,
    STREAM_REOPEN_MS,
    TURN_END_CONFIRM_MS,
    create_rack_ingestor,
    should_poll,
    tracker_settled,
    turn_end_unconfirmed,
    type RackIngestorDeps,
    type RackNoticeSets,
    type IngestorFlags,
} from '../../src/engine/terminal/rack-ingestor.ts';
import { new_tracker, type PortSnapshot, type SessionStatus } from '../../src/engine/terminal/terminal-status-logic.ts';

const FLAGS: IngestorFlags = {
    poll_interval_ms: 3000,
    debounce_polls: 2,
    hide_dead_sessions: true,
    snapshot_reprobe_ticks: 10,
    sse_enabled: false,
    busy_stale_after_s: 600,
    title_hint_enabled: true,
    fake_cwds: {},
    fake_background: {},
};

function status(overrides: Partial<SessionStatus> & { session: string }): SessionStatus {
    return { state: 'free', age_seconds: 1, message: null, title: null, attached: false, ...overrides };
}

interface Route {
    status?: number;
    body?: unknown;
    throws?: boolean;
}

function harness(options: {
    routes?: Record<string, Route | (() => Route)>;
    flags?: Partial<IngestorFlags>;
    deps?: Partial<RackIngestorDeps>;
} = {}) {
    const calls: string[] = [];
    const snapshots: PortSnapshot[] = [];
    const notices: RackNoticeSets[] = [];
    let watching = new Set<string>();
    let tracked: string[] = [];
    const flags: IngestorFlags = { ...FLAGS, ...options.flags };
    let routes = options.routes ?? {};

    const ingestor = create_rack_ingestor({
        base_url: (path) => `http://127.0.0.1:7682${path}`,
        flags: () => flags,
        is_watching: (session) => watching.has(session),
        tracked_sessions: () => tracked,
        allow_legacy_fallback: true,
        on_snapshot: (snapshot) => snapshots.push(snapshot),
        on_notice: (sets) => notices.push(sets),
        fetch_impl: (async (url: string) => {
            const path = String(url).replace('http://127.0.0.1:7682', '');
            calls.push(path);
            const key = Object.keys(routes).find((k) => path.startsWith(k));
            const raw = key ? routes[key] : undefined;
            const route = typeof raw === 'function' ? raw() : raw;
            if (!route || route.throws) throw new Error('unreachable');
            return {
                ok: (route.status ?? 200) < 400,
                status: route.status ?? 200,
                json: async () => route.body ?? {},
            } as unknown as Response;
        }) as unknown as typeof fetch,
        set_interval: (() => 0) as never,
        clear_interval: () => {},
        set_timeout: (() => 0) as never, // a case that wants one runs it on its own clock (`page`)
        clear_timeout: () => {},
        event_source: () => null, // no SSE in tests unless a case wants it
        ...options.deps,
    });

    return {
        ingestor,
        calls,
        snapshots,
        notices,
        flags,
        last: () => snapshots[snapshots.length - 1],
        set_routes: (next: Record<string, Route | (() => Route)>) => {
            routes = next;
        },
        set_watching: (sessions: string[]) => {
            watching = new Set(sessions);
        },
        set_tracked: (sessions: string[]) => {
            tracked = sessions;
        },
    };
}

const snapshot_route = (sessions: SessionStatus[]): Record<string, Route> => ({
    '/snapshot': { body: { sessions } },
});

test('a snapshot becomes rows, sorted by session name', async () => {
    const h = harness({ routes: snapshot_route([status({ session: 'zeta' }), status({ session: 'alpha' })]) });
    await h.ingestor.tick();
    assert.deepEqual(h.last().sessions.map((s) => s.session), ['alpha', 'zeta']);
    assert.equal(h.last().reachable, true);
});

test('THE COLLISION SET KEEPS DEAD ROWS even though the snapshot hides them', async () => {
    // A collision set built from the rows the rack SHOWS is live-only, and
    // `+ NEW` could then hand out a name the bridge still had a store row for.
    const h = harness({
        routes: snapshot_route([status({ session: 'alive' }), status({ session: 'ghost', live: false })]),
    });
    await h.ingestor.tick();
    assert.deepEqual(h.last().sessions.map((s) => s.session), ['alive'], 'the rack hides the dead row');
    assert.deepEqual(h.ingestor.known_sessions().sort(), ['alive', 'ghost'], 'but + NEW still sees it');
});

test('hide_dead_sessions off shows the dead row in both', async () => {
    const h = harness({
        flags: { hide_dead_sessions: false },
        routes: snapshot_route([status({ session: 'alive' }), status({ session: 'ghost', live: false })]),
    });
    await h.ingestor.tick();
    assert.deepEqual(h.last().sessions.map((s) => s.session).sort(), ['alive', 'ghost']);
    assert.deepEqual(h.ingestor.known_sessions().sort(), ['alive', 'ghost']);
});

test('the FIRST tick raises no notice — entry must not replay the rack as alerts', async () => {
    const h = harness({
        routes: snapshot_route([status({ session: 'alpha', state: 'attention', message: 'help' })]),
    });
    await h.ingestor.tick();
    assert.deepEqual(h.notices, []);
    await h.ingestor.tick();
    assert.equal(h.notices.length, 1);
});

test('attention must survive debounce_polls before it enters the notice set', async () => {
    // `attention` commits INSTANTLY on the upgrade branch, so testing
    // `display === 'attention'` alone is a tautology that alerts on poll one —
    // exactly the flicker debounce_polls exists to absorb.
    const h = harness({
        flags: { debounce_polls: 3 },
        routes: snapshot_route([status({ session: 'alpha', state: 'attention', message: 'help' })]),
    });
    await h.ingestor.tick(); // suppressed (first tick)
    await h.ingestor.tick(); // committed_polls = 2 — not yet
    assert.deepEqual(h.notices[0].attention, []);
    await h.ingestor.tick(); // committed_polls = 3 — now
    assert.deepEqual(h.notices[1].attention, [{ session: 'alpha', message: 'help' }]);
});

test('an unreachable bridge drives every tracked session to unknown', async () => {
    const h = harness({ routes: snapshot_route([status({ session: 'alpha', state: 'busy' })]) });
    await h.ingestor.tick();
    assert.equal(h.last().sessions[0].display, 'busy');

    h.set_tracked(['alpha']);
    h.set_routes({ '/snapshot': { throws: true } });
    for (let i = 0; i < 5; i += 1) await h.ingestor.tick();
    assert.equal(h.last().reachable, false);
    assert.equal(h.ingestor.trackers().get('alpha')?.committed, 'unknown');
});

test('a session finishing WHILE WATCHED never latches done', async () => {
    const busy = snapshot_route([status({ session: 'alpha', state: 'busy' })]);
    const free = snapshot_route([status({ session: 'alpha', state: 'free' })]);

    const watched = harness({ routes: busy, flags: { debounce_polls: 1 } });
    watched.set_watching(['alpha']);
    await watched.ingestor.tick();
    watched.set_routes(free);
    await watched.ingestor.tick();
    assert.equal(watched.last().sessions[0].display, 'free');

    const away = harness({ routes: busy, flags: { debounce_polls: 1 } });
    await away.ingestor.tick();
    away.set_routes(free);
    await away.ingestor.tick();
    assert.equal(away.last().sessions[0].display, 'done', 'nobody was looking');
});

// ── an unreachable tick must not ERASE what the trackers know ───────────────
//
// `process([], false, …)` used to fall through to the "drop trackers for
// sessions that vanished" sweep, and with `tracked_sessions()` empty (which is
// how the rack page runs) that wiped every tracker in the map. One dropped poll
// therefore threw away `done_pending` (the one flag with no other source),
// restarted the attention debounce, and restarted the downgrade debounce
// mid-transition.

test('a dropped poll does not erase a done highlight', async () => {
    const h = harness({
        routes: snapshot_route([status({ session: 'alpha', state: 'busy' })]),
        flags: { debounce_polls: 1 },
    });
    await h.ingestor.tick();
    h.set_routes(snapshot_route([status({ session: 'alpha', state: 'free' })]));
    await h.ingestor.tick();
    assert.equal(h.last().sessions[0].display, 'done');

    // The bridge blips — a timeout, a restart, a hidden tab losing a race.
    h.set_routes({});
    await h.ingestor.tick();
    assert.equal(h.last().reachable, false);

    // ...and comes back with the session unchanged. The highlight must still be
    // there: nothing observed it, so nothing cleared it.
    h.set_routes(snapshot_route([status({ session: 'alpha', state: 'free' })]));
    await h.ingestor.tick();
    assert.equal(h.last().sessions[0].display, 'done', 'silence is not evidence of absence');
});

/** Drive a session to a latched `done` highlight, nobody watching. */
async function finished_unseen() {
    const h = harness({
        routes: snapshot_route([status({ session: 'alpha', state: 'busy' })]),
        flags: { debounce_polls: 1 },
    });
    await h.ingestor.tick();
    h.set_routes(snapshot_route([status({ session: 'alpha', state: 'free' })]));
    await h.ingestor.tick();
    assert.equal(h.last().sessions[0].display, 'done');
    return h;
}

test('one flickering answer does not erase a done highlight either', async () => {
    // `live` is "this session is in list_tmux_sessions() right now", so a single
    // `tmux ls` that times out reports the whole rack dead — and with
    // hide_dead_sessions on those rows never reach the tracker loop at all.
    const h = await finished_unseen();

    h.set_routes(snapshot_route([])); // the bridge answers, alpha is missing
    await h.ingestor.tick();

    h.set_routes(snapshot_route([status({ session: 'alpha', state: 'free' })]));
    await h.ingestor.tick();
    assert.equal(h.last().sessions[0].display, 'done', 'one blink is not a departure');
});

test('a session that really is gone still drops its tracker', async () => {
    const h = await finished_unseen();

    // Sustained absence — not a blink. The grace is 3 consecutive answers.
    h.set_routes(snapshot_route([]));
    for (let i = 0; i < 4; i += 1) await h.ingestor.tick();

    // Reappearing now is a NEW session, not a resumed one.
    h.set_routes(snapshot_route([status({ session: 'alpha', state: 'free' })]));
    await h.ingestor.tick();
    assert.equal(h.last().sessions[0].display, 'free');
});

test('the absence run resets on every sighting, so a slow flapper never expires', async () => {
    const h = await finished_unseen();
    const present = snapshot_route([status({ session: 'alpha', state: 'free' })]);

    // Miss, hit, miss, hit… forever. A counter that only ever incremented would
    // drop the tracker on the third miss no matter how much time it spent alive.
    for (let i = 0; i < 6; i += 1) {
        h.set_routes(snapshot_route([]));
        await h.ingestor.tick();
        h.set_routes(present);
        await h.ingestor.tick();
    }
    assert.equal(h.last().sessions[0].display, 'done');
});

test('mark_seen clears a done highlight', async () => {
    const h = harness({ routes: snapshot_route([status({ session: 'alpha', state: 'busy' })]), flags: { debounce_polls: 1 } });
    await h.ingestor.tick();
    h.set_routes(snapshot_route([status({ session: 'alpha', state: 'free' })]));
    await h.ingestor.tick();
    assert.equal(h.last().sessions[0].display, 'done');

    h.ingestor.mark_seen('alpha');
    await h.ingestor.tick();
    assert.equal(h.last().sessions[0].display, 'free');
});

test('a 404 falls back to the legacy /status ladder, once per reprobe window', async () => {
    const h = harness({
        flags: { snapshot_reprobe_ticks: 3 },
        routes: {
            '/snapshot': { status: 404 },
            '/status': { body: { session: 'alpha', state: 'busy', age_seconds: 1, message: null } },
        },
    });
    h.set_tracked(['alpha']);
    await h.ingestor.tick();
    assert.ok(h.calls.includes('/status?session=alpha'), 'probed the legacy route');
    assert.equal(h.last().reachable, true);

    // The next ticks skip /snapshot until the reprobe window elapses — a 404 on
    // every poll against an old bridge is pure noise.
    //
    // Note the OFF-BY-ONE, which is real and worth pinning: the probing tick
    // resets `ticks_since_probe` to 0 and the counter only increments on ticks
    // that SKIP, so with a window of 3 the re-probe lands on tick 5, not tick 4.
    const probes = (): number => h.calls.filter((c) => c.startsWith('/snapshot')).length;
    assert.equal(probes(), 1);
    await h.ingestor.tick(); // 2 — ticks_since_probe 0 -> 1
    await h.ingestor.tick(); // 3 — 1 -> 2
    await h.ingestor.tick(); // 4 — 2 -> 3
    assert.equal(probes(), 1, 'still riding the legacy route');
    await h.ingestor.tick(); // 5 — 3 >= 3, re-probe
    assert.equal(probes(), 2, 're-probed once the window elapsed');
});

test('allow_legacy_fallback: false REFUSES the ladder — a security policy, not a shape', async () => {
    // A bridge without /snapshot also predates the Origin guard that makes
    // remote access safe, so the phone must not talk to one at all.
    const h = harness({
        deps: { allow_legacy_fallback: false },
        routes: {
            '/snapshot': { status: 404 },
            '/status': { body: { session: 'alpha', state: 'busy', age_seconds: 1, message: null } },
        },
    });
    h.set_tracked(['alpha']);
    await h.ingestor.tick();
    assert.equal(h.calls.some((c) => c.startsWith('/status')), false, 'never asked');
    assert.equal(h.last().reachable, false);
});

test('a tracked session absent from the snapshot still advances', async () => {
    const h = harness({ routes: snapshot_route([]) });
    h.set_tracked(['ghost']);
    await h.ingestor.tick();
    assert.ok(h.ingestor.trackers().has('ghost'));
    // ...but contributes no ROW, because the bridge reported nothing about it.
    assert.deepEqual(h.last().sessions, []);
});

test('an untracked session that vanishes drops its tracker, after the absence grace', async () => {
    const h = harness({ routes: snapshot_route([status({ session: 'alpha' })]) });
    await h.ingestor.tick();
    assert.ok(h.ingestor.trackers().has('alpha'));

    h.set_routes(snapshot_route([]));
    await h.ingestor.tick();
    // One missing answer is a blink, not a departure — see the note in `process`.
    assert.ok(h.ingestor.trackers().has('alpha'), 'dropped on the first absence');

    await h.ingestor.tick();
    await h.ingestor.tick();
    assert.equal(h.ingestor.trackers().has('alpha'), false, 'or a long-lived tab leaks one per session ever seen');
});

test('fake_cwds is typeof-guarded against prototype names', async () => {
    // A session legitimately named `constructor` would otherwise pull a FUNCTION
    // off Object.prototype and blow up path splitting downstream.
    const h = harness({
        routes: snapshot_route([status({ session: 'constructor', cwd: '/real/path' })]),
    });
    await h.ingestor.tick();
    assert.equal(h.last().sessions[0].cwd, '/real/path');
});

test('fake_cwds overrides a real cwd when seeded', async () => {
    const h = harness({
        flags: { fake_cwds: { alpha: '/fake/project' } },
        routes: snapshot_route([status({ session: 'alpha', cwd: '/real' })]),
    });
    await h.ingestor.tick();
    assert.equal(h.last().sessions[0].cwd, '/fake/project');
});

// ── background: the fourth state ────────────────────────────────────────────

test('busy → background notifies NOTHING; background → free latches done once and still pings nothing', async () => {
    const h = harness({
        routes: snapshot_route([status({ session: 'alpha', state: 'busy' })]),
        flags: { debounce_polls: 1 },
    });
    await h.ingestor.tick(); // first tick: suppressed
    await h.ingestor.tick();
    h.set_routes(snapshot_route([status({ session: 'alpha', state: 'background', background_jobs: 2 })]));
    await h.ingestor.tick();
    assert.equal(h.last().sessions[0].display, 'background');
    assert.equal(h.last().sessions[0].background_jobs, 2);
    assert.deepEqual(h.notices.at(-1), { attention: [] }, 'the turn ended, the work did not');

    h.set_routes(snapshot_route([status({ session: 'alpha', state: 'free' })]));
    await h.ingestor.tick();
    assert.equal(h.last().sessions[0].display, 'done');
    assert.deepEqual(h.notices.at(-1), { attention: [] }, 'never ping on done (notify.py property 6)');
});

test('a state word outside the vocabulary is ingested as unknown — poll path', async () => {
    const h = harness({
        routes: { '/snapshot': { body: { sessions: [{ session: 'alpha', state: 'hibernating', age_seconds: 1 }] } } },
    });
    await h.ingestor.tick();
    assert.equal(h.last().sessions[0].state, 'unknown');
    assert.equal(h.last().sessions[0].display, 'unknown');
});

test('a state word outside the vocabulary is ingested as unknown — SSE path', () => {
    const handlers = new Map<string, (event: { data: string }) => void>();
    const h = harness({
        flags: { sse_enabled: true },
        deps: {
            event_source: () =>
                ({
                    close: () => {},
                    addEventListener: (name: string, handler: (event: { data: string }) => void) => {
                        handlers.set(name, handler);
                    },
                }) as unknown as EventSource,
        },
    });
    h.ingestor.start_stream();
    handlers.get('snapshot')?.({
        data: JSON.stringify({ sessions: [{ session: 'alpha', state: 'hibernating' }, { session: 'beta', state: 'background', background_jobs: 'many' }] }),
    });
    const rows = new Map(h.last().sessions.map((row) => [row.session, row]));
    assert.equal(rows.get('alpha')?.state, 'unknown');
    assert.equal(rows.get('beta')?.state, 'background');
    assert.equal(rows.get('beta')?.background_jobs, null, 'a malformed count is unknown, not trusted');
});

test('fake_background seeds the state the bridge refuses to be told', async () => {
    const h = harness({
        flags: { fake_background: { alpha: 3 } },
        routes: snapshot_route([status({ session: 'alpha', state: 'free' }), status({ session: 'beta', state: 'free' })]),
    });
    await h.ingestor.tick();
    const rows = new Map(h.last().sessions.map((row) => [row.session, row]));
    assert.equal(rows.get('alpha')?.display, 'background');
    assert.equal(rows.get('alpha')?.background_jobs, 3);
    assert.equal(rows.get('beta')?.display, 'free');
});

test('fake_background is own-key guarded against prototype names', async () => {
    const h = harness({ routes: snapshot_route([status({ session: 'constructor', state: 'free' })]) });
    await h.ingestor.tick();
    assert.equal(h.last().sessions[0].display, 'free');
});

test('/activity is refreshed only while SSE is down', async () => {
    const entries = [{ ts: 5, session: 'alpha', from: 'busy', to: 'free' }];
    const h = harness({
        routes: { ...snapshot_route([status({ session: 'alpha' })]), '/activity': { body: { entries } } },
        deps: { on_activity: () => {} },
    });
    await h.ingestor.tick();
    assert.ok(h.calls.some((c) => c.startsWith('/activity')), 'SSE never connected, so the poll carries it');
});

test('no on_activity subscriber means no /activity fetch at all', async () => {
    const h = harness({ routes: snapshot_route([status({ session: 'alpha' })]) });
    await h.ingestor.tick();
    assert.equal(h.calls.some((c) => c.startsWith('/activity')), false);
});

test('a malformed snapshot body degrades to an empty rack, not a throw', async () => {
    const h = harness({ routes: { '/snapshot': { body: { sessions: 'not-an-array' } } } });
    await h.ingestor.tick();
    assert.deepEqual(h.last().sessions, []);
    assert.equal(h.last().reachable, true, 'the bridge DID answer');
});

test('start_stream opens the SSE stream WITHOUT starting the poll', () => {
    // The whole reason these are two lifecycles. The stream is a command channel
    // that stays up for the life of the page; the poll belongs to a rack that is
    // on screen. Fused, one look at the rack leaves a 3s /snapshot poll running
    // forever.
    let opened = 0;
    const h = harness({
        flags: { sse_enabled: true },
        deps: {
            event_source: () => {
                opened += 1;
                return { close: () => {}, addEventListener: () => {} } as unknown as EventSource;
            },
            set_interval: (() => {
                throw new Error('start_stream must not arm a timer');
            }) as never,
        },
    });
    h.ingestor.start_stream();
    assert.equal(opened, 1);
    assert.equal(h.ingestor.is_polling(), false);
});

test('stop_polling keeps the stream alive', () => {
    let closed = 0;
    const h = harness({
        flags: { sse_enabled: true },
        deps: {
            event_source: () =>
                ({
                    close: () => {
                        closed += 1;
                    },
                    addEventListener: () => {},
                }) as unknown as EventSource,
            set_interval: (() => 1) as never,
        },
    });
    h.ingestor.start_polling();
    assert.equal(h.ingestor.is_polling(), true);
    h.ingestor.stop_polling();
    assert.equal(h.ingestor.is_polling(), false);
    assert.equal(closed, 0, 'the command channel survives');
    h.ingestor.stop();
    assert.equal(closed, 1, 'stop() tears down both');
});

test('a malformed bridge identity is treated as absent, never trusted', async () => {
    const h = harness({
        routes: { '/snapshot': { body: { sessions: [], bridge: { pid: 'not-a-number' } } } },
    });
    await h.ingestor.tick();
    assert.equal(h.last().bridge, null);
});

test('profiles ride the snapshot through, parsed', async () => {
    const h = harness({
        routes: {
            '/snapshot': {
                body: {
                    sessions: [status({ session: 'vc-1', profile: 'codex-a' } as Partial<SessionStatus> & { session: string })],
                    profiles: [
                        { id: 'codex-a', label: 'CODEX A', kind: 'codex', default: false, cli_found: true },
                        { id: 'BAD ID', label: 'x', kind: 'claude' },
                    ],
                },
            },
        },
    });
    await h.ingestor.tick();
    assert.deepEqual(h.last().profiles?.map((p) => p.id), ['codex-a']);
    assert.equal(h.last().sessions[0].profile, 'codex-a');
});

test('the mounted plugins ride the snapshot through as names, absent on a bridge that sends none', async () => {
    const h = harness({
        routes: {
            '/snapshot': {
                body: {
                    sessions: [status({ session: 'vc-1' })],
                    plugins: { worktree: { routes: ['/plugin/worktree/state'] }, devices: { routes: [] }, 'Not A Name': {} },
                },
            },
        },
    });
    await h.ingestor.tick();
    assert.deepEqual(h.last().plugins, ['devices', 'worktree']);
    const older = harness({ routes: snapshot_route([status({ session: 'vc-1' })]) });
    await older.ingestor.tick();
    assert.equal('plugins' in older.last(), false);
});

test('a bridge that sends no profiles leaves the key ABSENT — the /spawn capability signal', async () => {
    const h = harness({ routes: snapshot_route([status({ session: 'vc-1' })]) });
    await h.ingestor.tick();
    assert.equal('profiles' in h.last(), false);
});

// ── a hidden page's poll may rest, and what it must never cost ──────────────
//
// The stream pushes the same document the poll fetches, so a page nobody is looking at can stop
// asking for it. `should_poll` owns the four things only the poll delivers; each has a case here.

test('should_poll rests only a hidden page with an open stream and settled trackers, and never past the heartbeat', () => {
    const resting = { hidden: true, stream_open: true, settled: true, since_poll_ms: 3000 };
    assert.equal(should_poll(resting), false);
    assert.equal(should_poll({ ...resting, hidden: false }), true, 'a page being looked at keeps its cadence');
    assert.equal(should_poll({ ...resting, stream_open: false }), true, 'the poll is the fallback');
    assert.equal(should_poll({ ...resting, settled: false }), true, 'a tracker is owed an observation');
    assert.equal(should_poll({ ...resting, since_poll_ms: HIDDEN_HEARTBEAT_MS - 1 }), false);
    assert.equal(should_poll({ ...resting, since_poll_ms: HIDDEN_HEARTBEAT_MS }), true, 'a rest is slower, never none');
    assert.equal(should_poll({ ...resting, since_poll_ms: Infinity }), true, 'nothing polled yet');
});

test('a tracker is settled once its state has been seen as often as the debounce asks', () => {
    const seen_once = { ...new_tracker(), committed: 'attention' as const, committed_polls: 1 };
    assert.equal(tracker_settled(seen_once, 2), false, 'the attention notice is still one observation away');
    assert.equal(tracker_settled({ ...seen_once, committed_polls: 2 }, 2), true);
    assert.equal(tracker_settled(seen_once, 1), true);
    const finishing = {
        ...new_tracker(), committed: 'busy' as const, committed_polls: 9, downgrade_candidate: 'free' as const, downgrade_polls: 1,
    };
    assert.equal(tracker_settled(finishing, 2), false, 'a downgrade is waiting to commit');
});

/** A rack page: the timer's tick in hand, a stream to push through, a clock and a visibility to set. */
function page(sessions: SessionStatus[], reports_hidden = true, more: Partial<RackIngestorDeps> = {}) {
    const stream = {
        onopen: null as (() => void) | null,
        onerror: null as (() => void) | null,
        listeners: new Map<string, (event: { data: string }) => void>(),
        addEventListener(type: string, fn: (event: { data: string }) => void) {
            this.listeners.set(type, fn);
        },
        close() {},
    };
    const env = { hidden: false, now: 0, timer: (() => {}) as () => void };
    const timeouts = new Map<number, { fn: () => void; at: number }>();
    let timeout_ids = 0;
    const h = harness({
        routes: snapshot_route(sessions),
        flags: { sse_enabled: true },
        deps: {
            confirm_turn_ends: true,
            event_source: () => stream as unknown as EventSource,
            set_interval: ((fn: () => void) => {
                env.timer = fn;
                return 0;
            }) as never,
            set_timeout: ((fn: () => void, ms: number) => {
                timeouts.set((timeout_ids += 1), { fn, at: env.now + ms });
                return timeout_ids;
            }) as never,
            clear_timeout: ((id: number) => void timeouts.delete(id)) as never,
            ...(reports_hidden ? { is_hidden: () => env.hidden } : {}),
            now: () => env.now,
            ...more,
        },
    });
    const settle = (): Promise<void> => new Promise((resolve) => setImmediate(resolve));
    return {
        ...h,
        env,
        settle,
        polls: () => h.calls.filter((path) => path === '/snapshot').length,
        /** One timer tick `ms` after the last, and whatever poll it started. */
        timed_tick: async (ms = 3000) => {
            env.now += ms;
            env.timer();
            await settle();
        },
        /** `ms` pass between two timer ticks: whatever was planned for then runs, with the poll it starts. */
        wait: async (ms: number) => {
            env.now += ms;
            for (const [id, { fn, at }] of timeouts) {
                if (at > env.now) continue;
                timeouts.delete(id);
                fn();
            }
            await settle();
        },
        planned: () => timeouts.size,
        push: (next: SessionStatus[]) => stream.listeners.get('snapshot')?.({ data: JSON.stringify({ sessions: next }) }),
        /** Any frame of the stream, by its event's name. A name nobody listens for reaches nobody, as in a browser. */
        frame: (event: string, data: string) => stream.listeners.get(event)?.({ data }),
        open: () => stream.onopen?.(),
        drop: () => stream.onerror?.(),
    };
}

/** Start polling, open the stream, and tick until every tracker has its second observation. */
async function settled_page(sessions: SessionStatus[]) {
    const p = page(sessions);
    p.ingestor.start_polling();
    await p.settle();
    p.open();
    await p.timed_tick();
    return p;
}

/** A page whose next poll was asked while the bridge would answer `old`, and is answered on `release`. */
async function page_with_a_late_answer(old: () => unknown) {
    const p = await settled_page([status({ session: 'alpha', state: 'busy' })]);
    let release = (): void => {};
    const waits = new Promise<void>((resolve) => (release = resolve));
    p.set_routes({ '/snapshot': { body: waits.then(old) } });
    const poll = p.ingestor.tick();
    return { ...p, release: async () => { release(); await poll; } };
}

test('an answer asked for before a pushed frame came is dropped whole, and the bridge stays reachable', async () => {
    const old = { sessions: [status({ session: 'alpha', state: 'busy' })], profiles: [{ id: 'old', label: 'OLD', kind: 'claude', available: true }] };
    const p = await page_with_a_late_answer(() => old);
    p.push([status({ session: 'alpha', state: 'free' }), status({ session: 'beta' })]);
    const pushed = p.last();
    await p.release();
    assert.equal(p.last(), pushed, 'no row, usage or profile of the older answer is shown');
    assert.equal(p.last().reachable, true);
    assert.deepEqual(p.ingestor.known_sessions().toSorted(), ['alpha', 'beta'], '+ NEW does not take a name that is in use');
});

test('a finished row does not go back to working on an older answer', async () => {
    const p = await page_with_a_late_answer(() => ({ sessions: [status({ session: 'alpha', state: 'busy' })] }));
    const finished = [status({ session: 'alpha', state: 'free' })];
    p.push(finished);
    p.push(finished);
    assert.equal(p.last().sessions[0].display, 'done');
    await p.release();
    assert.equal(p.last().sessions[0].display, 'done');
});

test('after a dropped answer the next timed tick asks again, also behind a hidden page', async () => {
    const p = await page_with_a_late_answer(() => ({ sessions: [] }));
    p.env.hidden = true;
    const alpha = [status({ session: 'alpha', state: 'busy' })];
    p.push(alpha);
    p.set_routes(snapshot_route(alpha));
    await p.release();
    const before = p.polls();
    await p.timed_tick();
    assert.equal(p.polls(), before + 1, 'the push may have been the older of the two');
    await p.timed_tick();
    assert.equal(p.polls(), before + 1, 'and then it rests again');
});

test('a stream that is open and says nothing drops no answer', async () => {
    const p = await settled_page([status({ session: 'alpha' })]);
    p.set_routes(snapshot_route([status({ session: 'alpha' }), status({ session: 'beta' })]));
    await p.timed_tick();
    assert.deepEqual(p.last().sessions.map((s) => s.session), ['alpha', 'beta']);
});

test('a poll that failed still says that the bridge is gone, whatever was pushed meanwhile', async () => {
    const p = await page_with_a_late_answer(() => { throw new Error('cut off'); });
    p.push([status({ session: 'alpha', state: 'busy' })]);
    await p.release();
    assert.equal(p.last().reachable, false);
});

test('a page being looked at polls on every tick, stream or no stream', async () => {
    const p = await settled_page([status({ session: 'alpha', state: 'busy' })]);
    const before = p.polls();
    await p.timed_tick();
    await p.timed_tick();
    assert.equal(p.polls(), before + 2);
});

test('a hidden page with an open stream rests, then polls once each heartbeat', async () => {
    const p = await settled_page([status({ session: 'alpha', state: 'busy' })]);
    p.env.hidden = true;
    const before = p.polls();
    for (let i = 0; i < 9; i += 1) await p.timed_tick();
    assert.equal(p.polls(), before, '27 s of ticks, nothing asked');
    await p.timed_tick();
    assert.equal(p.polls(), before + 1, 'the heartbeat: what no hook reports is at most this old');
    await p.timed_tick();
    assert.equal(p.polls(), before + 1, 'and the rest begins again');
});

test('the heartbeat is measured on the clock, so a browser that slows the timer loses nothing', async () => {
    const p = await settled_page([status({ session: 'alpha' })]);
    p.env.hidden = true;
    const before = p.polls();
    // A hidden page's timer run once a minute: every tick is already past the heartbeat.
    await p.timed_tick(60_000);
    await p.timed_tick(60_000);
    assert.equal(p.polls(), before + 2);
});

test('a hidden page whose stream is down polls as it always did', async () => {
    const p = await settled_page([status({ session: 'alpha' })]);
    p.env.hidden = true;
    p.drop();
    const before = p.polls();
    await p.timed_tick();
    await p.timed_tick();
    assert.equal(p.polls(), before + 2);
    p.open();
    await p.timed_tick();
    assert.equal(p.polls(), before + 2, 'the stream came back: rest again');
});

test('an agent that finishes behind a hidden page is still latched done, by the poll the push asks for', async () => {
    const p = await settled_page([status({ session: 'alpha', state: 'busy' })]);
    p.env.hidden = true;
    await p.timed_tick();
    const before = p.polls();
    // The Stop hook: one pushed observation. A downgrade needs two.
    p.push([status({ session: 'alpha', state: 'free' })]);
    assert.equal(p.last().sessions[0].display, 'busy', 'one observation commits nothing');
    p.set_routes(snapshot_route([status({ session: 'alpha', state: 'free' })]));
    await p.timed_tick();
    assert.equal(p.polls(), before + 1, 'the tick after the push does not rest');
    assert.equal(p.last().sessions[0].display, 'done', 'latched while away, not lost on the return poll');
    await p.timed_tick();
    assert.equal(p.polls(), before + 2, 'and once more, for the new state to be seen twice');
    await p.timed_tick();
    assert.equal(p.polls(), before + 2, 'settled: rest');
});

test('a pushed wait is noticed behind a hidden page on the next tick, not the next heartbeat', async () => {
    const p = await settled_page([status({ session: 'alpha', state: 'busy' })]);
    p.env.hidden = true;
    const waiting = [status({ session: 'alpha', state: 'attention', message: 'help' })];
    p.push(waiting);
    assert.equal(p.last().sessions[0].display, 'attention', 'an upgrade shows at once: the tab title counts it');
    assert.deepEqual(p.notices.at(-1)?.attention, [], 'but the notice waits for the debounce');
    p.set_routes(snapshot_route(waiting));
    await p.timed_tick();
    assert.deepEqual(p.notices.at(-1)?.attention, [{ session: 'alpha', message: 'help' }]);
});

test('a hidden page keeps polling while a session is in its absence grace or the bridge is unreachable', async () => {
    const p = await settled_page([status({ session: 'alpha' }), status({ session: 'beta' })]);
    p.env.hidden = true;
    // One answer drops a session (a flaky `tmux ls`): it must be seen again, or stay gone, soon.
    p.push([status({ session: 'alpha' })]);
    const before = p.polls();
    await p.timed_tick();
    assert.equal(p.polls(), before + 1);
    assert.deepEqual(p.last().sessions.map((s) => s.session), ['alpha', 'beta'], 'the blink is corrected in one tick');
    // The stream still reads open, but the bridge is gone: the heartbeat finds out, and stays on it.
    p.set_routes({});
    await p.timed_tick(HIDDEN_HEARTBEAT_MS);
    assert.equal(p.last().reachable, false);
    const down = p.polls();
    await p.timed_tick();
    await p.timed_tick();
    assert.equal(p.polls(), down + 2);
});

test('a pass asked for by name never rests: it is how the page catches up when it is looked at again', async () => {
    const p = await settled_page([status({ session: 'alpha' })]);
    p.env.hidden = true;
    const before = p.polls();
    await p.ingestor.tick();
    assert.equal(p.polls(), before + 1);
});

test('an owner that never says it is hidden never rests', async () => {
    // A host's payload owner passes no `is_hidden`: its cadence is exactly what it was.
    const p = page([status({ session: 'alpha' })], false);
    p.ingestor.start_polling();
    await p.settle();
    p.open();
    await p.timed_tick();
    const before = p.polls();
    await p.timed_tick();
    await p.timed_tick();
    assert.equal(p.polls(), before + 2);
});

test('diagnostics are opt-in by capability and retain ended names only for incident lookup', async () => {
    const h = harness();
    const sessions = [status({ session: 'active' }), status({ session: 'old', live: false })];
    for (const [live, capture, mode] of [
        [true, true, 'both'], [true, false, 'live'], [false, true, 'capture'], [false, false, null],
        ['true', 1, null], [undefined, undefined, null],
    ] as const) {
        h.set_routes({ '/snapshot': { body: { sessions, session_inspector: live, incident_capture: capture } } });
        await h.ingestor.tick();
        assert.deepEqual(h.last().diagnostics, mode ? { mode, ended: capture ? ['old'] : [] } : undefined);
        assert.deepEqual(h.last().sessions.map(row => row.session), ['active']);
    }
    assert.equal(h.calls.some(path => path.startsWith('/diagnostics')), false);
});

test('the operator checklist carries only a valid revision through the snapshot', async () => {
    const h = harness();
    const valid = '123456789abcdef020261218';
    for (const for_you_rev of [valid, 'wrong', {}, undefined]) {
        h.set_routes({ '/snapshot': { body: { sessions: [], for_you_rev } } });
        await h.ingestor.tick();
        assert.equal(h.last().for_you_rev, for_you_rev === valid ? valid : undefined);
    }
});

// ── the `changed` hints: what they promise is `bridge/tldrack/events.py` `ChangeHints`'s, and the order of them all is
// `change-hints.test.ts`'s. Here: that the poll and the stream both feed them, and that neither is slowed. ──

const EPOCH = '0123456789abcdef';
const NEXT_EPOCH = 'fedcba9876543210';

/** A page whose bridge counts changes, and what it was told to read again. */
async function hinted_page(revs: Record<string, number> | null = {}) {
    const told: string[] = [];
    const bridge = { epoch: EPOCH, revs, sessions: [status({ session: 'alpha' })] };
    const body = () => ({ sessions: bridge.sessions, ...(bridge.revs ? { changes: { epoch: bridge.epoch, revs: bridge.revs } } : {}) });
    const p = page(bridge.sessions, true, { on_changed: (domain) => told.push(domain) });
    p.set_routes({ '/snapshot': () => ({ body: body() }) });
    p.ingestor.start_polling();
    await p.settle();
    p.open();
    p.frame('snapshot', JSON.stringify(body()));
    await p.timed_tick();
    told.splice(0);
    return {
        ...p,
        bridge,
        took: () => told.splice(0),
        first_frame: () => p.frame('snapshot', JSON.stringify(body())),
        hint: (domain: string, rev: number, epoch = bridge.epoch) => p.frame('changed', JSON.stringify({ domain, epoch, rev })),
    };
}

test('a hint names its domain at once, and polls nothing by itself', async () => {
    const p = await hinted_page({ plans: 0 });
    const before = p.polls();
    p.hint('plans', 1);
    p.hint('plans', 1);
    await p.settle();
    assert.deepEqual(p.took(), ['plans']);
    assert.equal(p.polls(), before, 'and the poll of the rack keeps its own beat');
    await p.timed_tick();
    assert.equal(p.polls(), before + 1);
});

test('a last hint that never came is found by the next poll', async () => {
    const p = await hinted_page({ plans: 0 });
    p.bridge.revs = { plans: 1 };
    await p.timed_tick();
    assert.deepEqual(p.took(), ['plans']);
    await p.timed_tick();
    assert.deepEqual(p.took(), []);
});

test('a hidden page finds it by its heartbeat, and at once when it is looked at again', async () => {
    const p = await hinted_page({ plans: 0 });
    p.env.hidden = true;
    p.bridge.revs = { plans: 1 };
    await p.timed_tick();
    assert.deepEqual(p.took(), [], 'it rests');
    await p.timed_tick(HIDDEN_HEARTBEAT_MS);
    assert.deepEqual(p.took(), ['plans']);
    p.bridge.revs = { plans: 2 };
    await p.ingestor.tick(); // what the page's owner does on its return
    assert.deepEqual(p.took(), ['plans']);
});

test('a stream that comes back catches up with its first frame, not a poll later', async () => {
    const p = await hinted_page({ plans: 0 });
    p.drop();
    p.bridge.revs = { plans: 3 };
    p.open();
    p.first_frame();
    assert.deepEqual(p.took(), ['plans', 'lead', 'worktree', 'playbooks']);
});

test('a bridge that restarted, and one that fails to answer: the first is a read of everything, the second of nothing', async () => {
    const p = await hinted_page({ plans: 7 });
    p.set_routes({});
    await p.timed_tick();
    assert.equal(p.last().reachable, false);
    assert.deepEqual(p.took(), []);
    p.set_routes({ '/snapshot': { body: { sessions: [], changes: { epoch: NEXT_EPOCH, revs: { plans: 0 } } } } });
    await p.timed_tick();
    assert.deepEqual(p.took(), ['plans', 'lead', 'worktree', 'playbooks']);
});

test('a poll asked before a restart and answered after it does not bring the last life back', async () => {
    const p = await hinted_page({ plans: 7 });
    let answer = (_body: unknown): void => {};
    p.set_routes({ '/snapshot': { body: new Promise((resolve) => (answer = resolve)) } });
    const polled = p.ingestor.tick();
    // The bridge restarts meanwhile, and the stream's first frame says so.
    p.bridge.epoch = NEXT_EPOCH;
    p.bridge.revs = { plans: 0 };
    p.drop();
    p.open();
    p.first_frame();
    assert.deepEqual(p.took(), ['plans', 'lead', 'worktree', 'playbooks'], 'the restart itself is one read of each');
    answer({ sessions: [], changes: { epoch: EPOCH, revs: { plans: 8 } } });
    await polled;
    assert.deepEqual(p.took(), [], 'the late answer is of the life before');
    p.set_routes({ '/snapshot': { body: { sessions: [], changes: { epoch: NEXT_EPOCH, revs: { plans: 0 } } } } });
    await p.timed_tick();
    assert.deepEqual(p.took(), [], 'so the next count of this life is no second restart');
    p.hint('plans', 1);
    assert.deepEqual(p.took(), ['plans'], 'and its first change is news');
});

test('a bridge without hints is polled as ever, and its snapshot, activity and command frames are what they were', async () => {
    const p = await hinted_page(null);
    const before = p.polls();
    await p.timed_tick();
    await p.timed_tick();
    assert.equal(p.polls(), before + 2);
    assert.deepEqual(p.took(), []);
});

test('hints leave the other events as they were, and a name nobody knows changes nothing', async () => {
    const heard: unknown[] = [];
    const p = page([status({ session: 'alpha' })], true, {
        on_activity: (entries) => heard.push(entries.map((entry) => entry.session)),
        on_command: (command) => heard.push(command),
    });
    p.ingestor.start_stream();
    p.open();
    const before = p.snapshots.length;
    for (const data of ['', 'not json', '[]', '{"domain":"tides"}', `{"domain":"plans","epoch":"${EPOCH}","rev":1}`]) p.frame('changed', data);
    p.frame('tide', '{}');
    assert.deepEqual([heard, p.snapshots.length], [[], before]);
    p.push([status({ session: 'beta' })]);
    p.frame('activity', JSON.stringify({ ts: 5, session: 'beta', from_state: 'busy', to_state: 'free' }));
    p.frame('command', JSON.stringify({ action: 'focus_session', session: 'beta', target: 'rack' }));
    assert.deepEqual(p.last().sessions.map((row) => row.session), ['beta']);
    assert.deepEqual(heard, [['beta'], { action: 'focus_session', session: 'beta', target: 'rack' }]);
});

test('hints stop with the stream\'s switch, and the poll still finds what they were about', async () => {
    const p = await hinted_page({ plans: 0 });
    p.flags.sse_enabled = false;
    p.hint('plans', 1);
    assert.deepEqual(p.took(), []);
    p.bridge.revs = { plans: 1 };
    await p.timed_tick();
    assert.deepEqual(p.took(), ['plans']);
});

test('a stream the bridge refused (503: all its slots are taken) is asked for again, a minute later and not sooner', async () => {
    let opened = 0;
    const streams: { onerror: (() => void) | null; readyState: number }[] = [];
    const p = page([status({ session: 'alpha' })], true, {
        event_source: () => {
            opened += 1;
            const stream = { onopen: null, onerror: null, readyState: 0, addEventListener() {}, close() {} };
            streams.push(stream);
            return stream as unknown as EventSource;
        },
    });
    p.ingestor.start_polling();
    await p.settle();
    // A broken connection: the browser is trying again by itself.
    streams[0]!.onerror?.();
    await p.timed_tick(STREAM_REOPEN_MS);
    assert.equal(opened, 1);
    // An answer that is no stream: it never will.
    streams[0]!.readyState = 2;
    streams[0]!.onerror?.();
    const before = p.polls();
    await p.timed_tick();
    assert.equal(opened, 1);
    assert.equal(p.polls(), before + 1, 'the poll carries the page meanwhile');
    await p.timed_tick(STREAM_REOPEN_MS);
    assert.equal(opened, 2);
    p.ingestor.stop();
    await p.timed_tick(STREAM_REOPEN_MS);
    assert.equal(opened, 2);
});

test('reaugment puts a pending row into the last answer and takes it back, with no request and no tracker step', async () => {
    let pending: string | null = null;
    const { ingestor, calls, snapshots } = harness({
        routes: { '/snapshot': { body: { sessions: [status({ session: 'b' })] } } },
        deps: { augment_sessions: (rows) => (pending ? [...rows, status({ session: pending, state: 'unknown' })] : rows) },
    });
    const shown = (): string[] => ingestor.last_snapshot()!.sessions.map((row) => row.session);
    ingestor.reaugment(); // before the first answer: nothing to put a row into
    assert.equal(ingestor.last_snapshot(), null);
    await ingestor.tick();
    const before = structuredClone(ingestor.trackers());
    const answered = calls.length;

    pending = 'a';
    ingestor.reaugment();
    ingestor.reaugment();
    assert.deepEqual(shown(), ['a', 'b']);
    assert.equal(ingestor.last_snapshot()!.sessions[0]!.display, 'unknown');
    assert.deepEqual(ingestor.known_sessions().sort(), ['a', 'b'], 'the name is not handed out twice');

    pending = null;
    ingestor.reaugment();
    assert.deepEqual(shown(), ['b']);
    assert.deepEqual(ingestor.trackers(), before);
    assert.equal(calls.length, answered);
    assert.equal(snapshots.length, 1);
});

test('refresh asks at once when no pass is on its way, and once more after one that is, however many asked', async () => {
    const h = harness();
    const settle = (): Promise<void> => new Promise((resolve) => setImmediate(resolve));
    const waiting: (() => void)[] = [];
    let names = ['alpha'];
    h.set_routes({ '/snapshot': () => {
        const body = { sessions: names.map((session) => status({ session })) }; // what is so when it is asked
        return { body: new Promise((resolve) => waiting.push(() => resolve(body))) };
    } });
    const asked = (): number => h.calls.filter((path) => path === '/snapshot').length;
    h.ingestor.refresh();
    names = ['alpha', 'beta'];
    void h.ingestor.tick(); // a plain tick is met by the pass that is out
    for (let turn = 0; turn < 3; turn += 1) h.ingestor.refresh();
    assert.equal(asked(), 1, 'one at a time');
    waiting.shift()!();
    await settle();
    assert.deepEqual([asked(), h.last().sessions.length], [2, 1]);
    waiting.shift()!();
    await settle();
    assert.deepEqual([asked(), h.last().sessions.length], [2, 2], 'and nothing is owed after that');
    h.ingestor.refresh();
    h.ingestor.refresh();
    h.ingestor.stop();
    waiting.shift()!();
    await settle();
    assert.equal(asked(), 3, 'a stopped page owes nothing');
});

// ── a turn's end is asked about again before the next poll (`TURN_END_CONFIRM_MS`) ─────

const alpha_is = (state: SessionStatus['state'], more: Partial<SessionStatus> = {}): SessionStatus[] => [status({ session: 'alpha', state, ...more })];

/** A page whose `alpha` works, and whose bridge can be told what it answers and pushes from now on. */
async function working_page() {
    const p = await settled_page(alpha_is('busy'));
    return {
        ...p,
        display: () => p.last().sessions[0]!.display,
        /** A hook: the bridge holds `state` and pushes it. */
        hook: (state: SessionStatus['state']) => {
            p.set_routes(snapshot_route(alpha_is(state)));
            p.push(alpha_is(state));
        },
    };
}

test('a finish is confirmed by a read of its own, half a second after the push and not at the next poll', async () => {
    const p = await working_page();
    const before = p.polls();
    p.hook('free');
    assert.equal(p.display(), 'busy', 'one observation still commits nothing');
    await p.wait(TURN_END_CONFIRM_MS - 1);
    assert.equal(p.polls(), before);
    assert.equal(p.display(), 'busy');
    await p.wait(1);
    assert.equal(p.display(), 'done');
    assert.equal(p.polls(), before + 1, 'one read');
    assert.equal(p.planned(), 0, 'and no other is planned');
});

test('a queued prompt that begins at once never shows a finish, and no read is left over', async () => {
    const p = await working_page();
    const before = p.polls();
    const shown = p.snapshots.length;
    p.hook('free');
    await p.wait(200);
    p.hook('busy');
    assert.equal(p.planned(), 0);
    await p.wait(TURN_END_CONFIRM_MS * 4);
    assert.equal(p.polls(), before);
    assert.deepEqual([...new Set(p.snapshots.slice(shown).map((one) => one.sessions[0]!.display))], ['busy']);
});

test('the read asks the bridge: an agent that works again by then stays working, though its push was lost', async () => {
    const p = await working_page();
    p.hook('free');
    p.set_routes(snapshot_route(alpha_is('busy')));
    await p.wait(TURN_END_CONFIRM_MS);
    assert.equal(p.display(), 'busy');
    assert.equal(p.planned(), 0);
});

test('a push that confirms the finish first takes the place of the read', async () => {
    const p = await working_page();
    const before = p.polls();
    p.hook('free');
    await p.wait(100);
    p.hook('free');
    assert.equal(p.display(), 'done');
    await p.wait(TURN_END_CONFIRM_MS);
    assert.equal(p.polls(), before);
});

test('each finish gets its whole wait: a second agent that ends meanwhile is not confirmed on the first one\'s time', async () => {
    const both = (alpha: SessionStatus['state'], beta: SessionStatus['state']) => [status({ session: 'alpha', state: alpha }), status({ session: 'beta', state: beta })];
    const p = await settled_page(both('busy', 'busy'));
    const displays = () => p.last().sessions.map((row) => row.display);
    p.push(both('free', 'busy'));
    await p.wait(TURN_END_CONFIRM_MS - 100);
    p.push(both('free', 'free'));
    assert.deepEqual(displays(), ['done', 'busy'], 'the push is the second word on alpha and the first on beta');
    p.set_routes(snapshot_route(both('free', 'free')));
    await p.wait(100);
    assert.deepEqual(displays(), ['done', 'busy']);
    await p.wait(TURN_END_CONFIRM_MS - 100);
    assert.deepEqual(displays(), ['done', 'done']);
});

test('a poll asked before the finish is dropped, and the read is asked after it', async () => {
    const p = await page_with_a_late_answer(() => ({ sessions: alpha_is('busy') }));
    p.push(alpha_is('free'));
    const before = p.polls();
    await p.wait(TURN_END_CONFIRM_MS);
    assert.equal(p.polls(), before, 'one read at a time');
    assert.equal(p.planned(), 1, 'so it waits again');
    p.set_routes(snapshot_route(alpha_is('free')));
    await p.release();
    assert.equal(p.last().sessions[0]!.display, 'busy', 'the older answer settles nothing');
    await p.wait(TURN_END_CONFIRM_MS);
    assert.equal(p.last().sessions[0]!.display, 'done');
});

test('busy, free and attention in quick turns end on the last one, with one notice and no finish shown between', async () => {
    for (const last of ['attention', 'free', 'busy'] as const) {
        const p = await working_page();
        const shown = p.snapshots.length;
        for (const state of ['free', 'busy', 'attention', 'busy', 'free', 'attention', 'free', last] as const) {
            p.hook(state);
            await p.wait(60);
        }
        const between = p.snapshots.slice(shown, -1).map((one) => one.sessions[0]!.display);
        assert.equal(between.includes('done') || between.includes('free'), false, `a finish was shown on the way to ${last}: ${between.join(' ')}`);
        await p.wait(TURN_END_CONFIRM_MS);
        await p.timed_tick();
        await p.timed_tick();
        assert.equal(p.display(), last === 'free' ? 'done' : last);
        assert.deepEqual(p.notices.at(-1)?.attention.map((one) => one.session), last === 'attention' ? ['alpha'] : []);
        assert.equal(p.planned(), 0);
    }
});

test('a wait that began while the stream was gone is there after the reconnect, and the finish before it is not', async () => {
    const p = await working_page();
    p.hook('free');
    p.drop();
    p.set_routes(snapshot_route(alpha_is('attention', { message: 'help' })));
    await p.wait(TURN_END_CONFIRM_MS);
    assert.equal(p.display(), 'attention');
    p.open();
    p.push(alpha_is('attention', { message: 'help' }));
    assert.equal(p.display(), 'attention');
    assert.deepEqual(p.notices.at(-1)?.attention, [{ session: 'alpha', message: 'help' }]);
});

test('nothing but a turn\'s end is asked about early', async () => {
    const p = await working_page();
    // The agent works on after a question, a session blinks out of `tmux ls`, a bridge has nothing on it.
    p.push(alpha_is('attention'));
    p.push(alpha_is('busy'));
    assert.equal(p.planned(), 0, 'attention to busy');
    p.push([]);
    assert.equal(p.planned(), 0, 'a session that is missing');
    p.push(alpha_is('unknown', { title: '✳ idle' }));
    assert.equal(p.planned(), 0, 'a finish guessed from the title');
    p.push(alpha_is('background'));
    assert.equal(p.planned(), 1, 'the turn is over and its jobs run');
    const tracker = { ...new_tracker(), committed: 'busy' as const, downgrade_candidate: 'free' as const, downgrade_polls: 1 };
    assert.equal(turn_end_unconfirmed(tracker, 'free'), true);
    assert.equal(turn_end_unconfirmed(tracker, 'unknown'), false);
});

test('a pass that refresh asked for never confirms a finish: not after a push, not after the pass before it', async () => {
    for (const first of ['push', 'pass'] as const) {
        const p = await working_page();
        const before = p.polls();
        if (first === 'push') p.hook('free');
        else {
            p.set_routes(snapshot_route(alpha_is('free')));
            void p.ingestor.tick(); // the first word on the finish
        }
        p.ingestor.refresh(); // behind that pass, or right after the push
        await p.settle();
        assert.equal(p.polls(), before + (first === 'push' ? 1 : 2));
        assert.equal(p.display(), 'busy', first);
        assert.equal(p.planned(), 1, 'the read that confirms it still stands');
        await p.wait(TURN_END_CONFIRM_MS - 1);
        p.ingestor.refresh();
        await p.settle();
        assert.equal(p.display(), 'busy', 'at its own time, which no refresh puts off or brings forward');
        await p.wait(1);
        assert.equal(p.display(), 'done', first);
        assert.equal(p.planned(), 0);
    }
});

test('such a pass still brings news: a finish it is the first to see, and an agent that works again', async () => {
    const p = await working_page();
    p.set_routes(snapshot_route(alpha_is('free')));
    p.ingestor.refresh();
    await p.settle();
    assert.deepEqual([p.display(), p.planned()], ['busy', 1]);
    p.set_routes(snapshot_route(alpha_is('busy')));
    p.ingestor.refresh();
    await p.settle();
    assert.equal(p.planned(), 0);
    await p.wait(TURN_END_CONFIRM_MS);
    await p.timed_tick();
    assert.equal(p.display(), 'busy');
});

test('nor is it the second word on a notice, or a step of the grace of a missing session', async () => {
    const p = await working_page();
    p.hook('attention');
    for (let turn = 0; turn < 3; turn += 1) {
        p.ingestor.refresh();
        await p.settle();
    }
    assert.deepEqual(p.notices.at(-1)!.attention, []);
    await p.timed_tick();
    assert.equal(p.notices.at(-1)!.attention.length, 1);
    p.set_routes(snapshot_route([]));
    await p.timed_tick();
    for (let turn = 0; turn < 3; turn += 1) {
        p.ingestor.refresh();
        await p.settle();
    }
    assert.equal(p.ingestor.trackers().has('alpha'), true);
    await p.timed_tick();
    await p.timed_tick();
    assert.equal(p.ingestor.trackers().has('alpha'), false);
});

test('an owner that did not ask for it gets no read: its finish waits for the poll', async () => {
    const p = page(alpha_is('busy'), true, { confirm_turn_ends: undefined });
    p.ingestor.start_polling();
    await p.settle();
    p.set_routes(snapshot_route(alpha_is('free')));
    p.push(alpha_is('free'));
    assert.equal(p.planned(), 0);
    await p.timed_tick();
    assert.equal(p.last().sessions[0]!.display, 'done');
});

test('no read is planned behind a hidden page, without the poll, or once the page is closed', async () => {
    const hidden = await working_page();
    hidden.env.hidden = true;
    hidden.hook('free');
    assert.equal(hidden.planned(), 0, 'the timer\'s next tick does it');

    const stream_only = page(alpha_is('busy'));
    stream_only.ingestor.start_stream();
    stream_only.push(alpha_is('busy'));
    stream_only.push(alpha_is('free'));
    assert.equal(stream_only.planned(), 0);

    for (const end of ['stop', 'stop_polling'] as const) {
        const p = await working_page();
        p.hook('free');
        assert.equal(p.planned(), 1);
        p.ingestor[end]();
        assert.equal(p.planned(), 0, end);
    }
});

test('it vouches for a domain while the bridge counts it and the poll that reads the counts runs and is answered', async () => {
    const p = await hinted_page({ plans: 0 });
    const vouched = () => [p.ingestor.vouches('plans'), p.ingestor.vouches('lead')];
    assert.deepEqual(vouched(), [true, false]);
    p.drop();
    assert.deepEqual(vouched(), [true, false], 'the poll finds what a broken stream lost');
    p.set_routes({ '/snapshot': () => ({ status: 503 }) });
    await p.timed_tick();
    assert.deepEqual(vouched(), [false, false]);
    p.set_routes({ '/snapshot': () => ({ body: { sessions: [], changes: { epoch: EPOCH, revs: { plans: 0 } } } }) });
    await p.timed_tick();
    assert.deepEqual(vouched(), [true, false]);
    p.ingestor.stop_polling();
    assert.deepEqual(vouched(), [false, false], 'nobody reads the counts');
});
