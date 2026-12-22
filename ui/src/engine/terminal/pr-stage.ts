import type { SessionIsland } from './multi-terminal-layout.ts';
import type { WorktreeButtonKind, WorktreeIsland } from './rack-view.ts';

/**
 * Where a session's branch stands on its way to main, as the ONE next step it waits for. The rack's stage
 * chips (`agent-rack/PrStageFilter.vue`) count and filter by it, so with ten worktrees the question "which of
 * these still needs a PR, and which can I merge?" is one press and not ten rows to read.
 *
 *  - `create`: work with no open pull request. Commits that did not land, or files not committed.
 *  - `fix`: a pull request that cannot merge as it stands. It goes back to its agent.
 *  - `merge`: any other open pull request. What it still waits for (checks, a review) is in its words.
 *  - `clean`: the work landed and the tree holds nothing new. CLEAN clears it up.
 *
 * In the order the work moves, which is the order the chips stand in. A stage is only what is KNOWN: a tree
 * nobody could read yet, or a repository the worktree plugin does not serve, has none.
 */
export const PR_STAGES = ['create', 'fix', 'merge', 'clean'] as const;
export type PrStage = (typeof PR_STAGES)[number];

/**
 * What an open pull request waits for, in the plugin's words (`plugins/worktree/worktree/pr_merge.py` owns
 * them and their order), each as the rack says it.
 */
const MERGE_WORDS = {
    conflict: 'conflicts with its base',
    failing: 'a check failed',
    changes: 'changes requested',
    draft: 'still a draft',
    running: 'checks running',
    review: 'waiting for a review',
    behind: 'behind its base',
    blocked: 'blocked by a rule of the repository',
    ready: 'ready to merge',
} as const;
export type PrMerge = keyof typeof MERGE_WORDS;

/** The ones the operator cannot merge past: an agent has to act first. */
const NEEDS_FIX: ReadonlySet<PrMerge> = new Set(['conflict', 'failing', 'changes', 'draft']);

/** A `merge` off the wire: a word this page knows, else unknown. */
export function parse_pr_merge(raw: unknown): PrMerge | null {
    return typeof raw === 'string' && Object.hasOwn(MERGE_WORDS, raw) ? (raw as PrMerge) : null;
}

export function pr_needs_fix(merge: PrMerge | null | undefined): boolean {
    return merge != null && NEEDS_FIX.has(merge);
}

/** ` · ready to merge`, or nothing while it is unknown. For the end of a title. */
export function merge_note(merge: PrMerge | null | undefined): string {
    return merge ? ` · ${MERGE_WORDS[merge]}` : '';
}

/**
 * The stage a worktree gives the session working in it. `landed` is `rack-view.ts::work_landed` of its branch.
 *
 * Files not committed on a landed branch are new work and want a new PR (the rule of
 * `rack-view.ts::worktree_button_kind`); commits there are not, since a squash leaves the branch ahead of its base
 * for good. A LEAD's worker never `create`s: its run opens its PR when it closes, and until then a branch with work
 * and no PR is a worker at work.
 */
export function island_stage(island: Pick<WorktreeIsland, 'pr' | 'has_work' | 'dirty'>, landed: boolean, worker: boolean): PrStage | null {
    if (!landed && island.pr?.state === 'open') return pr_needs_fix(island.pr.merge) ? 'fix' : 'merge';
    if (worker || !island.pr) return null;
    return (landed ? island.dirty : island.has_work) === true ? 'create' : null;
}

/** A row's stage: its island's, else CLEAN where that is what the row's worktree button does. */
export function row_stage(island: SessionIsland | undefined, button: WorktreeButtonKind | undefined): PrStage | null {
    return island?.stage ?? (button === 'cleanup' ? 'clean' : null);
}

/** How many sessions stand at each stage, and how many of the `merge` ones GitHub would take now. */
export type StageCounts = Record<PrStage, number> & { ready: number };

export function count_stages<T extends { island?: SessionIsland }>(rows: readonly T[], stage_of: (row: T) => PrStage | null): StageCounts {
    const counts: StageCounts = { create: 0, fix: 0, merge: 0, clean: 0, ready: 0 };
    for (const row of rows) {
        const stage = stage_of(row);
        if (stage) counts[stage] += 1;
        if (stage === 'merge' && row.island?.ready) counts.ready += 1;
    }
    return counts;
}

export const STAGE_LABELS: Readonly<Record<PrStage, string>> = { create: 'NEEDS PR', fix: 'FIX PR', merge: 'MERGE', clean: 'CLEAN' };

const STAGE_MEANS: Readonly<Record<PrStage, string>> = {
    create: 'work in a worktree with no open pull request',
    fix: 'an open pull request that cannot merge yet: a conflict, a failed check, requested changes or a draft',
    merge: 'an open pull request to merge',
    clean: 'work that landed, with a worktree left to clean up',
};

/** A chip's tooltip and accessible name. `ready` is how many of a MERGE chip's are known ready. */
export function stage_title(stage: PrStage, count: number, on: boolean, ready = 0): string {
    const who = `${count} ${count === 1 ? 'session' : 'sessions'} with ${STAGE_MEANS[stage]}`;
    const split = stage === 'merge' ? ` (${ready} ready now)` : '';
    return on ? `Showing only ${who}${split}. Press to show every session` : `Show only ${who}${split}`;
}
