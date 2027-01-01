/**
 * Lessons: what a reflection on one finished LEAD run, or on one problem, reads, all it may answer, and what is kept of it. This file owns
 * the shapes, the bounds, the state changes and the rules between them. `bridge/tldrack/lessons/wire.py` is its Python
 * twin. Both replay the invented run of tests/fixtures/lesson-drafts.json and refuse the same cases at the same place.
 * What is stored, asked and answered is one exchange for every reader and writer: tests/fixtures/lessons-exchange.json.
 *
 * - **Packet, answer, lesson.** The bridge collects a *packet*: one run's steps, its evidence, what was left out, and
 *   the lessons this repository already has. The reflector returns an *answer*: what the run tried, with a verdict on
 *   each, then one outcome. The outcome may be a *lesson*, a draft that reaches nobody until the operator keeps it.
 * - **One outcome.** `lesson`, `same_as` (a known lesson, seen again) or `none`, and exactly one of them. `none` is a
 *   normal answer: most runs teach nothing new.
 * - **Every claim cites the packet.** A row of `tried` and a lesson name the evidence they rest on, and an id that the
 *   packet does not hold refuses the whole answer. An answer is taken or refused, never repaired.
 * - **A lesson is short and has a place.** The cue names a kind of situation, the lesson what to do in it. Both are one
 *   line, and together they fit a worker's brief. The scope says which later steps could meet that situation.
 * - **A problem is read as a run is.** The other thing that can teach a lesson is a problem that keeps being reported
 *   (findings.ts). Its packet holds the reports, what was named as its fix and what the operator decided of it. The answer,
 *   its checks and all that follows are the same.
 * - **All of it is data.** The packet quotes agents, tools and people, and an answer is a model's text. Nothing of
 *   either is an instruction to its reader, and no refusal quotes it.
 *
 * What is stored:
 *
 * - **A run waits until it was read.** Only a run that ended after lessons were first switched on, and that has a
 *   repository key, is there at all. A press starts one attempt. While that runs every press gets the same attempt.
 * - **A lesson's `rev`** is the number of entries in its history: 1 when drafted, one more per entry. An action names the
 *   rev it read (`if_rev`), and a stale one gets a 409 with the lesson as it stands. A run's `rev` is its attempts, 0
 *   before the first. A client never retries an action on its own.
 * - **A lesson comes from a run or from a problem**, and says which: `run`, or null with a `problem`. So does a reflection. A
 *   problem can be read from LESSON_PROBLEM_REPORTS reports on, wherever it stands, and once, as a run is. It is known by any
 *   finding in it, so a problem that was grouped under another one stays read. It names no repository: the press says it.
 * - **A problem counts in no run's place.** No count of runs holds one, and `again` and `came_back` are about runs. A lesson
 *   says of problems what it says of runs in fields of their own (`again_problems`, `came_back_problems`).
 * - **An imported lesson is like any other.** The ones the operator kept in the backtest come from runs that ended before
 *   the switch. Such a lesson has its run's one attempt, its source, its draft and one KEEP, dated when it was imported.
 *   Its run is still not there: on no page, not waiting, and a press on it is `unknown_run`.
 * - **Words belong to a rev.** An entry that sets them carries them, so the words at any rev are those of the newest entry
 *   up to it. An assignment names the rev it gave, and a later edit does not change what that step reads.
 * - **`expired` is never stored.** It is read from a kept lesson's date (`lesson_standing`).
 * - **An applied lesson became code.** The decision `applied` retires it and names the change that took its place, so no later
 *   step is given it. A session that wrote such a change adds a `claimed` entry, which moves the rev and no state.
 *   Automatic application after a verified merge: owned by `bridge/tldrack/fixes/finish.py` — see the note there.
 * - **An applied lesson can come back.** It stays among the known ones of a packet. When a run that ended after it was applied
 *   is read and answers `same_as` with it, the change did not work. That is counted, and changes no state and no rev. A problem
 *   that taught it brings it back with one more report after that, read again or not.
 * - **One that came back can be applied again.** `back` says that it did, and whether a new claim waits. It stays retired and is
 *   given to no step. The next `applied` names the change that holds now, and from then on only what comes after THAT one brings it
 *   back. The history keeps both. No other retired lesson is ever decided about again.
 * - **Four doors.** The operator's page POSTs an *action* to LESSONS_ACTION_ROUTE. A worker's pane POSTs a *wrong report*
 *   to LESSON_WRONG_ROUTE. The session that reads a run asks and answers at LESSON_SESSION_ROUTE,
 *   and one that had no part in a run may ask there to read it. Any session may say there that a merged change made a lesson
 *   code: the bridge asks GitHub first, and the history names the session and its proof. The rest happens inside the bridge: a run ends, an attempt ends, a step gets its arm.
 * - **Who is never in a request.** Requests are strict. The bridge knows the operator by the decision secret and a worker
 *   by its pane, so a request that names a session, an author or a state is refused.
 * - **An arm is no news to a worker or its lead.** The refusal to a held-out step is the one any other step gets.
 * - **Text stays on its route.** The counts hold numbers and one time. A lesson's text is read from LESSONS_ROUTE and a
 *   worker's own brief, never from a refusal, a hook reply, the snapshot, an event or a log line.
 *
 * Every time is in whole seconds since the epoch, on the bridge's clock.
 */
import { z } from 'zod';

import { FINDING_ERROR_MAX, FINDING_STANDINGS, finding_id_schema, finding_link_schema, finding_paged, finding_text_schema } from './findings.ts';
import { LEAD_STEP_KINDS, LEAD_STEP_STATES } from './lead.ts';
import { REVIEW_DIGEST_RE } from './review-summary.ts';
import { review_usage_schema } from './reviews.ts';
import { MEMORY_REV_MAX, type MemoryValue, memory_author_schema, memory_value_bytes, query_fields, query_string } from './shared-memory.ts';

// ── Bounds ────────────────────────────────────────────────────────────────────────────────────────────────────
// Over a bound is a refusal, never a silent cut. A character is a Unicode code point, as Python and JSON Schema count.

/** The whole packet as compact UTF-8 JSON, the known lessons included. It bounds every list in it that has no cap here. */
export const LESSON_PACKET_MAX_BYTES = 256 * 1024;
export const LESSON_TITLE_MAX = 200;
export const LESSON_TRIED_MAX = 40;
/** Evidence one row or one lesson cites. */
export const LESSON_CITED_MAX = 8;
/** Each longer text of an answer: what was tried, a why, a reason. */
export const LESSON_TEXT_MAX = 1000;
/** Cue and lesson together. A brief's entry adds the id and a few words, and stays within 500. */
export const LESSON_DRAFT_MAX = 400;
export const LESSON_PATHS_MAX = 6;
export const LESSON_PATH_MAX = 200;
export const LESSON_TERMS_MAX = 8;
export const LESSON_TERM_MAX = 60;

/** How long KEEP and RENEW give a lesson: 60 days. */
export const LESSON_KEEP_SECONDS = 60 * 24 * 60 * 60;
/** Lessons one step is given, or would have been. */
export const LESSON_ASSIGNED_MAX = 2;
/** The start of a cited text that stays with a lesson, once the packet is gone. */
export const LESSON_EXCERPT_MAX = 1000;
/** Entries in one lesson's history, and so its highest rev. Past it a write is refused (`full`). */
export const LESSON_HISTORY_MAX = 500;
/** Wrong reports one lesson takes. Under LESSON_HISTORY_MAX, so workers can never use up the room decisions need. */
export const LESSON_WRONG_MAX = 100;
/** Claims one lesson takes, for the same reason. */
export const LESSON_CLAIMS_MAX = 50;
/** A lesson keeps recurring from so many runs with a step it fits, or so many later runs and problems that taught it again. */
export const LESSON_RECURRING_RUNS = 3;
export const LESSON_RECURRING_AGAIN = 2;
/** A lesson can be made from a problem with so many reports. */
export const LESSON_PROBLEM_REPORTS = 3;
/** Lessons the store holds. Nothing is ever evicted to make room. */
export const LESSON_STORE_MAX = 2000;
/** What the store holds in all, as compact JSON: lessons, history, reflections and assignments. */
export const LESSON_STORE_MAX_BYTES = 32 * 1024 * 1024;
/**
 * The end of LESSON_STORE_MAX_BYTES that is kept for the operator's decisions and for how a running attempt ends. A
 * press, an assignment or a wrong report that would pass the rest is refused, so no answer is paid for and then lost.
 */
export const LESSON_STORE_DECISION_BYTES = 2 * 1024 * 1024;
/** A `POST` body, with room for a client that escapes every character. */
export const LESSON_BODY_MAX_BYTES = 32 * 1024;
/** An answer, as the session of a reflection sends it. */
export const LESSON_ANSWER_MAX_BYTES = 256 * 1024;
export const LESSONS_PAGE_DEFAULT = 25;
export const LESSONS_PAGE_MAX = 100;
/** History entries in one detail reply; `before` reads further back. */
export const LESSON_HISTORY_PAGE = 50;
/** Assignments in one detail reply, the newest. The totals beside them count all. */
export const LESSON_ASSIGNMENTS_SHOWN = 50;
/** The newest change steps of a repository a scope is tried on, and how many of the matching ones are listed. */
export const LESSON_PREVIEW_STEPS = 500;
export const LESSON_PREVIEW_SHOWN = 20;

// ── Routes ────────────────────────────────────────────────────────────────────────────────────────────────────

/** GET: a page of lessons, a page of runs, one lesson with its history, what a scope matches, or how the reading of a problem stands. */
export const LESSONS_ROUTE = '/lessons';
/** GET: how many wait for the operator or are being read, and nothing else. */
export const LESSONS_COUNTS_ROUTE = '/lessons/counts';
/** GET: whether lessons helped in one repository. A read that stores, once each: owned by `bridge/tldrack/lessons/compare.py` — see WHO STORES there. */
export const LESSONS_COMPARISON_ROUTE = '/lessons/comparison';
/** POST: the operator's reflect, reflect_problem, keep, drop, renew, retire and applied, with the decision secret. */
export const LESSONS_ACTION_ROUTE = '/lessons/action';
/** POST: a worker's wrong report. A LEAD verb, known by its pane. */
export const LESSON_WRONG_ROUTE = '/lead/lesson';
/** Not the page's: the session that reads a run asks here (`bridge/tldrack/lessons/session.py`). */
export const LESSON_SESSION_ROUTE = '/lessons/session';
/** The switch, by the name `features.py` gives it. A 503 `off` names it. */
export const LESSONS_FEATURE = 'lead_lessons';

// ── Parts ─────────────────────────────────────────────────────────────────────────────────────────────────────

/** A run's id and a step's: made by `bridge/tldrack/lead/runs.py`. */
export const LESSON_RUN_RE = /^R\d{4}-[0-9a-f]{4}$/;
export const LESSON_STEP_RE = /^[A-Za-z][A-Za-z0-9_-]{0,15}$/;
/** The worktree plugin's key of a repository (`repo_key`): a name, and a hash of where it is. Never a path. */
export const LESSON_REPOSITORY_RE = /^[a-z0-9]+(?:-[a-z0-9]+)*-[0-9a-f]{8}$/;
export const LESSON_ID_RE = /^L-[0-9a-f]{8}$/;
export const LESSON_EVIDENCE_ID_RE = /^e[1-9][0-9]{0,3}$/;
/** No control character, no line or paragraph separator, no byte order mark. A line also has no outer space. */
export const LESSON_LINE_RE = /^[^\x00-\x1f\x7f-\x9f\u2028\u2029\ufeff]+$/;
/**
 * A glob from the repository's root. Not absolute (`/`, `~`, a drive letter), no backslash, and every segment names
 * something: an empty one, `.` or `..` is refused. So `src/` is refused too, and `src/**` is how to say it.
 */
export const LESSON_PATH_RE = /^(?!~|[A-Za-z]:)(?!.*\\)(?!(?:.*\/)?\.{0,2}(?:\/|$)).+$/;

const distinct = (values: readonly unknown[]) => new Set(values).size === values.length;

/** Text someone wrote, line breaks and all: not blank, valid Unicode, at most `max` characters (4 bytes each at most). */
const text_schema = (max: number) => finding_text_schema(max * 4).refine((text) => [...text].length <= max, `at most ${max} characters`);
const line_schema = (max: number) => text_schema(max).refine((text) => LESSON_LINE_RE.test(text) && text === text.trim(), 'one line, trimmed');

const step_id_schema = z.string().regex(LESSON_STEP_RE);
const evidence_id_schema = z.string().regex(LESSON_EVIDENCE_ID_RE);
export const lesson_id_schema = z.string().regex(LESSON_ID_RE);
const cited_schema = z.array(evidence_id_schema).min(1).max(LESSON_CITED_MAX).refine(distinct, 'evidence is cited once');

// Only the cue and lesson enter a worker's brief verbatim. Keep format controls and private-use characters out.
const lesson_line = line_schema(LESSON_DRAFT_MAX).refine((text) => !/[\p{Cf}\p{Co}]/u.test(text), 'no format or private-use characters');
const words_fields = {
  /** The kind of situation, said so that "When …" can stand before it. No fact of the one run. */
  cue: lesson_line,
  /** What the next worker does about it, and can check. */
  lesson: lesson_line,
};
const fits_a_brief = ({ cue, lesson }: { cue: string; lesson: string }) => [...cue].length + [...lesson].length <= LESSON_DRAFT_MAX;
const WORDS_MESSAGE = `a cue and its lesson are at most ${LESSON_DRAFT_MAX} characters together`;

// ── The packet ────────────────────────────────────────────────────────────────────────────────────────────────

/** `title` and `state` are the run's record of a step when the packet was made. */
export const lesson_step_schema = z.strictObject({
  id: step_id_schema,
  title: line_schema(LESSON_TITLE_MAX),
  kind: z.enum(LEAD_STEP_KINDS),
  state: z.enum(LEAD_STEP_STATES),
});
export type LessonStep = z.infer<typeof lesson_step_schema>;

/**
 * `brief`: what a worker was asked. `question` and `answer`: a worker's, and what its lead or the operator said.
 * `decision`: the operator's, from the inbox. `tell`: a lead's message to a worker. `event`: a change of a step's state.
 * `ci` and `pr`: what was seen of its checks and its pull request. `report`: a report step's write-up. Of a problem there are
 * three: a `finding` is one report of it, a `pr` what was named as its fix, a `decision` the operator's about it.
 */
export const LESSON_EVIDENCE_KINDS = ['brief', 'question', 'answer', 'decision', 'tell', 'event', 'ci', 'pr', 'report', 'finding'] as const;
export type LessonEvidenceKind = (typeof LESSON_EVIDENCE_KINDS)[number];

/** The step a thing belongs to, or null for the run as a whole. */
const of_step_schema = step_id_schema.nullable();

export const lesson_evidence_schema = z.strictObject({
  id: evidence_id_schema,
  kind: z.enum(LESSON_EVIDENCE_KINDS),
  step: of_step_schema,
  /** When it happened, in whole seconds since the epoch: a fraction has two spellings in JSON, and the size counts bytes. */
  at: z.int().nonnegative(),
  text: finding_text_schema(LESSON_PACKET_MAX_BYTES),
  /** sha256 of `text` as UTF-8, written `sha256:<hex>`. A browser cannot check it in a schema: the bridge does. */
  digest: z.string().regex(REVIEW_DIGEST_RE),
});
export type LessonEvidence = z.infer<typeof lesson_evidence_schema>;

/**
 * `missing`: the record names it and it is gone. `truncated`: part of it is in the packet. `too_large`: left out whole
 * to stay under the size. `secret`: some of its text was removed. `unreadable`: it is there and is not text.
 */
export const LESSON_OMISSION_REASONS = ['missing', 'truncated', 'too_large', 'secret', 'unreadable'] as const;
export type LessonOmissionReason = (typeof LESSON_OMISSION_REASONS)[number];

/** One thing the reflector did not get whole, and why. It is told the same. */
export const lesson_omission_schema = z.strictObject({ kind: z.enum(LESSON_EVIDENCE_KINDS), step: of_step_schema, reason: z.enum(LESSON_OMISSION_REASONS) });
export type LessonOmission = z.infer<typeof lesson_omission_schema>;

/** An earlier lesson of this repository, dropped ones included, so that it is recognized and not written again. */
export const lesson_known_schema = z.strictObject({ id: lesson_id_schema, ...words_fields }).refine(fits_a_brief, WORDS_MESSAGE);
export type LessonKnown = z.infer<typeof lesson_known_schema>;

const record_fields = {
  repository: z.string().regex(LESSON_REPOSITORY_RE),
  evidence: z.array(lesson_evidence_schema).min(1),
  omissions: z.array(lesson_omission_schema),
  known: z.array(lesson_known_schema),
};
const record_schema = z.object(record_fields);

/** What a packet of either kind is held to beside its fields: each id once, no step that is not there, and the size. */
function check_record(packet: z.infer<typeof record_schema>, steps: readonly LessonStep[], ctx: z.RefinementCtx): void {
  const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
  for (const [name, items] of [['steps', steps], ['evidence', packet.evidence], ['known', packet.known]] as const) if (!distinct(items.map(({ id }) => id))) issue([name], 'an id is there twice');
  const ids = new Set(steps.map(({ id }) => id));
  for (const name of ['evidence', 'omissions'] as const) {
    packet[name].forEach(({ step }, at) => {
      if (step !== null && !ids.has(step)) issue([name, at, 'step'], 'a step of the packet, or null');
    });
  }
  if (memory_value_bytes(packet as unknown as MemoryValue) > LESSON_PACKET_MAX_BYTES) issue([], `a packet is at most ${LESSON_PACKET_MAX_BYTES} bytes of compact JSON`);
}

/** Everything the reflector sees of one run. A run with no repository key has no packet: its lesson would have no place. */
export const lesson_packet_schema = z
  .strictObject({ run: z.string().regex(LESSON_RUN_RE), steps: z.array(lesson_step_schema).min(1), ...record_fields })
  .superRefine((packet, ctx) => check_record(packet, packet.steps, ctx));
export type LessonPacket = z.infer<typeof lesson_packet_schema>;

/** A problem when its packet was made, by its head: how many reports it had, of how many sessions, and when the first and the last came. */
export const lesson_problem_facts_schema = z
  .strictObject({
    id: finding_id_schema,
    reports: z.int().min(1),
    sessions: z.int().min(1),
    standing: z.enum(FINDING_STANDINGS),
    first_at: z.int().nonnegative(),
    last_at: z.int().nonnegative(),
  })
  .refine(({ reports, sessions }) => sessions <= reports, { path: ['sessions'], message: 'a session reported it' })
  .refine(({ first_at, last_at }) => first_at <= last_at, { path: ['last_at'], message: 'the last is not before the first' });

/** Everything the reflector sees of one problem. It has no steps, so everything in it is of the problem as a whole. */
export const lesson_problem_packet_schema = z.strictObject({ problem: lesson_problem_facts_schema, ...record_fields }).superRefine((packet, ctx) => check_record(packet, [], ctx));
export type LessonProblemPacket = z.infer<typeof lesson_problem_packet_schema>;

// ── The answer ────────────────────────────────────────────────────────────────────────────────────────────────

/** `confounded`: several things changed at once, or there is one example, so the run cannot say what did it. */
export const LESSON_VERDICTS = ['helped', 'hurt', 'no_effect', 'confounded'] as const;
export type LessonVerdict = (typeof LESSON_VERDICTS)[number];

export const lesson_tried_schema = z.strictObject({
  what: text_schema(LESSON_TEXT_MAX),
  verdict: z.enum(LESSON_VERDICTS),
  why: text_schema(LESSON_TEXT_MAX),
  evidence: cited_schema,
});
export type LessonTried = z.infer<typeof lesson_tried_schema>;

/** Where a lesson could come up again: globs from the repository's root, and words a step would use. At least one of the two. */
export const lesson_scope_schema = z
  .strictObject({
    paths: z.array(line_schema(LESSON_PATH_MAX).regex(LESSON_PATH_RE)).max(LESSON_PATHS_MAX).refine(distinct, 'a path is there once'),
    terms: z.array(line_schema(LESSON_TERM_MAX)).max(LESSON_TERMS_MAX).refine(distinct, 'a term is there once'),
  })
  .refine(({ paths, terms }) => paths.length + terms.length > 0, 'a scope has a path or a term');
export type LessonScope = z.infer<typeof lesson_scope_schema>;

export const LESSON_CONFIDENCES = ['high', 'medium', 'low'] as const;
export type LessonConfidence = (typeof LESSON_CONFIDENCES)[number];

export const lesson_draft_schema = z
  .strictObject({
    ...words_fields,
    evidence: cited_schema,
    confidence: z.enum(LESSON_CONFIDENCES),
    /** Why that confidence and no other. */
    why: text_schema(LESSON_TEXT_MAX),
    scope: lesson_scope_schema,
  })
  .refine(fits_a_brief, WORDS_MESSAGE);
export type LessonDraft = z.infer<typeof lesson_draft_schema>;

export const LESSON_OUTCOMES = ['lesson', 'same_as', 'none'] as const;
export type LessonOutcome = (typeof LESSON_OUTCOMES)[number];

/** The outcomes an answer names. The one that is not there is absent, never null. */
const outcomes_of = (answer: Partial<Record<LessonOutcome, unknown>>) => LESSON_OUTCOMES.filter((name) => answer[name] !== undefined);

/** What the reflector returns, and all it can say. Shape only: whoever holds the packet also asks `lesson_answer_issue`. */
export const lesson_answer_schema = z
  .strictObject({
    tried: z.array(lesson_tried_schema).min(1).max(LESSON_TRIED_MAX),
    lesson: lesson_draft_schema.optional(),
    same_as: lesson_id_schema.optional(),
    none: z.strictObject({ reason: text_schema(LESSON_TEXT_MAX) }).optional(),
  })
  .refine((answer) => outcomes_of(answer).length === 1, `an answer has exactly one of ${LESSON_OUTCOMES.join(', ')}`);
export type LessonAnswer = z.infer<typeof lesson_answer_schema>;

export interface LessonIssue {
  /** Where in the answer, as zod writes a path. */
  path: Array<string | number>;
  message: string;
}

/** Why this answer is not one to this packet, or null: it cites evidence, or names a known lesson, that is not in it. */
export function lesson_answer_issue(packet: Pick<LessonPacket, 'evidence' | 'known'>, answer: LessonAnswer): LessonIssue | null {
  const supplied = new Set(packet.evidence.map(({ id }) => id));
  const cites: Array<[LessonIssue['path'], string[]]> = answer.tried.map(({ evidence }, at) => [['tried', at, 'evidence'], evidence]);
  if (answer.lesson) cites.push([['lesson', 'evidence'], answer.lesson.evidence]);
  for (const [path, cited] of cites) if (!cited.every((id) => supplied.has(id))) return { path, message: 'cites evidence that is not in the packet' };
  if (answer.same_as !== undefined && !packet.known.some(({ id }) => id === answer.same_as)) return { path: ['same_as'], message: 'is no known lesson of the packet' };
  return null;
}

// ── A reflection ──────────────────────────────────────────────────────────────────────────────────────────────

export const LESSON_REFLECTION_STATES = ['running', ...LESSON_OUTCOMES, 'failed'] as const;
export type LessonReflectionState = (typeof LESSON_REFLECTION_STATES)[number];

/** What may follow what, for the reflections of one run. `new` is a run with none. A press leads to `running`, the bridge to the rest. */
export const LESSON_REFLECTION_CHANGES: Readonly<Record<'new' | LessonReflectionState, readonly LessonReflectionState[]>> = {
  new: ['running'],
  running: ['lesson', 'same_as', 'none', 'failed'],
  lesson: [],
  same_as: [],
  none: [],
  failed: ['running'],
};

/** `no_friction`: no question, no correction and no failing check, so nothing was read. `nothing_new`: the model's answer. */
export const LESSON_NONE_REASONS = ['no_friction', 'nothing_new'] as const;
export type LessonNoneReason = (typeof LESSON_NONE_REASONS)[number];

/**
 * Every reason an attempt failed, and whether a session was reading by then: `before` used nothing, `after` may have.
 * Those a review has too mean the same here: owned by review-summary.ts — see the notes there. `no_steps` and
 * `too_large`: there is no packet of this run (`bridge/tldrack/lessons/evidence.py`). `invalid_packet`: the bridge built
 * one it may not send. `no_session`: none could be started. `session_closed`: it was gone before it answered. `bridge_error`:
 * anything else that broke on this side. A rack session has read every run since those two are there. What only the call
 * before it could end with (a login, a client, a limit) stays, because an attempt that is over never changes.
 */
export const LESSON_FAILED_REASONS = {
  off: 'before',
  platform: 'before',
  client_version: 'before',
  no_login: 'before',
  login_refused: 'before',
  not_subscription: 'either',
  canary_failed: 'before',
  plan_unknown: 'before',
  plan_window: 'either',
  no_steps: 'before',
  too_large: 'before',
  invalid_packet: 'before',
  no_session: 'before',
  session_closed: 'after',
  cancelled: 'either',
  interrupted: 'either',
  timeout: 'after',
  limit_reached: 'after',
  output_too_large: 'after',
  client_error: 'after',
  no_answer: 'after',
  invalid_answer: 'after',
  bridge_error: 'either',
} as const satisfies Record<string, 'before' | 'after' | 'either'>;
export type LessonFailedReason = keyof typeof LESSON_FAILED_REASONS;
/** A run that failed so gives the same packet, or none, every time. It can be pressed again, and it does not wait for that. */
export const LESSON_NO_PACKET_REASONS = ['no_steps', 'too_large'] as const satisfies readonly LessonFailedReason[];

const at_schema = z.int().min(0).max(MEMORY_REV_MAX);
const seq_schema = z.int().min(1).max(MEMORY_REV_MAX);
const total_schema = z.int().min(0).max(MEMORY_REV_MAX);
const run_id_schema = z.string().regex(LESSON_RUN_RE);
const repository_schema = z.string().regex(LESSON_REPOSITORY_RE);
const reason_schema = text_schema(LESSON_TEXT_MAX);
/** A strict shape as a reply reads it: what a newer bridge adds is dropped, not refused. */
const lenient = <Shape extends z.ZodRawShape>({ shape }: { shape: Shape }) => z.object(shape);

const FAILED_REASONS = Object.keys(LESSON_FAILED_REASONS) as LessonFailedReason[];
const is_one_of = <Name extends string>(names: readonly Name[], value: string | null): value is Name => (names as readonly (string | null)[]).includes(value);

/** What a reflection or a lesson is from: a run, or the problem that this finding was the head of when it was read. */
const origin_fields = { run: run_id_schema.nullable(), problem: finding_id_schema.optional() };
const has_one_origin = ({ run, problem }: { run: string | null; problem?: string | undefined }) => (run === null) !== (problem === undefined);
const ORIGIN_ISSUE = { path: ['problem'], message: 'it is from a run or from a problem' };

/** One attempt to read one run or one problem. An attempt that is over never changes. */
export const lesson_reflection_schema = z
  .object({
    ...origin_fields,
    /** 1, then one more per press after a failure. */
    attempt: seq_schema,
    state: z.enum(LESSON_REFLECTION_STATES),
    /** Why there is no lesson: a LESSON_NONE_REASONS of `none`, a LESSON_FAILED_REASONS of `failed`, else null. */
    reason: z.enum([...LESSON_NONE_REASONS, ...FAILED_REASONS]).nullable(),
    /** The model's own words with `nothing_new`, else null. */
    said: reason_schema.nullable(),
    /** The lesson it drafted, or the known one it saw again. */
    lesson: lesson_id_schema.nullable(),
    /** sha256 of the packet's compact JSON. Null until there is one. */
    packet_digest: z.string().regex(REVIEW_DIGEST_RE).nullable(),
    started_at: at_schema,
    /** When its session started. Null: none has, so nothing was used, and one that is `running` waits its turn. */
    sent_at: at_schema.nullable(),
    ended_at: at_schema.nullable(),
    /** As a review's. Null after `sent_at` is set: not known, as of every rack session. */
    usage: review_usage_schema.nullable(),
  })
  .refine(has_one_origin, ORIGIN_ISSUE)
  .superRefine((attempt, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: 'custom', path: [path], message });
    const { state, reason } = attempt;
    const sent = attempt.sent_at !== null;
    const drafted = state === 'lesson' || state === 'same_as';
    if ((state === 'running') !== (attempt.ended_at === null)) issue('ended_at', 'an attempt has an end exactly when it is over');
    if (drafted !== (attempt.lesson !== null)) issue('lesson', 'a drafted or known lesson, and no other end, names it');
    if (state === 'none' ? !is_one_of(LESSON_NONE_REASONS, reason) : state === 'failed' ? !is_one_of(FAILED_REASONS, reason) : reason !== null) {
      issue('reason', 'an attempt with no lesson, and no other, has a reason of its kind');
    }
    if ((reason === 'nothing_new') !== (attempt.said !== null)) issue('said', 'the model says why there is nothing new, and nothing else');
    const answered = drafted || reason === 'nothing_new';
    const when = answered ? 'after' : reason === 'no_friction' ? 'before' : is_one_of(FAILED_REASONS, reason) ? LESSON_FAILED_REASONS[reason] : 'either';
    if (when === (sent ? 'before' : 'after')) issue('sent_at', `this end is known ${when} sending`);
    if (sent && attempt.packet_digest === null) issue('packet_digest', 'a packet is pinned before it is sent');
    if (attempt.usage !== null && !sent) issue('usage', 'what was never sent used nothing');
  });
export type LessonReflection = z.infer<typeof lesson_reflection_schema>;

/** The lead at the end of the run, independent of the session reading it. Older generated names can only be inferred from the title. */
const run_context_schema = z.object({
  lead_name: line_schema(LESSON_TITLE_MAX).optional(),
  lead_session: line_schema(LESSON_TITLE_MAX).optional(),
  inferred: z.boolean().optional(),
  report: line_schema(LESSON_EXCERPT_MAX).optional(),
  first_step: line_schema(LESSON_TITLE_MAX).optional(),
  merged_pr: finding_link_schema.optional(),
  steps: total_schema,
  merges: total_schema,
  questions: total_schema,
  failed_checks: total_schema,
});

/** A finished run that lessons can be read from, and its newest attempt. */
export const lesson_run_schema = z
  .object({
    run: run_id_schema,
    title: line_schema(LESSON_TITLE_MAX),
    repository: repository_schema,
    ended_at: at_schema,
    /** Whether a question, a correction or a failing check is on record. Without one a press starts no session. */
    friction: z.boolean(),
    /** How many attempts it had: what `if_rev` names. */
    rev: total_schema,
    reflection: lesson_reflection_schema.nullable(),
    /** The rack session that reads it now. Absent: none does, or its name cannot be told. */
    session: z.string().min(1).max(200).optional(),
    context: run_context_schema.optional(),
  })
  .refine(({ rev, reflection }) => rev === (reflection?.attempt ?? 0), { path: ['rev'], message: 'a run is at its newest attempt' })
  .refine(({ run, reflection }) => reflection === null || reflection.run === run, { path: ['reflection'], message: 'an attempt to read this run' });
export type LessonRun = z.infer<typeof lesson_run_schema>;

/** How the reading of a problem stands, by its head as it is now. */
export const lesson_problem_schema = z
  .object({
    problem: finding_id_schema,
    /** Its reports now. From LESSON_PROBLEM_REPORTS on it can be read. */
    reports: seq_schema,
    /** The number of the attempt that `reflection` is, 0 before the first: what `if_rev` names. */
    rev: total_schema,
    /** Of any finding in it: the one that runs, else the one that read it, else the newest. */
    reflection: lesson_reflection_schema.nullable(),
    /** The repository that attempt was for. Null before the first. */
    repository: repository_schema.nullable(),
    /** As a run's. */
    session: z.string().min(1).max(200).optional(),
  })
  .refine(({ rev, reflection }) => rev === (reflection?.attempt ?? 0), { path: ['rev'], message: 'a problem is at the attempt it shows' })
  .refine(({ reflection, repository }) => (reflection === null) === (repository === null), { path: ['repository'], message: 'an attempt says its repository' })
  .refine(({ reflection }) => reflection?.run == null, { path: ['reflection'], message: 'an attempt to read a problem' });
export type LessonProblem = z.infer<typeof lesson_problem_schema>;

/** Whether a press starts an attempt. A run that is being read answers with the attempt it has. */
export function lesson_can_reflect({ reflection }: Pick<LessonRun, 'reflection'>): boolean {
  return LESSON_REFLECTION_CHANGES[reflection?.state ?? 'new'].includes('running');
}

/** Whether a run counts as waiting: it can be read, and another try could give something. */
export function lesson_run_waits(run: Pick<LessonRun, 'reflection'>): boolean {
  return lesson_can_reflect(run) && !is_one_of(LESSON_NO_PACKET_REASONS, run.reflection?.reason ?? null);
}

/** Whether `?runs=waiting` lists a run: it waits, or it was pressed and is not over, so it is seen in the queue. The counts keep those apart. */
export function lesson_run_listed(run: Pick<LessonRun, 'reflection'>): boolean {
  return lesson_run_waits(run) || run.reflection?.state === 'running';
}

/** Whether a run's newest attempt stopped at its cap. So it is said until the run is pressed again, which is what makes it seen. */
export function lesson_run_stopped({ reflection }: Pick<LessonRun, 'reflection'>): boolean {
  return reflection?.reason === 'limit_reached';
}

// ── A stored lesson ───────────────────────────────────────────────────────────────────────────────────────────

/** Only a kept lesson is given to a step. */
export const LESSON_STATES = ['draft', 'kept', 'paused', 'dropped', 'retired'] as const;
export type LessonState = (typeof LESSON_STATES)[number];
/** What a reader calls a lesson: its state, or `expired` for a kept one past its date. */
export const LESSON_STANDINGS = [...LESSON_STATES, 'expired'] as const;
export type LessonStanding = (typeof LESSON_STANDINGS)[number];

/** The operator's decisions about a lesson that need no more than a reason. `reflect` is about a run. */
export const LESSON_DECISIONS = ['keep', 'drop', 'renew', 'retire'] as const;
export type LessonDecision = (typeof LESSON_DECISIONS)[number];
/** Every decision a history can hold. `applied` is apart because it needs a link, so no list of plain buttons offers it. */
export const LESSON_DECIDED = [...LESSON_DECISIONS, 'applied'] as const;
export type LessonDecided = (typeof LESSON_DECIDED)[number];
/** What a page of lessons can be asked for: a standing, or the retired ones that were applied. */
export const LESSON_PAGE_STATES = [...LESSON_STANDINGS, 'applied'] as const;
export type LessonPageState = (typeof LESSON_PAGE_STATES)[number];

/**
 * What each decision, and a worker's `wrong` report, applies to and leaves. `dropped` and `retired` are final. A report on
 * a lesson that is already out of new briefs is recorded and moves nothing. The one way past `retired` is `lesson_applied_again`.
 */
export const LESSON_TRANSITIONS: Readonly<Record<LessonDecided | 'wrong', Readonly<Partial<Record<LessonState, LessonState>>>>> = {
  keep: { draft: 'kept', paused: 'kept' },
  drop: { draft: 'dropped' },
  renew: { kept: 'kept' },
  retire: { kept: 'retired', paused: 'retired' },
  applied: { draft: 'retired', kept: 'retired', paused: 'retired' },
  wrong: { kept: 'paused', paused: 'paused', retired: 'retired' },
};

/** The state `event` leaves a lesson in, or null when it does not apply to `state` (the `bad_transition` refusal). */
export function lesson_next_state(state: LessonState, event: LessonDecided | 'wrong'): LessonState | null {
  return LESSON_TRANSITIONS[event][state] ?? null;
}

/**
 * Where an applied lesson that came back stands. `applied_came_back`: nothing was claimed since it was applied, so there is
 * something to do. `applied_fix_waits`: a later claim awaits verification. A claim is newer by its rev, never by its time.
 */
export const LESSON_BACKS = ['applied_came_back', 'applied_fix_waits'] as const;
export type LessonBack = (typeof LESSON_BACKS)[number];

/** Whether `applied` can be said of a lesson again: it came back. In its history that entry says `again`. */
export const lesson_applied_again = ({ back }: Pick<LessonRecord, 'back'>, decision: LessonDecided): boolean => decision === 'applied' && Boolean(back);

/** A lesson is expired from the second of its date on. */
export function lesson_standing({ state, expires_at }: Pick<LessonRecord, 'state' | 'expires_at'>, now: number): LessonStanding {
  return state === 'kept' && expires_at !== null && expires_at <= now ? 'expired' : state;
}

/** The date after a decision: KEEP dates a draft and leaves a paused lesson's, RENEW counts from now. A draft that is applied was never advice, so its date is that moment. */
export function lesson_expires_at({ state, expires_at }: Pick<LessonRecord, 'state' | 'expires_at'>, decision: LessonDecided, now: number): number | null {
  if (decision === 'renew' || (decision === 'keep' && state === 'draft')) return now + LESSON_KEEP_SECONDS;
  return decision === 'applied' && state === 'draft' ? now : expires_at;
}

/** What a lesson says and where: what the operator can edit, and what one rev of it fixes. */
export const lesson_words_schema = z.object({ ...words_fields, scope: lenient(lesson_scope_schema) }).refine(fits_a_brief, WORDS_MESSAGE);
export type LessonWords = z.infer<typeof lesson_words_schema>;

/** A change that takes a lesson's place, and when it was named: by a session that claims it, or by an `applied` decision. */
const change_schema = z.object({ link: finding_link_schema, at: at_schema });

/** A worker's report that a lesson it was given is wrong. The bridge adds the run and the step from its pane. */
const wrong_fields = { run: run_id_schema, step: step_id_schema, reason: reason_schema };

const of_problems_schema = z.object({ problems: seq_schema, problem: finding_id_schema, at: at_schema });

/** A lesson as it stands. `cue`, `lesson` and `scope` are those of its newest edit, the rest of the draft never changes. */
export const lesson_record_schema = z
  .object({
    id: lesson_id_schema,
    /** Its place in the store, given once: a page is newest first by it. */
    seq: seq_schema,
    rev: z.int().min(1).max(LESSON_HISTORY_MAX),
    repository: repository_schema,
    ...origin_fields,
    /** When it was drafted. */
    at: at_schema,
    updated_at: at_schema,
    state: z.enum(LESSON_STATES),
    /** Null: never kept, nor retired as a draft. */
    expires_at: at_schema.nullable(),
    ...lesson_words_schema.shape,
    evidence: cited_schema,
    confidence: z.enum(LESSON_CONFIDENCES),
    why: reason_schema,
    /** Later runs whose reflection answered `same_as` with it. No part of its history, so it moves no rev. */
    again: total_schema,
    /** How many wrong reports its history holds, and the newest of them. */
    reports: z.int().min(0).max(LESSON_WRONG_MAX),
    wrong: z.object({ ...wrong_fields, at: at_schema }).nullable(),
    // Each is absent on a bridge that cannot apply a lesson: unknown, never "not applied" or zero.
    /** Runs with a step it fits, given or held out. */
    runs: total_schema.optional(),
    /** The newest claim. */
    claim: change_schema.nullable().optional(),
    /** Null: it is not applied. */
    applied: change_schema.nullable().optional(),
    /** Later runs that taught an applied lesson again, how many and the newest, and when that one ended. Null: none did. */
    came_back: z.object({ runs: seq_schema, run: run_id_schema, at: at_schema }).nullable().optional(),
    // Absent on a bridge that reads no problem.
    /** Problems whose reflection answered `same_as` with it, how many and the newest, and when that one was read. Null: none did. */
    again_problems: of_problems_schema.nullable().optional(),
    /** Problems it was learned from that were reported again after it was applied, how many and the newest, and when. */
    came_back_problems: of_problems_schema.nullable().optional(),
    /** Where it stands once either of the two says that it came back. Null: neither does. Absent on a bridge that cannot fix one again. */
    back: z.enum(LESSON_BACKS).nullable().optional(),
  })
  .refine(has_one_origin, ORIGIN_ISSUE)
  .refine(fits_a_brief, WORDS_MESSAGE)
  .superRefine((record, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: 'custom', path: [path], message });
    if ((record.state === 'draft') !== (record.rev === 1)) issue('rev', 'a lesson is a draft until its first decision');
    if ((record.state === 'draft' || record.state === 'dropped') !== (record.expires_at === null)) issue('expires_at', 'a lesson has a date once it was kept or applied');
    if ((record.reports > 0) !== (record.wrong !== null)) issue('wrong', 'the newest wrong report, when there is one');
    if (record.state === 'paused' && record.wrong === null) issue('wrong', 'only a wrong report pauses a lesson');
    if (record.applied && record.state !== 'retired') issue('applied', 'an applied lesson is retired');
    if (record.came_back && !(record.applied && record.came_back.at > record.applied.at && record.came_back.runs <= record.again)) issue('came_back', 'only a later run brings an applied lesson back');
    if (record.came_back_problems && !(record.applied && record.came_back_problems.at > record.applied.at)) issue('came_back_problems', 'only a later report brings an applied lesson back');
    if (record.back !== undefined && (record.back !== null) !== Boolean(record.came_back || record.came_back_problems)) issue('back', 'a lesson that came back, and no other, says where it stands');
    if (record.back === 'applied_fix_waits' && !record.claim) issue('back', 'what waits is a claim');
  });
export type LessonRecord = z.infer<typeof lesson_record_schema>;

/** Whether a lesson keeps recurring, so that code would do more than advice. Of an older bridge only `again` is known. */
export function lesson_is_recurring({ runs = 0, again, again_problems }: Pick<LessonRecord, 'runs' | 'again' | 'again_problems'>): boolean {
  return runs >= LESSON_RECURRING_RUNS || again + (again_problems?.problems ?? 0) >= LESSON_RECURRING_AGAIN;
}

/** What a lesson says after a KEEP with an edit, or null when the words it changes no longer fit with those it leaves (`invalid`). */
export function lesson_edited({ cue, lesson, scope }: LessonWords, edit: Partial<LessonWords>): LessonWords | null {
  const words = { cue: edit.cue ?? cue, lesson: edit.lesson ?? lesson, scope: edit.scope ?? scope };
  return fits_a_brief(words) ? words : null;
}

// ── Its history ───────────────────────────────────────────────────────────────────────────────────────────────

const entry_fields = { rev: z.int().min(1).max(LESSON_HISTORY_MAX), at: at_schema };
const change_fields = { from: z.enum(LESSON_STATES), to: z.enum(LESSON_STATES) };

/** One entry per rev, never edited. Its kind says whose it is: the reflector drafts, the operator decides (or a session, `applied` alone: `by`), a worker reports, the session of a fix job claims. */
export const lesson_entry_schema = z
  .discriminatedUnion('kind', [
    z.object({ kind: z.literal('drafted'), ...entry_fields, words: lesson_words_schema }),
    z.object({
      kind: z.literal('decided'),
      ...entry_fields,
      decision: z.enum(LESSON_DECIDED),
      ...change_fields,
      reason: reason_schema.nullable(),
      /** What a KEEP kept, edited or not. Null: the words did not change. */
      words: lesson_words_schema.nullable(),
      /** The lesson's date from here on. */
      expires_at: at_schema.nullable(),
      /** What took its place, with `applied` and no other. */
      link: finding_link_schema.optional(),
      /** An `applied` of a lesson that was applied before and came back. `from` is what it was when it was last advice, as the first one says. */
      again: z.literal(true).optional(),
      /** The session that retired it, with its proof as the `reason`. Absent: the operator did, or the finisher of their fix job. */
      by: memory_author_schema.optional(),
    }),
    z.object({ kind: z.literal('reported'), ...entry_fields, ...wrong_fields, ...change_fields }),
    /** A session's word that a pull request turns it into code. It changes no state, whatever that is by then. */
    z.object({ kind: z.literal('claimed'), ...entry_fields, by: memory_author_schema, link: finding_link_schema }),
  ])
  .superRefine((entry, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: 'custom', path: [path], message });
    if ((entry.kind === 'drafted') !== (entry.rev === 1)) issue('rev', 'a history starts, once, with the draft');
    if (entry.kind === 'drafted' || entry.kind === 'claimed') return;
    const event = entry.kind === 'decided' ? entry.decision : 'wrong';
    if (lesson_next_state(entry.from, event) !== entry.to) issue('to', `${event} does not take ${entry.from} to ${entry.to}`);
    if (entry.kind !== 'decided') return;
    if ((entry.decision === 'keep') !== (entry.words !== null)) issue('words', 'a KEEP, and no other decision, says what was kept');
    if (entry.decision === 'keep' && entry.reason !== null) issue('reason', 'a KEEP takes no reason');
    if ((entry.decision === 'applied') !== (entry.link !== undefined)) issue('link', 'an applied lesson, and no other, names what took its place');
    if (entry.again && entry.decision !== 'applied') issue('again', 'only `applied` is said again');
    if (entry.by && (entry.decision !== 'applied' || entry.reason === null)) issue('by', 'a session only applies, and says what it saw');
    if ((entry.to === 'dropped') !== (entry.expires_at === null)) issue('expires_at', 'a lesson has a date once it was kept');
  });
export type LessonEntry = z.infer<typeof lesson_entry_schema>;

/**
 * One cited piece of evidence, as it stays with the lesson. `text` starts at the first character that is not blank and is
 * at most LESSON_EXCERPT_MAX long. `cut`: there was more.
 */
export const lesson_cited_schema = z.object({ ...lenient(lesson_evidence_schema).omit({ digest: true }).shape, text: text_schema(LESSON_EXCERPT_MAX), cut: z.boolean() });
export type LessonCited = z.infer<typeof lesson_cited_schema>;

/** The `text` and `cut` of a cited piece of evidence. */
export function lesson_excerpt(text: string): Pick<LessonCited, 'text' | 'cut'> {
  const characters = [...text.replace(/^[ \t\r\n]+/, '')];
  return { text: characters.slice(0, LESSON_EXCERPT_MAX).join(''), cut: characters.length > LESSON_EXCERPT_MAX };
}

/** What a lesson was drafted from: what its run tried, and each piece of evidence that those rows or the lesson cite, once. */
export const lesson_source_schema = z
  .object({ attempt: seq_schema, tried: z.array(lenient(lesson_tried_schema)).min(1).max(LESSON_TRIED_MAX), cited: z.array(lesson_cited_schema).min(1) })
  .refine(({ cited }) => distinct(cited.map(({ id }) => id)), { path: ['cited'], message: 'an id is there twice' })
  .refine(({ tried, cited }) => cites_only(cited, tried.flatMap(({ evidence }) => evidence)), { path: ['cited'], message: 'every cited piece of evidence is there' });
export type LessonSource = z.infer<typeof lesson_source_schema>;

function cites_only(there: ReadonlyArray<{ id: string }>, cited: readonly string[]): boolean {
  const ids = new Set(there.map(({ id }) => id));
  return cited.every((id) => ids.has(id));
}

// ── What a step was given ─────────────────────────────────────────────────────────────────────────────────────

/** Why a scope fits a step: owned by `bridge/tldrack/lessons/match.py` — see the note there. A longer path of the step is cut to its start. */
export const lesson_match_schema = z
  .object({
    paths: z.array(z.object({ glob: line_schema(LESSON_PATH_MAX), path: text_schema(LESSON_PATH_MAX) })).max(LESSON_PATHS_MAX),
    terms: z.array(line_schema(LESSON_TERM_MAX)).max(LESSON_TERMS_MAX),
  })
  .refine(({ paths, terms }) => paths.length + terms.length > 0, 'something matched');
export type LessonMatch = z.infer<typeof lesson_match_schema>;

/** `held_out`: it matched, and goes without so that the two can be compared. Its lessons are the ones it would have had. */
export const LESSON_ARMS = ['given', 'held_out', 'no_match'] as const;
export type LessonArm = (typeof LESSON_ARMS)[number];

/**
 * A change step's arm, chosen at its first spawn and never again. A step's brief holds the lessons of its `given` row as
 * they were at `rev`, but for those retired since: each as a `lesson_known_schema`.
 */
export const lesson_assignment_schema = z
  .object({
    run: run_id_schema,
    step: step_id_schema,
    title: line_schema(LESSON_TITLE_MAX),
    repository: repository_schema,
    at: at_schema,
    arm: z.enum(LESSON_ARMS),
    lessons: z.array(z.object({ id: lesson_id_schema, rev: entry_fields.rev, match: lesson_match_schema })).max(LESSON_ASSIGNED_MAX),
    /** When a brief first showed them. Null: not yet. */
    read_at: at_schema.nullable(),
  })
  .superRefine((row, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: 'custom', path: [path], message });
    if ((row.arm === 'no_match') !== (row.lessons.length === 0)) issue('lessons', 'a step that matched, and no other, has lessons');
    if (!distinct(row.lessons.map(({ id }) => id))) issue('lessons', 'an id is there twice');
    if (row.read_at !== null && row.arm !== 'given') issue('read_at', 'only what was given can be read');
  });
export type LessonAssignment = z.infer<typeof lesson_assignment_schema>;

// ── An action: POST /lessons/action ───────────────────────────────────────────────────────────────────────────

const if_rev_schema = entry_fields.rev;

/** Read one run. `if_rev` is the run's `rev`. While an attempt runs, a press at any rev gets that attempt and starts nothing. */
export const lesson_reflect_schema = z.strictObject({ action: z.literal('reflect'), run: run_id_schema, if_rev: total_schema });
/**
 * Read one problem for `repository`, which is where its lesson is given. `problem` is any finding in it, and `if_rev` the
 * `rev` of `lesson_problem_schema`. While an attempt runs, a press gets that one, whatever repository it names.
 */
export const lesson_reflect_problem_schema = z.strictObject({ action: z.literal('reflect_problem'), problem: finding_id_schema, repository: repository_schema, if_rev: total_schema });
export type LessonReflectProblem = z.infer<typeof lesson_reflect_problem_schema>;
/** Keep a draft, or bring a paused lesson back, with what the operator edited of it. An edit is held to a draft's limits. */
export const lesson_keep_schema = z
  .strictObject({
    action: z.literal('keep'),
    id: lesson_id_schema,
    if_rev: if_rev_schema,
    cue: words_fields.cue.optional(),
    lesson: words_fields.lesson.optional(),
    scope: lesson_scope_schema.optional(),
  })
  .refine(({ cue, lesson }) => fits_a_brief({ cue: cue ?? '', lesson: lesson ?? '' }), WORDS_MESSAGE);
export type LessonKeep = z.infer<typeof lesson_keep_schema>;
export const lesson_decide_schema = z.strictObject({
  action: z.enum(LESSON_DECISIONS).exclude(['keep']),
  id: lesson_id_schema,
  if_rev: if_rev_schema,
  reason: reason_schema.optional(),
});
/** Retire a lesson because `link`, a pull request or any other page, made it code. That it has landed is the page's to show. */
export const lesson_applied_schema = z.strictObject({ action: z.literal('applied'), id: lesson_id_schema, if_rev: if_rev_schema, link: finding_link_schema, reason: reason_schema.optional() });
export type LessonApplied = z.infer<typeof lesson_applied_schema>;
export const lesson_action_schema = z.discriminatedUnion('action', [lesson_reflect_schema, lesson_reflect_problem_schema, lesson_keep_schema, lesson_decide_schema, lesson_applied_schema]);
export type LessonAction = z.infer<typeof lesson_action_schema>;

/** 200 for `reflect`: the run with the attempt this press started, or the one that was running. `replayed` tells which. */
export const lesson_reflect_reply_schema = z.object({ ok: z.literal(true), run: lesson_run_schema, replayed: z.boolean() });
export type LessonReflectReply = z.infer<typeof lesson_reflect_reply_schema>;
/** 200 for `reflect_problem`, the same of a problem. */
export const lesson_reflect_problem_reply_schema = z.object({ ok: z.literal(true), problem: lesson_problem_schema, replayed: z.boolean() });
export type LessonReflectProblemReply = z.infer<typeof lesson_reflect_problem_reply_schema>;
/** 200 for a decision: the lesson as it stands after it. */
export const lesson_decide_reply_schema = z.object({ ok: z.literal(true), lesson: lesson_record_schema });
export type LessonDecideReply = z.infer<typeof lesson_decide_reply_schema>;

// ── A wrong report: POST /lead/lesson ─────────────────────────────────────────────────────────────────────────

export const lesson_wrong_schema = z.strictObject({ lesson: lesson_id_schema, reason: reason_schema });
export type LessonWrong = z.infer<typeof lesson_wrong_schema>;

/**
 * 200 for a wrong report: a receipt, with the rev it made. The same words from the same step are one report, and `replayed`
 * then says so. It undoes no decision made in between.
 */
export const lesson_wrong_reply_schema = z.object({ ok: z.literal(true), lesson: lesson_id_schema, rev: entry_fields.rev, replayed: z.boolean() });
export type LessonWrongReply = z.infer<typeof lesson_wrong_reply_schema>;

// ── Reads ─────────────────────────────────────────────────────────────────────────────────────────────────────

/**
 * 200 for the counts: what a folded section may know. Strict, as findings.ts `finding_counts_reply_schema` is — see the
 * note there. `paused` counts a lesson past its date too, `expired` only kept ones.
 */
export const lesson_counts_reply_schema = z
  .strictObject({
    /** Runs that wait (`lesson_run_waits`), and when the one that waits longest ended. */
    waiting: total_schema,
    oldest_waiting_at: at_schema.nullable(),
    drafts: total_schema,
    paused: total_schema,
    expired: total_schema,
    /** Those of `waiting` that stopped at their cap (`lesson_run_stopped`). Absent from an older bridge: not known, so never zero. */
    stopped: total_schema.optional(),
    /** Runs that were pressed and are not over: in the queue, and being read. Absent from an older bridge. */
    queued: total_schema.optional(),
    reading: total_schema.optional(),
  })
  .refine(({ waiting, stopped = 0 }) => stopped <= waiting, { path: ['stopped'], message: 'a run that stopped at its cap waits' })
  .refine(({ waiting, oldest_waiting_at }) => (waiting === 0) === (oldest_waiting_at === null), { path: ['oldest_waiting_at'], message: 'the oldest of those that wait' });
export type LessonCounts = z.infer<typeof lesson_counts_reply_schema>;

const limit_schema = z.int().min(1).max(LESSONS_PAGE_MAX).default(LESSONS_PAGE_DEFAULT);

/** `?[state=][&limit=][&before=]`: newest first. `state` is a standing, so `kept` leaves the expired ones out, or `applied`. `before` is the last reply's `next_before`, a `seq`. */
export const lesson_page_request_schema = z.strictObject({ state: z.enum(LESSON_PAGE_STATES).optional(), limit: limit_schema, before: seq_schema.optional() });
/** `?runs=[&limit=][&before_run=]`: `waiting` is `lesson_run_listed`. Newest first by when they ended, then by id. `before_run` is the last reply's `next_before_run`. */
export const lesson_runs_request_schema = z.strictObject({ runs: z.enum(['waiting', 'all']), limit: limit_schema, before_run: run_id_schema.optional() });
/** `?id=[&before=]`: one lesson and its newest history; `before` is a `rev`. */
export const lesson_detail_request_schema = z.strictObject({ id: lesson_id_schema, before: entry_fields.rev.optional() });
/** `?preview=[&scope=]`: which past steps of its repository a lesson fits, with its own scope or with this one, written as JSON. */
export const lesson_preview_request_schema = z.strictObject({ preview: lesson_id_schema, scope: lesson_scope_schema.optional() });
/** `?problem=`: how the reading of the problem that this finding is in stands. */
export const lesson_problem_request_schema = z.strictObject({ problem: finding_id_schema });

export const lesson_read_request_schema = z.union([
  lesson_detail_request_schema,
  lesson_runs_request_schema,
  lesson_preview_request_schema,
  lesson_problem_request_schema,
  lesson_page_request_schema,
]);
export type LessonReadRequest = z.infer<typeof lesson_read_request_schema>;
export type LessonReadRequestInput = z.input<typeof lesson_read_request_schema>;

/** A `GET /lessons` request from its query string: owned by shared-memory.ts `query_fields` — see the note there. */
export function parse_lessons_query(params: URLSearchParams): z.ZodSafeParseResult<LessonReadRequest> {
  const raw = query_fields(params, ['limit', 'before']);
  if (typeof raw.scope === 'string') {
    try {
      raw.scope = JSON.parse(raw.scope);
    } catch {
      // Left as text, which no scope is.
    }
  }
  return lesson_read_request_schema.safeParse(raw);
}

/** The query string (no `?`) for any of the five reads. What is undefined is left out. */
export function lessons_query(request: LessonReadRequestInput): string {
  const { scope, ...fields } = { scope: undefined, ...request };
  return query_string({ ...fields, scope: scope && JSON.stringify(scope) });
}

/** 200 for a page. `next_before` is null when this page reached the oldest lesson. */
export const lesson_page_reply_schema = z
  .object({
    lessons: z.array(lesson_record_schema).max(LESSONS_PAGE_MAX),
    next_before: seq_schema.nullable(),
    /** Steps that started with no assignment because storing it failed. */
    unassigned: total_schema,
  })
  .refine(({ lessons, next_before }) => finding_paged(lessons.map(({ seq }) => seq), next_before), 'a page is newest first by seq, and its cursor is its last seq');
export type LessonPageReply = z.infer<typeof lesson_page_reply_schema>;

const ended_before = (run: LessonRun, other: LessonRun) => run.ended_at < other.ended_at || (run.ended_at === other.ended_at && run.run < other.run);

/** 200 for a page of runs. */
export const lesson_runs_reply_schema = z
  .object({ runs: z.array(lesson_run_schema).max(LESSONS_PAGE_MAX), next_before_run: run_id_schema.nullable() })
  .refine(({ runs }) => runs.every((run, at) => at === 0 || ended_before(run, runs[at - 1]!)), 'a page is newest first by its runs’ end')
  .refine(({ runs, next_before_run }) => next_before_run === null || next_before_run === runs.at(-1)?.run, 'a cursor is the last run');
export type LessonRunsReply = z.infer<typeof lesson_runs_reply_schema>;

/**
 * 200 for one lesson, newest entries first, with the newest assignments that name it. `given` and `held_out` count them
 * all. An id that is not there is `lesson: null` with nothing beside it, not a 404 (a 404 is a bridge from before the route).
 */
export const lesson_detail_reply_schema = z
  .object({
    lesson: lesson_record_schema.nullable(),
    source: lesson_source_schema.nullable(),
    history: z.array(lesson_entry_schema).max(LESSON_HISTORY_PAGE),
    next_before: entry_fields.rev.nullable(),
    assignments: z.array(lesson_assignment_schema).max(LESSON_ASSIGNMENTS_SHOWN),
    given: total_schema,
    held_out: total_schema,
  })
  .refine(({ history, next_before }) => finding_paged(history.map(({ rev }) => rev), next_before), 'a history is newest first by rev, and its cursor is its last rev')
  .refine(({ lesson, history }) => (history[0]?.rev ?? 0) <= (lesson?.rev ?? 0), 'no entry is newer than its lesson')
  .refine(({ lesson, source }) => (lesson === null ? source === null : source !== null && cites_only(source.cited, lesson.evidence)), 'a lesson has its source, with all it cites')
  .refine(({ lesson, assignments }) => assignments.every(({ lessons }) => lessons.some(({ id }) => id === lesson?.id)), 'an assignment names this lesson')
  .refine(({ assignments, given, held_out }) => assignments.length === Math.min(given + held_out, LESSON_ASSIGNMENTS_SHOWN), 'the newest of all that are counted');
export type LessonDetailReply = z.infer<typeof lesson_detail_reply_schema>;

/** 200 for a scope preview: of the `steps` tried, how many it fits, and the newest of those with what matched. */
export const lesson_preview_reply_schema = z
  .object({
    steps: z.int().min(0).max(LESSON_PREVIEW_STEPS),
    matched: z.int().min(0).max(LESSON_PREVIEW_STEPS),
    shown: z.array(z.object({ run: run_id_schema, step: step_id_schema, title: line_schema(LESSON_TITLE_MAX), match: lesson_match_schema })).max(LESSON_PREVIEW_SHOWN),
  })
  .refine(({ steps, matched, shown }) => matched <= steps && shown.length === Math.min(matched, LESSON_PREVIEW_SHOWN), 'what is shown is the newest of what matched');
export type LessonPreviewReply = z.infer<typeof lesson_preview_reply_schema>;

/** 200 for a problem. Null: no such finding. A bridge from before this read answers 400 `invalid`. */
export const lesson_problem_reply_schema = z.object({ problem: lesson_problem_schema.nullable() });
export type LessonProblemReply = z.infer<typeof lesson_problem_reply_schema>;

/** Over a third of past steps is too generic: a lesson that fits so much says little about any of it. */
export function lesson_scope_is_broad({ steps, matched }: Pick<LessonPreviewReply, 'steps' | 'matched'>): boolean {
  return matched * 3 > steps;
}

// ── The comparison: GET /lessons/comparison ───────────────────────────────────────────────────────────────────
// Which steps count, how many are needed and what may be said at each point: owned by `bridge/tldrack/lessons/compare.py`
// — see the note there. A reader draws `words` and the counts, and works nothing out. Null is missing, never zero.

/** No brief has shown a lesson, too few steps, the number they need is out of reach, or it was reached. */
export const LESSON_COMPARISON_STATES = ['not_started', 'too_few', 'out_of_reach', 'reached'] as const;
export type LessonComparisonState = (typeof LESSON_COMPARISON_STATES)[number];

/** `?[repo=]`. Without it: the repository whose step was the last to have its lessons chosen. */
export const lesson_comparison_request_schema = z.strictObject({ repo: repository_schema.optional() });
export type LessonComparisonRequest = z.infer<typeof lesson_comparison_request_schema>;

/** A `GET /lessons/comparison` request from its query string, and back: owned by shared-memory.ts `query_fields` — see the note there. */
export function parse_lesson_comparison_query(params: URLSearchParams): z.ZodSafeParseResult<LessonComparisonRequest> {
  return lesson_comparison_request_schema.safeParse(query_fields(params, []));
}
export const lesson_comparison_query = (request: LessonComparisonRequest): string => query_string(request);

/** One arm's steps by how they ended, then what is shown beside them with no claim. */
export const lesson_compared_arm_schema = z
  .object({
    steps: total_schema,
    clean: total_schema,
    corrected: total_schema,
    unknown: total_schema,
    abandoned: total_schema,
    /** Not closed yet, or open again. */
    open: total_schema,
    questions: total_schema,
    /** The median of its merged steps. Null: none was merged. */
    hours_to_merge: z.number().nullable(),
    /** Its closed steps with a failing check, of the `checked` ones: those whose checks were seen at all. */
    failing: total_schema,
    checked: total_schema,
    /** Reports that a lesson was wrong. Null: this arm was given none to report. */
    wrong: total_schema.nullable(),
  })
  .refine(({ failing, checked }) => failing <= checked, { path: ['failing'], message: 'a failing check was seen' });
export type LessonComparedArm = z.infer<typeof lesson_compared_arm_schema>;

/** How many steps the comparison takes, fixed once: `steps` decides, `steps_smaller` is for half the difference and does not. */
export const lesson_comparison_target_schema = z.object({
  steps: total_schema,
  steps_smaller: total_schema,
  held_out: total_schema,
  held_out_clean: total_schema,
  /** When the last step it was made from closed. */
  at: z.number().nonnegative(),
});

const share_schema = z.number().min(-1).max(1).nullable();
/** Shares, `given` less `held_out`, with the 95% interval. `by_runs`: the interval from drawing whole runs again. Null: there is none. */
export const lesson_comparison_result_schema = z.object({
  difference: share_schema,
  low: share_schema,
  high: share_schema,
  by_runs: z.object({ runs: total_schema, low: share_schema, high: share_schema }),
});

export const lesson_comparison_schema = z
  .object({
    repository: repository_schema,
    state: z.enum(LESSON_COMPARISON_STATES),
    /** The whole answer, in plain words. */
    words: text_schema(LESSON_TEXT_MAX),
    /** Steps that started from then on are in it. Null: `not_started`. */
    since: at_schema.nullable(),
    arms: z.object({ given: lesson_compared_arm_schema, held_out: lesson_compared_arm_schema }),
    /** Steps with a known outcome, both arms together. */
    counted: total_schema,
    target: lesson_comparison_target_schema.nullable(),
    /** About how many weeks the missing steps take. */
    weeks: total_schema.nullable(),
    result: lesson_comparison_result_schema.nullable(),
    /** Steps that closed after the result's last one, and are not in it. */
    later: total_schema,
  })
  .refine(({ state, result }) => (state === 'reached') === (result !== null), { path: ['result'], message: 'a result is there once it is reached' })
  .refine(({ state, since }) => (state === 'not_started') === (since === null), { path: ['since'], message: 'a start says when' });
export type LessonComparison = z.infer<typeof lesson_comparison_schema>;

/**
 * 200 for the comparison: every repository that has a lesson or a step that lessons were chosen for, and the report of one. A
 * repository that is not among them has `report: null`, not a 404 (a 404 is a bridge from before the route).
 */
export const lesson_comparison_reply_schema = z
  .object({ repositories: z.array(repository_schema).refine(distinct, 'a repository is there once'), report: lesson_comparison_schema.nullable() })
  .refine(({ repositories, report }) => report === null || repositories.includes(report.repository), { path: ['report'], message: 'the repository is not there' });
export type LessonComparisonReply = z.infer<typeof lesson_comparison_reply_schema>;

// ── Refusals ──────────────────────────────────────────────────────────────────────────────────────────────────

/**
 * Every refusal, with its status; each one stored nothing and sent nothing. A request that parses is asked in this order:
 * what it is about, its rev, its state, its edit, the room. `invalid`: the request does not parse, or an edit no longer
 * fits a brief with the words it leaves. `not_operator`: an action without the decision secret. `no_worker`: a wrong report
 * from no pane of a worker in an open run. `no_reflection`: a session that reads no run, or no longer. `not_landed`: GitHub does not show the change a session named on a default branch. `stale_rev`: the lesson, the run or the problem has moved past `if_rev`. `unknown_run`: no
 * finished run that lessons can be read from. `unknown_problem`: no such finding. `unknown_repository`: the rack serves no such
 * one. `too_few_reports`: fewer than LESSON_PROBLEM_REPORTS. `unknown_lesson`: no such lesson. `not_assigned`: this step was given no such
 * lesson, whether it exists or not. `bad_transition`: the action does not apply to the state, or `applied` to a lesson that did not come back. `off`: the switch
 * LESSONS_FEATURE, or for a problem the one of findings: `feature` says which. `full`: a cap would be passed.
 */
export const LESSON_REFUSALS = {
  invalid: 400,
  not_operator: 403,
  no_worker: 403,
  no_reflection: 403,
  stale_rev: 409,
  not_landed: 409,
  unknown_run: 422,
  unknown_problem: 422,
  unknown_repository: 422,
  too_few_reports: 422,
  unknown_lesson: 422,
  not_assigned: 422,
  bad_transition: 422,
  off: 503,
  full: 507,
} as const;
export type LessonRefusal = keyof typeof LESSON_REFUSALS;

const error_schema = z.string().max(FINDING_ERROR_MAX);
const stale_fields = { ok: z.literal(false), code: z.literal('stale_rev'), error: error_schema };

/** The 409, with what a reader needs to decide again: the lesson, or what was to be read, as it stands. */
export const lesson_conflict_reply_schema = z.union([
  z.object({ ...stale_fields, lesson: lesson_record_schema }),
  z.object({ ...stale_fields, run: lesson_run_schema }),
  z.object({ ...stale_fields, problem: lesson_problem_schema }),
]);
export type LessonConflictReply = z.infer<typeof lesson_conflict_reply_schema>;

/** Any refusal. One made before the route's own checks (an Origin, a missing database) may carry no `code`. `feature` comes with `off`. */
export const lesson_error_reply_schema = z.object({
  ok: z.literal(false).optional(),
  code: z.enum(Object.keys(LESSON_REFUSALS) as [LessonRefusal, ...LessonRefusal[]]).optional(),
  feature: z.string().max(80).optional(),
  error: error_schema,
});
export type LessonErrorReply = z.infer<typeof lesson_error_reply_schema>;
