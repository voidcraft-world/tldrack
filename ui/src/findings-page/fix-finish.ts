/**
 * What the page says of a fix job that finishes by itself, and which presses it has for one (`FixState.vue`, `FixDesk.vue`,
 * `StartFixes.vue`). When the bridge merges and what each wait means: owned by `schemas/src/fixes.ts` (`FIX_WAITS_OPERATOR`) and
 * `bridge/tldrack/fixes/finish.py` — see the notes there.
 *
 * A job says no `finish` with a bridge that finishes nothing by itself. Then nothing here says or offers anything.
 *
 * WHAT WAITS FOR THE OPERATOR IS READY FOR THEM, and says why. Most of it can still merge by itself later, a ⚠️ that goes for
 * one, so it can be taken back for as long. What the bridge has given up (`OVER`) cannot.
 *
 * TWO THINGS ARE KEPT IN THIS BROWSER: whether the last START had the switch on, and the newest job that this page drew as
 * finished. The second is taken when the operator leaves the page, so what finished is counted for as long as they look.
 *
 * Pure but for `remembered`: it runs under bare `node --test`.
 */
import { FIX_REPAIRS_MAX, FIX_UNSETTLED, FIX_WAITS_ITSELF, fix_subject_kind, type FixJob, type FixWait } from '@tldrack/schemas/fixes.ts';

type WaitsItself = (typeof FIX_WAITS_ITSELF)[number];
type WaitsOperator = Exclude<FixWait, WaitsItself>;

const WHY: Readonly<Record<WaitsOperator, string>> = {
    asks: 'its session asks you something',
    no_checkmark: 'nothing has judged its last turn yet',
    flagged: 'its last turn has a ⚠️, so work may be left',
    not_ready_again: 'it was asked to repair its pull request, and has not said that it did',
    head_unknown: 'nobody could read which commit it was ready with',
    pushed: 'its pull request got another commit after it was ready',
    not_own: 'the pull request is not from its own branch',
    own_checks:
        'this PR changes a protected script, workflow, setting or baseline, or removes or renames a test. Review and merge this PR manually',
    draft: 'its pull request is a draft',
    closed: 'its pull request was closed and not merged',
    merged: 'it was merged at another commit than the one that was ready',
    failing: 'its checks fail, and its session is gone',
    conflict: 'it conflicts with its base branch, and its session is gone',
    gave_up: `it was repaired ${FIX_REPAIRS_MAX} times and still cannot merge`,
    never_started: 'its checks never started',
    blocked: 'a rule of its repository blocks the merge, a review for one',
    refused: 'GitHub refused the merge',
    github: 'GitHub cannot say whether it can merge',
    decided: 'you decided about the problem meanwhile',
    other_fix: 'the problem waits with another fix now',
    came_back: 'the problem came back',
    grouped: 'the problem was grouped or taken apart since',
    new_report: 'the problem has a new report since',
    full: 'the history of the problem is full',
};
/** The bridge looks at these no more. */
const OVER: readonly FixWait[] = ['merged', 'decided', 'other_fix', 'came_back'];

const waits_itself = (waits: FixWait): waits is WaitsItself => (FIX_WAITS_ITSELF as readonly string[]).includes(waits);
const is_unsettled = ({ state }: FixJob): boolean => (FIX_UNSETTLED as readonly string[]).includes(state);

export interface FinishStep {
    stage: 'working' | 'ready' | 'done';
    /** In place of the stage's own word. */
    word?: string;
    /** Beside the job. */
    note: string;
}

function working_step(waits: WaitsItself | null, repairs: number): FinishStep {
    const stage = 'working';
    if (waits === 'turn') return { stage, note: 'auto-merge waiting for the current turn to end' };
    if (waits === 'checks') return { stage, word: 'Checks run', note: 'auto-merge waiting for GitHub' };
    if (waits === 'merging') return { stage, word: 'Merging', note: 'its merge was sent' };
    if (waits === 'repairing')
        return { stage, word: `Repairs it (${repairs} of ${FIX_REPAIRS_MAX})`, note: 'its checks failed, or it had a conflict' };
    return { stage, note: 'checking whether this PR can merge automatically' };
}

/** Its problem was fixed already, by a commit with no pull request: nothing of it is merged, and GitHub showed that it landed. */
export const is_by_commit = ({ proof }: FixJob): boolean => proof !== undefined;

/** How far a job that finishes by itself is. Null: it is an ordinary one, or it was stopped or ended short. */
export function finish_step(job: FixJob): FinishStep | null {
    const { finish } = job;
    if (!finish) return null;
    if (is_unsettled(job)) return { stage: 'working', note: 'auto-merge requested' };
    if (job.state !== 'ready') return null;
    const { waits, merged_at, resolved_at } = finish;
    const by_commit = is_by_commit(job);
    if (resolved_at !== null) return { stage: 'done', note: `${by_commit ? 'fixed by a commit' : 'merged'}, and resolved by itself` };
    if (by_commit && (waits === null || waits_itself(waits)))
        return { stage: 'working', note: 'a commit fixed it: resolves once the turn ends' };
    if (waits === null || waits_itself(waits)) return working_step(waits, finish.repairs);
    const so_far = by_commit ? 'A commit fixed it, and it waits' : merged_at === null ? 'Waits' : 'Merged, and waits';
    const why = by_commit && waits === 'github' ? 'GitHub no longer says that the commit landed' : WHY[waits];
    return { stage: 'ready', note: `${so_far} for you: ${why}.` };
}

/** Its pull request is there, and the bridge sees to the rest: no operator is needed. */
export const is_finishing = (job: FixJob): boolean => job.state === 'ready' && finish_step(job)?.stage === 'working';

const is_open = (job: FixJob): boolean => is_unsettled(job) || job.state === 'ready';

/** It can still merge by itself, and the wish can be taken back: once its merge was sent it cannot. */
export function can_take_back(job: FixJob): boolean {
    if (!job.finish || !is_open(job)) return false;
    const { waits, merged_at } = job.finish;
    return merged_at === null && waits !== 'merging' && (waits === null || !OVER.includes(waits));
}

/** MERGE WHEN GREEN: a problem's job that is not over and has something to merge, with a bridge that can. */
export const can_ask_finish = (job: FixJob): boolean =>
    job.finish === null && !is_by_commit(job) && is_open(job) && fix_subject_kind(job.subject) === 'problem';

// ── what was done since the operator last looked ─────────────────────────────

const resolved_at = ({ finish }: FixJob): number => finish?.resolved_at ?? 0;
/** When the last of them was resolved by itself, on the bridge's clock; 0 when none was. */
export const last_finished = (jobs: readonly FixJob[]): number => jobs.reduce((last, job) => Math.max(last, resolved_at(job)), 0);
export const finished_since = (jobs: readonly FixJob[], seen: number): number => jobs.filter((job) => resolved_at(job) > seen).length;

/** The decision's own time is read a moment after the job's. */
const SAME_MOMENT_S = 2;
/** The decision at `settled_at` is this job's own: a problem that was reopened and resolved by hand since was not resolved by itself. */
export const resolved_by = (job: FixJob, settled_at: number | null): boolean =>
    settled_at !== null && resolved_at(job) > 0 && Math.abs(settled_at - resolved_at(job)) <= SAME_MOMENT_S;

// ── before START ─────────────────────────────────────────────────────────────

/** Whether the pull requests of each repository get checks, by its key. Null: GitHub cannot say. */
export type RepositoryChecks = ReadonlyMap<string, boolean | null>;

export const FINISH_NOTICE =
    'The rack merges eligible PRs after the turn ends without a ⚠️ and any checks pass. It then resolves the finding and closes the session. Changes to CI, scripts or baselines can require a manual merge even without checks.';

/** What the switch means for these repositories. `name_of`: a repository as it is drawn. */
export function finish_text(repositories: readonly string[], checks: RepositoryChecks, name_of: (key: string) => string): string {
    const named = (says: boolean | null): string =>
        repositories
            .filter((key) => checks.get(key) === says)
            .map(name_of)
            .join(', ');
    const [without, unknown] = [named(false), named(null)];
    return [
        FINISH_NOTICE,
        without && `Pull requests in ${without} get no checks.`,
        unknown && `GitHub cannot say whether pull requests in ${unknown} get checks.`,
    ]
        .filter(Boolean)
        .join(' ');
}

// ── what this browser keeps ──────────────────────────────────────────────────

/** One value in the browser's storage. One that is blocked or full keeps nothing, and the page draws the default. */
function remembered(key: string): { read: () => string | null; write: (value: string) => void } {
    return {
        read: () => {
            try {
                return localStorage.getItem(key);
            } catch {
                return null;
            }
        },
        write: (value) => {
            try {
                localStorage.setItem(key, value);
            } catch {
                // Nothing to do: see above.
            }
        },
    };
}
const then_merge = remembered('tldrack:fix-then-merge');
export const read_then_merge = (): boolean => then_merge.read() === 'on';
export const keep_then_merge = (on: boolean): void => then_merge.write(on ? 'on' : 'off');

const seen = remembered('tldrack:fixes-seen');
export const read_seen = (): number => Number(seen.read()) || 0;
export const keep_seen = (at: number): void => {
    if (at > read_seen()) seen.write(String(at));
};
