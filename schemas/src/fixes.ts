/**
 * Fixes: an agent that is started on one problem or one lesson and ends in a pull request, and whether that pull request has
 * landed. This file owns the shapes, the bounds, the state changes and the rules between them. `bridge/tldrack/fixes/wire.py`
 * is its Python twin. One exchange defines the behavior for every reader and writer: tests/fixtures/fixes-exchange.json.
 *
 * What is stored:
 *
 * - **A fix job** is about one *subject*, in one repository. The subject is a problem, named by its head finding
 *   (findings.ts), or a lesson that is kept, paused, or applied and come back (lessons.ts). An id says which it is by its first letter.
 * - **One job at a time.** A subject has at most one job that holds it (`fix_job_holds`): one that is not settled, or a
 *   `ready` one whose pull request is what the subject waits with. After any other a press makes a new job, and the old one
 *   stays in the history. Of a lesson only the newest job can hold it: the pull request of one before was applied. A problem's jobs are those about any of its findings, so a job is found again after a grouping.
 * - **A job moves as FIX_CHANGES says and in no other way.** An idle session that has said nothing is still `working`. A
 *   queued job that cannot start yet stays queued, says why (`held`) and is tried again.
 * - **At most `limit` jobs are at work**, `starting` and `working` together. Lowering it stops nothing.
 * - **A job names its pull request**, or the commit that fixed its problem with none (`fix_ready_schema`). `ready` adds a claim to the problem or the lesson, in the same
 *   transaction, with the job's id as a finding claim's `submission_id`. So it is there once, also when the reply was lost.
 *   If the pull request was already merged at the first `ready`, the bridge can verify it and resolve the problem even
 *   with automatic merging off. Applying a lesson after a verified merge is covered in `bridge/tldrack/fixes/finish.py`.
 * - **Nothing merges unless the START said so.** The operator can ask that a problem's job *finishes by itself* (`finish`), with
 *   the START or later, and can take it away until it has merged. Then the bridge merges the pull request once all of
 *   `bridge/tldrack/fixes/finish.py` § WHAT MUST HOLD does, proves that it landed, resolves the problem and closes the session.
 *   While something is missing the job stays `ready` and says what, in one word (`waits`). No agent can ask for it or merge.
 *
 * Who asks, and for what:
 *
 * - **The operator's page** POSTs an *action* to FIXES_ACTION_ROUTE, with the decision secret. `start` starts agents, and
 *   nothing else does. It is answered for each subject, so one that has changed does not stop the others.
 * - **A press is safe to repeat.** `press` is made by the page for one press. The same press again starts nothing and answers
 *   with the same outcomes and each job as it stands. A press that made no job is not kept, so it is asked afresh.
 * - **The session of a job** POSTs a *verb* to FIX_SESSION_ROUTE. It is known by its pane, then its lineage, then the one job
 *   that holds that lineage. A verb from the session of a `starting` job proves that it is up, so the job works from then on.
 * - **Who is never in a request.** Requests are strict, so one that names a session, an author or a state is refused.
 * - **STOP closes no session.** One that is stopped while it starts may still come up. Its first verb tells it to do nothing.
 * - **Text is data.** The reports, a lesson and the reason of a `cannot` are answered on these routes only: never in a
 *   refusal, the snapshot, an event, a log, a URL, or the name of a branch or a session. Those are named by the job's id.
 * - **An older bridge** answers 404 on these routes. Then there is no FIX to press, and nothing is known to have landed. One
 *   that finishes nothing by itself says no `finish` with what it suggests, and refuses a START that asks for it as `invalid`.
 *
 * Every time is in whole seconds since the epoch, on the bridge's clock.
 */
import { z } from 'zod';

import {
  FINDING_ERROR_MAX,
  FINDING_HISTORY_MAX,
  FINDING_NOTE_MAX_BYTES,
  FINDING_REVISION_RE,
  type FindingStanding,
  finding_evidence_schema,
  finding_fix_schema,
  finding_id_schema,
  finding_link_schema,
  finding_paged,
  finding_record_schema,
  finding_submission_id_schema,
  finding_text_schema,
} from './findings.ts';
import {
  LESSON_ASSIGNMENTS_SHOWN,
  LESSON_HISTORY_PAGE,
  LESSON_REPOSITORY_RE,
  type LessonBack,
  type LessonRecord,
  type LessonState,
  lesson_assignment_schema,
  lesson_entry_schema,
  lesson_id_schema,
  lesson_match_schema,
  lesson_record_schema,
  lesson_source_schema,
} from './lessons.ts';
import { MEMORY_REV_MAX, memory_author_schema, query_fields, query_string } from './shared-memory.ts';

// ── Routes ────────────────────────────────────────────────────────────────────────────────────────────────────

/** GET: the newest job of each subject on a page, a page of jobs, or which repository each subject is about. */
export const FIXES_ROUTE = '/fixes';
/** GET: how many jobs there are of each kind, and the limit. Numbers only. */
export const FIXES_COUNTS_ROUTE = '/fixes/counts';
/** POST: the operator's start, stop, limit and close, with the decision secret. */
export const FIXES_ACTION_ROUTE = '/fixes/action';
/** POST: which fixes have landed. A read, by POST so that no link is in a URL. It asks GitHub, and only when it is asked. */
export const FIXES_LANDED_ROUTE = '/fixes/landed';
/** POST: the verbs of a job's session, known by its pane. */
export const FIX_SESSION_ROUTE = '/fixes/session';
/** The switch, by the name `features.py` gives it: problems are kept under Shared memory. A 503 `off` names it. */
export const FIXES_FEATURE = 'shared_memory';

// ── Bounds ────────────────────────────────────────────────────────────────────────────────────────────────────

/** Subjects in one press or one read: a whole page of problems. */
export const FIX_SUBJECTS_MAX = 100;
/** How many jobs are at work at once: the least, the most, and before the operator sets it. */
export const FIX_LIMIT_MIN = 1;
export const FIX_LIMIT_MAX = 6;
export const FIX_LIMIT_DEFAULT = 3;
/** How often the agent of a job that finishes by itself is asked to repair its pull request. */
export const FIX_REPAIRS_MAX = 2;
/** Links in one read of what has landed. */
export const FIX_LINKS_MAX = 100;
/** A repository's key: a directory's name and a hash. */
export const FIX_REPOSITORY_MAX = 300;
/** Why an agent could not, in UTF-8 bytes. */
export const FIX_REASON_MAX_BYTES = FINDING_NOTE_MAX_BYTES;
/** A `POST` body on any of the routes: FIX_LINKS_MAX of the longest links fit. */
export const FIX_BODY_MAX_BYTES = 256 * 1024;
/** Reports in one brief, and all of them as compact JSON. */
export const FIX_REPORTS_MAX = 100;
export const FIX_REPORTS_MAX_BYTES = 256 * 1024;
/** Jobs the store holds. Nothing is ever evicted to make room. */
export const FIX_JOBS_MAX = 10_000;
export const FIXES_PAGE_DEFAULT = 25;
export const FIXES_PAGE_MAX = 100;

// ── Parts ─────────────────────────────────────────────────────────────────────────────────────────────────────

/** It names the branch and the session too, so it holds nothing of the subject. */
export const FIX_JOB_RE = /^FIX-[0-9a-f]{8}$/;
/**
 * A pull request on GitHub, or a page under it: its owner, its repository and its number. A path with a dot segment after them
 * (`/../`, also percent-encoded or with a backslash) is none: a browser would open another page than the one that was read.
 */
export const FIX_PULL_RE = /^https:\/\/github\.com\/([A-Za-z0-9][A-Za-z0-9_-]{0,99})\/(?!\.{1,2}\/)([A-Za-z0-9._-]{1,100})\/pull\/([1-9][0-9]{0,9})(?![^?#]*[/\\](?:\.|%2[eE]){1,2}(?:[/\\?#]|$))(?:[/?#].*)?$/;
/** A commit on GitHub: its owner, its repository and its hash. The same holds for its path. */
export const FIX_COMMIT_RE = /^https:\/\/github\.com\/([A-Za-z0-9][A-Za-z0-9_-]{0,99})\/(?!\.{1,2}\/)([A-Za-z0-9._-]{1,100})\/commit\/([0-9a-f]{7,40})(?![^?#]*[/\\](?:\.|%2[eE]){1,2}(?:[/\\?#]|$))(?:[/?#].*)?$/;

const distinct = (values: readonly unknown[]) => new Set(values).size === values.length;

export const fix_job_id_schema = z.string().regex(FIX_JOB_RE);
export const fix_subject_schema = z.union([finding_id_schema, lesson_id_schema]);
export const fix_repository_schema = z.string().max(FIX_REPOSITORY_MAX).regex(LESSON_REPOSITORY_RE);
export const fix_reason_schema = finding_text_schema(FIX_REASON_MAX_BYTES);
const subjects_schema = z.array(fix_subject_schema).min(1).max(FIX_SUBJECTS_MAX).refine(distinct, 'a subject is named once');
const at_schema = z.int().min(0).max(MEMORY_REV_MAX);
const seq_schema = z.int().min(1).max(MEMORY_REV_MAX);

export type FixSubjectKind = 'problem' | 'lesson';
export const fix_subject_kind = (subject: string): FixSubjectKind => (subject.startsWith('f-') ? 'problem' : 'lesson');

/** The pull request a link is about, written the one way, so that two links to it are equal. Null: it is not one on GitHub. */
export function fix_pull_request(link: string): string | null {
  const [, owner, name, number] = FIX_PULL_RE.exec(link) ?? [];
  return number === undefined ? null : `https://github.com/${owner}/${name}/pull/${number}`;
}

/** The characters of a commit's whole hash. */
export const FIX_WHOLE_HASH = 40;
/** The commit a link is about, written the one way. Null: it is not one on GitHub, or not its whole hash. */
export function fix_commit(link: string): string | null {
  const [, owner, name, hash] = FIX_COMMIT_RE.exec(link) ?? [];
  return hash?.length === FIX_WHOLE_HASH ? `https://github.com/${owner}/${name}/commit/${hash}` : null;
}

// ── A job ─────────────────────────────────────────────────────────────────────────────────────────────────────

/**
 * `ready`: it named its pull request, or the commit that had fixed it. `cannot`: it said why not. `ended`: its session is gone and it named nothing.
 * `stopped`: by the operator.
 */
export const FIX_STATES = ['queued', 'starting', 'working', 'ready', 'cannot', 'ended', 'stopped'] as const;
export type FixState = (typeof FIX_STATES)[number];
/** The states a job can still leave by itself. */
export const FIX_UNSETTLED = ['queued', 'starting', 'working'] as const satisfies readonly FixState[];
/** The ones that count against the limit. */
export const FIX_AT_WORK = ['starting', 'working'] as const satisfies readonly FixState[];

/**
 * Every change a job can make. The bridge's own: `claim` (its turn has come and it takes a new session's lineage, on disk
 * before anything is started), `up` (that session is there), `lost` (it never came), `gone` (it was there, and is not any
 * more). A tmux that cannot be read is none of these. `ready` and `cannot` are its session's. `stop` is the operator's: of a
 * `ready` job it sets the pull request aside, which one that was closed unmerged needs before FIX can be pressed again.
 */
export const FIX_CHANGES: Readonly<Record<FixEvent, Readonly<Partial<Record<FixState, FixState>>>>> = {
  claim: { queued: 'starting' },
  up: { starting: 'working' },
  lost: { starting: 'queued' },
  gone: { working: 'ended' },
  ready: { working: 'ready' },
  cannot: { working: 'cannot' },
  stop: { queued: 'stopped', starting: 'stopped', working: 'stopped', ready: 'stopped' },
};
export type FixEvent = 'claim' | 'up' | 'lost' | 'gone' | 'ready' | 'cannot' | 'stop';

/** The state `event` leaves a job in, or null when it does not apply to `state`. */
export function fix_next_state(state: FixState, event: FixEvent): FixState | null {
  return FIX_CHANGES[event][state] ?? null;
}

/** Where a subject stands: a problem by `finding_problem`, a lesson by `fix_lesson_standing`. */
export type FixStanding = FindingStanding | LessonState | LessonBack;
/** A lesson's state, or where one that came back stands. The bridge asks it in the transaction that starts a job, never the page. */
export const fix_lesson_standing = ({ state, back }: Pick<LessonRecord, 'state' | 'back'>): FixStanding => back ?? state;
/** The standings a job can be started from. In any other the subject is settled, or is a draft. */
export const FIX_STARTS = ['came_back', 'fix_waits', 'open', 'deferred', 'kept', 'paused', 'applied_came_back', 'applied_fix_waits'] as const satisfies readonly FixStanding[];
/** Those in which the pull request of a `ready` job is what the subject waits with. After a reopen, or once it came back, it is not. */
export const FIX_READY_HOLDS = ['fix_waits', 'kept', 'paused', 'applied_fix_waits'] as const satisfies readonly FixStanding[];

const is_one_of = (names: readonly string[], value: string) => names.includes(value);

/** Whether a job can be started on a subject that no job holds. */
export const fix_can_start = (standing: FixStanding): boolean => is_one_of(FIX_STARTS, standing);

/** Whether a job keeps another from being started on its subject. Of a lesson, ask it of the newest job alone (file header). */
export function fix_job_holds(state: FixState, standing: FixStanding): boolean {
  return is_one_of(FIX_UNSETTLED, state) || (state === 'ready' && is_one_of(FIX_READY_HOLDS, standing));
}

/**
 * Why a queued job did not start when its turn came. `no_account`: none can run a turn now. `no_worktrees`: the worktree
 * plugin is not there. `not_served`: the plugin does not serve its repository. `failed`: the start itself did. The last four are of a
 * problem that was only ever seen in pull requests, by their reviewer, so the default branch has nothing to fix yet: `pull_open`
 * while one of them is open. Else `pull_elsewhere` when one was merged into another branch and is not in the default branch yet: if
 * that branch is squashed or rebased, GitHub never says that it is. `pull_closed` when every one was closed and not merged.
 * `pull_unknown` while GitHub has not said of one where it stands. None of them keeps another job waiting, and `start_now` ends each.
 */
export const FIX_HELD = ['no_account', 'no_worktrees', 'not_served', 'failed', 'pull_open', 'pull_closed', 'pull_elsewhere', 'pull_unknown'] as const;
export type FixHeld = (typeof FIX_HELD)[number];
/** The holds that end when a pull request lands, or when the operator says `start_now`. */
export const FIX_PULL_HOLDS = ['pull_open', 'pull_closed', 'pull_elsewhere', 'pull_unknown'] as const satisfies readonly FixHeld[];

/** What a job's session does now: `asks` is a question or a permission it waits for, `gone` is no session. */
export const FIX_SESSION_STATES = ['busy', 'asks', 'idle', 'gone'] as const;
export type FixSessionState = (typeof FIX_SESSION_STATES)[number];

/**
 * What a `ready` job that finishes by itself waits for, and the bridge sees to it. `turn`: its session's turn has to end.
 * `checks`: they run, or GitHub is still working out whether it merges. `repairing`: its agent was asked to repair it, and has
 * to say `ready` again. `merging`: the merge was sent, and is not proven yet.
 */
export const FIX_WAITS_ITSELF = ['turn', 'checks', 'repairing', 'merging'] as const;
/**
 * What it waits for the operator with. Most of them end by themselves when what they name does, or with another `ready`.
 *
 * - Its session: `asks` a question. `no_checkmark`: nothing has judged a turn that ended after `ready`. `flagged`: something did,
 *   and the turn has a ⚠️. `not_ready_again`: it was asked to repair and said no `ready` after that.
 * - Its pull request: `head_unknown`: nobody could read its commit when `ready` was said. `pushed`: it has another commit since.
 *   `not_own`: it is in another repository, from another branch or into another one than the bridge made for the job.
 *   `own_checks`: it changes what its checks take their verdict from. `draft`. `closed`: and not merged. `merged`: at another commit than
 *   that of `ready`. One that the operator merged at that commit goes on as if the bridge had.
 * - Its merge: `failing` checks or a `conflict`, with nobody left to repair it. `gave_up`: after FIX_REPAIRS_MAX repairs.
 *   `never_started`: it has no checks, where others have. `blocked`: a rule of the repository, a review for one. `refused`: GitHub
 *   did not take the merge. `github`: it cannot say.
 * - Its problem, before the merge or after it: `decided` by the operator, `other_fix`: it waits with another one,
 *   `came_back`, `grouped` with others or taken apart, `new_report`: since the first `ready`. `full`: its history has no room.
 */
export const FIX_WAITS_OPERATOR = [
  'asks', 'no_checkmark', 'flagged', 'not_ready_again',
  'head_unknown', 'pushed', 'not_own', 'own_checks', 'draft', 'closed', 'merged',
  'failing', 'conflict', 'gave_up', 'never_started', 'blocked', 'refused', 'github',
  'decided', 'other_fix', 'came_back', 'grouped', 'new_report', 'full',
] as const;
export type FixWait = (typeof FIX_WAITS_ITSELF)[number] | (typeof FIX_WAITS_OPERATOR)[number];

/** How a job finishes by itself. `asked_at` is the START time for an existing fix or the time a merge was requested. */
export const fix_finish_schema = z
  .object({
    asked_at: at_schema,
    /** Of a `ready` job. Null: nothing was looked at yet, or it is resolved. With `merged_at`: why the problem was not resolved. */
    waits: z.enum([...FIX_WAITS_ITSELF, ...FIX_WAITS_OPERATOR]).nullable(),
    repairs: z.int().min(0).max(FIX_REPAIRS_MAX),
    /** When the merge was proven: by the bridge, at the commit of the last `ready`, and on the default branch. */
    merged_at: at_schema.nullable(),
    /** When the problem was resolved, by itself. */
    resolved_at: at_schema.nullable(),
  })
  .refine(({ waits, merged_at, resolved_at }) => resolved_at === null || (merged_at !== null && waits === null), { path: ['resolved_at'], message: 'a problem is resolved once its fix has merged' });
export type FixFinish = z.infer<typeof fix_finish_schema>;

export const fix_job_schema = z
  .object({
    id: fix_job_id_schema,
    /** Its place in the store, given once: a page is newest first by it, and the queue is oldest first. */
    seq: seq_schema,
    /** As it was started. The finding may be grouped under another head since. */
    subject: fix_subject_schema,
    repository: fix_repository_schema,
    state: z.enum(FIX_STATES),
    /** Null: it waits for its turn, or is not queued. */
    held: z.enum(FIX_HELD).nullable(),
    /**
     * Its session, from the claim on. The name and `now` are read from the live sessions for each reply and never stored.
     * `now` is null when they could not be read. Of a session that is gone the name is the one it was started with.
     */
    session: memory_author_schema.extend({ now: z.enum(FIX_SESSION_STATES).nullable() }).nullable(),
    /** `ready`'s pull request, as `fix_pull_request` writes it. With `proof` its commit, as `fix_commit` does. One that was set aside keeps it. */
    pr: finding_link_schema.refine((link) => fix_pull_request(link) === link || fix_commit(link) === link, 'a pull request or a commit, written the one way').nullable(),
    /** The agent's own words for why the commit fixes the problem. Absent: `pr` is a pull request, or null. */
    proof: fix_reason_schema.optional(),
    /** The agent's own words with `cannot`. */
    reason: fix_reason_schema.nullable(),
    /** When it was queued, when its session was claimed, and when it was settled. */
    at: at_schema,
    started_at: at_schema.nullable(),
    settled_at: at_schema.nullable(),
    /** Null: it ends in its pull request, and the operator does the rest. Absent: a bridge that finishes nothing by itself. */
    finish: fix_finish_schema.nullable().optional(),
  })
  .superRefine((job, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: 'custom', path: [path], message });
    const { state } = job;
    if (state !== 'stopped' && (state === 'queued') !== (job.session === null)) issue('session', 'a job has a session once it is claimed');
    if ((job.session === null) !== (job.started_at === null)) issue('started_at', 'a job starts with its session');
    if (is_one_of(FIX_UNSETTLED, state) !== (job.settled_at === null)) issue('settled_at', 'a settled job says when');
    if (state === 'ready' ? job.pr === null : job.pr !== null && state !== 'stopped') issue('pr', 'a ready job, or one that was, has a pull request');
    if ((job.proof !== undefined) !== (job.pr !== null && fix_commit(job.pr) !== null)) issue('proof', 'a commit, and no pull request, comes with its proof');
    if (job.proof !== undefined && fix_subject_kind(job.subject) === 'lesson') issue('proof', 'only a problem is fixed by a commit');
    if ((state === 'cannot') !== (job.reason !== null)) issue('reason', 'an agent that cannot says why');
    if (job.held !== null && state !== 'queued') issue('held', 'only a queued job is held');
    if (job.finish && fix_subject_kind(job.subject) === 'lesson') issue('finish', 'only the fix of a problem finishes by itself');
    if (job.finish && job.finish.waits !== null && state !== 'ready') issue('finish', 'only a ready job waits to be finished');
  });
export type FixJob = z.infer<typeof fix_job_schema>;

// ── An action: POST /fixes/action ─────────────────────────────────────────────────────────────────────────────

/**
 * Start a job on each subject. `if_rev` is the rev of the head finding or of the lesson that was read. The repository is the
 * suggested one or the operator's choice, and is always named: a press starts nothing in a place it did not show. `finish`: each
 * job that it makes finishes by itself. It is said or left out, and problems alone can be asked for so.
 */
export const fix_start_schema = z
  .strictObject({
    action: z.literal('start'),
    press: finding_submission_id_schema,
    subjects: z
      .array(z.strictObject({ id: fix_subject_schema, if_rev: z.int().min(1).max(FINDING_HISTORY_MAX), repository: fix_repository_schema }))
      .min(1)
      .max(FIX_SUBJECTS_MAX)
      .refine((subjects) => distinct(subjects.map(({ id }) => id)), 'a subject is named once'),
    finish: z.literal(true).optional(),
  })
  .refine(({ finish, subjects }) => finish === undefined || subjects.every(({ id }) => fix_subject_kind(id) === 'problem'), { path: ['finish'], message: 'only the fix of a problem finishes by itself' });
export type FixStart = z.infer<typeof fix_start_schema>;
/** Stop one job. One that is stopped already stays so, and that is no refusal. */
export const fix_stop_schema = z.strictObject({ action: z.literal('stop'), job: fix_job_id_schema });
/** Stop every job that is queued, and none that is at work. */
export const fix_stop_queued_schema = z.strictObject({ action: z.literal('stop_queued') });
/**
 * Have a queued job wait for no pull request, from now on and also in a later bridge: the operator knows better where the problem
 * is. What else holds it still does, and its turn has to come. One that has started stays as it is, and that is no refusal.
 */
export const fix_start_now_schema = z.strictObject({ action: z.literal('start_now'), job: fix_job_id_schema });
/** How many jobs are at work at once, from now on. */
export const fix_limit_schema = z.strictObject({ action: z.literal('limit'), limit: z.int().min(FIX_LIMIT_MIN).max(FIX_LIMIT_MAX) });
/** Close the sessions of settled jobs: those that are idle and still their job's own. The worktrees stay. */
export const fix_close_sessions_schema = z.strictObject({
  action: z.literal('close_sessions'),
  jobs: z.array(fix_job_id_schema).min(1).max(FIX_SUBJECTS_MAX).refine(distinct, 'a job is named once'),
});
/** Have a problem's job finish by itself, or not. It can be asked until the job has merged, or is over. The same again changes nothing. */
export const fix_finish_action_schema = z.strictObject({ action: z.literal('finish'), job: fix_job_id_schema, on: z.boolean() });
/** Take it away from every job that has not merged. */
export const fix_finish_off_schema = z.strictObject({ action: z.literal('finish_off') });

export const FIX_ACTIONS = ['start', 'stop', 'stop_queued', 'start_now', 'limit', 'close_sessions', 'finish', 'finish_off'] as const;
export const fix_action_schema = z.discriminatedUnion('action', [
  fix_start_schema,
  fix_stop_schema,
  fix_stop_queued_schema,
  fix_start_now_schema,
  fix_limit_schema,
  fix_close_sessions_schema,
  fix_finish_action_schema,
  fix_finish_off_schema,
]);
export type FixAction = z.infer<typeof fix_action_schema>;

/**
 * What became of one subject of a `start`. `queued`: it has a new job. Each other one made nothing, and they are asked in this
 * order. `off`: a lesson, while lessons are off. `unknown_subject`: no such finding or lesson. `has_job`: a job holds it.
 * `stale_rev`: it moved past `if_rev`. `bad_state`: it is settled, a draft, or a finding that is no head.
 * `unknown_repository`: the worktree plugin serves no such one. `full`: there is no room for a job, or for the claim it would end with.
 */
export const FIX_OUTCOMES = ['queued', 'off', 'unknown_subject', 'has_job', 'stale_rev', 'bad_state', 'unknown_repository', 'full'] as const;
export type FixOutcome = (typeof FIX_OUTCOMES)[number];

export const fix_started_schema = z
  .object({ subject: fix_subject_schema, outcome: z.enum(FIX_OUTCOMES), /** The new job, or the one that holds the subject. */ job: fix_job_schema.nullable() })
  .refine(({ outcome, job }) => (outcome === 'queued' || outcome === 'has_job') === (job !== null), { path: ['job'], message: 'a job that was made, or that is in the way' });
export type FixStarted = z.infer<typeof fix_started_schema>;

/** 200 for `start`, one for each subject and in their order, also when no job was made. `replayed`: this press was here before. */
export const fix_start_reply_schema = z.object({ ok: z.literal(true), subjects: z.array(fix_started_schema).min(1).max(FIX_SUBJECTS_MAX), replayed: z.boolean() });
export type FixStartReply = z.infer<typeof fix_start_reply_schema>;
/** 200 for `stop`: the job as it stands after it. */
export const fix_stop_reply_schema = z.object({ ok: z.literal(true), job: fix_job_schema });
export type FixStopReply = z.infer<typeof fix_stop_reply_schema>;
const count_schema = z.int().min(0).max(FIX_JOBS_MAX);
/** 200 for `stop_queued`: how many it stopped. */
export const fix_stop_queued_reply_schema = z.object({ ok: z.literal(true), stopped: count_schema });
export type FixStopQueuedReply = z.infer<typeof fix_stop_queued_reply_schema>;
/** 200 for `start_now`: the job as it stands after it. */
export const fix_start_now_reply_schema = fix_stop_reply_schema;
export type FixStartNowReply = z.infer<typeof fix_start_now_reply_schema>;
/** 200 for `limit`. */
export const fix_limit_reply_schema = z.object({ ok: z.literal(true), limit: fix_limit_schema.shape.limit });
export type FixLimitReply = z.infer<typeof fix_limit_reply_schema>;
/** 200 for `close_sessions`: the jobs whose session was closed, and those whose session is open still. One that was gone is in neither. */
export const fix_closed_reply_schema = z.object({ ok: z.literal(true), closed: z.array(fix_job_id_schema).max(FIX_SUBJECTS_MAX), left: z.array(fix_job_id_schema).max(FIX_SUBJECTS_MAX) });
export type FixClosedReply = z.infer<typeof fix_closed_reply_schema>;
/** 200 for `finish`: the job as it stands after it. */
export const fix_finish_reply_schema = fix_stop_reply_schema;
export type FixFinishReply = z.infer<typeof fix_finish_reply_schema>;
/** 200 for `finish_off`: from how many it was taken away, and the jobs whose merge was sent already. */
export const fix_finish_off_reply_schema = z.object({ ok: z.literal(true), off: count_schema, left: z.array(fix_job_id_schema).max(FIX_JOBS_MAX) });
export type FixFinishOffReply = z.infer<typeof fix_finish_off_reply_schema>;

// ── A verb: POST /fixes/session ───────────────────────────────────────────────────────────────────────────────

/** Read the whole job. It can be read again, also once it is `ready`. */
export const fix_brief_schema = z.strictObject({ verb: z.literal('brief') });
/** The pull request is open and its checks are what they should be. The same one again is no second claim. */
const fix_ready_pull_schema = z.strictObject({ verb: z.literal('ready'), pr: finding_link_schema });
/**
 * The problem is fixed already, by a commit that went to the default branch with no pull request. It is taken only once GitHub
 * shows it there (`not_landed`), so the job is an already merged one from then on. `proof` is what the agent saw.
 */
const fix_ready_commit_schema = z.strictObject({ verb: z.literal('ready'), commit: finding_link_schema, proof: fix_reason_schema });
export const fix_ready_schema = z.union([fix_ready_pull_schema, fix_ready_commit_schema]);
/** It ends with no pull request, and `reason` says why. The same words again are the same end. */
export const fix_cannot_schema = z.strictObject({ verb: z.literal('cannot'), reason: fix_reason_schema });

export const FIX_VERBS = ['brief', 'ready', 'cannot'] as const;
export const fix_verb_schema = z.union([fix_brief_schema, fix_ready_pull_schema, fix_ready_commit_schema, fix_cannot_schema]);
export type FixVerb = z.infer<typeof fix_verb_schema>;

/** One report of a problem: a finding of it, or a repeat of one. It says nothing of who wrote it or in which run. */
export const fix_report_schema = z.object({
  finding: finding_id_schema,
  at: finding_record_schema.shape.created_at,
  description: finding_record_schema.shape.description,
  impact: finding_record_schema.shape.impact,
  evidence: z.array(finding_evidence_schema),
  next_check: finding_record_schema.shape.next_check,
  /** The pull request it was seen in, and the commit of it that was read: it brought the problem in, so it is no fix of it. Absent: it was seen in none. */
  pull: z.object({ url: finding_link_schema, revision: z.string().regex(FINDING_REVISION_RE) }).optional(),
});
export type FixReport = z.infer<typeof fix_report_schema>;

const { shape: assigned } = lesson_assignment_schema;
/**
 * A lesson as its job reads it, the newest history and steps first. `given` is where it was given. That a step went without,
 * and how many did, is not said: an arm is no news to an agent (lessons.ts).
 */
export const fix_lesson_schema = z.object({
  lesson: lesson_record_schema.refine(({ runs }) => runs === undefined, { path: ['runs'], message: 'counts the steps that went without' }),
  source: lesson_source_schema,
  history: z.array(lesson_entry_schema).min(1).max(LESSON_HISTORY_PAGE),
  /** Of one that came back: the reports, newest first, that the problems it was learned from got since it was applied. `left_out` did not fit. */
  since: z.object({ reports: z.array(fix_report_schema).max(FIX_REPORTS_MAX), left_out: z.int().min(0).max(MEMORY_REV_MAX) }).optional(),
  given: z.array(z.object({ run: assigned.run, step: assigned.step, title: assigned.title, at: assigned.at, match: lesson_match_schema })).max(LESSON_ASSIGNMENTS_SHOWN),
});
export type FixLesson = z.infer<typeof fix_lesson_schema>;

/**
 * 200 for `brief`: what the brief is about, all of it data. Its words, its order and the rules under it are the bridge's
 * (`bridge/tldrack/fixes/brief.py`), which prints each text here so that it cannot pass for one of them.
 */
export const fix_brief_reply_schema = z
  .object({
    ok: z.literal(true),
    job: fix_job_id_schema,
    repository: fix_repository_schema,
    /** The reports as they are now: the head's own first, then the newest first. `left_out` did not fit. */
    problem: z.object({ reports: z.array(fix_report_schema).min(1).max(FIX_REPORTS_MAX), left_out: z.int().min(0).max(MEMORY_REV_MAX), fix: finding_fix_schema.nullable() }).nullable(),
    lesson: fix_lesson_schema.nullable(),
  })
  .refine(({ problem, lesson }) => (problem === null) !== (lesson === null), { path: ['problem'], message: 'a job is about a problem or a lesson' });
export type FixBriefReply = z.infer<typeof fix_brief_reply_schema>;
/** 200 for `ready`: the pull request or the commit as it is kept. */
export const fix_ready_reply_schema = z.object({ ok: z.literal(true), job: fix_job_id_schema, pr: finding_link_schema, replayed: z.boolean() });
export type FixReadyReply = z.infer<typeof fix_ready_reply_schema>;
/** 200 for `cannot`. */
export const fix_cannot_reply_schema = z.object({ ok: z.literal(true), job: fix_job_id_schema, replayed: z.boolean() });
export type FixCannotReply = z.infer<typeof fix_cannot_reply_schema>;

// ── Landed: POST /fixes/landed ────────────────────────────────────────────────────────────────────────────────

/**
 * `landed`: it is on the default branch of its repository. A pull request that was merged into another branch is `open` until
 * that commit is there. `closed`: it was closed and not merged. `unknown` is never read as any of the others. Landed is final,
 * so the bridge keeps it. The rest is asked again, after a pause.
 */
export const FIX_LANDED_STATES = ['landed', 'open', 'closed', 'unknown'] as const;
export type FixLandedState = (typeof FIX_LANDED_STATES)[number];

/**
 * Why it is not known. The first three are read from the link, and nothing is asked. `not_github`: another host, which is never
 * opened. `not_a_change`: neither a pull request nor a commit. `no_repository`: a bare commit, and no repository the bridge
 * serves was named with it. `no_gh`: `gh` is not installed. `signed_out`: it has no login. `not_readable`: that login cannot
 * see it, or it is not there. `too_slow`: no answer in time. `later`: this read had asked enough. `failed`: anything else.
 */
export const FIX_UNKNOWN_REASONS = ['not_github', 'not_a_change', 'no_repository', 'no_gh', 'signed_out', 'not_readable', 'too_slow', 'later', 'failed'] as const;
export type FixUnknownReason = (typeof FIX_UNKNOWN_REASONS)[number];

const ref_schema = finding_fix_schema.shape.ref;
/** The fixes to ask about: `ref` as a finding, a lesson or a job has it. `repository` is where a bare commit would be. */
export const fix_landed_request_schema = z.strictObject({
  fixes: z
    .array(z.strictObject({ ref: ref_schema, repository: fix_repository_schema.optional() }))
    .min(1)
    .max(FIX_LINKS_MAX)
    .refine((fixes) => distinct(fixes.map(({ ref, repository }) => JSON.stringify([ref, repository]))), 'a fix is asked about once'),
});
export type FixLandedRequest = z.infer<typeof fix_landed_request_schema>;

export const fix_landed_schema = z
  .object({ ref: ref_schema, state: z.enum(FIX_LANDED_STATES), reason: z.enum(FIX_UNKNOWN_REASONS).nullable() })
  .refine(({ state, reason }) => (state === 'unknown') === (reason !== null), { path: ['reason'], message: 'what is unknown, and nothing else, says why' });
export type FixLanded = z.infer<typeof fix_landed_schema>;
/** 200 for what has landed: one for each fix that was asked about, in that order. */
export const fix_landed_reply_schema = z.object({ fixes: z.array(fix_landed_schema).min(1).max(FIX_LINKS_MAX) });
export type FixLandedReply = z.infer<typeof fix_landed_reply_schema>;

/** What to ask GitHub about: a pull request, or a commit whose `repository` is null when only its hash is known. */
export type FixChange = { kind: 'pull'; repository: string; number: number } | { kind: 'commit'; repository: string | null; commit: string };
/** What a fix's `ref` names, or the reason that it is no change to ask about. */
export function fix_change(ref: string): FixChange | Extract<FixUnknownReason, 'not_github' | 'not_a_change'> {
  const pull = FIX_PULL_RE.exec(ref);
  if (pull !== null) return { kind: 'pull', repository: `${pull[1]}/${pull[2]}`, number: Number(pull[3]) };
  const commit = FIX_COMMIT_RE.exec(ref);
  if (commit !== null) return { kind: 'commit', repository: `${commit[1]}/${commit[2]}`, commit: commit[3]! };
  if (FINDING_REVISION_RE.test(ref)) return ref.startsWith('sha256:') ? 'not_a_change' : { kind: 'commit', repository: null, commit: ref };
  return ref.startsWith('https://github.com/') ? 'not_a_change' : 'not_github';
}

// ── Reads ─────────────────────────────────────────────────────────────────────────────────────────────────────

/** `?subjects=a,b,…`: the newest job of each. A problem is named by its head. */
export const fix_subjects_request_schema = z.strictObject({ subjects: subjects_schema });
/** `?suggest=a,b,…`: which repository each is about. It may look into the repositories, so a page asks when FIX is pressed. */
export const fix_suggest_request_schema = z.strictObject({ suggest: subjects_schema });
/** `?checks=a,b,…`: whether the pull requests of each repository get checks. It asks GitHub, so a page asks before START and no sooner. */
export const fix_checks_request_schema = z.strictObject({ checks: z.array(fix_repository_schema).min(1).max(FIX_SUBJECTS_MAX).refine(distinct, 'a repository is named once') });
/** `?[subject=][&state=][&limit=][&before=]`: jobs, newest first; `before` is the last reply's `next_before`, a `seq`. */
export const fix_page_request_schema = z.strictObject({
  subject: fix_subject_schema.optional(),
  state: z.enum(FIX_STATES).optional(),
  limit: z.int().min(1).max(FIXES_PAGE_MAX).default(FIXES_PAGE_DEFAULT),
  before: seq_schema.optional(),
});
export const fix_read_request_schema = z.union([fix_subjects_request_schema, fix_suggest_request_schema, fix_checks_request_schema, fix_page_request_schema]);
export type FixReadRequest = z.infer<typeof fix_read_request_schema>;
export type FixReadRequestInput = z.input<typeof fix_read_request_schema>;

/** A `GET /fixes` request from its query string: owned by shared-memory.ts `query_fields` — see the note there. */
export function parse_fixes_query(params: URLSearchParams): z.ZodSafeParseResult<FixReadRequest> {
  const raw = query_fields(params, ['limit', 'before']);
  for (const name of ['subjects', 'suggest', 'checks']) {
    const list = raw[name];
    // One given twice is a list already, which must not pass for the subjects of one.
    if (list !== undefined) raw[name] = typeof list === 'string' ? list.split(',') : null;
  }
  return fix_read_request_schema.safeParse(raw);
}

/** The query string (no `?`) for any of the four reads. What is undefined is left out. */
export function fixes_query(request: FixReadRequestInput): string {
  if ('subjects' in request) return query_string({ subjects: request.subjects.join(',') });
  if ('checks' in request) return query_string({ checks: request.checks.join(',') });
  return query_string('suggest' in request ? { suggest: request.suggest.join(',') } : request);
}

/** 200 for `subjects`: `subject` is the one that was asked about. One that never had a job is left out. */
export const fix_subjects_reply_schema = z
  .object({ jobs: z.array(z.object({ subject: fix_subject_schema, job: fix_job_schema })).max(FIX_SUBJECTS_MAX) })
  .refine(({ jobs }) => distinct(jobs.map(({ subject }) => subject)), 'a subject has one newest job');
export type FixSubjectsReply = z.infer<typeof fix_subjects_reply_schema>;

/**
 * 200 for `suggest`, one for each subject and in their order. Null: the bridge cannot tell, so the operator picks one of
 * `repositories`, all that a job can work in. It is no guess: a lesson's is its own, and a problem's is one its reports agree on.
 * `finish`: a START may ask for a job that finishes by itself. Absent: this bridge has none of that.
 */
export const fix_suggest_reply_schema = z
  .object({ suggested: z.array(z.object({ subject: fix_subject_schema, repository: fix_repository_schema.nullable() })).max(FIX_SUBJECTS_MAX), repositories: z.array(fix_repository_schema).refine(distinct, 'a repository is there once'), finish: z.literal(true).optional() })
  .refine(({ suggested, repositories }) => suggested.every(({ repository }) => repository === null || repositories.includes(repository)), { path: ['suggested'], message: 'a job can work in what is suggested' });
export type FixSuggestReply = z.infer<typeof fix_suggest_reply_schema>;

/**
 * 200 for `checks`, one for each repository and in their order. False: its pull requests get none, so a job that finishes by
 * itself there merges on the ✅ alone, and the page says so before START. Null: GitHub cannot say, or it is not there.
 */
export const fix_checks_reply_schema = z.object({ checks: z.array(z.object({ repository: fix_repository_schema, checks: z.boolean().nullable() })).min(1).max(FIX_SUBJECTS_MAX) });
export type FixChecksReply = z.infer<typeof fix_checks_reply_schema>;

/** 200 for a page. `next_before` is null when this page reached the oldest job. With `subject`, a problem's jobs are those about any of its findings. */
export const fix_page_reply_schema = z
  .object({ jobs: z.array(fix_job_schema).max(FIXES_PAGE_MAX), next_before: seq_schema.nullable() })
  .refine(({ jobs, next_before }) => finding_paged(jobs.map(({ seq }) => seq), next_before), 'a page is newest first by seq, and its cursor is its last seq');
export type FixPageReply = z.infer<typeof fix_page_reply_schema>;

/**
 * 200 for the counts. Strict, as findings.ts `finding_counts_reply_schema` is — see the note there. `working` is every job at
 * work. `ready` and `short` count subjects that still wait, each by its newest job: one that holds it with a pull request,
 * or one that `cannot` or `ended`. What the operator stopped waits for nobody, and is in none of them.
 */
export const fix_counts_reply_schema = z.strictObject({ queued: count_schema, working: count_schema, ready: count_schema, short: count_schema, limit: fix_limit_schema.shape.limit });
export type FixCounts = z.infer<typeof fix_counts_reply_schema>;

// ── Refusals ──────────────────────────────────────────────────────────────────────────────────────────────────

/**
 * Every refusal of a whole request, with its status; each one stored nothing and started nothing. What is wrong with one
 * subject of a `start` is its outcome instead (FIX_OUTCOMES). A request that parses is asked in this order.
 *
 * - `invalid`: it does not parse. `off`: the switch FIXES_FEATURE.
 * - `not_operator`: an action without the decision secret. `no_job`: a verb from a pane that has no job.
 * - `press_conflict`: this press was used for other subjects. `unknown_job`: no such job.
 * - `job_over`: a verb of a session whose job `cannot`, `ended` or was `stopped`. It should do no more. `state` says which.
 * - `bad_state`: a `stop` of a job that `cannot` or `ended`, a `start_now` of one that is over, a `cannot` after `ready`, or a `finish` that is new to a job that has
 *   merged, is over, or is a lesson's. A `ready` with a commit of a lesson's job.
 * - `merging`: a `finish` taken away while the merge is on its way, and nobody can say what came of it.
 * - `not_a_pull_request`: `ready` with a link that is not one on GitHub. `other_pull_request`: the job is ready with another
 *   one, which `pr` names. `not_a_commit`: `ready` with a commit's link that is not one on GitHub, or not its whole hash.
 * - `not_landed`: that commit is in another repository than the job's, is not on the default branch, or GitHub does not say.
 * - `full`: the finding or the lesson took the last claim it may while the session worked.
 */
export const FIX_REFUSALS = {
  invalid: 400,
  not_operator: 403,
  no_job: 403,
  press_conflict: 409,
  other_pull_request: 409,
  merging: 409,
  unknown_job: 422,
  job_over: 422,
  bad_state: 422,
  not_a_pull_request: 422,
  not_a_commit: 422,
  not_landed: 422,
  off: 503,
  full: 507,
} as const;
export type FixRefusal = keyof typeof FIX_REFUSALS;

/** Any refusal. One made before the route's own checks (an Origin, a missing database) may carry no `code`. `feature` comes with `off`. */
export const fix_error_reply_schema = z.object({
  ok: z.literal(false).optional(),
  code: z.enum(Object.keys(FIX_REFUSALS) as [FixRefusal, ...FixRefusal[]]).optional(),
  feature: z.string().max(80).optional(),
  state: z.enum(FIX_STATES).optional(),
  pr: finding_link_schema.optional(),
  error: z.string().max(FINDING_ERROR_MAX),
});
export type FixErrorReply = z.infer<typeof fix_error_reply_schema>;
