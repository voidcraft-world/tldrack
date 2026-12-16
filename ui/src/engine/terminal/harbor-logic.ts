/**
 * Branch Harbor — the three-feed join, and every judgement a harbor surface
 * renders from.
 *
 * Inputs: the worktree plugin's `/branches` document (git's view, judged once
 * server-side), the bridge `/snapshot` sessions (tmux's view), and the
 * coordinator's `/live` index (Claude processes that never had a tmux session).
 * Output: `harbor-types.ts::HarborView` — which every harbor surface consumes
 * WITHOUT any git knowledge. That line
 * is also where a future library split falls.
 *
 * Nothing here re-derives a git fact. `merged`, `landed` and `delete_verdict`
 * arrive decided; this module adds only what the plugin cannot see — which
 * agent stands where — and turns the rest into text and ranks. Every "is this
 * branch done?" reads `landed_of`, never `merged`: a squash-merged branch is
 * `merged: false` for as long as it exists.
 *
 * ── The join (D4) ──────────────────────────────────────────────────────────
 * A tmux session lands on an island by NAME first (`row.session ===
 * session.session` — the plugin derives `wt-<slug>` and ships it), then by cwd
 * containment (longest worktree path holding it — `path-containment.ts`).
 * A Claude process lands by cwd only. One process can appear in both feeds
 * (Claude running inside a tmux pane): a Claude row whose cwd is a tmux-joined
 * session's cwd on the same island is the same agent, and tmux wins because it
 * has an attach target. A DEAD session (`live: false`) never attaches — its
 * cwd is a memory, not a location.
 *
 * ── The triage (`disposition_of`, `verdict_of`) ────────────────────────────
 * The harbor answers ONE question per branch — may this go, and if not, why?
 * — and every surface reads that one answer. 65 of 72 branches once read
 * "unlanded" with an amber flag apiece while ~58 were in main: a 2-D read
 * (worktree × merged) plus ✓, beacon and rock/atoll never said what a delete
 * would lose. So `disposition_of` sorts each branch into main · in use · clean
 * · needs you, ONCE, and the shape (`island_kind`), the beacon (`work`), the
 * rank, the panel's bands and the CLEANUP plan all read it instead of
 * re-deriving. `verdict_of` then says the reason in words, first rung that
 * applies: `IN MAIN · squash-merged as #57`, `SAFE · every commit is also on
 * x`, `2 OF 3 COMMITS NOT IN MAIN · likely #87`, `UNCOMMITTED CHANGES`,
 * `CHECKING…`. Every unknown — `dirty: null`, `content: pending`, `merged:
 * null` — lands in needs-you: unknown is never clean.
 *
 * ABSORBED is the one rung between: nothing PROVES the branch is in main, but
 * the plugin's evidence tier finds its work there by content and says so
 * (`absorption.absorbed`, read and never re-derived; the measurement and its
 * threshold are owned by `plugins/worktree/worktree/absorption.py`).
 * It never joins CLEAN, so CLEANUP stays proof-only. Its own verb, DELETE
 * ABSORBED (`plan_absorbed`), forces each delete, and the plugin pins every
 * tip before it does (`plugins/worktree/worktree/archive.py`), so acting on evidence is undone
 * from the ARCHIVED fold rather than from memory.
 *
 * ── Readout vs lines (minimalism) ──────────────────────────────────────────
 * `readout` is the map's one line: the verdict where the island needs you or
 * is in use, nothing on a clean one — its sand ring and ✓ already say it, and
 * sixty copies of `IN MAIN` would be wallpaper. `lines` is the precise read
 * for the callout and the panel: the verdict first, then only the numbers it
 * did not already say (`delta_line`), and it DOES print the behind count,
 * because there the reader asked.
 *
 * ── CLEANUP (`plan_cleanup`) ───────────────────────────────────────────────
 * One plan over the CLEAN set, four sections, walked as `steps`: remove the
 * managed worktrees, remove the clean trees OUTSIDE the managed root the
 * plugin cleared (`worktree_removable_outside`), delete every freed and
 * ref-only branch, prune once. Nothing here is ever forced — a landed
 * branch's `-D` is the route's proof acting, not a force. `worktree_removable`
 * is the plugin's own row-4 signal ("checked out in a managed tree, and
 * nothing before that row refused") — it is what says the branch is deletable
 * once the tree is gone, name and base checks included, so the client ports
 * none of `names.validate_branch`. Everything else is NOT TOUCHED, grouped by
 * its verdict's rung.
 *
 * Alias-free, no clock (`now_ms` is a parameter), relative imports only: bare
 * `node --test` loads it. The one value import from the wire owner is
 * `FETCH_STEPS`, re-exported here so consumers have one door.
 */

import {
    FETCH_STEPS,
    type ArchivedTip,
    type BranchRow,
    type HarborFetch,
    type HarborState,
    type RemoteBranchRow,
} from '../../agent-rack/worktree-client.ts';
import type { PortSnapshotRow } from './terminal-status-logic.ts';
import type { LiveAgent } from './live-agents-client.ts';
import { longest_containing_root, same_dir } from './path-containment.ts';
import { age_label } from './coordinator-logic.ts';
import { HARBOR_FLAGS } from '../../config/harbor-flags.ts';
import { CREATE_STEPS } from './rack-view.ts';
import { URGENCY_RANK } from './multi-terminal-layout.ts';
import type {
    ArchivedView,
    CleanupPlan,
    ScuttlePlan,
    CleanupStep,
    HarborActionAvailability,
    HarborActionId,
    HarborBriefView,
    HarborCounts,
    HarborDisposition,
    HarborFetchView,
    HarborView,
    IslandAbsorption,
    IslandAdopted,
    IslandAgent,
    IslandBrief,
    IslandKind,
    IslandLanding,
    IslandLedger,
    IslandView,
    IslandWorktree,
    MarkerState,
    PlanRefusal,
    RemoteBranchView,
    VerdictKind,
} from './harbor-types.ts';

export { FETCH_STEPS };

const SECONDS_PER_HOUR = 3600;
const SECONDS_PER_DAY = 86_400;
/**
 * What one brief costs, for the armed button's `~$` — measured 2026-09-05 at
 * $0.003–0.007 with a real branch context (`plugins/worktree/worktree/brief.py`
 * owns the recipe and the table). The plugin's own caps are env vars
 * there; this is only the estimate the operator reads before pressing.
 */
export const BRIEF_ESTIMATE_USD = 0.005;
/** `lines` are for a callout; a commit subject past this is a paragraph. */
const SUBJECT_MAX = 60;

// ── steps ───────────────────────────────────────────────────────────────────

export interface FetchStepView {
    /** Uppercase mono — a head, not prose. */
    label: string;
    /** 1-based, so the meter is never empty on the step that is running. */
    step_index: number;
    step_total: number;
}

/**
 * The running fetch's readout, or null when nothing is running. The
 * `create_step_view` shape: an unrecognised step degrades to position 1, never
 * to "not running" — a future plugin that inserts a step must still meter.
 */
export function fetch_step_view(fetch: HarborFetch | null): FetchStepView | null {
    if (!fetch || fetch.status !== 'running') return null;
    const found = FETCH_STEPS.indexOf(fetch.step as (typeof FETCH_STEPS)[number]);
    return {
        label: (fetch.step ?? FETCH_STEPS[0]).toUpperCase(),
        step_index: found >= 0 ? found + 1 : 1,
        step_total: FETCH_STEPS.length,
    };
}

// ── the join ────────────────────────────────────────────────────────────────

/**
 * The row whose worktree holds `cwd` — the LONGEST match, so a nested worktree
 * beats its parent and the main checkout (which is a row too) catches a
 * session sitting in the primary tree. Null for a cwd inside no checkout.
 */
export function island_for_cwd(cwd: string | null | undefined, rows: readonly BranchRow[]): BranchRow | null {
    if (!cwd) return null;
    const by_path = new Map<string, BranchRow>();
    for (const row of rows) {
        if (row.worktree && !by_path.has(row.worktree.path)) by_path.set(row.worktree.path, row);
    }
    const root = longest_containing_root(cwd, [...by_path.keys()]);
    return root === null ? null : (by_path.get(root) ?? null);
}

/**
 * The marker's ONE hue: the state that wants you most — the rack's own urgency
 * ladder (`multi-terminal-layout.ts::URGENCY_RANK` owns the order and why), so
 * an island's lamp and the rack's dot column can never disagree.
 */
const MARKER_RANK: Readonly<Record<MarkerState, number>> = URGENCY_RANK;

export function marker_state(agents: readonly IslandAgent[]): MarkerState | null {
    let best: MarkerState | null = null;
    for (const agent of agents) {
        if (best === null || MARKER_RANK[agent.state] < MARKER_RANK[best]) best = agent.state;
    }
    return best;
}

/** Claude Code's index words → the marker vocabulary. `waiting` is a prompt
 *  blocked on you, which is exactly what `attention` means everywhere else;
 *  `shell` is idle with background work running, the bridge's `background`. */
function live_status_to_marker(status: LiveAgent['status']): MarkerState {
    switch (status) {
        case 'busy':
            return 'busy';
        case 'shell':
            return 'background';
        case 'waiting':
            return 'attention';
        case 'idle':
            return 'free';
        default: {
            status satisfies never;
            return 'free';
        }
    }
}

/** An agent plus the cwd it was joined on — the dedupe key, stripped before
 *  the view is built because a view carries paths on islands, not on lamps. */
interface JoinedAgent {
    agent: IslandAgent;
    cwd: string | null;
}

function compare_agents(a: IslandAgent, b: IslandAgent): number {
    const delta = MARKER_RANK[a.state] - MARKER_RANK[b.state];
    return delta !== 0 ? delta : a.label.localeCompare(b.label);
}

function join_agents(
    rows: readonly BranchRow[],
    sessions: readonly PortSnapshotRow[],
    live: readonly LiveAgent[] | null,
    now_s: number
): Map<string, IslandAgent[]> {
    const joined = new Map<string, JoinedAgent[]>();
    const place = (row: BranchRow, entry: JoinedAgent): void => {
        const list = joined.get(row.branch);
        if (list) list.push(entry);
        else joined.set(row.branch, [entry]);
    };

    for (const session of sessions) {
        if (session.live === false) continue;
        const row = rows.find((candidate) => candidate.session === session.session) ?? island_for_cwd(session.cwd, rows);
        if (!row) continue;
        place(row, {
            cwd: session.cwd ?? null,
            agent: {
                label: session.session,
                state: session.display,
                source: 'tmux',
                session: session.session,
                age_seconds: session.age_seconds,
            },
        });
    }

    for (const process of live ?? []) {
        const row = island_for_cwd(process.cwd, rows);
        if (!row) continue;
        const cwd = process.cwd;
        const here = joined.get(row.branch) ?? [];
        const already =
            cwd !== null && here.some((entry) => entry.agent.source === 'tmux' && entry.cwd !== null && same_dir(entry.cwd, cwd));
        if (already) continue;
        place(row, {
            cwd,
            agent: {
                label: process.name ?? `pid ${process.pid}`,
                state: live_status_to_marker(process.status),
                source: 'claude',
                session: null,
                age_seconds: process.updated_at === null ? null : Math.max(0, now_s - process.updated_at),
            },
        });
    }

    const out = new Map<string, IslandAgent[]>();
    for (const [branch, entries] of joined) {
        out.set(branch, entries.map((entry) => entry.agent).sort(compare_agents));
    }
    return out;
}

// ── per-island judgements ───────────────────────────────────────────────────

/**
 * Is this branch's work on the base? The plugin's `landed` (`branches.py::
 * landed` owns the rules), read — never re-derived. An older plugin ships no
 * `landed`, and then the one proof it DOES ship, `merged`, still counts: the
 * fallback can only under-claim, never call live work done.
 */
export function landed_of(row: Pick<BranchRow, 'merged' | 'landed'>): boolean {
    return row.landed === true || row.merged === true;
}

/**
 * HOW it landed, never null on a landed row. The plugin's `landing` when it
 * sent one; an older plugin had exactly two proofs, so its rows are filled in
 * from them — `merged` is the ancestor test, and `landed` without it was the
 * PR rule (`branches.py::landed`).
 */
function landing_of(row: BranchRow): IslandLanding | null {
    if (!landed_of(row)) return null;
    if (row.landing) return { how: row.landing.how, pr: row.landing.pr };
    return row.merged === true ? { how: 'ancestor', pr: null } : { how: 'pr', pr: row.pr?.number ?? null };
}

function ledger_of(row: BranchRow): IslandLedger | null {
    const ledger = row.ledger;
    if (!ledger) return null;
    return {
        found: ledger.found,
        missing: ledger.missing,
        commits: ledger.commits.map((commit) => ({
            sha: commit.sha,
            subject: commit.subject,
            found: commit.found,
            hint_pr: commit.hint?.pr ?? null,
        })),
    };
}

function worktree_view_of(row: BranchRow): IslandWorktree | null {
    const worktree = row.worktree;
    if (!worktree) return null;
    return {
        path_label: worktree.path,
        managed: worktree.managed,
        is_main: worktree.is_main,
        dirty: worktree.dirty,
        prunable: worktree.prunable,
        occupied_by: worktree.occupied_by ?? null,
    };
}

/** Everything the triage reads — projected ONCE from the row, so `disposition_of`
 *  and `verdict_of` judge an island's facts rather than the wire. */
type TriageFacts = Pick<
    IslandView,
    | 'is_base'
    | 'agents'
    | 'create'
    | 'worktree'
    | 'ahead'
    | 'merged'
    | 'landed'
    | 'landing'
    | 'contained_in'
    | 'content'
    | 'ledger'
    | 'absorption'
    | 'pr'
    | 'worktree_removable'
    | 'worktree_removable_outside'
>;

function triage_facts(row: BranchRow, agents: IslandAgent[]): TriageFacts {
    return {
        is_base: row.is_base,
        agents,
        create:
            row.create_status === 'creating' || row.create_status === 'error'
                ? { status: row.create_status, step: row.create_step ?? null, error: row.create_error ?? null }
                : null,
        worktree: worktree_view_of(row),
        ahead: row.ahead,
        merged: row.merged,
        landed: landed_of(row),
        landing: landing_of(row),
        // `normalize_triage` already drops a contained row that is also landed;
        // a hand-built document (a test fixture) never went through it.
        contained_in: !landed_of(row) && typeof row.contained_in === 'string' && row.contained_in !== '' ? row.contained_in : null,
        content: row.content ?? 'measured',
        ledger: ledger_of(row),
        absorption: absorption_of(row),
        pr: row.pr ? { number: row.pr.number, state: row.pr.state, url: row.pr.url, draft: row.pr.draft } : null,
        // The plugin's flags and nothing else: `worktree_removable` is set only
        // on the refusal row "checked out in a MANAGED tree", i.e. after the
        // name, base and creating rows passed — which is exactly what CLEANUP
        // needs to know (see the header). A client-side `managed && !is_main`
        // fallback would also be true mid-create and on a name git accepts and
        // the plugin refuses, where removing the tree unlocks nothing. The
        // outside flag is the plugin's own refusal table run on cached facts.
        worktree_removable: row.worktree_removable === true,
        worktree_removable_outside: row.worktree_removable_outside === true,
    };
}

/** The row's evidence as the view shape; `share` is null when no line voted. */
function absorption_of(row: BranchRow): IslandAbsorption | null {
    const raw = row.absorption;
    if (!raw) return null;
    if (raw.status !== 'measured') return { status: raw.status };
    return {
        status: 'measured',
        lines: raw.lines,
        present: raw.present,
        share: raw.lines > 0 ? raw.present / raw.lines : null,
        missing_files: [...raw.missing_files],
        missing_file_count: raw.missing_file_count,
        absorbed: raw.absorbed,
    };
}

/**
 * The evidence says the base holds this work AND the walk could take it: no
 * tree, or a managed one the plugin cleared and the sweep probed clean. A tree
 * outside the managed root has no evidence-grade remove route (its route
 * re-checks for a PROOF), so such a branch stays with you rather than
 * swelling a band its verb cannot empty.
 */
function absorbed_clears(island: Pick<IslandView, 'absorption' | 'worktree' | 'worktree_removable'>): boolean {
    const evidence = island.absorption;
    if (evidence?.status !== 'measured' || !evidence.absorbed) return false;
    const tree = island.worktree;
    if (!tree) return true;
    return tree.managed && !tree.is_main && !tree.prunable && tree.dirty === false && island.worktree_removable;
}

/** Landed, or wholly contained in a kept branch: either way a delete loses nothing. */
function is_safe(island: Pick<IslandView, 'landed' | 'contained_in'>): boolean {
    return island.landed || island.contained_in !== null;
}

/**
 * Nothing checked out stands in CLEANUP's way: no tree, a stale record the
 * prune drops, a MANAGED tree the plugin cleared and the sweep probed clean
 * (`dirty === null` is unknown, never clean), or a tree outside the managed
 * root the plugin cleared on its own refusal table. Never the main checkout.
 */
function worktree_clears(island: Pick<IslandView, 'worktree' | 'worktree_removable' | 'worktree_removable_outside'>): boolean {
    const tree = island.worktree;
    if (!tree || tree.prunable) return true;
    if (tree.is_main) return false;
    if (tree.managed) return island.worktree_removable && tree.dirty === false;
    return island.worktree_removable_outside;
}

/**
 * The triage (`harbor-types.ts::HarborDisposition`), judged once per island
 * and read by everything else — the header owns why.
 *
 * IN USE outranks the rest because touching the branch would disturb whoever
 * is there: an agent on the island, a create mid-ladder, or any process whose
 * cwd is inside the checkout (a `zsh` left open counts — `occupied_by`).
 * CLEAN needs all three of: the work is safe (landed, or contained), no PR is
 * still open, and nothing checked out is in the way (`worktree_clears`).
 */
export function disposition_of(
    island: Pick<
        IslandView,
        | 'is_base'
        | 'agents'
        | 'create'
        | 'worktree'
        | 'landed'
        | 'contained_in'
        | 'pr'
        | 'absorption'
        | 'worktree_removable'
        | 'worktree_removable_outside'
    >
): HarborDisposition {
    if (island.is_base) return 'main';
    if (island.agents.length > 0 || island.create?.status === 'creating' || (island.worktree?.occupied_by?.length ?? 0) > 0)
        return 'in_use';
    if (island.pr?.state === 'open') return 'needs_you';
    if (!is_safe(island)) return absorbed_clears(island) ? 'absorbed' : 'needs_you';
    return worktree_clears(island) ? 'clean' : 'needs_you';
}

/** State is geometry, and the state is the triage (`harbor-types.ts::IslandKind`).
 *  The base branch is never an atoll — an atoll is the set CLEANUP takes. */
export function island_kind(island: Pick<IslandView, 'is_base' | 'worktree' | 'disposition'>): IslandKind {
    if (island.is_base && island.worktree?.is_main === true) return 'main';
    return island.disposition === 'clean' ? 'atoll' : 'island';
}

// ── the verdict ─────────────────────────────────────────────────────────────

interface Verdict {
    text: string;
    kind: VerdictKind;
    /** The sentence already counts the commits the base lacks — `delta_line` drops its ↑. */
    counts_commits: boolean;
    /** The PR the sentence names — `delta_line` drops that PR's term. */
    names_pr: number | null;
}

type VerdictFacts = TriageFacts & Pick<IslandView, 'disposition'>;

/** The commits a `-D` would lose: the ledger's count, or — from a plugin with
 *  no patch-id tier — the unlanded `ahead`, merges and all. Zero while unknown. */
function missing_commits(island: VerdictFacts): number {
    if (island.ledger) return island.ledger.missing;
    if (is_safe(island) || island.content === 'pending') return 0;
    return island.ahead !== null && island.ahead > 0 ? island.ahead : 0;
}

/**
 * ` · likely #71` — only when EVERY missing commit carries a hint. A ledger
 * lists at most six, so past that some missing commit is unlisted and the
 * claim cannot be made; one hint among several unknowns would read as an
 * answer it is not.
 */
function hint_suffix(ledger: IslandLedger): string {
    const missing = ledger.commits.filter((commit) => !commit.found);
    if (missing.length !== ledger.missing || missing.some((commit) => commit.hint_pr === null)) return '';
    const prs = [...new Set(missing.map((commit) => commit.hint_pr as number))];
    return ` · likely ${prs.map((pr) => `#${pr}`).join(', ')}`;
}

function landed_verdict(landing: IslandLanding, base: string): Verdict {
    const head = `IN ${base.toUpperCase()}`;
    const as_pr = landing.pr !== null ? ` as #${landing.pr}` : '';
    const text =
        landing.how === 'ancestor'
            ? head
            : landing.how === 'pr'
              ? `${head} · squash-merged${as_pr}`
              : landing.how === 'squash'
                ? `${head} · squashed into ${base}${as_pr}`
                : `${head} · every commit is on ${base}`;
    return { text, kind: 'landed', counts_commits: false, names_pr: landing.how === 'pr' || landing.how === 'squash' ? landing.pr : null };
}

/**
 * Why a branch that is not in use cannot go yet, first rung that applies —
 * or null when nothing stands in the way. The rung order is the reading
 * order: what you would LOSE (an open PR, commits the base lacks, uncommitted
 * files) before what is merely not known yet, and a tree nothing can remove
 * last.
 */
function blocker_of(island: VerdictFacts, base: string): Verdict | null {
    const BASE = base.toUpperCase();
    const missing = missing_commits(island);
    const open = island.pr?.state === 'open' ? island.pr : null;
    if (open) {
        // DRAFT rather than OPEN when it is one: the sentence names the PR, so
        // `delta_line` drops the `PR #n draft` term that would otherwise say it.
        return {
            text: `${open.draft ? 'DRAFT' : 'OPEN'} PR #${open.number}${missing > 0 ? ` · ${plural(missing, 'COMMIT', 'COMMITS')}` : ''}`,
            kind: 'open_pr',
            counts_commits: missing > 0,
            names_pr: open.number,
        };
    }
    if (missing > 0) {
        const ledger = island.ledger;
        const text = ledger
            ? `${missing} OF ${plural(ledger.found + ledger.missing, 'COMMIT', 'COMMITS')} NOT IN ${BASE}${hint_suffix(ledger)}`
            : `${plural(missing, 'COMMIT', 'COMMITS')} NOT IN ${BASE}`;
        return { text, kind: 'commits', counts_commits: true, names_pr: null };
    }
    const tree = island.worktree;
    if (tree?.dirty === true) return { text: 'UNCOMMITTED CHANGES', kind: 'dirty', counts_commits: false, names_pr: null };
    const safe = is_safe(island);
    if (!safe && island.content === 'pending') return { text: 'CHECKING…', kind: 'checking', counts_commits: false, names_pr: null };
    if (!safe && island.merged === null) return { text: 'MERGE STATE UNKNOWN', kind: 'unknown', counts_commits: false, names_pr: null };
    if (!safe) return { text: `NOT PROVEN IN ${BASE}`, kind: 'unproven', counts_commits: false, names_pr: null };
    if (tree && !worktree_clears(island)) {
        // Unprobed is not clean — but it is not "held" either; the sweep simply has not reached it.
        if (tree.dirty === null) return { text: 'CHECKING…', kind: 'checking', counts_commits: false, names_pr: null };
        return { text: `HELD BY ${tree.path_label}`, kind: 'held', counts_commits: false, names_pr: null };
    }
    return null;
}

/** `97%` — floored, so a share just short of the whole never reads as `100%`. */
function share_text(evidence: IslandAbsorption | null): string {
    if (evidence?.status !== 'measured' || evidence.share === null) return '?%';
    return `${Math.floor(evidence.share * 100)}%`;
}

/**
 * The evidence, in words, for the selected block and the callout — on every
 * measured row, absorbed or not, because a branch the evidence does NOT
 * clear is exactly where a reader wants the number (`90% of 18,196 lines in
 * main · 1 file main never had: docs/…`). An absorbed row's share is already
 * its verdict, so its line says only what the verdict did not.
 */
function absorption_line(evidence: IslandAbsorption | null, base: string, absorbed_verdict: boolean): string | null {
    if (!evidence) return null;
    if (evidence.status === 'pending') return 'measuring content…';
    if (evidence.status === 'too_big') return 'too big to measure by content';
    const lines = `${evidence.lines.toLocaleString('en-US')} ${evidence.lines === 1 ? 'line' : 'lines'}`;
    if (absorbed_verdict) return `measured over ${lines} · every file it added is in ${base}`;
    const parts = [evidence.lines > 0 ? `${share_text(evidence)} of ${lines} in ${base}` : 'no line to measure'];
    if (evidence.missing_file_count > 0) {
        const named = evidence.missing_files.join(', ');
        const more = evidence.missing_file_count - evidence.missing_files.length;
        parts.push(`${plural(evidence.missing_file_count, 'file', 'files')} ${base} never had: ${named}${more > 0 ? ` +${more}` : ''}`);
    }
    return parts.join(' · ');
}

/** The verdict ladder — the header owns why one sentence per branch. MAIN's
 *  sentence is its readout, which only the row carries (`build_island`). */
function verdict_of(island: VerdictFacts, base: string): Verdict {
    const quiet = { counts_commits: false, names_pr: null };
    switch (island.disposition) {
        case 'main':
            return { text: '', kind: 'main', ...quiet };
        case 'in_use': {
            if (island.create?.status === 'creating') return { text: 'CREATING…', kind: 'creating', ...quiet };
            const agents = island.agents.length;
            if (agents > 0) {
                return { text: agents === 1 ? 'IN USE · agent working' : `IN USE · ${agents} agents working`, kind: 'agent', ...quiet };
            }
            const who = island.worktree?.occupied_by?.[0] ?? 'a process';
            return { text: `IN USE · ${who} open in it`, kind: 'occupied', ...quiet };
        }
        case 'clean':
            if (island.landing) return landed_verdict(island.landing, base);
            return { text: `SAFE · every commit is also on ${island.contained_in ?? '?'}`, kind: 'contained', ...quiet };
        case 'absorbed':
            return {
                text: `IN ${base.toUpperCase()} BY CONTENT · ${share_text(island.absorption)} OF ITS LINES`,
                kind: 'absorbed',
                ...quiet,
            };
        default:
            return blocker_of(island, base) ?? { text: `NOT PROVEN IN ${base.toUpperCase()}`, kind: 'unproven', ...quiet };
    }
}

/**
 * The plain-words read of one island — the panel row's readout, the first
 * line of the selected block and of the hover callout. Pure over the
 * island's own fields, so a test (or a hand-built island) can ask it
 * directly. `base` names the branch the work is measured against.
 */
export function verdict_line(island: VerdictFacts, base = 'main'): string {
    return verdict_of(island, base).text;
}

function upstream_note(row: BranchRow, pr_remote: string): IslandView['upstream_note'] {
    const upstream = row.upstream;
    if (!upstream) return null;
    if (upstream.gone) return 'gone';
    if (upstream.remote !== pr_remote) return 'wrong_forge';
    if (upstream.kind === 'base') return 'tracks_base';
    return null;
}

function pr_note(row: BranchRow, state: HarborState): IslandView['pr_note'] {
    if (row.pr) return null;
    return state.pr_index.fetched_at === null ? 'unknown' : 'none';
}

function pr_text(row: BranchRow): string | null {
    if (!row.pr) return null;
    const word = row.pr.state === 'open' && row.pr.draft ? 'draft' : row.pr.state;
    return `PR #${row.pr.number} ${word}`;
}

function create_text(row: BranchRow): string | null {
    if (row.create_status === 'creating') {
        const found = CREATE_STEPS.indexOf(row.create_step as (typeof CREATE_STEPS)[number]);
        return `CREATING ${found >= 0 ? found + 1 : 1}/${CREATE_STEPS.length}`;
    }
    if (row.create_status === 'error') return 'CREATE ERROR';
    return null;
}

/**
 * The map's one line (the header owns the rule): the verdict on an island
 * that is in use or needs you, nothing on a clean one, plus the two jobs that
 * narrate themselves — a PR being opened, a create's step or failure.
 *
 * Never `↓B` on a branch, never the repo name. The base island is the
 * exception that proves the rule: ITS `↓N behind origin/main` is the one
 * behind count that changes what every other verdict means, so it prints.
 */
export function readout_for(row: BranchRow, state: HarborState, agents: IslandAgent[] = []): string {
    const facts = triage_facts(row, agents);
    const disposition = disposition_of(facts);
    return readout_of(row, state, disposition, verdict_of({ ...facts, disposition }, state.base));
}

function readout_of(row: BranchRow, state: HarborState, disposition: HarborDisposition, verdict: Verdict): string {
    const parts: string[] = [];
    if (row.is_base) {
        const upstream = row.upstream;
        if (upstream && upstream.behind > 0) parts.push(`↓${upstream.behind} behind ${upstream.ref}`);
        if (upstream && upstream.ahead > 0) parts.push(`↑${upstream.ahead} unpushed`);
        if (row.worktree?.dirty === true) parts.push('dirty');
        if (state.stash_count > 0) parts.push(`stash ×${state.stash_count}`);
        return parts.join(' · ');
    }
    if (disposition !== 'clean') {
        // A create names its step on the map; the panel's meter does it there.
        parts.push(verdict.kind === 'creating' ? (create_text(row) ?? verdict.text) : verdict.text);
    }
    if (row.pr_job?.status === 'opening') parts.push('PR opening');
    else if (row.pr_job?.status === 'error') parts.push('PR error');
    if (row.create_status === 'error') parts.push('CREATE ERROR');
    return parts.join(' · ');
}

function truncate(text: string, max: number): string {
    return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

/**
 * The checkout's STATE, not its address.
 *
 * The path used to lead this line and no longer does: it has one owner now,
 * `IslandView.worktree.path_label`, which the panel draws as a copyable row
 * (the ⧉ beside it is how you get the path into a shell). It was already
 * printed twice on a held island — here and inside `delete_reason`'s
 * `checked out at …` — and a third copy in the panel would have been the
 * second-telling test failing outright. The
 * refusal keeps its copy, because a refusal has to name the tree it is about.
 */
function worktree_line(row: BranchRow): string {
    const worktree = row.worktree;
    if (!worktree) return 'no worktree';
    const parts: string[] = [];
    if (worktree.is_main) parts.push('main checkout');
    else parts.push(worktree.managed ? 'managed' : 'not ours');
    if (worktree.dirty === true) parts.push('dirty');
    else if (worktree.dirty === false) parts.push('clean');
    else parts.push('dirty?');
    if (worktree.prunable) parts.push('prunable');
    if (worktree.locked) parts.push('locked');
    return parts.join(' · ');
}

/**
 * The head line's numbers, WORDED — `↑3 ahead · ↓12 behind main`.
 *
 * `↑`/`↓` alone were ambiguous because the same glyphs appear on the upstream
 * line measured against the branch's OWN remote. So each number says what it
 * is measured against: `↑A` is commits this branch has that `base` lacks,
 * `↓B` is commits `base` has that this branch lacks. Zero terms are omitted
 * (the house rule); both zero is `even with main`. `merged` is not printed —
 * it is exactly `↑0`, and the ✓ already says it (the second
 * telling).
 */
export function base_delta_text(ahead: number, behind: number, base: string): string {
    if (ahead > 0 && behind > 0) return `↑${ahead} ahead · ↓${behind} behind ${base}`;
    if (ahead > 0) return `↑${ahead} ahead of ${base}`;
    if (behind > 0) return `↓${behind} behind ${base}`;
    return `even with ${base}`;
}

/**
 * `origin/feat · ↑2 unpushed · ↓4 to pull` — the same two glyphs, against the
 * branch's own upstream, so the WORDS differ from `base_delta_text`'s on
 * purpose: unpushed/to pull is what those numbers mean here.
 */
export function upstream_delta_text(ahead: number, behind: number): string | null {
    const parts: string[] = [];
    if (ahead > 0) parts.push(`↑${ahead} unpushed`);
    if (behind > 0) parts.push(`↓${behind} to pull`);
    return parts.length > 0 ? parts.join(' · ') : null;
}

function upstream_line(row: BranchRow, state: HarborState): string {
    const upstream = row.upstream;
    if (!upstream) return 'no upstream';
    const parts = [upstream.ref];
    const delta = upstream_delta_text(upstream.ahead, upstream.behind);
    if (upstream.gone) parts.push('gone');
    else if (delta) parts.push(delta);
    else parts.push('in sync');
    if (upstream.remote !== state.pr_remote) parts.push(`not on ${state.pr_remote}`);
    else if (upstream.kind === 'base') parts.push(`tracks ${state.base}`);
    return parts.join(' · ');
}

function delete_line(row: BranchRow, agents: readonly IslandAgent[], facts: TriageFacts, base: string): string {
    if (row.delete_verdict === 'refused') return `delete: refused — ${row.delete_reason ?? 'refused'}`;
    if (agents.length > 0) {
        return `delete: held — ${agents.length === 1 ? 'an agent is' : `${agents.length} agents are`} working here`;
    }
    if (row.delete_verdict === 'needs_force') {
        const missing = facts.ledger?.missing ?? row.ahead;
        return `delete: -D · ${missing ?? '?'} not in ${base}`;
    }
    // `-D` without the alarm: the plugin proved what git's `-d` cannot see.
    if (facts.contained_in !== null || (facts.landing !== null && facts.landing.how !== 'ancestor')) {
        return 'delete: -D · nothing lost';
    }
    return 'delete: -d';
}

/**
 * The numbers the verdict did not already say: `↑A ahead · ↓B behind main ·
 * PR #n merged`, each term dropped where the verdict is its first telling —
 * a safe branch's ↑ commits are copies of what shipped, a verdict that counts
 * the commits main lacks has counted them, and the PR it names is named.
 * Null when nothing is left to say.
 */
function delta_line(row: BranchRow, base: string, verdict: Verdict, facts: TriageFacts): string | null {
    const parts: string[] = [];
    if (row.ahead === null || row.behind === null) {
        if (verdict.kind !== 'unknown') parts.push(`ahead/behind ${base} unknown`);
    } else {
        const ahead = is_safe(facts) || verdict.counts_commits ? 0 : row.ahead;
        if (ahead > 0 || row.behind > 0) parts.push(base_delta_text(ahead, row.behind, base));
        else if (row.ahead === 0) parts.push(`even with ${base}`);
    }
    const pr = pr_text(row);
    if (pr && row.pr?.number !== verdict.names_pr) parts.push(pr);
    return parts.length > 0 ? parts.join(' · ') : null;
}

/**
 * The precise read, one string per line, for the callout (which takes the
 * first few) and the panel (which takes them all): the verdict, then the rest.
 * Agent ages are deliberately NOT here — they tick every second and these
 * lines feed the change signature.
 */
export function lines_for(row: BranchRow, state: HarborState, agents: IslandAgent[]): string[] {
    const facts = triage_facts(row, agents);
    const disposition = disposition_of(facts);
    return lines_of(row, state, agents, facts, verdict_of({ ...facts, disposition }, state.base));
}

function lines_of(row: BranchRow, state: HarborState, agents: readonly IslandAgent[], facts: TriageFacts, verdict: Verdict): string[] {
    const lines: string[] = [];
    if (row.is_base) {
        const upstream = row.upstream;
        const head: string[] = [];
        if (!upstream) head.push('no upstream');
        else if (upstream.behind === 0 && upstream.ahead === 0) head.push(`in sync with ${upstream.ref}`);
        else {
            if (upstream.behind > 0) head.push(`↓${upstream.behind} behind ${upstream.ref}`);
            if (upstream.ahead > 0) head.push(`↑${upstream.ahead} unpushed`);
        }
        if (state.stash_count > 0) head.push(`stash ×${state.stash_count}`);
        lines.push(head.join(' · '));
    } else {
        lines.push(verdict.text);
        const delta = delta_line(row, state.base, verdict, facts);
        if (delta) lines.push(delta);
        const evidence = absorption_line(facts.absorption, state.base, verdict.kind === 'absorbed');
        if (evidence) lines.push(evidence);
    }
    lines.push(worktree_line(row));
    if (!row.is_base) lines.push(upstream_line(row, state));
    lines.push([row.sha, row.author, truncate(row.subject, SUBJECT_MAX)].filter(Boolean).join(' · '));
    if (agents.length > 0) {
        lines.push(agents.map((agent) => `${agent.label} · ${agent.state}`).join(' / '));
    }
    lines.push(delete_line(row, agents, facts, state.base));
    return lines;
}

function attach_session_for(row: BranchRow, agents: readonly IslandAgent[]): string | null {
    const named = agents.find((agent) => agent.source === 'tmux' && agent.session === row.session);
    if (named) return named.session;
    return agents.find((agent) => agent.source === 'tmux')?.session ?? null;
}

/**
 * The rank ladder, read off the triage: what is in use, then what needs you,
 * nearest MAIN; the clean set last, which is also the set a surface withholds
 * first when it runs out of room.
 */
const SORT_RANK: Readonly<Record<HarborDisposition, number>> = {
    main: 0,
    in_use: 1,
    needs_you: 2,
    absorbed: 3,
    clean: 4,
};

function build_island(row: BranchRow, state: HarborState, agents: IslandAgent[], now_s: number): IslandView {
    const facts = triage_facts(row, agents);
    const disposition = disposition_of(facts);
    const verdict = verdict_of({ ...facts, disposition }, state.base);
    const readout = readout_of(row, state, disposition, verdict);
    return {
        ...facts,
        key: `branch:${row.branch}`,
        branch: row.branch,
        kind: island_kind({ is_base: row.is_base, worktree: facts.worktree, disposition }),
        disposition,
        // MAIN's sentence is its readout — the upstream and stash only the row carries.
        verdict: row.is_base ? readout : verdict.text,
        verdict_kind: verdict.kind,
        nameplate: row.branch,
        readout,
        lines: lines_of(row, state, agents, facts, verdict),
        marker_state: marker_state(agents),
        attach_session: attach_session_for(row, agents),
        behind: row.behind,
        upstream_note: upstream_note(row, state.pr_remote),
        pr_note: pr_note(row, state),
        delete_verdict: row.delete_verdict,
        delete_reason: row.delete_reason,
        can_arm_delete: row.delete_verdict !== 'refused' && agents.length === 0,
        last_commit_age_days: Math.max(0, Math.floor((now_s - row.committed_at) / SECONDS_PER_DAY)),
        // The base is never "needs you": its checkout is where the rack lives
        // and is never clean, so a beacon there would be permanent — the repeat
        // test, in time. `disposition_of` answers `main` for it first.
        work: disposition === 'needs_you',
        merged_mark: is_safe(facts) && !row.is_base,
        sort_rank: SORT_RANK[disposition],
        brief: brief_of(row),
        adopted: adopted_of(row),
    };
}

/** The row's adopt anchor as the view shape. `unpreserved` is deliberately
 *  null here: answering it costs a whole-tree snapshot, so only the PULLED
 *  changes fold computes it (`harbor_changes()`), and null means unknown. */
function adopted_of(row: BranchRow): IslandAdopted | null {
    const adopted = row.adopted;
    if (!adopted) return null;
    return { at: adopted.at, files: [...adopted.files], ref: adopted.ref, unpreserved: null };
}

/** The row's brief as the view shape — a re-projection like `pr`, null when absent. */
function brief_of(row: BranchRow): IslandBrief | null {
    const brief = row.brief;
    if (!brief) return null;
    return { what: brief.what, next: [...brief.next], model: brief.model, at: brief.at, stale: brief.stale };
}

// ── the view ────────────────────────────────────────────────────────────────

function compare_islands(a: IslandView, b: IslandView): number {
    const delta = a.sort_rank - b.sort_rank;
    return delta !== 0 ? delta : a.branch.localeCompare(b.branch);
}

function plural(count: number, one: string, many: string): string {
    return `${count} ${count === 1 ? one : many}`;
}

/**
 * The NOT TOUCHED list's group heads, keyed by the verdict's rung — the same
 * words the rows already print, so the plan and the band agree on why. A
 * clean rung never reaches this table except through `plan_from_parts`'s own
 * belts, which name their reasons themselves.
 */
function untouched_reason(kind: VerdictKind, base: string): string {
    switch (kind) {
        case 'creating':
        case 'agent':
        case 'occupied':
            return 'in use';
        case 'open_pr':
            return 'open PR';
        case 'commits':
            return `commits not in ${base}`;
        case 'dirty':
            return 'uncommitted changes';
        case 'checking':
            return 'checking';
        case 'unknown':
            return 'merge state unknown';
        case 'held':
            return 'held by a worktree CLEANUP cannot remove';
        case 'absorbed':
            return `in ${base} by content only — DELETE ABSORBED takes it`;
        default:
            return `not proven in ${base}`;
    }
}

/**
 * The CLEANUP partition — the header owns the rules. One pass over the
 * triage: every island that is not CLEAN is refused under its verdict's rung,
 * and every clean one lands in exactly one of `remove_worktrees`,
 * `remove_outside` (then its branch is deleted), `delete_branches`, or a
 * refusal its own belt names. `steps` is the walk order the service runs:
 * managed removes → outside removes → deletes (the freed branches first) →
 * ONE prune.
 */
/** An empty plan in CLEANUP's shape — both bulk walks (CLEANUP, DELETE ABSORBED) fill one. */
function empty_plan(prunable: readonly string[] = []): CleanupPlan {
    return { delete_branches: [], remove_worktrees: [], remove_outside: [], prune: [...prunable], refused: [], steps: [] };
}

/** The NOT TOUCHED writer for one island: `reason` is the class, `detail` its own line. */
function refuser(plan: CleanupPlan, island: IslandView): (reason: string, detail: string | null) => void {
    return (reason, detail) => {
        const refusal: PlanRefusal = { branch: island.branch, reason };
        if (detail) refusal.detail = detail;
        plan.refused.push(refusal);
    };
}

function plan_from_parts(islands: readonly IslandView[], prunable: readonly string[], base: string): CleanupPlan {
    const plan = empty_plan(prunable);
    for (const island of islands) {
        const refuse = refuser(plan, island);
        if (island.is_base) {
            refuse(island.delete_reason ?? 'base branch', null);
            continue;
        }
        if (island.disposition !== 'clean') {
            refuse(untouched_reason(island.verdict_kind, base), island.verdict);
            continue;
        }
        // Clean. Every check below is a belt over the triage (the security
        // rule's redundant check): each one re-reads what `disposition_of`
        // already judged, so a contradiction refuses rather than deletes.
        const tree = island.worktree;
        if (island.agents.length > 0 || island.create !== null) {
            refuse('in use', island.verdict);
        } else if (tree && tree.prunable) {
            // Only a stale record holds it; this walk's last step drops the
            // record, and the next CLEANUP takes the branch.
            refuse('held by a stale worktree record — the next CLEANUP takes it', island.delete_reason);
        } else if (tree) {
            if (tree.is_main) {
                refuse('held by the main checkout', island.delete_reason);
            } else if (tree.managed && island.worktree_removable && tree.dirty === false && island.delete_verdict === 'refused') {
                plan.remove_worktrees.push(island.branch);
            } else if (!tree.managed && island.worktree_removable_outside) {
                plan.remove_outside.push({ branch: island.branch, path_label: tree.path_label });
            } else {
                refuse('held by a worktree CLEANUP cannot remove', island.delete_reason);
            }
        } else if (island.delete_verdict === 'refused') {
            refuse(island.delete_reason ?? 'refused', null);
        } else if (island.delete_verdict === 'needs_force') {
            // A safe branch the route would still want `-D` for: one at a time
            // from the island, never in bulk.
            refuse('needs -D — delete it from the island', island.delete_reason);
        } else {
            plan.delete_branches.push(island.branch);
        }
    }
    const steps: CleanupStep[] = plan.steps;
    for (const branch of plan.remove_worktrees) {
        steps.push({ kind: 'remove_worktree', branch, label: `remove worktree ${branch}` });
    }
    for (const { branch, path_label } of plan.remove_outside) {
        steps.push({ kind: 'remove_outside', branch, label: `remove ${path_label}` });
    }
    const freed = [...plan.remove_worktrees, ...plan.remove_outside.map((entry) => entry.branch)];
    for (const branch of [...freed, ...plan.delete_branches]) {
        steps.push({ kind: 'delete_branch', branch, label: `delete ${branch}` });
    }
    if (plan.prune.length > 0) {
        steps.push({ kind: 'prune', branch: null, label: `prune ${plural(plan.prune.length, 'record', 'records')}` });
    }
    return plan;
}

/**
 * The remote-only tier's view rows, newest commit first.
 *
 * `readout` follows the map's rule, not the panel's: signal only. The remote
 * base is the reference point, so `↓N behind` is the number that varies and
 * `↑N` is the one that means "not landed" — the inverse emphasis of an
 * island's readout, where being behind main is wallpaper. `merged === true`
 * prints nothing at all: it is true of nearly every row here (31 of 31 on the
 * machine this was written on), which makes it the section's premise rather
 * than a per-row fact.
 */
export function remote_branch_views(rows: readonly RemoteBranchRow[], now_s: number): RemoteBranchView[] {
    // Sorted on the ROW's full-precision stamp, not the view's whole-day age,
    // and tie-broken on `ref` so the signature is stable across polls.
    const ordered = [...rows].sort((a, b) => b.committed_at - a.committed_at || a.ref.localeCompare(b.ref));
    return ordered.map((row) => {
        const landed = landed_of(row);
        const parts: string[] = [];
        if (row.ahead !== null && row.ahead > 0 && !landed) parts.push(`↑${row.ahead} UNLANDED`);
        if (row.merged === null) parts.push('merge state unknown');
        if (row.behind !== null && row.behind > 0) parts.push(`↓${row.behind} behind`);
        if (row.pr) parts.push(`PR #${row.pr.number} ${row.pr.state}`);
        return {
            key: `remote:${row.ref}`,
            ref: row.ref,
            remote: row.remote,
            branch: row.branch,
            author: row.author,
            subject: row.subject,
            readout: parts.join(' · '),
            ahead: row.ahead,
            behind: row.behind,
            merged: row.merged,
            landed,
            pr: row.pr ? { number: row.pr.number, state: row.pr.state, url: row.pr.url, draft: row.pr.draft } : null,
            last_commit_age_days: Math.max(0, Math.floor((now_s - row.committed_at) / SECONDS_PER_DAY)),
            scuttle_verdict: row.scuttle_verdict,
            scuttle_reason: row.scuttle_reason,
        };
    });
}

/**
 * `7 NEED YOU · 2 IN USE · 62 CLEAN` — the triage, the panel's one head line
 * and its collapsed header. Zero terms omitted, in reading order: what needs
 * you first. A harbor with no side branch at all says how many it does have
 * (`1 BRANCH`) rather than nothing.
 */
function summary_for(counts: HarborCounts): string {
    const terms = triage_terms(counts);
    return terms.length > 0 ? terms.map((term) => term.text).join(' · ') : plural(counts.branches, 'BRANCH', 'BRANCHES');
}

export interface TriageTerm {
    id: Exclude<HarborDisposition, 'main'>;
    /** `7 NEED YOU` */
    text: string;
}

/** The bands' names — the summary's terms and the panel's band heads say the same words. */
export const TRIAGE_LABELS: Readonly<Record<TriageTerm['id'], string>> = {
    needs_you: 'NEED YOU',
    absorbed: 'ABSORBED',
    in_use: 'IN USE',
    clean: 'CLEAN',
};

/** The summary's terms, one per non-empty band, in reading order — the panel
 *  styles NEED YOU on its own, so it takes them apart here rather than
 *  re-parsing the string. */
export function triage_terms(
    counts: Pick<HarborCounts, 'needs_you' | 'in_use' | 'clean'> & Partial<Pick<HarborCounts, 'absorbed'>>
): TriageTerm[] {
    const order: TriageTerm['id'][] = ['needs_you', 'absorbed', 'in_use', 'clean'];
    return order.filter((id) => (counts[id] ?? 0) > 0).map((id) => ({ id, text: `${counts[id]} ${TRIAGE_LABELS[id]}` }));
}

/** `72 BRANCHES · 40 WORKTREES · 5 AGENTS · 4 REMOTE-ONLY · +8 NOT SHOWN` —
 *  the sizing totals, demoted to the summary's `title`: they size the harbor
 *  and decide nothing. The head noun always, every other term only when
 *  non-zero, the overflow last. */
function summary_title_for(counts: HarborCounts, overflow: number): string {
    const parts = [plural(counts.branches, 'BRANCH', 'BRANCHES')];
    if (counts.worktrees > 0) parts.push(plural(counts.worktrees, 'WORKTREE', 'WORKTREES'));
    if (counts.agents > 0) parts.push(plural(counts.agents, 'AGENT', 'AGENTS'));
    if (counts.remote_only > 0) parts.push(`${counts.remote_only} REMOTE-ONLY`);
    if (overflow > 0) parts.push(`+${overflow} NOT SHOWN`);
    return parts.join(' · ');
}

/**
 * `unreachable` when there is no document at all (the bridge is down, or no
 * plugin answered — either way there is nothing to draw from); `warming` is
 * the cold cache; `error` is git refusing the repo (`git_ok === false`, with
 * `git_error` saying why) — never an empty harbor.
 */
function status_for(state: HarborState | null): HarborView['status'] {
    if (!state) return 'unreachable';
    if (state.status === 'warming') return 'warming';
    if (state.git_ok === false) return 'error';
    return 'ready';
}

function fetch_view_for(state: HarborState | null): HarborFetchView {
    const step = fetch_step_view(state?.fetch ?? null);
    return {
        running: step !== null,
        step_index: step?.step_index ?? 0,
        step_total: FETCH_STEPS.length,
        label: step?.label ?? null,
        error: state?.fetch.error ?? null,
        at: state?.fetch.at ?? null,
    };
}

/**
 * The BRIEF ALL button and its meter. `targets` is what the button would
 * make — every non-base island with no brief or a stale one — so the label
 * can say `BRIEF ALL · 8` and the armed form `CONFIRM · ~$0.04?` before a
 * cent is spent.
 */
function brief_view_for(state: HarborState | null, islands: readonly IslandView[]): HarborBriefView {
    const job = state?.brief ?? null;
    const running = job?.status === 'running';
    const targets = islands.filter((island) => !island.is_base && (!island.brief || island.brief.stale)).length;
    return {
        running,
        label: running && job?.step ? job.step.toUpperCase() : null,
        done: job?.done ?? 0,
        total: job?.total ?? 0,
        cost_usd: job?.cost_usd ?? 0,
        note: job?.note ?? null,
        error: job?.error ?? null,
        at: job?.at ?? null,
        targets,
        estimate_usd: Math.round(targets * BRIEF_ESTIMATE_USD * 100) / 100,
        model: job?.model ?? 'haiku',
        count: job?.count ?? 0,
    };
}

/**
 * Stable text for change detection. Same islands in any input order → the
 * same string, because the view is sorted before it gets here. Excludes what
 * ticks on its own (agent ages, commit age in days) so a poll that changed
 * nothing rebuilds nothing.
 */
export function harbor_signature(view: Omit<HarborView, 'signature'>): string {
    return JSON.stringify({
        r: view.reachable,
        s: view.status,
        e: view.error,
        b: view.base,
        sum: view.summary,
        sumt: view.summary_title,
        o: view.overflow,
        p: view.prunable,
        f: view.fetch,
        // Not `at` — the panel derives the age on a tick (`fetch_view_for`'s rule).
        br: [
            view.brief.running,
            view.brief.label,
            view.brief.done,
            view.brief.total,
            view.brief.cost_usd,
            view.brief.note,
            view.brief.error,
            view.brief.targets,
        ],
        bb: view.base_behind_remote,
        st: view.stash_count,
        pa: view.pr_index_age_label,
        pi: [view.pr_index.at, view.pr_index.stale, view.pr_index.refreshing, view.pr_index.truncated, view.pr_index.error],
        re: view.remote_error,
        // Not `last_commit_age_days` — it ticks on its own, like an island's.
        // `scuttle_verdict` is IN here: a bridge restart flips every row from
        // the defaulted `'refused'` to a real answer while key, readout and
        // subject all stay put, and without it the verb would stay hidden
        // until something unrelated changed.
        rb: view.remote_branches.map((row) => [row.key, row.readout, row.subject, row.scuttle_verdict, row.scuttle_reason]),
        ar: view.archived.map((tip) => [tip.key, tip.oid, tip.subject]),
        i: view.islands.map((island) => [
            island.key,
            island.kind,
            island.disposition,
            island.verdict,
            island.readout,
            island.lines,
            // The ledger draws its own rows in the panel; nothing above carries them.
            island.ledger,
            island.absorption,
            island.worktree_removable_outside,
            island.marker_state,
            island.agents.map((agent) => [agent.label, agent.state, agent.source, agent.session]),
            island.attach_session,
            island.delete_verdict,
            island.delete_reason,
            island.can_arm_delete,
            island.worktree_removable,
            island.create,
            island.sort_rank,
            island.work,
            island.merged_mark,
            island.upstream_note,
            island.pr_note,
            // `at` is excluded for the same reason agent ages are (line note).
            island.brief ? [island.brief.what, island.brief.next, island.brief.stale] : null,
        ]),
    });
}

/**
 * The join. `state` null = no document (unreachable, zero islands);
 * `agents` null = the coordinator plugin is absent (tmux is the only source).
 * `max_islands` arrives as an argument, never as a flag import — this module
 * stays flag-free so `node --test` and every caller agree on one value.
 */
export function build_harbor_view(
    state: HarborState | null,
    reachable: boolean,
    sessions: readonly PortSnapshotRow[],
    agents: readonly LiveAgent[] | null,
    now_ms: number,
    max_islands: number
): HarborView {
    const now_s = now_ms / 1000;
    const rows = state?.branches ?? [];
    const joined = state ? join_agents(rows, sessions, agents, now_s) : new Map<string, IslandAgent[]>();
    const islands = state ? rows.map((row) => build_island(row, state, joined.get(row.branch) ?? [], now_s)).sort(compare_islands) : [];
    const main = islands.find((island) => island.kind === 'main') ?? null;
    const others = islands.filter((island) => island.kind !== 'main');
    const cap = Math.max(0, Math.floor(max_islands));
    const shown = others.slice(0, cap);
    const overflow = others.length - shown.length;
    const worktrees = state?.worktrees ?? [];
    const remote_branches = remote_branch_views(state?.remote_branches ?? [], now_s);
    const prunable = worktrees.filter((info) => info.prunable).map((info) => info.path);
    const base = state?.base ?? 'main';
    const plan = plan_from_parts(islands, prunable, base);
    const disposed = (disposition: HarborDisposition): number => islands.filter((island) => island.disposition === disposition).length;
    const counts: HarborCounts = {
        branches: rows.length,
        worktrees: worktrees.length,
        needs_you: disposed('needs_you'),
        in_use: disposed('in_use'),
        absorbed: disposed('absorbed'),
        clean: disposed('clean'),
        deletable: plan.delete_branches.length,
        needs_force: islands.filter((island) => island.delete_verdict === 'needs_force').length,
        agents: islands.reduce((sum, island) => sum + island.agents.length, 0),
        prunable: prunable.length,
        removable_worktrees: plan.remove_worktrees.length,
        removable_outside: plan.remove_outside.length,
        remote_only: remote_branches.length,
        // The plugin's verdict, NOT `merged === true`. The ancestor test alone
        // misses a squash-merge — landed work that is no ancestor of anything —
        // and this count is what SCUTTLE ALL promises to take.
        remote_landed: remote_branches.filter((row) => row.scuttle_verdict === 'clear').length,
    };
    const base_row = rows.find((row) => row.is_base) ?? null;
    const fetched_at = state?.pr_index.fetched_at ?? null;
    const view: Omit<HarborView, 'signature'> = {
        reachable,
        status: status_for(state),
        error: state?.git_error ?? state?.error ?? null,
        base,
        islands,
        remote_branches,
        remote_error: state?.remote_error ?? null,
        archived: archived_views(state?.archived ?? [], now_s),
        main,
        shown,
        overflow,
        detached_count: worktrees.filter((info) => info.detached).length,
        prunable,
        fetch: fetch_view_for(state),
        brief: brief_view_for(state, islands),
        pr_index_age_label: fetched_at === null ? null : age_label(Math.max(0, now_s - fetched_at) / SECONDS_PER_HOUR),
        // Read tolerantly: a test fixture hands in documents written
        // by hand, which never went through `fetch_branches`' defaults.
        pr_index: {
            at: fetched_at,
            stale: state?.pr_index.stale === true,
            refreshing: state?.pr_index.refreshing === true,
            truncated: state?.pr_index.truncated === true,
            error: state?.pr_index.error ?? null,
        },
        base_behind_remote: base_row?.upstream?.behind ?? null,
        stash_count: state?.stash_count ?? 0,
        summary: summary_for(counts),
        summary_title: summary_title_for(counts, overflow),
        counts,
    };
    return { ...view, signature: harbor_signature(view) };
}

/**
 * The POST-LAYOUT view. `build_harbor_view` caps `shown` at `max_islands`;
 * a surface can withhold more (its layout runs out of space), and it then
 * publishes THIS view, never the pre-layout one — `shown` is the promise
 * about what is drawn, and a row for an island nothing draws is a readout,
 * not a control.
 * Withheld keys leave `shown`, the count joins `overflow` (so the summary
 * title's `+N NOT SHOWN` term is the one number the label and the panel agree on),
 * `islands` and `counts` are untouched — a withheld branch is still a branch
 * — and the signature is recomputed so `harbor_signature(v) === v.signature`
 * holds for every view a consumer can be handed. No withheld keys → the same
 * object back.
 */
export function withhold_islands(view: HarborView, withheld_keys: readonly string[]): HarborView {
    if (withheld_keys.length === 0) return view;
    const withheld = new Set(withheld_keys);
    const shown = view.shown.filter((island) => !withheld.has(island.key));
    const overflow = view.overflow + (view.shown.length - shown.length);
    const next = { ...view, shown, overflow, summary_title: summary_title_for(view.counts, overflow) };
    return { ...next, signature: harbor_signature(next) };
}

/**
 * CLEANUP, planned before any dialog:
 * every island partitioned into the worktrees to remove, the branches `-d`
 * will take, what would need `-D` (never forced in bulk), and what is refused
 * with the reason the panel prints — plus the `steps` the service walks. An
 * agent on an island refuses it here even when git would allow it: the one
 * residual case is a live `wt-<slug>` session whose worktree was removed by
 * hand, where deleting the ref is harmless to git and still worth a line.
 */
export function plan_cleanup(view: HarborView): CleanupPlan {
    return plan_from_parts(view.islands, view.prunable, view.base);
}

/**
 * DELETE ABSORBED — the ABSORBED band only, in CLEANUP's shape so the one
 * plan block confirms and walks it: managed worktrees removed, then every
 * branch deleted with `force` (each a `-D` on evidence, which the plugin
 * answers by pinning the tip first — `worktree/archive.py`). The rest of the
 * harbor is not listed: this verb never claimed it. A refusal here is a belt
 * over `absorbed_clears` re-reading what the triage already judged.
 */
export function plan_absorbed(view: HarborView): CleanupPlan {
    const plan = empty_plan();
    for (const island of view.islands) {
        if (island.disposition !== 'absorbed') continue;
        const refuse = refuser(plan, island);
        const tree = island.worktree;
        if (island.is_base) refuse('base branch', null);
        else if (island.agents.length > 0 || island.create !== null) refuse('in use', island.verdict);
        else if (tree) {
            if (tree.managed && !tree.is_main && island.worktree_removable && tree.dirty === false) {
                plan.remove_worktrees.push(island.branch);
            } else {
                refuse('held by a worktree this walk cannot remove', island.delete_reason);
            }
        } else if (island.delete_verdict === 'refused') refuse(island.delete_reason ?? 'refused', null);
        else plan.delete_branches.push(island.branch);
    }
    for (const branch of plan.remove_worktrees) {
        plan.steps.push({ kind: 'remove_worktree', branch, label: `remove worktree ${branch}` });
    }
    for (const branch of [...plan.remove_worktrees, ...plan.delete_branches]) {
        plan.steps.push({ kind: 'delete_branch', branch, force: true, label: `delete ${branch} · tip pinned` });
    }
    return plan;
}

/** The ARCHIVED fold's rows — the plugin's order (newest commit first) kept. */
export function archived_views(tips: readonly ArchivedTip[], now_s: number): ArchivedView[] {
    return tips.map((tip) => ({
        key: `archived:${tip.branch}`,
        branch: tip.branch,
        oid: tip.oid,
        sha: tip.sha,
        subject: tip.subject,
        age_days: tip.committed_at === null ? null : Math.max(0, Math.floor((now_s - tip.committed_at) / SECONDS_PER_DAY)),
    }));
}

/**
 * Why SCUTTLE must not run yet, or null.
 *
 * The one hazard the verdict itself cannot see. Every remote fact the harbor
 * holds — `<remote>/<base>`, each branch's tip — is a LOCAL tracking ref, and
 * it is only as true as the last fetch. Staleness is harmless in one
 * direction (an old base has FEWER commits, so "landed on it" is still landed
 * on today's) and dangerous in the other: a branch PUSHED TO since the last
 * fetch still reads at its old, landed tip, and scuttling it would delete
 * work off a server that nobody here has ever seen.
 *
 * So the verb is gated on a recent fetch rather than trusted. CLEANUP gates
 * itself the same way for the same reason, on `base_behind_remote`; this is
 * that rule for the tier whose every fact is remote.
 */
export function stale_fetch_reason(view: HarborView, now_s: number): string | null {
    const at = view.fetch.at;
    if (at === null) return 'FETCH first — these refs have never been refreshed';
    const age_s = now_s - at;
    if (age_s <= HARBOR_FLAGS.scuttle_fetch_max_age_ms / 1000) return null;
    return `FETCH first — these refs are ${short_age(age_s)} old`;
}

/**
 * `47s` / `12m` / `3h` / `5d` — a SECONDS age, one unit, floored.
 *
 * Lives here because the scuttle gate needs the same string as the
 * panel. One owner rather than a copy: `age_label` (coordinator-logic) takes
 * HOURS and floors a ten-minute fetch to `0h`, so the two are different
 * questions, and a second private copy of this one would be the third.
 */
export function short_age(seconds: number): string {
    const safe = Math.max(0, Math.floor(seconds));
    if (safe < 60) return `${safe}s`;
    if (safe < 3600) return `${Math.floor(safe / 60)}m`;
    if (safe < 86_400) return `${Math.floor(safe / 3600)}h`;
    return `${Math.floor(safe / 86_400)}d`;
}

/** A refused verb, with the `why` the panel puts in its `title`. */
const off = (why: string): HarborActionAvailability => ({ ok: false, why });

/**
 * The gate both availability doors open with: nothing may run against a bridge
 * that did not answer, or a view git has not made `ready`. Null means the view
 * is fit to judge a verb; anything else is the refusal to return as-is.
 */
function view_gate(view: HarborView): HarborActionAvailability | null {
    if (!view.reachable) return off('bridge unreachable');
    if (view.status !== 'ready') return off(view.status === 'error' ? (view.error ?? 'git error') : view.status);
    return null;
}

/**
 * SCUTTLE on ONE remote row. The row is not an island — it has no worktree,
 * no session and no local ref — so it gets its own door rather than a
 * widened `island_action_availability` that would have to keep answering
 * `null` for every island field.
 */
export function remote_action_availability(
    view: HarborView,
    row: RemoteBranchView | null,
    now_s: number = Date.now() / 1000
): HarborActionAvailability {
    const gate = view_gate(view);
    if (gate !== null) return gate;
    if (!row) return off('pick a remote branch');
    if (row.scuttle_verdict !== 'clear') return off(row.scuttle_reason ?? 'refused');
    const stale = stale_fetch_reason(view, now_s);
    if (stale !== null) return off(stale);
    if (view.fetch.running) return off('fetch running');
    return { ok: true };
}

/**
 * SCUTTLE ALL's plan — every remote-only row the plugin ruled `'clear'`.
 *
 * The verdict is READ here, never re-derived. `landed` needs the PR's head and
 * merge stamp to see a squash-merge (`branches.py::landed`), and
 * `RemoteBranchView` deliberately carries neither: a second implementation on
 * this side would be a second answer to the same question, and the two would
 * drift the first time either moved.
 * The route re-runs the plugin's own table on a fresh sweep at click time, so
 * this plan is a promise about the last poll and the click is about now.
 *
 * Refusals are LISTED, not filtered away. A plan that quietly dropped rows
 * would make "SCUTTLE ALL" mean something different from what it says.
 */
export function plan_scuttle(view: HarborView): ScuttlePlan {
    const plan: ScuttlePlan = { scuttle: [], refused: [], steps: [] };
    for (const row of view.remote_branches) {
        if (row.scuttle_verdict === 'clear') {
            plan.scuttle.push({ remote: row.remote, branch: row.branch, ref: row.ref });
        } else {
            plan.refused.push({ branch: row.ref, reason: row.scuttle_reason ?? 'refused' });
        }
    }
    plan.steps = plan.scuttle.map(({ remote, branch, ref }) => ({
        kind: 'scuttle' as const,
        remote,
        branch,
        label: `delete ${ref}`,
    }));
    return plan;
}

/**
 * The N on a CLEANUP button — the one outside the plan and the confirm inside
 * it print this same number. ITEMS, not steps: a removed worktree (managed or
 * outside) is two POSTs but one thing, and the prune is one item whatever it drops. Counted this
 * way it is > 0 exactly when `steps` is non-empty, so the button's number and
 * `island_action_availability(…, 'cleanup')` can never disagree about whether
 * there is anything to do (a stale record alone is `CLEANUP 1`).
 */
export function cleanup_item_count(plan: CleanupPlan): number {
    return plan.remove_worktrees.length + plan.remove_outside.length + plan.delete_branches.length + (plan.prune.length > 0 ? 1 : 0);
}

/**
 * May this verb run, here, now? Hidden-not-disabled is the panel's rule, so
 * `why` is for the `title` of the few that stay visible while off (DELETE on
 * a held branch says why it is held).
 */
export function island_action_availability(
    view: HarborView,
    island: IslandView | null,
    id: HarborActionId,
    now_s: number = Date.now() / 1000
): HarborActionAvailability {
    const gate = view_gate(view);
    if (gate !== null) return gate;

    switch (id) {
        case 'fetch':
            return view.fetch.running ? off('fetch running') : { ok: true };
        case 'sync':
            // The agent runs its own gates (the merge, the pull, CLEANUP's refusals);
            // a second press while it runs focuses the live session.
            return { ok: true };
        case 'cleanup': {
            // Every merged verdict may be stale until the base has pulled.
            if (view.base_behind_remote !== null && view.base_behind_remote > 0) {
                return off(`${view.base} is ↓${view.base_behind_remote} behind its upstream — pull first`);
            }
            return plan_cleanup(view).steps.length > 0 ? { ok: true } : off('nothing to clean up');
        }
        case 'prune':
            // Only records whose directory is already gone (`git worktree
            // prune`): no work can be lost, so no base gate, and one press.
            return view.prunable.length > 0 ? { ok: true } : off('nothing to prune');
        case 'scuttle_all': {
            const stale = stale_fetch_reason(view, now_s);
            if (stale !== null) return off(stale);
            return plan_scuttle(view).steps.length > 0 ? { ok: true } : off('nothing to scuttle');
        }
        case 'scuttle':
            // Per-ROW, and a row is not an island — `remote_action_availability`.
            return off('pick a remote branch');
        case 'delete_absorbed':
            return plan_absorbed(view).steps.length > 0 ? { ok: true } : off('nothing absorbed');
        case 'restore_archived':
        case 'forget_archived':
            // Per archived ROW, resolved by branch against `view.archived`.
            return off('pick an archived tip');
        default:
            break;
    }

    if (!island) return off('select an island');
    const held = island.agents.length === 1 ? 'an agent is working here' : `${island.agents.length} agents are working here`;
    switch (id) {
        case 'worktree':
            if (island.is_base) return off('base branch');
            if (island.create?.status === 'creating') return off('creating');
            if (island.worktree) return off(`checked out at ${island.worktree.path_label}`);
            return { ok: true };
        case 'attach':
            return island.attach_session ? { ok: true } : off('no live session');
        case 'pr':
            if (island.is_base) return off('base branch');
            if (!island.worktree?.managed) return off('managed worktrees only');
            if (island.create?.status === 'creating') return off('creating');
            if (island.pr?.state === 'open') return off(`PR #${island.pr.number} already open`);
            // `landed` too: a squash-landed branch's commits already shipped,
            // and a second PR of them would re-propose merged work.
            if (island.ahead === 0 || island.landed) return off(`nothing ${view.base} lacks`);
            return { ok: true };
        case 'kill_session':
            // Only a tmux session can be killed from here; a Claude process
            // found through /live has no route (the rack has none either).
            if (!island.attach_session) {
                return off(island.agents.length > 0 ? 'no tmux session here — a Claude process outside tmux' : 'no session');
            }
            return { ok: true };
        case 'remove_worktree':
            if (!island.worktree) return off('no worktree');
            if (island.worktree.is_main) return off('main checkout');
            if (!island.worktree.managed) return off('not ours to remove');
            // The chain: a session in the tree blocks the remove, and the
            // KILL SESSION verb beside this one is the way through.
            if (island.attach_session) return off('kill its session first');
            if (island.agents.length > 0) return off(held);
            return { ok: true };
        case 'delete':
            if (island.delete_verdict === 'refused') return off(island.delete_reason ?? 'refused');
            if (island.agents.length > 0) return off(held);
            return { ok: true };
        case 'brief':
            if (island.is_base) return off(`${view.base} reads its own readout`);
            if (view.brief.running) return off('brief running');
            return { ok: true };
        case 'adopt':
            if (island.is_base) return off('that IS the base checkout');
            if (!island.worktree) return off('no worktree');
            if (island.worktree.is_main) return off('main checkout');
            if (island.create?.status === 'creating') return off('creating');
            // `dirty !== false`, exactly the gate the CHANGES fold uses
            // (`changes_offered`). `null` is "the sweep did not reach this
            // tree", NOT clean — and it is precisely when a reader wants to
            // ask directly, so hiding ADOPT there would be a dead end: the
            // fold would list files with no button to act on them. The button
            // stays bare (no count) until the plan answers, and the plan is
            // what tells the truth about an unprobed tree.
            if (island.worktree.dirty === false) return off('nothing uncommitted here');
            return { ok: true };
        case 'catch_up': {
            if (island.is_base) return off(`${view.base} is what the others catch up TO`);
            if (island.create?.status === 'creating') return off('creating');
            // Every merged/behind reading is stale until the base has pulled —
            // the same gate CLEANUP takes, and for the same reason.
            if (view.base_behind_remote !== null && view.base_behind_remote > 0) {
                return off(`${view.base} is ↓${view.base_behind_remote} behind its upstream — FETCH first`);
            }
            if (island.behind === null) return off(`how far behind ${view.base} this is is unknown`);
            if (island.behind === 0) return off(`already up to date with ${view.base}`);
            // Squash-landed: diverged from the base by its own pre-merge copies,
            // so no fast-forward exists — and "rebase by hand" would be the
            // wrong instruction for work that already shipped.
            if (island.landed && island.ahead !== null && island.ahead > 0) {
                return off(`landed on ${view.base} — nothing to catch up`);
            }
            // The refusal that keeps this verb unarmed. A rebase is a real
            // decision with a real failure mode (a worktree stopped mid-replay,
            // which no button here can get out of); a fast-forward is not.
            if (island.ahead !== null && island.ahead > 0) {
                const noun = island.ahead === 1 ? 'commit' : 'commits';
                return off(`${island.ahead} ${noun} ahead — rebase by hand`);
            }
            // Its files would change under a working agent. Not destructive —
            // the fast-forward autostashes — but startling, and the KILL
            // SESSION verb beside this one is the way through.
            if (island.agents.length > 0) return off(held);
            return { ok: true };
        }
        default:
            return off('unknown action');
    }
}
