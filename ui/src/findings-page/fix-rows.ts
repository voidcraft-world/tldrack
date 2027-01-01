/**
 * Where the fix of each subject stands, and what one press on FIX would start (`FixDesk.vue`, `FixState.vue`,
 * `StartFixes.vue`). A subject is a problem (`problem-fixes.ts`) or a lesson (`lesson-fixes.ts`), and nothing here asks which: what
 * is said of each differs, and is `fix-words.ts`. What a job is, and which one holds its subject: owned by `schemas/src/fixes.ts`
 * — see the notes there. When the jobs are read and how a press is sent: owned by `fix-jobs.ts`.
 *
 * FOUR STATES. To do, Working (a job waits for its turn or is at work), Ready for you (a pull request waits for the operator,
 * whoever claimed it), and Done (a problem that is resolved, a lesson that is fixed). What is in none of them keeps its own
 * word: a problem that is deferred or dismissed, a lesson that is a draft, dropped or retired.
 *
 * FIX IS FOR WHAT IS TO DO. A fix whose pull request was set aside does not wait any more, although the subject still names it:
 * that is how FIX comes back after a pull request was closed unmerged.
 *
 * THE TWO LISTS ARE READ APART, so a job can be ready before this page has read its claim. Such a job holds its subject. Else
 * the row would offer FIX for what was just fixed.
 *
 * OF A LESSON ONLY THE NEWEST JOB CAN HOLD IT. The one before is ready for good, with a pull request that was applied and did not
 * hold. Problems that were grouped can have a ready job each, so all of theirs are asked.
 *
 * WHAT IS STARTED IS WHAT WAS SHOWN. A subject that changes while the box is open loses its tick and says so. One that got a
 * job or a fix meanwhile cannot be ticked.
 *
 * A JOB THAT FINISHES BY ITSELF is not ready for the operator while the bridge sees to it: it is still Working, under a word of its
 * own. What that is, and why one waits: owned by `fix-finish.ts`.
 *
 * Pure: it runs under bare `node --test`.
 */
import {
    FIX_PULL_HOLDS,
    FIX_SUBJECTS_MAX,
    FIX_UNSETTLED,
    fix_job_holds,
    fix_subject_kind,
    type FixHeld,
    type FixJob,
    type FixStanding,
    type FixStart,
} from '@tldrack/schemas/fixes.ts';

import { can_ask_finish, can_take_back, finish_step, resolved_by } from './fix-finish.ts';
import type { FixWords } from './fix-words.ts';
import { CLOSED_WORD, LANDED_WORD, counted, fix_text, type ReadRevs } from './problems-view.ts';

/** How long the second press of STOP and of CLOSE FINISHED is waited for. */
export const ARM_MS = 4_000;

// ── where the fix of a subject stands ────────────────────────────────────────

/** What a job can be about, as its list was read. */
export interface FixSubject {
    id: string;
    /** Every id that a job about it may name. */
    names: readonly string[];
    /** It in one line, and what is said under that. */
    line: string;
    about: string;
    /** What a start names. */
    rev: number;
    /** What the operator reads of it, and what moved since they did; null when nothing. */
    revs: ReadRevs;
    changed: (read: ReadRevs) => string | null;
    standing: FixStanding;
    /** What it is called where no stage is said, and what is said after either. */
    word: string;
    beside: string;
    /** Its stage while no fix is there. Null: none of the four. */
    rest: 'todo' | 'done' | null;
    /** The operator is done with it. */
    settled: boolean;
    /** When it was, in epoch seconds; null when it is not, or nobody says. */
    settled_at: number | null;
    /** A job can be started on it from here once it is to do. */
    startable: boolean;
    /** The newest fix that was claimed, whether it is what the subject waits with, and whether one press settles it with that. */
    fix: { ref: string; at: number } | null;
    waits: boolean;
    settles: boolean;
    /** It was found in these pull requests and nowhere else, so its job starts once one of them has landed. */
    found_in?: readonly string[];
}

export type FixStage = 'todo' | 'working' | 'ready' | 'done';
const STAGE_WORDS: Readonly<Record<FixStage, string>> = {
    todo: 'To do',
    working: 'Working',
    ready: 'Ready for you',
    done: 'Done',
};

export interface SubjectFix {
    /** Null: none of the four. */
    stage: FixStage | null;
    word: string;
    /** The jobs that hold it, the newest first. More than one only after problems were grouped. */
    jobs: readonly FixJob[];
    /** Its last job, when that ended without a pull request and nothing else came of it. */
    short: FixJob | null;
    can_fix: boolean;
    /** The pull request that it still names was set aside. */
    is_aside: boolean;
    /** A job resolved it, because its START said so. */
    by_itself: boolean;
    /** Why its agent said that a commit had fixed it, with no pull request; null when none did. */
    proof: string | null;
}

/** What `FixState.vue` asks for, and what the row and the open problem around it pass on. */
export type FixStateEmits = {
    fix: [];
    stop: [job: FixJob];
    start_now: [job: FixJob];
    finish: [job: FixJob, on: boolean];
    show_session: [session: string, label: string];
};

/** What the desk tells the list. */
export interface FixesView {
    /** By the subject's id. */
    rows: ReadonlyMap<string, SubjectFix>;
    /** The press that is out: `fix-jobs.ts` has the names. */
    acting: string | null;
    /** What came of it; null when it was not sent. */
    stop: (job: FixJob) => Promise<{ ok: boolean; text: string } | null>;
    /** Have a queued job wait for no pull request; the answer is as a stop's. */
    start_now: (job: FixJob) => Promise<{ ok: boolean; text: string } | null>;
    /** Have a job finish by itself, or not. */
    finish: (job: FixJob, on: boolean) => void;
}

export const is_unsettled = ({ state }: FixJob): boolean => (FIX_UNSETTLED as readonly string[]).includes(state);

/** Whether a job holds its subject, by what this page has read of both (file header). */
function holds(job: FixJob, { standing, fix, waits }: FixSubject): boolean {
    if (is_unsettled(job)) return true;
    if (job.state !== 'ready' || job.settled_at === null) return false;
    if (fix_job_holds(job.state, standing) || fix === null || fix.at < job.settled_at) return true;
    return waits && fix.ref === job.pr;
}

/** The fix that waits was set aside after it was claimed. The same one claimed again after that waits again. */
const is_set_aside = ({ fix, waits }: FixSubject, about: readonly FixJob[]): boolean =>
    waits &&
    fix !== null &&
    about.some(({ state, pr, settled_at }) => state === 'stopped' && pr === fix.ref && (settled_at ?? 0) >= fix.at);

/** Its stage, and what that is called when a job that finishes by itself has a word for it. */
function stage_of(
    { settled, rest, waits }: FixSubject,
    holding: readonly FixJob[],
    is_aside: boolean
): { stage: FixStage | null; word?: string } {
    if (settled) return { stage: rest };
    if (holding.some(is_unsettled)) return { stage: 'working' };
    const step = holding.map(finish_step).find((one) => one !== null && one.stage !== 'ready');
    return step ?? { stage: holding.length || (waits && !is_aside) ? 'ready' : rest };
}

function fix_of(subject: FixSubject, about: readonly FixJob[]): SubjectFix {
    const { settled } = subject;
    const may_hold = fix_subject_kind(subject.id) === 'lesson' ? about.slice(0, 1) : about;
    const jobs = may_hold.filter((job) => holds(job, subject));
    const is_aside = jobs.length === 0 && is_set_aside(subject, about);
    const { stage, word } = stage_of(subject, jobs, is_aside);
    const [last] = about;
    const is_short = last !== undefined && (last.state === 'cannot' || last.state === 'ended');
    return {
        stage,
        word: `${word ?? (stage === null ? subject.word : STAGE_WORDS[stage])}${subject.beside}`,
        jobs: settled ? jobs.filter(is_unsettled) : jobs,
        short: is_short && jobs.length === 0 && !settled && stage !== 'ready' ? last : null,
        can_fix: stage === 'todo' && subject.startable,
        is_aside,
        by_itself: settled && about.some((job) => resolved_by(job, subject.settled_at)),
        proof: about.find(({ pr, proof }) => proof !== undefined && pr === subject.fix?.ref)?.proof ?? null,
    };
}

/** The fix of every subject, by its id. `jobs` is newest first. A job goes with its finding wherever that is grouped. */
export function subject_fixes(subjects: readonly FixSubject[], jobs: readonly FixJob[]): Map<string, SubjectFix> {
    const subject_of = new Map(subjects.flatMap(({ id, names }) => names.map((name) => [name, id] as const)));
    const about = new Map<string, FixJob[]>();
    for (const job of jobs) {
        const id = subject_of.get(job.subject);
        if (id !== undefined) about.set(id, [...(about.get(id) ?? []), job]);
    }
    return new Map(subjects.map((subject) => [subject.id, fix_of(subject, about.get(subject.id) ?? [])]));
}

// ── what is said of a job ────────────────────────────────────────────────────

const HELD_WORDS: Readonly<Record<FixHeld, string>> = {
    no_account: 'no account can run a turn now',
    no_worktrees: 'the worktree plugin is not there',
    not_served: 'the rack does not serve its repository now',
    failed: 'its last start failed',
    pull_open: 'starts once the pull request it was found in is merged',
    pull_closed: 'the pull request it was found in was closed, so it may be not a bug',
    pull_elsewhere: 'the pull request it was found in was merged into another branch, and is not in the default branch yet',
    pull_unknown: 'GitHub has not said yet whether the pull request it was found in is merged',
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

/** What passes by itself. GitHub is asked again for as long as it has not said. */
const CALM_HOLDS: readonly (FixHeld | null)[] = [null, 'pull_open', 'pull_unknown'];
/** The job waits for the pull request that its subject was found in. Once that is closed, nothing but the operator starts it. */
export const waits_for_pull = ({ state, held }: FixJob): boolean =>
    state === 'queued' && (FIX_PULL_HOLDS as readonly (FixHeld | null)[]).includes(held);
export const is_out_of_reach = (job: FixJob): boolean => waits_for_pull(job) && job.held === 'pull_closed';
/** Something is wrong, or the operator has to answer: what is said of the job is drawn to be seen. */
export const needs_operator = (job: FixJob): boolean =>
    !CALM_HOLDS.includes(job.held) || job.session?.now === 'asks' || finish_step(job)?.stage === 'ready';

/**
 * The presses on a job. `word` is what is said beside its pull request. STOP of a ready job sets it aside, and a row offers that
 * only when the pull request was closed, or when the job was to finish by itself and waits for the operator now.
 */
export const row_can_stop = (job: FixJob, word: string | undefined): boolean =>
    is_unsettled(job) || word === CLOSED_WORD || finish_step(job)?.stage === 'ready';
/** MERGE WHEN GREEN, DON'T MERGE, or null for neither. */
export function merge_press(job: FixJob, word: string | undefined): 'ask' | 'take_back' | null {
    if (can_ask_finish(job) && word !== LANDED_WORD && word !== CLOSED_WORD) return 'ask';
    return can_take_back(job) ? 'take_back' : null;
}
/** A row of this fix has a press on one of its jobs. */
export const has_job_press = ({ jobs }: SubjectFix, landed: ReadonlyMap<string, string>): boolean =>
    jobs.some((job) => row_can_stop(job, landed.get(job.pr ?? '')) || merge_press(job, landed.get(job.pr ?? '')) !== null);

/** Why a job ended with no pull request. */
export const short_text = ({ reason }: FixJob, { cannot }: FixWords): string =>
    reason === null ? 'Its session ended without a pull request.' : `${cannot}: ${reason}`;

/** What the counts, STOP QUEUED and CLOSE FINISHED are about, when that is more than the kind this tab lists: they are of every job. */
export const jobs_of = (jobs: readonly FixJob[], { kind }: FixWords): string =>
    jobs.some(({ subject }) => fix_subject_kind(subject) !== kind) ? 'problems and lessons together' : '';

/** The jobs whose pull request has landed and whose session is idle: what CLOSE FINISHED closes. */
export function finished_jobs(jobs: readonly FixJob[], landed: ReadonlyMap<string, string>): string[] {
    return jobs.flatMap(({ id, state, pr, session }) =>
        state === 'ready' && pr !== null && landed.get(pr) === LANDED_WORD && session?.now === 'idle' ? [id] : []
    );
}

/** The pull requests of ready jobs whose session is still open: whether they landed is worth asking also once the subject is settled. */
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
    subject: FixSubject;
    repository: string | null;
    ticked: boolean;
    /** Why no job can be started on it now. */
    taken: string | null;
    /** What moved since it was read, which took its tick. */
    changed: string | null;
    /** Why its job would not start at once. */
    waits: string | null;
}

/** What a job on `subject` would wait for before it starts; null when nothing. What is not known is not said. */
function waits_for({ found_in = [] }: FixSubject, landed: ReadonlyMap<string, string>): string | null {
    const said = found_in.map((ref) => landed.get(ref));
    if (!found_in.length || said.some((word) => word === undefined || word === LANDED_WORD)) return null;
    const names = found_in.map(fix_text).join(', ');
    if (said.every((word) => word === CLOSED_WORD)) return `Found only in ${names}, which was closed. It may be not a bug.`;
    return `Starts once ${names} is merged: it was found only there.`;
}

/** Each subject that FIX was pressed for and that is still listed as one, in the order of the list. */
export function start_rows(
    ids: readonly string[],
    subjects: readonly FixSubject[],
    fixes: ReadonlyMap<string, SubjectFix>,
    suggested: ReadonlyMap<string, string>,
    picks: StartPicks,
    { taken: taken_words }: FixWords,
    landed: ReadonlyMap<string, string> = new Map()
): StartRow[] {
    const asked = new Set(ids);
    return subjects.flatMap((subject): StartRow[] => {
        const { id } = subject;
        const fix = fixes.get(id);
        if (!asked.has(id) || fix === undefined) return [];
        const pick = picks.get(id);
        const repository = pick?.repository ?? suggested.get(id) ?? null;
        const taken = fix.can_fix ? null : fix.stage === null ? `It is ${fix.word.toLowerCase()}.` : taken_words[fix.stage];
        const changed = taken === null && pick ? subject.changed(pick.revs) : null;
        const ticked = taken === null && changed === null && repository !== null && (pick?.on ?? true);
        return [{ id, subject, repository, ticked, taken, changed, waits: taken === null ? waits_for(subject, landed) : null }];
    });
}

/** `picks` with each subject that was not read before, as it stands now. */
export function read_picks(ids: readonly string[], subjects: readonly FixSubject[], picks: StartPicks): StartPicks {
    const read = subjects.filter(({ id }) => ids.includes(id) && !picks.has(id));
    return new Map([...picks, ...read.map(({ id, revs }) => [id, { on: true, revs, repository: null }] as const)]);
}

/** `picks` after the operator ticked a row, took its tick, or chose its repository, which ticks it. */
export function pick_start({ id, subject }: StartRow, chose: { on: boolean } | { repository: string }, picks: StartPicks): StartPicks {
    return new Map([...picks, [id, { on: true, repository: picks.get(id)?.repository ?? null, ...chose, revs: subject.revs }]]);
}

/** `Starts 3 agents in 2 repositories, 2 at once.` What waits for its turn is said too. */
export function start_text(rows: readonly StartRow[], limit: number | null, among: readonly string[]): string {
    const ticked = rows.filter((row) => row.ticked);
    if (!ticked.length) return 'Nothing is ticked.';
    const names = [...new Set(ticked.map(({ repository }) => repository_name(repository ?? '', among)))];
    const where = names.length > 3 ? `in ${names.length} repositories` : `in ${names.join(', ')}`;
    const queue = limit !== null && ticked.length > limit ? `, at most ${limit} at once. The others wait for their turn` : '';
    const later = ticked.filter(({ waits }) => waits !== null).length;
    return `Starts ${counted(ticked.length, 'agent')} ${where}${queue}.${later ? ` ${later} of them not yet: see below.` : ''}`;
}

/** One press for each page of the ticked rows, each with an id of its own. `then_merge`: every job finishes by itself. */
export function start_presses(rows: readonly StartRow[], new_press: () => string, then_merge = false): FixStart[] {
    const subjects = rows.flatMap(({ id, subject, repository, ticked }) =>
        ticked && repository !== null ? [{ id, if_rev: subject.rev, repository }] : []
    );
    const presses: FixStart[] = [];
    for (let at = 0; at < subjects.length; at += FIX_SUBJECTS_MAX) {
        presses.push({
            action: 'start',
            press: new_press(),
            subjects: subjects.slice(at, at + FIX_SUBJECTS_MAX),
            ...(then_merge ? { finish: true as const } : {}),
        });
    }
    return presses;
}
