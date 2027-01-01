/**
 * The HTTP rack transport: the page talks to a bridge directly and assembles `RackPayload`
 * itself. It is what `index.html` runs on, against the origin that served it, and what a phone
 * runs on against another machine (`rack-remote.ts` owns which bridge).
 *
 * `create_iframe_transport` talks to a host over `window.parent`, and `create_bus_transport`
 * to a host's main window over a `BroadcastChannel`. Both assume something else polls the
 * rack. Here nothing else does. `AgentRackComponent` is unchanged and unaware, which is the
 * whole point of the seam.
 *
 * ONE NOTIFICATION WRITER PER ORIGIN PER BRIDGE PORT
 *
 * A notification tag is scoped by bridge port, not by window. Two documents on one origin that
 * both raised rack notices would overwrite and retract each other's banners forever. So this
 * transport raises none: it shares the ingestion core (`rack-ingestor.ts`, `rack-view.ts`),
 * and the ingestor raises a notice only when it is handed an `on_notice`. This file hands it
 * none, and must not start to. A page that wants banners is a different feature: it would need
 * one owner per origin, chosen on purpose.
 */
import { is_valid_session_name } from '../engine/terminal/session-name.ts';
import { next_session_name } from '../engine/terminal/multi-terminal-layout.ts';
import { create_rack_metric_delivery } from './metrics-delivery.ts';
import { create_next_step_delivery } from './next-step-client.ts';
import { create_rack_ingestor } from '../engine/terminal/rack-ingestor.ts';
import type { ChangeDomain } from '@tldrack/schemas/rack-events.ts';
import {
    adopt_focus,
    attach_only_sessions,
    build_rack_payload,
    cleaning_sessions,
    live_sessions,
    worktree_button_view,
    worktree_for_session,
    type WorktreeRow,
} from '../engine/terminal/rack-view.ts';
import { create_rename_tracker } from '../engine/terminal/rename-tracker.ts';
import { is_live, type PortSnapshot } from '../engine/terminal/terminal-status-logic.ts';
import { MULTI_TERMINAL_FLAGS } from '../config/multi-terminal-flags.ts';
import { TERMINAL_STATUS_FLAGS } from '../config/terminal-status-flags.ts';
import { augment_rack_sessions } from './rack-ingest.ts';
import { create_launch_notice, launch_new } from './spawn-client.ts';
import {
    clean_up_worktree,
    base_url_for,
    cleanup_notice,
    cleanup_request,
    create_island_focus,
    create_notice,
    control_task_group,
    create_worktree,
    create_worktree_poller,
    open_pr,
    parse_create_request,
} from './worktree-client.ts';
import { create_dev_services_poller } from './dev-services-client.ts';
import {
    create_devices_history_poller,
    create_devices_poller,
    create_devices_vitals_poller,
    CLOUD_REFUSAL_MS,
    handle_cloud_action,
    read_devices_open,
    write_devices_open,
    type CloudActionDeps,
} from './devices-client.ts';
import type { CloudRefusal } from '../engine/terminal/cloud-readout.ts';
import type { DevicesState } from '../engine/terminal/device-readout.ts';
import type { ReviewOwner } from './review-client.ts';
import type { ReviewCountsOwner } from './review-counts.ts';
import type { SettingsRequestsOwner } from './settings-requests-client.ts';
import type { VotesOwner } from './votes-client.ts';
import { has_unread_answer, open_work_answer, read_answer } from './open-work-client.ts';
import { parse_star_value, set_star } from './star-client.ts';
import { parse_pause_value, set_pause } from './pause-client.ts';
import { create_missions_poller, parse_mission_request, post_mission } from './missions-client.ts';
import { create_closed_list } from './closed-client.ts';
import { watch_page_return } from './page-return.ts';
import { create_chat_search } from './chat-search.ts';
import { create_repo_owner } from './repo-owner.ts';
import { create_asked_session } from './asked-session.ts';
import { addressed_session, clear_addressed_session, follow_focus, watch_address, type AskedAddress } from './rack-focus.ts';
import { create_lead_poller, handle_lead_action, type LeadActionDeps } from './lead-client.ts';
import { followed_by_live, followed_key, handle_plan_action } from './plan-client.ts';
import { create_plans_poller } from './plan-poller.ts';
import { mounted_plugin_fetch } from './plugin-poller.ts';
import { create_repeat_gate } from './repeat-gate.ts';
import { is_service_session } from '../engine/terminal/service-sessions.ts';
import type { RemoteConfig } from './rack-remote.ts';
import type { RackPayload, RackTransport } from './rack-transport.ts';
import {
    classify_access_notice,
    is_loopback_url,
    local_access_state,
    local_fetch,
    local_network_permission,
    unlock_local_access,
} from '../engine/terminal/local-network-gate.ts';

/** A phone on cellular is slower than loopback, but a timeout longer than the poll interval
 *  just queues requests. */
const FETCH_TIMEOUT_MS = 2500;

export interface RemoteRackTransport extends RackTransport {
    /** Stop every timer and close the SSE stream. The window calls this on
     *  unmount; `subscribe`'s unsubscribe only detaches one listener. */
    dispose: () => void;
    /** Force a refresh — used after an action so the UI does not wait a poll. */
    refresh: () => void;
}

/** What the window does with the terminal's place. */
export interface RackPane {
    visible: () => boolean;
    reveal: () => void;
    /** `reveal`, past whatever else covers the terminal: an address asked for a session in a page that was already open. */
    arrive?: () => void;
}

/**
 * @param config Validated origins. **Must** have come from
 *   `rack-remote.ts::normalize_remote_origin` — nothing here re-checks them,
 *   and this module both fetches from and frames whatever it is handed.
 */
export function create_http_transport(config: RemoteConfig, pane?: RackPane): RemoteRackTransport {
    const watching = () => !document.hidden && (pane?.visible() ?? true);
    const listeners = new Set<(payload: RackPayload) => void>();

    /** Which session the live pane shows. Owned HERE: this document is the pane's owner. */
    let focused: string | null = null;
    // A reload belongs to this tab. A fresh tab takes the last choice on this bridge.
    // Keep the name through empty polls even when the browser blocks storage.
    const focus_key = 'tldrack:rack-focus:' + config.bridge_origin;
    const focus_stores = ['sessionStorage', 'localStorage'] as const;
    let last_focus: string | null = null;
    let restored: string | null = null;

    /** The session the address asks for. It outranks the saved one, and while it is held no other is adopted: `asked-session.ts`. */
    const asked = create_asked_session();
    const opened_at = addressed_session(window.location?.hash ?? '');
    if (opened_at) asked.ask(opened_at);

    function saved_focus(): string | null {
        for (const store of focus_stores) {
            try {
                const name = window[store].getItem(focus_key);
                if (name && is_valid_session_name(name)) return name;
            } catch {
                /* Storage blocked. */
            }
        }
        return null;
    }

    /** Sessions whose `POST /open-work/read` is in flight, so a burst of snapshots posts once. */
    const reading = new Set<string>();
    /**
     * A `+ NEW` name the bridge has not caught up with yet.
     *
     * `?arg=<name>` under ttyd's `-a` creates the tmux session, but only once the
     * iframe has loaded and its socket has connected — so for at least one poll
     * the snapshot has no such row. Without this, the `on_snapshot` re-adopt
     * ("focus a live session") would immediately yank focus back to some other
     * session and the new one would never be created at all.
     *
     * Fed to the ingestor as `augment_sessions`, so the pending name reaches
     * `known_sessions()` too and `+ NEW` cannot hand it out twice.
     *
     * On loopback the race is mostly won; over a tailnet it would be lost, and
     * `create()` ticks straight away besides.
     */
    let pending_new: string | null = null;
    /** The launch profile behind `pending_new`, so its optimistic row is already attach-only
     *  (`rack-ingest.ts` `optimistic_row` owns why). */
    let pending_profile: string | null = null;
    /** The name `POST /spawn` is still building. A row click on it is IGNORED: the pane would
     *  navigate to a bare `?arg=`, and ttyd's attach-or-create would win the race for the name
     *  (`spawn-client.ts` owns the ordering note). */
    let spawning: string | null = null;
    let disposed = false;
    const launch_notice = create_launch_notice(() => emit());
    /** Keeps focus on a session renamed from here — owned by `rename-tracker.ts`. */
    const renames = create_rename_tracker();

    function url(path: string): string {
        return `${config.bridge_origin}${path}`;
    }
    const record_metric = create_rack_metric_delivery(url);
    /** Every plugin client's fetch: a plugin is asked only while `/snapshot` lists it (`mounted_plugin_fetch`). */
    const plugin_fetch = mounted_plugin_fetch(local_fetch, () => ingestor.last_snapshot()?.plugins);
    /** `/snapshot`'s `plugins` at the last snapshot, joined: a change reads the plugin pollers at once. */
    let plugins_key = '';
    const report_next_step = create_next_step_delivery(url);

    /**
     * May the worktree TIMER poll? Not while the page is hidden: what it reads is mostly drawn
     * (`worktree-client.ts` `create_worktree_poller` owns the cost). Two things read that state
     * WITHOUT drawing it, and each keeps what it needs:
     *
     *   - a 🏝 launch waiting to land (`island_focus`) reads create progress, and gives up after
     *     `ISLAND_FOCUS_TIMEOUT_MS`. Resting would turn "the operator looked away while it built"
     *     into "the launch never took focus". So the timer runs while one is armed.
     *   - the attach-only set (`build_payload` `attach_only`) is what keeps the pane from
     *     re-creating a dead worktree session in the bridge's start directory. A session that
     *     appears while the timer rests is not in it yet, so `on_snapshot` reads once whenever the
     *     live sessions change: by event, off the stream that already delivered them.
     *
     * Coming back reads at once (`watch_page_return`, below), so no row on screen is a rest old.
     */
    const worktree_timer_wanted = (): boolean => !document.hidden || island_focus.armed();
    /** `live_sessions` of the last snapshot, joined: the change `worktree_timer_wanted` names. */
    let live_key = '';

    /** Worktree state. Absent plugin → `null` state → no `worktrees` key on the
     *  payload → no worktree UI at all. */
    const worktrees = create_worktree_poller({
        base_url: url,
        fetch_impl: plugin_fetch,
        poll_interval_ms: MULTI_TERMINAL_FLAGS.worktree_poll_ms,
        on_change: () => {
            land_island_focus();
            // Built, and the bridge's last answer is from before that: ask, or the pane waits for the next poll.
            if (island_focus.ready(worktrees.state())) void ingestor.tick();
            emit();
        },
        wanted: worktree_timer_wanted,
    });

    /** A 🏝 launch waiting for its session — `worktree-client.ts::create_island_focus`. */
    const island_focus = create_island_focus();
    /** The live rows the bridge itself listed last, without the optimistic ones: `create_island_focus` owns why. */
    let listed: string[] = [];

    function land_island_focus(): void {
        const session = island_focus.take(worktrees.state(), listed, Date.now());
        if (session !== null) focused = session;
    }

    /** A `worktree` hint. A waiting launch lands on two answers, `/state` and `/snapshot`, so both are asked at once. */
    async function refresh_worktrees(): Promise<void> {
        if (island_focus.armed()) ingestor.refresh();
        await worktrees.refresh();
    }

    /** dev-services state for the `svc-*` readout; idle while no such row. */
    const dev_services = create_dev_services_poller({
        base_url: url,
        fetch_impl: plugin_fetch,
        on_change: () => emit(),
        wanted: () => (ingestor.last_snapshot()?.sessions ?? []).some((row) => is_service_session(row.session)),
    });

    /** The DEVICES section; open/closed is this device's own (`devices-client.ts`). */
    let devices_open = read_devices_open();
    const devices = create_devices_poller({
        base_url: url,
        fetch_impl: plugin_fetch,
        on_change: () => emit(),
        wanted: () => devices_open && !document.hidden,
    });
    /** The press the bridge last refused, on its row for a while: `devices-client.ts`. */
    let cloud_refused: CloudRefusal | null = null;
    let cloud_refused_timer: ReturnType<typeof setTimeout> | undefined;
    function show_refusal(refusal: CloudRefusal | null): void {
        clearTimeout(cloud_refused_timer);
        if (disposed) return;
        cloud_refused = refusal;
        if (refusal) cloud_refused_timer = setTimeout(() => show_refusal(null), CLOUD_REFUSAL_MS);
        emit();
    }
    function devices_drawn(): DevicesState | undefined {
        const state = devices.state();
        if (!state) return undefined;
        return cloud_refused ? { ...state, cloud_refused } : state;
    }
    const cloud_deps: CloudActionDeps = {
        base_url: url,
        show_refusal,
        refresh_devices: () => void devices.refresh(),
        fetch_impl: plugin_fetch,
    };
    /** The slow readings alone, while the section is closed: owned by `devices-client.ts` — see the note there. */
    const devices_vitals = create_devices_vitals_poller({
        base_url: url,
        fetch_impl: plugin_fetch,
        on_change: () => emit(),
        wanted: () => !devices_open && !document.hidden,
    });
    /** The day's graphs, for the office, open or closed: owned by `devices-client.ts` — see the note there. */
    const devices_history = create_devices_history_poller({
        base_url: url,
        fetch_impl: plugin_fetch,
        on_change: () => emit(),
        wanted: () => !document.hidden,
    });
    /** What waits for the operator. Loaded off the first paint: owned by
     *  `review-counts.ts` — see the note there. */
    let review_counts: ReviewCountsOwner | null = null;
    /** The reviews that the rows draw, the same way: owned by `review-client.ts` — see the note there. */
    let reviews: ReviewOwner | null = null;
    /** The votes' switches in the header, the same way: owned by `votes-client.ts` — see the note there. */
    let votes: VotesOwner | null = null;
    /** What agents ask to change in the settings, the same way: owned by `settings-requests-client.ts` — see the note there. */
    let settings_requests: SettingsRequestsOwner | null = null;
    const open_settings_requests = (snapshot: PortSnapshot): string[] => (snapshot.settings_requests ?? []).map(({ id }) => id);
    /** The bridge process that answered last: a new one holds no report of this browser's settings. */
    let bridge_process = '';
    const missions = create_missions_poller({
        base_url: url,
        on_change: () => emit(),
        wanted: () => !document.hidden,
    });
    /** Every LEAD run (`lead-client.ts`). */
    const lead = create_lead_poller({
        base_url: url,
        on_change: () => emit(),
        wanted: () => !document.hidden,
    });
    /** The plans the bridge mirrors, and whole those that the live rows follow (`plan-poller.ts`). */
    const plans = create_plans_poller({
        base_url: url,
        on_change: () => emit(),
        wanted: () => !disposed && !document.hidden,
        told_of_changes: () => ingestor.vouches('plans'),
        opened: (held) => {
            const row = ingestor.last_snapshot()?.sessions.find(({ session }) => session === focused);
            return row ? followed_key(held, lead.state(), row) : null;
        },
        followed: (held) => {
            const snapshot = ingestor.last_snapshot();
            // Without the bridge's word on the rows nobody is known to have stopped following.
            return snapshot?.reachable ? followed_by_live(held, lead.state(), snapshot.sessions) : null;
        },
    });
    /** Nothing here reads the playbooks. The board does while one is open, so the hint is handed on (`RackPayload.playbooks_heard`). */
    let playbooks_heard = 0;
    /** Who reads each domain of the bridge's `changed` hints (`change-hints.ts`). */
    const hinted: Partial<Record<ChangeDomain, { refresh: () => Promise<void> }>> = {
        lead,
        plans,
        worktree: { refresh: refresh_worktrees },
    };
    /** The search box's chat half: asked here, debounced, carried back on the payload (`chat-search.ts`). */
    const chat_search = create_chat_search({ base_url: url, on_change: () => emit() });
    /** The ↺ list: closes and reboot restores. Read only when opened or when a snapshot count moves (`closed-client.ts`). */
    const closed_list = create_closed_list({
        base_url: url,
        on_change: () => emit(),
        // `POST /reopen` answers after tmux does, so this is `+ NEW`'s `on_spawned` with the pending
        // row set first: the pane's first URL is then already the profiled `attach:` form, not one
        // the next poll would change and reload.
        on_reopened: (session, profile) => {
            island_focus.cancel();
            pending_new = session;
            pending_profile = profile;
            focused = session;
            emit();
            void ingestor.tick();
        },
        on_failure: (message) => launch_notice.show(message),
        // RESTORE ALL: no one session to focus; the next poll lists them all.
        on_restored: () => void ingestor.tick(),
    });
    /** The REPO view: holds the harbor poller only while the view is open (`repo-owner.ts`). */
    const repo_owner = create_repo_owner({
        base_url: url,
        fetch_impl: plugin_fetch,
        sessions: () => ingestor.last_snapshot()?.sessions ?? [],
        on_change: () => emit(),
    });
    /** Each takes its own session-less actions and declines the rest (`handle_action` → false). */
    const session_less_owners = [closed_list, chat_search, repo_owner];

    function build_payload(): RackPayload {
        const rows = ingestor.last_snapshot()?.sessions ?? [];
        const worktree_state = worktrees.state();
        const attach_only = attach_only_sessions(rows, worktree_state?.worktree_paths ?? []);
        // A restored pane must never recreate a session that exits after the snapshot.
        if (restored) attach_only.add(restored);
        return build_rack_payload({
            rows,
            focused,
            asked: asked.view(),
            reachable: ingestor.last_snapshot()?.reachable ?? false,
            max_sessions: MULTI_TERMINAL_FLAGS.scroll_max_sessions,
            // The port the bridge says its ttyd holds. The page frames `config.ttyd_origin`, and on
            // loopback corrects its port from this (`rack-remote.ts` `resolved_ttyd_origin`).
            ttyd_port: ingestor.last_snapshot()?.bridge?.port,
            //
            // `attached` is NEVER false here. It means "something is registered
            // to service actions", which for a bus satellite is a statement about the
            // main window. On this path the BRIDGE services every action directly, so the
            // rack is never frozen — and `AgentRackComponent.send()` hard-returns
            // while frozen, which would silently disable every button.
            attached: true,
            // Undefined when no plugin answered, which is what keeps the
            // worktree UI off every machine that has not registered it.
            worktrees: worktree_state?.worktrees,
            task_groups: worktree_state?.task_groups,
            worktree_repos: worktrees.repos() ?? undefined,
            missions: missions.state() ?? undefined,
            // Resolved HERE, since nothing else polls: `rack-view.ts` `attach_only_sessions`.
            attach_only: attach_only.size || worktree_state?.worktree_paths ? [...attach_only] : undefined,
            // Every non-main tree, joined onto each row as its island.
            islands: worktree_state?.worktree_trees,
            // Only when the peer IS loopback. A `?remote=<tailnet host>` fetch
            // never consults the gate (`local_fetch` passes non-loopback
            // straight through), so classifying it would tell a phone user to
            // turn on local tools when the real problem is that the machine is off.
            access: is_loopback_url(url('/snapshot'))
                ? (classify_access_notice(local_access_state(), local_network_permission()) ?? undefined)
                : undefined,
            // Undefined on a bridge without `/spawn` — the capability signal.
            profiles: ingestor.last_snapshot()?.profiles,
            launch_pick: ingestor.last_snapshot()?.launch_pick,
            next_step_mode: ingestor.last_snapshot()?.next_step_mode,
            services: dev_services.state() ?? undefined,
            launch_notice: launch_notice.text() ?? undefined,
            pending_profiled: pending_profile ? pending_new : null,
            spawning,
            devices: devices_drawn(),
            devices_open,
            devices_mounted: ingestor.last_snapshot()?.plugins?.includes('devices'),
            devices_vitals: devices_vitals.state() ?? undefined,
            devices_history: devices_history.state() ?? undefined,
            closed: closed_list.view(),
            chat_search: chat_search.view(),
            lead: lead.state() ?? undefined,
            plans: plans.state() ?? undefined,
            // Absent where the bridge says it mounts no `worktree` plugin: the owner would have no
            // harbor to read, and an absent slot grows no REPO button (`RackPayload.repo`).
            repo: ingestor.last_snapshot()?.plugins?.includes('worktree') === false ? undefined : repo_owner.slot(),
            review_counts: review_counts?.view(),
            reviews: reviews?.view(),
            votes: votes?.view(),
            settings_requests: settings_requests?.view(),
            settings_asking: Object.fromEntries(
                (ingestor.last_snapshot()?.settings_requests ?? []).flatMap(({ lineage, id }) => (lineage ? [[lineage, id]] : []))
            ),
            for_you_rev: ingestor.last_snapshot()?.for_you_rev,
            playbooks_heard,
            diagnostics: ingestor.last_snapshot()?.diagnostics,
        });
    }

    const repeats = create_repeat_gate(() => TERMINAL_STATUS_FLAGS.poll_interval_ms);

    /** Draw what is so now. `pushed`: the bridge pushed a snapshot and nobody asked for it, so one that repeats the last payload is
     *  left out (`repeat-gate.ts`). Everything else is always drawn, at once: an action, a notice, a feed that changed, and
     *  each poll, which is what the ages on a quiet rack move with and what an action asks for when it is done. */
    function emit(pushed = false): void {
        if (disposed) return;
        if (focused !== null && asked.view()) {
            asked.drop();
            clear_addressed_session();
        }
        if (focused !== restored) restored = null;
        if (focused && focused !== last_focus) {
            last_focus = focused;
            for (const store of focus_stores) {
                try {
                    window[store].setItem(focus_key, focused);
                } catch {
                    /* Storage blocked or full. */
                }
            }
        }
        plans.look();
        const payload = build_payload();
        if (pushed && repeats.is_repeat(payload)) return;
        repeats.delivered(payload);
        for (const listener of listeners) listener(payload);
    }

    /**
     * The poll, the SSE stream and the tracker ladder are `rack-ingestor.ts`'s, shared with
     * any other payload owner. What is left here is this transport's own.
     *
     * `allow_legacy_fallback: false` is the one real POLICY difference, and it is
     * a security decision rather than a shape one: a bridge old enough to lack
     * `/snapshot` also predates the Origin guard that makes remote access safe at
     * all, so degrading to `GET /status` over a tailnet would be the wrong favour.
     *
     * It never raises a notification (no `on_notice`): the file header owns why.
     */
    const ingestor = create_rack_ingestor({
        base_url: url,
        flags: () => TERMINAL_STATUS_FLAGS,
        // Only the session actually on screen here counts as watched.
        is_watching: (session) => watching() && session === focused,
        // The hidden-page rest: owned by rack-ingestor.ts — see the note on `should_poll`.
        is_hidden: () => document.hidden,
        confirm_turn_ends: true,
        tracked_sessions: () => [],
        allow_legacy_fallback: false,
        // The `+ NEW` row, the building worktree rows and the `pending_new`
        // hand-back: owned by `rack-ingest.ts` — see the note there.
        augment_sessions: (sessions) => {
            listed = sessions.filter(is_live).map((row) => row.session);
            const augmented = augment_rack_sessions(sessions, pending_new, worktrees.state(), pending_profile);
            pending_new = augmented.pending_new;
            if (pending_new === null) pending_profile = null;
            return augmented.sessions;
        },
        on_snapshot: (snapshot, pushed) => {
            if (disposed) return;
            closed_list.observe_count(snapshot.closed, snapshot.restorable);
            chat_search.observe_sessions(live_sessions(snapshot.sessions));
            // Adopt a focus on first data, and re-adopt if the focused session
            // died. Must run against the LIVE set: focusing a dead name would
            // point ttyd at `?arg=<name>`, which under `-a` silently CREATES it.
            // `pending_new` is the deliberate exception — that one is *supposed*
            // to be created.
            const live = live_sessions(snapshot.sessions);
            // A plugin listed now that was not (the first snapshot, a restart that mounts one) is
            // read now, not a poll interval later: every tick before this was refused locally.
            const next_plugins_key = (snapshot.plugins ?? []).join('\n');
            const plugins_changed = next_plugins_key !== plugins_key;
            plugins_key = next_plugins_key;
            if (plugins_changed) {
                void dev_services.tick();
                void devices.tick();
                void devices_vitals.tick();
                void devices_history.tick();
                votes?.refresh();
            }
            if (snapshot.reachable) {
                const next_process = snapshot.bridge ? `${snapshot.bridge.pid} ${snapshot.bridge.started_at}` : '';
                if (bridge_process && next_process !== bridge_process) settings_requests?.renewed();
                bridge_process = next_process;
                settings_requests?.observe(open_settings_requests(snapshot));
            }
            // Owned by `worktree_timer_wanted` — see the note there.
            const next_live_key = live.join('\n');
            const live_changed = next_live_key !== live_key;
            live_key = next_live_key;
            if (plugins_changed || (live_changed && !worktree_timer_wanted())) void worktrees.tick();
            land_island_focus();
            // A session a CLEAN is about to kill is no candidate — `cleaning_sessions` owns why.
            const leaving = cleaning_sessions(snapshot.sessions, worktrees.state()?.worktrees);
            // An offline poll can still contain optimistic rows. Wait for the bridge to answer. And never move to such a row:
            // the pane would fail to attach, and stay so, because the session that then starts has the address it is on.
            const eligible = snapshot.reachable
                ? live.filter((session) => (listed.includes(session) || session === focused) && !leaving.has(session))
                : [];
            if (focused === null) {
                const wanted = asked.view() ? look_for_asked(snapshot, leaving) : (last_focus ?? saved_focus());
                if (wanted && eligible.includes(wanted)) {
                    focused = wanted;
                    restored = wanted;
                }
            }
            if (focused !== null || !asked.view()) focused = adopt_focus(focused, eligible, pending_new, renames);
            renames.observe(live);
            // An answer that lands on the pane already on screen is being read as it arrives.
            if (watching()) mark_answer_read(focused);
            emit(pushed);
        },
        on_changed: (domain) => {
            void hinted[domain]?.refresh();
            if (domain !== 'playbooks') return;
            playbooks_heard += 1;
            emit();
        },
        on_command: (command) =>
            void follow_focus(command, {
                bridge: config.bridge_origin,
                live: () =>
                    disposed ? [] : live_sessions(ingestor.last_snapshot()?.sessions ?? []).filter((session) => session !== spawning),
                reread: () => ingestor.tick(),
                select: (session) => {
                    pane?.reveal();
                    transport.send('select', session);
                },
            }),
    });

    /** The name of the session the address asks for, once the bridge lists it. */
    function look_for_asked(snapshot: PortSnapshot, leaving: ReadonlySet<string>): string | null {
        if (!snapshot.reachable) return null;
        const rows = snapshot.sessions.filter((row) => is_live(row) && !leaving.has(row.session));
        const is_up = ({ session }: { session: string }): boolean => listed.includes(session) && session !== spawning;
        const found = asked.observe({
            running: rows.filter(is_up),
            starting: rows.filter((row) => !is_up(row)).map((row) => row.session),
        });
        if (asked.unsettled()) ingestor.refresh();
        return found;
    }

    /** Another address in this tab: a link, or the window that `rack-focus-ask.ts` opens by its name. The list that is held can be
     *  seconds old, and the session may have ended since, so the bridge is asked. The terminal on screen goes at once: a bridge that is
     *  slow to answer must not leave it there to be taken for the one asked for. */
    function follow_address(next: AskedAddress): void {
        island_focus.cancel();
        if (spawning !== pending_new) pending_new = null; // left, as a press on another row leaves it
        asked.ask(next);
        focused = null;
        pane?.arrive?.();
        emit();
        ingestor.refresh();
    }
    const stop_address = watch_address(follow_address);

    /** The operator has `session`'s pane open: read its answer, if its row holds one
     *  (`has_unread_answer`). The bridge clears the mark and repaints every client. */
    function mark_answer_read(session: string | null): void {
        if (session === null || reading.has(session)) return;
        if (!has_unread_answer(ingestor.last_snapshot()?.sessions ?? [], session)) return;
        reading.add(session);
        void read_answer(url, session).then((ok) => {
            reading.delete(session);
            if (ok && !disposed) void ingestor.tick();
        });
    }

    // ── actions ────────────────────────────────────────────────────────────

    async function post(path: string, body?: unknown): Promise<Response | null> {
        try {
            return await local_fetch(url(path), {
                method: 'POST',
                headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
                body: body === undefined ? undefined : JSON.stringify(body),
                signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
            });
        } catch {
            return null;
        }
    }

    async function kill(session: string): Promise<void> {
        if (pending_new === session) pending_new = null;
        // Blank the pane BEFORE the kill, never after.
        //
        // `ttyd_src` is computed from `focused`, and ttyd's client reconnects the
        // moment its child exits — ~30 ms, measured — while a bare `?arg=<name>`
        // is `tmux new -A`, i.e. attach-or-CREATE. Leave the pane pointed at the
        // session being killed and it re-creates it long before this `tick()`
        // returns, so `ingest`'s re-adopt then sees a LIVE row and keeps focus
        // there: the kill looks like it silently failed, forever.
        //
        // Deliberately unconditional on the kill's outcome. Re-pointing at a session that turned out to still be
        // alive costs one reconnect and `tick()` re-adopts it on the next tick;
        // the reverse mistake is unrecoverable from here.
        const was_focused = focused === session;
        if (was_focused) {
            focused = null;
            emit();
        }
        await post(`/kill-session?session=${encodeURIComponent(session)}`);
        // Let the refresh decide the new focus rather than guessing here: if the
        // kill failed, the session is still live and still the right focus.
        await ingestor.tick();
    }

    async function rename(session: string, name: string): Promise<void> {
        renames.begin(session, name);
        const res = await post('/rename-session', { session, name });
        renames.answer(session, res?.ok === true);
        // Nothing local moves until the bridge says yes — a refused rename must
        // leave the rack pointing at the name that still exists, or its ✕ and ▶
        // both miss.
        if (res?.ok && focused === session) focused = name;
        await ingestor.tick();
    }

    /**
     * `+ NEW`, with the LAUNCH chip's profile in `value`. The sequence — and why
     * focus must not move before `/spawn` answers — is owned by
     * `spawn-client.ts::launch_new`; this only hands it this document's own state.
     */
    function create(profile: string | null): void {
        if (spawning !== null) return; // one launch in flight at a time
        launch_notice.clear();
        void launch_new(profile, {
            base_url: url,
            known_sessions: () => ingestor.known_sessions(),
            profiles: () => ingestor.last_snapshot()?.profiles,
            launch_pick: () => ingestor.last_snapshot()?.launch_pick,
            set_pending: (name, next_profile) => {
                pending_new = name;
                pending_profile = next_profile;
                spawning = name;
                // The row comes from what this page holds. A `/snapshot` asked here cannot know the session yet, and the
                // bridge would build it at the same time as it starts the agent.
                ingestor.reaugment();
                emit();
                // A launch that failed may still have made the session (no answer in time), so then the bridge is asked.
                if (name === null) void ingestor.tick();
            },
            on_spawned: (name) => {
                spawning = null;
                focused = name;
                emit();
                void ingestor.tick();
            },
            legacy_new,
            on_failure: (message) => {
                spawning = null;
                launch_notice.show(message);
            },
        });
    }

    /**
     * The pre-`/spawn` `+ NEW`: ttyd runs with `-a`, so pointing the pane at an
     * unused `?arg=<name>` IS the creation. Only on a bridge that sent no
     * `profiles`, or answered `/spawn` with 404. The whole job is picking a
     * name nothing has claimed — see `RackIngestor.known_sessions`.
     */
    function legacy_new(): void {
        spawning = null;
        pending_profile = null;
        const name = next_session_name(ingestor.known_sessions());
        focused = name;
        pending_new = name;
        // Optimistic row so the list does not visibly lag the pane by a poll.
        emit();
        void ingestor.tick();
    }

    /** `+ WORKTREE`: a plugin route, because a worktree session is spawned with
     *  an explicit `-c <path>` in its own tree — `+ NEW` always lands in the
     *  bridge's one global `--start-dir`. */
    async function make_worktree(value: string | undefined): Promise<void> {
        const request = parse_create_request(value);
        if (!request) return;
        const unpicked = island_focus.press();
        const result = await create_worktree(url, request, plugin_fetch);
        const notice = create_notice(result);
        if (notice) launch_notice.show(notice);
        // The worktree tick comes FIRST and is not optional. `/create` answers 202 with the work
        // still ahead of it, and the plugin drops its `/state` cache on the way out, so this one
        // round-trip is what puts the `creating` row (and, through `augment_sessions`, its session
        // row) on screen at once. Nothing local mirrors it: the plugin is the single owner of
        // create state, and a second copy here could only disagree with it.
        await worktrees.tick();
        // 202 means a worker is still building this branch, so there is no session to attach to
        // yet: arm the hand-off that focuses it the poll its session appears
        // (`create_island_focus`). 200 is the idempotent "it was already there" and focuses now.
        // Neither moves an operator who picked another row while the plugin was answering.
        if (result.ok && result.session && unpicked()) {
            if (result.status === 202) island_focus.arm(result.session, Date.now());
            else {
                island_focus.cancel();
                focused = result.session;
            }
        }
        // The session may be up already, its hint gone by before the arm: never settle for a poll from before it.
        ingestor.refresh();
    }

    /** LAUNCH › LEAD and the decision verbs — the sequence is `lead-client.ts::handle_lead_action`'s. */
    const lead_deps: LeadActionDeps = {
        base_url: url,
        island_focus,
        launch_notice,
        tick_rack: () => void ingestor.tick(),
        tick_lead: () => void lead.refresh(),
    };

    async function make_pr(row: WorktreeRow): Promise<void> {
        // The row's own repository, never the default (`worktree-client.ts` `repo_base_url`).
        await open_pr(base_url_for(url, row), row.branch, plugin_fetch);
        // The plugin answers 202 and finishes on a background thread; this tick
        // just picks up `pr_status: "opening"` so the button can show it.
        await worktrees.tick();
    }

    /** CLEAN on the rack row `session`, whose tree is `row`. The worker kills BOTH the pressed
     *  session and the tree's derived one (they differ when the row joined by cwd), so the pane
     *  lets go of both names before the kill, as `kill` above does. */
    async function make_cleanup(row: WorktreeRow, session: string): Promise<void> {
        if (focused === session || focused === row.session) {
            focused = null;
            emit();
        }
        const notice = cleanup_notice(await clean_up_worktree(base_url_for(url, row), cleanup_request(row, session), plugin_fetch));
        if (notice) launch_notice.show(notice);
        await worktrees.tick();
    }

    const transport: RemoteRackTransport = {
        send: (action, session, value) => {
            if (action === 'metric') {
                record_metric(value);
                return;
            }
            // A REPORT of what the operator did about a suggestion, never an act (`next-step-client.ts`).
            if (action === 'next_step') {
                report_next_step(session, value);
                return;
            }
            if (action === 'new') {
                island_focus.cancel();
                create(typeof value === 'string' ? value : null);
                return;
            }
            if (action === 'devices') {
                devices_open = !devices_open;
                write_devices_open(devices_open);
                emit();
                // Whichever read the new state wants, now, not a poll interval later.
                void (devices_open ? devices : devices_vitals).tick();
                return;
            }
            // START and STOP of a rented machine, session-less: `devices-client.ts`.
            if (handle_cloud_action(action, value, cloud_deps)) return;
            if (action === 'reviews') {
                reviews?.act(value);
                return;
            }
            if (action === 'votes') {
                votes?.act(value);
                return;
            }
            if (action === 'settings_request') {
                settings_requests?.act(value);
                return;
            }
            // Session-less actions with their own owner (↺ CLOSED, the search box).
            if (session_less_owners.some((owner) => owner.handle_action(action, value))) return;
            if (action === 'connect') {
                // This document owns the ingestor here — there is no main
                // window to route to — so the unlock lands locally.
                unlock_local_access();
                emit();
                void ingestor.tick();
                return;
            }
            if (action === 'mission') {
                const request = parse_mission_request(value);
                if (request) {
                    void post_mission(url, request).then((result) => {
                        if (!result.ok) launch_notice.show(result.error ?? 'Mission update failed');
                        void missions.tick();
                    });
                }
                return;
            }
            if (action === 'group_control' && session && value) {
                const repo = worktrees.state()?.group_repos?.[session];
                void control_task_group(base_url_for(url, { repo }), session, value).then((result) => {
                    if (!result.ok) launch_notice.show(result.error ?? 'Could not update task group');
                    void worktrees.tick();
                });
                return;
            }
            // LAUNCH › LEAD and the DECISIONS card's verbs, session-less — `lead-client.ts`.
            if (handle_lead_action(action, value, lead_deps)) return;
            // The PLAN card's MARK COMPLETE and REOPEN, session-less: `plan-client.ts`.
            if (handle_plan_action(action, value, { base_url: url, launch_notice, refresh_plans: () => void plans.refresh() })) return;
            if (action === 'worktree') {
                void make_worktree(value);
                return;
            }
            if ((action === 'pr' || action === 'cleanup') && session) {
                const snapshot_row = ingestor.last_snapshot()?.sessions.find((r) => r.session === session);
                const row = worktree_for_session(snapshot_row ?? { session }, worktrees.state()?.worktrees);
                // Only a press the button itself would send: a PR found since the arm is opened, never made again.
                const button = row ? worktree_button_view(row, null) : null;
                if (!row || button?.kind !== action || button.press !== 'arm' || (value && row.path !== value)) return;
                if (action === 'pr') void make_pr(row);
                else void make_cleanup(row, session);
                return;
            }
            if (action === 'select' && session) {
                // Any row the user picks outranks a 🏝 launch still on its way.
                island_focus.cancel();
                // A row `/spawn` is still building is not selectable yet — the
                // ordering note in `spawn-client.ts::launch_new` says why.
                if (spawning === session) return;
                focused = session;
                // Moving away from a just-created LEGACY session abandons it —
                // the pane never stayed on it long enough for tmux to create it,
                // so the optimistic row would otherwise linger as a phantom
                // forever. A `/spawn` in flight is built regardless.
                if (pending_new && pending_new !== session && spawning !== pending_new) pending_new = null;
                // Looking at a ✅ is what clears it. This transport keeps its OWN tracker (its
                // ingestor), so the tick re-derives `display` from the cleared tracker now.
                ingestor.mark_seen(session);
                mark_answer_read(session);
                void ingestor.tick();
                emit();
                return;
            }
            if (action === 'kill' && session) {
                void kill(session);
                return;
            }
            const answer = open_work_answer(action);
            if (answer && session) {
                void answer(url, session).then((ok) => {
                    if (ok) void ingestor.tick();
                });
                return;
            }
            const starred = action === 'star' ? parse_star_value(value) : null;
            if (starred !== null && session) {
                void set_star(url, session, starred).then((ok) => {
                    if (ok && !disposed) void ingestor.tick();
                });
                return;
            }
            const pause = action === 'pause' ? parse_pause_value(value) : null;
            if (pause !== null && session) {
                void set_pause(url, session, pause).then((ok) => {
                    if (ok && !disposed) void ingestor.tick();
                });
                return;
            }
            // Never on a name `/spawn` is still building: tmux has no such session until it answers.
            // The rack locks the box (`RackPayload.spawning`); this is the redundant half.
            if (action === 'rename' && session && typeof value === 'string' && session !== spawning) {
                void rename(session, value);
                return;
            }
            // `render` is handled by the window's own prop/emit path, so it has
            // no meaning here. Dropped silently rather than half-serviced.
        },
        subscribe: (on_payload) => {
            listeners.add(on_payload);
            repeats.forget(); // it is given what is so now, which may not be what the others were last given
            // Replay immediately so a late subscriber is not blank until the
            // next poll. Gated on having data: an empty replay would
            // move the window off `about:blank` before there is a session to
            // show, which is the ONE-LIVE-TERMINAL rule's trigger condition.
            if (ingestor.last_snapshot()) on_payload(build_payload());
            return () => listeners.delete(on_payload);
        },
        refresh: () => void ingestor.tick(),
        dispose: () => {
            disposed = true;
            stop_return();
            stop_address();
            listeners.clear();
            launch_notice.clear();
            ingestor.stop();
            worktrees.stop();
            dev_services.stop();
            devices.stop();
            devices_vitals.stop();
            clearTimeout(cloud_refused_timer);
            devices_history.stop();
            review_counts?.dispose();
            reviews?.dispose();
            votes?.dispose();
            settings_requests?.dispose();
            missions.stop();
            lead.stop();
            plans.stop();
            chat_search.dispose();
            repo_owner.dispose();
        },
    };

    // The other half of every rest above: owned by page-return.ts — see the note there. `focus`
    // is not acted on here: these two feeds also arrive without it, and a click out of the
    // terminal would otherwise be a `/snapshot` and a `/state` each time.
    const stop_return = watch_page_return((how) => {
        if (how !== 'visible' || disposed) return;
        void ingestor.tick();
        for (const reader of Object.values(hinted)) void reader.refresh();
    });

    // Kick off. The first poll is immediate so the window paints real rows
    // rather than an empty rack for one interval.
    ingestor.start_polling();
    worktrees.start();
    dev_services.start();
    devices.start();
    devices_vitals.start();
    devices_history.start();
    void import('./rack-section-clients.ts').then((module) => {
        if (disposed) return;
        review_counts = module.create_review_counts_owner({ base_url: url, on_change: () => emit() });
        reviews = module.create_review_owner({ base_url: url, on_change: () => emit() });
        votes = module.create_votes_owner({
            base_url: url,
            fetch_impl: plugin_fetch,
            on_change: () => emit(),
            on_failure: (message) => launch_notice.show(message),
        });
        settings_requests = module.create_settings_requests_owner({ base_url: url, on_change: () => emit(), told: true });
        const seen = ingestor.last_snapshot();
        if (seen?.reachable) settings_requests.observe(open_settings_requests(seen));
    });
    missions.start();
    lead.start();
    plans.start();

    return transport;
}
