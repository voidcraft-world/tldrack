<script setup lang="ts">
/**
 * The agent rack — the session list half of the harness terminal.
 *
 * Rendered in more than one place, which is why it takes a transport and does
 * not reach for `window.parent` itself: inside `AgentRackWindow.vue`, where
 * `window.parent === window` and postMessage would talk to itself, and inside
 * a frame of a host application (`mount.ts` `mount_rack_frame`).
 *
 * Everything here is presentation. Whoever holds the other end of the transport
 * owns the rack and pushes it in as one `RackPayload`; the operator's intent goes back
 * out as an action. This component never talks to the bridge or to tmux, which
 * is what keeps it mountable anywhere, and it must stay that way.
 *
 * `new` deliberately carries no session name: only the payload owner knows which
 * names are taken (dead rows included), so letting a surface pick one
 * would silently attach to a running agent. It carries the LAUNCH profile id
 * instead — the one choice that IS this surface's to make.
 *
 * Row content comes from the shared pure module (`build_rack_rows`), so the
 * ordering, overflow and dead-session rules are one set, under unit tests.
 */
import { defineAsyncComponent, computed, nextTick, useId, onMounted, onUnmounted, ref, watch } from 'vue';
import { useArmedAction } from '../composables/useArmedAction.ts';
import {
    AGENT_ROLE_LABELS,
    build_rack_rows,
    cohort_label_for,
    hold_row_order,
    rack_row_key,
    type RackActionId,
    type RackRow,
    type RowSegment,
} from '../engine/terminal/multi-terminal-layout.ts';
import { session_name_error } from '../engine/terminal/session-name.ts';
import { lead_wait_mark, session_status_emoji } from '../engine/terminal/session-status-emoji.ts';
import { shows_service_mark } from '../engine/terminal/service-sessions.ts';
import {
    OPEN_WORK_BADGE,
    OPEN_WORK_SEEN_TITLE,
    OPEN_WORK_WAITING_BADGE,
    OPEN_WORK_WAITING_TITLE,
    STUCK_BADGE,
    TERMINAL_STATUS_FLAGS,
    answer_read_shown,
    answer_read_title,
    answer_to_read_shown,
    answer_to_read_title,
    display_state_color_css,
    fresh_session_shown,
    open_work_badge_title,
    open_work_children_title,
    open_work_mark_kind,
    state_pulse_period_ms,
    stop_failure_shown,
    stop_failure_title,
    stuck_shown,
    stuck_title,
    work_done_shown,
    work_done_title,
} from '../config/terminal-status-flags.ts';
// Type-only imports of its own, so the state words cost this page nothing.
import { state_label } from '../engine/terminal/rack-board-logic.ts';
import type { TerminalRenderOptions } from '../engine/terminal/terminal-render-options.ts';
import type { RackAction, RackPayload, RackTransport } from './rack-transport.ts';
import type { OpenWorkAnswer } from './open-work-client.ts';
import type { PlaybookGroup, PlaybookSession } from '@tldrack/schemas/playbook-session.ts';
import { open_group_board, type RackBoard } from '../playbooks/run-address.ts';
import {
    AUTO_PROFILE_ID,
    background_jobs_label,
    standing_reason,
    type LaunchPick,
    type ProfileInfo,
    type StopFailure,
} from '../engine/terminal/terminal-status-logic.ts';
import {
    can_label,
    create_step_view,
    repo_for_directory,
    reviewable_lineage,
    worktree_button_kind,
    worktree_button_view,
    worktree_for_session,
} from '../engine/terminal/rack-view.ts';
import type { CreateStepView, WorktreeButtonKind, WorktreeButtonView, WorktreeRow } from '../engine/terminal/rack-view.ts';
import type { DeviceRow } from '../engine/terminal/device-readout.ts';
// Copy only: `local-network-gate.ts` is dependency-free, so importing it costs
// this component nothing. The gate itself is never READ here: the answer rides
// the payload, because the opt-in is module state per document and this
// component renders in more than one.
import { LOCAL_ACCESS_DENIED_HINT, LOCAL_ACCESS_LOCKED_HINT, LOCAL_ACCESS_PROMPTING_HINT } from '../engine/terminal/local-network-gate.ts';

/** `render_options` is optional so this component still renders for a surface
 *  that owns no terminal; both mounts pass it (`mount.ts`). `next_step_target` is where the opened row's
 *  next-step card goes: the rack page's canvas pane (a selector); absent, it sits under the row.
 *  `lead_decisions_target` is the same for an opened lead's DECISIONS card. `plan_target` is the canvas
 *  pane's slot for the PLAN card of whatever the opened row follows; absent, no plan card is drawn. */
const props = defineProps<{
    transport: RackTransport;
    settings_window?: boolean;
    usage_target?: HTMLElement | null;
    open_board?: (target: RackBoard) => void;
    board?: RackBoard | null;
    open_history?: (query: string) => void;
    render_options?: TerminalRenderOptions;
    metrics_visible?: boolean;
    next_step_target?: string | null;
    lead_decisions_target?: string | null;
    plan_target?: string | null;
}>();
const emit = defineEmits<{ 'update:render_options': [TerminalRenderOptions]; inspect: [session: string]; terminal: [] }>();

const payload = ref<RackPayload | null>(null);
import {
    mdiCheck,
    mdiClose,
    mdiCog,
    mdiTuneVariant,
    mdiCrown,
    mdiFileEdit,
    mdiLightningBolt,
    mdiWrench,
    mdiOfficeBuildingOutline,
    mdiPause,
    mdiPauseCircle,
    mdiPauseCircleOutline,
    mdiPencilOutline,
    mdiPlayCircleOutline,
    mdiStar,
    mdiStarOutline,
    mdiThumbsUpDown,
    mdiUnfoldLessHorizontal,
    mdiUnfoldMoreHorizontal,
} from '../config/icons.ts';
import { open_laya_review } from '../laya-review/open.ts';
import { create_office_relay } from '../engine/terminal/agent-office-link.ts';
import TaskGroupBar from './TaskGroupBar.vue';
import FamilyFoldLine from './FamilyFoldLine.vue';
import ClosedSessionButton from './ClosedSessionButton.vue';
import MissionBar from './MissionBar.vue';
import { mission_row_title, type MissionRequest } from './missions-client.ts';
import { closed_rows_view, restorable_rows_view, type ClosedRowView, type RestorableRowView } from './closed-client.ts';
import { groups_for_parent } from './task-groups.ts';
import {
    FAMILY_FOLD_KEY,
    choose_fold,
    family_readout,
    fold_asks,
    fold_rows,
    folded_families,
    prune_fold_choices,
    read_fold_choices,
    row_asks,
    write_fold_choices,
    type FamilyFoldReadout,
} from './family-fold.ts';
import IslandGlyph from './IslandGlyph.vue';
import DeviceCauses from './DeviceCauses.vue';
import SectionBand from './SectionBand.vue';
import { use_rack_layout } from './use-rack-layout.ts';
const QuickTerminal = defineAsyncComponent(() => import('./QuickTerminal.vue'));
const LaunchDirectorySettings = defineAsyncComponent(() => import('./LaunchDirectorySettings.vue'));
import { attention_rows, is_directory_heading, is_session } from './attention-rows.ts';
import IslandMark from './IslandMark.vue';
import { auto_branch } from './auto-branch.ts';
import { fork_eligible, fork_offers, lead_launch_value, type ForkOffers } from './launch-fork.ts';
import { chat_query, focus_snippet, highlight_terms, only_rack_rows, search_rack_rows, starred_rack_rows } from './rack-search.ts';
import PrStageFilter from './PrStageFilter.vue';
import { count_stages, row_stage, type PrStage } from '../engine/terminal/pr-stage.ts';
import { star_filter_title, star_known, star_title, star_value, starred_count } from './star-client.ts';
import { PAUSE_CHOICES, pause_button_title, pause_known, pause_value } from './pause-client.ts';
import { PAUSED_COHORT_LABEL, paused_title } from '../engine/terminal/paused-sessions.ts';
import type { RackSearchHit } from './chat-search.ts';
import { create_rack_metric_recorder } from './rack-metrics.ts';
import NextStepCard from './NextStepCard.vue';
import LeadDecisionsCard from './LeadDecisionsCard.vue';
const PlanCard = defineAsyncComponent(() => import('./PlanCard.vue'));
import PlanPick from './PlanPick.vue';
import { ask_for_review, press_review } from './findings-window.ts';
import { followed_plan, plan_card, type PlanCard as PlanCardView, type PlanCompleteRequest } from './plan-client.ts';
import { bridge_origin } from '../config/bridge-origin.ts';
import {
    held_label,
    held_title,
    hold_blocks,
    led_run,
    leadless_holds,
    leadless_stalls,
    open_decisions,
    stalled_title,
    step_warning,
    type Decision,
    type DecisionRequest,
    type LeadHold,
    type LeadRun,
    type LeadStalled,
} from './lead-client.ts';
// Types only: owned by `shared-memory-client.ts` — see OFF THE FIRST PAINT there.
import type { ReviewsCommand } from './review-client.ts';
import { encode_next_step_event } from './next-step-client.ts';
import { card_press, is_next_step_control, next_step_chip, press_next_step, shown_key, type CardPress } from './next-step-view.ts';
import { DECISIONS_PAGE, DIAGRAM_PAGE, OFFICE_PAGE, SETTINGS_PAGE } from '../config/pages.ts';
import { type SettingsTabId } from '../settings/settings-tabs.ts';
import { notice_line, notice_words, update_notice } from '../update/update-status.ts';
import { useUpdateStatus } from '../update/useUpdateStatus.ts';
import { pr_link_label, UNKNOWN_MODEL_LABEL } from '../engine/terminal/terminal-status-logic.ts';
import '../styles/rack-palette.css';
const AgentSessionGraph = defineAsyncComponent(() => import('./AgentSessionGraph.vue'));
// Off the first paint, like its owner: owned by `shared-memory-client.ts` — see the note there.
const ReviewCounts = defineAsyncComponent(() => import('./ReviewCounts.vue'));
const ReviewLine = defineAsyncComponent(() => import('./ReviewLine.vue'));
const { session_view, density, session_stats } = use_rack_layout();
/** Quick view. Closed on every mount. */
const settings_open = ref(false);
/** The profile chips under the launch row: open on the directory that was pressed. */
const launch_open = ref(false);
/** Inline launch editors for embedded racks. */
const profiles_open = ref(false);
const directories_open = ref(false);
const launch_setup = ref<HTMLElement | null>(null);
const SERVICES_OPEN_KEY = 'tldrack:rack-services-open';
const DIRECTORY_FOLDS_KEY = 'tldrack:rack-directory-folds';
function read_sidebar_choice(key: string): string | null {
    try {
        return localStorage.getItem(key);
    } catch {
        return null;
    }
}
const services_open = ref(read_sidebar_choice(SERVICES_OPEN_KEY) !== '0');
const directory_folds = ref(read_fold_choices(read_sidebar_choice(DIRECTORY_FOLDS_KEY)));
function save_sidebar_choice(key: string, value: string): void {
    try {
        localStorage.setItem(key, value);
    } catch {
        /* The choice still lasts this page. */
    }
}
/** A band's head: its name, and its count only with SESSION STATS on (`attention_rows` writes
 *  both into `text`, and the name alone into `cohort`). */
function band_label(row: RackRow): string {
    return session_stats.value === 'on' ? row.text : (row.cohort ?? row.text);
}
watch(services_open, (value) => save_sidebar_choice(SERVICES_OPEN_KEY, value ? '1' : '0'));
/** The PAUSED band's fold (what the band is: `paused-sessions.ts`). Closed by default: a set-aside
 *  session is out of the way until the operator opens the band, and the choice is per device. */
const PAUSED_OPEN_KEY = 'tldrack:rack-paused-open';
const paused_open = ref(read_sidebar_choice(PAUSED_OPEN_KEY) === '1');
watch(paused_open, (value) => save_sidebar_choice(PAUSED_OPEN_KEY, value ? '1' : '0'));
// Search, stars and a PR stage reveal folded bands, just as they reveal folded families.
const filter_active = computed(() => !!session_search.value.trim() || starred_only.value || stage_only.value !== null);
const services_expanded = computed(() => services_open.value || filter_active.value);
const paused_expanded = computed(() => paused_open.value || filter_active.value);
function directory_expanded(row: RackRow): boolean {
    return filter_active.value || directory_folds.value.get(row.cohort ?? '') !== true;
}
function toggle_directory(row: RackRow): void {
    if (!row.cohort) return;
    directory_folds.value = choose_fold(directory_folds.value, row.cohort, directory_expanded(row));
    save_sidebar_choice(DIRECTORY_FOLDS_KEY, write_fold_choices(directory_folds.value));
}

/** The lone `+ New session` toggle of a bridge that names no launch directories. */
function toggle_launch(): void {
    launch_open.value = !launch_open.value;
    close_fork();
}
function toggle_launch_setup(): void {
    if (props.settings_window) return open_settings('directories');
    const open = !(settings_open.value && directories_open.value);
    settings_open.value = open;
    directories_open.value = open;
    if (open) void nextTick(() => launch_setup.value?.scrollIntoView({ block: 'nearest' }));
}
function manage_profiles(): void {
    if (props.settings_window) return open_settings('profiles');
    settings_open.value = true;
    profiles_open.value = true;
}
function profile_paused(profile: ProfileInfo): boolean {
    return payload.value?.profile_availability?.state?.paused.includes(profile.id) ?? profile.paused === true;
}
function toggle_profile(profile: ProfileInfo): void {
    send('profile_pause', undefined, JSON.stringify({ profile: profile.id, paused: !profile_paused(profile) }));
}
const available_profiles = computed(() => profiles.value.filter((profile) => !profile_paused(profile)));
/** The head's count: live sessions an agent can work in. A row the SERVICES band holds (a dev
 *  server, a job: `shows_service_mark`) is machinery, and counting it puts a number in the head
 *  that the summary under it (working, completed) can never add up to. */
const session_count = computed(() => rows.value.filter((row) => row.kind === 'session' && !row.dim && !shows_service_mark(row)).length);
const working_count = computed(
    () => rows.value.filter((row) => row.kind === 'session' && !row.dim && (row.state === 'busy' || row.state === 'background')).length
);
const summary_counts = computed(() =>
    session_stats.value === 'on'
        ? [`${working_count.value} working`, `${complete_sessions.value.length} completed`]
              .filter((part) => !part.startsWith('0 '))
              .join(' · ')
        : ''
);

const role_icons = {
    coordinator: mdiCrown,
    plan: mdiFileEdit,
    fix: mdiWrench,
    skill: mdiLightningBolt,
    playbook: mdiPlayCircleOutline,
    describe: mdiFileEdit,
};
const session_search = ref('');
/** The bridge's answer for what the box says now: sessions whose CHAT met the terms their titles
 *  did not. The host asks (`chat-search.ts`); while a newer question is out the last answer stands,
 *  so chat rows narrow as you type rather than blink. */
const chat_matches = computed<Readonly<Record<string, RackSearchHit>>>(() => {
    const view = payload.value?.chat_search;
    return view && view.query === chat_query(session_search.value) ? view.matches : {};
});
/** Why a row is in the results when its title is not: the line its conversation matched. */
function chat_hit(row: RackRow): RackSearchHit | null {
    return row.session ? (chat_matches.value[row.session] ?? null) : null;
}
const CHAT_ROLE_WORD: Readonly<Record<string, string>> = { human: 'You', agent: 'The agent' };
function chat_hit_title(hit: RackSearchHit): string {
    return `${CHAT_ROLE_WORD[hit.role] ?? 'Said'}: ${hit.snippet.replace(/\s+/g, ' ').trim()}`;
}
/** The readout beside the box: how many rows, and whether the chat half is still answering. */
const chat_state = computed<'idle' | 'pending' | 'error'>(() => {
    const view = payload.value?.chat_search;
    if (!view || view.query !== chat_query(session_search.value)) return chat_query(session_search.value) ? 'pending' : 'idle';
    return view.pending ? 'pending' : view.error ? 'error' : 'idle';
});
const chat_status_title = computed<string>(() => {
    const view = payload.value?.chat_search;
    if (chat_state.value === 'pending') return 'Searching what each session said';
    if (view?.error) return view.error;
    if (view?.recent_only) return "Names, titles and each session's recent conversation (the session ledger is off)";
    return 'Names, titles and everything each session said';
});
/** ⌗ HOW: the rack's architecture diagram in its own window. The address: owned by
 *  config/pages.ts — see the note there. The diagrams: owned by
 *  agent-rack-diagram/rack-architecture.md. */
function open_diagram(): void {
    window.open(new URL(DIAGRAM_PAGE, window.location.href).href, 'tldrack-diagram');
}
/** A bus embed may have no settings page on its origin, so keep its launch editors inline. */
function open_settings(tab?: SettingsTabId): void {
    const url = new URL(SETTINGS_PAGE, window.location.href);
    if (tab) url.hash = tab;
    window.open(url.href, 'tldrack-settings')?.focus();
}
/** The rack's one word about updates: a dot on the ⚙ and a line in its tray, or nothing at all on
 *  a bridge with no self-update. What is worth saying, and every word of it: owned by
 *  update/update-status.ts — see the note there. The dot is never the only signal: the ⚙'s name
 *  and title say the same in words, and so does the tray's line. */
const update = useUpdateStatus();
const update_note = computed(() => update_notice(update.state.value));
const settings_label = computed(() => (update_note.value ? `Rack settings · ${notice_words(update_note.value)}` : 'Rack settings'));
function act_on_update(): void {
    if (update_note.value?.action === 'reload') window.location.reload();
    else open_settings('setup');
}
// A bridge that just came back may be a new one: an update ends in a restart, and so does a
// hand-made one. The poller's own timer would take up to five minutes to notice.
watch(
    () => payload.value?.reachable,
    (reachable, before) => {
        if (reachable && before === false) update.refresh();
    }
);
/** OFFICE: every agent at a desk, in 3D, in its own window, resolved like ⌗ HOW. This rack
 *  feeds it while it is open; a robot's click comes back as `select`, and its right-click
 *  menu's verb as the row action of the same name. The wire: owned by
 *  engine/terminal/agent-office-link.ts — see the note there. */
const office_relay = create_office_relay({
    on_select: (session) => send('select', session),
    on_action: (action, session) => {
        if (action === 'inspect') emit('inspect', session);
        else send(action, session);
    },
    on_repo: (value) => send('repo', undefined, value),
});
function open_office(): void {
    window.open(new URL(OFFICE_PAGE, window.location.href).href, 'tldrack-office');
}

/**
 * The COMPLETE band's fold (what the band is: `complete-sessions.ts`). Closed by
 * default; the operator's choice to expand it is
 * remembered per device. Local to this page, unlike DEVICES: closing it stops
 * no poll. Two rack documents on one origin share the key, so the `storage`
 * listener in `onMounted` keeps them folded alike.
 */
const COMPLETE_OPEN_KEY = 'tldrack:rack-complete-open';
function read_complete_open(): boolean {
    try {
        return localStorage.getItem(COMPLETE_OPEN_KEY) === '1';
    } catch {
        return false;
    }
}
const complete_open = ref(read_complete_open());
function toggle_complete(): void {
    complete_open.value = !complete_open.value;
    try {
        localStorage.setItem(COMPLETE_OPEN_KEY, complete_open.value ? '1' : '0');
    } catch {
        // Storage refused (a private window): the fold lasts this page.
    }
}
function on_storage(event: StorageEvent): void {
    if (event.key === SERVICES_OPEN_KEY || event.key === null) services_open.value = read_sidebar_choice(SERVICES_OPEN_KEY) !== '0';
    if (event.key === DIRECTORY_FOLDS_KEY || event.key === null)
        directory_folds.value = read_fold_choices(read_sidebar_choice(DIRECTORY_FOLDS_KEY));
    if (event.key === COMPLETE_OPEN_KEY) complete_open.value = read_complete_open();
    if (event.key === PAUSED_OPEN_KEY || event.key === null) paused_open.value = read_sidebar_choice(PAUSED_OPEN_KEY) === '1';
    if (event.key === MEMORY_OPEN_KEY) memory_open.value = event.newValue === '1';
    if (event.key === JOBS_OPEN_KEY) jobs_open.value = event.newValue === '1';
    if (event.key === JOBS_EXPANDED_KEY) expanded_jobs.value = read_expanded_jobs(event.newValue);
}

/** True when NOTHING can service a click: a satellite window whose main window
 *  is not servicing the rack. Only the bus feed ever sets it; a framed rack and
 *  the HTTP feed leave `attached` undefined or true. */
const frozen = computed<boolean>(() => payload.value?.attached === false);

/**
 * Every session's row. No `+N MORE` budget here: this list scrolls (`.rack__list`), so a cap
 * only hides agents the operator could have scrolled to. `payload.max_sessions` is for a
 * surface that cannot scroll.
 */
const rows = computed<RackRow[]>(() => {
    const data = payload.value;
    if (!data) return [];
    return build_rack_rows({
        sessions: data.sessions,
        plans: data.plans,
        lead: data.lead,
        focused: data.focused,
        max_sessions: data.sessions.length,
    });
});

/** Project naming: owned by `multi-terminal-layout.ts` — see `cohort_label_for`. */
const session_directories = computed(
    () =>
        new Map(
            (payload.value?.sessions ?? []).flatMap((session) => {
                const label = cohort_label_for(session);
                return label ? [[session.session, label] as const] : [];
            })
        )
);

/**
 * The row's state mark: an emoji (`TERMINAL_STATUS_FLAGS.state_emoji`, the
 * default) or the colour dot, each from the ONE mapping every surface shares.
 *
 * One mapping, because a surface that hand-rolls its own hexes drifts: the
 * surface the operator looks at most then disagrees with every other one about
 * the same fact.
 *
 * `config/terminal-status-flags.ts` is a leaf module with ZERO runtime imports
 * of its own, so pulling it in costs this page nothing.
 *
 * Colour is bound inline rather than via a class because it is DATA; the two
 * motions — attention's pulse, background's slower breathe — are behaviours and
 * stay classes, with their PERIOD bound inline from the same flags.
 *
 * CAVEAT: a rack page and a host's main window are separate DOCUMENTS, so each
 * holds its own module instance of the flags. A colour changed in the main
 * window does NOT retint the rack. Push the colours through `RackPayload` if
 * that ever needs to work; until then the defaults are what both sides agree on.
 */
const use_state_emoji = TERMINAL_STATUS_FLAGS.state_emoji;

function dot_class(row: RackRow): string {
    const base = use_state_emoji ? 'glyph' : 'dot';
    if (row.state === 'attention') return `${base} mark--attention`;
    if (row.state === 'background') return `${base} mark--background`;
    if (!use_state_emoji && is_fresh(row)) return `${base} dot--fresh`;
    return base;
}

function dot_style(row: RackRow): Record<string, string> {
    const period = state_pulse_period_ms(row.state ?? 'unknown');
    const color = display_state_color_css(row.state ?? 'unknown');
    // A fresh session's dot is the free colour HOLLOWED: same state, no turn yet.
    const fill: Record<string, string> = is_fresh(row) ? { color } : { background: color };
    const style: Record<string, string> = use_state_emoji ? {} : { ...fill };
    if (period !== null) style.animationDuration = `${period}ms`;
    return style;
}

/** Deeper rows draw at this depth: eight steps already take most of a name cell. */
const FAMILY_INDENT_MAX_DEPTH = 8;

/** The row's family depth as `--rack-depth`, which the mark and name-cell indents
 *  read (the note at `.row__indent` owns how). */
function family_depth_style(row: RackRow): Record<string, string> | undefined {
    const depth = Math.min(row.depth ?? 0, FAMILY_INDENT_MAX_DEPTH);
    const root = row.ancestors?.[0] ?? row.node_id;
    if (!root || (!depth && !row.child_count)) return undefined;
    let hash = 0;
    for (const char of root) hash = (Math.imul(hash, 31) + char.charCodeAt(0)) >>> 0;
    return { '--rack-depth': String(depth), '--family-color': `hsl(${hash % 360} 55% 74%)` };
}

/** A new session nobody has prompted yet (`fresh_session_shown`). */
function is_fresh(row: RackRow): boolean {
    return fresh_session_shown(row.state, row.fresh, row.dim);
}

/** The row's cut-off turn, where its mark shows one (`stop_failure_shown`). */
function cut_off(row: RackRow): StopFailure | null {
    return row.stop_failure && stop_failure_shown(row.state, row.stop_failure, row.dim) ? row.stop_failure : null;
}

/**
 * Epoch seconds the cut-off marks are read against. Refreshed on every payload,
 * and bumped by ONE timer at the soonest reset on screen: nothing else arrives
 * when a limit lifts, and that moment is the whole point of 🔋.
 */
const now_s = ref(Date.now() / 1000);
const next_reset = computed<number | null>(() => {
    let soonest: number | null = null;
    for (const row of rows.value) {
        const at = cut_off(row)?.resets_at ?? null;
        if (at !== null && at > now_s.value && (soonest === null || at < soonest)) soonest = at;
    }
    return soonest;
});
let reset_timer: ReturnType<typeof setTimeout> | null = null;
function clear_reset_timer(): void {
    if (reset_timer) clearTimeout(reset_timer);
    reset_timer = null;
}
watch(
    next_reset,
    (at) => {
        clear_reset_timer();
        if (at === null) return;
        // Against the wall clock, not `now_s`: after a sleep the reset may be past.
        reset_timer = setTimeout(
            () => {
                reset_timer = null;
                now_s.value = Date.now() / 1000;
            },
            Math.max(0, at * 1000 - Date.now()) + 250
        );
    },
    { immediate: true }
);

/** Status mark precedence: owned by session-status-emoji.ts — see the note there. */
function dot_glyph(row: RackRow): string {
    return use_state_emoji ? session_status_emoji(row, now_s.value) : '';
}

/** What Laya's verdict draws on this row — the rule is `open_work_mark_kind`'s. */
function open_work_kind(row: RackRow): ReturnType<typeof open_work_mark_kind> {
    return open_work_mark_kind(row.state, row.open_work ? true : null, row.dim, row.open_work ?? {});
}

/** Laya's ⚠️ on this row's mark: the one that wants the operator. */
function shows_open_work(row: RackRow): boolean {
    return open_work_kind(row) === 'warning';
}

/** ⏳ beside a reply-ready / idle parent whose children still work. Background rows have their own mark. */
function shows_open_work_waiting(row: RackRow): boolean {
    return row.state !== 'background' && open_work_kind(row) === 'waiting';
}

/** 🧱 beside a working row the bridge flagged stuck. */
function shows_stuck(row: RackRow): boolean {
    return stuck_shown(row.state, row.stuck, row.dim);
}

/** The mark's words, for the tooltip and screen readers. A background row says
 *  how much work closing it would kill. */
function dot_title(row: RackRow): string {
    if (row.dim) return 'session gone';
    const stopped = cut_off(row);
    if (stopped) return stop_failure_title(stopped, now_s.value);
    if (is_fresh(row)) return 'new session · no prompt yet';
    const kind = open_work_kind(row);
    const seen = kind === 'seen' ? ` · ${OPEN_WORK_SEEN_TITLE}` : '';
    if (row.state === 'background') {
        const wait = lead_wait_mark(row);
        if (wait) return wait.title + seen;
        const jobs = background_jobs_label(row.background_jobs);
        return kind === 'waiting' ? `${jobs} · ${OPEN_WORK_WAITING_TITLE}` : jobs + seen;
    }
    if (row.exited) return row.exited.code === 0 ? 'finished job' : 'failed job';
    if (shows_service_mark(row)) return 'service';
    if (answer_to_read_shown(row.state, row.work_done, row.dim)) {
        return answer_to_read_title(row.work_done?.p, row.work_done?.labelled === true);
    }
    if (answer_read_shown(row.state, row.work_done, row.dim)) {
        return answer_read_title(row.state, row.work_done?.p, row.work_done?.labelled === true);
    }
    if (work_done_shown(row.state, row.work_done ? true : null, row.dim)) {
        return work_done_title(row.state, row.work_done?.p, row.work_done?.labelled === true);
    }
    const label = state_label(row.state ?? 'unknown');
    return (label === '—' ? 'no status' : label.toLowerCase()) + seen;
}

/**
 * The empty state, when the reason is the GATE rather than the bridge.
 *
 * `null` hands the render back to the original `bridge not running` copy, so
 * that message keeps meaning exactly one thing: the bridge was asked and did
 * not answer. Anything here means it was never asked at all.
 *
 * The heading words match `rack-board-logic.ts::local_access_view` on purpose:
 * a board and the rack may sit side by side, and an operator must not read them
 * as two different problems.
 *
 * **The head states, the button acts, and neither repeats the other.** The gate
 * exports one sentence per state, but those were written for surfaces with no
 * control on them; printing "connect to reach this machine's bridge" beside a
 * CONNECT button says one thing twice.
 * So the sentence goes on `title` — the accessible channel — and only `denied`
 * gets visible body text, because a settings path is an INSTRUCTION rather than
 * a restatement, and it is the one branch with no button to press.
 */
const access_view = computed<{
    head: string;
    /** The sentence version, on `title`. Null where the body already says it. */
    why: string | null;
    detail: string | null;
    /** Null for `denied`: a page cannot re-prompt after a browser block. */
    retry: string | null;
} | null>(() => {
    switch (payload.value?.access) {
        case 'locked':
            return { head: 'LOCAL TOOLS OFF', why: LOCAL_ACCESS_LOCKED_HINT, detail: null, retry: 'CONNECT' };
        case 'prompting':
            return { head: 'AWAITING BROWSER PROMPT', why: LOCAL_ACCESS_PROMPTING_HINT, detail: null, retry: 'RETRY' };
        case 'denied':
            return { head: 'LOCAL ACCESS BLOCKED', why: null, detail: LOCAL_ACCESS_DENIED_HINT, retry: null };
        default:
            return null;
    }
});

const metric_recorder = create_rack_metric_recorder({
    emit: (event) => props.transport.send('metric', undefined, JSON.stringify(event)),
    focused: () => payload.value?.focused ?? null,
    source: window.parent === window ? 'window' : 'embedded',
    visible: () => {
        if (props.metrics_visible === false || frozen.value || !payload.value?.reachable || document.visibilityState !== 'visible')
            return false;
        const frame = window.frameElement;
        if (frame) {
            const bounds = frame.getBoundingClientRect();
            if (
                !frame.isConnected ||
                bounds.width <= 0 ||
                bounds.height <= 0 ||
                bounds.bottom <= 0 ||
                bounds.right <= 0 ||
                bounds.top >= (window.top?.innerHeight ?? innerHeight) ||
                bounds.left >= (window.top?.innerWidth ?? innerWidth)
            )
                return false;
        }
        // In a host, the terminal and the rack are sibling frames; focus belongs to their common document.
        try {
            return (window.top?.document ?? document).hasFocus();
        } catch {
            return document.hasFocus();
        }
    },
    context: (session) => {
        const data = payload.value;
        const row = data?.sessions.find((item) => item.session === (session ?? data.focused) && item.live);
        const state = row?.state ?? 'unknown';
        const done = row && !row.stop_failure && !row.fresh && work_done_shown(state, row.work_done ? true : null, false);
        const open =
            row &&
            !row.stop_failure &&
            !row.fresh &&
            open_work_mark_kind(state, row.open_work ? true : null, false, row.open_work ?? {}) === 'warning';
        return {
            session: row?.session ?? null,
            state,
            mark: done ? 'done' : open ? 'open' : state === 'background' ? 'background' : state === 'done' ? 'reply' : 'none',
            rack_size: data?.sessions.filter((item) => item.live).length ?? 0,
            context_left: row?.context_left ?? null,
            model: row?.model_label?.slice(0, 160) ?? null,
            profile: row?.profile?.slice(0, 80) ?? null,
        };
    },
});
watch(
    () => props.metrics_visible,
    () => metric_recorder.tick(),
    { flush: 'sync' }
);

function send(action: RackAction, session?: string, value?: string): void {
    // Guard as well as disable: `frozen` disables the buttons, but a stale
    // pointer event mid-transition would otherwise post an action nobody is
    // listening for, which reads to the operator as the click having worked.
    if (frozen.value) return;
    if (action === 'select' || action === 'new' || action === 'worktree') emit('terminal');
    metric_recorder.action(action, session);
    report_press(action, session);
    props.transport.send(action, session, value);
}

// ── suggested next step ─────────────────────────────────────────────────
//
// A SUGGESTION, never an act: what it is and why nothing here can run one is owned by
// `bridge/tldrack/next_step.py` — see the note there. This component draws the
// row chip and the opened row's card, and REPORTS presses so the bridge's log can score them.
// [Do it] presses the row's own control through `press_next_step`, from a click and nowhere else.

/** Which door the press now firing came through: [Do it] sets `card` for exactly the synchronous
 *  span of its own handler, so `send` can tell the bridge. */
let press_via: { via: 'card'; hash: string } | null = null;

/** Every fired vocabulary control is reported while the suggester is on (shadow or live): the log
 *  scores a suggestion against what the operator actually pressed. Before the control's own send, so
 *  the report is queued ahead of it. An ARM sends nothing, so only a fired press is reported. */
function report_press(action: RackAction, session?: string): void {
    if (!session || !payload.value?.next_step_mode || !is_next_step_control(action)) return;
    const via = press_via;
    props.transport.send(
        'next_step',
        session,
        encode_next_step_event(via ? { event: 'press', action, via: 'card', hash: via.hash } : { event: 'press', action, via: 'manual' })
    );
}

/** The opened row's card sits in the canvas pane when one is mounted, else under the row. */
const card_in_canvas = computed<boolean>(() => !!props.next_step_target);

/** The [Do it] for a row's suggestion, mirroring its control's arm right now. */
function next_step_press(row: RackRow): CardPress | null {
    const session = row.session ?? '';
    return card_press(row.next_step, {
        frozen: frozen.value,
        kill_armed: armed_kill.value === session,
        worktree: worktree_buttons.value.get(session),
        worktree_armed: !!session && worktree_armed(session),
    });
}

/** [Do it]: press the row's own control, exactly as a hand would — its arm and refusals run. */
function do_next_step(row: RackRow): void {
    const step = row.next_step;
    const session = row.session;
    if (!step || !session || frozen.value) return;
    press_via = { via: 'card', hash: step.hash };
    try {
        press_next_step(step, next_step_press(row), {
            select: () => send('select', session),
            kill: () => on_kill_click(row),
            worktree: () => on_worktree_click(session),
        });
    } finally {
        press_via = null;
    }
}

function dismiss_next_step(row: RackRow): void {
    if (!row.next_step || !row.session || frozen.value) return;
    props.transport.send('next_step', row.session, encode_next_step_event({ event: 'dismissed', hash: row.next_step.hash }));
}

/** Is the row's second line already saying something? The chip yields to it: a cut-off reason or
 *  an attention message beside a chip saying "open it" is the same thing said twice. */
function line2_taken(row: RackRow): boolean {
    return (
        (editing.value === row.session && !!rename_error.value) ||
        !!chat_hit(row) ||
        !!create_view(row.session) ||
        !!create_failure(row.session) ||
        !!role_segment(row, 'message') ||
        !!cut_off(row)
    );
}

/** The row chip's words, where it draws: not on an opened row whose card sits right under it. */
function next_chip(row: RackRow): string | null {
    if (row.focused && !card_in_canvas.value) return null;
    if (line2_taken(row)) return null;
    return next_step_chip(row.next_step);
}

/** `shown`, once per suggestion per document — watched beside `shown_rows`, below. */
const reported_shown = new Set<string>();
function report_shown(rows: readonly RackRow[]): void {
    if (frozen.value) return;
    for (const row of rows) {
        const step = row.next_step;
        if (!row.session || step?.kind !== 'suggest' || !(next_chip(row) || row.focused)) continue;
        const key = shown_key(row.session, step);
        if (reported_shown.has(key)) continue;
        reported_shown.add(key);
        props.transport.send('next_step', row.session, encode_next_step_event({ event: 'shown', hash: step.hash }));
    }
}

// ── launch ──────────────────────────────────────────────────────────────
//
// The project row pins regular launches to a saved directory. Worktrees and COORDINATOR use the
// bridge's repository configuration, so their forks stay fenced to its startup directory.
// Directory persistence and validation: bridge/tldrack/launch_directories.py.
const directory_state = computed(() => payload.value?.launch_directories?.state);
const chosen_directory = ref<string | null>(null);
const launch_directory = computed(() =>
    directory_state.value?.directories.find((entry) => entry.path === (chosen_directory.value ?? directory_state.value?.default_path))
);
watch(directory_state, (state) => {
    if (state && chosen_directory.value && !state.directories.some((entry) => entry.path === chosen_directory.value)) {
        chosen_directory.value = null;
    }
});
const repository_launch = computed(() => !launch_directory.value || launch_directory.value.path === directory_state.value?.bridge_path);
const repository_hint = computed(
    () => `COORDINATOR uses ${directory_state.value?.bridge_path ?? 'the bridge repository'}. Select that project to use it.`
);
/** The served repository 🏝 starts a tree in: the launch directory's (`rack-view.ts` `repo_for_directory`). Null
 *  with no launch directory (MAIN: the plugin's default), or one inside no served repository. */
const island_repo = computed(() =>
    launch_directory.value ? repo_for_directory(launch_directory.value.path, payload.value?.worktree_repos) : null
);
/** May 🏝 start here? MAIN always (the default repository); a launch directory inside any repository the plugin
 *  serves; and, from a plugin that lists none, the bridge's own repository as before. */
const island_launch = computed(
    () => !launch_directory.value || island_repo.value !== null || (!payload.value?.worktree_repos && repository_launch.value)
);
const island_hint = computed(() => {
    const served = (payload.value?.worktree_repos ?? []).map((repo) => repo.path);
    const where = served.length ? served.join(', ') : (directory_state.value?.bridge_path ?? 'the bridge repository');
    return `Worktrees start in the repositories the worktree plugin serves: ${where}. Select one of those projects, or add this one to settings.json plugins.worktree.repos.`;
});
/** The note under the launch row: why 🏝, then why COORDINATOR, is off here. */
const launch_note = computed(() => (!island_launch.value ? island_hint.value : !repository_launch.value ? repository_hint.value : null));
function directory_open(path: string): boolean {
    return launch_open.value && launch_directory.value?.path === path;
}
/** A directory button is the first press of a launch: it picks WHERE and opens the profile chips
 *  under the row. A press on another directory moves the open chips to it; a second press on the
 *  open one closes them. Focus lands on the first chip, so the keyboard takes the same presses. */
function pick_directory(path: string, event: Event): void {
    close_fork();
    if (directory_open(path)) {
        launch_open.value = false;
        return;
    }
    chosen_directory.value = path;
    launch_open.value = true;
    // Read NOW: `currentTarget` is nulled once dispatch finishes.
    const create = (event.currentTarget as HTMLElement | null)?.closest('.rack__create');
    void nextTick(() => create?.querySelector<HTMLElement>('.rack__chip:not(:disabled)')?.focus());
}

/** One LAUNCH chip. `profile` is null on AUTO and on the lone `+ NEW` chip. */
interface LaunchChip {
    key: string;
    kind: 'profile' | 'auto' | 'new';
    /** What a launch sends: the profile id, or null for the legacy bare shell. */
    id: string | null;
    /** The account in words (`A`) — null on a bridge with no profiles. */
    label: string | null;
    profile: ProfileInfo | null;
}

const NEW_CHIP_KEY = '+new';

const profiles = computed<ProfileInfo[]>(() => payload.value?.profiles ?? []);

/** Where AUTO would launch right now, or null on a bridge that cannot pick
 *  (no AUTO chip then — structural gating, like `profiles`). The bridge owns
 *  the scoring and re-picks when the launch lands (`tldrack/launch_pick.py`). */
const auto_pick = computed<LaunchPick | null>(() => payload.value?.launch_pick ?? null);

const launch_chips = computed<LaunchChip[]>(() => {
    if (profiles.value.length) {
        const chips: LaunchChip[] = available_profiles.value.map((profile) => ({
            key: profile.id,
            kind: 'profile',
            id: profile.id,
            label: profile.label,
            profile,
        }));
        if (auto_pick.value) chips.unshift({ key: AUTO_PROFILE_ID, kind: 'auto', id: AUTO_PROFILE_ID, label: 'AUTO', profile: null });
        return chips;
    }
    return [{ key: NEW_CHIP_KEY, kind: 'new', id: null, label: null, profile: null }];
});

/** The chip whose fork is open — one at a time — or null. */
const fork_key = ref<string | null>(null);

/** `+ NEW` follows the bridge's own default, which is launchable by definition;
 *  AUTO is launchable while the bridge has somewhere to put it. */
function chip_launchable(chip: LaunchChip): boolean {
    if (launch_directory.value && !payload.value?.launch_cwd) return false;
    if (chip.kind === 'auto') return available_profiles.value.some((profile) => profile.id === auto_pick.value?.id);
    return chip.profile === null || chip.profile.cli_found;
}

/** COORDINATOR on the fork: a bridge that answers `/lead/state` can launch one (`RackPayload.lead`). */
const lead_available = computed<boolean>(() => payload.value?.lead !== undefined);

/** RUNNER on the fork: the session this launch starts is opted into the script runner trial (experimental). */
const runner_on = computed<boolean>(() => payload.value?.script_runner === true);

/** COORDINATOR, RUNNER and COORDINATOR+RUNNER: when each is drawn is owned by `launch-fork.ts` — see the note there. */
function chip_offers(chip: LaunchChip): ForkOffers {
    return fork_offers({
        lead_available: lead_available.value,
        runner_on: runner_on.value,
        eligible: chip.kind === 'auto' ? available_profiles.value.some(fork_eligible) : !!chip.profile && fork_eligible(chip.profile),
    });
}
const chip_offers_lead = (chip: LaunchChip): boolean => chip_offers(chip).lead;
const chip_offers_runner = (chip: LaunchChip): boolean => chip_offers(chip).runner;
const chip_offers_lead_runner = (chip: LaunchChip): boolean => chip_offers(chip).lead_runner;

/** A chip forks while it has somewhere besides MAIN to offer: 🏝, COORDINATOR, RUNNER, or more than one. */
function chip_forks(chip: LaunchChip): boolean {
    return worktrees_available.value || chip_offers_lead(chip) || chip_offers_runner(chip);
}

function close_fork(): void {
    fork_key.value = null;
}

function on_chip(chip: LaunchChip, event: Event): void {
    if (frozen.value || !chip_launchable(chip)) return;
    if (!chip_forks(chip)) {
        launch_main(chip);
        return;
    }
    if (fork_key.value === chip.key) {
        close_fork();
        return;
    }
    fork_key.value = chip.key;
    // Read NOW: `currentTarget` is nulled once dispatch finishes. Focus lands
    // on MAIN so a keyboard press is chip, ⏎ — the same two presses as a click.
    const slot = (event.currentTarget as HTMLElement | null)?.parentElement;
    void nextTick(() => slot?.querySelector<HTMLElement>('.rack__fork-main')?.focus());
}

/** Esc inside an open fork closes it and hands focus back to its chip, rather
 *  than to a button that is about to unmount. */
function on_fork_esc(event: KeyboardEvent): void {
    if (fork_key.value === null) return;
    event.preventDefault();
    event.stopPropagation();
    const slot = event.currentTarget as HTMLElement | null;
    close_fork();
    slot?.querySelector<HTMLElement>('.rack__chip')?.focus();
}

function launch_main(chip: LaunchChip): void {
    close_fork();
    send(
        'new',
        undefined,
        launch_directory.value ? JSON.stringify({ profile: chip.id, cwd: launch_directory.value.path }) : (chip.id ?? undefined)
    );
}

/**
 * 🏝 launches at once, like MAIN: a new branch named off the clock
 * (`auto-branch.ts`), no first task, and the pane jumps to the session the poll
 * it exists (`worktree-client.ts::create_island_focus`). No task-and-branch form
 * sits between the press and the agent: it would ask what nearly everyone
 * answers blank. The task is typed into the agent itself, and the branch
 * renames like any other.
 */
function launch_island(chip: LaunchChip): void {
    close_fork();
    if (frozen.value || !island_launch.value) return;
    const branch = auto_branch('', chip.label ?? '', new Date(), known_branches.value);
    // One JSON string, because `RackAction`'s argument is one optional string by
    // design — it crosses a postMessage boundary AND a BroadcastChannel, and
    // every hop re-validates `typeof === 'string'`.
    const request: Record<string, string> = { branch };
    if (chip.id) request.profile = chip.id;
    if (island_repo.value) request.repo = island_repo.value.key;
    send('worktree', undefined, JSON.stringify(request));
}

/** MAIN (or HERE), opted into the script runner trial. */
function launch_runner(chip: LaunchChip): void {
    close_fork();
    if (frozen.value || !chip_offers_runner(chip)) return;
    send(
        'new',
        undefined,
        JSON.stringify({
            profile: chip.id ?? AUTO_PROFILE_ID,
            runner_trial: true,
            ...(launch_directory.value ? { cwd: launch_directory.value.path } : {}),
        })
    );
}

/** COORDINATOR, or with `runner_trial` COORDINATOR+RUNNER: a coordinator in the script runner trial, its workers never. */
function launch_lead(chip: LaunchChip, runner_trial = false): void {
    close_fork();
    if (frozen.value || !repository_launch.value) return;
    if (!(runner_trial ? chip_offers_lead_runner(chip) : chip_offers_lead(chip))) return;
    send('lead', undefined, lead_launch_value(chip.id ?? AUTO_PROFILE_ID, runner_trial));
}

/** The chip whose fork is open wears the create accent. */
function chip_on(chip: LaunchChip): boolean {
    return fork_key.value === chip.key;
}

/** The account AUTO would land on, outlined dashed while AUTO's fork is open —
 *  "this one, by AUTO" — so the press shows its destination. */
function is_auto_target(chip: LaunchChip): boolean {
    return chip.kind === 'profile' && fork_key.value === AUTO_PROFILE_ID && auto_pick.value?.id === chip.id;
}

/** An account's used % for one window, or null where no report exists (a
 *  shell, an account that has never reported, or a window past its reset
 *  — the bridge drops those, see tldrack usage.py). */
function used_pct(profile: ProfileInfo, window: 'five_hour' | 'seven_day'): number | null {
    const used = profile.usage?.[window]?.used_percentage;
    return typeof used === 'number' && Number.isFinite(used) ? Math.min(100, Math.max(0, used)) : null;
}
const five_hour = (profile: ProfileInfo): number | null => used_pct(profile, 'five_hour');
const weekly = (profile: ProfileInfo): number | null => used_pct(profile, 'seven_day');
const active_profile = computed(() => payload.value?.sessions.find((s) => s.session === payload.value?.focused)?.profile);
const weekly_profiles = computed(() => available_profiles.value.filter((profile) => profile.cli_found && profile.kind !== 'shell'));
const usage_dialog = ref<HTMLDialogElement | null>(null);
const usage_detail = ref<string | null>(null);
const usage_profile = computed(() => weekly_profiles.value.find((p) => p.id === usage_detail.value));
watch(usage_dialog, (dialog) => dialog?.showModal(), { flush: 'post' });
function weekly_title(profile: ProfileInfo): string {
    if (is_out(profile)) return out_title(profile);
    const percent = weekly(profile);
    return percent === null
        ? `${profile.label}: weekly usage unavailable`
        : `${profile.label}: ${Math.round(percent)}% of weekly allowance used${resets_label(profile.usage?.seven_day?.resets_at)}${usage_age_label(profile.usage?.age_seconds)}`;
}

/** Past this a launch on that account is likely to hit its cap mid-task. */
const USAGE_WARN_PCT = 80;

/** Either window at its cap: a launch there stalls at once. The chip stays
 *  launchable — the reset may be minutes away and the operator can see when. */
function is_spent(profile: ProfileInfo): boolean {
    return is_out(profile) || (weekly(profile) ?? 0) >= 100 || (five_hour(profile) ?? 0) >= 100;
}

/** The account cannot run a turn at all (`ProfileStanding`). Its last usage windows are then
 *  history, so the chip prints OUT where the percentage was. Still launchable: the operator
 *  who just renewed the plan starts an agent there, and its first finished turn clears this. */
type OutProfile = ProfileInfo & { standing: NonNullable<ProfileInfo['standing']> };
function is_out(profile: ProfileInfo): profile is OutProfile {
    return profile.standing?.state === 'out';
}

function out_title(profile: OutProfile): string {
    const standing = profile.standing;
    const since =
        typeof standing.since === 'number'
            ? ` since ${new Date(standing.since * 1000).toLocaleString(undefined, { weekday: 'short', hour: 'numeric', minute: '2-digit' })}`
            : '';
    const said = standing.message ? ` · it said: ${standing.message}` : '';
    return `${profile.label} is OUT: ${standing_reason(standing)}${since}${said} · AUTO skips it · a finished turn on it clears this`;
}

function resets_label(epoch: number | null | undefined): string {
    if (typeof epoch !== 'number') return '';
    const at = new Date(epoch * 1000);
    return ` · resets ${at.toLocaleString(undefined, { weekday: 'short', hour: 'numeric', minute: '2-digit' })}`;
}

function usage_age_label(age: number | undefined): string {
    if (typeof age !== 'number' || age < 120) return '';
    return age < 7200 ? ` · as of ${Math.round(age / 60)}m ago` : ` · as of ${Math.round(age / 3600)}h ago`;
}

/** "a new A session", or the legacy bridge's bare shell. */
function chip_what(chip: LaunchChip): string {
    if (chip.kind === 'auto') return 'a new session on the freest account, picked when it lands';
    return chip.label ? `a new ${chip.label} session` : 'a new tmux session';
}

function chip_title(chip: LaunchChip): string {
    if (launch_directory.value && !payload.value?.launch_cwd) return 'Reload the parent app to launch in a selected directory';
    const profile = chip.profile;
    if (chip.kind === 'auto' && !auto_pick.value?.id) return 'AUTO: no agent profile can launch on this machine';
    if (profile && !profile.cli_found) return `${profile.label}: CLI not found on this machine`;
    const places = [launch_directory.value?.label ?? 'MAIN (the main checkout)'];
    if (worktrees_available.value) places.push('🏝 (its own worktree)');
    if (chip_offers_lead(chip)) places.push('COORDINATOR (it runs workers)');
    if (chip_offers_runner(chip)) places.push('RUNNER (in the script runner trial)');
    if (chip_offers_lead_runner(chip)) places.push('COORDINATOR+RUNNER (a coordinator in the trial)');
    const parts = [
        places.length > 1
            ? `Start ${chip_what(chip)} — then ${places.slice(0, -1).join(', ')} or ${places[places.length - 1]}`
            : `Start ${chip_what(chip)} and focus it`,
    ];
    if (chip.kind === 'auto' && auto_pick.value) parts.push(`now ${auto_pick.value.reason}`);
    if (!profile) return parts.join(' · ');
    if (profile.subscription) parts.push(`${profile.kind} ${profile.subscription}`);
    if (profile.capacity && profile.capacity !== 1) parts.push(`AUTO weight ×${profile.capacity}`);
    if (is_out(profile)) return [out_title(profile), ...parts].join(' · ');
    if (profile.five_hour_limit === false && five_hour(profile) === null) parts.push('no 5h cap');
    const week = weekly(profile);
    if (week !== null) parts.push(`week ${Math.round(week)}%${resets_label(profile.usage?.seven_day?.resets_at)}`);
    const used = five_hour(profile);
    if (used !== null) parts.push(`5h ${Math.round(used)}%${resets_label(profile.usage?.five_hour?.resets_at)}`);
    if (week !== null || used !== null) parts[parts.length - 1] += usage_age_label(profile.usage?.age_seconds);
    if (profile.hooks_ok === false) {
        parts.push(`status hooks out of date — run: tldrack profiles --install-hooks ${profile.id}`);
    }
    return parts.join(' · ');
}

function main_title(chip: LaunchChip): string {
    return `Start ${chip_what(chip)} in ${launch_directory.value?.path ?? 'the main checkout'} and focus it`;
}

function island_title(chip: LaunchChip): string {
    if (!island_launch.value) return island_hint.value;
    return `Start ${chip_what(chip)} in its own worktree, on a new branch — its edits land there, not in main`;
}

function runner_title(chip: LaunchChip): string {
    const who = chip.kind === 'auto' ? 'a new session on the freest eligible account' : chip_what(chip);
    return (
        `Start ${who} in ${launch_directory.value?.path ?? 'the main checkout'} in the script runner trial ` +
        '(experimental): it is told it may hand the rack one Node script (tldrack run). Sessions started anywhere else are not.'
    );
}

function lead_runner_title(chip: LaunchChip): string {
    if (!repository_launch.value) return repository_hint.value;
    return (
        `${lead_title(chip)} In the script runner trial (experimental): the coordinator may also hand the rack one Node ` +
        'script (tldrack run). Its workers are not in the trial.'
    );
}

function lead_title(chip: LaunchChip): string {
    if (!repository_launch.value) return repository_hint.value;
    const who = chip.kind === 'auto' ? 'the freest eligible account, picked when it lands' : (chip.label ?? 'this account');
    return `Start a coordinator on ${who}. It assigns plan steps to workers in separate worktrees and queues questions for you.`;
}

/** id → label, for the row chips. */
const profile_labels = computed<Map<string, string>>(() => new Map(profiles.value.map((p) => [p.id, p.label])));

/** The PROFILE column: drawn wherever there is a choice of account (the same
 *  test as the LAUNCH label), on every session row, default included. The rule
 *  since 2026-10-28: not only where a row DIFFERS from the default, because a
 *  blank there reads the same as "account unknown", and a column is read top to
 *  bottom, where A is the answer and not wallpaper. */
const show_profile_column = computed<boolean>(() => profiles.value.length >= 2);

/** The trailing cell (MODEL, then PROFILE) exists when either has something to print. */
const show_who_column = computed<boolean>(() => show_profile_column.value || rows.value.some((row) => row_model(row) !== null));

/** A row's model for the MODEL readout beside its account (`Fable 5.2`), or
 *  null: no model on record yet, or the one its profile already names (a profile
 *  label beside the model it is named for says one thing twice). */
function row_model(row: RackRow): string | null {
    if (!row.model || row.model === UNKNOWN_MODEL_LABEL) return null;
    const own = profiles.value.find((p) => p.id === row.profile)?.model_label;
    return row.model === own ? null : row.model;
}

/** The column's width in characters: the longest label the bridge lists, so a
 *  row's label sits at one x whatever the rack happens to be running. */
const profile_column_chars = computed<number>(() => Math.max(1, ...profiles.value.map((p) => p.label.length)));

/** A row's account, or null when the bridge attributes it to none — a session
 *  started outside the rack, or a profile id this bridge no longer lists. */
function row_profile_label(row: RackRow): string | null {
    return (row.profile && profile_labels.value.get(row.profile)) || null;
}

// ── kill arming ─────────────────────────────────────────────────────────
//
// EVERY ✕ asks twice: the first click arms, only a second one inside
// `KILL_ARM_MS` sends. The rule since 2026-11-02: a session closed by a stray
// click is the stronger argument than "a step on every row trains the confirm
// away". `↺ CLOSED N` still undoes a kill. No `window.confirm`: this component
// is also mounted in a frame, where a modal blocks the page.
//
// The armed label is `CLOSE?`: the operator's word for ending a session, and the one `↺ CLOSED`
// already uses for where it goes (`kill` stays the action's name on the wire). A cut-off turn
// (🪫 / 🔋 / 🛑) keeps its own tooltip, because the kill also drops its RESTORE offer.
const KILL_ARM_MS = 4000;
const complete_delete = useArmedAction(KILL_ARM_MS);
const complete_delete_armed = complete_delete.armed;
// Use the band's family classification before search, folds, and the row budget.
const complete_sessions = computed(() => {
    return rows.value.flatMap((row) => (is_session(row) && row.complete && row.session ? [row.session] : [])).sort();
});
const complete_delete_key = computed(() => JSON.stringify(complete_sessions.value));

function delete_all_complete(): void {
    if (frozen.value || !payload.value?.reachable || !complete_sessions.value.length) return;
    disarm_kill();
    complete_delete.press(complete_delete_key.value, () => {
        for (const session of complete_sessions.value) send('kill', session);
    });
}

/** Session whose ✕ is armed (`CLOSE?`), or null. */
const armed_kill = ref<string | null>(null);
let kill_arm_timer: ReturnType<typeof setTimeout> | null = null;

function disarm_kill(): void {
    if (kill_arm_timer) {
        clearTimeout(kill_arm_timer);
        kill_arm_timer = null;
    }
    armed_kill.value = null;
}

/** What this row's armed ✕ warns about. */
function kill_arm_reason(row: RackRow): 'cut_off' | 'kill' {
    return cut_off(row) ? 'cut_off' : 'kill';
}

function on_kill_click(row: RackRow): void {
    if (frozen.value || !row.session) return;
    complete_delete.disarm();
    if (armed_kill.value === row.session) {
        disarm_kill();
        send('kill', row.session);
        return;
    }
    disarm_kill();
    armed_kill.value = row.session;
    kill_arm_timer = setTimeout(() => {
        kill_arm_timer = null;
        armed_kill.value = null;
    }, KILL_ARM_MS);
}

// ── the ⚠️'s three answers ─────────────────────────────────────────────
//
// A press on ⚠️ opens its choices beside it, and only a second press acts, so a stray click on
// an 11px badge never answers Laya: ⏸ NOT NOW parks the loop (seen, nothing posted — its repeats
// draw nothing until you next prompt that session), ✗ NOT OPEN clears the ⚠️ and ✓ STILL OPEN
// keeps it, and each of those two is the operator's GRADE of that verdict. After a ✓ the turn has
// its grade, so the menu draws no second ✓; a turn the blind study holds takes no grade here and draws HELD, which is
// not a button: its mark is right beside it, and a way from there to the study would tie the two (`study.py`). This menu is the rack's one grading control: no second pair, no hover strip.
// Owners: `tldrack/attention.py` § 3 (the loop) and `open_work.py` § The operator's grade.
// Closes itself after `OPEN_WORK_MENU_MS`, on any rack update that retires the ⚠️, and on
// unmount: an armed state must not outlive its button (`engine/terminal/arm-logic.ts`).
const OPEN_WORK_MENU_MS = 4000;
/** Session whose ⚠️ answers are open, or null. */
const open_work_menu = ref<string | null>(null);
let open_work_menu_timer: ReturnType<typeof setTimeout> | null = null;

function close_open_work_menu(): void {
    if (open_work_menu_timer) {
        clearTimeout(open_work_menu_timer);
        open_work_menu_timer = null;
    }
    open_work_menu.value = null;
}

function toggle_open_work_menu(row: RackRow): void {
    if (frozen.value || !row.session) return;
    const was = open_work_menu.value === row.session;
    close_open_work_menu();
    if (was) return;
    open_work_menu.value = row.session;
    open_work_menu_timer = setTimeout(() => {
        open_work_menu_timer = null;
        open_work_menu.value = null;
    }, OPEN_WORK_MENU_MS);
}

function answer_open_work(row: RackRow, action: OpenWorkAnswer): void {
    close_open_work_menu();
    if (row.session) send(action, row.session);
}

// Worktree visibility: owned by engine/terminal/rack-view.ts — see RackPayload.worktrees.
const worktrees_available = computed<boolean>(() => payload.value?.worktrees !== undefined);

// ── devices ─────────────────────────────────────────────────────────────
//
// CPU and memory per machine, under the list. Absent `devices` is a bridge
// without the plugin: no section. Open/closed belongs to the payload's owner,
// because closing is what stops the sampling (`devices-client.ts`).
const device_rows = computed<DeviceRow[] | null>(() => payload.value?.devices ?? null);
// A closed section's alarm, in its head: owned by `rack-view.ts` `RackPayload.devices_flag` — see the note there.
const devices_flag = computed(() => payload.value?.devices_flag ?? null);
// Absent `missions` grows no section. Computed like `device_rows`: the section sits outside the
// template's payload branch, so it renders before a first payload exists.
const missions = computed(() => payload.value?.missions ?? null);
const mission_focused = computed(() => payload.value?.focused ?? null);
// Who can join a mission, under the names their rows wear.
const mission_sessions = computed(() =>
    (payload.value?.sessions ?? []).filter((row) => row.live).map((row) => ({ session: row.session, label: row.auto_name || row.session }))
);
function mission_title(session: string | undefined): string | null {
    return mission_row_title(payload.value?.missions, session);
}
// ── ADVERSARIAL REVIEW ────────────────────────────────────────────────────────
//
// What REVIEW does, and where a report opens: owned by `findings-window.ts` — see the note there. Which sessions have it:
// owned by `engine/terminal/rack-view.ts` `reviewable_lineage`.
function on_review(command: ReviewsCommand): void {
    press_review(command, send);
}
/** The rows REVIEW is drawn on: a turn still running has nothing finished to review. */
const review_rows = computed<Set<string>>(
    () =>
        new Set(
            (payload.value?.sessions ?? [])
                .filter((row) => row.state !== 'busy' && reviewable_lineage(payload.value, row.session) !== null)
                .map((row) => row.session)
        )
);
/** Each row's newest review, while it is about the work the row still shows. The rest are on the findings page. */
const row_reviews = computed(() => {
    const reviews = payload.value?.reviews;
    return new Map(
        (payload.value?.sessions ?? []).flatMap((row) => {
            const newest = row.live && row.lineage ? reviews?.recent.find(({ target }) => target.lineage === row.lineage?.id) : undefined;
            return newest && (newest.ended_at === null || newest.freshness.state !== 'stale') ? [[row.session, newest] as const] : [];
        })
    );
});
function send_mission(request: MissionRequest): void {
    send('mission', undefined, JSON.stringify(request));
}

// ── COORDINATOR decisions ──────────────────────────────────────────────────────
//
// The opened lead row's run, while a decision of it waits on the operator: the DECISIONS card,
// teleported like the next-step card. No open decision, no card — never an empty box.
const lead_card = computed<{ run: LeadRun; decisions: Decision[] } | null>(() => {
    const data = payload.value;
    if (!data?.lead || !data.focused) return null;
    const run = led_run(data.lead, data.sessions.find((row) => row.session === data.focused)?.lead);
    const decisions = run ? open_decisions(run) : [];
    return run && decisions.length > 0 ? { run, decisions } : null;
});
function step_warning_of(row: RackRow) {
    return row.dim ? null : step_warning(payload.value?.lead, row.lead);
}

// ── COORDINATOR STALLED ────────────────────────────────────────────────────────
//
// A wake overdue past the bridge's threshold: owned by bridge/tldrack/lead/stall.py — see the note there. A live
// lead's row carries it; a run whose lead is gone is drawn on that lead's ended row and its ↺ rows.
const leadless_stalled = computed(() => leadless_stalls(payload.value?.lead));
// Ended rows only: a live row without the lead role is someone else wearing the name.
const ended_sessions = computed(() => new Set((payload.value?.sessions ?? []).filter((s) => !s.live).map((s) => s.session)));
function stall_of(row: RackRow): LeadStalled | null {
    if (row.lead) return row.lead.stalled ?? null;
    if (!row.session || !ended_sessions.value.has(row.session)) return null;
    return leadless_stalled.value.get(row.session) ?? null;
}
// ── HELD ────────────────────────────────────────────────────────────────
//
// The operator's hold on a run, with its age and what waits behind it: owned by bridge/tldrack/lead/runs.py § A HELD
// RUN — see the note there. Drawn on the same rows as COORDINATOR STALLED, so a forgotten hold never reads as a calm run.
const leadless_held = computed(() => leadless_holds(payload.value?.lead));
function hold_of(row: RackRow): LeadHold | null {
    if (row.lead) return row.lead.hold ?? null;
    if (!row.session || !ended_sessions.value.has(row.session)) return null;
    return leadless_held.value.get(row.session) ?? null;
}
// The tooltip says how long, and HELD's tag its age: `now_s` moves on every payload, and on this timer while any
// stall or hold is drawn, so the minutes never freeze between payloads.
const STALL_TOOLTIP_MS = 30_000;
const any_stall = computed(
    () =>
        leadless_stalled.value.size > 0 || leadless_held.value.size > 0 || rows.value.some((row) => !!row.lead?.stalled || !!row.lead?.hold)
);
let stall_timer: ReturnType<typeof setInterval> | null = null;
function clear_stall_timer(): void {
    if (stall_timer !== null) clearInterval(stall_timer);
    stall_timer = null;
}
watch(
    any_stall,
    (on) => {
        clear_stall_timer();
        if (on)
            stall_timer = setInterval(() => {
                now_s.value = Date.now() / 1000;
            }, STALL_TOOLTIP_MS);
    },
    { immediate: true }
);
// ── the PLAN card ───────────────────────────────────────────────────────
//
// What the opened row follows: its run's plan for a lead or a worker, else the plan the session last
// pushed. Drawn without being asked for, and gone for a row that follows nothing: never an empty box.
const plan_view = computed<PlanCardView | null>(() => {
    const data = payload.value;
    const row = data?.focused ? data.sessions.find((session) => session.session === data.focused) : undefined;
    return row ? plan_card(followed_plan(data?.plans, data?.lead, row)) : null;
});
// The one row with no plan that still gets a line: a lead with no run yet, which is asking for a plan
// right now (`PlanPick.vue`). Only while the bridge serves plans at all.
const plan_pick = computed<boolean>(() => {
    const data = payload.value;
    const row = data?.focused ? data.sessions.find((session) => session.session === data.focused) : undefined;
    return !!data?.plans && !!row?.lead && !row.lead.run && !plan_view.value;
});
function complete_plan(request: PlanCompleteRequest): void {
    send('plan_complete', undefined, JSON.stringify(request));
}
function send_decision(request: DecisionRequest): void {
    send('lead_decision', undefined, JSON.stringify(request));
}
/** POP OUT on the card: every waiting decision, whole and at reading size, in one window that a second
 *  press brings forward. It reads the bridge itself: owned by `decisions/DecisionsPage.vue` — see the note there. */
function open_decisions_window(): void {
    window.open(new URL(DECISIONS_PAGE, window.location.href).href, 'tldrack-decisions');
}
const devices_open = computed<boolean>(() => payload.value?.devices_open !== false);
// Presentation only: DEVICES still owns sampling. Remember the optional breakdown on this device.
const MEMORY_OPEN_KEY = 'tldrack:rack-memory-open';
const memory_open = ref(false);
try {
    memory_open.value = localStorage.getItem(MEMORY_OPEN_KEY) === '1';
} catch {
    /* Storage unavailable: start folded. */
}
function toggle_memory(): void {
    memory_open.value = !memory_open.value;
    try {
        localStorage.setItem(MEMORY_OPEN_KEY, memory_open.value ? '1' : '0');
    } catch {
        /* The choice still lasts this page. */
    }
}
// A compute host's JOBS (what it runs: `device-readout.ts` `DeviceJobs`). Presentation only, like the memory
// breakdown: the list folds, each job opens to its processes, and both are remembered on this device.
const JOBS_OPEN_KEY = 'tldrack:rack-jobs-open';
const JOBS_EXPANDED_KEY = 'tldrack:rack-jobs-expanded';
/** Open jobs remembered; past this, the oldest are forgotten. */
const JOBS_EXPANDED_MAX = 24;
function read_expanded_jobs(raw: string | null): Set<string> {
    try {
        const keys: unknown = JSON.parse(raw ?? '[]');
        return new Set(Array.isArray(keys) ? keys.filter((key): key is string => typeof key === 'string') : []);
    } catch {
        return new Set();
    }
}
const jobs_open = ref(false);
const expanded_jobs = ref<Set<string>>(new Set());
try {
    jobs_open.value = localStorage.getItem(JOBS_OPEN_KEY) === '1';
    expanded_jobs.value = read_expanded_jobs(localStorage.getItem(JOBS_EXPANDED_KEY));
} catch {
    /* Storage unavailable: start folded. */
}
function toggle_jobs(): void {
    jobs_open.value = !jobs_open.value;
    try {
        localStorage.setItem(JOBS_OPEN_KEY, jobs_open.value ? '1' : '0');
    } catch {
        /* The choice still lasts this page. */
    }
}
function toggle_job(key: string): void {
    const next = new Set(expanded_jobs.value);
    if (!next.delete(key)) next.add(key);
    expanded_jobs.value = new Set([...next].slice(-JOBS_EXPANDED_MAX));
    try {
        localStorage.setItem(JOBS_EXPANDED_KEY, JSON.stringify([...expanded_jobs.value]));
    } catch {
        /* The choice still lasts this page. */
    }
}

// ── closed ──────────────────────────────────────────────────────────────
//
// ↺ CLOSED: the undo for a ✕. Absent `closed` is a bridge with nothing to offer
// (or one that predates `POST /reopen`): no button. The list and its open state
// belong to the payload's owner (`closed-client.ts`), which reads the bridge.
const closed_view = computed(() => payload.value?.closed ?? null);
/** Ages are taken when the payload lands, which is often enough for `12m`. */
const closed_rows = computed<ClosedRowView[]>(() => closed_rows_view(closed_view.value?.rows ?? [], Date.now()));
const restorable_view = computed(() => closed_view.value?.restorable ?? null);
const restorable_rows = computed<RestorableRowView[]>(() => restorable_rows_view(restorable_view.value?.rows ?? [], Date.now()));
const restorable_ok = computed<number>(() => restorable_rows.value.filter((row) => row.ok).length);
const closed_busy = computed<boolean>(() => closed_view.value?.reopening !== undefined || restorable_view.value?.restoring !== undefined);
/** The header button leads with what a reboot took down: that is the one the operator came for. */
const closed_button_label = computed<string>(() => {
    const view = closed_view.value;
    if (!view) return '';
    const r = view.restorable?.count ?? 0;
    return r > 0 ? `↺ RESTORE ${r}` : `↺ CLOSED ${view.count}`;
});
const closed_button_title = computed<string>(() => {
    const view = closed_view.value;
    if (!view) return '';
    if (view.open) return 'Hide the sessions that can come back';
    const r = view.restorable?.count ?? 0;
    const restore = r > 0 ? `${r} were running when the machine went down — restore them where they were, conversation and all` : '';
    const closed = view.count > 0 ? `${view.count} recently closed — reopen one where it was` : '';
    return [restore, closed].filter(Boolean).join(' · ');
});
// RESTORE ALL starts every agent at once: armed, like CLOSE ALL, and on the same timer.
const restore_all = useArmedAction(KILL_ARM_MS);
const restore_all_armed = restore_all.armed;
const restorable_all_armed_now = computed<boolean>(() => restore_all_armed.value === `restore:${restorable_ok.value}`);
function press_restore_all(): void {
    if (frozen.value || closed_busy.value || restorable_ok.value === 0) return;
    restore_all.press(`restore:${restorable_ok.value}`, () => send('restore'));
}

const worktree_by_session = computed<Map<string, WorktreeRow>>(() => {
    const map = new Map<string, WorktreeRow>();
    const worktrees = payload.value?.worktrees ?? [];
    // Every managed row under its own derived name first — a row mid-create has
    // no tmux session yet and must still be findable by the ladder below.
    for (const row of worktrees) map.set(row.session, row);
    // Session-to-worktree matching: owned by rack-view.ts.
    for (const session of payload.value?.sessions ?? []) {
        if (map.has(session.session)) continue;
        const row = worktree_for_session(session, worktrees);
        if (row) map.set(session.session, row);
    }
    return map;
});

/**
 * The create readout for a row, or null.
 *
 * `+ WORKTREE` is not instant — `git worktree add`, then a bootstrap that runs
 * a `tsc` emit, then the tmux spawn — and with no readout the first run reads
 * as a button that did nothing. The plugin reports which step it is on; this
 * turns that into a label and a determinate meter.
 *
 * ONE cause, ONE indicator: this drives the rack row and nothing else, so a
 * create never puts two progress marks on screen at once.
 */
const create_view_by_session = computed<Map<string, CreateStepView>>(() => {
    const map = new Map<string, CreateStepView>();
    for (const row of payload.value?.worktrees ?? []) {
        const view = create_step_view(row);
        if (view) map.set(row.session, view);
    }
    return map;
});

/** A MAP LOOKUP, not a rebuild. The template reads this several times per row,
 *  and `create_step_view` allocates, so calling it per binding per render is
 *  cost for nothing. */
function create_view(session: string | null | undefined): CreateStepView | undefined {
    return session ? create_view_by_session.value.get(session) : undefined;
}

/** A create that FAILED — the plugin expires these, so it is not permanent. */
const create_error_by_session = computed<Map<string, string>>(() => {
    const map = new Map<string, string>();
    for (const row of payload.value?.worktrees ?? []) {
        if (row.create_status === 'error') map.set(row.session, row.create_error ?? 'create failed');
    }
    return map;
});

function create_failure(session: string | null | undefined): string | undefined {
    return session ? create_error_by_session.value.get(session) : undefined;
}

/** The branches the plugin manages in the repository 🏝 would start in — what `auto_branch` must not hand out
 *  twice. Every repository's when 🏝 names none (a row from an older plugin carries no key either). */
const known_branches = computed<ReadonlySet<string>>(() => {
    const key = island_repo.value?.key;
    const rows = (payload.value?.worktrees ?? []).filter((row) => !key || !row.repo || row.repo === key);
    return new Set(rows.map((row) => row.branch));
});

// The worktree button: PR, or CLEAN once the branch has landed
// (`rack-view.ts::worktree_button_kind` owns which). Both arm twice, in the same
// hand-rolled shape as the ✕ above: PR PUSHES TO GITHUB and opens a public pull
// request, CLEAN kills the session and deletes a branch — neither is undone by a
// click. No `window.confirm`: this component is also mounted in a frame, where a
// modal blocks the page.
const WORKTREE_ARM_MS = 4000;
/** The armed worktree button, keyed by KIND too — `worktree_button_view` owns why. */
const armed_worktree = ref<{ session: string; path: string; kind: WorktreeButtonKind } | null>(null);
let worktree_arm_timer: ReturnType<typeof setTimeout> | null = null;

function disarm_worktree(): void {
    if (worktree_arm_timer) {
        clearTimeout(worktree_arm_timer);
        worktree_arm_timer = null;
    }
    armed_worktree.value = null;
}

/** Each worktree row's button, built once per change rather than per binding —
 *  the same reason `create_view` is a map lookup. */
const worktree_buttons = computed<Map<string, WorktreeButtonView>>(() => {
    const map = new Map<string, WorktreeButtonView>();
    const armed = armed_worktree.value;
    for (const [session, row] of worktree_by_session.value) {
        map.set(session, worktree_button_view(row, armed?.session === session && armed.path === row.path ? armed.kind : null));
    }
    return map;
});

/** Is this row's worktree button armed AS the kind it shows now? */
function worktree_armed(session: string): boolean {
    const armed = armed_worktree.value;
    return (
        armed?.session === session &&
        armed.path === worktree_by_session.value.get(session)?.path &&
        armed.kind === worktree_buttons.value.get(session)?.kind &&
        worktree_buttons.value.get(session)?.press === 'arm'
    );
}

/**
 * The worktree button. `PR ↗` opens the pull request on GitHub, one press, no arm:
 * it writes nothing. Otherwise the first press arms and the second sends — `pr`
 * (commit, push, open the PR) or `cleanup` (kill, remove the tree, delete the
 * branch) — to the bridge.
 */
function on_worktree_click(session: string): void {
    if (frozen.value) return;
    const view = worktree_buttons.value.get(session);
    const row = worktree_by_session.value.get(session);
    if (!view || !row || view.press === 'none') return;
    if (view.press === 'open') {
        disarm_worktree();
        if (view.url) window.open(view.url, '_blank', 'noopener');
        return;
    }
    if (worktree_armed(session)) {
        disarm_worktree();
        send(view.kind, session, row.path);
        return;
    }
    disarm_worktree();
    armed_worktree.value = { session, path: row.path, kind: view.kind };
    worktree_arm_timer = setTimeout(() => {
        worktree_arm_timer = null;
        armed_worktree.value = null;
    }, WORKTREE_ARM_MS);
}

/**
 * Which action buttons a row actually shows.
 *
 * `✎` is never one of them here: the boxed session name IS the rename control
 * on this surface (see § rename), and a pencil beside it would be a second door
 * to the same act inside one row. `rename` in `row.actions` only says the
 * name box may edit (`can_rename`).
 *
 * `▶` is not one either, for the same reason: a press anywhere on the row shows
 * it in the terminal (the row's own `@click`, and the name: `on_name_click`), so
 * a button for it is a second door that costs a hover and an aim. `focus` stays
 * in `row.actions` for the surfaces with no row to press (the office's menu).
 */
type StripAction = Exclude<RackActionId, 'rename' | 'focus'>;
function visible_actions(row: RackRow): StripAction[] {
    // A `RackActionId` subtype, not `string[]`: a `string` would let anything through to `send()`.
    return row.actions.filter((action): action is StripAction => action !== 'rename' && action !== 'focus');
}

function suggest_close(row: RackRow): boolean {
    return (
        !!row.plan_handoff &&
        (row.state === 'free' || row.state === 'done') &&
        !row.open_work &&
        !row.work_done?.answer &&
        !row.stop_failure &&
        !row.island
    );
}

/** Tooltip for a row's action button. Out of the template because the ✕ has
 *  three states, which is past what a nested ternary there can carry. */
function action_title(row: RackRow): string {
    const stopped = cut_off(row);
    if (stopped && kill_arm_reason(row) === 'cut_off') {
        return armed_kill.value === row.session
            ? `Confirm: closes '${row.session}' with its turn unfinished`
            : `Close this session — its turn was cut off (${stop_failure_title(stopped, now_s.value)}), so this asks twice`;
    }
    if (row.exited) {
        return armed_kill.value === row.session
            ? `Confirm: closes '${row.session}'`
            : 'Close this ended job — nothing runs in it, only its log goes — press twice';
    }
    return armed_kill.value === row.session ? `Confirm: closes '${row.session}'` : 'Close this session — press twice';
}

// ── label ───────────────────────────────────────────────────────────────
//
// The operator's feedback on what the rack drew for one session: Laya's ✅ / 💬 / ⚠️ on its turn ends,
// and the auto name Haiku gave it. Both are graded on the Laya REVIEW page, opened here narrowed to this
// session (`laya-review/open.ts` owns the address). `since` is the session's tmux start, so a reused
// `vc-N` brings none of an older session's turns. Read-only until a grade is pressed there, so one press
// is enough — nothing here to arm.

/** Why a press did nothing, per session, until the next press: a blocked popup is the one way it fails. */
const label_blocked = ref<string | null>(null);

function label_title(row: RackRow): string {
    if (label_blocked.value === row.session) return 'The browser blocked the REVIEW window: allow popups for this page, then press again';
    return 'Label this session: were its ✅ 💬 ⚠️ marks right, and does its name fit? Opens Laya REVIEW';
}

function open_label(row: RackRow): void {
    if (!row.session) return;
    const opened = open_laya_review(undefined, 'recent', { session: { name: row.session, since: row.created_at ?? null } });
    label_blocked.value = opened === 'blocked' ? row.session : null;
}

// ── rename ──────────────────────────────────────────────────────────────
//
// Edited INLINE, not in a modal. This component is mounted in more than one
// kind of document (the rack page, a frame in a host), and a framed one cannot
// reach its host's overlays, so a shared inline editor is the only version that
// behaves identically in both.
//
// The door is the session name itself, drawn as a box: a click INSIDE the box
// edits, a click anywhere else on the row selects. Right-click on the row is
// the accelerator. Focus surviving the rename is the host's job
// (`engine/terminal/rename-tracker.ts`).

/** A live row whose name can be edited — dead rows are kill-only. */
function can_rename(row: RackRow): boolean {
    return row.kind === 'session' && !!row.session && row.actions.includes('rename');
}

/** The name box is locked while `/spawn` is still building the session or the
 *  live pane is still loading it — `agent-rack/pane-settle.ts` owns why. */
function name_locked(row: RackRow): boolean {
    const data = payload.value;
    return !!row.session && (row.session === data?.spawning || row.session === data?.pane_loading);
}

/** The name is a rename door only on the row the terminal shows; on every other row it is part
 *  of the row, and a press switches to it (`on_name_click`). A dim row has no terminal to show. */
function name_renames(row: RackRow): boolean {
    return (!props.board && row.focused === true) || row.dim === true;
}

function selected_row(row: RackRow): boolean {
    return props.board ? row.playbook_group?.playbook === props.board.playbook : !!row.focused;
}

function show_board(target: RackBoard): void {
    (props.open_board ?? open_group_board)(target);
}

function press_row(row: RackRow): void {
    const group = row.playbook_group;
    if (group) show_board({ playbook: group.playbook, run: group.run?.id });
    else if (row.kind === 'session' && !row.dim && row.session && editing.value !== row.session) send('select', row.session);
}

function group_mark_title({ title, run }: PlaybookGroup): string {
    return `Playbook '${title}'${run ? `, ${run.done} of ${run.total} steps done` : ''} · click to open its board`;
}
function playbook_mark_title({ title }: PlaybookSession): string {
    return `${AGENT_ROLE_LABELS.playbook} of '${title}' · click to open its board`;
}

function name_title(row: RackRow): string {
    if (row.session === payload.value?.spawning) return 'Starting — rename once the terminal is up';
    const named = row.auto_name ? `${row.playbook ? 'Named by its playbook step' : 'Auto-named by topic'} · ${row.session} · ` : '';
    if (!name_renames(row)) return `${named}Click to show '${row.session}' in the terminal · click again, or right-click, to rename`;
    return name_locked(row) ? `${named}Click to rename once the terminal is up` : `${named}Click to rename '${row.session}'`;
}

/** The inline detail after a session row's name: model (where unusual), a
 *  service readout, background jobs. The context reading and the attention
 *  message have places of their own — the ctx column and the second line. */
function detail_segments(row: RackRow): RowSegment[] {
    return row.segments?.filter((segment) => !segment.name && !segment.role) ?? [];
}

/** The segment a session row puts in `role`'s place, or null. */
function role_segment(row: RackRow, role: NonNullable<RowSegment['role']>): RowSegment | null {
    return row.segments?.find((segment) => segment.role === role) ?? null;
}

/** The mark's tooltip: its state, then the model the row text may have left
 *  out as the usual one (`usual_model_label`). */
function mark_title(row: RackRow): string {
    return row.model ? `${dot_title(row)} · ${row.model}` : dot_title(row);
}

/** Session whose row is currently an input, or null. */
const editing = ref<string | null>(null);
const draft = ref('');
/** Inline validation copy; nulled whenever the draft becomes valid again. */
const rename_error = ref<string | null>(null);
const rename_input = ref<HTMLInputElement | null>(null);
/** Row order captured when the rename opened; null otherwise. Why the list
 *  holds still: owned by `multi-terminal-layout.ts` `hold_row_order`. */
const held_order = ref<string[] | null>(null);
/** A press landed outside the box since it last took focus or a key. */
let pressed_away = false;

// ── stars ───────────────────────────────────────────────────────────────
//
// The operator's own mark on a row, and the one filter that goes with it. What a star is: owned by
// `star-client.ts` — see the note there. The filter is drawn only while something is starred, and
// it is not remembered: a list that opens already narrowed reads as sessions gone missing.
const starred_only = ref(false);
const starred_total = computed<number>(() => starred_count(rows.value));
watch(starred_total, (total) => {
    if (!total) starred_only.value = false;
});

// ── PR stages ───────────────────────────────────────────────────────────
//
// Which sessions still need a PR, a fix, a merge or a clean-up: owned by `engine/terminal/pr-stage.ts` — see the note
// there. Counted over every session, folded or not. Not remembered, for the star filter's reason; and it lets go when
// the last session leaves the stage (the last PR merged), as that one does.
const stage_only = ref<PrStage | null>(null);
function stage_of(row: RackRow): PrStage | null {
    const worktree = row.kind === 'session' && row.session ? worktree_by_session.value.get(row.session) : undefined;
    return row_stage(row.island, worktree && worktree_button_kind(worktree));
}
const stage_counts = computed(() => count_stages(rows.value, stage_of));
watch(
    () => stage_only.value !== null && stage_counts.value[stage_only.value] === 0,
    (gone) => {
        if (gone) stage_only.value = null;
    }
);

/** The row draws the star: a starred row always (so it can be cleared), else a live agent row. */
function shows_star(row: RackRow): boolean {
    return star_known(row) && (row.starred || can_rename(row));
}

function toggle_star(row: RackRow): void {
    if (row.session) send('star', row.session, star_value(row.starred !== true));
}

// ── pauses ──────────────────────────────────────────────────────────────
//
// The operator sets a session aside; the PAUSED band holds it. What a pause is: owned by
// `pause-client.ts` — see the note there. A paused row's ⏸ resumes it in one press; an unpaused
// row's opens the menu of how long, whose first choice holds until resumed.
const pause_panel_prefix = useId();

/** The row draws ⏸: a paused row always (so it can be resumed), else a live agent row. */
function shows_pause(row: RackRow): boolean {
    return pause_known(row) && (row.paused || can_rename(row));
}

function resume_session(row: RackRow): void {
    if (row.session) send('pause', row.session, pause_value(null));
}

function pause_session(row: RackRow, choice: string, event: Event): void {
    if (row.session) send('pause', row.session, pause_value(choice));
    ((event.currentTarget as HTMLElement | null)?.closest('[popover]') as HTMLElement | null)?.hidePopover?.();
}

// ── family folds ──────────────────────────────────────────────────────────
//
// A family drawn as one row. What a fold is, and its four rules: owned by `family-fold.ts` — see the note there.
const fold_choices = ref<Map<string, boolean>>(new Map());
try {
    fold_choices.value = read_fold_choices(localStorage.getItem(FAMILY_FOLD_KEY));
} catch {
    /* Storage unavailable: the defaults only. */
}
function save_fold_choices(next: Map<string, boolean>): void {
    fold_choices.value = next;
    try {
        localStorage.setItem(FAMILY_FOLD_KEY, write_fold_choices(next));
    } catch {
        /* The choice still lasts this page. */
    }
}
/** FIND, ★ and a PR stage open every family (rule 4), so nothing reads as folded while one narrows the list. */
const folded = computed<Set<string>>(() =>
    filter_active.value ? new Set() : folded_families(rows.value, payload.value?.task_groups, fold_choices.value)
);
function is_folded(row: RackRow): boolean {
    return !!row.node_id && folded.value.has(row.node_id);
}
function fold_word(row: RackRow): string {
    return `${is_folded(row) ? 'Open' : 'Fold'} ${row.playbook_group || row.plan_handoff ? 'sessions' : 'workers'}`;
}
function toggle_family(row: RackRow): void {
    if (row.node_id) save_fold_choices(choose_fold(fold_choices.value, row.node_id, !is_folded(row)));
}
function asks_now(row: RackRow): boolean {
    return row_asks(row, payload.value?.task_groups);
}
/** What a fold must not hide: owned by `family-fold.ts` (rule 1) — see the note there. */
const asks_through_fold = computed(() => fold_asks(rows.value, payload.value?.task_groups));
const fold_readouts = computed<Map<string, FamilyFoldReadout>>(
    () =>
        new Map(
            rows.value.flatMap((row) =>
                row.kind === 'session' && !row.playbook_group && row.node_id && folded.value.has(row.node_id)
                    ? [[row.node_id, family_readout(row, rows.value, payload.value?.task_groups, asks_through_fold.value)] as const]
                    : []
            )
        )
);
// Forget a family's choice once it has been gone a while, read against every session (not the row budget) and
// only from a bridge that answered: an unreachable one lists nothing, which is not every family closing.
const fold_absent = new Map<string, number>();
watch(rows, (list) => {
    if (!payload.value?.reachable || !fold_choices.value.size) return;
    const kept = prune_fold_choices(fold_choices.value, list, Date.now(), fold_absent);
    if (kept) save_fold_choices(kept);
});

/** What the list renders: the live rows, in the held order while renaming. */
const shown_rows = computed<RackRow[]>(() => {
    const grouped = attention_rows(
        rows.value,
        asks_now,
        session_directories.value,
        filter_active.value
            ? {}
            : {
                  directories: directory_folds.value,
                  services: !services_open.value,
                  completed: !complete_open.value,
                  paused: !paused_open.value,
              }
    );
    // ★ and the PR stage narrow first, so FIND then searches inside them.
    const starred = starred_only.value ? starred_rack_rows(grouped) : grouped;
    const base = stage_only.value ? only_rack_rows(starred, (row) => stage_of(row) === stage_only.value) : starred;
    const visible = session_search.value.trim()
        ? search_rack_rows(base, session_search.value, chat_matches.value)
        : filter_active.value
          ? base
          : fold_rows(base, folded.value, asks_through_fold.value);
    return held_order.value ? hold_row_order(held_order.value, visible) : visible;
});
const list_el = ref<HTMLElement | null>(null);
const jump = ref('');
function measure_current(): void {
    const list = list_el.value;
    const row = list?.querySelector('.row--focused');
    if (!row || !list?.clientHeight) {
        jump.value = '';
        return;
    }
    const bounds = list.getBoundingClientRect(),
        rect = row.getBoundingClientRect();
    const head = list.querySelector('.row--directory')?.clientHeight ?? 0;
    jump.value = rect.bottom <= bounds.top + head ? '↑' : rect.top >= bounds.bottom ? '↓' : '';
}
function reveal_current(): void {
    list_el.value?.querySelector('.row--focused')?.scrollIntoView({ block: 'center' });
}
watch(list_el, (list, _, cleanup) => {
    if (!list) return;
    // Showing the shortcut resizes this list. Measure after the observer finishes delivering this frame.
    let frame: number | undefined;
    const resize = new ResizeObserver(() => {
        if (frame === undefined)
            frame = requestAnimationFrame(() => {
                frame = undefined;
                measure_current();
            });
    });
    resize.observe(list);
    cleanup(() => {
        resize.disconnect();
        if (frame !== undefined) cancelAnimationFrame(frame);
    });
});
watch(() => shown_rows.value.findIndex(selected_row), measure_current, { flush: 'post' });
const pr_panel_prefix = useId();
const row_groups = computed(() => {
    const groups = payload.value?.task_groups;
    const parents = new Map<string, { groups: ReturnType<typeof groups_for_parent>; blocked: number }>();
    if (groups?.length) {
        for (const row of shown_rows.value) {
            if (!row.node_id) continue;
            const own = groups_for_parent(groups, row.node_id);
            if (own.length) parents.set(row.node_id, { groups: own, blocked: own.reduce((sum, group) => sum + group.blockers, 0) });
        }
    }
    return parents;
});
/** The PRs panel's key, or null when the row has none to list: a parent's workers' PRs, or several of the
 *  session's own. One PR is the usual case and the PR button's job, so it adds nothing to the row. */
function pr_panel_key(row: RackRow): string | null {
    if (row.node_id && row_groups.value.has(row.node_id)) return row.node_id;
    return row.pr_links ? (row.node_id ?? row.session ?? null) : null;
}
// A suggested next step that reached the screen is reported `shown`, once per hash (§ suggested next step).
watch(shown_rows, report_shown, { immediate: true });
// The box's text goes to the host on every keystroke; the host debounces (`chat-search.ts`). A host
// that comes back without the question (the main window reloaded under a satellite) is asked again,
// once per loss — never per poll.
watch(session_search, (text) => send('search', undefined, text));
watch(
    () => !!chat_query(session_search.value) && !!payload.value && !payload.value.chat_search,
    (lost) => {
        if (lost) send('search', undefined, session_search.value);
    }
);
watch(
    [complete_delete_key, frozen, () => payload.value?.reachable],
    () =>
        complete_delete.retain(
            !frozen.value && payload.value?.reachable && complete_sessions.value.length ? [complete_delete_key.value] : []
        ),
    { flush: 'sync' }
);

/**
 * A press on a session's name. The first press on a row the terminal does not show switches to
 * it, exactly like a press anywhere else on the row; a press on the name of the row it does
 * show, or the second press of a double-click (`detail`), renames.
 *
 * A switch locks the name while the pane loads (`pane-settle.ts` owns why), which is exactly
 * when the second press of a double-click lands, sometimes before the switch has even come back
 * in the payload. That press is QUEUED rather than lost, and the box opens when the pane has
 * settled. Only the lock LIFTING opens it: the row turning focused is one payload ahead of its
 * lock. A press anywhere but a name drops the queue; under a host that never reports a loading
 * pane it simply waits there, and the next press on the name renames.
 */
const rename_queued = ref<string | null>(null);
function on_name_click(row: RackRow, event: MouseEvent): void {
    const session = row.session;
    if (frozen.value || !session) return;
    if (!name_renames(row)) {
        rename_queued.value = event.detail > 1 ? session : null;
        if (event.detail < 2) send('select', session);
    } else if (session === payload.value?.pane_loading) {
        rename_queued.value = session;
    } else {
        start_rename(session);
    }
}
watch(
    () => payload.value?.pane_loading,
    (loading, was) => {
        const session = rename_queued.value;
        if (session === null || was !== session || loading === session) return;
        rename_queued.value = null;
        if (rows.value.some((row) => row.session === session && name_renames(row))) start_rename(session);
    }
);

function start_rename(session: string | undefined): void {
    if (frozen.value || !session) return;
    // The right-click accelerator reaches here without the button's `:disabled`.
    if (session === payload.value?.spawning || session === payload.value?.pane_loading) return;
    // `v-if="… && editing !== row.session"` UNMOUNTS the armed ✕ without
    // touching `armed_kill`, so cancelling the rename inside the 4s window would
    // bring back a still-armed button and the next single click would confirm
    // (`engine/terminal/arm-logic.ts` owns the rule). The worktree button sits
    // in the same unmounted strip.
    disarm_kill();
    disarm_worktree();
    editing.value = session;
    held_order.value = attention_rows(rows.value, asks_now, session_directories.value).map(rack_row_key);
    pressed_away = false;
    const title = rows.value.find((row) => row.session === session)?.auto_name;
    draft.value = title?.replace(/[^A-Za-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '') || session;
    rename_error.value = null;
    void nextTick(() => rename_input.value?.select());
}

function cancel_rename(): void {
    editing.value = null;
    held_order.value = null;
    rename_error.value = null;
}

/** Capture phase, on the document: a press anywhere but the box is the operator
 *  leaving it — the rename box, or an open LAUNCH fork. Mouse too, because a
 *  host that proxies input into the frame synthesizes mouse events. */
function on_document_press(event: Event): void {
    if (editing.value !== null && event.target !== rename_input.value) pressed_away = true;
    if (rename_queued.value !== null && !(event.target as Element | null)?.closest?.('.row__name')) rename_queued.value = null;
    // Its own slot is exempt: the chip's click toggles the fork itself.
    if (fork_key.value !== null && !(event.target as Element | null)?.closest?.('.rack__launch-slot--open')) {
        close_fork();
    }
}

function on_rename_focus(): void {
    pressed_away = false;
}

/**
 * Only the operator ends a rename. A blur can also come from the row's node being
 * RE-INSERTED during a render — which the held order prevents, and this
 * forgives if anything else ever does it — so the verdict waits for the render
 * flush, then reads where focus went: another control, another document (the
 * terminal pane included), a press outside the box, or the row gone → cancel,
 * as ever; nowhere (`body`), with no press → put the caret back.
 */
function on_rename_blur(): void {
    const session = editing.value;
    if (!session) return;
    const input = rename_input.value;
    const selectionStart = input?.selectionStart ?? null;
    const selectionEnd = input?.selectionEnd ?? null;
    const selectionDirection = input?.selectionDirection ?? null;
    void nextTick(() => {
        if (editing.value !== session) return;
        const el = rename_input.value;
        const active = document.activeElement;
        const involuntary = !pressed_away && !!el?.isConnected && document.hasFocus() && (active === null || active === document.body);
        if (!involuntary || !el) {
            cancel_rename();
            return;
        }
        el.focus({ preventScroll: true });
        el.setSelectionRange(selectionStart, selectionEnd, selectionDirection ?? undefined);
    });
}

/**
 * ONE keydown listener rather than stacked `.enter` / `.esc` modifiers.
 *
 * Two `@keydown` bindings on one element rely on the compiler merging them into
 * a handler array; a single handler with `.stop` cannot be broken that way. The
 * `.stop` itself is the load-bearing part — the row's own `@click`/keyboard
 * path would otherwise re-point the live terminal while the operator is typing.
 */
function on_rename_key(event: KeyboardEvent): void {
    pressed_away = false;
    if (event.key === 'Enter') {
        event.preventDefault();
        commit_rename();
    } else if (event.key === 'Escape') {
        event.preventDefault();
        cancel_rename();
    }
}

function commit_rename(): void {
    const session = editing.value;
    if (!session) return;
    const name = draft.value.trim();
    if (!name || (name === session && !rows.value.some((row) => row.session === session && row.auto_name))) {
        cancel_rename();
        return;
    }
    // Validated here as well as on the bridge (which re-checks the shape and its own
    // plugins' prefixes): catching it locally means no round trip and the input stays
    // open on the bad name instead of collapsing back to the old one.
    const refused = session_name_error(name, session);
    if (refused) {
        rename_error.value = refused;
        return;
    }
    send('rename', session, name);
    cancel_rename();
}

let unsubscribe: (() => void) | null = null;
let metric_timer: ReturnType<typeof setInterval> | null = null;
onMounted(() => {
    metric_timer = setInterval(metric_recorder.tick, 15_000);
    document.addEventListener('visibilitychange', metric_recorder.tick);
    window.addEventListener('focus', metric_recorder.tick);
    window.addEventListener('blur', metric_recorder.tick);
    window.addEventListener('pagehide', metric_recorder.stop);
    document.addEventListener('pointerdown', on_document_press, true);
    document.addEventListener('mousedown', on_document_press, true);
    window.addEventListener('storage', on_storage);
    unsubscribe = props.transport.subscribe((next) => {
        const focus_changed = payload.value?.focused !== next.focused;
        if (focus_changed) metric_recorder.stop();
        payload.value = next;
        if (focus_changed) metric_recorder.tick();
        now_s.value = Date.now() / 1000;
        office_relay.push(next);
        // A rack update can retire the armed row out from under the arm (the
        // session died, or someone else killed it). An armed state that outlives
        // its button turns the NEXT single click into a confirmed one.
        if (armed_kill.value && !rows.value.some((row) => row.session === armed_kill.value)) {
            disarm_kill();
        }
        // The ⚠️ menu, by the same rule: its ⚠️ left (a new turn, parked elsewhere, the row died).
        if (open_work_menu.value && !rows.value.some((row) => row.session === open_work_menu.value && shows_open_work(row))) {
            close_open_work_menu();
        }
        // The worktree button's arm, by the same rule: its row left, or the button
        // became the other kind (a PR whose branch just landed is CLEAN now).
        if (armed_worktree.value && !worktree_armed(armed_worktree.value.session)) disarm_worktree();
        // Same for an open rename whose session left the rack: its box is gone,
        // and a blur on removal is not something every browser fires.
        if (editing.value && !rows.value.some((row) => row.kind === 'session' && row.session === editing.value)) {
            cancel_rename();
        }
    });
});
onUnmounted(() => {
    close_open_work_menu();
    clear_stall_timer();
    metric_recorder.stop();
    if (metric_timer !== null) clearInterval(metric_timer);
    document.removeEventListener('visibilitychange', metric_recorder.tick);
    window.removeEventListener('focus', metric_recorder.tick);
    window.removeEventListener('blur', metric_recorder.tick);
    window.removeEventListener('pagehide', metric_recorder.stop);
    document.removeEventListener('pointerdown', on_document_press, true);
    document.removeEventListener('mousedown', on_document_press, true);
    window.removeEventListener('storage', on_storage);
    unsubscribe?.();
    unsubscribe = null;
    office_relay.dispose();
    disarm_kill();
    disarm_worktree();
    clear_reset_timer();
});
</script>

<template>
    <div :class="['rack fui-panel', { 'rack--compact': density !== 'comfortable', 'rack--dense': density === 'dense' }]">
        <div class="rack__body">
            <header class="rack__head">
                <span class="fui-techtext rack__title"
                    >TLDRack
                    <span v-if="session_stats === 'on'" class="rack__session-count"
                        >{{ session_count }} {{ session_count === 1 ? 'session' : 'sessions' }}</span
                    ></span
                >
                <button
                    type="button"
                    class="fui-btn rack__icon rack__settings-button"
                    :aria-label="settings_label"
                    :title="settings_label"
                    @click="open_settings()"
                >
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiCog" /></svg>Settings
                    <span
                        v-if="update_note"
                        :class="['rack__update-dot', 'rack__update-dot--' + update_note.level]"
                        aria-hidden="true"
                    ></span>
                </button>
                <button
                    type="button"
                    class="fui-btn rack__icon"
                    :aria-pressed="settings_open"
                    :aria-expanded="settings_open"
                    aria-label="Quick view"
                    title="Quick view"
                    aria-controls="rack-settings"
                    @click="settings_open = !settings_open"
                >
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiTuneVariant" /></svg>
                </button>
                <button
                    v-if="closed_view"
                    type="button"
                    :class="['fui-btn', { 'rack__restore-btn': (closed_view.restorable?.count ?? 0) > 0 }]"
                    :aria-pressed="closed_view.open"
                    :aria-expanded="closed_view.open"
                    :disabled="frozen"
                    :title="closed_button_title"
                    @click="send('closed')"
                >
                    {{ closed_button_label }}
                </button>
            </header>

            <section
                v-if="payload?.reachable && (summary_counts || weekly_profiles.length)"
                class="rack__attention"
                aria-label="Rack summary"
            >
                <p v-if="summary_counts" class="rack__summary-copy">{{ summary_counts }}</p>
                <Teleport :to="usage_target || 'body'" :disabled="!usage_target">
                    <aside
                        v-if="weekly_profiles.length"
                        class="rack__weekly"
                        :class="{ 'rack__weekly--inline': usage_target }"
                        aria-label="Weekly allowance used by active profiles"
                    >
                        <div class="rack__weekly-label">
                            Weekly used
                            <button v-if="!usage_target" class="fui-btn" type="button" @click="manage_profiles">Profiles</button>
                        </div>
                        <div class="rack__weekly-profiles">
                            <button
                                type="button"
                                @click="usage_detail = profile.id"
                                v-for="profile in weekly_profiles"
                                :key="profile.id"
                                :class="[
                                    'rack__weekly-profile',
                                    {
                                        'rack__weekly-profile--current': profile.id === active_profile,
                                        'rack__weekly-profile--warn': (weekly(profile) ?? 0) >= USAGE_WARN_PCT,
                                        'rack__weekly-profile--out': is_out(profile),
                                    },
                                ]"
                                :title="weekly_title(profile)"
                                :aria-label="weekly_title(profile)"
                            >
                                <span>{{ profile.label }}</span><b>{{
                                    is_out(profile) ? 'OUT' : weekly(profile) === null ? '—' : `${Math.round(weekly(profile)!)}%`
                                }}</b>
                                <i v-if="weekly(profile) !== null && !is_out(profile)" :style="{ width: weekly(profile) + '%' }"></i>
                            </button>
                        </div>
                    </aside>
                    <dialog
                        v-if="usage_profile"
                        ref="usage_dialog"
                        class="usage-dialog"
                        aria-label="Profile usage"
                        @close="usage_detail = null"
                    >
                        <button type="button" aria-label="Close profile usage" @click="usage_dialog?.close()">✕</button>
                        <strong>{{ usage_profile.label }}</strong>
                        <p>{{ weekly_title(usage_profile) }}</p>
                        <p v-if="!is_out(usage_profile)">
                            {{
                                five_hour(usage_profile) !== null
                                    ? '5h · ' +
                                      Math.round(five_hour(usage_profile)!) +
                                      '% used' +
                                      resets_label(usage_profile.usage?.five_hour?.resets_at)
                                    : usage_profile.five_hour_limit === false
                                      ? 'No 5h cap'
                                      : '5h usage unavailable'
                            }}
                        </p>
                    </dialog></Teleport
                >
            </section>

            <section
                v-show="settings_open"
                id="rack-settings"
                class="rack__settings"
                aria-label="Quick view"
                @keydown.esc="settings_open = false"
            >
                <strong>Quick view</strong>
                <div v-if="update_note" :class="['rack__update', `rack__update--${update_note.level}`]" role="status">
                    <span class="rack__update-text">{{ notice_line(update_note) }}</span>
                    <button
                        type="button"
                        class="fui-btn"
                        :title="
                            update_note.action === 'reload'
                                ? 'The bridge now serves a newer build of this page. Reload to use it: sessions keep running.'
                                : 'Open the Settings page at SETUP: the update card'
                        "
                        @click="act_on_update"
                    >
                        {{ update_note.action === 'reload' ? 'RELOAD' : 'OPEN' }}
                    </button>
                </div>
                <div v-if="!settings_window" class="rack__render">
                    <span>Launch</span>
                    <button
                        type="button"
                        class="fui-btn"
                        :aria-expanded="directories_open"
                        title="The directories on the launch row: names, paths and the default"
                        @click="directories_open = !directories_open"
                    >
                        EDIT DIRECTORIES
                    </button>
                    <button
                        v-if="profiles.length"
                        type="button"
                        class="fui-btn"
                        :aria-expanded="profiles_open"
                        title="Pause a profile to hide its chip and keep AUTO off it"
                        @click="profiles_open = !profiles_open"
                    >
                        MANAGE PROFILES
                    </button>
                </div>
                <div v-if="directories_open || profiles_open" ref="launch_setup" class="rack__launch-setup">
                    <LaunchDirectorySettings
                        v-if="directories_open"
                        :view="payload?.launch_directories"
                        :disabled="frozen || !payload?.reachable"
                        @save="(value) => send('directories', undefined, value)"
                    />
                    <section v-if="profiles_open" class="rack__profiles" aria-label="Launch profiles">
                        <p>Pause to hide a profile from Launch and exclude it from Auto. Existing sessions stay available.</p>
                        <div v-for="profile in profiles" :key="profile.id" class="rack__profile-setting">
                            <span
                                >{{ profile.label }} <small>{{ profile_paused(profile) ? 'Paused' : profile.kind }}</small></span
                            >
                            <button
                                type="button"
                                class="fui-btn"
                                :disabled="
                                    frozen ||
                                    !payload?.reachable ||
                                    !payload?.profile_availability?.state ||
                                    payload.profile_availability.saving
                                "
                                :aria-label="`${profile_paused(profile) ? 'Resume' : 'Pause'} ${profile.label}`"
                                @click="toggle_profile(profile)"
                            >
                                {{ profile_paused(profile) ? 'Resume' : 'Pause' }}
                            </button>
                        </div>
                        <p v-if="payload?.profile_availability?.error || payload?.profile_availability?.state?.error" role="alert">
                            {{ payload.profile_availability.error || payload.profile_availability.state?.error }}
                        </p>
                        <p v-else-if="!payload?.profile_availability?.state">Reading profile availability…</p>
                        <p v-else-if="payload.profile_availability.saved" role="status">Saved</p>
                    </section>
                </div>
                <div class="rack__render">
                    <label for="rack-view">Session view</label>
                    <select id="rack-view" v-model="session_view" class="rack__render-select">
                        <option value="list">List</option>
                        <option value="graph">Graph</option>
                    </select>
                </div>
                <div class="rack__render">
                    <label for="rack-density">Density</label>
                    <select id="rack-density" v-model="density" class="rack__render-select">
                        <option value="comfortable">Comfortable</option>
                        <option value="compact">Compact</option>
                        <option value="dense">Extra compact</option>
                    </select>
                </div>
                <div class="rack__render">
                    <label for="rack-stats" title="Show counts in the header, groups and directories">Session stats</label>
                    <select id="rack-stats" v-model="session_stats" class="rack__render-select">
                        <option value="off">Off</option>
                        <option value="on">On</option>
                    </select>
                </div>
                <QuickTerminal
                    v-if="settings_open && render_options"
                    :options="render_options"
                    :embedded="!settings_window"
                    @change="emit('update:render_options', $event)"
                />
                <!-- Keep host controls mounted while Settings is closed. -->
                <slot name="settings" :open="settings_open" />
                <div class="rack__tools">
                    <button type="button" class="fui-btn" @click="open_settings('appearance')">Terminal</button>
                    <button type="button" class="fui-btn" @click="open_settings('help')">Help &amp; tools</button>
                    <button type="button" class="fui-btn rack__icon" @click="open_office">
                        <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiOfficeBuildingOutline" /></svg>Office
                    </button>
                    <button type="button" class="fui-btn" @click="open_diagram">Diagram</button>
                </div>
            </section>

            <!-- ↺ CLOSED: one press per row reopens it (`POST /reopen`) and focuses it.
             Rows the bridge cannot reopen stay, disabled, their reason in the title. -->
            <section v-if="closed_view?.open" class="rack__closed" aria-label="Sessions that can come back">
                <!-- AFTER REBOOT: what was running when the machine went down. A reboot is never a close,
                 so these are their own band, first, with RESTORE ALL (armed: it starts every agent). -->
                <template
                    v-if="restorable_view && (restorable_view.rows === null || restorable_rows.length > 0 || restorable_view.restoring)"
                >
                    <div class="rack__closed-head">
                        <span class="fui-techtext">AFTER REBOOT</span>
                        <button
                            type="button"
                            :class="['fui-btn', 'rack__restore-all', { 'row__btn--armed': restorable_all_armed_now }]"
                            :disabled="frozen || closed_busy || restorable_ok === 0"
                            :title="`Restore all ${restorable_ok} — each resumes its conversation where it can, on its own account`"
                            :aria-label="`Restore all ${restorable_ok} sessions${restorable_all_armed_now ? ' — confirm' : ''}`"
                            @click="press_restore_all"
                        >
                            {{
                                restorable_view.restoring === '*'
                                    ? 'RESTORING…'
                                    : restorable_all_armed_now
                                      ? `RESTORE ${restorable_ok}?`
                                      : 'RESTORE ALL'
                            }}
                        </button>
                        <button
                            type="button"
                            class="fui-btn rack__icon"
                            :disabled="frozen || closed_busy || restorable_rows.length === 0"
                            title="Stop offering these — the records are dropped, nothing is started"
                            aria-label="Dismiss every restore"
                            @click="send('restore_forget')"
                        >
                            ✕
                        </button>
                    </div>
                    <p v-if="restorable_view.rows === null" class="rack__closed-note fui-techtext">reading…</p>
                    <ul v-else class="rack__closed-list">
                        <li v-for="row in restorable_rows" :key="row.session">
                            <ClosedSessionButton
                                :row="row"
                                :busy="restorable_view.restoring === row.session"
                                :disabled="frozen || closed_busy"
                                :stalled="leadless_stalled.get(row.session)"
                                :held="leadless_held.get(row.session)"
                                :now="now_s"
                                @click="send('restore', undefined, row.session)"
                            />
                        </li>
                    </ul>
                    <div v-if="closed_view.count > 0" class="rack__closed-head"><span class="fui-techtext">CLOSED</span></div>
                </template>
                <template v-if="closed_view.count > 0 || !restorable_view">
                    <p v-if="closed_view.rows === null" class="rack__closed-note fui-techtext">reading…</p>
                    <p v-else-if="closed_rows.length === 0" class="rack__closed-note fui-techtext">nothing to reopen</p>
                    <ul v-else class="rack__closed-list">
                        <li v-for="row in closed_rows" :key="row.id">
                            <ClosedSessionButton
                                :row="row"
                                :busy="closed_view.reopening === row.id"
                                :disabled="frozen || closed_busy"
                                :stalled="leadless_stalled.get(row.session)"
                                :held="leadless_held.get(row.session)"
                                :now="now_s"
                                @click="send('reopen', undefined, row.id)"
                            />
                        </li>
                    </ul>
                </template>
            </section>

            <!-- LAUNCH: the rack's one way to start an agent, in three presses:
             directory, profile, place. The row is one button per launch directory;
             a press picks WHERE and opens the profile chips under it (`pick_directory`).
             The buttons share the row and wrap when the names outgrow it. ✎ opens Directories. A bridge that names no directories
             keeps the one `+ New session` toggle.
             A chip forks into HERE / 🏝 under it — the why, and the fallbacks, are owned
             by the `launch` block in the script. Mono, no hue: hue means STATE on this
             page, and a profile is identity, not state. Each Claude chip reads
             its account's WEEKLY % (number) and 5-hour window (bar); a capped
             account is struck through. AUTO, first where the bridge can pick,
             reads where it would land (`→ A`); while its fork is open that
             chip is outlined dashed. -->
            <section class="rack__create" aria-label="New session">
                <div v-if="directory_state" class="rack__projects" role="group" aria-label="New session in a directory">
                    <button
                        v-for="directory in directory_state.directories"
                        :key="directory.path"
                        type="button"
                        class="fui-btn rack__project"
                        :aria-expanded="directory_open(directory.path)"
                        aria-controls="rack-launch-options"
                        :aria-label="`New session in ${directory.label}`"
                        :title="`New session in ${directory.path}${directory.path === directory_state.default_path ? ' · default' : ''}`"
                        :disabled="frozen"
                        @click="pick_directory(directory.path, $event)"
                    >
                        <span aria-hidden="true">{{ directory.path === directory_state.default_path ? '★' : '+' }}</span><span
                            class="rack__project-name"
                            >{{ directory.label }}</span
                        >
                    </button>
                    <button
                        type="button"
                        class="fui-btn rack__icon rack__project-edit"
                        :aria-expanded="settings_window ? undefined : settings_open && directories_open"
                        aria-label="Manage launch directories"
                        title="Manage launch directories"
                        @click="toggle_launch_setup"
                    >
                        <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiPencilOutline" /></svg>Manage
                    </button>
                </div>
                <button
                    v-else
                    type="button"
                    class="rack__create-toggle"
                    :aria-expanded="launch_open"
                    aria-controls="rack-launch-options"
                    :disabled="frozen"
                    @click="toggle_launch"
                >
                    <span>+ New session</span><span aria-hidden="true">{{ launch_open ? '▾' : '▸' }}</span>
                </button>
                <div v-show="launch_open" id="rack-launch-options" class="rack__launch-options">
                    <p v-if="directory_state && !payload?.launch_cwd" class="rack__project-note">
                        Reload the parent app to launch in a selected directory.
                    </p>
                    <p v-if="profiles.length && !available_profiles.length" class="rack__project-note">
                        All profiles are paused. <button type="button" class="fui-btn" @click="manage_profiles">Manage profiles</button>
                    </p>
                    <div class="rack__launch" role="group" aria-label="Launch an agent">
                        <span
                            v-for="chip in launch_chips"
                            :key="chip.key"
                            :class="['rack__launch-slot', { 'rack__launch-slot--open': fork_key === chip.key }]"
                            @keydown.esc="on_fork_esc"
                        >
                            <button
                                type="button"
                                :class="[
                                    'fui-tag',
                                    'rack__chip',
                                    {
                                        'rack__chip--new': chip.kind === 'new',
                                        'rack__chip--on': chip_on(chip),
                                        'rack__chip--spent': chip.profile !== null && is_spent(chip.profile),
                                        'rack__chip--auto-target': is_auto_target(chip),
                                    },
                                ]"
                                :disabled="frozen || !chip_launchable(chip)"
                                :aria-expanded="chip_forks(chip) ? fork_key === chip.key : undefined"
                                :title="chip_title(chip)"
                                @click="on_chip(chip, $event)"
                            >
                                <template v-if="chip.profile">
                                    <span class="rack__chip-head">
                                        <span class="rack__chip-label"
                                            >{{ chip.profile.label
                                            }}<span v-if="chip.profile.hooks_ok === false" class="rack__chip-warn" aria-hidden="true"
                                                >!</span
                                            ></span
                                        >
                                        <span
                                            v-if="is_out(chip.profile)"
                                            class="rack__chip-week rack__chip-week--out"
                                            :aria-label="`${chip.profile.label} is out: ${standing_reason(chip.profile.standing!)}`"
                                            >OUT</span
                                        >
                                        <span
                                            v-else-if="weekly(chip.profile) !== null"
                                            :class="[
                                                'rack__chip-week',
                                                { 'rack__chip-week--warn': weekly(chip.profile)! >= USAGE_WARN_PCT },
                                            ]"
                                            :aria-label="`${chip.profile.label} weekly usage ${Math.round(weekly(chip.profile)!)}%`"
                                            >{{ Math.round(weekly(chip.profile)!) }}%</span
                                        >
                                    </span>
                                    <span
                                        v-if="!is_out(chip.profile) && five_hour(chip.profile) !== null"
                                        :class="[
                                            'fui-meter',
                                            'rack__chip-meter',
                                            { 'fui-meter--warn': five_hour(chip.profile)! >= USAGE_WARN_PCT },
                                        ]"
                                        role="meter"
                                        :aria-label="`${chip.profile.label} 5-hour usage`"
                                        :aria-valuenow="Math.round(five_hour(chip.profile)!)"
                                        aria-valuemin="0"
                                        aria-valuemax="100"
                                    >
                                        <i class="fui-meter__fill" :style="{ width: `${five_hour(chip.profile)}%` }" />
                                    </span>
                                </template>
                                <template v-else-if="chip.kind === 'auto'">
                                    <span class="rack__chip-head"><span class="rack__chip-label">AUTO</span></span>
                                    <span
                                        :class="['rack__chip-target', { 'rack__chip-week--warn': auto_pick?.spent }]"
                                        :aria-label="auto_pick?.id ? `AUTO would launch ${auto_pick.label}` : 'AUTO has nothing to launch'"
                                        >→ {{ auto_pick?.label ?? '—' }}</span
                                    >
                                </template>
                                <template v-else>+ NEW</template>
                            </button>
                            <!-- The fork: WHERE the agent works. 🏝 is the row's own island
                     drawing (`IslandGlyph.vue`) — what you press is what the
                     row then wears. -->
                            <span v-if="fork_key === chip.key" class="rack__fork">
                                <button
                                    type="button"
                                    class="rack__fork-btn rack__fork-main"
                                    :disabled="frozen"
                                    :title="main_title(chip)"
                                    @click="launch_main(chip)"
                                >
                                    {{ launch_directory ? 'HERE' : 'MAIN' }}
                                </button>
                                <button
                                    v-if="worktrees_available"
                                    type="button"
                                    class="rack__fork-btn rack__fork-island"
                                    :disabled="frozen || !island_launch"
                                    :title="island_title(chip)"
                                    :aria-label="island_title(chip)"
                                    @click="launch_island(chip)"
                                >
                                    <IslandGlyph />
                                </button>
                                <button
                                    v-if="chip_offers_lead(chip)"
                                    type="button"
                                    class="rack__fork-btn"
                                    :disabled="frozen || !repository_launch"
                                    :title="lead_title(chip)"
                                    @click="launch_lead(chip)"
                                >
                                    COORDINATOR
                                </button>
                                <!-- Only while the operator has the script runner on, on an eligible chip: `chip_offers_runner`. -->
                                <button
                                    v-if="chip_offers_runner(chip)"
                                    type="button"
                                    class="rack__fork-btn"
                                    :disabled="frozen"
                                    :title="runner_title(chip)"
                                    @click="launch_runner(chip)"
                                >
                                    RUNNER
                                </button>
                                <!-- Only where COORDINATOR and RUNNER both are: `launch-fork.ts`. -->
                                <button
                                    v-if="chip_offers_lead_runner(chip)"
                                    type="button"
                                    class="rack__fork-btn"
                                    :disabled="frozen || !repository_launch"
                                    :title="lead_runner_title(chip)"
                                    @click="launch_lead(chip, true)"
                                >
                                    COORDINATOR+RUNNER
                                </button>
                            </span>
                        </span>
                    </div>

                    <p v-if="launch_note && fork_key !== null" class="rack__project-note">{{ launch_note }}</p>
                </div>
            </section>

            <!-- A launch that did not go as asked. Expires on its own; the rack
             keeps working around it. -->
            <div v-if="session_view === 'list'" class="rack__search">
                <input
                    v-model="session_search"
                    type="search"
                    aria-label="Find a session by name, role or chat"
                    placeholder="Find a session — name, role or chat…"
                    autocomplete="off"
                    spellcheck="false"
                    @keydown.enter="open_history?.(session_search)"
                    @keydown.esc.stop="session_search = ''"
                />
                <button
                    v-if="open_history && session_search.trim()"
                    class="fui-btn"
                    type="button"
                    title="Search all conversations, including closed sessions (Enter)"
                    @click="open_history(session_search)"
                >
                    Search history
                </button>
                <!-- ★ N: only the starred sessions. Drawn only while something is starred. -->
                <button
                    v-if="starred_total"
                    type="button"
                    :class="['fui-btn', 'rack__icon', 'rack__star-filter', { 'rack__star-filter--on': starred_only }]"
                    :aria-pressed="starred_only"
                    :title="star_filter_title(starred_total, starred_only)"
                    :aria-label="star_filter_title(starred_total, starred_only)"
                    @click="starred_only = !starred_only"
                >
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiStar" /></svg>{{ starred_total }}
                </button>
                <span v-if="session_search.trim()" class="fui-techtext" role="status" :title="chat_status_title">
                    {{ shown_rows.filter((row) => row.kind === 'session').length }} shown<template v-if="chat_state === 'pending'">
                        · chat…</template
                    ><template v-else-if="chat_state === 'error'"> · chat ✗</template>
                </span>
            </div>

            <PrStageFilter v-if="session_view === 'list'" v-model="stage_only" :counts="stage_counts" />

            <slot name="inspector" />

            <p v-if="payload?.launch_notice" class="fui-callout fui-callout--warn rack__notice">
                {{ payload.launch_notice }}
            </p>

            <!-- Frozen: the main window is not servicing the rack, so the poller that
             fills this list has stopped. Saying so (and disabling the buttons)
             beats silently swallowing a KILL click. -->
            <p v-if="frozen" class="fui-callout fui-callout--warn rack__frozen">the main window is not servicing the rack: list frozen</p>

            <p v-if="!payload" class="rack__empty fui-techtext">connecting to the bridge…</p>

            <!-- The gate outranks `reachable`: a shut gate rejects before any
             network I/O, so "bridge not running" would be a claim about a
             machine nothing has spoken to. See `access_view`. -->
            <div v-else-if="access_view" class="fui-callout fui-callout--warn rack__access" :title="access_view.why ?? undefined">
                <span class="fui-techtext rack__access-head">{{ access_view.head }}</span>
                <span v-if="access_view.detail" class="rack__access-detail">{{ access_view.detail }}</span>
                <button
                    v-if="access_view.retry"
                    type="button"
                    class="rack__new rack__access-btn"
                    :disabled="frozen"
                    @click="send('connect')"
                >
                    {{ access_view.retry }}
                </button>
            </div>

            <p v-else-if="!payload.reachable" class="rack__empty fui-techtext rack__empty--warn">bridge not running</p>

            <AgentSessionGraph
                v-else-if="session_view === 'graph'"
                :sessions="payload.sessions"
                :focused="payload.focused"
                :disabled="frozen"
                :groups="payload.task_groups"
                @control="(id, action) => send('group_control', id, action)"
                @select="send('select', $event)"
            />

            <!-- THE LEDGER GRID. The list is the grid and every session row a
             subgrid, so the trailing CTX and PROFILE columns are shared by every
             row: a value there sits at one x however much the row carries before
             it. Action placement: owned by `AgentRackComponent.vue` — see the `.row__actions` note there. -->
            <ul
                v-else
                ref="list_el"
                @scroll.passive="measure_current"
                :class="['rack__list', { 'rack__list--emoji': use_state_emoji, 'rack__list--profiles': show_who_column }]"
                :style="{ '--rack-profile-chars': profile_column_chars }"
            >
                <!-- Keyed by identity, held in order while renaming: owned by
                 `multi-terminal-layout.ts` `hold_row_order`. -->
                <li
                    v-for="row in shown_rows"
                    :key="rack_row_key(row)"
                    :class="[
                        'row',
                        `row--${row.kind}`,
                        {
                            'row--directory': is_directory_heading(row),
                            'row--service': shows_service_mark(row),
                            'row--focused': selected_row(row),
                            'row--playbook': !!row.playbook_group,
                            'row--idle': row.state === 'free' && !asks_now(row),
                            'row--asking': asks_now(row),
                            'row--dim': row.dim && !row.playbook_group,
                            'row--frozen': frozen,
                            'row--child': (row.depth ?? 0) > 0,
                            'row--family': (row.child_count ?? 0) > 0,
                        },
                    ]"
                    :aria-current="selected_row(row) ? 'true' : undefined"
                    :style="family_depth_style(row)"
                    @click="press_row(row)"
                    @contextmenu="
                        row.kind === 'session' && !row.dim && row.session ? ($event.preventDefault(), start_rename(row.session)) : null
                    "
                >
                    <template v-if="row.kind === 'session'">
                        <span class="mark">
                            <span
                                v-if="!row.playbook_group"
                                :class="dot_class(row)"
                                :style="dot_style(row)"
                                :title="mark_title(row)"
                                :aria-label="mark_title(row)"
                                role="img"
                                >{{ dot_glyph(row) }}</span
                            >
                            <!-- Laya's verdict: the turn ended, planned work did not.
                             `.stop`, or the click also selects the row. -->
                            <button
                                v-if="row.session && shows_open_work(row)"
                                type="button"
                                class="mark__open-work"
                                :title="open_work_badge_title(row.open_work?.p, row.open_work?.graded, row.open_work?.labelled)"
                                :aria-label="open_work_badge_title(row.open_work?.p, row.open_work?.graded, row.open_work?.labelled)"
                                :aria-expanded="open_work_menu === row.session"
                                :disabled="frozen"
                                @click.stop="toggle_open_work_menu(row)"
                            >
                                {{ OPEN_WORK_BADGE }}
                            </button>
                            <!-- Its children still work: ⏳ in place of ⚠️ (attention.py § 1). -->
                            <span
                                v-else-if="row.session && shows_open_work_waiting(row)"
                                class="mark__open-work"
                                role="img"
                                :title="open_work_children_title(row.open_work?.children ?? 0)"
                                :aria-label="open_work_children_title(row.open_work?.children ?? 0)"
                                >{{ OPEN_WORK_WAITING_BADGE }}</span
                            >
                            <span
                                v-if="row.stuck && shows_stuck(row)"
                                class="mark__stuck"
                                role="img"
                                :title="stuck_title(row.stuck)"
                                :aria-label="stuck_title(row.stuck)"
                                >{{ STUCK_BADGE }}</span
                            >
                            <span v-if="row.session && open_work_menu === row.session" class="mark__answers" @click.stop>
                                <button
                                    type="button"
                                    class="fui-btn rack__icon mark__answer"
                                    title="Seen, not now — its repeats stay quiet until you next prompt this session"
                                    aria-label="Seen, not now"
                                    @click.stop="answer_open_work(row, 'snooze_open_work')"
                                >
                                    <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiPause" /></svg>
                                </button>
                                <button
                                    type="button"
                                    class="fui-btn rack__icon mark__answer"
                                    :title="
                                        row.open_work?.held
                                            ? 'Not open — clears the ⚠️; no grade is recorded, this turn is held for the blind study'
                                            : row.open_work?.graded
                                              ? 'Not open — clears the ⚠️; the grade this turn already has stands (change it on RECENT)'
                                              : 'Not open — Laya was wrong; clears the ⚠️ and grades it DONE'
                                    "
                                    :aria-label="row.open_work?.held ? 'Not open, clear the mark' : 'Not open, Laya was wrong'"
                                    @click.stop="answer_open_work(row, 'dismiss_open_work')"
                                >
                                    <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiClose" /></svg>
                                </button>
                                <!-- Held for the blind study (`open_work_held`): said, and nothing to press. -->
                                <span
                                    v-if="row.open_work?.held"
                                    class="mark__held"
                                    role="note"
                                    title="Held for the blind study: it takes no grade here"
                                    aria-label="Held for the blind study: it takes no grade here"
                                    >HELD</span
                                >
                                <button
                                    v-else-if="!row.open_work?.graded"
                                    type="button"
                                    class="fui-btn rack__icon mark__answer"
                                    title="Still open — Laya was right; keeps the ⚠️ and grades it OPEN"
                                    aria-label="Still open, Laya was right"
                                    @click.stop="answer_open_work(row, 'confirm_open_work')"
                                >
                                    <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiCheck" /></svg>
                                </button>
                            </span>
                        </span>

                        <span class="row__main" :data-agent-role="row.playbook_group ? 'playbook' : row.agent_role">
                            <!-- Family depth indents the row's LEADING part, never the row: a
                             padded row would shift its trailing columns too. The mark steps
                             right `--rack-depth-mark-step` a level, by `translate` — the mark
                             track is `auto` and shared through the subgrid, so a margin on one
                             child's mark would widen it for every row and move the lead's mark
                             with it. This spacer clears that step plus `--rack-depth-name-step`,
                             so a name keeps its family indent past its own mark. -->
                            <span v-if="row.depth" class="row__indent" aria-hidden="true">↳</span>
                            <!-- While the chevron has focus, ← folds and → opens as in a tree. -->
                            <button
                                v-if="row.node_id && row.child_count"
                                type="button"
                                :class="['fui-btn', 'rack__icon', 'row__family-toggle', { 'row__family-toggle--folded': is_folded(row) }]"
                                :aria-expanded="!is_folded(row)"
                                :title="`${fold_word(row)} (${is_folded(row) ? '→' : '←'})`"
                                :aria-label="`${fold_word(row)}: ${row.auto_name || row.session}`"
                                aria-keyshortcuts="ArrowLeft ArrowRight"
                                @click.stop="toggle_family(row)"
                                @keydown.left.stop.prevent="!is_folded(row) && toggle_family(row)"
                                @keydown.right.stop.prevent="is_folded(row) && toggle_family(row)"
                            >
                                <svg viewBox="0 0 24 24" aria-hidden="true">
                                    <path
                                        v-if="row.playbook_group"
                                        :d="is_folded(row) ? 'M9 5l7 7-7 7-1.5-1.5L13 12 7.5 6.5Z' : 'M5 9l7 7 7-7-1.5-1.5L12 13 6.5 7.5Z'"
                                    />
                                    <path v-else :d="is_folded(row) ? mdiUnfoldMoreHorizontal : mdiUnfoldLessHorizontal" /></svg
                                ><kbd v-if="!row.playbook_group" class="fui-key" aria-hidden="true">{{ is_folded(row) ? '→' : '←' }}</kbd>
                            </button>
                            <span
                                v-if="row.child_count && row.attention_count && !row.playbook_group && !is_folded(row)"
                                class="fui-tag"
                                :title="'Sessions in this family waiting for you'"
                                >{{ row.attention_count }} need you</span
                            >
                            <!-- The head of a playbook's sessions: owned by `session-families.ts` — see the note there. -->
                            <button
                                v-if="row.playbook_group"
                                type="button"
                                class="row__role-mark row__role-mark--door"
                                :aria-label="group_mark_title(row.playbook_group)"
                                :title="group_mark_title(row.playbook_group)"
                                @click.stop="press_row(row)"
                            >
                                <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="role_icons.playbook" /></svg>
                            </button>
                            <!-- `.stop`: the press goes to the board, and the row stays as it is. -->
                            <button
                                v-if="row.playbook"
                                type="button"
                                class="row__role-mark row__role-mark--door"
                                :aria-label="playbook_mark_title(row.playbook)"
                                :title="playbook_mark_title(row.playbook)"
                                @click.stop="show_board(row.playbook)"
                            >
                                <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="role_icons.playbook" /></svg>
                            </button>
                            <span
                                v-if="row.agent_role && !(row.playbook && row.agent_role === 'playbook')"
                                class="row__role-mark"
                                role="img"
                                :aria-label="AGENT_ROLE_LABELS[row.agent_role]"
                                :title="AGENT_ROLE_LABELS[row.agent_role]"
                            >
                                <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="role_icons[row.agent_role]" /></svg>
                            </span>
                            <span
                                v-if="suggest_close(row) && armed_kill !== row.session && editing !== row.session"
                                class="fui-tag row__handoff"
                                title="The coordinator is running this plan. You can close the planner with ✕ and leave the run going."
                                >Close?</span
                            >
                            <span
                                v-if="step_warning_of(row)"
                                class="fui-tag row__step-limit"
                                role="status"
                                :title="step_warning_of(row)!.title"
                                :aria-label="step_warning_of(row)!.title"
                                >STEP LIMIT · {{ step_warning_of(row)!.count }}</span
                            >
                            <!-- A wake overdue past the bridge's threshold, until the lead has heard every event: owned by
                             bridge/tldrack/lead/stall.py — see the note there. -->
                            <span
                                v-if="stall_of(row)"
                                class="fui-tag fui-tag--warn"
                                role="status"
                                :title="stalled_title(stall_of(row)!, now_s)"
                                :aria-label="stalled_title(stall_of(row)!, now_s)"
                                >COORDINATOR STALLED</span
                            >
                            <!-- The operator's hold, its age and what waits behind it: owned by bridge/tldrack/lead/runs.py
                             § A HELD RUN — see the note there. Amber while a person is waited on. -->
                            <span
                                v-if="hold_of(row)"
                                :class="['fui-tag', { 'fui-tag--warn': hold_blocks(hold_of(row)!) }]"
                                role="status"
                                :title="held_title(hold_of(row)!, now_s)"
                                :aria-label="held_title(hold_of(row)!, now_s)"
                                >{{ held_label(hold_of(row)!, now_s) }}</span
                            >
                            <span v-if="row.missing_parent && !row.playbook_group" class="fui-tag">parent closed</span>

                            <!-- Inline rename. `.stop` on click and keydown is load-bearing:
                             without it, typing or clicking in the field bubbles to the
                             row's @click and re-points the live terminal mid-edit.
                             A FUNCTION ref, not `ref="…"` — a string ref inside v-for
                             collects into an array, so `.select()` would be undefined. -->
                            <input
                                v-if="editing === row.session"
                                :ref="
                                    (el) => {
                                        rename_input = el as HTMLInputElement | null;
                                    }
                                "
                                v-model="draft"
                                class="row__rename"
                                :class="{ 'row__rename--bad': rename_error }"
                                spellcheck="false"
                                autocomplete="off"
                                :aria-label="`Rename session ${row.session}`"
                                @click.stop
                                @keydown.stop="on_rename_key"
                                @focus="on_rename_focus"
                                @blur="on_rename_blur"
                                @input="rename_error = null"
                            />
                            <!-- The name switches, then renames: owned by `on_name_click` — see the
                             note there. `.stop` keeps the press from also reaching the row. Only a
                             session `/spawn` is still building disables it; a loading pane must
                             still take the press it queues. -->
                            <template v-else>
                                <span v-if="row.focused && !board" class="row__mark" aria-hidden="true">▶</span>
                                <!-- The name, then its worktree and PR status: on one line when both fit,
                                 the status under the name when they do not. -->
                                <span class="row__title">
                                    <button
                                        v-if="can_rename(row)"
                                        type="button"
                                        class="row__name"
                                        :class="{ 'row__name--door': name_renames(row), 'row__name--locked': name_locked(row) }"
                                        :disabled="frozen || row.session === payload?.spawning"
                                        :title="name_title(row)"
                                        :aria-label="
                                            name_locked(row)
                                                ? name_title(row)
                                                : name_renames(row)
                                                  ? `Rename session ${row.session}`
                                                  : `Show session ${row.session} in the terminal`
                                        "
                                        @click.stop="on_name_click(row, $event)"
                                    >
                                        {{ row.auto_name || row.session }}
                                    </button>
                                    <span v-else class="row__name row__name--static">{{ row.auto_name || row.session }}</span>
                                    <IslandMark v-if="row.island" :island="row.island" fit />
                                </span>
                                <span
                                    v-if="row.node_id && !fold_readouts.has(row.node_id) && row_groups.get(row.node_id)?.blocked"
                                    class="fui-tag fui-tag--warn"
                                    >{{ row_groups.get(row.node_id)!.blocked }} blocked</span
                                >
                                <span v-if="row.starred" class="row__star-mark" role="img" aria-label="Starred session">
                                    <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiStar" /></svg>
                                </span>
                                <span
                                    v-if="row.paused"
                                    class="row__pause-mark"
                                    role="img"
                                    :title="paused_title(row.paused_until)"
                                    :aria-label="paused_title(row.paused_until)"
                                >
                                    <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiPauseCircle" /></svg>
                                </span>
                                <span
                                    v-if="mission_title(row.session)"
                                    class="row__mission"
                                    :title="mission_title(row.session) ?? undefined"
                                    :aria-label="mission_title(row.session) ?? undefined"
                                    >◆</span
                                >
                                <span
                                    v-if="row.playbook_group && session_stats === 'on'"
                                    class="row__progress"
                                    :title="row.child_count === 1 ? '1 session' : row.child_count + ' sessions'"
                                    >{{ row.child_count }}</span
                                >
                                <span
                                    v-if="row.playbook_group && row.attention_count"
                                    class="fui-tag fui-tag--warn"
                                    :title="row.attention_count + (row.attention_count === 1 ? ' needs you' : ' need you')"
                                    >! {{ row.attention_count }}</span
                                >
                                <!-- The count, beside the mission it may serve; its open item is the title.
                                 Chosen by `terminal-status-logic.ts::parse_row_progress`. -->
                                <span
                                    v-if="role_segment(row, 'progress')"
                                    class="row__progress"
                                    role="img"
                                    :title="role_segment(row, 'progress')!.title"
                                    :aria-label="role_segment(row, 'progress')!.title"
                                    >{{ role_segment(row, 'progress')!.text }}</span
                                >
                                <span v-if="detail_segments(row).length" class="row__text">
                                    <!-- The unusual model, inline ONLY while the rack is
                                     too narrow for the MODEL readout (`.row__model`). -->
                                    <span v-if="role_segment(row, 'model')" class="row__model-inline"
                                        >{{ role_segment(row, 'model')!.text
                                        }}<template v-if="detail_segments(row).length">{{ ' · ' }}</template></span
                                    >
                                    <template v-for="(segment, s) in detail_segments(row)" :key="s">
                                        <span v-if="s > 0">{{ ' · ' }}</span>
                                        <span
                                            v-if="segment.tone"
                                            :class="['row__ctx', `row__ctx--${segment.tone}`]"
                                            :title="segment.title"
                                            >{{ segment.text }}</span
                                        >
                                        <span v-else-if="segment.title" :title="segment.title">{{ segment.text }}</span>
                                        <template v-else>{{ segment.text }}</template>
                                    </template>
                                </span>
                            </template>

                            <span v-if="(row.actions.length || pr_panel_key(row)) && editing !== row.session" class="row__actions">
                                <button
                                    v-if="shows_star(row)"
                                    type="button"
                                    :class="['row__star', 'rack__icon', { 'row__star--on': row.starred }]"
                                    :disabled="frozen"
                                    :aria-pressed="row.starred === true"
                                    :title="star_title(row.starred === true)"
                                    :aria-label="star_title(row.starred === true)"
                                    @click.stop="toggle_star(row)"
                                >
                                    <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="row.starred ? mdiStar : mdiStarOutline" /></svg>
                                </button>
                                <!-- ⏸: a paused row resumes in one press; any other opens how long. -->
                                <button
                                    v-if="shows_pause(row) && row.paused"
                                    type="button"
                                    class="row__star row__pause row__pause--on rack__icon"
                                    :disabled="frozen"
                                    aria-pressed="true"
                                    :title="pause_button_title(true)"
                                    :aria-label="pause_button_title(true)"
                                    @click.stop="resume_session(row)"
                                >
                                    <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiPauseCircle" /></svg>
                                </button>
                                <template v-else-if="shows_pause(row)">
                                    <button
                                        type="button"
                                        class="row__star row__pause rack__icon"
                                        :disabled="frozen"
                                        aria-pressed="false"
                                        :popovertarget="pause_panel_prefix + row.session"
                                        :title="pause_button_title(false)"
                                        :aria-label="pause_button_title(false)"
                                        @click.stop
                                    >
                                        <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiPauseCircleOutline" /></svg>
                                    </button>
                                    <div
                                        :id="pause_panel_prefix + row.session"
                                        popover="auto"
                                        role="menu"
                                        :aria-label="`Pause ${row.auto_name || row.session}`"
                                        class="pause-menu"
                                        @click.stop
                                        @contextmenu.stop
                                    >
                                        <strong>PAUSE</strong>
                                        <button
                                            v-for="choice in PAUSE_CHOICES"
                                            :key="choice.key"
                                            type="button"
                                            role="menuitem"
                                            class="pause-menu__choice"
                                            :disabled="frozen"
                                            @click.stop="pause_session(row, choice.key, $event)"
                                        >
                                            {{ choice.label }}
                                        </button>
                                    </div>
                                </template>
                                <!-- PR / CLEAN. Deliberately NOT a `RackActionId`: that union
                                 is the per-row action set, where `kill` must stay last
                                 (pinned by a test). Only this surface needs it.
                                 Label, title and press: `rack-view.ts::worktree_button_view`. -->
                                <button
                                    v-if="row.session && worktree_buttons.get(row.session) && !create_view(row.session)"
                                    :class="[
                                        'row__btn',
                                        'row__btn--pr',
                                        {
                                            'row__btn--armed': worktree_armed(row.session),
                                            'row__btn--pr-open': worktree_buttons.get(row.session)!.tone === 'open',
                                            'row__btn--danger': worktree_buttons.get(row.session)!.tone === 'error',
                                        },
                                    ]"
                                    :disabled="frozen || worktree_buttons.get(row.session)!.press === 'none'"
                                    :title="worktree_buttons.get(row.session)!.title"
                                    @click.stop="on_worktree_click(row.session)"
                                >
                                    {{ worktree_buttons.get(row.session)!.label }}
                                </button>
                                <template v-if="pr_panel_key(row)">
                                    <button
                                        type="button"
                                        class="row__btn"
                                        :popovertarget="pr_panel_prefix + pr_panel_key(row)"
                                        aria-label="All pull requests"
                                        title="All pull requests"
                                        @click.stop
                                    >
                                        PRs
                                    </button>
                                    <div
                                        :id="pr_panel_prefix + pr_panel_key(row)"
                                        popover="auto"
                                        role="region"
                                        aria-label="All pull requests"
                                        class="worker-prs"
                                        @click.stop
                                        @contextmenu.stop
                                    >
                                        <template v-if="row.pr_links">
                                            <strong>This session</strong>
                                            <ul class="worker-prs__own">
                                                <li v-for="link in row.pr_links" :key="link.url">
                                                    <a :href="link.url" :title="link.url" target="_blank" rel="noopener noreferrer"
                                                        >{{ pr_link_label(link, row.pr_links) }} ↗</a
                                                    >
                                                </li>
                                            </ul>
                                        </template>
                                        <template v-if="row.node_id && row_groups.has(row.node_id)">
                                            <strong>Worker pull requests</strong>
                                            <TaskGroupBar
                                                v-for="group in row_groups.get(row.node_id)!.groups"
                                                :key="group.id"
                                                :group="group"
                                                :disabled="frozen"
                                                expanded
                                                @control="(id, action) => send('group_control', id, action)"
                                            />
                                        </template>
                                    </div>
                                </template>
                                <template v-for="action in visible_actions(row)" :key="action">
                                    <!-- REVIEW: no `RackActionId`, for the PR button's reason above. It starts nothing. -->
                                    <button
                                        v-if="row.session && review_rows.has(row.session)"
                                        type="button"
                                        class="row__btn row__btn--review"
                                        :disabled="frozen"
                                        title="Adversarial review: a second model tries to prove this session’s pull request, branch or last turn wrong. Shows what it reads, the model and the usage first"
                                        :aria-label="`Adversarial review of ${row.auto_name || row.session}`"
                                        @click.stop="ask_for_review(reviewable_lineage(payload, row.session))"
                                    >
                                        REVIEW
                                    </button>
                                    <!-- LABEL, beside the ✕: grade this session's marks and its name on the REVIEW page.
                                     Not a `RackActionId` for the PR button's reason above. -->
                                    <button
                                        v-if="can_label(row, profiles)"
                                        type="button"
                                        class="row__btn row__btn--label rack__icon"
                                        :title="label_title(row)"
                                        :aria-label="label_title(row)"
                                        @click.stop="open_label(row)"
                                    >
                                        <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="mdiThumbsUpDown" /></svg>
                                    </button>
                                    <button
                                        :class="['row__btn', 'row__btn--danger', { 'row__btn--armed': armed_kill === row.session }]"
                                        :disabled="frozen"
                                        :title="action_title(row)"
                                        @click.stop="on_kill_click(row)"
                                    >
                                        {{ armed_kill === row.session ? 'CLOSE?' : '✕' }}
                                    </button>
                                </template>
                            </span>
                        </span>

                        <!-- CTX: context left, the number only — the column says what
                         it is, the title says it in words. Amber ≤25, red ≤10. -->
                        <span
                            v-if="!shows_service_mark(row) && role_segment(row, 'context')"
                            :class="['row__ctx-col', `row__ctx--${role_segment(row, 'context')!.tone}`]"
                            :title="`${role_segment(row, 'context')!.text.replace(' left', '')} of the context window left`"
                            >{{ role_segment(row, 'context')!.text.replace(' left', '') }}</span
                        >
                        <span v-else-if="!row.playbook_group && !shows_service_mark(row)" class="row__ctx-col" />

                        <!-- PROFILE: every row, so the column reads top to bottom;
                         `—` is "no account on record", never a blank. -->
                        <span v-if="show_who_column && !row.playbook_group && !shows_service_mark(row)" class="row__who">
                            <!-- MODEL: every live row, when the rack is wide enough
                             (the container query on `.row__model`). -->
                            <span v-if="row_model(row)" class="row__model" :title="`Running ${row_model(row)}`">{{ row_model(row) }}</span>
                            <span
                                v-if="show_profile_column"
                                :class="['row__profile', { 'row__profile--none': !row_profile_label(row) }]"
                                :title="
                                    row_profile_label(row)
                                        ? `Launched as ${row_profile_label(row)}`
                                        : 'Launched outside the rack — account unknown'
                                "
                                >{{ row_profile_label(row) ?? '—' }}</span
                            >
                        </span>

                        <!-- One slot under the name for whatever the
                         row has to say at length — the rename error, the attention
                         message, the cut-off reason, or create progress. A long
                         string squeezed into the row strip would ellipsize the
                         name exactly when you most want to read it. -->
                        <span v-if="editing === row.session && rename_error" class="row__line2 row__rename-error">{{ rename_error }}</span>
                        <!-- A search found this row by what was SAID in it: the line that matched, its
                         terms marked. Ahead of the rest while the box has text, because it is the
                         one thing that says why this row is here. Text nodes and marks only. -->
                        <span v-else-if="chat_hit(row)" class="row__line2 row__said" :title="chat_hit_title(chat_hit(row)!)">
                            <template
                                v-for="(part, i) in highlight_terms(focus_snippet(chat_hit(row)!.snippet, session_search), session_search)"
                                :key="i"
                                ><mark v-if="part.match">{{ part.text }}</mark
                                ><template v-else>{{ part.text }}</template></template
                            >
                        </span>
                        <template v-else-if="create_view(row.session)">
                            <!-- Create progress. A determinate `.fui-meter`, because the
                             step count is known — a ratio against a limit is what that
                             primitive is for, and it replaces the progress SENTENCE
                             rather than sitting beside one.
                             The marching fill is a LOOP, and that is the one
                             exception to "nothing idles": a frozen spinner
                             communicates nothing (WCAG 2.2.2). It stops dead when the
                             step lands. Do NOT delete it as ambient motion. Owner:
                             styles/fui-panel.css — see the note there. -->
                            <span class="row__line2 row__creating fui-techtext"> creating · {{ create_view(row.session)!.label }} </span>
                            <span
                                class="row__line2 fui-meter fui-meter--march row__creating-meter"
                                role="progressbar"
                                :aria-label="`Creating worktree: step ${create_view(row.session)!.step_index} of ${create_view(row.session)!.step_total}`"
                                :aria-valuenow="create_view(row.session)!.step_index"
                                :aria-valuemin="1"
                                :aria-valuemax="create_view(row.session)!.step_total"
                            >
                                <i
                                    class="fui-meter__fill"
                                    :style="{
                                        width: `${(create_view(row.session)!.step_index / create_view(row.session)!.step_total) * 100}%`,
                                    }"
                                />
                            </span>
                        </template>
                        <!-- A create that failed. Terminal, but not permanent: the
                         plugin expires these, and pressing 🏝 on the same branch
                         clears it at once. -->
                        <span v-else-if="create_failure(row.session)" class="row__line2 row__create-error">
                            {{ create_failure(row.session) }}
                        </span>
                        <span
                            v-else-if="role_segment(row, 'message')"
                            class="row__line2 row__ask"
                            :title="role_segment(row, 'message')!.text"
                        >
                            {{ role_segment(row, 'message')!.text }}
                        </span>
                        <span v-else-if="cut_off(row)" class="row__line2 row__cut">{{ dot_title(row) }}</span>
                        <!-- The suggested next step's chip: a SUGGESTION, never an act. A click opens
                         the row (it bubbles to the row's select), which shows the card. -->
                        <span
                            v-else-if="next_chip(row)"
                            class="row__line2 row__next"
                            :title="`Suggested next step: ${row.next_step!.label} — ${row.next_step!.reason}. Open the row to act on it`"
                            >{{ next_chip(row) }}</span
                        >
                        <!-- Its newest review, whatever the slot above says: progress and CANCEL, then the report. -->
                        <ReviewLine
                            v-if="row.session && row_reviews.has(row.session)"
                            class="row__line2"
                            :review="row_reviews.get(row.session)!"
                            :outcome="payload?.reviews?.outcome"
                            :disabled="frozen"
                            @act="on_review"
                        />
                        <!-- An opened COORDINATOR's open decisions: the canvas pane's slot when one is
                         mounted (`lead_decisions_target`), else right under the row. Ahead of
                         the next-step card: a decision is the operator's to make. -->
                        <Teleport
                            v-if="!board && row.focused && lead_card"
                            defer
                            :to="lead_decisions_target || 'body'"
                            :disabled="!lead_decisions_target"
                        >
                            <LeadDecisionsCard
                                :class="{ row__card: !lead_decisions_target }"
                                :run="lead_card.run"
                                :decisions="lead_card.decisions"
                                :frozen="frozen"
                                @decide="send_decision"
                                @pop_out="open_decisions_window"
                            />
                        </Teleport>
                        <!-- The plan the opened row follows, in the canvas pane's slot (`plan_target`), after
                         the decisions, which are the operator's to make. ONLY there: unlike the two
                         cards beside it, it never falls back under the row. A decision or a next
                         step is a thing to act on and has to be reachable everywhere; a plan is a
                         readout, and the session list is not where the operator wants it. -->
                        <Teleport v-if="row.focused && plan_view && plan_target" defer :to="plan_target">
                            <PlanCard
                                :card="plan_view"
                                :origin="bridge_origin()"
                                :reviews_on="!!payload?.reviews"
                                :frozen="frozen"
                                @complete="complete_plan"
                            />
                        </Teleport>
                        <Teleport v-else-if="row.focused && plan_pick && plan_target" defer :to="plan_target">
                            <PlanPick />
                        </Teleport>
                        <!-- The OPENED row's card: in the canvas pane when one is
                         mounted (`next_step_target`), else right under the row. A `none`
                         shows its reason here only. -->
                        <Teleport
                            v-if="!board && row.focused && row.next_step"
                            defer
                            :to="next_step_target || 'body'"
                            :disabled="!next_step_target"
                        >
                            <NextStepCard
                                :class="{ row__card: !next_step_target }"
                                :step="row.next_step"
                                :press="next_step_press(row)"
                                @do="do_next_step(row)"
                                @dismiss="dismiss_next_step(row)"
                            />
                        </Teleport>
                    </template>
                    <!-- The COMPLETE band's head folds it. Folded, it still counts what
                     it holds, so a finished session is never silently gone. Its
                     CLOSE ALL sits here, on the band it empties, never in the rack's
                     head: a control appears with its subject. -->
                    <div v-else-if="row.kind === 'cohort' && row.complete" class="row__complete-head">
                        <button
                            type="button"
                            class="row__fold"
                            :aria-expanded="complete_open"
                            :title="
                                complete_open
                                    ? 'Fold the finished sessions: Laya judged them done and none has a worktree'
                                    : 'Show the finished sessions: Laya judged them done and none has a worktree'
                            "
                            @click.stop="toggle_complete"
                        >
                            <span>{{ band_label(row) }}</span>
                            <span aria-hidden="true">{{ complete_open ? '▾' : '▸' }}</span>
                        </button>
                        <button
                            type="button"
                            :class="['fui-btn', 'row__btn', 'row__btn--danger', { 'row__btn--armed': complete_delete_armed }]"
                            :disabled="frozen || !payload?.reachable || !complete_sessions.length"
                            :title="`Close all ${complete_sessions.length} finished sessions, including rows hidden by search or +N MORE — press twice. Reopen from CLOSED.`"
                            :aria-label="`Close all ${complete_sessions.length} finished sessions${complete_delete_armed ? ' — confirm' : ''}`"
                            @click.stop="delete_all_complete"
                        >
                            {{ complete_delete_armed ? `CLOSE ${complete_sessions.length}?` : 'CLOSE ALL' }}
                        </button>
                    </div>
                    <button
                        v-else-if="is_directory_heading(row)"
                        type="button"
                        class="row__directory-toggle"
                        :aria-expanded="directory_expanded(row)"
                        :disabled="filter_active"
                        :title="`${directory_expanded(row) ? 'Collapse' : 'Expand'} ${row.text}`"
                        @click.stop="toggle_directory(row)"
                    >
                        <span class="row__directory-arrow" aria-hidden="true">{{ directory_expanded(row) ? '▾' : '▸' }}</span>
                        <span class="row__directory-name">{{ row.text }}</span><span
                            v-if="session_stats === 'on'"
                            class="row__directory-count"
                            >{{ row.cohort_count }}</span
                        >
                    </button>
                    <!-- The PAUSED band's head folds it; folded, it still counts what it holds. -->
                    <button
                        v-else-if="row.kind === 'cohort' && row.cohort === PAUSED_COHORT_LABEL"
                        type="button"
                        class="row__fold"
                        :aria-expanded="paused_expanded"
                        :disabled="filter_active"
                        :title="
                            paused_expanded
                                ? 'Fold the paused sessions: set aside until you come back to them'
                                : 'Show the paused sessions: set aside until you come back to them'
                        "
                        @click.stop="paused_open = !paused_open"
                    >
                        <span>{{ row.text }}</span><span aria-hidden="true">{{ paused_expanded ? '▾' : '▸' }}</span>
                    </button>
                    <button
                        v-else-if="row.kind === 'cohort' && row.cohort === 'Services'"
                        type="button"
                        class="row__fold"
                        :aria-expanded="services_expanded"
                        :disabled="filter_active"
                        @click.stop="services_open = !services_open"
                    >
                        <span>{{ band_label(row) }}</span><span aria-hidden="true">{{ services_expanded ? '▾' : '▸' }}</span>
                    </button>
                    <span v-else class="row__text">{{ row.kind === 'cohort' ? band_label(row) : row.text }}</span>
                    <FamilyFoldLine
                        v-if="row.kind === 'session' && row.node_id && fold_readouts.has(row.node_id)"
                        class="row__line2"
                        :readout="fold_readouts.get(row.node_id)!"
                    />
                </li>
            </ul>

            <button v-if="jump" type="button" class="rack__jump" @click="reveal_current">
                {{ jump }} {{ shown_rows.find(selected_row)?.auto_name || payload?.focused }}
            </button>
            <MissionBar
                v-if="missions"
                :missions="missions"
                :sessions="mission_sessions"
                :focused="mission_focused"
                :disabled="frozen"
                @act="send_mission"
            />
        </div>
        <SectionBand v-if="payload?.review_counts || device_rows">
            <!-- Absent while everything it could count or open is off: owned by `review-counts.ts`. -->
            <ReviewCounts v-if="payload?.review_counts" :counts="payload.review_counts" />
            <section v-if="device_rows" class="rack__devices">
                <button
                    type="button"
                    class="rack__devices-head"
                    :aria-expanded="devices_open"
                    :disabled="frozen"
                    :title="devices_open ? 'Hide CPU and memory per machine (stops sampling them)' : 'Show CPU and memory per machine'"
                    @click="send('devices')"
                >
                    <span
                        >DEVICES<template v-if="device_rows.length"> · {{ device_rows.length }}</template></span
                    >
                    <span
                        v-if="devices_flag"
                        :class="['rack__devices-flag', { 'rack__devices-flag--bad': devices_flag.bad }]"
                        :title="devices_flag.title"
                        >{{ devices_flag.text }}</span
                    >
                    <span aria-hidden="true">{{ devices_open ? '▾' : '▸' }}</span>
                </button>
                <!-- Open with nothing read yet: owned by `rack-view.ts` `RackPayload.devices` — see the note there. -->
                <p v-if="devices_open && !device_rows.length" class="rack__devices-wait">waiting for the first sample…</p>
                <ul v-if="devices_open && device_rows.length" class="rack__devices-list">
                    <li
                        v-for="device in device_rows"
                        :key="device.key"
                        :class="['device', `device--${device.tone}`, { 'device--has-memory': device.memory || device.causes }]"
                        :title="device.title"
                        :aria-label="device.title"
                    >
                        <span class="device__name" :style="{ gridRow: `span ${Math.max(device.meters.length, 1)}` }">
                            <i class="device__dot" aria-hidden="true" />
                            <span class="device__label">{{ device.label }}</span>
                            <span v-if="device.status" class="device__status">{{ device.status }}</span>
                        </span>
                        <template v-for="meter in device.meters" :key="meter.label">
                            <span class="device__kind">{{ meter.label }}</span>
                            <span class="device__value">{{ meter.text }}</span>
                            <span :class="['device__pct', { 'device__pct--warn': meter.warn, 'device__pct--bad': meter.bad }]">{{
                                meter.pct_text ?? (meter.pct === null ? '—' : `${meter.pct}%`)
                            }}</span>
                            <span
                                :class="['fui-meter', 'device__meter', { 'fui-meter--warn': meter.warn, 'fui-meter--bad': meter.bad }]"
                                aria-hidden="true"
                            >
                                <i class="fui-meter__fill" :style="{ width: `${meter.pct ?? 0}%` }" />
                            </span>
                            <!-- Always a cell, empty without a readout: the grid places a meter's cells by count. -->
                            <span
                                :class="['device__side', { 'device__side--warn': meter.side?.warn, 'device__side--bad': meter.side?.bad }]"
                            >
                                <template v-if="meter.side"
                                    ><span class="device__kind">{{ meter.side.label }}</span> {{ meter.side.text }}</template
                                >
                            </span>
                        </template>
                        <button
                            v-if="device.memory || device.causes"
                            type="button"
                            class="device__memory-toggle"
                            :style="{ gridRow: `1 / span ${Math.max(device.meters.length, 1)}` }"
                            :aria-expanded="memory_open"
                            :aria-label="memory_open ? 'Hide CPU by cause and memory by agent' : 'Show CPU by cause and memory by agent'"
                            :title="memory_open ? 'Hide CPU by cause and memory by agent' : 'Show CPU by cause and memory by agent'"
                            @click="toggle_memory"
                        >
                            <span aria-hidden="true">{{ memory_open ? '▾' : '▸' }}</span>
                        </button>
                        <DeviceCauses v-if="device.causes" :causes="device.causes" :open="memory_open" />
                        <ul v-if="device.memory && memory_open" class="device__memory">
                            <li v-for="row in device.memory.rows" :key="row.key" :title="row.title" :aria-label="row.title">
                                <span class="device__memory-name">{{ row.label }}</span>
                                <span>{{ row.text }}</span>
                            </li>
                            <li v-if="device.memory.more" class="device__memory-more">+{{ device.memory.more }} MORE</li>
                            <li
                                v-if="device.memory.orphans"
                                class="device__memory-orphans"
                                :title="device.memory.orphans.title"
                                :aria-label="device.memory.orphans.title"
                            >
                                <span>ORPHANS</span>
                                <span>{{ device.memory.orphans.text }}</span>
                            </li>
                        </ul>
                        <template v-if="device.jobs">
                            <button
                                type="button"
                                class="device__jobs-head"
                                :aria-expanded="jobs_open"
                                :title="device.jobs.title"
                                :aria-label="`${jobs_open ? 'Hide' : 'Show'} what ${device.label} runs. ${device.jobs.title}`"
                                @click="toggle_jobs"
                            >
                                <span aria-hidden="true">{{ jobs_open ? '▾' : '▸' }}</span>
                                <span class="device__jobs-kind">PROCESSES</span>
                                <span :class="['device__jobs-summary', { 'device__jobs-summary--failed': device.jobs.failed }]">{{
                                    device.jobs.summary
                                }}</span>
                            </button>
                            <p v-if="jobs_open && !device.jobs.failed" class="device__jobs-note">
                                Live processes grouped by task; queued work is not shown.
                            </p>
                            <ul v-if="jobs_open && device.jobs.rows.length" class="device__jobs">
                                <li v-for="job in device.jobs.rows" :key="job.key" :class="['job', `job--${job.tone}`]">
                                    <button
                                        type="button"
                                        class="job__head"
                                        :aria-expanded="expanded_jobs.has(job.key)"
                                        :title="job.title"
                                        :aria-label="job.title"
                                        @click="toggle_job(job.key)"
                                    >
                                        <span class="job__status">{{ job.status }}</span>
                                        <span class="job__label">{{ job.label }}</span>
                                        <span class="job__text">{{ job.text }}</span>
                                        <span class="job__chev" aria-hidden="true">{{ expanded_jobs.has(job.key) ? '▾' : '▸' }}</span>
                                    </button>
                                    <ul v-if="expanded_jobs.has(job.key)" class="job__groups">
                                        <li
                                            v-for="group in job.groups"
                                            :key="group.key"
                                            :class="{ 'job__group--held': group.held }"
                                            :title="group.title"
                                            :aria-label="group.title"
                                        >
                                            <span class="job__group-name">{{ group.name }}</span>
                                            <span>{{ group.text }}</span>
                                        </li>
                                    </ul>
                                </li>
                                <li v-if="device.jobs.more" class="device__memory-more">+{{ device.jobs.more }} MORE</li>
                            </ul>
                        </template>
                        <p v-if="device.lease" class="device__lease" :title="device.lease.title" :aria-label="device.lease.title">
                            <span class="device__jobs-kind">LEASE</span>
                            <span :class="['device__jobs-summary', { 'device__jobs-summary--failed': device.lease.warn }]">{{
                                device.lease.summary
                            }}</span>
                        </p>
                        <p
                            v-if="device.test_gate"
                            class="device__lease"
                            :title="device.test_gate.title"
                            :aria-label="device.test_gate.title"
                        >
                            <span class="device__jobs-kind">TESTS</span>
                            <span :class="['device__jobs-summary', { 'device__jobs-summary--failed': device.test_gate.warn }]">{{
                                device.test_gate.summary
                            }}</span>
                        </p>
                    </li>
                </ul>
            </section>
        </SectionBand>
    </div>
</template>

<style scoped>
/* No @import here: Vite scopes @imports inside scoped styles, which silently
   strips the shared FUI classes. They are loaded globally by `styles/boot.ts`. */
/* `100%`, NOT `100vh`. On the rack page this component is a flex child of a
   column that holds more than it, where `100vh` would overflow. The page gives
   html/body/#app `height: 100%`, so where the rack IS the whole document (a
   framed rack) this resolves to the viewport's height all the same. */
.rack {
    box-sizing: border-box;
    display: flex;
    flex-direction: column;
    height: 100%;
    min-height: 0;
    padding: 14px 12px;
    gap: 10px;
    overflow: hidden;
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    --fui-glass-fill: var(--rack-surface);
    color: var(--rack-text);
}

.rack__search {
    display: flex;
    align-items: center;
    gap: 8px;
}
.rack__search input {
    width: 100%;
    min-width: 0;
    min-height: 30px;
    padding: 5px 8px;
    font: inherit;
    font-size: 13px;
    color: var(--rack-text);
    background: var(--rack-raised);
    border: 1px solid rgba(147, 255, 212, 0.2);
    border-radius: 2px;
}
.rack__search input::placeholder {
    color: var(--rack-muted);
}
.rack__search input:focus-visible {
    outline: 1px solid var(--color-accent-green, #93ffd4);
}
.rack__search span {
    flex-shrink: 0;
    color: var(--rack-muted);
    font-size: 11px;
}

.rack__head {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex: 0 0 auto;
}

.rack__title {
    margin-right: auto;
    font-size: 15px;
    font-weight: 600;
    font-family: inherit;
    text-transform: none;
    letter-spacing: -0.02em;
}

/* The rack's button primitive, in the create accent: the colour of bringing
   something into being (`+ NEW`, the fork, CREATE). */
.rack__new {
    flex: 0 0 auto;
    cursor: pointer;
    background: transparent;
    color: #42ffa8; /* rack-local; deliberately not a shared token */
    border: 1px solid currentColor;
    border-radius: 2px;
    padding: 4px 10px;
    font: inherit;
    font-size: 13px;
    letter-spacing: 0.1em;
}
.rack__new:hover:not(:disabled) {
    background: rgba(66, 255, 168, 0.14);
}
.rack__new:active:not(:disabled) {
    transform: translateY(1px);
}

/* LAUNCH chips. `.fui-tag` shape in neutral ink — the open one takes the
   create accent's border, which is chrome (what the press will do), not a hue
   per profile. The meter sits under the label inside the chip so the column
   never reflows as usage moves. */
.rack__settings {
    flex: 0 0 auto;
    display: grid;
    gap: 10px;
    padding: 8px 10px;
    border-bottom: 1px solid rgba(180, 190, 200, 0.3);
}
/* The launch row. Each directory takes its name's width and the row's spare room; a name
   wraps to a new line before it is cut, and only a name wider than the rack is cut. */
.rack__projects {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    flex-shrink: 0;
}
.rack__project {
    flex: 1 1 auto;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    min-width: 64px;
    max-width: 100%;
    min-height: 38px;
}
.rack__project-name {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.rack__project-edit {
    flex: 0 0 auto;
    min-width: 38px;
    min-height: 38px;
}
.rack__project-note {
    margin: 4px 10px;
    font-size: 0.8rem;
}
.rack__launch-setup {
    display: grid;
    gap: 10px;
    min-width: 0;
}
@media (pointer: coarse) {
    .rack__project,
    .rack__project-edit {
        min-height: 44px;
        min-width: 44px;
    }
}
.rack__launch {
    position: relative;
    z-index: 4;
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
    flex: 0 0 auto;
}
.rack__launch-slot {
    display: inline-flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
}
.rack__launch-slot--open {
    flex-basis: 100%;
    padding: 8px 0;
}
.rack__chip {
    flex-direction: column;
    align-items: stretch;
    gap: 2px;
    cursor: pointer;
    background: transparent;
    color: rgba(244, 247, 255, 0.72);
    border-color: rgba(244, 247, 255, 0.28);
    font-size: 0.72rem;
}
.rack__chip:hover:not(:disabled) {
    background: rgba(255, 255, 255, 0.06);
}
.rack__chip--on {
    color: #f4f7ff;
    border-color: #42ffa8;
    background: rgba(66, 255, 168, 0.1);
}
.rack__chip:focus-visible {
    outline: 1px solid #42ffa8;
    outline-offset: 2px;
}
.rack__chip-warn {
    margin-left: 4px;
    color: #f8c146;
}
.rack__chip-meter {
    height: 3px;
    min-width: 28px;
}
/* The WEEKLY readout is the number, the 5-hour window the bar under it: two
   different windows, so neither restates the other. Amber at the warn line is
   the only colour (the hue contract above); a spent account dims as a whole. */
.rack__chip-head {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 6px;
}
.rack__chip-week {
    font-size: 0.68rem;
    font-variant-numeric: tabular-nums;
    color: var(--rack-text);
}
.rack__chip-week--warn {
    color: #f8c146;
    opacity: 1;
}
/* The offline red (`.device--bad`): not a level of usage, an account that runs nothing. */
.rack__chip-week--out {
    color: #ff7b72;
    letter-spacing: 0.06em;
}
.rack__chip--spent .rack__chip-label {
    text-decoration: line-through;
    opacity: 0.55;
}
/* AUTO: its second line is WHERE it lands, not a usage reading. Amber only
   when every account is spent and it is pointing at the soonest reset. */
.rack__chip-target {
    font-size: 0.68rem;
    opacity: 0.8;
    white-space: nowrap;
}
/* The chip AUTO lands on: a dashed outline in the same create accent, so it
   reads as "this one, by AUTO" beside AUTO's own solid accent. */
.rack__chip--auto-target {
    border-style: dashed;
    border-color: rgba(66, 255, 168, 0.6);
}
/* The lone `+ NEW` chip (fewer than two profiles) reads as the create button it is. */
.rack__chip--new {
    color: #42ffa8;
    border-color: currentColor;
    letter-spacing: 0.1em;
}

/* The selected profile expands in flow so its choices never cover search or sessions. */
.rack__fork {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
    padding: 4px;
    background: var(--rack-raised);
    border: 1px solid rgba(66, 255, 168, 0.45);
    border-radius: 2px;
}
.rack__fork-btn {
    display: inline-flex;
    align-items: center;
    cursor: pointer;
    background: transparent;
    color: #42ffa8;
    border: 1px solid currentColor;
    border-radius: 2px;
    padding: 3px 8px;
    font: inherit;
    font-size: 0.72rem;
    letter-spacing: 0.1em;
}
.rack__fork-btn:hover:not(:disabled) {
    background: rgba(66, 255, 168, 0.14);
}
.rack__fork-btn:focus-visible {
    outline: 1px solid #42ffa8;
    outline-offset: 2px;
}
/* The island wears the row mark's mint, so the press and the mark it leaves match. */
.rack__fork-island {
    color: var(--color-accent-green, #93ffd4);
}

.rack__notice {
    flex: 0 0 auto;
    margin: 0;
    font-size: 12px;
}

/* The PROFILE column. Unboxed mono ink, no hue (a profile is identity, not
   state), sized to the longest label the bridge lists — `ch` plus the
   letter-spacing per character — so the column holds still as rows come and go.
   Right-aligned inside that width: every label ends at the row's edge, whatever
   its length, and the negative margin takes back the spacing after the last letter. */
.row__profile {
    min-width: calc(var(--rack-profile-chars, 3) * (1ch + 0.08em));
    margin-right: -0.08em;
    text-align: right;
    font-size: 0.68rem;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    white-space: nowrap;
    color: var(--rack-muted);
    font-weight: 600;
}
.row__profile--none {
    opacity: 0.25;
}

/* The trailing cell: MODEL then PROFILE, right-aligned, so the profile labels'
   right edge (fixed min-width) and the model's right edge each sit at one x. */
.row__who {
    display: flex;
    justify-content: flex-end;
    align-items: baseline;
    gap: 8px;
}
/* MODEL beside the account — only when the list is wide enough to spare it.
   Narrower, the name keeps the width and only an UNUSUAL model prints, inline
   (`.row__model-inline`; `usual_model_label` owns which). Sentence case, as the
   model is named everywhere else. */
.row__model {
    display: none;
    font-size: 0.68rem;
    white-space: nowrap;
    color: var(--rack-muted);
}
@container rack-list (min-width: 440px) {
    .row__model {
        display: inline;
    }
    .row__model-inline {
        display: none;
    }
}

/* Render controls (FONT / RENDER / FAMILY, behind the head's ⚙). */
.rack__render {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
}
.rack__render-select {
    background: var(--rack-raised);
    border: 1px solid #ffffff42;
    border-radius: 6px;
    color: inherit;
    font: inherit;
    padding: 6px 10px;
    cursor: pointer;
}
/* The dropdown list itself is painted by the OS, which ignores the control's
   colors — without this it opens as white-on-white inside the dark panel. */
.rack__render-select option {
    background: var(--rack-raised);
    color: var(--rack-text);
}

.rack__empty {
    opacity: 0.6;
    font-size: 14px;
}
.rack__empty--warn {
    color: #ffd54f;
    opacity: 0.95;
}

/* Stacked rather than inline: `denied` carries Chrome's full settings path, and
   that string has to WRAP and stay readable — it is the only instruction on the
   one branch with no button to press. */
.rack__access {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 6px;
}
.rack__access-head {
    font-size: 12px;
    letter-spacing: 0.08em;
}
.rack__access-detail {
    font-size: 12px;
    opacity: 0.85;
    line-height: 1.45;
}
/* Borrows `.rack__new`'s shape (that class IS the rack's button primitive) and
   recolours to the warn amber
   it sits inside. Green there means "bring a session into being"; this asks for
   a permission, which is the callout's business, not a creation. */
.rack__access-btn {
    align-self: flex-start;
    margin-top: 2px;
    color: #ffd54f;
}
.rack__access-btn:hover:not(:disabled) {
    background: rgba(255, 213, 79, 0.14);
}

/* Frozen state (a satellite window only). The list is still worth reading (it's the last
   good snapshot), so it stays legible; only the ACTIONS go dead, because there
   is nothing on the other end to service them. */
.rack__frozen {
    flex: 0 0 auto;
    margin: 0;
}
.row--frozen.row--session {
    cursor: not-allowed;
}
.row--frozen.row--session:hover {
    background: none;
}
.rack button:disabled {
    cursor: not-allowed;
    opacity: 0.4;
}
.rack button:disabled:hover {
    background: transparent;
}

.rack__list {
    list-style: none;
    margin: 0;
    padding: 0;
    overflow-y: auto;
    scrollbar-width: none;
    flex: 1 1 auto;
    /* Without it a flex item never shrinks below its content, so a long rack
       overflowed the clipped `.rack` instead of scrolling inside the list. */
    min-height: 140px;
    /* The ledger: mark · name · ctx · (profile). Session rows are subgrids, so
       the trailing `auto` columns size to the widest cell in the WHOLE list and
       every row's value sits at one x. */
    display: grid;
    /* `auto`, not the mark width: a subgrid adds its row's padding and border to
       the edge items, so a FIXED first track would squeeze the mark into the gap. */
    grid-template-columns: auto minmax(0, 1fr) auto;
    /* What "wide enough for the MODEL readout" is measured against. */
    container: rack-list / inline-size;
    /* Attention messages and folded family summaries may need a second line. */
    grid-auto-rows: max-content;
    align-content: start;
    column-gap: 9px;
    --rack-mark-w: 9px;
    /* One family level. Family depth: owned by `.row__indent` (template) — see the note there. */
    --rack-depth-mark-step: 9px;
    --rack-depth-name-step: 14px;
}
.rack__list::-webkit-scrollbar {
    display: none;
}
.rack__list--profiles {
    grid-template-columns: auto minmax(0, 1fr) auto auto;
}
.rack__list--emoji {
    --rack-mark-w: 18px;
}

/* ↺ CLOSED: under the head, above LAUNCH — the undo sits next to where you look
   first. Capped so a long list scrolls instead of pushing the rack off. */
.rack__closed {
    flex: 0 0 auto;
    max-height: 30%;
    overflow-y: auto;
    padding: 0 6px;
}
.rack__closed-note {
    margin: 0;
    font-size: 12px;
    opacity: 0.6;
}
.rack__closed-head {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 6px 6px 2px;
    font-weight: 700;
    font-size: 12px;
}
.rack__closed-head .fui-techtext {
    flex: 1 1 auto;
}
/* A reboot's offer is the one the operator came for, so it is the bright one: the ↺ glyph's own
   green (`.closed__glyph`), until it is taken or dismissed. Armed turns it amber (`.row__btn--armed`, later). */
.rack__restore-btn,
.rack__restore-all {
    color: var(--color-accent-green, #93ffd4);
    border-color: rgba(147, 255, 212, 0.55);
    background: rgba(147, 255, 212, 0.1);
}
.rack__closed-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
}

/* DEVICES: in the band pinned under the list, so it is on screen however long the list is. The band's limit and its one
   scroll: owned by `section-band.ts` — see the note there. The head stays put while the band scrolls. */
.rack__devices {
    display: flex;
    flex-direction: column;
    gap: 4px;
}
.rack__devices-wait {
    margin: 0;
    padding: 0 6px;
    font-size: 11.5px;
    opacity: 0.55;
}
/* The cohort header's look (`.row--cohort`), as a button: it opens and closes. MISSIONS wears it too. */
.rack__devices-head,
.rack :deep(.missions__head) {
    display: flex;
    justify-content: space-between;
    align-items: center;
    width: 100%;
    padding: 0 6px 3px;
    background: transparent;
    border: 0;
    color: var(--rack-muted);
    font: inherit;
    font-size: 11.5px;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    cursor: pointer;
}
/* ONE RULE PER BOUNDARY. What the band holds (`ReviewCounts.vue`, DEVICES; either can be absent) is parted by the rule each
   draws on its own top edge, and by nothing else. A head draws its bottom rule only when something follows it in its
   section (an open section's rows, MISSIONS' missions): a closed one is its head alone, and ends on no rule above empty
   space. MISSIONS sits inside the list's scroll, under the list, and draws no top rule. `:last-child` and not
   `[aria-expanded]`: MISSIONS' head is no toggle, and an open section that drew nothing yet has nothing to part. */
.rack__devices {
    border-top: 1px solid var(--rack-raised);
    padding-top: 8px;
}
.rack__devices-head:not(:last-child),
.rack :deep(.missions__head:not(:last-child)) {
    border-bottom: 1px solid var(--rack-raised);
}
/* After the shared rule: an opaque head, so the rows scroll under it (`.rack__devices`). */
.rack__devices-head {
    position: sticky;
    top: 0;
    z-index: 1;
    flex: 0 0 auto;
    background: var(--rack-surface);
}
/* A closed section's alarm sits against the arrow and is the one part of the head that gives way: the label and
   the arrow keep their width, and a narrow rack clips the flag's tail (the device's name, never the number). */
.rack__devices-head > span {
    flex: 0 0 auto;
}
.rack__devices-head > .rack__devices-flag {
    flex: 0 1 auto;
    min-width: 0;
    margin-left: auto;
    margin-right: 10px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: var(--fui-warn, #f8c146);
}
.rack__devices-head > .rack__devices-flag--bad {
    color: var(--fui-bad, #ff7b72);
}
.rack__devices-list {
    list-style: none;
    margin: 0;
    padding: 0 6px;
    display: flex;
    flex-direction: column;
    gap: 6px;
}
/* name | CPU/RAM | value | % | meter | GPU/SWAP — one row per meter, the name spanning them. The last cell is
   the row's second readout (`device-readout.ts` `DeviceSide`): it takes its text's width, the bar gives way. */
.device {
    display: grid;
    grid-template-columns: minmax(0, max-content) auto auto auto minmax(28px, 1fr) auto;
    column-gap: 8px;
    row-gap: 2px;
    align-items: center;
    font-size: 12.5px;
    font-variant-numeric: tabular-nums;
}
.device--has-memory {
    grid-template-columns: minmax(0, max-content) auto auto auto minmax(28px, 1fr) auto 28px;
}
.device__memory-toggle {
    grid-column: 7;
    align-self: stretch;
    min-height: 28px;
    padding: 0;
    border: 0;
    background: transparent;
    color: var(--color-accent-green, #93ffd4);
    font: inherit;
    cursor: pointer;
    opacity: 0.65;
}
.device__memory-toggle:hover,
.device__memory-toggle:focus-visible {
    opacity: 1;
}
@media (pointer: coarse) {
    .device--has-memory {
        grid-template-columns: minmax(0, max-content) auto auto auto minmax(28px, 1fr) auto 44px;
    }
    .device__memory-toggle {
        min-height: 44px;
    }
}
.device__name {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
    align-self: start;
    padding-top: 1px;
}
.device__label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    letter-spacing: 0.04em;
}
.device__dot {
    flex: 0 0 auto;
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--color-accent-green, #93ffd4);
}
.device--wait .device__dot {
    background: rgba(244, 247, 255, 0.35);
}
.device--bad .device__dot {
    background: #ff7b72;
}
.device--wait .device__value,
.device--wait .device__pct,
.device--wait .device__meter {
    opacity: 0.5;
}
.device__status {
    font-size: 11px;
    letter-spacing: 0.06em;
    opacity: 0.6;
}
.device--bad .device__status {
    color: #ff7b72;
    opacity: 0.9;
}
.device__kind {
    font-size: 11px;
    letter-spacing: 0.06em;
    opacity: 0.55;
}
.device__value {
    text-align: right;
    white-space: nowrap;
}
.device__pct {
    text-align: right;
    min-width: 3.2em;
    opacity: 0.8;
}
.device__pct--warn {
    color: #f8c146;
    opacity: 1;
}
.device__meter {
    height: 3px;
}
.device__side {
    text-align: right;
    white-space: nowrap;
    font-size: 11.5px;
    opacity: 0.8;
}
.device__side--warn {
    color: #f8c146;
    opacity: 1;
}
/* A disk's second step, after the amber every meter has: after the `--warn` rules, so it wins where both are set. */
.device__pct--bad,
.device__side--bad {
    color: var(--fui-bad, #ff7b72);
    opacity: 1;
}
.device--wait .device__side {
    opacity: 0.5;
}
/* Who holds that memory: a ranking under the meters, on the row's whole width. */
.device__memory {
    grid-column: 1 / -1;
    list-style: none;
    margin: 2px 0 0;
    padding: 0 0 0 13px;
    display: flex;
    flex-direction: column;
    gap: 1px;
    font-size: 11.5px;
    opacity: 0.8;
}
.device__memory li {
    display: flex;
    justify-content: space-between;
    gap: 8px;
}
.device__memory-name {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.device__memory-more {
    opacity: 0.6;
    letter-spacing: 0.06em;
}
.device__memory-orphans {
    color: #f8c146;
    letter-spacing: 0.04em;
}
/* What a compute host runs: one closed line naming its busy jobs, opening to a row per job, each opening to its
   processes. Running wears the rack's green, held the amber every wait wears, idle stays quiet. */
.device__jobs-head {
    grid-column: 1 / -1;
    display: flex;
    align-items: center;
    gap: 6px;
    min-height: 28px;
    padding: 0 0 0 13px;
    border: 0;
    background: transparent;
    color: inherit;
    font: inherit;
    font-size: 11.5px;
    text-align: left;
    cursor: pointer;
    opacity: 0.8;
}
.device__jobs-head:hover,
.device__jobs-head:focus-visible {
    opacity: 1;
}
.device__jobs-kind {
    letter-spacing: 0.06em;
    opacity: 0.55;
}
.device__jobs-summary {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.device__jobs-summary--failed {
    color: #f8c146;
    letter-spacing: 0.04em;
}
.device__jobs-note {
    grid-column: 1 / -1;
    margin: 0;
    padding-left: 13px;
    font:
        0.78rem system-ui,
        sans-serif;
}
/* This machine's resource lease: who holds the GPU's GB budget, the subscription login and the CPU. A readout, not a
   control, so it is the JOBS line's look without its button; amber when a slot is full or has work waiting. */
.device__lease {
    grid-column: 1 / -1;
    display: flex;
    align-items: center;
    gap: 6px;
    margin: 0;
    min-height: 22px;
    padding: 0 0 0 13px;
    font-size: 11.5px;
    opacity: 0.8;
}
.device__jobs {
    grid-column: 1 / -1;
    list-style: none;
    margin: 0;
    padding: 0 0 0 13px;
    display: flex;
    flex-direction: column;
    font-size: 11.5px;
}
.job__head {
    display: grid;
    grid-template-columns: 7ch minmax(0, 1fr) auto 1em;
    align-items: center;
    gap: 6px;
    width: 100%;
    min-height: 28px;
    padding: 0;
    border: 0;
    background: transparent;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
}
.job__label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    letter-spacing: 0.04em;
}
.job__text {
    white-space: nowrap;
    opacity: 0.8;
}
.job__chev {
    opacity: 0.45;
}
.job__head:hover .job__chev,
.job__head:focus-visible .job__chev {
    opacity: 1;
}
.job--run .job__status {
    color: var(--color-accent-green, #93ffd4);
}
.job--held {
    color: #f8c146;
}
.job--idle .job__head,
.job--other .job__head {
    opacity: 0.6;
}
.job__groups {
    list-style: none;
    margin: 0 0 4px;
    padding: 0 0 0 calc(7ch + 6px);
    display: flex;
    flex-direction: column;
    gap: 1px;
    opacity: 0.8;
}
.job__groups li {
    display: flex;
    justify-content: space-between;
    gap: 8px;
}
.job__group-name {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.job__group--held {
    color: #f8c146;
}
@media (pointer: coarse) {
    .device__jobs-head,
    .job__head {
        min-height: 44px;
    }
}
.row__mission {
    flex: 0 0 auto;
    color: var(--color-accent-green, #93ffd4);
    font-size: 10px;
}
.row__progress {
    flex: 0 0 auto;
    font-size: 11px;
    font-variant-numeric: tabular-nums;
    color: var(--rack-muted);
    white-space: nowrap;
}

.row {
    grid-column: 1 / -1;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 9px 6px;
    border-left: 2px solid transparent;
    font-size: 14px;
    line-height: 1.4;
    /* Resolved HERE, where `--rack-depth` is set inline; on the list it would read 0. */
    --rack-depth-indent: calc(var(--rack-depth, 0) * (var(--rack-depth-mark-step) + var(--rack-depth-name-step)));
}
.row--session {
    display: grid;
    grid-template-columns: subgrid;
    align-items: center;
    cursor: pointer;
}
/* A hairline between neighbours instead of a box round every name. */
.row--session + .row--session {
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.035);
}
.row--session:hover {
    background: rgba(255, 255, 255, 0.06);
}
/* Keep the subgrid aligned. The solid rail grows inward and survives hover and warning outlines. */
.row--session.row--focused {
    --selection: var(--color-accent-green, #93ffd4);
    outline: 1px solid #508277;
    border-radius: 6px;
    outline-offset: -1px;
    border-left-color: var(--selection);
    box-shadow: inset 4px 0 var(--selection);
    background: #233f3d;
}
.row--dim {
    opacity: 0.55;
}
.row__main:has(.row__step-limit) .row__title {
    flex-basis: min(15ch, 80%);
}
.row__step-limit {
    order: 2;
    background: #481c25;
    border-color: #ff6878;
    color: #ffbdc4;
}
.row--session:has(.row__step-limit) {
    outline: 1px solid #ff6878;
    outline-offset: -1px;
    background-color: #ff526214;
}
.row--focused:has(.row__step-limit) {
    background-color: #ff52622b;
}
/* Note lines are context, not targets — indented and never clickable. */
.row--note {
    padding-left: calc(var(--rack-mark-w) + 17px + var(--rack-depth-indent));
    font-size: 12.5px;
    opacity: 0.5;
    cursor: default;
}
.row--overflow,
.row--empty {
    opacity: 0.5;
    font-style: italic;
    cursor: default;
}
/* The state marks carry urgency within each directory. */
.row--cohort {
    cursor: default;
    margin-top: 9px;
    padding-bottom: 6px;
    border-bottom: 1px solid var(--rack-raised);
    color: var(--rack-muted);
    font-size: 12px;
    letter-spacing: 0.02em;
}
.row--cohort:first-child {
    margin-top: 0;
}
/* The COMPLETE band's head: a fold button that keeps the head's look, then CLOSE ALL. */
.row__complete-head {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
}
.row__complete-head .row__fold {
    flex: 1;
    min-width: 0;
    min-height: 28px;
}
.row__complete-head .row__btn {
    flex: 0 0 auto;
    min-height: 28px;
}
@media (pointer: coarse) {
    .row__complete-head .row__fold,
    .row__complete-head .row__btn {
        min-height: 44px;
    }
}
.row__fold {
    display: flex;
    justify-content: space-between;
    align-items: center;
    width: 100%;
    padding: 0;
    background: transparent;
    border: 0;
    color: inherit;
    font: inherit;
    letter-spacing: inherit;
    text-transform: inherit;
    cursor: pointer;
}

.row__text {
    flex: 1 1 auto;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
/* The name cell uses all remaining width; controls overlay it only while interacting. */
.row__main {
    position: relative;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px 7px;
    min-width: 0;
}
.row--playbook .row__main {
    grid-column: 2 / -1;
    flex-wrap: nowrap;
}
.row--service .row__main {
    grid-column: 2 / -1;
}
.row--service .row__title {
    flex: 0 1 auto;
}
.row--service .row__name {
    overflow-wrap: anywhere;
    white-space: normal;
}
.row--session {
    min-height: 30px;
}
.rack--compact .row--session {
    padding-top: 3px;
    padding-bottom: 3px;
}
.rack--compact .row__main {
    row-gap: 1px;
}
/* Compact spends the branch name before it spends a line: the status alone still fits, and the
   mark's tooltip has the branch in full. */
.rack--compact .row__title {
    --island-label-min: 0px;
}
.rack--compact .row--cohort {
    margin-top: 4px;
    padding-top: 4px;
    padding-bottom: 4px;
}
.rack--compact .rack__body {
    gap: 8px;
}
.rack--compact .rack__attention {
    padding-top: 2px;
    padding-bottom: 4px;
}
@media (pointer: coarse) {
    .rack--compact .row--session {
        min-height: 44px;
    }
}
.row__indent {
    flex: 0 0 auto;
    width: var(--rack-depth-indent);
    text-align: right;
    color: var(--family-color);
}
/* After the name: muted and smaller, so the name is what the eye lands on. */
.row--session .row__text {
    flex-basis: 100%;
    order: 3;
    font-size: 12px;
    color: var(--rack-muted);
}
.row--service .row__text {
    flex: 0 1 auto;
    order: 0;
    white-space: normal;
    overflow-wrap: anywhere;
}
.row--session .row__text:empty {
    display: none;
}
.row__ctx-col:empty {
    min-width: 0;
}
.row__ctx-col {
    text-align: right;
    font-size: 12px;
    font-variant-numeric: tabular-nums;
    min-width: 4ch;
    white-space: nowrap;
}

.row__title {
    /* A branch shorter than this wraps the status under the name rather than cutting it: `IslandMark.vue`. */
    --island-label-min: 14ch;
    flex: 1 1 0;
    min-width: 0;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 1px 8px;
}
/* The name asks for its whole width, so the status joins its line only where it cuts nothing. */
.row__title:has(> .island) > .row__name {
    flex-grow: 0;
}

/* The session name, boxed: the rename door. Same frame and padding as the
   `.row__rename` input it turns into, so a click swaps one for the other
   without the row moving. Neutral ink at rest, the input's mint on hover —
   the box is chrome until you reach for it. */
.row__name {
    flex: 1 1 auto;
    min-width: 0;
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    background: transparent;
    color: inherit;
    /* Boxed only while the row is hovered or focused: the same door, a quarter
       of the ink. A box on every row at rest is most of the panel's weight. */
    border: 1px solid transparent;
    border-radius: 2px;
    padding: 0 6px;
    margin-left: -7px;
    font: inherit;
    line-height: inherit;
    text-align: left;
    cursor: pointer;
}
/* The box and the text cursor say "this press edits", so only the door wears them
   (`name_renames`): on every other row the name is one more place to press the row. */
.row__name--door {
    cursor: text;
}
.row--session:hover .row__name--door {
    border-color: rgba(244, 247, 255, 0.22);
}
.row__name--door:hover:not(:disabled),
.row__name:focus-visible {
    border-color: var(--color-accent-green, #93ffd4);
    background: rgba(147, 255, 212, 0.06);
    outline: none;
}
/* A dead row's name: nothing to rename, so no box. */
.row__name--static {
    border-color: transparent;
    cursor: inherit;
}
/* Locked while the session is still starting (`name_locked`): the box stays
   drawn so nothing moves when it unlocks, but reads as not-yet. Scoped under
   `.rack` in front to outrank `.rack button:disabled`'s not-allowed cursor. */
.rack .row__name--locked {
    border-style: dashed;
    opacity: 0.55;
    cursor: progress;
}
.row__mark {
    flex: 0 0 auto;
    color: var(--color-accent-green, #93ffd4);
}
/* The operator's star. `--rack-star` is used for nothing else on this page: every other hue here
   is the rack's reading of a session, and this one mark is the operator's own. */
.rack {
    --rack-star: #ff9ad5;
}
.row__star {
    display: inline-flex;
    flex: 0 0 auto;
    width: 24px;
    height: 24px;
    padding: 0;
    cursor: pointer;
    background: transparent;
    border: 1px solid transparent;
    border-radius: 2px;
    color: var(--rack-muted);
}
.row__star--on {
    color: var(--rack-star);
}
.row__star:hover:not(:disabled),
.row__star:focus-visible {
    color: var(--rack-star);
    border-color: currentColor;
    outline: none;
}
@media (pointer: coarse) {
    .row__star {
        width: 44px;
        height: 32px;
    }
}
.rack__star-filter {
    flex: 0 0 auto;
    gap: 4px;
    min-width: 28px;
    min-height: 30px;
    padding: 0 8px;
    color: var(--rack-star);
    font-variant-numeric: tabular-nums;
}
.rack__star-filter--on {
    border-color: var(--rack-star);
    background: color-mix(in srgb, var(--rack-star) 16%, transparent);
}
@media (pointer: coarse) {
    .rack__star-filter {
        min-width: 44px;
        min-height: 44px;
    }
}
/* Context left: muted while there's room, the armed-✕ amber at ≤25%, the danger
   red at ≤10% (thresholds: multi-terminal-layout.ts). */
.row__ctx--normal {
    opacity: 0.6;
}
.row__ctx--low {
    color: #f8c146;
}
.row__ctx--critical {
    color: #ff7b72;
    font-weight: 600;
}

/* Inline rename field. Sharp cells + mint rule, the same FUI vocabulary the
   rest of the rack uses; `font: inherit` keeps it on the mono grid so the row
   doesn't jump height when it swaps in. The row wraps so a validation message
   can take its own line instead of squeezing the input. */

.row__rename {
    flex: 1 1 auto;
    min-width: 0;
    background: rgba(147, 255, 212, 0.06);
    color: #f4f7ff;
    border: 1px solid var(--color-accent-green, #93ffd4);
    border-radius: 2px;
    padding: 0 6px;
    font: inherit;
    font-size: 14px;
    outline: none;
}
.row__rename:focus {
    background: rgba(147, 255, 212, 0.12);
}
/* Amber, not red: the name is not accepted YET, but nothing has failed and
   nothing was destroyed — matching the DETACHED tag's warn hue. */
.row__rename--bad {
    border-color: #f8c146;
}

/* The second line: under the NAME, out to the row's end. */
.row__line2 {
    grid-column: 2 / -1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: 12px;
    padding-bottom: 2px;
}
/* What the row SAID that the search matched. The marks are chrome mint, never a state hue. */
.row__said {
    opacity: 0.9;
}
.row__said::before {
    content: '“ ';
    opacity: 0.5;
}
.row__said mark {
    background: rgba(147, 255, 212, 0.18);
    color: var(--color-accent-green, #93ffd4);
    border-radius: 2px;
}
/* Why the agent wants you — the reason this row is at the top. */
.row__ask {
    opacity: 0.9;
}
.row__ask::before {
    content: '↳ ';
    opacity: 0.5;
}
/* The suggested next step's chip: chrome mint, never a state hue (the rack's hue contract). */
.row__next {
    color: var(--color-accent-green, #93ffd4);
    font-family: ui-monospace, 'SF Mono', Menlo, monospace;
    font-size: 11.5px;
    letter-spacing: 0.02em;
}
/* The opened row's card when no canvas pane holds it: the row's full width, under its name. */
.row__card {
    grid-column: 2 / -1;
    margin: 2px 0 4px;
}
/* A cut-off turn's reason (🪫 / 🔋 / 🛑), in the armed amber: look at this. */
.row__cut {
    color: #f8c146;
}

.row__rename-error {
    color: #f8c146;
    font-size: 11.5px;
    letter-spacing: 0.04em;
}

/* Colour is bound inline from display_state_color_css (see dot_style), so this
   surface cannot drift from any other that draws a state. Only the pulse lives
   here. */
.dot {
    flex: 0 0 auto;
    width: 9px;
    height: 9px;
    border-radius: 50%;
    background: #6b7683;
}
.dot--fresh {
    background: transparent;
    box-shadow: inset 0 0 0 2px currentColor;
}
/* Emoji remain the visible state label; their title and accessible name carry the words. */
/* The state mark plus, on a finished turn with work left, Laya's ⚠️ pinned to
   its lower-right corner — it rides the mark rather than taking a column, so
   names stay aligned whether or not a row carries it. */
.mark {
    position: relative;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    min-width: var(--rack-mark-w);
    translate: calc(var(--rack-depth, 0) * var(--rack-depth-mark-step)) 0;
}
.mark__open-work {
    position: absolute;
    right: -4px;
    bottom: -5px;
    padding: 0;
    border: 0;
    background: none;
    cursor: pointer;
    font-size: 11px;
    line-height: 1;
    font-family: 'Apple Color Emoji', 'Segoe UI Emoji', 'Noto Color Emoji', sans-serif;
}
.mark__open-work:disabled {
    cursor: default;
}
span.mark__open-work {
    cursor: default;
}
/* stuck.py's 🧱 rides the upper-right corner, opposite the ⚠️, so a row can carry both. */
.mark__stuck {
    position: absolute;
    right: -4px;
    top: -5px;
    font-size: 11px;
    line-height: 1;
    font-family: 'Apple Color Emoji', 'Segoe UI Emoji', 'Noto Color Emoji', sans-serif;
}
/* The raised strip a row's controls sit on when they lie over its name. */
.mark__answers,
.row__actions {
    padding: 3px 5px;
    border: 1px solid color-mix(in srgb, var(--rack-muted) 55%, transparent);
    border-radius: 5px;
    background: var(--rack-raised);
    box-shadow: 0 2px 8px #0005;
}
/* The ⚠️'s answers: opened by a press, beside the mark, over the name — never a column. The mark's `translate` makes it a
   stacking context, so the answers' own z-index cannot lift them over the name: the mark is lifted while they are open,
   or the name takes every press meant for them. */
.mark:has(> .mark__answers) {
    z-index: 4; /* over `.row__actions` too, on a narrow rack */
}
.mark__answers {
    position: absolute;
    left: calc(100% + 2px);
    top: 50%;
    transform: translateY(-50%);
    z-index: 3;
    display: inline-flex;
    gap: 4px;
}
.mark__answer {
    min-width: 28px;
    min-height: 28px;
    padding: 0;
}
.mark__held {
    align-self: center;
    padding: 0 6px;
    font-size: 11px;
    color: var(--rack-muted);
}
@media (hover: none) {
    .mark__answer {
        min-width: 44px;
        min-height: 44px;
    }
}
.glyph {
    flex: 0 0 auto;
    width: var(--rack-mark-w);
    font-size: 18px;
    line-height: 1;
    text-align: center;
    font-family: 'Apple Color Emoji', 'Segoe UI Emoji', 'Noto Color Emoji', sans-serif;
}
.row--idle:not(.row--focused) .row__name {
    color: var(--rack-muted);
}
.row--idle .dot {
    background: none !important;
    box-shadow: inset 0 0 0 1.5px var(--rack-muted);
}
.row--asking .dot {
    background: #ffbe68 !important;
    border-radius: 2px;
    rotate: 45deg;
}
.row--asking:not(.row--focused) .row__name {
    color: #ffe0ae;
}
.row--focused :is(.row__mark, .row__profile) {
    color: var(--selection);
}
/* Two states move, dot or emoji. Attention pulses — it's the one asking for
   you; background breathes, shallower and at half the rate — work still
   running, so don't close it. Periods ride `dot_style` (state_pulse_period_ms);
   these are fallbacks. */
.mark--attention {
    animation: rack-pulse 1.6s ease-in-out infinite;
}
@keyframes rack-pulse {
    0%,
    100% {
        opacity: 1;
    }
    50% {
        opacity: 0.78;
    }
}
.mark--background {
    animation: rack-breathe 3.2s ease-in-out infinite;
}
@keyframes rack-breathe {
    0%,
    100% {
        opacity: 1;
    }
    50% {
        opacity: 0.86;
    }
}

@media (prefers-reduced-motion: reduce) {
    .mark--attention,
    .mark--background {
        animation: none;
    }
}

/* ── Worktree create progress ──────────────────────────────────────────────
   Both readouts ride `.row__line2`, like a rename validation message. */

.row__creating {
    color: rgba(150, 195, 175, 0.85);
    font-size: 11px;
    letter-spacing: 0.06em;
}

.row__creating-meter {
    margin: 1px 0 3px;
    padding-bottom: 0;
    height: 3px;
    --fui-meter-color: #42ffa8;
}

/* The fill's WIDTH is the determinate part (step N of 4, bound inline). This
   is the continuous part: a quantized march inside whatever width the current
   step has, so a step that takes 90 s still reads as running rather than hung.

   `steps(8, jump-none)` and not a smooth slide: motion on these pages is
   quantized throughout; a system switches, it does not drift.

   This LOOPS, and it is the one kind that may: a frozen spinner communicates
   nothing (WCAG 2.2.2). It is also NOT gated on reduced motion, for the same
   reason. It stops dead when the row stops being a creating row, because the
   element is gone. Do not delete this as ambient motion. */
/* The marching stripes themselves: `.fui-meter--march`, owned by
   styles/fui-panel.css — see the note there. The exemption above is why
   this one loops and is not gated on reduced motion. */

/* Amber, matching the rename error: this is "look at this", not "danger". The
   plugin expires it, and a retry of the same branch clears it at once. */
.row__create-error {
    flex: 1 0 100%;
    color: #f8c146;
    font-size: 11.5px;
    letter-spacing: 0.04em;
}

/* Full-width names at rest. Absolute controls cannot resize a row on hover, focus or arming.
   Touch keeps controls below the name; starred rows retain an independent visible mark. */
.row__actions {
    position: absolute;
    right: 0;
    top: 50%;
    transform: translateY(-50%);
    z-index: 3;
    display: flex;
    align-items: center;
    gap: 4px;
    max-width: 100%;
    opacity: 0;
    pointer-events: none;
}
.row:hover .row__actions,
.row:has(:focus-visible) .row__actions,
.row__actions:has(.row__btn--armed, :popover-open) {
    opacity: 1;
    pointer-events: auto;
}
.row__main[data-agent-role='coordinator'] {
    --rack-role: #ffda78;
}
.row__main[data-agent-role='plan'] {
    --rack-role: #c6abff;
}
.row__main[data-agent-role='fix'] {
    --rack-role: #ffab87;
}
.row__main[data-agent-role='skill'] {
    --rack-role: #86d5ff;
}
.row__main[data-agent-role='playbook'] {
    --rack-role: #8fe3b0;
}
.row__role-mark,
.row__star-mark,
.row__pause-mark {
    display: inline-flex;
    flex: 0 0 auto;
}
.row__handoff,
.row__role-mark {
    color: var(--rack-role);
}
/* The playbook mark is a button: 24px to press, and the 18px glyph stays where the other marks have theirs. */
.row__role-mark--door {
    padding: 3px;
    margin: -3px;
    border: 0;
    border-radius: 4px;
    background: none;
    cursor: pointer;
}
.row__role-mark--door:is(:hover, :focus-visible) {
    background: color-mix(in srgb, var(--rack-role) 22%, transparent);
}
.row__role-mark ~ .row__name {
    color: color-mix(in srgb, var(--rack-role) 40%, var(--rack-text));
}
.row__star-mark {
    color: var(--rack-star);
}
.row__role-mark svg {
    width: 18px;
    height: 18px;
    fill: currentColor;
}
.row__star-mark svg,
.row__pause-mark svg {
    width: 12px;
    height: 12px;
    fill: currentColor;
}
/* The operator's pause: their own mark like the star, so it takes the star's hue, quieter. */
.rack {
    --rack-pause: color-mix(in srgb, var(--rack-star) 70%, var(--rack-muted));
}
.row__pause-mark {
    color: var(--rack-pause);
}
.row__pause--on,
.row__pause:hover:not(:disabled),
.row__pause:focus-visible {
    color: var(--rack-pause);
}
.pause-menu,
.worker-prs {
    box-sizing: border-box;
    background: var(--rack-raised);
    color: var(--rack-text);
    border: 1px solid var(--rack-muted);
    border-radius: 6px;
    box-shadow: 0 4px 18px #0006;
}
.pause-menu {
    min-width: 11rem;
    padding: 8px;
}
/* Only while open: a `display` on the closed popover would beat the browser's own `display: none`
   and leave every row's menu drawn over the rack. */
.pause-menu:popover-open {
    display: flex;
    flex-direction: column;
    gap: 2px;
}
.pause-menu strong {
    font-size: 0.7rem;
    letter-spacing: 0.12em;
    color: var(--rack-muted);
    padding: 2px 6px 4px;
}
.pause-menu__choice {
    text-align: left;
    padding: 6px;
    cursor: pointer;
    color: inherit;
    background: transparent;
    border: 1px solid transparent;
    border-radius: 3px;
    font: inherit;
}
.pause-menu__choice:hover:not(:disabled),
.pause-menu__choice:focus-visible {
    border-color: currentColor;
    outline: none;
}
@media (pointer: coarse) {
    .pause-menu__choice {
        padding: 10px 6px;
    }
}
@supports (position-area: bottom) {
    .pause-menu,
    .worker-prs {
        inset: auto;
        margin: 4px 0;
        position-try-fallbacks:
            flip-block,
            flip-inline,
            flip-block flip-inline;
    }
    .pause-menu {
        position-area: bottom span-left;
    }
    .worker-prs {
        position-area: bottom span-right;
    }
}
@media (hover: none) {
    .row__actions {
        position: static;
        transform: none;
        flex: 0 0 100%;
        justify-content: flex-end;
        opacity: 1;
        pointer-events: auto;
        background: transparent;
        border: 0;
        box-shadow: none;
        padding: 2px 0;
    }
}

.worker-prs {
    width: min(22rem, calc(100vw - 16px));
    max-height: min(50dvh, 26rem);
    padding: 12px;
    overflow: auto;
    white-space: normal;
    overflow-wrap: anywhere;
}

.worker-prs__own {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 14px;
    margin: 6px 0 10px;
    padding: 0;
    list-style: none;
}
.worker-prs__own a {
    color: #42ffa8;
}

/* PR / CLEAN sit in the same row strip as ✕ but act on the BRANCH (push it,
   or clear it away once landed), so they get their own hue rather than the blue
   the session actions share. */
.row__btn--pr {
    color: #8cd9b0;
    letter-spacing: 0.06em;
}
.row__btn--pr-open {
    color: #42ffa8;
}
.row__btn--pr:disabled {
    opacity: 0.7;
    cursor: default;
}

.row__btn {
    cursor: pointer;
    background: transparent;
    color: #79c0ff;
    border: 1px solid rgba(121, 192, 255, 0.4);
    border-radius: 2px;
    padding: 1px 7px;
    font: inherit;
    font-size: 12px;
}
.row__btn:hover {
    background: rgba(121, 192, 255, 0.16);
}
.row__btn--danger {
    color: #ff7b72;
    border-color: rgba(255, 123, 114, 0.4);
}

/* Armed ✕: the same amber as every armed `CONFIRM?`, so an armed
   control looks identical wherever it appears in this window. Declared AFTER
   `--danger` so it wins the color. */
.row__btn--armed {
    color: #f8c146;
    border-color: rgba(248, 193, 70, 0.55);
    background: rgba(248, 193, 70, 0.14);
}
/* Needs the same specificity as `.row__btn:hover` above, or the armed button
   reverts to the blue hover the moment you move to click it. */
.row__btn--armed:hover {
    background: rgba(248, 193, 70, 0.24);
}
.row__btn--danger:hover {
    background: rgba(255, 123, 114, 0.16);
}
.rack :deep(.fui-btn:not(.row__btn)) {
    border: 1px solid color-mix(in srgb, var(--rack-muted) 32%, transparent);
    border-radius: 5px;
    background: transparent;
    color: var(--rack-text);
    padding: 5px 8px;
    font: inherit;
    font-size: 12px;
    cursor: pointer;
}
.rack :deep(.fui-btn:not(.row__btn):hover:not(:disabled)) {
    background: var(--rack-raised);
}
.rack :deep(.fui-btn:disabled) {
    opacity: 0.4;
    cursor: not-allowed;
}
.rack .rack__project {
    padding: 8px 10px;
    font-size: 14px;
    font-weight: 550;
    background: var(--rack-raised);
}
.rack .rack__project-edit {
    gap: 5px;
    color: var(--rack-muted);
}
.rack :is(.rack__project, .rack__project-edit, .rack__settings .fui-btn)[aria-expanded='true'] {
    background: var(--rack-raised);
    border-color: var(--rack-text);
    color: var(--rack-text);
}
.rack__search input {
    border-radius: 5px;
    min-height: 36px;
}
/* Settings and launch choices may grow; the section band owns a separate visible region. From a basis of 0, so a long list
   takes no height from the band, and never under a quarter: a short window squeezes the band, not the agents. */
.rack__body {
    display: flex;
    flex-direction: column;
    gap: 12px;
    flex: 1 1 0;
    min-height: 25%;
    overflow-y: auto;
    overflow-x: hidden;
}
.rack__head,
.rack__search,
.rack__attention,
.rack__create {
    flex-shrink: 0;
}
.rack__session-count {
    font-size: 12px;
    font-weight: 400;
    color: var(--rack-muted);
    margin-left: 8px;
}
.rack__attention {
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
    align-items: flex-start;
    padding: 8px 2px 12px;
}
.rack__summary-copy {
    flex: 1 1 164px;
    min-width: 0;
    margin: 0;
    color: var(--rack-muted);
    font-size: 12px;
}

.rack__weekly {
    flex: 1 1 240px;
    min-width: 0;
}
.rack__weekly-label {
    font-size: 13px;
    color: var(--rack-text);
    font-weight: 600;
    margin-bottom: 4px;
}
.rack__weekly-profiles {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(58px, 1fr));
    gap: 4px;
}
.rack__weekly-profile {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 1px;
    border-radius: 5px;
    min-width: 0;
    font: 600 12px/1.25 system-ui;
    color: var(--rack-muted);
    background: var(--rack-raised);
    border: 1px solid transparent;
    cursor: pointer;
    overflow: hidden;
    padding: 3px 2px 5px;
    position: relative;
}
.rack__weekly-profile span {
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.rack__weekly-profile b {
    font-size: 14px;
    color: var(--rack-text);
    font-variant-numeric: tabular-nums;
}
.rack__weekly-profile--current,
.rack__weekly-profile--current b {
    color: var(--color-accent-green);
    background: #233f3d;
    border-color: #558e80;
}
.rack__weekly-profile--warn b {
    color: var(--fui-warn, #f8c146);
}
.rack__weekly-profile--out b {
    color: #ff7b72;
}
.rack__weekly-profile:hover {
    border-color: currentColor;
}
.rack__weekly--inline,
.rack__weekly--inline .rack__weekly-profiles {
    display: flex;
    align-items: center;
    gap: 5px;
    max-width: max-content;
}
.rack__weekly--inline .rack__weekly-profile {
    flex-direction: row;
    gap: 5px;
    flex: none;
    padding-inline: 6px;
}
.rack__weekly--inline .rack__weekly-label {
    white-space: nowrap;
    margin: 0;
}
.usage-dialog {
    max-width: min(410px, 86vw);
    background: #1c232d;
    color: #e2eaf5;
    padding: 18px;
    border: 1px solid #475364;
    border-radius: 10px;
    overflow-wrap: anywhere;
}
.usage-dialog::backdrop {
    background: #06090fbf;
}
.usage-dialog button {
    float: right;
    background: none;
    color: inherit;
    border: 0;
    cursor: pointer;
}
.rack__jump {
    flex: none;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    padding: 5px;
    background: #233f3d;
    color: var(--color-accent-green);
    border: 1px solid #558e80;
    border-radius: 5px;
    cursor: pointer;
}
.rack__create-toggle {
    width: 100%;
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 10px 12px;
    border: 1px solid color-mix(in srgb, var(--rack-muted) 40%, transparent);
    border-radius: 6px;
    background: var(--rack-raised);
    color: var(--rack-text);
    font: inherit;
    cursor: pointer;
}
.rack__launch-options {
    padding: 10px 2px 4px;
}
.rack__profiles {
    padding: 8px;
    background: var(--rack-raised);
    border-radius: 6px;
}
.rack__profiles p {
    font-size: 12px;
    margin: 5px 0 10px;
}
.rack__profile-setting {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
    padding: 6px 0;
}
.rack__profile-setting small {
    margin-left: 6px;
    color: var(--rack-muted);
}
.rack__devices {
    max-height: 35%;
    min-height: 36px;
}
/* A directory heading starts where its rows' marks start and ends where their last column ends,
   a size above the session names it gathers. The toggle's own padding is taken back on both sides. */
.rack .row--directory {
    margin-top: 0;
    padding: 4px 6px;
    border-bottom: 0;
    position: sticky;
    top: 0;
    z-index: 5;
    background: var(--rack-surface);
    color: var(--rack-text);
    font-size: 15px;
    font-weight: 600;
}
.row__directory-toggle {
    display: flex;
    align-items: center;
    gap: 7px;
    flex: 1 1 auto;
    min-width: 0;
    padding: 4px 6px;
    margin: 0 -6px;
    border: 0;
    border-radius: 5px;
    background: none;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
}
.row__directory-toggle:hover:not(:disabled) {
    background: color-mix(in srgb, currentColor 8%, transparent);
    box-shadow: inset 2px 0 currentColor;
}
.row__directory-name {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.row__directory-count {
    margin-left: auto;
    font-size: 12px;
    opacity: 0.75;
}
.row__directory-arrow {
    width: 10px;
    opacity: 0.85;
}
@media (pointer: coarse) {
    .row__directory-toggle {
        min-height: 40px;
    }
}
.row__name {
    font-size: 15px;
    font-weight: 550;
}
.row--focused .row__main .row__name {
    color: var(--selection);
    font-weight: 750;
}
.row--focused .row__name--door:hover:not(:disabled) {
    background: var(--selection);
    color: var(--fui-control-fill);
}
.row__who,
.row__ctx-col {
    font-size: 12px;
}
.row__who {
    color: var(--rack-muted);
}
.rack :is(button, input):focus-visible {
    outline: 2px solid var(--color-accent-green, #93ffd4);
    outline-offset: 2px;
}
@media (pointer: coarse) {
    .rack__create-toggle,
    .rack__profile-setting button {
        min-height: 44px;
    }
}
@media (hover: hover) and (pointer: fine) {
    .rack--dense .row--session {
        min-height: 26px;
        padding-block: 1px;
        row-gap: 2px;
    }
    .rack--dense .row--cohort {
        margin-top: 2px;
        padding-block: 2px;
    }
    .rack--dense .row__directory-toggle {
        padding-block: 1px;
    }
    .rack--dense .row__family-toggle {
        min-height: 24px;
    }
    .rack--dense .row--session:not(.row--service, .row--focused) .row__main > .row__text {
        display: none;
    }
}
</style>

<style scoped>
.row:is(.row--family, .row--child):not(.row--focused) {
    background-image: linear-gradient(color-mix(in srgb, var(--family-color) 7%, transparent) 0 100%);
    border-left-color: color-mix(in srgb, var(--family-color) 56%, transparent);
}
.row--family {
    border-top: 1px solid color-mix(in srgb, var(--family-color) 22%, transparent);
}
.row__family-toggle {
    flex-shrink: 0;
    cursor: pointer;
    min-width: 28px;
    min-height: 28px;
    padding: 0 4px;
    gap: 2px;
}
.row__family-toggle .fui-key {
    margin-left: 0;
}
.row__family-toggle--folded {
    color: var(--color-accent-green, #93ffd4);
}
@media (pointer: coarse) {
    .row__family-toggle {
        min-width: 44px;
        min-height: 44px;
    }
}
.rack__head > [aria-pressed='true'] {
    border-color: var(--color-accent-green, #93ffd4);
}
.rack__icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
}
/* The ⚙'s update dot (`update_note`). Colour is the level, and never the only signal: the button's
   name and the tray's line say it in words. BUSY blinks in two held states, and only while the
   page's motion is on (`.fui-motion-off`: owned by styles/fui-panel.css — see the note there). */
.rack__head > .rack__icon {
    position: relative;
}
.rack__update-dot {
    position: absolute;
    top: -3px;
    right: -3px;
    width: 8px;
    height: 8px;
    border-radius: 50%;
    border: 1px solid var(--rack-surface);
    background: var(--color-accent-green, #93ffd4);
}
.rack__update-dot--held {
    background: var(--fui-warn, #f8c146);
}
html:not(.fui-motion-off) .rack__update-dot--busy {
    animation: rack-update-busy 1.2s steps(2, jump-none) infinite;
}
@keyframes rack-update-busy {
    from {
        opacity: 1;
    }
    to {
        opacity: 0.3;
    }
}
.rack__update {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    min-width: 0;
    padding: 6px 8px;
    border: 1px solid color-mix(in srgb, var(--color-accent-green, #93ffd4) 45%, transparent);
    border-radius: 3px;
    font-size: 12px;
}
.rack__update--held {
    border-color: color-mix(in srgb, var(--fui-warn, #f8c146) 55%, transparent);
}
.rack__update-text {
    min-width: 0;
    overflow-wrap: anywhere;
    letter-spacing: 0.02em;
}
.rack__update .fui-btn {
    flex: 0 0 auto;
}
.rack__icon svg {
    width: 14px;
    height: 14px;
    fill: currentColor;
}
/* LABEL: a glyph sized to sit level with the ✕ text beside it. */
.rack__icon.row__btn--label svg {
    width: 12px;
    height: 12px;
}

.rack .rack__head {
    gap: 6px;
}
.rack .rack__head .rack__icon {
    min-height: 32px;
    min-width: 32px;
    gap: 6px;
    border-radius: 7px;
}
.rack .rack__head .rack__settings-button {
    background: #224538;
    border-color: #558878;
    color: #b2f6df;
    padding-inline: 10px;
    font: 600 14px/1.25 system-ui;
    text-transform: none;
    letter-spacing: normal;
}
.rack .rack__weekly-label,
.rack__tools {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    justify-content: space-between;
}
.rack__tools {
    justify-content: start;
}
.rack__weekly-profile i {
    position: absolute;
    bottom: 0;
    left: 0;
    height: 3px;
    background: #88d9bf;
    border-radius: 4px;
}
.rack .rack__settings {
    background: var(--rack-base);
    border-radius: 10px;
    padding: 14px;
    font-size: 14px;
}
@media (pointer: coarse) {
    .rack .rack__head .rack__icon {
        min-height: 44px;
        min-width: 44px;
    }
}
</style>
