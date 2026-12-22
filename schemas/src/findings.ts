/**
 * Findings: the wire of `/findings`, where a bug noticed beside the work is kept until the operator decides about it.
 * This file owns the shapes, the bounds and the transitions; the bridge's store owns the transaction and must hold the
 * same bounds (a Python twin: pin it in tests/twins.test.ts beside the store). One exchange defines the behavior for
 * every reader and writer: tests/fixtures/findings-exchange.json.
 *
 * - **Not a memory value.** Any rack session that holds a note's rev can replace or remove it (`shared-memory.ts`), so
 *   a decision kept in one could be erased by the agent it is about. A finding is its own record: no memory key reaches
 *   it, nothing removes it, and its history is append-only. It lives under the same Shared memory switch, and
 *   `tldrack memory observe` still writes a plain note.
 * - **Three doors.** A session's pane POSTs a *submission* to FINDINGS_ROUTE. The operator's page POSTs an *action*
 *   (promote, link, or a decision) to FINDINGS_ACTION_ROUTE. A reviewer's submission has the same shape but reaches the
 *   store inside the bridge, never over HTTP.
 * - **Who is never in a request.** Requests are strict. A submission that carries an author, a source, a run or a state
 *   is refused: the bridge stamps those from the pane (or the audit), and a finding always starts Open.
 * - **Revision.** A finding's `rev` is the number of entries in its history: 1 when made, one more per entry. An action
 *   names the rev it read (`if_rev`); any entry since, a repeat included, makes it stale, and the 409 carries the
 *   finding as it stands. A client never retries a decision on its own.
 * - **Order.** `seq` is a finding's place in the store, given once. Pages are newest first by `seq`, so a decision or a
 *   repeat moves no row and a cursor never skips or repeats one.
 * - **Safe to retry.** A `submission_id` belongs to its producer (the pane's lineage, or the audit). The same id with
 *   the same body, compared as parsed, answers with the first receipt; with another body it is refused. A note is
 *   promoted once per key and rev: again, even after the note is gone, answers with the finding it made.
 * - **A repeat** (`repeats` in a submission) adds a whole report, with its own observer, to an existing finding. It
 *   makes no new finding and changes no decision.
 * - **Text stays on its route.** The counts read holds four numbers. A finding's text is read only from FINDINGS_ROUTE:
 *   never in a refusal's message, a hook reply, the snapshot, an event or a log line.
 */
import { z } from 'zod';

import { plan_progress_schema } from './plan.ts';
import {
  MEMORY_REV_MAX,
  MEMORY_VALUE_MAX_BYTES,
  type MemoryValue,
  memory_author_schema,
  memory_key_schema,
  memory_record_schema,
  memory_value_bytes,
  query_fields,
} from './shared-memory.ts';

/** GET: a page, or one finding with its history. POST: a session's submission. */
export const FINDINGS_ROUTE = '/findings';
/** GET: how many findings are in each state, and nothing else. */
export const FINDINGS_COUNTS_ROUTE = '/findings/counts';
/** POST: the operator's promote, link and decisions, with the decision secret. */
export const FINDINGS_ACTION_ROUTE = '/findings/action';

// ── Bounds ────────────────────────────────────────────────────────────────────────────────────────────────────
// Text is counted in UTF-8 bytes, which TypeScript and Python agree on; string lengths differ past U+FFFF.

export const FINDING_DESCRIPTION_MAX_BYTES = 4096;
/** Impact, the next check, and the operator's reason, each. */
export const FINDING_NOTE_MAX_BYTES = 2048;
/** One evidence item's text. */
export const FINDING_EVIDENCE_MAX_BYTES = 4096;
export const FINDING_EVIDENCE_MAX = 10;
export const FINDING_LINK_MAX = 2048;
/** A whole submission, as compact JSON (counted as `MEMORY_VALUE_MAX_BYTES` is). Less than its fields' caps summed. */
export const FINDING_SUBMISSION_MAX_BYTES = 16 * 1024;
/** A `POST` body on either route, with room for a client that does not send compact JSON. */
export const FINDING_BODY_MAX_BYTES = 36 * 1024;
/** Entries in one finding's history, and so its highest rev. Past it a write is refused (`full`). */
export const FINDING_HISTORY_MAX = 500;
/** Repeats one finding takes. Under FINDING_HISTORY_MAX, so repeats can never use up the room decisions need. */
export const FINDING_REPEATS_MAX = 100;
/** Submissions one producer may have stored, repeats included: one session cannot fill the store. */
export const FINDING_PRODUCER_MAX = 200;
/** Findings the store holds. Nothing is ever evicted to make room. */
export const FINDING_STORE_MAX = 10_000;
/** What the store holds in all: the compact JSON bytes of its findings and their history. */
export const FINDING_STORE_MAX_BYTES = 64 * 1024 * 1024;
/**
 * The end of FINDING_STORE_MAX_BYTES that only links and decisions may use. A submission, a repeat or a promotion that
 * would pass the rest is refused, so what agents store can never use up the room the operator needs to decide.
 */
export const FINDING_STORE_DECISION_BYTES = 4 * 1024 * 1024;
export const FINDINGS_PAGE_DEFAULT = 25;
export const FINDINGS_PAGE_MAX = 100;
/** History entries in one detail reply; `before` reads further back. */
export const FINDING_HISTORY_PAGE = 50;
/** Characters in a refusal's message. */
export const FINDING_ERROR_MAX = 500;

// ── Parts ─────────────────────────────────────────────────────────────────────────────────────────────────────

export const FINDING_ID_RE = /^f-[0-9a-f]{12}$/;
/** A retry id: shell-safe, and long enough that a producer does not reuse one by accident. */
export const FINDING_SUBMISSION_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{7,79}$/;
/** An id the bridge stamps and this file does not interpret: a turn, an audit. */
export const FINDING_STAMP_RE = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;
/** What was looked at: a git commit, or the digest of a report or an artifact. */
export const FINDING_REVISION_RE = /^(?:[0-9a-f]{40}|sha256:[0-9a-f]{64})$/;
/**
 * A link the page may offer to open: https, a host with no user or password before it, then printable ASCII without
 * quotes, angle brackets, backslash or backtick. Text around it is never searched for more links.
 */
export const FINDING_LINK_RE = /^https:\/\/[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::[0-9]{1,5})?(?:[/?#][!#-&(-;=?-[\]-_a-~]*)?$/;
/** The only memory keys a finding can be promoted from: where `tldrack memory observe` writes, in the rack scope. */
export const FINDING_NOTE_PREFIX = 'observations/';

const utf8 = new TextEncoder();
const NOT_BLANK_RE = /[^ \t\r\n]/;
const LONE_SURROGATE_RE = /\p{Surrogate}/u;

/** Text someone wrote: not blank, valid Unicode, at most `max` UTF-8 bytes. Any other character is allowed, so whoever draws it escapes it. */
function text_schema(max: number) {
  // The length check first: a character is at least one byte, so a huge string is refused before it is encoded.
  return z
    .string()
    .max(max)
    .refine((text) => NOT_BLANK_RE.test(text), 'blank text')
    .refine((text) => !LONE_SURROGATE_RE.test(text), 'text is valid Unicode (no lone surrogates)')
    .refine((text) => utf8.encode(text).length <= max, `at most ${max} bytes of UTF-8`);
}

export const finding_id_schema = z.string().regex(FINDING_ID_RE);
export const finding_submission_id_schema = z.string().regex(FINDING_SUBMISSION_ID_RE);
export const finding_link_schema = z.string().max(FINDING_LINK_MAX).regex(FINDING_LINK_RE);
export const finding_reason_schema = text_schema(FINDING_NOTE_MAX_BYTES);

const lineage_schema = memory_author_schema.shape.lineage;
const label_schema = memory_author_schema.shape.name;
const stamp_schema = z.string().regex(FINDING_STAMP_RE);
const rev_schema = z.int().min(1).max(FINDING_HISTORY_MAX);
const seq_schema = z.int().min(1).max(MEMORY_REV_MAX);
const at_schema = z.number().finite().nonnegative();

// ── States ────────────────────────────────────────────────────────────────────────────────────────────────────

export const FINDING_STATES = ['open', 'deferred', 'resolved', 'dismissed'] as const;
export type FindingState = (typeof FINDING_STATES)[number];
export const finding_state_schema = z.enum(FINDING_STATES);

export const FINDING_DECISIONS = ['defer', 'resolve', 'dismiss', 'reopen'] as const;
export type FindingDecision = (typeof FINDING_DECISIONS)[number];

/** What each decision applies to and leaves. A settled finding is reopened before it is settled another way. */
export const FINDING_TRANSITIONS: Readonly<Record<FindingDecision, { readonly from: readonly FindingState[]; readonly to: FindingState }>> = {
  defer: { from: ['open'], to: 'deferred' },
  resolve: { from: ['open', 'deferred'], to: 'resolved' },
  dismiss: { from: ['open', 'deferred'], to: 'dismissed' },
  reopen: { from: ['deferred', 'resolved', 'dismissed'], to: 'open' },
};

/** The state `decision` leaves a finding in, or null when it does not apply to `state` (the `bad_transition` refusal). */
export function finding_next_state(state: FindingState, decision: FindingDecision): FindingState | null {
  const { from, to } = FINDING_TRANSITIONS[decision];
  return from.includes(state) ? to : null;
}

// ── A submission: POST /findings ──────────────────────────────────────────────────────────────────────────────

/** Evidence says what was seen; `link` points at it. */
const evidence_fields = { text: text_schema(FINDING_EVIDENCE_MAX_BYTES), link: finding_link_schema.optional() };
export const finding_evidence_schema = z.object(evidence_fields);
export type FindingEvidence = z.infer<typeof finding_evidence_schema>;

/** What an observer says about a bug. All four are required: a finding someone else can act on has each. */
const report_fields = {
  description: text_schema(FINDING_DESCRIPTION_MAX_BYTES),
  impact: text_schema(FINDING_NOTE_MAX_BYTES),
  evidence: z.array(finding_evidence_schema).min(1).max(FINDING_EVIDENCE_MAX),
  /** The smallest check that would confirm or refute it. */
  next_check: text_schema(FINDING_NOTE_MAX_BYTES),
};

/** An agent's or a reviewer's report. `repeats` names the finding this is another sighting of. */
export const finding_submission_schema = z
  .strictObject({
    submission_id: finding_submission_id_schema,
    ...report_fields,
    evidence: z.array(z.strictObject(evidence_fields)).min(1).max(FINDING_EVIDENCE_MAX),
    repeats: finding_id_schema.optional(),
  })
  .refine((submission) => memory_value_bytes(submission as MemoryValue) <= FINDING_SUBMISSION_MAX_BYTES, {
    message: `a submission is at most ${FINDING_SUBMISSION_MAX_BYTES} bytes of compact JSON`,
  });
export type FindingSubmission = z.infer<typeof finding_submission_schema>;

/**
 * 200 for a submission: a receipt, not the finding, so a repeat hands no other session's text to the agent. `rev` is
 * the entry this submission made. `replayed` is true when it was already stored: sending the same submission again is
 * how a writer proves the first one landed.
 */
export const finding_submission_reply_schema = z.object({
  ok: z.literal(true),
  id: finding_id_schema,
  rev: rev_schema,
  replayed: z.boolean(),
});
export type FindingSubmissionReply = z.infer<typeof finding_submission_reply_schema>;

// ── An action: POST /findings/action ──────────────────────────────────────────────────────────────────────────

/**
 * Keep a rack observation as a finding, exactly as it stood at `rev`. `scope` is spelled out so that naming a private
 * one is refused rather than ignored.
 */
export const finding_promote_schema = z.strictObject({
  action: z.literal('promote'),
  scope: z.literal('rack'),
  key: memory_key_schema.startsWith(FINDING_NOTE_PREFIX),
  rev: seq_schema,
});
export type FindingPromote = z.infer<typeof finding_promote_schema>;

/**
 * What the operator attaches to a finding: another finding that reports the same bug (each keeps its own observer and
 * its own state), or evidence of a fix, a link or a commit. A fix resolves nothing until the operator says so.
 */
export const finding_attachment_schema = z.discriminatedUnion('kind', [
  z.strictObject({ kind: z.literal('repeat'), finding: finding_id_schema }),
  z.strictObject({ kind: z.literal('fix'), ref: z.union([finding_link_schema, z.string().regex(FINDING_REVISION_RE)]) }),
]);
export type FindingAttachment = z.infer<typeof finding_attachment_schema>;

export const finding_link_action_schema = z
  .strictObject({ action: z.literal('link'), id: finding_id_schema, if_rev: rev_schema, link: finding_attachment_schema })
  .refine(({ id, link }) => link.kind !== 'repeat' || link.finding !== id, { path: ['link', 'finding'], message: 'a finding does not repeat itself' });
export type FindingLinkAction = z.infer<typeof finding_link_action_schema>;

export const finding_decision_schema = z.strictObject({
  action: z.enum(FINDING_DECISIONS),
  id: finding_id_schema,
  if_rev: rev_schema,
  reason: finding_reason_schema,
});
export type FindingDecisionAction = z.infer<typeof finding_decision_schema>;

export const finding_action_schema = z.discriminatedUnion('action', [finding_promote_schema, finding_link_action_schema, finding_decision_schema]);
export type FindingAction = z.infer<typeof finding_action_schema>;

// ── A record ──────────────────────────────────────────────────────────────────────────────────────────────────

/** Who saw the bug. A label is the name when it was written; the lineage or the audit id is the identity. */
export const finding_observer_schema = z.discriminatedUnion('kind', [
  z.object({ kind: z.literal('agent'), lineage: lineage_schema, name: label_schema }),
  z.object({ kind: z.literal('reviewer'), audit_id: stamp_schema, name: label_schema }),
]);
export type FindingObserver = z.infer<typeof finding_observer_schema>;

/** Where it was seen, all stamped by the bridge. Null is "the bridge could not tell", never a guess. */
const place_fields = {
  /** The session whose work it was seen in: the observer's own, or the one a reviewer audited. */
  source: z.object({ lineage: lineage_schema, label: label_schema }),
  run: z.object({ id: z.string().min(1).max(40), step: z.string().min(1).max(40).nullable() }).nullable(),
  turn: stamp_schema.nullable(),
  /** The commit or digest that was looked at: always set by an audit. */
  revision: z.string().regex(FINDING_REVISION_RE).nullable(),
};

/** What is wrong with an observer beside the place it reported from, or null. */
function place_issue(observer: FindingObserver, place: { source: { lineage: string }; revision: string | null }): string | null {
  if (observer.kind === 'agent') return observer.lineage === place.source.lineage ? null : 'an agent reports from its own session';
  return place.revision !== null ? null : 'an audit names the revision it read';
}

/** The observation a finding was promoted from, copied whole so that editing or removing the note loses nothing. */
export const finding_note_schema = z.object({
  key: memory_key_schema.startsWith(FINDING_NOTE_PREFIX),
  rev: seq_schema,
  text: text_schema(MEMORY_VALUE_MAX_BYTES),
  updated_at: at_schema,
});
export type FindingNote = z.infer<typeof finding_note_schema>;

/**
 * A finding as it stands. It came from a submission or from a note, never both. A note says nothing about impact, a
 * next check or evidence, so a promoted finding has none (null, and no items) rather than invented ones.
 */
export const finding_record_schema = z
  .object({
    id: finding_id_schema,
    seq: seq_schema,
    rev: rev_schema,
    state: finding_state_schema,
    submission_id: finding_submission_id_schema.nullable(),
    note: finding_note_schema.nullable(),
    author: finding_observer_schema,
    ...place_fields,
    description: report_fields.description,
    impact: report_fields.impact.nullable(),
    evidence: z.array(finding_evidence_schema).max(FINDING_EVIDENCE_MAX),
    next_check: report_fields.next_check.nullable(),
    /** How many repeats its history holds. */
    repeats: z.int().min(0).max(FINDING_REPEATS_MAX),
    /** Epoch seconds: when it was made, and when its newest entry was. */
    created_at: at_schema,
    updated_at: at_schema,
  })
  .superRefine((record, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: 'custom', path: [path], message });
    if ((record.submission_id === null) === (record.note === null)) issue('note', 'a finding has a submission id or a note, never both or neither');
    if (record.note === null && (record.impact === null || record.next_check === null || record.evidence.length === 0)) {
      issue('evidence', 'a submitted finding has an impact, evidence and a next check');
    }
    const misplaced = place_issue(record.author, record);
    if (misplaced !== null) issue('author', misplaced);
  });
export type FindingRecord = z.infer<typeof finding_record_schema>;

/**
 * A promoted finding's description: the note's text from its first non-blank character, cut to the longest whole
 * characters that fit. Null when the value cannot be a finding (not text, blank, or not valid Unicode): `not_a_note`.
 */
export function finding_note_description(value: unknown): string | null {
  if (typeof value !== 'string' || !NOT_BLANK_RE.test(value) || LONE_SURROGATE_RE.test(value)) return null;
  const text = value.replace(/^[ \t\r\n]+/, '');
  // encodeInto never writes part of a character.
  const { read } = utf8.encodeInto(text, new Uint8Array(FINDING_DESCRIPTION_MAX_BYTES));
  return text.slice(0, read);
}

// ── Its history ───────────────────────────────────────────────────────────────────────────────────────────────

const entry_fields = { rev: rev_schema, at: at_schema };
const operator_schema = z.object({ kind: z.literal('operator') });

/** One entry per rev, never edited. The first says how the finding was made; what was reported then is the record. */
export const finding_entry_schema = z
  .discriminatedUnion('kind', [
    z.object({ kind: z.literal('captured'), ...entry_fields, actor: finding_observer_schema }),
    z.object({ kind: z.literal('promoted'), ...entry_fields, actor: operator_schema }),
    /** Another sighting, whole: its own observer, place and evidence. */
    z.object({ kind: z.literal('repeated'), ...entry_fields, actor: finding_observer_schema, submission_id: finding_submission_id_schema, ...place_fields, ...report_fields }),
    z.object({ kind: z.literal('linked'), ...entry_fields, actor: operator_schema, link: finding_attachment_schema }),
    z.object({
      kind: z.literal('decided'),
      ...entry_fields,
      actor: operator_schema,
      decision: z.enum(FINDING_DECISIONS),
      from: finding_state_schema,
      to: finding_state_schema,
      reason: finding_reason_schema,
    }),
  ])
  .superRefine((entry, ctx) => {
    if ((entry.kind === 'captured' || entry.kind === 'promoted') !== (entry.rev === 1)) {
      ctx.addIssue({ code: 'custom', path: ['rev'], message: 'a history starts, once, with how the finding was made' });
    }
    const misplaced = entry.kind === 'repeated' ? place_issue(entry.actor, entry) : null;
    if (misplaced !== null) ctx.addIssue({ code: 'custom', path: ['actor'], message: misplaced });
    if (entry.kind === 'decided' && finding_next_state(entry.from, entry.decision) !== entry.to) {
      ctx.addIssue({ code: 'custom', path: ['to'], message: `${entry.decision} does not take ${entry.from} to ${entry.to}` });
    }
  });
export type FindingEntry = z.infer<typeof finding_entry_schema>;

// ── Reads ─────────────────────────────────────────────────────────────────────────────────────────────────────

/** `GET /findings/counts[?lineage=]`: every finding, or those whose source is one session. */
export const finding_counts_request_schema = z.strictObject({ lineage: lineage_schema.optional() });
export type FindingCountsRequest = z.infer<typeof finding_counts_request_schema>;

const count_schema = z.int().min(0).max(FINDING_STORE_MAX);
/**
 * 200 for the counts: what a folded panel may know. The one strict reply: anything beside the four numbers is a leak,
 * so a reader refuses it whole instead of dropping it. A new field belongs on the page read.
 */
export const finding_counts_reply_schema = z.strictObject({
  open: count_schema,
  deferred: count_schema,
  resolved: count_schema,
  dismissed: count_schema,
});
export type FindingCounts = z.infer<typeof finding_counts_reply_schema>;

/** `?[state=][&lineage=][&limit=][&before=]`: newest first; `before` is the last reply's `next_before`, a `seq`. */
export const finding_page_request_schema = z.strictObject({
  state: finding_state_schema.optional(),
  lineage: lineage_schema.optional(),
  limit: z.int().min(1).max(FINDINGS_PAGE_MAX).default(FINDINGS_PAGE_DEFAULT),
  before: seq_schema.optional(),
});
export type FindingPageRequest = z.infer<typeof finding_page_request_schema>;
export type FindingPageRequestInput = z.input<typeof finding_page_request_schema>;

/** `?id=[&before=]`: one finding and its newest history; `before` is a `rev`. */
export const finding_detail_request_schema = z.strictObject({ id: finding_id_schema, before: rev_schema.optional() });
export type FindingDetailRequest = z.infer<typeof finding_detail_request_schema>;

export const finding_read_request_schema = z.union([finding_detail_request_schema, finding_page_request_schema]);
export type FindingReadRequest = z.infer<typeof finding_read_request_schema>;

/** A `GET /findings` request from its query string: owned by shared-memory.ts `query_fields` — see the note there. */
export function parse_findings_query(params: URLSearchParams): z.ZodSafeParseResult<FindingReadRequest> {
  return finding_read_request_schema.safeParse(query_fields(params, ['limit', 'before']));
}

/** A `GET /findings/counts` request from its query string. */
export function parse_finding_counts_query(params: URLSearchParams): z.ZodSafeParseResult<FindingCountsRequest> {
  return finding_counts_request_schema.safeParse(query_fields(params, []));
}

/** The query string (no `?`) for any of the three reads. What is undefined is left out. */
export function findings_query(request: FindingCountsRequest | FindingPageRequestInput | FindingDetailRequest): string {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(request)) if (value !== undefined) params.set(name, String(value));
  return params.toString();
}

/** Newest first, and a cursor that is exactly the last item: the rule both paged reads share. */
function paged(numbers: readonly number[], next_before: number | null): boolean {
  return numbers.every((n, i) => i === 0 || n < numbers[i - 1]!) && (next_before === null || next_before === numbers.at(-1));
}

/**
 * One session's checklist, by lineage, as it stands at the read, even after that session closed. The bridge joins it: it
 * is no part of a finding, and a finding never changes it. Null or absent is unknown, never zero.
 */
const progress_schema = plan_progress_schema.nullable().optional();

/**
 * 200 for a page. `next_before` is null when this page reached the oldest finding. `progress` is that of the `lineage`
 * the read named; a read that named none has no such field.
 */
export const finding_page_reply_schema = z
  .object({ findings: z.array(finding_record_schema).max(FINDINGS_PAGE_MAX), next_before: seq_schema.nullable(), progress: progress_schema })
  .refine((reply) => paged(reply.findings.map((finding) => finding.seq), reply.next_before), 'a page is newest first by seq, and its cursor is its last seq');
export type FindingPageReply = z.infer<typeof finding_page_reply_schema>;

/**
 * 200 for one finding, newest entries first. An id that is not there is `finding: null` with no history, not a 404 (a
 * 404 is a bridge from before the route).
 * `progress` is that of the session it was seen in (`source.lineage`).
 */
export const finding_detail_reply_schema = z
  .object({
    finding: finding_record_schema.nullable(),
    history: z.array(finding_entry_schema).max(FINDING_HISTORY_PAGE),
    next_before: rev_schema.nullable(),
    progress: progress_schema,
  })
  .refine((reply) => paged(reply.history.map((entry) => entry.rev), reply.next_before), 'a history is newest first by rev, and its cursor is its last rev')
  .refine((reply) => (reply.history[0]?.rev ?? 0) <= (reply.finding?.rev ?? 0), 'no entry is newer than its finding');
export type FindingDetailReply = z.infer<typeof finding_detail_reply_schema>;

/** 200 for an action: the finding as it stands after it. */
export const finding_action_reply_schema = z.object({ ok: z.literal(true), finding: finding_record_schema });
export type FindingActionReply = z.infer<typeof finding_action_reply_schema>;

// ── Refusals ──────────────────────────────────────────────────────────────────────────────────────────────────

/**
 * Every refusal, with its status; each one stored nothing. `invalid`: the request does not parse. `no_writer`: a
 * submission from no pane, or one the bridge cannot tie to a lineage. `not_operator`: an action without the decision
 * secret. `stale_rev`: the finding has moved past `if_rev`. `stale_note`: the note is not at the rev to promote.
 * `submission_conflict`: this producer already used the submission id for another body. `unknown_finding`: `id`,
 * `repeats` or a linked finding is not in the store. `bad_transition`: the decision does not apply to its state.
 * `not_a_note`: the value to promote is not text. `off`: the Shared memory switch. `full`: a cap would be passed
 * (a submission and a promotion meet the store's earlier: FINDING_STORE_DECISION_BYTES).
 */
export const FINDING_REFUSALS = {
  invalid: 400,
  no_writer: 403,
  not_operator: 403,
  stale_rev: 409,
  stale_note: 409,
  submission_conflict: 409,
  unknown_finding: 422,
  bad_transition: 422,
  not_a_note: 422,
  off: 503,
  full: 507,
} as const;
export type FindingRefusal = keyof typeof FINDING_REFUSALS;

const error_schema = z.string().max(FINDING_ERROR_MAX);

/** The 409s, each with what a reader needs to decide again. */
export const finding_conflict_reply_schema = z.discriminatedUnion('code', [
  z.object({ ok: z.literal(false), code: z.literal('stale_rev'), error: error_schema, current: finding_record_schema }),
  /** The note as it stands, or null when it is gone. */
  z.object({ ok: z.literal(false), code: z.literal('stale_note'), error: error_schema, current: memory_record_schema.nullable() }),
  /** The finding the submission id already made or repeated. */
  z.object({ ok: z.literal(false), code: z.literal('submission_conflict'), error: error_schema, id: finding_id_schema }),
]);
export type FindingConflictReply = z.infer<typeof finding_conflict_reply_schema>;

/** Any refusal. One made before the route's own checks (an Origin, a missing database) may carry no `code`. */
export const finding_error_reply_schema = z.object({
  ok: z.literal(false).optional(),
  code: z.enum(Object.keys(FINDING_REFUSALS) as [FindingRefusal, ...FindingRefusal[]]).optional(),
  error: error_schema,
});
export type FindingErrorReply = z.infer<typeof finding_error_reply_schema>;
