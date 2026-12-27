/**
 * Where the fix of each problem stands, and what one press on FIX would start (`FixDesk.vue`, `FixState.vue`,
 * `StartFixes.vue`). What a job is, and which one holds its problem: owned by `schemas/src/fixes.ts` — see the notes there. When
 * the jobs are read and how a press is sent: owned by `fix-jobs.ts`.
 *
 * FOUR STATES. To do, Working (a job waits for its turn or is at work), Ready for you (a fix waits for RESOLVE, whoever
 * claimed it), and Done (resolved). A problem that is deferred or dismissed is in none of them, and keeps its own word.
 *
 * FIX IS FOR WHAT IS TO DO. A fix whose pull request was set aside does not wait any more, although the problem still names it:
 * that is how FIX comes back after a pull request was closed unmerged.
 *
 * THE TWO LISTS ARE READ APART, so a job can be ready before this page has read its claim. Such a job holds its problem. Else
 * the row would offer FIX for what was just fixed.
 *
 * WHAT IS STARTED IS WHAT WAS SHOWN. A problem that changes while the box is open loses its tick and says so. One that got a
 * job or a fix meanwhile cannot be ticked.
 *
 * Pure: it runs under bare `node --test`.
 */
import {
    FIX_SUBJECTS_MAX,
    FIX_UNSETTLED,
    fix_job_holds,
    type FixHeld,
    type FixJob,
    type FixOutcome,
    type FixStart,
} from '@tldrack/schemas/fixes.ts';

import {
    LANDED_WORD,
    STANDING_WORDS,
    change_since,
    counted,
    one_line,
    revs_of,
    waiting_fix,
    type Problem,
    type ReadRevs,
} from './problems-view.ts';

/** How long the second press of STOP and of CLOSE FINISHED is waited for. */
export const ARM_MS = 4_000;

// ── where a problem's fix stands ─────────────────────────────────────────────

type FixStage = 'todo' | 'working' | 'ready' | 'done';
const STAGE_WORDS: Readonly<Record<FixStage, string>> = {
    todo: 'To do',
    working: 'Working',
    ready: 'Ready for you',
    done: 'Done',
};

export interface ProblemFix {
    /** Null: deferred or dismissed. */
    stage: FixStage | null;
    word: string;
    /** The jobs that hold it, the newest first. More than one only after problems were grouped. */
    jobs: readonly FixJob[];
    /** Its last job, when that ended without a pull request and nothing else came of it. */
    short: FixJob | null;
    can_fix: boolean;
    /** The pull request that it still names was set aside. */
    is_aside: boolean;
}

/** What the desk tells the list. */
export interface FixesView {
    /** By the problem's id. */
    rows: ReadonlyMap<string, ProblemFix>;
    /** The press that is out: `fix-jobs.ts` has the names. */
    acting: string | null;
    stop: (job: FixJob) => void;
}

export const is_unsettled = ({ state }: FixJob): boolean => (FIX_UNSETTLED as readonly string[]).includes(state);

/** Whether a job holds its problem, by what this page has read of both (file header). */
function holds(job: FixJob, problem: Problem): boolean {
    if (is_unsettled(job)) return true;
    if (job.state !== 'ready' || job.settled_at === null) return false;
    const { fix, standing } = problem;
    if (fix_job_holds(job.state, standing) || fix === null || fix.at < job.settled_at) return true;
    return waiting_fix(problem)?.ref === job.pr;
}

/** The fix that waits was set aside after it was claimed. The same one claimed again after that waits again. */
function is_set_aside(problem: Problem, about: readonly FixJob[]): boolean {
    const fix = waiting_fix(problem);
    return about.some(({ state, pr, settled_at }) => state === 'stopped' && pr !== null && pr === fix?.ref && (settled_at ?? 0) >= fix.at);
}

function stage_of(problem: Problem, holding: readonly FixJob[], is_aside: boolean): FixStage | null {
    const { standing } = problem;
    if (standing === 'resolved') return 'done';
    if (standing === 'dismissed') return null;
    if (holding.some(is_unsettled)) return 'working';
    if (holding.length) return 'ready';
    if (waiting_fix(problem) !== null && !is_aside) return 'ready';
    return standing === 'deferred' ? null : 'todo';
}

function fix_of(problem: Problem, about: readonly FixJob[]): ProblemFix {
    const jobs = about.filter((job) => holds(job, problem));
    const is_aside = jobs.length === 0 && is_set_aside(problem, about);
    const stage = stage_of(problem, jobs, is_aside);
    const [last] = about;
    const is_short = last !== undefined && (last.state === 'cannot' || last.state === 'ended');
    const word = stage === null ? STANDING_WORDS[problem.standing] : STAGE_WORDS[stage];
    return {
        stage,
        word: stage !== 'done' && problem.standing === 'came_back' ? `${word} · came back` : word,
        jobs: problem.standing === 'resolved' || problem.standing === 'dismissed' ? jobs.filter(is_unsettled) : jobs,
        short: is_short && jobs.length === 0 && (stage === 'todo' || problem.standing === 'deferred') ? last : null,
        can_fix: stage === 'todo' && !problem.headless,
        is_aside,
    };
}

/** Every problem's fix, by the problem's id. `jobs` is newest first. A job goes with its finding wherever that is grouped. */
export function problem_fixes(problems: readonly Problem[], jobs: readonly FixJob[]): Map<string, ProblemFix> {
    const problem_of = new Map(problems.flatMap(({ id, findings }) => findings.map((finding) => [finding.id, id] as const)));
    const about = new Map<string, FixJob[]>();
    for (const job of jobs) {
        const id = problem_of.get(job.subject);
        if (id !== undefined) about.set(id, [...(about.get(id) ?? []), job]);
    }
    return new Map(problems.map((problem) => [problem.id, fix_of(problem, about.get(problem.id) ?? [])]));
}

// ── what is said of a job ────────────────────────────────────────────────────

const HELD_WORDS: Readonly<Record<FixHeld, string>> = {
    no_account: 'no account can run a turn now',
    no_worktrees: 'the worktree plugin is not there',
    not_served: 'the rack does not serve its repository now',
    failed: 'its last start failed',
};
const SESSION_WORDS = {
    busy: '',
    asks: 'waits for an answer from you',
    idle: 'idle, and has not said that it is done',
    gone: 'its session is gone',
};

/** What an unsettled job does, beside its session's name. Empty when there is nothing to add. */
export function job_text({ state, held, session }: FixJob): string {
    if (state === 'queued') return held === null ? 'queued' : `queued: ${HELD_WORDS[held]}`;
    if (state === 'starting') return 'starting';
    return state === 'working' && session?.now ? SESSION_WORDS[session.now] : '';
}

/** Why a job ended with no pull request. */
export const short_text = ({ reason }: FixJob): string =>
    reason === null ? 'Its session ended without a pull request.' : `The agent could not fix it: ${reason}`;

/** The jobs whose pull request has landed and whose session is idle: what CLOSE FINISHED closes. */
export function finished_jobs(jobs: readonly FixJob[], landed: ReadonlyMap<string, string>): string[] {
    return jobs.flatMap(({ id, state, pr, session }) =>
        state === 'ready' && pr !== null && landed.get(pr) === LANDED_WORD && session?.now === 'idle' ? [id] : []
    );
}

/** The pull requests of ready jobs whose session is still open: whether they landed is worth asking also once the problem is settled. */
export const open_pulls = (jobs: readonly FixJob[]): string[] =>
    jobs.flatMap(({ state, pr, session }) => (state === 'ready' && pr !== null && session?.now !== 'gone' ? [pr] : []));

/** A repository's key without the hash of where it is, unless two would read the same. */
export function repository_name(key: string, among: readonly string[]): string {
    const short = (one: string): string => one.replace(/-[0-9a-f]{8}$/, '');
    return among.some((one) => one !== key && short(one) === short(key)) ? key : short(key);
}

// ── what a press would start ─────────────────────────────────────────────────

/** What the operator did with a row of the box, and what they read of it. */
interface StartPick {
    on: boolean;
    revs: ReadRevs;
    /** Their choice, over the bridge's suggestion. */
    repository: string | null;
}
export type StartPicks = ReadonlyMap<string, StartPick>;

export interface StartRow {
    id: string;
    problem: Problem;
    line: string;
    repository: string | null;
    ticked: boolean;
    /** Why no job can be started on it now. */
    taken: string | null;
    /** What moved since it was read, which took its tick. */
    changed: string | null;
}

const TAKEN_WORDS: Readonly<Record<FixStage, string>> = {
    todo: 'Its main report was not read.',
    working: 'A fix job has it already.',
    ready: 'It has a fix that waits for you.',
    done: 'It is resolved.',
};

/** Each problem that FIX was pressed for and that is still listed as one, in the order of the list. */
export function start_rows(
    ids: readonly string[],
    problems: readonly Problem[],
    fixes: ReadonlyMap<string, ProblemFix>,
    suggested: ReadonlyMap<string, string>,
    picks: StartPicks
): StartRow[] {
    const asked = new Set(ids);
    return problems.flatMap((problem): StartRow[] => {
        const fix = fixes.get(problem.id);
        if (!asked.has(problem.id) || fix === undefined) return [];
        const pick = picks.get(problem.id);
        const repository = pick?.repository ?? suggested.get(problem.id) ?? null;
        const taken = fix.can_fix ? null : fix.stage === null ? `It is ${fix.word.toLowerCase()}.` : TAKEN_WORDS[fix.stage];
        const changed = taken === null && pick ? change_since(pick.revs, problem) : null;
        const ticked = taken === null && changed === null && repository !== null && (pick?.on ?? true);
        return [{ id: problem.id, problem, line: one_line(problem.findings[0].description), repository, ticked, taken, changed }];
    });
}

/** `picks` with each problem that was not read before, as it stands now. */
export function read_picks(ids: readonly string[], problems: readonly Problem[], picks: StartPicks): StartPicks {
    const read = problems.filter(({ id }) => ids.includes(id) && !picks.has(id));
    return new Map([...picks, ...read.map((problem) => [problem.id, { on: true, revs: revs_of(problem), repository: null }] as const)]);
}

/** `picks` after the operator ticked a row, took its tick, or chose its repository, which ticks it. */
export function pick_start({ id, problem }: StartRow, chose: { on: boolean } | { repository: string }, picks: StartPicks): StartPicks {
    return new Map([...picks, [id, { on: true, repository: picks.get(id)?.repository ?? null, ...chose, revs: revs_of(problem) }]]);
}

/** `Starts 3 agents in 2 repositories, 2 at once.` What waits for its turn is said too. */
export function start_text(rows: readonly StartRow[], limit: number | null, among: readonly string[]): string {
    const ticked = rows.filter((row) => row.ticked);
    if (!ticked.length) return 'Nothing is ticked.';
    const names = [...new Set(ticked.map(({ repository }) => repository_name(repository ?? '', among)))];
    const where = names.length > 3 ? `in ${names.length} repositories` : `in ${names.join(', ')}`;
    const queue = limit !== null && ticked.length > limit ? `, at most ${limit} at once. The others wait for their turn` : '';
    return `Starts ${counted(ticked.length, 'agent')} ${where}${queue}.`;
}

/** One press for each page of the ticked rows, each with an id of its own. */
export function start_presses(rows: readonly StartRow[], new_press: () => string): FixStart[] {
    const subjects = rows.flatMap(({ id, problem, repository, ticked }) =>
        ticked && repository !== null ? [{ id, if_rev: problem.findings[0].rev, repository }] : []
    );
    const presses: FixStart[] = [];
    for (let at = 0; at < subjects.length; at += FIX_SUBJECTS_MAX) {
        presses.push({ action: 'start', press: new_press(), subjects: subjects.slice(at, at + FIX_SUBJECTS_MAX) });
    }
    return presses;
}

/** Why a subject of a press got no job. */
export const LEFT_WORDS: Readonly<Record<Exclude<FixOutcome, 'queued'>, string>> = {
    off: 'its part of the rack is switched off',
    unknown_subject: 'it is not in the store any more',
    has_job: 'a fix job has it already',
    stale_rev: 'it changed since you read it',
    bad_state: 'it is settled, or grouped under another one',
    unknown_repository: 'the rack does not serve that repository now',
    full: 'there is no room for another fix on it',
};
