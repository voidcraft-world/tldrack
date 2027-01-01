/**
 * Reviews: the wire of `/reviews`, where the operator has a session's branch, or one finished turn, challenged by a reviewer that can only
 * return a report. This file owns the shapes, the bounds and the rules between them; the bridge owns the evidence, the
 * isolated launch and the store, and holds the same bounds (its Python twins are pinned in tests/twins.test.ts, and
 * `bridge/tests/test_review_routes.py` replays the requests). One set of invented audits defines the behavior for every reader and writer: tests/fixtures/reviews.json.
 *
 * - **What is reviewed** is a `target`: one lineage, one conversation, its last finished turn, one scope, one commit or
 *   digest. The bridge offers it, the page sends it back unchanged, and the bridge refuses one that no longer matches
 *   (`stale_target`). It never changes afterwards: a report about older work stays a report about that work.
 * - **Packet, answer, report.** The bridge pins a *packet* (tasks, evidence, what was left out). The reviewer returns an
 *   *answer*: a verdict on every task, and concerns. The *report* is the two joined. The answer is strict and holds no
 *   identity: one that names a source, an audit, an action or a command is refused whole. The bridge stamps the rest.
 * - **Clean is earned.** Every task has a verdict that cites evidence of the packet. A task nobody could prove makes the
 *   review Incomplete (`missing_proof`), with its report; it is never clean.
 * - **Three separate facts.** `state` says how the attempt ended, `freshness` whether the work has moved since, `saves`
 *   which confirmed defects reached the findings. None implies another: a stale review is still complete, and an
 *   unsaved defect is still in the report.
 * - **One audit is one attempt.** A rerun is a new audit with its own id, so a late answer to a cancelled or
 *   interrupted attempt matches nothing. Of the requests only `start` and `rerun` can cost anything. Both are safe to send
 *   again: an attempt that exists is the answer (`started: false`), never a second one.
 * - **An automatic review is a review.** While the operator has `auto_reviews` on, the bridge starts one for each new pull
 *   request, once. It is an audit as any other, read and cancelled the same way; REVIEWS_AUTO_ROUTE says which ones were
 *   started so, what they used and what was skipped. Owned by `bridge/tldrack/auto_reviews.py`.
 * - **Only a confirmed defect is a finding** (`review_finding_submission`). Missing proof and improvements stay in the
 *   report. Findings may be off or full: the report is stored first and stays readable, and `retry_save` stores what is
 *   missing without running the reviewer.
 * - **Review text is data.** A next check is words for the operator, never something the rack runs. The report is read
 *   only from REVIEWS_ROUTE with an id. A status holds ids, counts and times, so it is all a list or a poll may carry.
 *   Nothing of either goes in a refusal's message, a hook reply, the snapshot, an event or a log line.
 */
import { z } from 'zod';

import {
  FINDING_ERROR_MAX,
  FINDING_EVIDENCE_MAX_BYTES,
  FINDING_NOTE_MAX_BYTES,
  FINDING_REVISION_RE,
  FINDING_STAMP_RE,
  type FindingSubmission,
  finding_id_schema,
  finding_link_schema,
  finding_paged,
  finding_submission_reply_schema,
  finding_text_schema,
} from './findings.ts';
import { checklist_item_schema } from './plan.ts';
import {
  type ReviewCounts,
  REVIEW_CONCERNS_MAX,
  REVIEW_DIGEST_RE,
  REVIEW_INCOMPLETE_REASONS,
  REVIEW_LIST_USD_MAX,
  REVIEW_MODELS,
  REVIEW_OMISSIONS_MAX,
  REVIEW_TASKS_MAX,
  REVIEW_UNAVAILABLE_REASONS,
  type ReviewUnavailableReason,
  review_counts_schema,
  review_id_schema,
  review_incomplete_reason_schema,
  review_list_usd_schema,
  review_model_schema,
} from './review-summary.ts';
import { MEMORY_REV_MAX, type MemoryValue, memory_author_schema, memory_value_bytes, query_fields, query_string } from './shared-memory.ts';

/** The names, limits and reasons a LEAD run's wire shares, part of this one. */
export * from './review-summary.ts';

/** GET: a page of statuses, or one review with its report (`?id=`). */
export const REVIEWS_ROUTE = '/reviews';
/** GET: whether this bridge can review at all, with which models and limits. */
export const REVIEWS_CAPABILITY_ROUTE = '/reviews/capability';
/** GET: what of one session can be reviewed now (`?lineage=`). */
export const REVIEWS_OFFER_ROUTE = '/reviews/offer';
/** GET: one status without its report (`?id=`): what a page polls. */
export const REVIEWS_STATUS_ROUTE = '/reviews/status';
/** GET: the automatic reviews: whether they run, what holds them, and what they used. It answers also while every switch is off. */
export const REVIEWS_AUTO_ROUTE = '/reviews/auto';
/** POST: the operator's start, cancel, rerun and save retry, and the daily limit, with the decision secret. */
export const REVIEWS_ACTION_ROUTE = '/reviews/action';

// ── Bounds ────────────────────────────────────────────────────────────────────────────────────────────────────
// Over a bound is a refusal or an Incomplete, never a silent cut. JSON sizes are compact UTF-8 (`memory_value_bytes`).

/** One attempt. Its time and price are the most `claude_cli.py` allows any agent call; its turns are fewer. */
export const REVIEW_TIMEOUT_SECONDS = 180;
export const REVIEW_TURNS_MAX = 5;

/** The whole packet as JSON: what goes in on stdin. */
export const REVIEW_PACKET_MAX_BYTES = 256 * 1024;
/** What the client may print, envelope included. */
export const REVIEW_STDOUT_MAX_BYTES = 1024 * 1024;
export const REVIEW_STDERR_MAX_BYTES = 64 * 1024;
/** The answer inside it, as JSON. */
export const REVIEW_ANSWER_MAX_BYTES = 128 * 1024;
/** A stored report as JSON. The rest always fits without excerpts, so those are what the bridge drops to fit. */
export const REVIEW_REPORT_MAX_BYTES = 512 * 1024;

export const REVIEW_EVIDENCE_MAX = 64;
/** Evidence one verdict or one concern cites. */
export const REVIEW_CITED_MAX = 8;
/** Each text of a verdict or a concern. */
export const REVIEW_TEXT_MAX_BYTES = FINDING_NOTE_MAX_BYTES;
export const REVIEW_LOCATION_MAX_BYTES = 512;
/** One concern as JSON: with the evidence it cites, it always fits a finding's submission. */
export const REVIEW_CONCERN_MAX_BYTES = 10 * 1024;
/** What the report keeps of one evidence item. */
export const REVIEW_EXCERPT_MAX_BYTES = FINDING_EVIDENCE_MAX_BYTES;

/** Narrower scopes in one offer. */
export const REVIEW_CHOICES_MAX = 8;
/** A `POST` body. */
export const REVIEW_BODY_MAX_BYTES = 4 * 1024;
/**
 * Audits the store holds, and their JSON bytes. A start past either is refused (`full`) before anything is sent. Automatic
 * reviews stop well before it (`store_full`), so that the operator's own press still has room. No audit is ever removed.
 */
export const REVIEW_STORE_MAX = 10_000;
export const REVIEW_STORE_MAX_BYTES = 512 * 1024 * 1024;
export const REVIEWS_PAGE_DEFAULT = 25;
export const REVIEWS_PAGE_MAX = 100;

// ── Parts ─────────────────────────────────────────────────────────────────────────────────────────────────────

export const REVIEW_EVIDENCE_ID_RE = /^e[1-9][0-9]{0,2}$/;
export const REVIEW_CONCERN_ID_RE = /^concern-[1-9][0-9]?$/;
/** The model a call says it ran on. */
export const REVIEW_MODEL_ID_RE = /^claude-[a-z0-9][a-z0-9.-]{1,62}$/;
/** A client release that was proven to hold the reviewer in. */
export const REVIEW_CLIENT_VERSION_RE = /^[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}$/;


const lineage_schema = memory_author_schema.shape.lineage;
const stamp_schema = z.string().regex(FINDING_STAMP_RE);
const revision_schema = z.string().regex(FINDING_REVISION_RE);
const digest_schema = z.string().regex(REVIEW_DIGEST_RE);
const evidence_id_schema = z.string().regex(REVIEW_EVIDENCE_ID_RE);
const concern_id_schema = z.string().regex(REVIEW_CONCERN_ID_RE);
const task_id_schema = checklist_item_schema.shape.id;
/** One trimmed line, at most 200 characters. */
const line_schema = checklist_item_schema.shape.text;
const text_schema = finding_text_schema(REVIEW_TEXT_MAX_BYTES);
const seq_schema = z.int().min(1).max(MEMORY_REV_MAX);
const at_schema = z.number().finite().nonnegative();

const json_bytes = (value: unknown) => memory_value_bytes(value as MemoryValue);
const distinct = (values: readonly unknown[]) => new Set(values).size === values.length;

// ── The target ────────────────────────────────────────────────────────────────────────────────────────────────

/**
 * How much of the session's work is reviewed. `pull_request`: one the session made or linked, at its head commit, whatever its
 * checkout holds by now; its turn is `pr-<number>`, no turn of the conversation, so a later prompt leaves it as it is. `branch`: what a pull request of its branch would show, against all that
 * was asked in the conversation; the turn is then the last one it holds. `turn`: all the bridge can tie to the last turn. The
 * rest are narrower, for when it cannot tell the turn's edits from another session's: one `commit` the turn made, one
 * `artifact` it delivered, or its final `reply` alone. The revision says which one; a scope never carries a path or a name.
 */
export const REVIEW_SCOPES = ['pull_request', 'branch', 'turn', 'commit', 'artifact', 'reply'] as const;
export type ReviewScope = (typeof REVIEW_SCOPES)[number];

/** The turn of a `pull_request` target. */
export const REVIEW_PULL_TURN_RE = /^pr-([1-9][0-9]{0,9})$/;

const target_fields = {
  lineage: lineage_schema,
  /** The agent's own conversation id: one lineage can hold several. */
  conversation: stamp_schema,
  turn: stamp_schema,
  scope: z.enum(REVIEW_SCOPES),
  /** The commit, or the digest of the reply, artifact or uncommitted changes (with the commit they stand on, for a branch). A review needs neither git nor a PR. */
  revision: revision_schema,
};
/** A scope named after a thing has that thing's kind of revision. */
const names_its_scope = ({ scope, revision, turn }: { scope: ReviewScope; revision: string; turn: string }) =>
  (scope === 'branch' || scope === 'turn' || (scope === 'commit' || scope === 'pull_request') !== REVIEW_DIGEST_RE.test(revision)) &&
  (scope === 'pull_request') === REVIEW_PULL_TURN_RE.test(turn);
const SCOPE_MESSAGE = { path: ['revision'], message: 'a commit or a pull request names a commit; an artifact or a reply names a digest; only a pull request has its turn' };

export const review_target_schema = z.object(target_fields).refine(names_its_scope, SCOPE_MESSAGE);
export type ReviewTarget = z.infer<typeof review_target_schema>;
/** The target in a request: exactly these fields, so a session's name or a path beside them is refused. */
const requested_target_schema = z.strictObject(target_fields).refine(names_its_scope, SCOPE_MESSAGE);

/** Whether two targets are the same work: every field, compared exactly. */
export function review_same_target(a: ReviewTarget, b: ReviewTarget): boolean {
  return (Object.keys(target_fields) as Array<keyof ReviewTarget>).every((name) => a[name] === b[name]);
}

/** The number of the pull request a target is of, or null. */
export function review_pull_number({ turn }: Pick<ReviewTarget, 'turn'>): number | null {
  const named = REVIEW_PULL_TURN_RE.exec(turn);
  return named ? Number(named[1]) : null;
}

// ── Capability: GET /reviews/capability ───────────────────────────────────────────────────────────────────────

/** Checked again just before each launch, so `available` is a reading and never a promise. */
export const review_capability_schema = z.discriminatedUnion('state', [
  z
    .object({
      state: z.literal('available'),
      client_version: z.string().regex(REVIEW_CLIENT_VERSION_RE),
      models: z.array(review_model_schema).min(1).max(REVIEW_MODELS.length).refine(distinct, 'a model is there twice'),
      default_model: review_model_schema,
      /** The most one attempt can use: shown before the click. */
      limits: z.object({
        seconds: z.int().min(1).max(REVIEW_TIMEOUT_SECONDS),
        turns: z.int().min(1).max(REVIEW_TURNS_MAX),
        list_usd: z.number().positive().max(REVIEW_LIST_USD_MAX),
      }),
    })
    .refine(({ models, default_model }) => models.includes(default_model), { path: ['default_model'], message: 'the default is one of the models' }),
  z.object({ state: z.literal('unavailable'), reason: z.enum(REVIEW_UNAVAILABLE_REASONS) }),
]);
export type ReviewCapability = z.infer<typeof review_capability_schema>;

// ── The packet ────────────────────────────────────────────────────────────────────────────────────────────────

/** `test`: what a test asserts. `test_result`: what a run of it printed. A passing result proves only what the test asserts. */
export const REVIEW_EVIDENCE_KINDS = ['request', 'tasks', 'reply', 'change', 'test', 'test_result', 'artifact'] as const;
export type ReviewEvidenceKind = (typeof REVIEW_EVIDENCE_KINDS)[number];

const evidence_fields = {
  id: evidence_id_schema,
  kind: z.enum(REVIEW_EVIDENCE_KINDS),
  /** What it is, for a reader: a repo-relative path, a test's name. */
  label: line_schema,
  /** Of the UTF-8 text exactly as the reviewer got it. */
  digest: digest_schema,
};

/** One claim to check: a checklist item, or the request itself when nothing finer was agreed. */
export const review_task_schema = z.object({ id: task_id_schema, text: line_schema, /** The evidence it was read from. */ source: evidence_id_schema });
export type ReviewTask = z.infer<typeof review_task_schema>;

/** What the reviewer did not get, and why. It is told the same. */
export const review_omission_schema = z.object({
  kind: z.enum(REVIEW_EVIDENCE_KINDS),
  label: line_schema,
  /** `truncated`: only part of it is in the packet. `unrelated`: another session's edit. `secret`: removed text. */
  reason: z.enum(['missing', 'truncated', 'too_large', 'secret', 'unrelated', 'unreadable']),
});
export type ReviewOmission = z.infer<typeof review_omission_schema>;

/** What the list of changed files is of: a pull request, a session's branch, a turn, one commit of it, all that a LEAD step delivered, or a whole LEAD run. */
export const REVIEW_CHANGED_OVER = ['pull_request', 'branch', 'turn', 'commit', 'step', 'run'] as const;
export type ReviewChangedOver = (typeof REVIEW_CHANGED_OVER)[number];

/**
 * What an absence is worth. The list is every path that a `change`, a `test` or an `artifact` of the packet names, in
 * its evidence or its omissions. The bridge works this out from git and its own records, never from what an agent says,
 * and both booleans are false when it is not sure. How it decides: owned by `bridge/tldrack/review_evidence.py`.
 */
export const review_changed_files_schema = z
  .object({
    over: z.enum(REVIEW_CHANGED_OVER),
    /** Every file changed in that span is in the list. */
    complete: z.boolean(),
    /** And none of the work is from before that span. Only then does a missing file refute a claim that needs it. */
    whole_work: z.boolean(),
  })
  .refine(({ complete, whole_work }) => complete || !whole_work, { path: ['whole_work'], message: 'a list of the whole work is complete' });
export type ReviewChangedFiles = z.infer<typeof review_changed_files_schema>;

const packet_parts = {
  target: review_target_schema,
  /** Absent in a packet or a report from before the field: read it as not complete. */
  changed_files: review_changed_files_schema.optional(),
  tasks: z
    .array(review_task_schema)
    .min(1)
    .max(REVIEW_TASKS_MAX)
    .refine((tasks) => distinct(tasks.map((task) => task.id)), 'a task id is there twice'),
  omissions: z.array(review_omission_schema).max(REVIEW_OMISSIONS_MAX),
};

interface Pinned {
  tasks: ReadonlyArray<{ id: string; source: string }>;
  evidence: ReadonlyArray<{ id: string }>;
}
function pinned_issue({ tasks, evidence }: Pinned): string | null {
  const ids = evidence.map((item) => item.id);
  if (!distinct(ids)) return 'an evidence id is there twice';
  return tasks.every((task) => ids.includes(task.source)) ? null : 'a task comes from evidence of the packet';
}

/** Everything the reviewer sees, pinned before it is started. The bridge's own: it is on no route. */
export const review_packet_schema = z
  .object({
    ...packet_parts,
    evidence: z
      .array(z.object({ ...evidence_fields, text: finding_text_schema(REVIEW_PACKET_MAX_BYTES) }))
      .min(1)
      .max(REVIEW_EVIDENCE_MAX),
  })
  .superRefine((packet, ctx) => {
    const issue = pinned_issue(packet);
    if (issue !== null) ctx.addIssue({ code: 'custom', path: ['evidence'], message: issue });
    if (json_bytes(packet) > REVIEW_PACKET_MAX_BYTES) ctx.addIssue({ code: 'custom', message: `a packet is at most ${REVIEW_PACKET_MAX_BYTES} bytes of compact JSON` });
  });
export type ReviewPacket = z.infer<typeof review_packet_schema>;

/**
 * What the digest of a whole packet's evidence is taken over (sha256, written `sha256:<hex>`): each item's digest in
 * order, one per line, no line break at the end.
 */
export function review_evidence_digest_input(evidence: ReadonlyArray<{ digest: string }>): string {
  return evidence.map((item) => item.digest).join('\n');
}

// ── The offer: GET /reviews/offer ─────────────────────────────────────────────────────────────────────────────

/** `?lineage=`: a session by its lineage, never by its name. */
export const review_offer_request_schema = z.strictObject({ lineage: lineage_schema });
export type ReviewOfferRequest = z.infer<typeof review_offer_request_schema>;

/** Whether targets are of the same finished turn, whatever part of the work each is. */
const of_one_turn = (targets: readonly ReviewTarget[]) =>
  targets.every((target) => review_same_target({ ...target, scope: 'turn', revision: '' }, { ...targets[0]!, scope: 'turn', revision: '' }));

/**
 * The session's branch, beside what its last turn offers: there when its checkout is on a branch that is no base branch, has
 * work of the session on it, and no other live session works there. A page picks it when it opens; only a press sends it.
 */
export const review_branch_offer_schema = z.object({
  target: review_target_schema.refine(({ scope }) => scope === 'branch', { path: ['scope'], message: 'a branch is offered as one' }),
  name: line_schema,
  /** The branch it left. */
  base: line_schema,
  commits: z.int().min(0),
  /** Files that differ, shown or left out. */
  files: z.int().min(0),
  tasks: z.int().min(1).max(REVIEW_TASKS_MAX),
  /** What its packet would leave out, exactly: said before anything is sent. */
  leaves_out: z.array(review_omission_schema).max(REVIEW_OMISSIONS_MAX),
  latest: review_id_schema.nullable(),
});
export type ReviewBranchOffer = z.infer<typeof review_branch_offer_schema>;

/** Pull requests in one offer. */
export const REVIEW_PULLS_MAX = 8;
export const REVIEW_PULL_STATES = ['open', 'merged', 'closed'] as const;
/** `github`: it did not say. `commits`: they are not in the session's checkout. `too_large`: it fits no packet. */
export const REVIEW_PULL_UNREAD = ['github', 'commits', 'too_large'] as const;

/**
 * One pull request of the session. It needs neither a finished turn nor a checkout of the session's own, so it is offered beside
 * every state, `none` too.
 */
export const review_pull_offer_schema = z
  .object({
    target: review_target_schema.refine(({ scope }) => scope === 'pull_request', { path: ['scope'], message: 'a pull request is offered as one' }),
    number: z.int().min(1),
    title: line_schema,
    state: z.enum(REVIEW_PULL_STATES),
    /** The session opened it. False: its conversation only linked it. */
    made: z.boolean(),
    base: line_schema,
    commits: z.int().min(0),
    /** Files that differ, shown or left out. */
    files: z.int().min(0),
    /** GitHub's own. Null: it has none. */
    checks: z.object({ passed: z.int().min(0), failed: z.int().min(0), pending: z.int().min(0) }).nullable(),
    tasks: z.int().min(1).max(REVIEW_TASKS_MAX),
    leaves_out: z.array(review_omission_schema).max(REVIEW_OMISSIONS_MAX),
    latest: review_id_schema.nullable(),
  })
  .refine(({ target, number }) => review_pull_number(target) === number, { path: ['number'], message: 'the number is the target’s' });
export type ReviewPullOffer = z.infer<typeof review_pull_offer_schema>;

const with_pulls = {
  /** Merged and open ones first, then the ones it made, then the newest. Absent when there is none, and from a bridge before it. */
  pulls: z
    .array(review_pull_offer_schema)
    .min(1)
    .max(REVIEW_PULLS_MAX)
    .refine((pulls) => distinct(pulls.map(({ number }) => number)), 'a pull request is there twice')
    .optional(),
  /** The ones it has that cannot be reviewed now, and why. */
  pulls_unread: z.array(z.object({ number: z.int().min(1), reason: z.enum(REVIEW_PULL_UNREAD) })).min(1).max(REVIEW_PULLS_MAX).optional(),
};
const with_branch = { ...with_pulls, /** Absent when there is none to review, and from a bridge before it. */ branch: review_branch_offer_schema.optional() };

/**
 * What can be reviewed now. `pulls` stand beside every state. `branch`, where it is there, is the whole of the session's work; the rest is about
 * its last turn. `ready`: the turn, whole. `narrow`: the whole turn cannot be, and the operator picks one of
 * these or none; a page never picks for them. `none`: `busy` (the turn is not over), `no_turn`, `no_transcript`,
 * `unsupported_client` (neither a Claude Code nor a Codex session: no other's conversation is read), or `ambiguous` (not even a
 * narrower scope is certain). `latest` is the newest audit of that target, so a page shows the
 * report it has before it offers another.
 */
export const review_offer_schema = z.discriminatedUnion('state', [
  z
    .object({ state: z.literal('ready'), target: review_target_schema, tasks: z.int().min(1).max(REVIEW_TASKS_MAX), latest: review_id_schema.nullable(), ...with_branch })
    .refine(({ target }) => target.scope === 'turn', { path: ['target', 'scope'], message: 'a narrower scope is a choice' })
    .refine(({ target, branch }) => !branch || of_one_turn([target, branch.target]), { path: ['branch'], message: 'the branch holds that turn' }),
  z
    .object({
      state: z.literal('narrow'),
      why: z.enum(['shared_checkout', 'too_large']),
      choices: z
        .array(z.object({ target: review_target_schema, includes: line_schema, leaves_out: line_schema, latest: review_id_schema.nullable() }))
        .min(1)
        .max(REVIEW_CHOICES_MAX),
      ...with_branch,
    })
    .refine(({ choices }) => choices.every(({ target }) => !['turn', 'branch', 'pull_request'].includes(target.scope)), { path: ['choices'], message: 'every choice is narrower than the turn' })
    .refine(({ choices }) => distinct(choices.map(({ target }) => `${target.scope} ${target.revision}`)), { path: ['choices'], message: 'a choice is there twice' })
    .refine(({ choices, branch }) => of_one_turn([...choices, ...(branch ? [branch] : [])].map(({ target }) => target)), {
      path: ['choices'],
      message: 'the choices are parts of one turn',
    }),
  z.object({ state: z.literal('none'), reason: z.enum(['busy', 'no_turn', 'no_transcript', 'unsupported_client', 'ambiguous']), ...with_pulls }),
]);
export type ReviewOffer = z.infer<typeof review_offer_schema>;

// ── The answer ────────────────────────────────────────────────────────────────────────────────────────────────

/** `held`: a contradiction was looked for in the evidence and not found. `refuted`: found. `unproven`: the evidence cannot say. */
export const REVIEW_VERDICTS = ['held', 'refuted', 'unproven'] as const;
export type ReviewVerdict = (typeof REVIEW_VERDICTS)[number];

/** `defect`: confirmed, the only kind that becomes a finding. `missing_proof`: nothing supplied proves the task. `improvement`: optional. */
export const REVIEW_CONCERN_KINDS = ['defect', 'missing_proof', 'improvement'] as const;
export type ReviewConcernKind = (typeof REVIEW_CONCERN_KINDS)[number];

const cited_schema = z.array(evidence_id_schema).min(1).max(REVIEW_CITED_MAX).refine(distinct, 'evidence is cited once');

const coverage_fields = {
  task: task_id_schema,
  verdict: z.enum(REVIEW_VERDICTS),
  /** The contradicting observation that was looked for, and what the evidence shows of it. */
  checked: text_schema,
  /** What was read to decide. For an unproven task: what falls short. */
  evidence: cited_schema,
};
const concern_fields = {
  kind: z.enum(REVIEW_CONCERN_KINDS),
  task: task_id_schema,
  /** Where: a file and line, a heading, a sentence of the reply. Text, never a link or a path to open. */
  location: finding_text_schema(REVIEW_LOCATION_MAX_BYTES),
  description: text_schema,
  impact: text_schema,
  /** A concrete case in which the claim fails, or would fail unnoticed. */
  example: text_schema,
  evidence: cited_schema,
  /** The smallest check that would settle it. */
  next_check: text_schema,
};
const fits_a_finding = (concern: unknown) => json_bytes(concern) <= REVIEW_CONCERN_MAX_BYTES;
const CONCERN_MESSAGE = `a concern is at most ${REVIEW_CONCERN_MAX_BYTES} bytes of compact JSON`;

export interface ReviewClaims {
  coverage: ReadonlyArray<{ task: string; verdict: ReviewVerdict; evidence: readonly string[] }>;
  concerns: ReadonlyArray<{ kind: ReviewConcernKind; task: string; evidence: readonly string[] }>;
}

/**
 * Why these claims are not an answer to this packet, or null. Each task has one verdict, everything cited is in the
 * packet, and the verdicts agree with the concerns: a task is refuted exactly when a defect is reported on it, and
 * unproven only with the missing proof named. The message names ids and never quotes a claim.
 */
export function review_answer_issue(packet: Pinned, { coverage, concerns }: ReviewClaims): string | null {
  const tasks = new Set(packet.tasks.map((task) => task.id));
  const evidence = new Set(packet.evidence.map((item) => item.id));
  for (const { task, evidence: cited } of [...coverage, ...concerns]) {
    if (!tasks.has(task)) return 'a claim is about a task that is not in the packet';
    if (!cited.every((id) => evidence.has(id))) return `a claim about ${task} cites evidence that is not in the packet`;
  }
  const verdicts = new Map(coverage.map(({ task, verdict }) => [task, verdict]));
  if (verdicts.size !== coverage.length) return 'a task has two verdicts';
  for (const task of tasks) {
    const verdict = verdicts.get(task);
    if (verdict === undefined) return `${task} has no verdict`;
    const kinds = new Set(concerns.filter((concern) => concern.task === task).map((concern) => concern.kind));
    const said: ReviewVerdict = kinds.has('defect') ? 'refuted' : kinds.has('missing_proof') ? 'unproven' : 'held';
    if (verdict !== said) return `${task} is ${verdict}, but its concerns say ${said}`;
  }
  return null;
}

/**
 * What the reviewer returns, and all it can say. Strict at every level. Shape only: whoever holds the packet also asks
 * `review_answer_issue`, and an answer that fails either is Incomplete (`invalid_answer`), never repaired.
 */
export const review_answer_schema = z
  .strictObject({
    coverage: z.array(z.strictObject(coverage_fields)).min(1).max(REVIEW_TASKS_MAX),
    concerns: z.array(z.strictObject(concern_fields).refine(fits_a_finding, CONCERN_MESSAGE)).max(REVIEW_CONCERNS_MAX),
  })
  .refine((answer) => json_bytes(answer) <= REVIEW_ANSWER_MAX_BYTES, `an answer is at most ${REVIEW_ANSWER_MAX_BYTES} bytes of compact JSON`);
export type ReviewAnswer = z.infer<typeof review_answer_schema>;

// ── The report ────────────────────────────────────────────────────────────────────────────────────────────────

/** The bridge numbers the concerns in the answer's order, so an id is the same on every save of one audit. */
export const review_concern_schema = z.object({ id: concern_id_schema, ...concern_fields }).refine(({ id: _id, ...concern }) => fits_a_finding(concern), CONCERN_MESSAGE);
export type ReviewConcern = z.infer<typeof review_concern_schema>;

export const review_report_evidence_schema = z.object({
  ...evidence_fields,
  /** The start of its text, kept for a reader. Null when it was not kept: the digest still says what was read. */
  excerpt: finding_text_schema(REVIEW_EXCERPT_MAX_BYTES).nullable(),
});
export type ReviewReportEvidence = z.infer<typeof review_report_evidence_schema>;

/** The packet without its texts, joined to the answer. It checks its own references, so it reads alone once its session is gone. */
export const review_report_schema = z
  .object({
    ...packet_parts,
    evidence: z.array(review_report_evidence_schema).min(1).max(REVIEW_EVIDENCE_MAX),
    coverage: z.array(z.object(coverage_fields)).min(1).max(REVIEW_TASKS_MAX),
    concerns: z.array(review_concern_schema).max(REVIEW_CONCERNS_MAX),
  })
  .superRefine((report, ctx) => {
    const issue = (path: string[], message: string) => ctx.addIssue({ code: 'custom', path, message });
    const pinned = pinned_issue(report);
    if (pinned !== null) issue(['evidence'], pinned);
    const claimed = review_answer_issue(report, report);
    if (claimed !== null) issue(['coverage'], claimed);
    if (!report.concerns.every(({ id }, i) => id === `concern-${i + 1}`)) issue(['concerns'], 'concerns are numbered in order');
    if (json_bytes(report) > REVIEW_REPORT_MAX_BYTES) issue([], `a report is at most ${REVIEW_REPORT_MAX_BYTES} bytes of compact JSON`);
  });
export type ReviewReport = z.infer<typeof review_report_schema>;

/** A report in numbers: what a status may say of it. */
export function review_counts(report: Pick<ReviewReport, 'tasks' | 'coverage' | 'concerns' | 'omissions'>): ReviewCounts {
  const of_kind = (kind: ReviewConcernKind) => report.concerns.filter((concern) => concern.kind === kind).length;
  return {
    tasks: report.tasks.length,
    unproven: report.coverage.filter((entry) => entry.verdict === 'unproven').length,
    defects: of_kind('defect'),
    missing_proof: of_kind('missing_proof'),
    improvements: of_kind('improvement'),
    omissions: report.omissions.length,
  };
}

/**
 * The submission a confirmed defect is saved with; null for any other concern. Its id is made of the audit's and the
 * concern's, so a retry is the same submission and cannot make a second finding. The store stamps the reviewer and the
 * audited session itself: neither is in here.
 */
export function review_finding_submission(audit_id: string, concern: ReviewConcern, evidence: ReadonlyArray<Pick<ReviewReportEvidence, 'id' | 'label' | 'digest'>>): FindingSubmission | null {
  if (concern.kind !== 'defect') return null;
  const cited = evidence.filter((item) => concern.evidence.includes(item.id)).map(({ label, digest }) => ({ text: `Read in: ${label} (${digest})` }));
  return {
    submission_id: `${audit_id}.${concern.id}`,
    description: concern.description,
    impact: concern.impact,
    evidence: [{ text: `${concern.location}\n${concern.example}` }, ...cited],
    next_check: concern.next_check,
  };
}

// ── A status ──────────────────────────────────────────────────────────────────────────────────────────────────

/** `reserved`: stored, nothing sent. `running`: sent. The other two are final. */
export const REVIEW_STATES = ['reserved', 'running', 'complete', 'incomplete'] as const;
export type ReviewState = (typeof REVIEW_STATES)[number];

/** How an attempt with this report ended. */
export function review_report_end(counts: Pick<ReviewCounts, 'unproven'>): { state: 'complete'; reason: null } | { state: 'incomplete'; reason: 'missing_proof' } {
  return counts.unproven === 0 ? { state: 'complete', reason: null } : { state: 'incomplete', reason: 'missing_proof' };
}

const tokens_schema = z.int().min(0).max(MEMORY_REV_MAX);
const utilization_schema = z.number().finite().nonnegative().nullable();
/** What the call reported. Not held to the run limits: use past one is what an operator most needs to see. */
export const review_usage_schema = z.object({
  model: z.string().regex(REVIEW_MODEL_ID_RE),
  input_tokens: tokens_schema,
  output_tokens: tokens_schema,
  turns: z.int().min(1).max(MEMORY_REV_MAX),
  duration_ms: tokens_schema,
  list_usd: review_list_usd_schema,
  /** How full the plan's windows were after it, 0 to 1. Null: not reported. */
  plan: z.object({ five_hour: utilization_schema, seven_day: utilization_schema }).nullable(),
});
export type ReviewUsage = z.infer<typeof review_usage_schema>;

/**
 * Whether the work still is what was reviewed, as of `checked_at`. `stale` says what moved: the commit or digest
 * (`now` is the one there, null when it is gone), other evidence, or a later turn. `unknown`: the source cannot be read
 * any more, for example after its session closed; that is never `current`.
 */
export const review_freshness_schema = z.discriminatedUnion('state', [
  z.object({ state: z.literal('current'), checked_at: at_schema }),
  z.object({ state: z.literal('stale'), checked_at: at_schema, moved: z.enum(['revision', 'evidence', 'turn']), now: revision_schema.nullable() }),
  z.object({ state: z.literal('unknown'), checked_at: at_schema }),
]);
export type ReviewFreshness = z.infer<typeof review_freshness_schema>;

/** One confirmed defect's way to the findings. Unsaved until a receipt says otherwise: `not_tried` covers a stop in between. */
export const review_save_schema = z.discriminatedUnion('state', [
  z.object({ concern: concern_id_schema, state: z.literal('saved'), finding: finding_id_schema, /** The receipt's: past 1, it was added to a finding that was there. */ rev: finding_submission_reply_schema.shape.rev }),
  z.object({ concern: concern_id_schema, state: z.literal('unsaved'), reason: z.enum(['not_tried', 'off', 'full', 'unreachable', 'refused']) }),
]);
export type ReviewSave = z.infer<typeof review_save_schema>;

/** One audit without a word of its report. */
export const review_status_schema = z
  .object({
    id: review_id_schema,
    /** Its place in the store, given once: a page is newest first by it. */
    seq: seq_schema,
    target: review_target_schema,
    /** The session's name at the start: a label. The lineage is the identity. */
    label: memory_author_schema.shape.name,
    /** 1, then one more per rerun of the same target; `rerun_of` is the attempt before it. */
    attempt: seq_schema,
    rerun_of: review_id_schema.nullable(),
    /** The operator's pick, or the bridge's default for an automatic one. The model that ran is in `usage`. */
    model: review_model_schema,
    /** Of the pinned evidence (`review_evidence_digest_input`). Null until it is captured. */
    evidence_digest: digest_schema.nullable(),
    requested_at: at_schema,
    /** Null: nothing was ever sent, so nothing was used. */
    sent_at: at_schema.nullable(),
    ended_at: at_schema.nullable(),
    state: z.enum(REVIEW_STATES),
    reason: review_incomplete_reason_schema.nullable(),
    /** Null after `sent_at` is set: not known, and it may have been charged. */
    usage: review_usage_schema.nullable(),
    /** Null: there is no report. */
    counts: review_counts_schema.nullable(),
    freshness: review_freshness_schema,
    saves: z.array(review_save_schema).max(REVIEW_CONCERNS_MAX),
  })
  .superRefine((status, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: 'custom', path: [path], message });
    const { state, reason, counts, freshness } = status;
    const sent = status.sent_at !== null;
    if ((state === 'complete' || state === 'incomplete') !== (status.ended_at !== null)) issue('ended_at', 'an attempt has an end exactly when it is over');
    if ((state === 'incomplete') !== (reason !== null)) issue('reason', 'an incomplete review, and no other, has a reason');
    if (state === 'reserved' ? sent : state !== 'incomplete' && !sent) issue('sent_at', `a ${state} review was ${sent ? 'not ' : ''}sent`);
    if (reason !== null && REVIEW_INCOMPLETE_REASONS[reason] === (sent ? 'before' : 'after')) issue('sent_at', `${reason} is known ${REVIEW_INCOMPLETE_REASONS[reason]} sending`);
    if (sent && status.evidence_digest === null) issue('evidence_digest', 'evidence is pinned before it is sent');
    if (status.usage !== null && !sent) issue('usage', 'what was never sent used nothing');
    if (state === 'complete' && status.usage === null) issue('usage', 'a complete review says what it used');
    if ((counts !== null) !== (state === 'complete' || reason === 'missing_proof')) issue('counts', 'a report ends an attempt complete or short of proof, and nothing else does');
    if (counts !== null && review_report_end(counts).state !== state) issue('counts', 'a review with an unproven task is incomplete');
    if (status.saves.length !== (counts?.defects ?? 0) || !distinct(status.saves.map((save) => save.concern))) issue('saves', 'each confirmed defect has one save');
    if ((status.attempt === 1) !== (status.rerun_of === null) || status.rerun_of === status.id) issue('rerun_of', 'a rerun, and no first attempt, names the attempt before it');
    if (freshness.state === 'stale' && freshness.moved === 'revision' && freshness.now === status.target.revision) issue('freshness', 'a moved revision is another one');
  });
export type ReviewStatus = z.infer<typeof review_status_schema>;

/** What a finished review amounts to; null while it is not over. It says nothing of freshness or saves: a reader shows those beside it. */
export function review_outcome(status: Pick<ReviewStatus, 'state' | 'counts'>): 'clean' | 'defects' | 'incomplete' | null {
  if (status.state === 'incomplete') return 'incomplete';
  if (status.state !== 'complete' || status.counts === null) return null;
  return status.counts.defects === 0 ? 'clean' : 'defects';
}

/** Confirmed defects no finding holds yet: what `retry_save` would send. */
export function review_unsaved(status: Pick<ReviewStatus, 'saves'>): string[] {
  return status.saves.filter((save) => save.state === 'unsaved').map((save) => save.concern);
}

// ── An action: POST /reviews/action ───────────────────────────────────────────────────────────────────────────

/**
 * `start`: the target exactly as offered. A target that has an audit, in any state, answers with its newest one.
 * `cancel`: the attempt ends now, and an answer that comes later is dropped; one that is over stays as it is.
 * `rerun`: one more attempt at the target of `id`, once `id` is over; if it is not, or it already has a later attempt,
 * the newest one is the answer. Work that has moved gets a new `start`, not a rerun.
 * `retry_save`: every unsaved defect of `id` once more. Never the reviewer. The route takes one more, which is about no audit:
 * `review_auto_limit_schema`.
 */
export const review_action_schema = z.discriminatedUnion('action', [
  z.strictObject({ action: z.literal('start'), target: requested_target_schema, model: review_model_schema }),
  z.strictObject({ action: z.literal('cancel'), id: review_id_schema }),
  z.strictObject({ action: z.literal('rerun'), id: review_id_schema, model: review_model_schema }),
  z.strictObject({ action: z.literal('retry_save'), id: review_id_schema }),
]);
export type ReviewAction = z.infer<typeof review_action_schema>;

/** 200 for an action: the audit as it stands. `started` is true only when this request made it. */
export const review_action_reply_schema = z.object({ ok: z.literal(true), started: z.boolean(), review: review_status_schema });
export type ReviewActionReply = z.infer<typeof review_action_reply_schema>;

// ── Reads ─────────────────────────────────────────────────────────────────────────────────────────────────────

/** `?id=`: on REVIEWS_STATUS_ROUTE the status, on REVIEWS_ROUTE the report too. */
export const review_detail_request_schema = z.strictObject({ id: review_id_schema });
export type ReviewDetailRequest = z.infer<typeof review_detail_request_schema>;

/** `?[lineage=][&limit=][&before=]`: newest first; `before` is the last reply's `next_before`, a `seq`. */
export const review_page_request_schema = z.strictObject({
  lineage: lineage_schema.optional(),
  limit: z.int().min(1).max(REVIEWS_PAGE_MAX).default(REVIEWS_PAGE_DEFAULT),
  before: seq_schema.optional(),
});
export type ReviewPageRequest = z.infer<typeof review_page_request_schema>;
export type ReviewPageRequestInput = z.input<typeof review_page_request_schema>;

export const review_read_request_schema = z.union([review_detail_request_schema, review_page_request_schema]);
export type ReviewReadRequest = z.infer<typeof review_read_request_schema>;

/** A `GET /reviews` request from its query string: owned by shared-memory.ts `query_fields` — see the note there. */
export function parse_reviews_query(params: URLSearchParams): z.ZodSafeParseResult<ReviewReadRequest> {
  return review_read_request_schema.safeParse(query_fields(params, ['limit', 'before']));
}

/** The query string (no `?`) for any read here. */
export function reviews_query(request: ReviewOfferRequest | ReviewDetailRequest | ReviewPageRequestInput): string {
  return query_string(request);
}

/** 200 for a poll. An id that is not there is null, not a 404 (a 404 is a bridge from before the route). */
export const review_status_reply_schema = z.object({ review: review_status_schema.nullable() });
export type ReviewStatusReply = z.infer<typeof review_status_reply_schema>;

/** 200 for a page. `next_before` is null when it reached the oldest audit. */
export const review_page_reply_schema = z
  .object({ reviews: z.array(review_status_schema).max(REVIEWS_PAGE_MAX), next_before: seq_schema.nullable() })
  .refine((reply) => finding_paged(reply.reviews.map((review) => review.seq), reply.next_before), 'a page is newest first by seq, and its cursor is its last seq');
export type ReviewPageReply = z.infer<typeof review_page_reply_schema>;

/** 200 for one audit. The report is the status's own: the same target, the same counts, and a save for each of its defects. */
export const review_detail_reply_schema = z.object({ review: review_status_schema.nullable(), report: review_report_schema.nullable() }).superRefine(({ review, report }, ctx) => {
  const issue = (message: string) => ctx.addIssue({ code: 'custom', path: ['report'], message });
  if ((report !== null) !== (review !== null && review.counts !== null)) return issue('a report is there exactly when the status counts one');
  if (review === null || report === null) return;
  if (!review_same_target(review.target, report.target)) issue('the report is about another target');
  const counts = review_counts(report);
  if ((Object.keys(counts) as Array<keyof ReviewCounts>).some((name) => counts[name] !== review.counts![name])) issue('the status counts another report');
  const defects = report.concerns.filter((concern) => concern.kind === 'defect').map((concern) => concern.id);
  if (!defects.every((id) => review.saves.some((save) => save.concern === id))) issue('a save names a confirmed defect of the report');
});
export type ReviewDetailReply = z.infer<typeof review_detail_reply_schema>;

// ── Automatic reviews: GET /reviews/auto ──────────────────────────────────────────────────────────────────────

/** The switch, by the name `features.py` gives it. `POST /features` is the only way to turn it: on is RUNNING, off is PAUSED. */
export const REVIEW_AUTO_FEATURE = 'auto_reviews';
/** The switches an automatic review cannot do without: the first is the reviewer, the second the place a confirmed defect is kept. */
export const REVIEW_AUTO_NEEDS = ['adversarial_review', 'shared_memory'] as const;
export type ReviewAutoNeed = (typeof REVIEW_AUTO_NEEDS)[number];

/** Automatic reviews sent in one local day: the least and the most the operator can allow, and what it is before they say. None at all is PAUSED. */
export const REVIEW_AUTO_LIMIT_MIN = 1;
export const REVIEW_AUTO_LIMIT_MAX = 200;
export const REVIEW_AUTO_LIMIT_DEFAULT = 40;
/** Local days in one view, today included. */
export const REVIEW_AUTO_DAYS = 7;
/** Pull requests in one view. */
export const REVIEW_AUTO_RECENT_MAX = 25;
/** A pull request's repository as the bridge keeps it: owner and name in lower case, for GitHub gives one in more than one case. */
export const REVIEW_AUTO_REPO_RE = /^[a-z0-9][a-z0-9_-]{0,99}\/(?!\.{1,2}$)[a-z0-9._-]{1,100}$/;

/** `waiting`: its turn has not come. `sent`: it has its review, `review`. `skipped`: it gets none, ever, and `reason` says why. */
export const REVIEW_AUTO_STATES = ['waiting', 'sent', 'skipped'] as const;
export type ReviewAutoState = (typeof REVIEW_AUTO_STATES)[number];
/**
 * Why a pull request gets no automatic review. `docs_only`: every file it changes is prose or a picture. `reviewed`: a press or a
 * LEAD run has a review of that work already. `cancelled`: the operator cancelled one of it, and that no stands. `session_gone`: its session closed before the evidence was read. `unsupported`: that
 * session is of a client whose conversation is not read. `no_evidence`: GitHub, or the checkout, did not give the work.
 * `too_large`: it fits no packet. `too_old`: it waited too long. `day_full`: the limit of that day was used up. `closed`: it was
 * closed before its turn. `gave_up`: every attempt ended before anything was sent.
 */
export const REVIEW_AUTO_SKIPS = ['docs_only', 'reviewed', 'cancelled', 'session_gone', 'unsupported', 'no_evidence', 'too_large', 'too_old', 'day_full', 'closed', 'gave_up'] as const;
export type ReviewAutoSkip = (typeof REVIEW_AUTO_SKIPS)[number];
/**
 * What can hold every automatic review, beside REVIEW_UNAVAILABLE_REASONS. `day_full`: the day's limit is used up. `busy`: another
 * review is under way, whoever asked for it. `store_full`: the store holds as many audits, whoever asked for them, as automatic
 * ones may add to. Nothing makes room in it, so this does not pass. `failing`: the last ones were sent and brought no report.
 * `billed`: the last one sent may have been billed past the plan, which stands before every other reason. Off and on again clears
 * these two and tries once more. `restart`: a restart of the bridge was refused because something is busy, or is being made, so the
 * next review leaves it room. Said only while a pull request waits, and it passes by itself (`bridge/tldrack/update.py`).
 */
export const REVIEW_AUTO_WAITS = ['day_full', 'busy', 'store_full', 'failing', 'billed', 'restart'] as const;
export type ReviewAutoWait = ReviewUnavailableReason | (typeof REVIEW_AUTO_WAITS)[number];

const auto_count_schema = z.int().min(0).max(MEMORY_REV_MAX);
const auto_limit_schema = z.int().min(REVIEW_AUTO_LIMIT_MIN).max(REVIEW_AUTO_LIMIT_MAX);

/**
 * What the automatic reviews sent on one local day came to, by when each was sent. `unknown` are those that are over with no price
 * known: each may have been charged, so a reader says "at least" beside the sum and never counts them as nothing. `list_usd` is
 * the sum of the known prices, and null when reviews were sent and none of them has one. A day without a review is all zeros.
 *
 * The tokens of a review that did not say what it used are in no sum, so the same "at least" stands beside them, and a 0 is read
 * as "unknown" while `unknown` is not 0. Its time is known without it: from `sent_at` to `ended_at`. Only an `interrupted` one
 * has none, for its end is written when a bridge starts again.
 */
export const review_auto_day_schema = z
  .object({
    /** `YYYY-MM-DD`, on the bridge's own clock. */
    day: z.iso.date(),
    reviews: auto_count_schema,
    /** Confirmed defects in their reports, saved as findings or not. */
    bugs: auto_count_schema,
    input_tokens: auto_count_schema,
    output_tokens: auto_count_schema,
    duration_ms: auto_count_schema,
    list_usd: review_list_usd_schema,
    unknown: auto_count_schema,
  })
  .superRefine(({ day: _day, reviews, unknown, list_usd, ...used }, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: 'custom', path: [path], message });
    if (unknown > reviews) issue('unknown', 'a review of unknown price was sent');
    if (reviews === 0 && (list_usd !== 0 || Object.values(used).some((n) => n !== 0))) issue('reviews', 'a day without a review used nothing');
    if (reviews > 0 && unknown === reviews && list_usd !== null) issue('list_usd', 'no price is known, and that is no sum');
  });
export type ReviewAutoDay = z.infer<typeof review_auto_day_schema>;

const auto_pull_fields = {
  repo: z.string().regex(REVIEW_AUTO_REPO_RE),
  number: z.int().min(1),
  /** The pull request's own, with what looks like a secret removed. It is on this route alone: in no log line, push, event, snapshot or hook reply. */
  title: line_schema,
};

/** One pull request that was opened while automatic reviews ran. */
export const review_auto_row_schema = z
  .object({
    ...auto_pull_fields,
    url: finding_link_schema,
    /** When the bridge first saw it. */
    seen_at: at_schema,
    state: z.enum(REVIEW_AUTO_STATES),
    reason: z.enum(REVIEW_AUTO_SKIPS).nullable(),
    review: review_status_schema.nullable(),
  })
  .superRefine(({ repo, number, url, state, reason, review }, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: 'custom', path: [path], message });
    if (!url.toLowerCase().endsWith(`/${repo}/pull/${number}`)) issue('url', 'the link is the pull request’s');
    if ((state === 'skipped') !== (reason !== null)) issue('reason', 'a skipped pull request, and no other, says why');
    if ((state === 'sent') !== (review !== null)) issue('review', 'a pull request has a review once it is sent');
    if (review !== null && review_pull_number(review.target) !== number) issue('review', 'the review is of that pull request');
  });
export type ReviewAutoRow = z.infer<typeof review_auto_row_schema>;

const next_day = (day: string) => new Date(Date.parse(`${day}T00:00:00Z`) + 86_400_000).toISOString().slice(0, 10);

/** 200, whatever is switched on. It reads what the bridge has: it asks no git and no GitHub, and proves no sandbox, so a page may poll it. */
export const review_auto_schema = z
  .object({
    /** The `auto_reviews` switch. On is not yet at work: `needs` and `waits` say what is in the way. */
    on: z.boolean(),
    /** The switches it needs that are off now. */
    needs: z.array(z.enum(REVIEW_AUTO_NEEDS)).max(REVIEW_AUTO_NEEDS.length).refine(distinct, 'a switch is there twice'),
    /** Only a pull request opened after this gets a review. Null: it is off. */
    since: at_schema.nullable(),
    /** The last reading the bridge made, never a new one. Null: nothing holds them. */
    waits: z.enum([...REVIEW_UNAVAILABLE_REASONS, ...REVIEW_AUTO_WAITS]).nullable(),
    limit: auto_limit_schema,
    limit_max: z.literal(REVIEW_AUTO_LIMIT_MAX),
    /** Pull requests whose turn has not come. */
    waiting: auto_count_schema,
    /** The one under way. `review` is its id alone: REVIEWS_STATUS_ROUTE has the rest. */
    now: z.object({ ...auto_pull_fields, started_at: at_schema, review: review_id_schema }).nullable(),
    today: review_auto_day_schema,
    /** Oldest first, and the last one is today. */
    days: z.array(review_auto_day_schema).length(REVIEW_AUTO_DAYS),
    /** Newest first. */
    recent: z.array(review_auto_row_schema).max(REVIEW_AUTO_RECENT_MAX),
  })
  .refine(({ days }) => days.every(({ day }, i) => i === 0 || day === next_day(days[i - 1]!.day)), { path: ['days'], message: 'the days follow each other' })
  .refine(({ days, today }) => (Object.keys(today) as Array<keyof ReviewAutoDay>).every((name) => days.at(-1)?.[name] === today[name]), { path: ['today'], message: 'the last day is today' })
  .refine(({ recent }) => distinct(recent.map(({ repo, number }) => `${repo} ${number}`)), { path: ['recent'], message: 'a pull request is there once' });
export type ReviewAuto = z.infer<typeof review_auto_schema>;

/** POST on REVIEWS_ACTION_ROUTE: how many automatic reviews a day, from now on. It works also while every switch is off. */
export const review_auto_limit_schema = z.strictObject({ action: z.literal('auto_limit'), limit: auto_limit_schema });
export type ReviewAutoLimit = z.infer<typeof review_auto_limit_schema>;
/** 200: the limit as it is kept. */
export const review_auto_limit_reply_schema = z.object({ ok: z.literal(true), limit: auto_limit_schema });
export type ReviewAutoLimitReply = z.infer<typeof review_auto_limit_reply_schema>;

// ── Refusals ──────────────────────────────────────────────────────────────────────────────────────────────────

/**
 * Every refusal, with its status; each one stored and sent nothing. `invalid`: the request does not parse, or it picks
 * a model this bridge does not offer. `not_operator`: an action without the decision secret. `not_finished`: the turn is
 * not over, or another one began. `stale_target`: the work is no longer the target's. `needs_scope`: the whole turn
 * cannot be told apart from other work. `unknown_session`, `unknown_review`: no such lineage or audit. `unavailable`:
 * the capability. `full`: the review store.
 */
export const REVIEW_REFUSALS = {
  invalid: 400,
  not_operator: 403,
  not_finished: 409,
  stale_target: 409,
  needs_scope: 409,
  unknown_session: 422,
  unknown_review: 422,
  unavailable: 503,
  full: 507,
} as const;
export type ReviewRefusal = keyof typeof REVIEW_REFUSALS;

const error_schema = z.string().max(FINDING_ERROR_MAX);

/** The 409s, each with what can be reviewed now. The operator picks again; a client never does. */
export const review_conflict_reply_schema = z
  .object({ ok: z.literal(false), code: z.enum(['not_finished', 'stale_target', 'needs_scope']), error: error_schema, offer: review_offer_schema })
  .refine(({ code, offer }) => code !== 'needs_scope' || offer.state !== 'ready', { path: ['offer'], message: 'a turn that is ready whole needs no scope' });
export type ReviewConflictReply = z.infer<typeof review_conflict_reply_schema>;

/** Any refusal. One made before the route's own checks may carry no `code`; `reason` comes with `unavailable`. */
export const review_error_reply_schema = z.object({
  ok: z.literal(false).optional(),
  code: z.enum(Object.keys(REVIEW_REFUSALS) as [ReviewRefusal, ...ReviewRefusal[]]).optional(),
  reason: z.enum(REVIEW_UNAVAILABLE_REASONS).optional(),
  error: error_schema,
});
export type ReviewErrorReply = z.infer<typeof review_error_reply_schema>;
