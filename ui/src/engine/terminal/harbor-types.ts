/**
 * Branch Harbor — the VIEW MODEL every harbor surface renders from.
 *
 * `harbor-logic.ts` builds these from three feeds (the worktree plugin's
 * `/branches` document, the bridge `/snapshot` sessions, and the coordinator's
 * `/live` agent index). Every surface that draws the harbor consumes ONLY
 * these types, so nothing past the logic module needs git knowledge — that line is also the future library seam.
 *
 * Alias-free and runtime-import-free on purpose: bare `node --test` loads it
 * (its one import is type-only, erased before it runs).
 * Wire types (what the plugin actually sends) live in
 * `agent-rack/worktree-client.ts`; this file is the layer above them.
 */

import type { AutoCleanup } from './auto-cleanup.ts';
import type { TerminalDisplayState } from './terminal-status-logic.ts';

/** Island form. STATE IS GEOMETRY, never hue (the rack's hue contract),
 *  and the state it draws is the {@link HarborDisposition}: `main` = the base branch's
 *  primary checkout; `atoll` = CLEAN, a flat sand ring — the set CLEANUP takes; `island`
 *  = a grass hill, IN USE, NEEDS YOU or ABSORBED (the beacon, not the shape, tells
 *  NEEDS YOU apart; ABSORBED is not a proof, so it never wears the atoll). */
export type IslandKind = 'main' | 'island' | 'atoll';

/**
 * The triage — ONE answer per branch to "may this go, and if not, why?",
 * computed once (`harbor-logic.ts::disposition_of`) and read by the shape, the
 * beacon, the rank, the panel's bands and the CLEANUP plan alike:
 * `main` the base · `in_use` an agent, a create, or a process stands in it ·
 * `clean` in main (or wholly contained in a kept branch) with nothing open and
 * no tree in the way · `absorbed` nothing PROVES it in main, but the evidence
 * tier finds its work there (`worktree/absorption.py`), nothing open and no
 * dirty tree — DELETE ABSORBED's set, never CLEANUP's · `needs_you` everything else.
 */
export type HarborDisposition = 'main' | 'in_use' | 'clean' | 'absorbed' | 'needs_you';

/**
 * Which sentence `verdict` is — the rung of `harbor-logic.ts::verdict_of`'s
 * ladder. The plan groups its NOT TOUCHED list on it; nothing parses the text.
 */
export type VerdictKind =
    | 'main'
    | 'creating'
    | 'agent'
    | 'occupied'
    | 'landed'
    | 'contained'
    | 'absorbed'
    | 'open_pr'
    | 'commits'
    | 'dirty'
    | 'checking'
    | 'unknown'
    | 'held'
    | 'unproven';

/** The ONE hue channel on an island: the agent marker. The rack's display
 *  vocabulary, aliased so a new state is one edit. */
export type MarkerState = TerminalDisplayState;

export type DeleteVerdict = 'ok' | 'needs_force' | 'refused';

export type PrState = 'open' | 'merged' | 'closed';

export type HarborActionId =
    | 'worktree'
    | 'attach'
    | 'catch_up'
    | 'pr'
    | 'adopt'
    | 'kill_session'
    | 'remove_worktree'
    | 'delete'
    | 'fetch'
    | 'sync'
    | 'cleanup'
    | 'prune'
    | 'brief'
    | 'scuttle'
    | 'scuttle_all'
    | 'delete_absorbed'
    | 'restore_archived'
    | 'forget_archived';

export interface IslandAgent {
    /** What the marker's nameplate says — the tmux session name, else the Claude
     *  process's name or `pid <n>`. */
    label: string;
    state: MarkerState;
    /** `tmux` rows have an attach target; `claude` rows come from the pid index. */
    source: 'tmux' | 'claude';
    session: string | null;
    age_seconds: number | null;
}

export interface IslandPr {
    number: number;
    state: PrState;
    url: string;
    draft: boolean;
}

export interface IslandWorktree {
    /** `~`-collapsed, as the plugin ships it. */
    path_label: string;
    managed: boolean;
    is_main: boolean;
    /** null = not probed yet / probe failed — render as UNKNOWN, never as clean. */
    dirty: boolean | null;
    prunable: boolean;
    /** Command names of processes standing in the tree; null = not probed. */
    occupied_by: string[] | null;
}

/** How the work reached the base — the view of `worktree-client.ts::BranchLanding` (file note: no import). */
export interface IslandLanding {
    how: 'ancestor' | 'pr' | 'squash' | 'commits';
    pr: number | null;
}

export interface IslandLedgerCommit {
    sha: string;
    subject: string;
    found: boolean;
    /** A HINT at the PR that likely carries it — never proof. */
    hint_pr: number | null;
}

/** What a `-D` would lose: `missing` of `found + missing` commits; `commits` lists ≤ 6, missing first. */
export interface IslandLedger {
    found: number;
    missing: number;
    commits: IslandLedgerCommit[];
}

/**
 * A branch whose uncommitted work has been ADOPTED onto the base — copied into
 * the main checkout's working tree and anchored at a ref that outlives both
 * the worktree and the branch.
 *
 * Branch-level, not worktree-level, because the record is what it is: the
 * anchor survives `REMOVE WORKTREE` and `DELETE` on purpose, so hanging it off
 * `IslandWorktree` would lose it at exactly the moment it matters most.
 */
export interface IslandAdopted {
    /** Unix seconds. */
    at: number | null;
    /** What landed on the base, as the plugin reported it. */
    files: string[];
    /** `refs/tldrack/adopted/<branch>`; null when the anchor itself failed —
     *  the files still landed, but nothing is holding the snapshot. */
    ref: string | null;
    /**
     * What the worktree holds that the anchored snapshot does NOT — i.e. what
     * a forced remove would still destroy. Empty is the safe-delete signal.
     *
     * `null` means UNKNOWN, and unknown must read as unsafe: the polled row
     * never computes this (it costs a whole-tree snapshot), so only the pulled
     * CHANGES fold can answer it. Same rule as `IslandWorktree.dirty` — an
     * absent probe is never a clean bill of health.
     */
    unpreserved: string[] | null;
}

/**
 * The evidence tier's reading, re-projected from `BranchRow.absorption`.
 * `share` is `present / lines` (null when nothing voted); the plugin's own
 * verdict is `absorbed`, which the triage reads and never re-derives.
 */
export type IslandAbsorption =
    | { status: 'pending' }
    | { status: 'too_big' }
    | {
          status: 'measured';
          lines: number;
          present: number;
          share: number | null;
          missing_files: string[];
          missing_file_count: number;
          absorbed: boolean;
      };

/** One pinned tip under `refs/tldrack/archived/`: what a forced delete or the automatic cleanup left so it can be undone. */
export interface ArchivedView {
    /** `archived:<branch>` — content-derived, the latch key prefix. */
    key: string;
    branch: string;
    /** Full id; FORGET posts it back, so the press forgets exactly what the row showed. */
    oid: string;
    sha: string;
    subject: string;
    /** Days since that commit; null when the plugin could not say. */
    age_days: number | null;
    /** The automatic cleanup's, not a forced delete's. */
    auto?: boolean;
}

export interface IslandCreate {
    status: 'creating' | 'error';
    step: string | null;
    error: string | null;
}

export interface IslandView {
    /** Content-derived, never an index: `branch:<name>`. */
    key: string;
    branch: string;
    kind: IslandKind;
    /** The triage; `kind`, `work`, `sort_rank` and the CLEANUP plan all read it. */
    disposition: HarborDisposition;
    /** The plain-words read — `IN MAIN · squash-merged as #57`, `2 OF 3 COMMITS
     *  NOT IN MAIN · likely #87`. The panel row's readout and `lines[0]`;
     *  MAIN's is its readout. */
    verdict: string;
    verdict_kind: VerdictKind;
    is_base: boolean;
    /** The branch name; the renderer truncates for the map. */
    nameplate: string;
    /** The map's one line: the verdict where the island needs you or is in
     *  use, MAIN's upstream / stash read, empty on a clean one (its sand
     *  ring and ✓ already say it). */
    readout: string;
    /** The precise read for the callout and the panel, one string per line;
     *  `lines[0]` is the verdict on every island but MAIN. */
    lines: string[];
    /** Highest-ranked agent state, or null when no agent is on the island. */
    marker_state: MarkerState | null;
    agents: IslandAgent[];
    /** A LIVE tmux session on this island (name-join first, then cwd-join). */
    attach_session: string | null;
    worktree: IslandWorktree | null;
    ahead: number | null;
    behind: number | null;
    /** Tri-state, exactly `ahead === 0` vs LOCAL base; null = unknown. Git's fact —
     *  what `git branch -d` checks. Every "is this done?" reads `landed` instead. */
    merged: boolean | null;
    /** The work is on the base: `merged`, or a merged PR whose head is this tip
     *  (`BranchRow.landed`). A squash-merged branch is `merged: false, landed: true`
     *  — its `ahead` commits are the pre-merge copies, not work. */
    landed: boolean;
    /** How it landed; null when not landed. An older plugin's rows are given
     *  `ancestor` (merged) or `pr` (landed without merged) — the two proofs it had. */
    landing: IslandLanding | null;
    /** Not landed, but every commit is on this kept local branch — safe to delete. */
    contained_in: string | null;
    /** `pending` = the patch-id tier has not measured this row yet: unknown, so refusing. */
    content: 'measured' | 'pending' | 'skipped';
    ledger: IslandLedger | null;
    /** How much of an UNPROVEN branch the base holds by content; null where it does not apply. */
    absorption: IslandAbsorption | null;
    upstream_note: 'gone' | 'wrong_forge' | 'tracks_base' | null;
    pr: IslandPr | null;
    /** `unknown` = the PR index was never fetched; `none` = indexed, no PR. */
    pr_note: 'unknown' | 'none' | null;
    delete_verdict: DeleteVerdict;
    delete_reason: string | null;
    /** The checkout holding this branch is a MANAGED worktree, so REMOVE WORKTREE is the way out. */
    worktree_removable: boolean;
    /** The checkout is OUTSIDE the managed root and `POST /remove-landed-worktree`
     *  would clear it — CLEANUP's outside step. The plugin's flag and nothing else. */
    worktree_removable_outside: boolean;
    /** `delete_verdict !== 'refused' && agents.length === 0`. */
    can_arm_delete: boolean;
    last_commit_age_days: number;
    /**
     * NEEDS YOU — the emphasis channel, exactly `disposition === 'needs_you'`.
     * Drawn as the amber beacon + amber readout, the panel's amber rule.
     */
    work: boolean;
    /** The ✓ on the island: landed or contained, and not the base itself.
     *  Independent of `work` — a landed branch with a dirty worktree is both. */
    merged_mark: boolean;
    /** 0 main · 1 in use · 2 needs you · 3 absorbed · 4 clean. */
    sort_rank: number;
    create: IslandCreate | null;
    /** The branch's brief, re-projected from the row; null when none. */
    brief: IslandBrief | null;
    /** Its adopt anchor, or null. `unpreserved` is always null here — the
     *  polled row carries the cheap half; `harbor_changes()` computes the rest. */
    adopted: IslandAdopted | null;
}

/** The view of a `worktree-client.ts::BranchBrief` — the same fields, no import (file note). */
export interface IslandBrief {
    what: string;
    next: string[];
    model: string | null;
    at: number | null;
    stale: boolean;
}

/**
 * A branch that lives only on a REMOTE — no local ref, so no island.
 *
 * The harbor's whole vocabulary is about local refs: an island has a kind
 * (worktree / commits / merged), a session to attach to, and a delete verdict.
 * None of that is answerable here, which is why this is a separate type and a
 * separate section rather than a fourth `IslandKind`. It is a CLEANUP LIST:
 * what is sitting on the remote that nothing local points at.
 *
 * Read-only by construction — there is no verdict field to render a button
 * from, because deleting one of these is `git push <remote> --delete`, a
 * network write the plugin does not implement.
 */
export interface RemoteBranchView {
    /** Content-derived, never an index: `remote:<ref>`. */
    key: string;
    /** `origin/rss-feed-entity` — what you would type. */
    ref: string;
    remote: string;
    /** The name with no remote prefix — what the section actually prints, since
     *  the remote is the section's band and repeating it per row is wallpaper. */
    branch: string;
    author: string;
    subject: string;
    /** `↓240 behind · PR #32 merged` — the one signal line, non-zero terms only. */
    readout: string;
    ahead: number | null;
    behind: number | null;
    /** Tri-state vs `<remote>/<base>`; null = the sweep could not measure. */
    merged: boolean | null;
    /** `IslandView.landed`, against `<remote>/<base>` — read off the row, never
     *  derived here. Falls back to `merged === true` against an older plugin. */
    landed: boolean;
    pr: IslandPr | null;
    last_commit_age_days: number;
    /** May SCUTTLE take this? Computed by the plugin from `landed` (owned by
     *  `branches.py::landed`), so a squash-merge reads as landed. There is no
     *  `needs_force` twin: a remote delete is gated on the predicate alone. */
    scuttle_verdict: 'clear' | 'refused';
    /** Why it refused, for the row's `title`; null when clear. */
    scuttle_reason: string | null;
}

export interface HarborPrIndexView {
    /** Unix seconds of the last good list; never in a label without a tick (the age moves). */
    at: number | null;
    /** Over an hour old, failing, or never fetched — the plugin's own judgement. */
    stale: boolean;
    /** The plugin's background refresh is running now. */
    refreshing: boolean;
    /** The list filled the plugin's ceiling — its oldest PRs may be missing. */
    truncated: boolean;
    error: string | null;
}

export interface HarborFetchView {
    running: boolean;
    step_index: number;
    step_total: number;
    label: string | null;
    error: string | null;
    /** Unix seconds of the last fetch (FETCH_HEAD mtime — CLI fetches count). */
    at: number | null;
}

/** The BRIEF ALL button and its meter — `fetch_view_for`'s sibling. */
export interface HarborBriefView {
    running: boolean;
    /** The branch being briefed, uppercased for the caption; null when idle. */
    label: string | null;
    done: number;
    total: number;
    /** The running (or last run's) sum of the CLI's cost estimates. */
    cost_usd: number;
    note: string | null;
    error: string | null;
    /** Unix seconds the last run ended. */
    at: number | null;
    /** Islands with no brief or a stale one — what BRIEF ALL would make. */
    targets: number;
    /** `targets × estimate_usd_per_brief` — what the armed button prints. */
    estimate_usd: number;
    /** The model alias the plugin will call. */
    model: string;
    /** Briefs on disk, current or stale. */
    count: number;
}

export interface HarborCounts {
    branches: number;
    worktrees: number;
    /** The three bands, MAIN in none of them — `summary` prints these. */
    needs_you: number;
    in_use: number;
    absorbed: number;
    clean: number;
    deletable: number;
    needs_force: number;
    agents: number;
    prunable: number;
    /** Managed worktrees CLEANUP removes. */
    removable_worktrees: number;
    /** Worktrees outside the managed root CLEANUP removes. */
    removable_outside: number;
    /** Branches that exist only on a remote — the tier with no islands. */
    remote_only: number;
    /** Of those, the ones already landed on their remote's base: the cleanup set. */
    remote_landed: number;
}

export interface HarborView {
    reachable: boolean;
    status: 'warming' | 'ready' | 'unreachable' | 'error';
    error: string | null;
    base: string;
    /** Every island incl. main, in `sort_rank` then name order. */
    islands: IslandView[];
    /** The remote-only tier, newest commit first. `[]` against a plugin that
     *  predates it, and against a repo with no remotes. */
    remote_branches: RemoteBranchView[];
    /** The remote sweep's failure, per remote; the islands are unaffected. */
    remote_error: string | null;
    /** Tips forced deletes pinned, newest first — `[]` from an older plugin. */
    archived: ArchivedView[];
    /** The plugin's automatic cleanup; null or absent from one that predates it. */
    auto_cleanup?: AutoCleanup | null;
    main: IslandView | null;
    /** The islands the map draws (≤ max_islands, main excluded); the rest are `overflow`. */
    shown: IslandView[];
    overflow: number;
    detached_count: number;
    /** Path labels of prunable worktrees — CLEANUP's last step. */
    prunable: string[];
    fetch: HarborFetchView;
    brief: HarborBriefView;
    pr_index_age_label: string | null;
    /** The PR list behind every `pr` landing proof — the panel's chip, shown only while `stale`. */
    pr_index: HarborPrIndexView;
    /** The base row's own `behind` vs its upstream (`origin/main`); null when unknown. */
    base_behind_remote: number | null;
    stash_count: number;
    /** The triage, one line: `7 NEED YOU · 2 IN USE · 62 CLEAN` — zero terms omitted. */
    summary: string;
    /** The sizing totals behind it, for its `title`:
     *  `72 BRANCHES · 40 WORKTREES · 5 AGENTS · 4 REMOTE-ONLY · +8 NOT SHOWN`. */
    summary_title: string;
    counts: HarborCounts;
    /** Stable string for change detection; identical input → identical signature. */
    signature: string;
}

/** One executable step of a cleanup plan, in walk order. */
export interface CleanupStep {
    kind: 'remove_worktree' | 'remove_outside' | 'delete_branch' | 'prune';
    /** The branch for the three branch kinds; null for `prune`. */
    branch: string | null;
    /** DELETE ABSORBED's deletes only: `-D` on evidence, which the plugin
     *  answers by pinning the tip first (`plugins/worktree/worktree/archive.py`). CLEANUP never sets it. */
    force?: true;
    /** What the progress row prints: `remove worktree pr-test`, `remove /private/tmp/scratch-7`,
     *  `delete testing-worktree`, `prune 2 records`. */
    label: string;
}

/**
 * One branch CLEANUP leaves alone, said twice on purpose: `reason` is the
 * CLASS the NOT TOUCHED list groups on (`commits not in main`, `in use`), and
 * `detail` this branch's own line — its verdict, or the plugin's refusal —
 * for the name's `title`.
 */
export interface PlanRefusal {
    branch: string;
    reason: string;
    detail?: string;
}

/**
 * CLEANUP — every CLEAN branch, partitioned so the confirm block promises only
 * what the walk will do (plan-then-confirm).
 * Walk order: remove managed worktrees → remove outside worktrees → delete
 * branches (the freed ones first) → prune records. Nothing is ever forced.
 */
export interface CleanupPlan {
    /** Clean, ref-only, verdict ok — `git branch -d` (the route picks `-D` for a
     *  branch proven landed or contained, which `-d` cannot see; `branches.py::needs_dash_d_upper`). */
    delete_branches: string[];
    /** MANAGED worktrees on clean branches — `git worktree remove` then delete;
     *  their branches are NOT repeated in `delete_branches`. */
    remove_worktrees: string[];
    /** Clean worktrees OUTSIDE the managed root the plugin cleared
     *  (`worktree_removable_outside`) — `POST /remove-landed-worktree` then
     *  delete. `path_label` is what the confirm block lists: the directory
     *  that goes. */
    remove_outside: { branch: string; path_label: string }[];
    /** Path labels of prunable worktree records — one `git worktree prune`. */
    prune: string[];
    refused: PlanRefusal[];
    steps: CleanupStep[];
}

/**
 * SCUTTLE ALL — every remote-only branch the plugin already ruled `'clear'`,
 * partitioned so the confirm block promises exactly what the walk will do.
 *
 * A separate plan from `CleanupPlan` rather than a fourth field on it. The
 * two never mix: CLEANUP is local bookkeeping you can undo from the reflog,
 * this is a write to a server other people pull from, and folding them into
 * one confirm would make the safer half carry the riskier half's weight.
 */
export interface ScuttlePlan {
    /** What the walk will delete, in row order. */
    scuttle: { remote: string; branch: string; ref: string }[];
    /** Named, not hidden — a plan that silently skipped rows would be lying.
     *  Keyed `branch` (holding the full `origin/x` REF) to match
     *  `CleanupPlan.refused`, so the confirm block renders both with one loop
     *  instead of growing a second. */
    refused: PlanRefusal[];
    steps: ScuttleStep[];
    /** Deliberately absent: `needs_force` has no meaning here — the gate is a
     *  predicate, and there is no forced twin of `git push --delete` to offer. */
}

export interface ScuttleStep {
    kind: 'scuttle';
    remote: string;
    branch: string;
    /** What the progress row prints: `delete origin/rss-feed-entity`. */
    label: string;
}

export interface HarborActionAvailability {
    ok: boolean;
    why?: string;
}

export interface HarborActionOutcome {
    ok: boolean;
    error?: string;
    needs_force?: boolean;
    ahead?: number;
    status?: number;
    /** ADOPT: paths the base has uncommitted edits on. Never forceable. */
    blocked?: string[];
    /** ADOPT: paths that would land with conflict markers (pairs with
     *  `needs_force`). CATCH UP: paths whose edits collide with what is
     *  incoming (pairs with `needs_adopt`). */
    conflicts?: string[];
    /** ADOPT: what actually landed. */
    adopted?: string[];
    /** CATCH UP: the branch has commits of its own. There is no forced form of
     *  that route — this asks for a human with a terminal, not a second press. */
    needs_rebase?: true;
    /** CATCH UP: its dirty edits collide; ADOPT them first. */
    needs_adopt?: true;
    /** CATCH UP: commits gained. */
    advanced?: number;
    /** CATCH UP: the fast-forward carried uncommitted work across. */
    autostashed?: boolean;
}

export interface HarborPlanProgress {
    done: number;
    total: number;
    /** The failed STEP's label (`remove worktree x`, `delete y`, `prune N records`) — never a bare branch name. */
    failures: { label: string; error: string }[];
}

/**
 * What one walked step came to, handed to `on_step` beside the progress: `skipped` is a step the
 * walk counted done without posting (a delete whose worktree remove failed), so a tally of what a
 * walk DID reads `ok` alone (`agent-rack/repo-owner.ts`).
 */
export type HarborStepOutcome = 'ok' | 'failed' | 'skipped';

export interface HarborPlanState {
    /** Which walk this is. One plan block draws both — they differ in what
     *  they take, not in how a confirm reads — and the runner branches here. */
    kind: 'cleanup' | 'scuttle' | 'absorbed';
    title: string;
    plan: CleanupPlan | ScuttlePlan;
    progress: HarborPlanProgress | null;
}
