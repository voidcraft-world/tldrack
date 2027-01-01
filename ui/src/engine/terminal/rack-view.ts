import type { Mission } from '@tldrack/schemas/missions.ts';
import type { TaskGroup } from '@tldrack/schemas/task-groups.ts';
import type { ClosedSession, RestorableSession } from '@tldrack/schemas/closed-sessions.ts';
import type { RackSearchHit } from '@tldrack/schemas/agent-history.ts';
import type { NextStepMode } from '@tldrack/schemas/next-step.ts';
import type { LeadState } from '@tldrack/schemas/lead.ts';
/**
 * The ONE place a bridge snapshot becomes something a rack surface can draw.
 *
 * One owner, because every surface that draws the rack (the rack page's transport, a host
 * application's own) would otherwise carry its own copy of the same mapping. A comment asking
 * two functions to stay identical is a duplication with a note attached, and such copies drift
 * (see *Divergences settled* below).
 *
 * Deliberately dependency-free in the same sense as `terminal-status-logic.ts`:
 * sibling imports only, no DOM, and **flags arrive as arguments, not as a
 * module import** (the convention `advance_tracker` and `derive_effective_state`
 * already set). That is what lets this run under `node --test` AND be consumed
 * by `rack-http-transport.ts` and by a host's own payload owner alike.
 *
 * ── Divergences settled ─────────────────────────────────────────────────────
 *
 * What two copies of this mapping disagree on, and what one owner settles:
 *
 * 1. **`state`.** The input is `PortSnapshotRow`, whose `display` is the
 *    tracker's committed verdict, so no caller derives a state of its own.
 *
 * 2. **`summary`.** One header form (`rack_header`), whichever transport a
 *    rack page is on.
 *
 * 3. **Which rows are counted.** `rows` is expected **already dead-filtered by
 *    whoever ingested it**, so the count and the list cannot disagree.
 */

import {
    UNKNOWN_MODEL_LABEL,
    format_model_label,
    parse_profile_id,
    parse_progress,
    parse_row_progress,
    type LaunchPick,
    type PortSnapshot,
    type PortSnapshotRow,
    type ProfileInfo,
    type SessionActivity,
    type WorkTree,
} from './terminal-status-logic.ts';
import type { RackRow, RackSession, SessionIsland } from './multi-terminal-layout.ts';
import { attach_only_arg } from './session-name.ts';
import { longest_containing_root, root_index, same_dir } from './path-containment.ts';
import type { AccessNotice } from './local-network-gate.ts';
import type { RenameFollower } from './rename-tracker.ts';
import {
    exited_readout,
    is_service_row,
    service_for_session,
    service_readout,
    shows_service_mark,
    type DevServiceRow,
} from './service-sessions.ts';
import { island_stage, merge_note, pr_needs_fix, type PrMerge } from './pr-stage.ts';
import { office_resources, type OfficeResources } from './office-resources.ts';
import {
    device_icons,
    device_rows,
    vitals_flag,
    vitals_icons,
    type DeviceFlag,
    type DeviceIcon,
    type DeviceRow,
    type DevicesState,
    type VitalsState,
} from './device-readout.ts';
import type { DevicesHistory } from './device-history.ts';
import type { RepoSlot } from './repo-payload.ts';
import { steady_usage_age } from './usage-age.ts';

/**
 * A managed git worktree, as `GET /plugin/worktree/state` reports it.
 *
 * Declared HERE and not beside the fetch in `agent-rack/worktree-client.ts`
 * for one reason: this module imports nothing but pure siblings (see the
 * header), and `RackPayload` carries these. The client imports
 * the type back out — a type-only import, so nothing crosses at runtime and
 * `node --test`'s strip-only mode erases it entirely.
 */
/** A repository the worktree plugin serves, as `GET /plugin/worktree/repos` lists it (read by
 *  `worktree-client.ts` `fetch_worktree_repos`). `path` is its main checkout, `~`-collapsed. */
export interface WorktreeRepo {
    key: string;
    label: string;
    path: string;
    default: boolean;
}

/** The served repository a launch directory belongs to, or null: its main checkout or anything under it.
 *  Longest path wins, for a repository nested in another. What 🏝 starts a tree in. */
export function repo_for_directory(directory: string, repos: readonly WorktreeRepo[] | undefined): WorktreeRepo | null {
    const root =
        repos && repos.length > 0
            ? longest_containing_root(
                  directory,
                  repos.map((repo) => repo.path)
              )
            : null;
    return root === null ? null : (repos?.find((repo) => repo.path === root) ?? null);
}

export interface WorktreeRow {
    branch: string;
    path: string;
    /** The plugin repository key it belongs to (`/state.repo_key`), stamped by the client so an action on
     *  this row reaches ITS repository (`worktree-client.ts` `repo_base_url`). Absent from an older plugin. */
    repo?: string;
    /** Derived by the plugin from the branch — the join key against a snapshot
     *  row. The plugin deliberately does not ask tmux whether this is live;
     *  every caller already polls the snapshot that knows. */
    session: string;
    /** `null` until the plugin's background dirty sweep reaches this tree —
     *  unknown, never clean (`plugins/worktree/worktree/dirty.py`). */
    dirty: boolean | null;
    ahead: number;
    behind: number;
    /** `opening` while the PR job runs on the bridge; then `open` or `error`. */
    pr_status: 'opening' | 'open' | 'error' | null;
    pr_url: string | null;
    pr_error: string | null;
    /** What the open PR waits for (`pr-stage.ts`). Null or absent: unknown, or an older plugin. */
    pr_merge?: PrMerge | null;
    /**
     * Create-job progress, while `POST /plugin/worktree/create` is still
     * building this branch. `error` is terminal and expires on the bridge.
     *
     * OPTIONAL, and that is load-bearing: a bridge running the older plugin —
     * one that answered `/create` synchronously — sends none of these three,
     * and must keep behaving exactly as it does today rather than rendering a
     * half-drawn row. Absent means "no create here", which is why the plugin
     * writes the fields onto in-flight rows only and never nulls them onto all.
     */
    create_status?: 'creating' | 'error' | null;
    create_step?: CreateStep | null;
    create_error?: string | null;
    /**
     * Is this branch's work in the base? The Branch Harbor's `landed`, from the
     * plugin's ONE landing door (`plugins/worktree/worktree/landing.py`):
     * an ancestor of the base, a merged PR whose head IS this tip, a squash, or
     * every commit. `null` is unknown (no PR index yet, `ahead` unknown).
     *
     * This and the three below are ABSENT unless the plugin declares
     * `capabilities.cleanup` — `worktree-client.ts::fetch_worktree_state` drops
     * them otherwise, so a bridge without `POST /cleanup` keeps the PR button.
     */
    landed?: boolean | null;
    /** How `landed` was proven — `/branches`' own shape; set on a landed row only. */
    landing?: BranchLanding | null;
    /** `POST /cleanup`'s job: `running` while its worker runs; then the row is
     *  gone, or `error` (which expires on the bridge, like a create's). */
    cleanup_status?: 'running' | 'error' | null;
    cleanup_error?: string | null;
}

/** Which proof put the work on the base — `plugins/worktree/worktree/landing.py` owns the order. */
export type BranchLandingHow = 'ancestor' | 'pr' | 'squash' | 'commits';

/** Declared here, not in `worktree-client.ts`, for `WorktreeRow`'s reason above; the client re-exports it. */
export interface BranchLanding {
    how: BranchLandingHow;
    /** The PR that proves it (`pr`), else the PR the patch matched; on an
     *  `ancestor`, the merged PR that shipped this very tip or whose merge carried it in (`work_landed`); else null. */
    pr: number | null;
}

/**
 * A NON-main git worktree, as `/state.worktree_trees` lists it — every one on
 * the machine, unfiltered, unlike the managed `WorktreeRow`s.
 *
 * `branch` is three-valued: a name, `null` for a detached HEAD, and ABSENT when
 * the plugin predates `worktree_trees` and only `worktree_paths` arrived
 * (`worktree-client.ts::fetch_worktree_state` builds those). Absent is "not
 * told", never "detached", so the island's title cannot claim one.
 */
export interface WorktreeIsland {
    /** `~`-collapsed, as every plugin GET path is (`path-containment.ts`). */
    path: string;
    branch?: string | null;
    /** The plugin repository key that listed it, as on `WorktreeRow.repo`. */
    repo?: string;
    /**
     * The branch's pull request, from the plugin's PR index and the PR button (`/state.worktree_trees[].pr`):
     * `none` when the index knows of none. ABSENT is unknown (an older plugin, or an index never fetched),
     * never "no PR". `merge` is what an open one waits for (`pr-stage.ts`), left out while unknown.
     */
    pr?: {
        readonly state: 'open' | 'merged' | 'closed' | 'none';
        readonly number: number | null;
        readonly url: string | null;
        readonly merge?: PrMerge;
    };
    /**
     * The branch's landing (`/state.worktree_trees[].landing`, the harbor's verdict): how its work reached the
     * base, and through which PR. Null or absent: not landed, or not told.
     */
    landing?: BranchLanding | null;
    /**
     * Does the tree hold anything a PR could carry: commits of its own, or uncommitted changes
     * (`/state.worktree_trees[].has_work`)? Null or absent: not known yet, or an older plugin.
     */
    has_work?: boolean | null;
    /** Its uncommitted half alone (`/state.worktree_trees[].dirty`), under the same rule. */
    dirty?: boolean | null;
    /**
     * Built from the session's own `work_tree` because the plugin lists no tree holding it (`island_for_session`):
     * a repository the plugin does not serve. Its title says there is no PR or CLEAN for it here.
     */
    unlisted?: true;
}

/** The linked checkout recorded by the bridge, or the current directory. */
export function work_location(session: { cwd?: string | null; work_tree?: WorkTree | null }): string | null {
    return session.work_tree?.path ?? session.cwd ?? null;
}

/**
 * What a row's island says of the PR, as its colour (`IslandMark.vue`): `needed` (work with no PR, or a closed one:
 * the reminder), `handled` (open or merged, or the branch's own work landed: a lane merged inside another
 * branch's PR needs no PR of its own), or `unknown` (nothing known, or nothing to PR yet: the plain chrome mint). Two hues, never a
 * third: they are the operator's call (`CLAUDE.md` of this directory, the PR row).
 */
export type IslandPr = 'needed' | 'handled' | 'unknown';

/** No PR open and nothing to make one from: a tree cut a moment ago, or one an agent only reads in. A reminder
 *  there would nag about a PR nobody can make. Only a KNOWN empty tree counts. */
export function island_idle(island: Pick<WorktreeIsland, 'pr' | 'landing' | 'has_work'>): boolean {
    const state = island.pr?.state;
    return island.has_work === false && (state === 'none' || state === 'closed') && !work_landed(island.landing);
}

/** `island.pr` as the mark reads it (the type's note). Landed wins, whatever the branch's own PR says. */
export function island_pr(island: Pick<WorktreeIsland, 'pr' | 'landing' | 'has_work'>): IslandPr {
    if (work_landed(island.landing)) return 'handled';
    const state = island.pr?.state;
    if (state === undefined || island_idle(island)) return 'unknown';
    return state === 'open' || state === 'merged' ? 'handled' : 'needed';
}

/** The island title's words for a landed branch: the PR that carried it, else that it is on the base. */
function landed_words(landing: BranchLanding): string {
    return landing.pr === null ? 'landed: on main' : `landed in #${landing.pr}`;
}

/**
 * The four steps `POST /create` walks, in order.
 *
 * Re-declared from the plugin's `store.py::CREATE_STEPS` rather than derived —
 * they are two languages either side of an HTTP boundary, so a shared owner is
 * not available. The python side is the original and its test pins the tuple;
 * `create_step_view` below is pinned against this copy.
 */
export const CREATE_STEPS = ['worktree', 'bootstrap', 'session', 'prompt'] as const;

export type CreateStep = (typeof CREATE_STEPS)[number];

/** What the rack draws for a row that is still being created. */
export interface CreateStepView {
    /** Uppercase mono: a label is a head, not prose. */
    label: string;
    /** 1-based, so the meter is never empty on the step that is running. */
    step_index: number;
    step_total: number;
}

/**
 * A creating row's readout, or null when this row is not being created.
 *
 * Null for an absent `create_status` is what makes an older bridge a no-op
 * rather than a broken row. An unrecognised step is treated as step 1 rather
 * than dropped: a future plugin that inserts a step must degrade to "creating,
 * position unknown", never to "not creating".
 */
export function create_step_view(row: WorktreeRow): CreateStepView | null {
    if (row.create_status !== 'creating') return null;
    const found = CREATE_STEPS.indexOf(row.create_step as CreateStep);
    return {
        label: (row.create_step ?? 'creating').toUpperCase(),
        step_index: found >= 0 ? found + 1 : 1,
        step_total: CREATE_STEPS.length,
    };
}

/** What a worktree row's button does — named for the transport action it sends. */
export type WorktreeButtonKind = 'pr' | 'cleanup';

/** What the worktree button reads off a row, and so all a second surface has to carry to
 *  draw the same button in the same words (the office's menu: `agent-office-link.ts`). */
export type WorktreeButtonRow = Pick<
    WorktreeRow,
    | 'branch'
    | 'dirty'
    | 'ahead'
    | 'pr_status'
    | 'pr_url'
    | 'pr_error'
    | 'pr_merge'
    | 'landed'
    | 'landing'
    | 'cleanup_status'
    | 'cleanup_error'
>;

/**
 * Did work of the branch's OWN land? The twin of the plugin's
 * `plugins/worktree/worktree/landing.py::work_landed`, which owns why — a
 * branch cut from main and never committed to is an ancestor of it, so `landed`
 * alone would offer CLEAN on every fresh worktree session.
 */
export function work_landed(landing: BranchLanding | null | undefined): boolean {
    if (!landing) return false;
    return landing.how !== 'ancestor' || landing.pr !== null;
}

/**
 * PR or CLEAN?
 *
 * CLEAN once the branch's own work has LANDED and its tree holds nothing new.
 * The rule since 2026-10-31: the PR got merged one way or another, so the
 * button that made it becomes the one that clears up after it. A ✕ would leave
 * the worktree and the branch behind for a later clean-up.
 *
 * `landed` + `dirty` stays PR: that is NEW work after the merge, and it wants a
 * new PR. `dirty: null` (not swept yet) reads CLEAN — the worker re-checks dirt
 * fresh and refuses, never forces. A RUNNING clean-up keeps the button its own,
 * so the readout never flips under it, and so does a PR job in flight. A FAILED
 * one stays CLEAN only while the row would still be CLEAN: its usual refusals
 * (uncommitted work, a tip moved past the merge) are new work, and that wants PR
 * — the error then rides PR's title (`worktree_button_view`) instead of holding
 * a button that can only fail again until the error expires.
 */
export function worktree_button_kind(row: WorktreeButtonRow): WorktreeButtonKind {
    if (row.cleanup_status === 'running') return 'cleanup';
    if (row.pr_status === 'opening') return 'pr';
    return row.landed === true && row.dirty !== true && work_landed(row.landing) ? 'cleanup' : 'pr';
}

/** The worktree button as a rack row draws it. */
export interface WorktreeButtonView {
    kind: WorktreeButtonKind;
    /** One glyph-width vocabulary per kind, so the column does not reflow as a
     *  job moves through it: `PR` `PR?` `PR…` `PR !`, an open one's `PR ↗` (`PR ✓`
     *  ready to merge, `PR ✗` it cannot), `CLEAN` `CLEAN?` `CLEAN…` `CLEAN !`. */
    label: string;
    title: string;
    /** What a press does: `arm` (the second press sends `kind`), `open` the PR on
     *  GitHub (one press, no arm — it writes nothing), or `none` while a job runs. */
    press: 'arm' | 'open' | 'none';
    /** `open` only. */
    url: string | null;
    tone: 'open' | 'error' | null;
}

const CLEANUP_DOES = 'remove this worktree, its branch and this session';

/** Why the work counts as in main, in the words the CLEAN title leads with. An
 *  `ancestor` reaches CLEAN only with its PR (`work_landed`), so it names it too. */
function landing_words(landing: BranchLanding | null | undefined): string {
    const how = landing?.how ?? null;
    const pr = landing?.pr ?? null;
    if (how === 'commits') return 'every commit is in main';
    if (pr !== null) return `PR #${pr} merged`;
    if (how === 'pr') return 'PR merged';
    if (how === 'squash') return 'squash-merged into main';
    return 'in main';
}

/**
 * The worktree button's label, title and press, for `armed` — the kind whose arm
 * is live on this row, or null. An arm is keyed by KIND as well as by row, so a
 * button that changes kind under an arm never inherits it: a `PR?` that became
 * CLEAN must not clean on the next click.
 */
export function worktree_button_view(row: WorktreeButtonRow, armed: WorktreeButtonKind | null): WorktreeButtonView {
    const kind = worktree_button_kind(row);
    const view = (
        label: string,
        title: string,
        press: WorktreeButtonView['press'] = 'arm',
        tone: WorktreeButtonView['tone'] = null,
        url: string | null = null
    ): WorktreeButtonView => ({ kind, label, title, press, url, tone });
    if (kind === 'cleanup') {
        if (row.cleanup_status === 'running') return view('CLEAN…', `Cleaning up — ${CLEANUP_DOES}…`, 'none');
        if (armed === kind) return view('CLEAN?', `Click again to ${CLEANUP_DOES}`);
        if (row.cleanup_status === 'error') {
            return view('CLEAN !', `Clean-up failed: ${row.cleanup_error ?? 'unknown error'}`, 'arm', 'error');
        }
        return view('CLEAN', `${row.branch}: ${landing_words(row.landing)} — ${CLEANUP_DOES}`);
    }
    // A clean-up refused because the row stopped being cleanable (`worktree_button_kind`).
    const refused = row.cleanup_status === 'error' ? ` · clean-up refused: ${row.cleanup_error ?? 'unknown error'}` : '';
    // A PR that exists outranks the arm: `PR?` offers to make one, and it may have been found between two presses.
    if (row.pr_status === 'opening') return view('PR…', 'Pushing and opening the pull request…', 'none');
    if (row.pr_status === 'open') {
        const behind = row.dirty ? ' · uncommitted changes are not in it yet' : '';
        const stuck = pr_needs_fix(row.pr_merge);
        const label = stuck ? 'PR ✗' : row.pr_merge === 'ready' ? 'PR ✓' : 'PR ↗';
        const title = `Open on GitHub: ${row.pr_url ?? ''}${merge_note(row.pr_merge)}${behind}${refused}`;
        return view(label, title, 'open', stuck ? 'error' : 'open', row.pr_url);
    }
    if (armed === kind) return view('PR?', 'Click again to commit, push and open the PR');
    if (row.pr_status === 'error') return view('PR !', `PR failed: ${row.pr_error ?? 'unknown error'}${refused}`, 'arm', 'error');
    const state = row.dirty ? 'uncommitted changes' : `${row.ahead} commit(s)`;
    return view('PR', `Commit, push and open a PR for ${row.branch} (${state})${refused}`);
}

/**
 * What one rack surface renders — the payload every transport carries.
 *
 * Lives here rather than in `agent-rack/rack-transport.ts` for the same reason
 * `RackSession` lives in `multi-terminal-layout.ts`: rack *data* types belong
 * beside the pure code that builds them, and the transport seam stays a seam.
 * `rack-transport.ts` re-exports it, so no importer moved.
 */
export interface RackPayload {
    sessions: RackSession[];
    focused: string | null;
    max_sessions: number;
    summary: string;
    reachable: boolean;
    /** ttyd's port, carried in the payload. A satellite window needs it to build its frame's
     *  address, and only the payload owner knows which bridge it polls. */
    ttyd_port?: number;
    /**
     * False when nothing is registered to service actions, which freezes a
     * satellite window's buttons. Absent (undefined) for a framed rack, whose
     * host is always there to service it.
     *
     * It means only "somebody can service a click". Whether a host has a
     * surface of its own open is the narrower fact `in_world` carries.
     */
    attached?: boolean;
    /**
     * Does the host have its own rack surface open right now? The key is the
     * wire's name for it.
     *
     * Gates what only that surface can serve (a host's coordinator panel).
     * Absent means "not applicable": a framed rack is that surface.
     */
    in_world?: boolean;
    /**
     * Managed git worktrees, as `GET /plugin/worktree/state` reports them.
     *
     * Absent means the bridge has no `worktree` plugin registered — which is the
     * common case on any other machine, and must grow no worktree UI at all.
     * That is structural gating, not a feature flag.
     */
    worktrees?: WorktreeRow[];
    task_groups?: TaskGroup[];
    /** The repositories the worktree plugin serves (`GET /plugin/worktree/repos`): where 🏝 may start a tree.
     *  Absent where no plugin answered, or one predating the route (🏝 then keeps to the bridge's repository). */
    worktree_repos?: WorktreeRepo[];
    /** Open missions (`GET /missions`). Absent on a bridge that predates them: no section. */
    missions?: Mission[];
    /**
     * Sessions whose cwd sits inside a NON-main git worktree — every one of
     * them, not only the plugin-managed rows above. Absent when no plugin
     * listed `worktree_paths`, and then the pane behaves exactly as before the
     * key existed. Why it rides the payload: `pane_arg`, below.
     */
    attach_only?: string[];
    /**
     * Why the GATE — never the bridge — is the reason there are no rows.
     *
     * Absent means "the gate is not in the way", so `reachable: false` keeps its
     * original meaning and its original copy. Present, it OUTRANKS `reachable`
     * on screen: a locked gate rejects before any network I/O, so the bridge was
     * never asked and "bridge not running" would be a claim about a machine
     * nothing has spoken to.
     *
     * It rides the payload and is not read in the rack document because the
     * opt-in is MODULE STATE PER DOCUMENT (`local-network-gate.ts` registers
     * no `storage` listener), so a framed rack and a satellite window cannot
     * see, or change, the main window's gate. One owner, pushed.
     */
    access?: AccessNotice;
    /**
     * The bridge's launch profiles — the LAUNCH chips, the row chips' labels,
     * and the capability signal for `+ NEW`'s `POST /spawn`.
     *
     * Absent means the bridge predates `/spawn`: no chips, and `+ NEW` keeps
     * the legacy attach-or-create path. Structural gating again, exactly like
     * `worktrees`; never default it to `[]`, which would read as "a bridge that
     * can spawn, with nothing to spawn".
     */
    /** This payload owner understands a `new` argument containing {profile, cwd}. */
    launch_cwd?: true;
    profile_availability?: import('../../agent-rack/profile-availability-client.ts').ProfileAvailabilityView;
    launch_directories?: import('../../agent-rack/launch-directories-client.ts').LaunchDirectoriesView;
    profiles?: ProfileInfo[];
    /**
     * Where AUTO would launch right now — the AUTO chip's target and title.
     * Absent on a bridge that cannot resolve `profile: "auto"`: no AUTO chip.
     * Display only; the bridge re-picks when `+ NEW` lands.
     */
    launch_pick?: LaunchPick;
    /**
     * The bridge's suggester is on (`shadow` or `live`): the rack REPORTS each control press so the
     * log can score what it would have suggested. Absent on a bridge without one, or with it off —
     * then nothing is reported. Owner: `bridge/tldrack/next_step.py`.
     */
    next_step_mode?: NextStepMode;
    /**
     * One line about a launch that did not go as asked — `/spawn` refused, the
     * CLI is missing, or a worktree's first task was not typed (non-Claude
     * profiles). Expires on its owner's timer; absent when there is nothing to
     * say. A notice, not an error state: the rack keeps working around it.
     */
    launch_notice?: string;
    /**
     * The name a `POST /spawn` is still building. Its row exists only
     * optimistically — tmux has no such session yet, so a rename would 410 —
     * and the rack locks its name box until the pane is up. Absent when no
     * launch is in flight. Set by the HOST, which owns the spawn.
     */
    spawning?: string;
    /**
     * The session the live pane is still loading. NEVER set by a host: only the
     * pane OWNER sees its iframe navigate and `load`, so it overlays this onto
     * the payload it relays (`agent-rack/pane-settle.ts` owns why the rack
     * locks that row's name box meanwhile — see the note there).
     */
    pane_loading?: string;
    /**
     * The DEVICES section: CPU and memory per machine, built by `device-readout.ts::device_rows`.
     * Absent means this bridge has no `devices` plugin, and absent grows no section — the same
     * structural gating as `worktrees`. Present but stale while closed: the poller stops, so
     * the last rows stay for the head's count.
     *
     * EMPTY means the plugin is there and has not been read: the section draws its head alone.
     * The rows come from a poll that runs only while the section is open and on screen
     * (`agent-rack/devices-client.ts`), so a section that waited for an answer before it drew
     * could never be opened again once a page loaded with it closed. Whether the plugin is
     * there is therefore `RackPayloadInput.devices_mounted`, never the poll.
     */
    devices?: DeviceRow[];
    office_resources?: OfficeResources;
    /** Is the DEVICES section open? Sent with `devices`; the host owns it (`'devices'` action). */
    devices_open?: boolean;
    /**
     * A CLOSED section's alarm: a disk is low, a battery low or draining, a CPU hot (`device-readout.ts`
     * `vitals_flag`). Never set while the section is open, where the device's own row says it, and absent
     * while every device is fine.
     */
    devices_flag?: DeviceFlag;
    /**
     * One icon per device for the section's head, set with `devices`. Closed, from the slow check, else from the
     * last rows. Empty until either was read. Which, and why: `device-readout.ts` § ONE ICON PER DEVICE.
     */
    device_icons?: DeviceIcon[];
    /**
     * The day of each device's vitals, for the office's graphs (`device-history.ts`). Set with `devices`
     * only, so a bridge without the plugin carries none; absent until the first read.
     */
    devices_history?: DevicesHistory;
    /**
     * The ↺ list — recent closes, one press to reopen, and the sessions a reboot took down,
     * one press (or RESTORE ALL) to restore. Absent while the bridge offers neither, and absent
     * grows no button. The host owns it (`agent-rack/closed-client.ts`; the `'closed'`,
     * `'reopen'`, `'restore'` and `'restore_forget'` actions).
     */
    closed?: ClosedView;
    /**
     * The search box's CHAT half: which live sessions said every term, past what their titles say.
     * Absent while the box is empty. The host owns the ask (`agent-rack/chat-search.ts`; the
     * `'search'` action carries the box's text), and the page shows it only while its box still
     * says `query`.
     */
    chat_search?: ChatSearchView;
    /**
     * Every LEAD run the bridge holds (`GET /lead/state`): the fork's LEAD and the opened lead row's
     * DECISIONS card. Absent on a bridge that predates it, and absent grows neither — the same
     * structural gating as `missions`. Polled by `agent-rack/lead-client.ts::create_lead_poller`.
     */
    lead?: LeadState;
    /**
     * The plans the bridge mirrors (`GET /plans`): the opened row's PLAN card. Absent on a bridge that
     * predates it, and absent grows no card. A light row for each and the opened one whole, or every plan
     * whole, which a host may send: owned by `agent-rack/plan-poller.ts` — see the note there.
     */
    plans?: import('../../agent-rack/plan-poller.ts').RackPlans;
    /**
     * The REPO view's slot. Absent means this host cannot do it, and absent grows no REPO button;
     * `open: false` means it can and the view is shut. The host owns it
     * (`agent-rack/repo-owner.ts`; the `'repo'` action), and `repo-payload.ts` owns its shape.
     */
    repo?: RepoSlot;
    /**
     * How much waits for the operator on the findings page. Present while any switch of that page is on; absent grows no
     * panel. The host owns it (`agent-rack/review-counts.ts`), and it holds numbers and never a text.
     */
    review_counts?: import('../../agent-rack/review-counts.ts').ReviewCountsView;
    /**
     * REVIEWS: sessions' branches and finished turns, challenged by a reviewer. Present once the bridge has the routes and the
     * operator has reviews on; absent grows no REVIEW control. The rack holds statuses and no report: `panel` is null here.
     * The host owns it (`agent-rack/review-client.ts`; the `'reviews'` action).
     */
    reviews?: import('../../agent-rack/review-client.ts').ReviewsView;
    /**
     * The votes beside Laya, Kev's and Opus's: what their switches draw in the header. Present only where one of them can run;
     * absent grows no button. The host owns it (`agent-rack/votes-client.ts`; the `'votes'` action). It holds states and
     * counts, and no vote of any row.
     */
    votes?: import('../../agent-rack/votes-client.ts').VotesView;
    /**
     * Agents' requests to change settings, and what became of the ones decided on this page: the card. Absent while there is
     * none. The host owns it (`agent-rack/settings-requests-client.ts`; the `'settings_request'` action).
     */
    settings_requests?: import('../../agent-rack/settings-requests-client.ts').SettingsRequestsView;
    /**
     * `true` while the operator has the script runner on for this rack (the bridge's `script_runner` switch): the
     * LAUNCH fork then offers RUNNER on a Claude or Codex chip. Absent while off, or on a bridge that does not know it.
     * The host owns it (`agent-rack/review-counts.ts`, its `runner_on()`).
     */
    script_runner?: true;
    for_you_rev?: string;
    /** How often this page heard that `GET /playbooks` answers something else, for the board on it (`playbooks/PlaybookBoard.vue`).
     *  Absent before the first. */
    playbooks_heard?: number;
    diagnostics?: PortSnapshot['diagnostics'];
}

/** The payload's `chat_search` key. Built by `agent-rack/chat-search.ts::create_chat_search`. */
export interface ChatSearchView {
    /** The query being asked, normalized (`rack-search.ts::chat_query`). */
    query: string;
    /** A newer question is out; `matches` still answers the last one. */
    pending: boolean;
    /** session → the newest message that matched a term its title did not. */
    matches: Readonly<Record<string, RackSearchHit>>;
    /** Only each live transcript's recent window was read: the session ledger is off or empty. */
    recent_only?: boolean;
    /** Why the chat could not be searched; one line for the readout's tooltip. */
    error?: string;
}

/** The payload's `closed` key. Built by `agent-rack/closed-client.ts::create_closed_list`. */
export interface ClosedView {
    /** How many closes the bridge can offer — the button's number. */
    count: number;
    open: boolean;
    /** The rows, newest first; null until the first read answers. */
    rows: ClosedSession[] | null;
    /** The close a `POST /reopen` is still bringing back. */
    reopening?: string;
    /** Sessions that were running when the machine went down (`GET /restorable`); absent at 0. */
    restorable?: RestorableView;
}

/** `ClosedView.restorable`. A reboot is never a close, so these are their own band. */
export interface RestorableView {
    /** What the bridge can offer — the button's number while it is not 0. */
    count: number;
    /** The rows, longest-running first as the bridge lists them; null until the first read answers. */
    rows: RestorableSession[] | null;
    /** The session a `POST /restore` is bringing back, or `'*'` for RESTORE ALL. */
    restoring?: string;
}

/** A shell can run any command. Without a launch profile, look for an agent state or a known model. */
export function can_label(row: RackRow, profiles: readonly Pick<ProfileInfo, 'id' | 'kind'>[]): boolean {
    if (row.kind !== 'session' || !row.session || row.dim || row.exited || is_service_row(row)) return false;
    const profile = profiles.find((p) => p.id === row.profile);
    if (profile) return profile.kind !== 'shell';
    return row.profile !== 'shell' && ((row.state ?? 'unknown') !== 'unknown' || (!!row.model && row.model !== UNKNOWN_MODEL_LABEL));
}

/**
 * The lineage a review of `session` is asked for by, or null where none can be: reviews off, an older bridge, a shell, a
 * service, an ended pane, or a session the bridge gave no lineage. Whether its turn is over is the bridge's to say
 * (`GET /reviews/offer`).
 */
export function reviewable_lineage(
    payload: Pick<RackPayload, 'sessions' | 'profiles' | 'reviews'> | null,
    session: string | null | undefined
): string | null {
    const row = payload?.reviews && session ? payload.sessions.find((entry) => entry.session === session) : undefined;
    if (!row?.live || row.exited || is_service_row(row)) return null;
    if (payload?.profiles?.find((profile) => profile.id === row.profile)?.kind === 'shell') return null;
    return row.lineage?.id ?? null;
}

/** Empty rack → the bare noun, so the header never reads as missing data. */
const SUMMARY_PREFIX = 'agents';

/**
 * The rack header: the noun and a COUNT, never a state rollup.
 *
 * A rollup (`1 busy · 1 done · 1 free`) is wrong twice over:
 *
 *  1. **It duplicates the marks.** Every session row already carries its state
 *     mark, so the header would re-encode in words what the column beside it
 *     says.
 *  2. **It is the twitchiest string on the page.** Every state a session passes
 *     through rewrites it, and because the segments are counts, a single agent
 *     flipping between `done` and `free` reflows the WHOLE line several times a
 *     minute. `done` in particular is a transient the operator is meant to
 *     notice on the row, not read as a tally.
 *
 * A count changes only when a session actually appears or disappears, which is
 * real news. It also covers what dots cannot: sessions hidden behind the
 * `+N MORE` overflow row still count here, so the header never under-reports the
 * rack.
 */
export function rack_header(session_count: number): string {
    return session_count > 0 ? `${SUMMARY_PREFIX} · ${session_count}` : SUMMARY_PREFIX;
}

/** A bridge `context_left` → an integer 0–100, or null. The bridge already
 *  validates, but this row crossed a process boundary, so it is checked again. */
export function parse_context_left(raw: unknown): number | null {
    if (typeof raw !== 'number' || !Number.isFinite(raw)) return null;
    return Math.max(0, Math.min(100, Math.round(raw)));
}

/** One snapshot row → one rack row. */
export function to_rack_session(row: PortSnapshotRow, profiles?: readonly ProfileInfo[], services?: readonly DevServiceRow[]): RackSession {
    const profile = parse_profile_id(row.profile);
    const model_label = format_model_label(row.model, row.usage, { show_cost: false, show_tokens: false });
    const service = service_for_session(row.session, services);
    // A service pane is a plain shell, so "model unknown" there carries zero
    // bits on every row of the band. An agent that runs under a service name
    // keeps the model the bridge read for it.
    const inferred_job =
        row.inferred_job === true &&
        row.live === true &&
        row.display === 'unknown' &&
        !row.model &&
        !profile &&
        !row.lineage &&
        !row.lead &&
        !row.worker;
    const unknown_service = is_service_row({ session: row.session, inferred_job }) && model_label === UNKNOWN_MODEL_LABEL;
    const profile_model = profiles?.find((p) => p.id === profile)?.model_label ?? null;
    const progress = parse_row_progress(row);
    const plan_run = parse_progress(row.plan_run, 'plan');
    return {
        session: row.session,
        ...(inferred_job ? { inferred_job: true as const } : {}),
        // A playbook step's session is named by the step, in the operator's own words, until somebody renames it: that takes
        // the generated name's label away (`bridge/tldrack/session_names.py`).
        ...(row.auto_name ? { auto_name: row.playbook?.step_title ?? row.auto_name } : {}),
        ...(row.created_at ? { created_at: row.created_at } : {}),
        ...(row.lineage ? { lineage: row.lineage } : {}),
        // The committed post-debounce state (it also carries 'done'), i.e. the
        // same value every other surface here dots.
        state: row.display,
        live: row.live !== false,
        // Cost off: spend has its own readout, and a row has to stay
        // scannable, doubly so on a phone.
        //
        // A profile that names its own model (Codex: the bridge cannot read one
        // off a Claude transcript) fills the gap rather than "model unknown" —
        // only the gap, so a model the bridge DID read always wins.
        model_label: unknown_service ? null : model_label === UNKNOWN_MODEL_LABEL ? (profile_model ?? model_label) : model_label,
        ...(profile_model ? { profile_model } : {}),
        context_left: parse_context_left(row.context_left),
        message: row.message,
        // Drives cohort grouping — which agents share a project. `repo` is
        // authoritative (bridge-resolved via git); cwd is the fallback.
        cwd: row.cwd,
        repo: row.repo,
        // Where it works when that is not where it stands: its island's join (`island_for_session`).
        ...(row.work_tree ? { work_tree: row.work_tree } : {}),
        ...(profile ? { profile } : {}),
        // Background rows only; validated at ingest (`parse_session_row`).
        ...(row.display === 'background' ? { background_jobs: row.background_jobs ?? null } : {}),
        // dev-services knows more about its own pane (`✗ VITE EXIT 1`, the log
        // tail), so its readout wins; any other ended pane reads ✓ DONE / ✗ EXIT n.
        ...(service
            ? { service: service_readout(service) }
            : row.exited
              ? { service: exited_readout(row.session, row.exit_code ?? null) }
              : {}),
        ...(row.exited ? { exited: { code: row.exit_code ?? null } } : {}),
        ...(row.open_work === true
            ? {
                  open_work: {
                      p: row.open_work_p ?? null,
                      ...(row.open_work_seen === true ? { seen: true as const } : {}),
                      ...(row.children_running ? { children: row.children_running } : {}),
                      ...(row.open_work_graded === true ? { graded: true as const } : {}),
                      ...(row.open_work_held === true ? { held: true as const } : {}),
                      ...(row.open_work_labelled === true ? { labelled: true as const } : {}),
                  },
              }
            : {}),
        ...(row.stuck ? { stuck: row.stuck } : {}),
        // A valid plan, else valid tasks: owned by `parse_row_progress`. None → no chip.
        ...(progress ? { progress } : {}),
        ...(plan_run ? { plan_run } : {}),
        ...(row.work_done === true && row.open_work !== true
            ? {
                  work_done: {
                      p: row.open_work_p ?? null,
                      ...(row.answer_to_read === true ? { answer: true as const } : {}),
                      ...(row.answer_read === true ? { read: true as const } : {}),
                      ...(row.open_work_labelled === true ? { labelled: true as const } : {}),
                  },
              }
            : {}),
        ...(row.next_step ? { next_step: row.next_step } : {}),
        ...(row.lead ? { lead: row.lead } : {}),
        ...(row.worker ? { worker: row.worker } : {}),
        ...(row.playbook ? { playbook: row.playbook } : {}),
        ...(row.playbook_group ? { playbook_group: row.playbook_group } : {}),
        ...(row.step_open === true ? { step_open: true as const } : {}),
        ...(row.step_done === true ? { step_done: true as const } : {}),
        ...(row.stop_failure ? { stop_failure: row.stop_failure } : {}),
        ...(row.fresh === true ? { fresh: true as const } : {}),
        ...(row.pr_links ? { pr_links: row.pr_links } : {}),
        ...(row.starred !== undefined ? { starred: row.starred } : {}),
        ...(row.paused !== undefined ? { paused: row.paused } : {}),
        ...(row.paused === true && row.paused_until !== undefined ? { paused_until: row.paused_until } : {}),
        ...(row.pause_seen === true ? { pause_seen: true as const } : {}),
        ...(row.activity ? { activity: rack_activity(row.activity) } : {}),
    };
}

/** The longest activity detail a rack row carries — a tooltip line, never a whole command. */
export const RACK_ACTIVITY_DETAIL_MAX = 80;

/** A snapshot row's activity, re-validated (it crossed a process boundary) and its detail clipped. */
function rack_activity(raw: SessionActivity): SessionActivity {
    const detail = typeof raw.detail === 'string' && raw.detail ? raw.detail : null;
    return {
        zone: String(raw.zone),
        tool: typeof raw.tool === 'string' && raw.tool ? raw.tool : null,
        detail: detail && detail.length > RACK_ACTIVITY_DETAIL_MAX ? `${detail.slice(0, RACK_ACTIVITY_DETAIL_MAX - 1)}…` : detail,
    };
}

/**
 * Which session the live pane should show after a rack update.
 *
 * One owner, because a copy per surface that owns a pane is exactly the shape that drifts.
 *
 * Two rules, both load-bearing:
 *
 * 1. **Adopt against the LIVE set only.** Focusing a dead name points ttyd at
 *    `?arg=<name>`, and under `-a` that is `tmux new -A -s <name>` — it would
 *    silently RESURRECT the session the operator just killed.
 * 2. **`pending_new` is the deliberate exception.** A `+ NEW` session does not
 *    exist in the snapshot until its iframe has loaded and its socket has
 *    connected. Without this clause the re-adopt yanks focus to some other
 *    session on the very next poll and the new one is never created at all.
 * 3. **A rename in flight is not a death.** Owned by `rename-tracker.ts` — see
 *    the note there.
 */
export function adopt_focus(
    current: string | null,
    live: readonly string[],
    pending_new?: string | null,
    renames?: RenameFollower
): string | null {
    if (current && (live.includes(current) || current === pending_new)) return current;
    const renamed = current ? renames?.follow(current, live) : null;
    return renamed ?? live[0] ?? null;
}

/** The live subset of a snapshot, by name. Absent `live` counts as alive — never
 *  drop a session on missing data from an older bridge. */
export function live_sessions(rows: readonly PortSnapshotRow[]): string[] {
    return rows.filter((row) => row.live !== false).map((row) => row.session);
}

/** Pass-through fields share their types and absence rules with RackPayload. */
export interface RackViewInput extends Pick<
    RackPayload,
    | 'focused'
    | 'reachable'
    | 'max_sessions'
    | 'ttyd_port'
    | 'attached'
    | 'in_world'
    | 'worktrees'
    | 'task_groups'
    | 'worktree_repos'
    | 'missions'
    | 'attach_only'
    | 'access'
    | 'profiles'
    | 'launch_pick'
    | 'next_step_mode'
    | 'launch_notice'
    | 'devices_open'
    | 'devices_history'
    | 'closed'
    | 'chat_search'
    | 'lead'
    | 'plans'
    | 'repo'
    | 'review_counts'
    | 'reviews'
    | 'votes'
    | 'settings_requests'
    | 'for_you_rev'
    | 'playbooks_heard'
    | 'diagnostics'
> {
    /** Already dead-filtered by the ingestor — see divergence 4. */
    rows: PortSnapshotRow[];
    /** The open requests to change settings (`PortSnapshot.settings_requests`): lineage of the asker → id. By lineage, as a name
     *  can change and go to another session. */
    settings_asking?: Readonly<Record<string, string>>;
    /** Every non-main worktree (`WorktreeState.worktree_trees`); omit where no
     *  plugin listed them. Joined onto each session as its island here. */
    islands?: readonly WorktreeIsland[];
    /** `GET /plugin/dev-services/state`'s rows; omit where it did not answer.
     *  Joined onto `svc-*` rows here, so no payload key carries them. */
    services?: readonly DevServiceRow[];
    /** A `/spawn` launch the snapshot may not list yet (the owner's pending
     *  name, set only while it carries a profile). Joins `attach_only` at once,
     *  so the pane's FIRST navigation to it is already `attach:` — waiting for
     *  the row would change the URL a poll later and reload the pane. */
    pending_profiled?: string | null;
    /** The owner's in-flight `/spawn` name, or null — see `RackPayload.spawning`. */
    spawning?: string | null;
    /** `GET /plugin/devices/state`; omit where it did not answer — see `RackPayload.devices`. */
    devices?: DevicesState;
    /**
     * Does the bridge mount the `devices` plugin (`PortSnapshot.plugins`)? Omit where the owner
     * cannot say. Then a section this device CLOSED keeps its head: the stored flag is proof the
     * section was once on this page, and opening it asks. See `RackPayload.devices`.
     */
    devices_mounted?: boolean;
    /** `GET /plugin/devices/vitals`, read while the section is closed; omit where it did not answer — see `RackPayload.devices_flag`. */
    devices_vitals?: VitalsState;
    script_runner?: boolean;
}

/**
 * Sessions that must be addressed `attach:` because they work in a
 * non-main worktree — the `attach_only` half of the payload.
 *
 * `pane_arg` already protects the plugin-MANAGED rows by session name. That
 * leaves every other tree on the machine (a checkout an agent CLI made for
 * itself) exposed to the same bug: kill the agent working there, click its row,
 * and ttyd's attach-or-create quietly rebuilds the session in the main
 * checkout. The plugin lists every non-main worktree path on `/state`, and
 * this joins them to the snapshot by work location.
 *
 * The main checkout is never in `worktree_paths` (the plugin excludes it), so
 * a session working only in the main checkout keeps the creating form `+ NEW` depends on.
 */
export function attach_only_sessions(
    rows: readonly { session: string; cwd?: string | null; work_tree?: WorkTree | null }[],
    worktree_paths: readonly string[]
): Set<string> {
    const out = new Set<string>();
    if (worktree_paths.length === 0) return out;
    const tree_at = root_index(worktree_paths);
    for (const row of rows) {
        const location = work_location(row);
        if (location && tree_at(location) >= 0) out.add(row.session);
    }
    return out;
}

/**
 * Which worktree a session's button acts on. A PR belongs to the BRANCH, and a session is only where it is worked
 * on now, so the join is as strict as the press: making a PR commits and pushes the whole tree, which only the
 * agent standing in it (by name or cwd) may ask for. From outside a managed tree, a recorded checkout that
 * matches its path and branch grants the presses that take nothing from another agent's work: opening the
 * branch's PR, and CLEAN once the plugin reports that its work has landed.
 */
export function worktree_for_session(session: WorktreeSession, worktrees: readonly WorktreeRow[] | undefined): WorktreeRow | undefined {
    return worktree_lookup(worktrees)(session);
}

type WorktreeSession = { session: string; cwd?: string | null; work_tree?: WorkTree | null };

/** `worktree_for_session` for a whole rack: the worktrees are read once, here, and each session then costs a few look-ups.
 *  Where a list holds a name or a path twice, its first row answers. */
export function worktree_lookup(worktrees: readonly WorktreeRow[] | undefined): (session: WorktreeSession) => WorktreeRow | undefined {
    if (!worktrees || worktrees.length === 0) return () => undefined;
    const by_name = new Map<string, WorktreeRow>();
    const by_branch = new Map<string, WorktreeRow[]>();
    const paths: string[] = [];
    for (const row of worktrees) {
        if (!by_name.has(row.session)) by_name.set(row.session, row);
        const same_branch = by_branch.get(row.branch);
        if (same_branch) same_branch.push(row);
        else by_branch.set(row.branch, [row]);
        paths.push(row.path);
    }
    const tree_at = root_index(paths);
    return ({ session, cwd, work_tree }) => {
        const named = by_name.get(session);
        if (named) return named;
        const stands_in = cwd ? worktrees[tree_at(cwd)] : undefined;
        if (stands_in) return stands_in;
        if (!work_tree?.branch) return undefined;
        return by_branch
            .get(work_tree.branch)
            ?.find((row) => same_dir(row.path, work_tree.path) && (worktree_button_kind(row) === 'cleanup' || row.pr_status === 'open'));
    };
}

/**
 * Sessions a running CLEAN is about to kill — never adopted into the live pane.
 *
 * Its worker kills the tree's derived session and the pressed row's session,
 * which joins by cwd when it is a different one (`worktree_for_session`); any
 * OTHER session still in the tree keeps it (`landing.await_vacated` in the
 * plugin), so this set is the most the press can take. A pane that re-adopted
 * one between the press and the kill would only show "session is gone" a moment
 * later. Read off `/state`, so a CLEAN pressed on another surface moves this
 * pane off once its poll sees it running; a kill that lands before that is
 * harmless only because a worktree session's pane is already attach-only
 * (`held_pane_arg`), never because of this set.
 */
export function cleaning_sessions(
    sessions: readonly { session: string; cwd?: string | null }[],
    worktrees: readonly WorktreeRow[] | undefined
): Set<string> {
    const out = new Set<string>();
    const running = (worktrees ?? []).filter((row) => row.cleanup_status === 'running');
    if (running.length === 0) return out;
    for (const row of running) out.add(row.session);
    const worktree_of = worktree_lookup(worktrees);
    for (const session of sessions) {
        if (worktree_of(session)?.cleanup_status === 'running') out.add(session.session);
    }
    return out;
}

/**
 * The non-main worktree a session stands in — the rack row's island.
 *
 * Why it exists: an agent working in a worktree edits files the main checkout
 * never sees, and without the island nothing on its row says so. A `wt-<slug>`
 * name is a weak tell (a rename erases it), and a `+ NEW` session that ran
 * `EnterWorktree` or `claude -w` mid-session carries an ordinary name and no
 * tell at all, so its changes get looked for in the wrong tree.
 *
 * Joined by cwd against EVERY non-main tree, not only the plugin-managed rows
 * `worktree_for_session` covers: a checkout an agent CLI made for itself is an
 * island too. The bridge reports where CLAUDE is (`snapshot.apply_hook_cwds`),
 * so the move shows on the next hook. Longest root wins, for nested trees.
 */
export function island_for_session(session: IslandSession, islands: readonly WorktreeIsland[] | undefined): WorktreeIsland | undefined {
    return island_lookup(islands)(session);
}

type IslandSession = { cwd?: string | null; work_tree?: WorkTree | null };

/** `island_for_session` for a whole rack: the trees are read once, here. */
export function island_lookup(islands: readonly WorktreeIsland[] | undefined): (session: IslandSession) => WorktreeIsland | undefined {
    const tree_at = root_index((islands ?? []).map((island) => island.path));
    return (session) => {
        // Where it WORKS (`work_location`): an agent that ran `git worktree add` from main and edits by absolute
        // path never moves its cwd, and stood on main on the rack until 2026-11-26 (bridge/tldrack/work_trees.py).
        const where = work_location(session);
        if (!where) return undefined;
        const listed = islands?.[tree_at(where)];
        if (listed) return listed;
        // A tree no plugin lists (its repository is not served): the island still draws, from git's own files.
        const tree = session.work_tree;
        return tree ? { path: tree.path, branch: tree.branch, unlisted: true } : undefined;
    };
}

/** Lower-case, every non-alphanumeric run one `-`, dash-fenced — a segment
 *  test, so branch `fix` is not "said" by a session named `fixer`. */
function name_segments(text: string): string {
    // After the first replace every run is one `-`, so trimming one each end is all of it; a `-+$`
    // retries from every dash of a run, quadratic on a long one.
    return `-${text
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, '-')
        .replace(/^-|-$/g, '')}-`;
}

/**
 * The checkout's own folder, for a tree with no branch to print. The last path
 * segment, unless it is just the repo's name: `~/workspaces/spike/my-app`
 * is `spike`, the segment that tells it apart.
 */
function island_folder(path: string, repo: string | null | undefined): string {
    const segments = path.split('/').filter((segment) => segment !== '' && segment !== '~');
    const last = segments.at(-1) ?? path;
    if (repo && segments.length > 1 && last.toLowerCase() === repo.toLowerCase()) return segments[segments.length - 2];
    return last;
}

/**
 * What a row's island draws: a `label` (the branch, else the folder) and the
 * sentence `title`. `label` is null when the row's own name already says it —
 * `wt-feat-nav` on `feat/nav` would say the branch twice; the island glyph
 * still draws, because the
 * glyph, not the text, is what says "not the main checkout".
 */
export function session_island(island: WorktreeIsland, shown_name: string, repo?: string | null, worker = false): SessionIsland {
    const text = island.branch || island_folder(island.path, repo);
    const said = name_segments(shown_name).includes(name_segments(text));
    const where = island.branch
        ? `branch ${island.branch} · ${island.path}`
        : island.branch === null
          ? `detached HEAD · ${island.path}`
          : island.path;
    const pr = island_pr(island);
    const idle = island_idle(island);
    const landed = work_landed(island.landing) ? island.landing : null;
    const number = island.pr?.number == null ? '' : ` #${island.pr.number}`;
    const pr_words = landed
        ? ` · ${landed_words(landed)}`
        : idle
          ? ' · nothing to PR yet'
          : pr === 'unknown' || !island.pr
            ? ''
            : pr === 'handled'
              ? ` · PR${number} ${island.pr.state}${island.pr.state === 'open' ? merge_note(island.pr.merge) : ''}`
              : island.pr.state === 'closed'
                ? ` · PR${number} closed, none open`
                : ' · no PR yet';
    const stage = island_stage(island, landed !== null, worker);
    const unlisted = island.unlisted ? " · its repository is not in the worktree plugin's repos, so no PR or CLEAN here" : '';
    return {
        path: island.path,
        label: said ? null : text,
        title: `Worktree: ${where}${pr_words}${unlisted} — this agent's edits land there, not in the main checkout`,
        pr,
        ...(landed ? { landed: true as const } : {}),
        ...(idle ? { idle: true as const } : {}),
        ...(stage ? { stage } : {}),
        ...(stage === 'merge' && island.pr?.merge === 'ready' ? { ready: true as const } : {}),
        // A landed or idle island whose own PR reads none or closed sends only its colour: `island-status.ts` reads
        // an exact state ahead of the colour, and that state is not its story. Open or merged still says it.
        ...(island.pr && !((landed || idle) && (island.pr.state === 'none' || island.pr.state === 'closed'))
            ? { pr_state: island.pr.state }
            : {}),
    };
}

/**
 * A rack session with its island joined. Every surface that builds rack rows
 * applies this ONE join, because the island decides the COMPLETE
 * band (`complete-sessions.ts`): a surface that skipped it would file a
 * worktree agent as finished, and row N on one surface would stop being row N on
 * another.
 */
export function with_island(session: RackSession, islands: readonly WorktreeIsland[] | undefined): RackSession {
    return with_island_of(session, island_lookup(islands));
}

function with_island_of(session: RackSession, island_of: ReturnType<typeof island_lookup>): RackSession {
    const island = island_of(session);
    if (!island) return session;
    return { ...session, island: session_island(island, session.auto_name || session.session, session.repo, !!session.worker) };
}

/** Assemble the full payload. Pure: same input, same output, no clock. */
export function build_rack_payload(input: RackViewInput): RackPayload {
    const island_of = island_lookup(input.islands);
    const sessions = input.rows.map((row) => with_island_of(to_rack_session(row, input.profiles, input.services), island_of));
    for (const session of sessions) {
        const asks = session.live && session.lineage ? input.settings_asking?.[session.lineage.id] : undefined;
        if (asks) session.asks_settings = asks;
    }
    const payload: RackPayload = {
        launch_cwd: true,
        sessions,
        focused: input.focused,
        max_sessions: input.max_sessions,
        summary: rack_header(sessions.filter((entry) => !shows_service_mark(entry)).length),
        reachable: input.reachable,
    };
    // Both are genuinely optional: an absent `attached` means "not applicable",
    // which is NOT the same as `false`, and writing the key unconditionally
    // would freeze every framed rack.
    if (input.ttyd_port !== undefined) payload.ttyd_port = input.ttyd_port;
    if (input.attached !== undefined) payload.attached = input.attached;
    if (input.in_world !== undefined) payload.in_world = input.in_world;
    if (input.worktrees !== undefined) payload.worktrees = input.worktrees;
    if (input.task_groups !== undefined) payload.task_groups = input.task_groups;
    if (input.worktree_repos !== undefined) payload.worktree_repos = input.worktree_repos;
    if (input.missions !== undefined) payload.missions = input.missions;
    const attach_only = attach_only_with_profiled(input.attach_only, sessions, input.pending_profiled ?? null);
    if (attach_only !== undefined) payload.attach_only = attach_only;
    if (input.access !== undefined) payload.access = input.access;
    if (input.profiles !== undefined) {
        // The age in the steps it is drawn in: owned by usage-age.ts — see the note there.
        payload.profiles = input.profiles.map((profile) =>
            profile.usage ? { ...profile, usage: { ...profile.usage, age_seconds: steady_usage_age(profile.usage.age_seconds) } } : profile
        );
    }
    if (input.launch_pick !== undefined) payload.launch_pick = input.launch_pick;
    if (input.next_step_mode !== undefined) payload.next_step_mode = input.next_step_mode;
    if (input.launch_notice !== undefined) payload.launch_notice = input.launch_notice;
    if (input.spawning) payload.spawning = input.spawning;
    if (input.devices !== undefined) {
        const labels = new Map(sessions.map((row) => [row.session, row.auto_name || row.session]));
        payload.devices = device_rows(input.devices, labels);
        payload.devices_open = input.devices_open ?? true;
        payload.office_resources = office_resources(input.devices, payload.devices_open);
    } else if (input.devices_mounted ?? input.devices_open === false) {
        // Unread, not absent: owned by `RackPayload.devices` — see the note there.
        payload.devices = [];
        payload.devices_open = input.devices_open ?? true;
    }
    if (payload.devices !== undefined) {
        const vitals = payload.devices_open === false ? input.devices_vitals : undefined;
        const flag = vitals && vitals_flag(vitals);
        if (flag) payload.devices_flag = flag;
        if (vitals) payload.device_icons = vitals_icons(vitals, input.devices_history);
        else payload.device_icons = input.devices ? device_icons(input.devices, input.devices_history) : [];
    }
    if (payload.devices !== undefined && input.devices_history !== undefined) payload.devices_history = input.devices_history;
    if (input.closed !== undefined) payload.closed = input.closed;
    if (input.chat_search !== undefined) payload.chat_search = input.chat_search;
    if (input.lead !== undefined) payload.lead = input.lead;
    if (input.plans !== undefined) payload.plans = input.plans;
    if (input.repo !== undefined) payload.repo = input.repo;
    if (input.review_counts !== undefined) payload.review_counts = input.review_counts;
    if (input.reviews !== undefined) payload.reviews = input.reviews;
    if (input.votes !== undefined) payload.votes = input.votes;
    if (input.settings_requests !== undefined) payload.settings_requests = input.settings_requests;
    if (input.script_runner === true) payload.script_runner = true;
    if (input.for_you_rev) payload.for_you_rev = input.for_you_rev;
    if (input.playbooks_heard) payload.playbooks_heard = input.playbooks_heard;
    if (input.diagnostics) payload.diagnostics = input.diagnostics;
    return payload;
}

/**
 * `attach_only` plus every PROFILED session — owned here, once, rather than in
 * each payload owner, which only compute the
 * worktree half and only when a worktree plugin answered.
 *
 * A profiled session was made by `POST /spawn` (or attributed to a profile by
 * its transcript), so nothing about it depends on ttyd's attach-or-create — and
 * keeping that form would let a killed `vc-3` be quietly resurrected as an
 * EMPTY SHELL the moment its row is clicked or ttyd reconnects (~30 ms). The
 * `attach:` grammar answers "session is gone" instead.
 *
 * Absent stays absent when nothing qualifies, so a pre-profile bridge's payload
 * is byte-identical to before.
 */
function attach_only_with_profiled(
    attach_only: string[] | undefined,
    sessions: readonly RackSession[],
    pending_profiled: string | null
): string[] | undefined {
    const profiled = sessions.filter((s) => s.profile).map((s) => s.session);
    if (pending_profiled) profiled.push(pending_profiled);
    if (profiled.length === 0) return attach_only;
    return [...new Set([...(attach_only ?? []), ...profiled])];
}

/**
 * The `?arg=` value the live pane must use for `session`. **THE worktree
 * invariant, in one place.**
 *
 * `ttyd_session_script()` runs `tmux new -A -s "$1" -c '<global start_dir>'` —
 * attach-or-CREATE. So a bare `?arg=<name>` pointed at a worktree session that
 * has DIED silently creates a fresh session of that name in the MAIN CHECKOUT:
 * an agent that believes it is isolated while editing `main`. That is the exact
 * failure worktree sessions exist to prevent, and it is reachable by ordinary
 * means — kill the agent, then click its row.
 *
 * The `attach:` grammar refuses to create, printing "session is gone" instead.
 *
 * A plain UNPROFILED session keeps the creating form: on a bridge without
 * `POST /spawn`, `+ NEW` still works purely by pointing the pane at an unused
 * name. A profiled one (made by `/spawn`) is in `attach_only` — see
 * `attach_only_with_profiled`.
 *
 * Takes the session being navigated to rather than reading `payload.focused`:
 * the pane is navigated by argument, and a derived-from-focus boolean would be
 * answering a different question than the caller is asking.
 *
 * ── Why a THIRD argument, and why it is a set of names ──────────────────────
 *
 * `worktrees` covers the rows the plugin MANAGES, joined by session name. On a
 * busy machine those are the minority; the rest are checkouts an agent CLI
 * made for itself, whose sessions carry ordinary names and whose only tell is
 * a cwd inside the tree. `attach_only` is that second population, already
 * resolved to session names by `attach_only_sessions` at the payload build,
 * because a pane owner that is not the payload owner (a satellite window) runs
 * no worktree poller, so the payload is the only thing it has to decide from. Absent, or empty, means "no plugin listed any paths",
 * and the answer is byte-identical to before the argument existed.
 */
export function pane_arg(session: string, worktrees?: readonly WorktreeRow[], attach_only?: ReadonlySet<string>): string {
    const managed = worktrees?.some((row) => row.session === session) ?? false;
    return managed || attach_only?.has(session) === true ? attach_only_arg(session) : session;
}

/**
 * `pane_arg` for an owner that RECOMPUTES its URL from every payload
 * (`AgentRackWindow`'s `ttyd_src`): `previous` is the arg the pane is already on, and
 * attach-only never downgrades for the session it names.
 *
 * Why: a tree's managed row and its `attach_only` entry leave `/state` when the
 * tree is removed — CLEAN, the harbor's REMOVE WORKTREE — often a poll before
 * the snapshot reports its session dead. Recomputed without the hold, the
 * focused session's arg turns bare, the pane renavigates, and ttyd's
 * attach-or-create rebuilds the session in the MAIN checkout: `pane_arg`'s
 * whole hazard, from the other side.
 * Holding the form costs nothing — attaching a live session is what the bare
 * form does too — and the one bare form that matters is a NEW name (`+ NEW`'s
 * legacy door), which no pane was ever on.
 */
export function held_pane_arg(
    session: string,
    previous: string | null | undefined,
    worktrees?: readonly WorktreeRow[],
    attach_only?: ReadonlySet<string>
): string {
    const attach = attach_only_arg(session);
    return previous === attach ? attach : pane_arg(session, worktrees, attach_only);
}
