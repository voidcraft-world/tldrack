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
 * - **Three doors.** A session's pane POSTs a *submission* to FINDINGS_ROUTE, or a *fix claim* to FINDINGS_FIX_ROUTE.
 *   The operator's page POSTs an *action* (promote, link, ungroup, or a decision) to FINDINGS_ACTION_ROUTE. A reviewer's
 *   submission has the same shape but reaches the store inside the bridge, never over HTTP.
 * - **Who is never in a request.** Requests are strict. A submission that carries an author, a source, a run or a state
 *   is refused: the bridge stamps those from the pane (or the audit), and a finding always starts Open.
 * - **Revision.** A finding's `rev` is the number of entries in its history: 1 when made, one more per entry. An action
 *   names the rev it read (`if_rev`); any entry since, a repeat included, makes it stale, and the 409 carries the
 *   finding as it stands. A client never retries a decision on its own.
 * - **Order.** `seq` is a finding's place in the store, given once. Pages are newest first by `seq`, so a decision or a
 *   repeat moves no row and a cursor never skips or repeats one.
 * - **Safe to retry.** A `submission_id` belongs to its producer (the pane's lineage, or the audit), and its reports and
 *   fix claims share one set of ids. The same id with the same body, compared as parsed, answers with the first receipt;
 *   with another body, or as the other kind of request, it is refused. A note is
 *   promoted once per key and rev: again, even after the note is gone, answers with the finding it made.
 * - **A repeat** (`repeats` in a submission) adds a whole report, with its own observer, to an existing finding. It
 *   makes no new finding and changes no decision.
 * - **A problem** is a head finding and the findings grouped under it: `same_as` names the head, and is null on a head. The
 *   operator groups with a `link` of kind `repeat`, and `ungroup` undoes it. Only a finding's own newest `linked` repeat
 *   or `ungrouped` entry says where it belongs. A link to a grouped finding is stored as a link to that one's head, and a
 *   link that would put a head under its own problem is refused (`group_cycle`). A head that joins another problem brings
 *   its members, and takes them along when it is ungrouped. Each finding keeps its own observer, history and state.
 *   A store may hold `repeat` links from before problems, which nothing checked. They group too, taken in the order they
 *   were made; one that would close a loop, or pass FINDING_GROUP_MAX, groups nothing.
 * - **A problem is decided whole, or not at all.** A decision with `group: true` names the head and every member, each at
 *   the rev that was read. One that has moved, joined or left since makes it stale (`stale_group`), and the 409 carries
 *   the problem as it stands. In one transaction the decision then enters every finding whose state it applies to; one
 *   that is settled already keeps its own decision, and gets no entry. When it applies to none it is `bad_transition`.
 * - **A fix claim** is a session's word that a pull request fixes a finding. It adds an entry and changes no state. With a
 *   `proof` it also says that the fix has landed. Once GitHub shows it on the default branch of a repository the bridge serves,
 *   the whole problem is resolved, with the session as the actor and the proof as the reason. FINDING_RESOLUTIONS says what
 *   came of it; the claim is stored either way. A problem that came back, was dismissed, or was reopened after a resolve
 *   is left to the operator. The one
 *   that a fix job makes has the job's id as its `submission_id`. A job, and whether a fix has landed: owned by fixes.ts —
 *   see the note there.
 * - **Came back** is derived, never stored, and changes no state: `finding_problem` owns it.
 * - **Text stays on its routes.** The counts read holds numbers only. A finding's text is read only from FINDINGS_ROUTE
 *   and FINDINGS_MATCH_ROUTE: never in a URL, a refusal's message, a hook reply, the snapshot, an event or a log line.
 * - **A bridge from before problems** sends none of `same_as`, `fix`, `decided_at`, `seen_at` and the counts' `problems`,
 *   and answers 404 on the two newer routes. Absent is unknown: never "in no group", "no fix" or zero.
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
  query_string,
} from './shared-memory.ts';

/** GET: a page, or one finding with its history. POST: a session's submission. */
export const FINDINGS_ROUTE = '/findings';
/** GET: how many findings are in each state, and nothing else. */
export const FINDINGS_COUNTS_ROUTE = '/findings/counts';
/** POST: the operator's promote, link, ungroup and decisions, with the decision secret. */
export const FINDINGS_ACTION_ROUTE = '/findings/action';
/** POST: a session's claim that a pull request fixes a finding. */
export const FINDINGS_FIX_ROUTE = '/findings/fix';
/** POST: the known problems a description looks like. A read, by POST so that the text is in no URL. */
export const FINDINGS_MATCH_ROUTE = '/findings/match';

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
/** Fix claims one finding takes. With FINDING_REPEATS_MAX, still far under FINDING_HISTORY_MAX: the same reason. */
export const FINDING_CLAIMS_MAX = 50;
/** Findings in one problem, its head included. A link that would pass it is refused (`full`). */
export const FINDING_GROUP_MAX = 100;
/** Submissions one producer may have stored, repeats and fix claims included: one session cannot fill the store. */
export const FINDING_PRODUCER_MAX = 200;
/** Findings the store holds. Nothing is ever evicted to make room. */
export const FINDING_STORE_MAX = 10_000;
/** What the store holds in all: the compact JSON bytes of its findings and their history. */
export const FINDING_STORE_MAX_BYTES = 64 * 1024 * 1024;
/**
 * The end of FINDING_STORE_MAX_BYTES that only the operator's links, ungroups and decisions may use. A submission,
 * a repeat, a fix claim, a session's resolve or a promotion that would pass the rest is refused, so what agents store can never use up the room the
 * operator needs to decide.
 */
export const FINDING_STORE_DECISION_BYTES = 4 * 1024 * 1024;
export const FINDINGS_PAGE_DEFAULT = 25;
export const FINDINGS_PAGE_MAX = 100;
/** History entries in one detail reply; `before` reads further back. */
export const FINDING_HISTORY_PAGE = 50;
/** Problems in one match reply. */
export const FINDING_MATCHES_MAX = 5;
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
export function finding_text_schema(max: number) {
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
export const finding_reason_schema = finding_text_schema(FINDING_NOTE_MAX_BYTES);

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
const evidence_fields = { text: finding_text_schema(FINDING_EVIDENCE_MAX_BYTES), link: finding_link_schema.optional() };
export const finding_evidence_schema = z.object(evidence_fields);
export type FindingEvidence = z.infer<typeof finding_evidence_schema>;

/** What an observer says about a bug. All four are required: a finding someone else can act on has each. */
const report_fields = {
  description: finding_text_schema(FINDING_DESCRIPTION_MAX_BYTES),
  impact: finding_text_schema(FINDING_NOTE_MAX_BYTES),
  evidence: z.array(finding_evidence_schema).min(1).max(FINDING_EVIDENCE_MAX),
  /** The smallest check that would confirm or refute it. */
  next_check: finding_text_schema(FINDING_NOTE_MAX_BYTES),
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

// ── A fix claim: POST /findings/fix ───────────────────────────────────────────────────────────────────────────

/**
 * "This pull request fixes that finding", from a session's pane. `id` may name a head or a member: a fix counts for the
 * whole problem. 200 is `finding_fix_claim_reply_schema`, a receipt for the entry the claim made.
 */
export const finding_fix_claim_schema = z.strictObject({
  submission_id: finding_submission_id_schema,
  id: finding_id_schema,
  /** The pull request, or the page of a commit that landed with none. A bare hash is no claim: the operator could not open it. */
  ref: finding_link_schema,
  /** What the session saw that shows it is fixed: resolve the problem, if the fix has landed. No part of what the retry id stands for. */
  proof: finding_reason_schema.optional(),
});
export type FindingFixClaim = z.infer<typeof finding_fix_claim_schema>;

/**
 * What came of a claim with a proof. `not_landed`: not on the default branch. `unproven`: GitHub did not say. `not_served`: in
 * no repository of this bridge. `came_back`, `decided`, `other_fix`, `new_report`: the operator's to judge. `changed`: the
 * problem moved while GitHub was asked. `full`: no room for a decision.
 */
export const FINDING_RESOLUTIONS = ['resolved', 'not_landed', 'unproven', 'not_served', 'came_back', 'decided', 'other_fix', 'new_report', 'changed', 'full'] as const;
export type FindingResolution = (typeof FINDING_RESOLUTIONS)[number];

/** `resolution` answers a claim with a proof, and only that. */
export const finding_fix_claim_reply_schema = finding_submission_reply_schema.extend({ resolution: z.enum(FINDING_RESOLUTIONS).optional() });
export type FindingFixClaimReply = z.infer<typeof finding_fix_claim_reply_schema>;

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
 * What the operator attaches to a finding: another finding that reports the same bug, which groups this one under it, or
 * evidence of a fix, a link or a commit. A fix resolves nothing until the operator says so.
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

/** Take a finding out of the problem it is grouped under. Refused (`not_grouped`) for one that is under no head. */
export const finding_ungroup_schema = z.strictObject({ action: z.literal('ungroup'), id: finding_id_schema, if_rev: rev_schema });
export type FindingUngroup = z.infer<typeof finding_ungroup_schema>;

/**
 * A decision about one finding, or with `group: true` about the whole problem `id` is the head of. `members` is then the
 * rest of the problem as the operator saw it, each at the rev that was read, and empty for a problem of one. The two go
 * together, so a client that forgets the members is refused instead of deciding about the head alone.
 */
export const finding_decision_schema = z
  .strictObject({
    action: z.enum(FINDING_DECISIONS),
    id: finding_id_schema,
    if_rev: rev_schema,
    reason: finding_reason_schema,
    group: z.literal(true).optional(),
    members: z
      .array(z.strictObject({ id: finding_id_schema, if_rev: rev_schema }))
      .max(FINDING_GROUP_MAX - 1)
      .optional(),
  })
  .refine(({ group, members }) => (group === undefined) === (members === undefined), { path: ['members'], message: 'a group decision, and no other, names its members' })
  .refine(({ id, members = [] }) => new Set([id, ...members.map((member) => member.id)]).size === members.length + 1, {
    path: ['members'],
    message: 'a problem holds a finding once, and its head is not a member',
  });
export type FindingDecisionAction = z.infer<typeof finding_decision_schema>;

export const finding_action_schema = z.discriminatedUnion('action', [
  finding_promote_schema,
  finding_link_action_schema,
  finding_ungroup_schema,
  finding_decision_schema,
]);
export type FindingAction = z.infer<typeof finding_action_schema>;

// ── A record ──────────────────────────────────────────────────────────────────────────────────────────────────

const agent_schema = z.object({ kind: z.literal('agent'), lineage: lineage_schema, name: label_schema });

/** Who saw the bug. A label is the name when it was written; the lineage or the audit id is the identity. */
export const finding_observer_schema = z.discriminatedUnion('kind', [
  agent_schema,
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
  text: finding_text_schema(MEMORY_VALUE_MAX_BYTES),
  updated_at: at_schema,
});
export type FindingNote = z.infer<typeof finding_note_schema>;

/** The newest fix of a finding, attached (`operator`) or claimed (`agent`), whichever came last. */
export const finding_fix_schema = z.object({
  ref: z.union([finding_link_schema, z.string().regex(FINDING_REVISION_RE)]),
  at: at_schema,
  by: z.enum(['operator', 'agent']),
});
export type FindingFix = z.infer<typeof finding_fix_schema>;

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
    // Each is absent on a bridge from before problems, and is about this finding alone: `finding_problem` reads a whole one.
    /** The head of the problem this is grouped under, however many links away; null when it is a head itself. */
    same_as: finding_id_schema.nullable().optional(),
    fix: finding_fix_schema.nullable().optional(),
    /** When its newest decision was, or null before the first. */
    decided_at: at_schema.nullable().optional(),
    /** Its newest decision was a session's, of a fix that had landed. Absent for the operator's, and for a job's that they started. */
    decided_by: z.literal('agent').optional(),
    /** When it was last reported: its newest repeat, or when it was made. */
    seen_at: at_schema.optional(),
  })
  .superRefine((record, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: 'custom', path: [path], message });
    if ((record.submission_id === null) === (record.note === null)) issue('note', 'a finding has a submission id or a note, never both or neither');
    if (record.note === null && (record.impact === null || record.next_check === null || record.evidence.length === 0)) {
      issue('evidence', 'a submitted finding has an impact, evidence and a next check');
    }
    const misplaced = place_issue(record.author, record);
    if (misplaced !== null) issue('author', misplaced);
    if (record.same_as === record.id) issue('same_as', 'a finding is not grouped under itself');
    if (record.decided_at === null && record.state !== 'open') issue('decided_at', 'only a decision takes a finding out of Open');
  });
export type FindingRecord = z.infer<typeof finding_record_schema>;

// ── A problem ─────────────────────────────────────────────────────────────────────────────────────────────────

/** Where a problem stands, one word each, in the order the operator reviews them. The first three wait for the operator. */
export const FINDING_STANDINGS = ['came_back', 'fix_waits', 'open', 'deferred', 'resolved', 'dismissed'] as const;
export type FindingStanding = (typeof FINDING_STANDINGS)[number];

/** What a problem's standing is read from: no text. */
export type FindingStandingFacts = Pick<FindingRecord, 'state' | 'created_at' | 'fix' | 'decided_at' | 'seen_at'>;

export interface FindingProblem {
  /** Open while any of its findings is, else Deferred while any is, else the head's own. */
  state: FindingState;
  standing: FindingStanding;
  /** The newest fix of any of its findings. */
  fix: FindingFix | null;
}

/**
 * What a problem's findings say together, the head first. The bridge's counts and match read answer by the same rules.
 *
 * - `came_back`: a finding of it was reported after the newest resolve, and nothing was decided about that finding since.
 *   A new report grouped under a resolved head and a repeat on a resolved finding both count. An old report grouped late
 *   does not: it says nothing about the fix.
 * - `fix_waits`: something is still open or deferred, and the newest fix is newer than every decision about those. A fix
 *   from before a reopen or a defer was seen then, so it does not wait again.
 */
export function finding_problem(findings: readonly [FindingStandingFacts, ...FindingStandingFacts[]]): FindingProblem {
  const newest = (times: number[]) => Math.max(Number.NEGATIVE_INFINITY, ...times);
  const waiting = findings.filter(({ state }) => state === 'open' || state === 'deferred');
  const resolved = findings.filter(({ state }) => state === 'resolved');
  const state = waiting.find((finding) => finding.state === 'open')?.state ?? waiting[0]?.state ?? findings[0].state;
  const fix = findings.reduce<FindingFix | null>((best, finding) => (finding.fix && (best === null || finding.fix.at > best.at) ? finding.fix : best), null);
  // A resolve whose time an older bridge does not say is taken as newer than everything: unknown never reads as came back.
  const resolved_at = newest(resolved.map((finding) => finding.decided_at ?? Number.POSITIVE_INFINITY));
  const came_back =
    resolved.length > 0 &&
    findings.some(({ created_at, seen_at = created_at, decided_at }) => seen_at > resolved_at && seen_at > (decided_at ?? Number.NEGATIVE_INFINITY));
  if (came_back) return { state, standing: 'came_back', fix };
  const fix_waits = waiting.length > 0 && fix !== null && fix.at > newest(waiting.map((finding) => finding.decided_at ?? Number.NEGATIVE_INFINITY));
  return { state, standing: fix_waits ? 'fix_waits' : state, fix };
}

/** A whole problem on the wire: its head, then its members, newest first by `seq`. */
const problem_schema = z
  .array(finding_record_schema)
  .min(1)
  .max(FINDING_GROUP_MAX)
  .refine(([head, ...members]) => head?.same_as === null && members.every((member) => member.same_as === head.id), 'a problem is its head, then what is grouped under it');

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

/**
 * One entry per rev, never edited. The first says how the finding was made; what was reported then is the record.
 * `ungrouped` and `claimed` come only from a bridge that knows problems.
 */
export const finding_entry_schema = z
  .discriminatedUnion('kind', [
    z.object({ kind: z.literal('captured'), ...entry_fields, actor: finding_observer_schema }),
    z.object({ kind: z.literal('promoted'), ...entry_fields, actor: operator_schema }),
    /** Another sighting, whole: its own observer, place and evidence. */
    z.object({ kind: z.literal('repeated'), ...entry_fields, actor: finding_observer_schema, submission_id: finding_submission_id_schema, ...place_fields, ...report_fields }),
    /** A `repeat` here names the head it was grouped under, also when the link that was asked for named a member. */
    z.object({ kind: z.literal('linked'), ...entry_fields, actor: operator_schema, link: finding_attachment_schema }),
    /** `finding` is the head it was under: its `same_as` just before. */
    z.object({ kind: z.literal('ungrouped'), ...entry_fields, actor: operator_schema, finding: finding_id_schema }),
    /** A session's fix claim, and where that session was. */
    z.object({ kind: z.literal('claimed'), ...entry_fields, actor: agent_schema, submission_id: finding_submission_id_schema, ...place_fields, ref: finding_link_schema }),
    z.object({
      kind: z.literal('decided'),
      ...entry_fields,
      /** A session only resolves, with the proof of a fix that had landed as its reason. */
      actor: z.discriminatedUnion('kind', [operator_schema, agent_schema]),
      decision: z.enum(FINDING_DECISIONS),
      from: finding_state_schema,
      to: finding_state_schema,
      reason: finding_reason_schema,
      /** The head of the problem it was decided with, on each finding of it. Absent when it was decided alone. */
      group: finding_id_schema.optional(),
      /** A fix job that finished by itself: it was resolved because the operator asked for that at `asked_at`, once its pull request had merged. */
      by_itself: z.object({ job: finding_submission_id_schema, asked_at: at_schema }).optional(),
    }),
  ])
  .superRefine((entry, ctx) => {
    if ((entry.kind === 'captured' || entry.kind === 'promoted') !== (entry.rev === 1)) {
      ctx.addIssue({ code: 'custom', path: ['rev'], message: 'a history starts, once, with how the finding was made' });
    }
    const misplaced = entry.kind === 'repeated' || entry.kind === 'claimed' ? place_issue(entry.actor, entry) : null;
    if (misplaced !== null) ctx.addIssue({ code: 'custom', path: ['actor'], message: misplaced });
    if (entry.kind === 'decided' && entry.actor.kind === 'agent' && (entry.decision !== 'resolve' || entry.by_itself !== undefined)) {
      ctx.addIssue({ code: 'custom', path: ['actor'], message: 'a session only resolves, and in its own name' });
    }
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
 * 200 for the counts: what a folded panel may know. The one strict reply: anything beside these numbers is a leak, so a
 * reader refuses it whole instead of dropping it. A new field belongs on the page read.
 * The four count findings, each by its own state. `problems` counts problems, each once, by the standings that wait for
 * the operator, so its sum is what waits. With a `lineage`, a problem counts when any of its findings has that source.
 */
export const finding_counts_reply_schema = z.strictObject({
  open: count_schema,
  deferred: count_schema,
  resolved: count_schema,
  dismissed: count_schema,
  problems: z.strictObject({ open: count_schema, fix_waits: count_schema, came_back: count_schema }).optional(),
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
  return query_string(request);
}

/** Newest first, and a cursor that is exactly the last item: the rule every paged read here and in reviews.ts shares. */
export function finding_paged(numbers: readonly number[], next_before: number | null): boolean {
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
  .refine((reply) => finding_paged(reply.findings.map((finding) => finding.seq), reply.next_before), 'a page is newest first by seq, and its cursor is its last seq');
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
  .refine((reply) => finding_paged(reply.history.map((entry) => entry.rev), reply.next_before), 'a history is newest first by rev, and its cursor is its last rev')
  .refine((reply) => (reply.history[0]?.rev ?? 0) <= (reply.finding?.rev ?? 0), 'no entry is newer than its finding');
export type FindingDetailReply = z.infer<typeof finding_detail_reply_schema>;

/**
 * 200 for an action: the finding as it stands after it. A group decision, and nothing else, also has `members`: the rest
 * of the problem as it stands, newest first by `seq`, those the decision did not apply to included.
 */
export const finding_action_reply_schema = z.object({
  ok: z.literal(true),
  finding: finding_record_schema,
  members: z
    .array(finding_record_schema)
    .max(FINDING_GROUP_MAX - 1)
    .optional(),
});
export type FindingActionReply = z.infer<typeof finding_action_reply_schema>;

// ── A match: POST /findings/match ─────────────────────────────────────────────────────────────────────────────

/**
 * Which known problems a description looks like. It stores nothing. Problems in every state answer, the resolved
 * and the dismissed too, so that one that came back is recognised. Asked by a pane before it files, or by the
 * operator's page, as GET FINDINGS_ROUTE is; a pane that names no live session is `no_writer`.
 *
 * `submission_id` is the one the asker is about to send, so a request that names it needs a session, as a submission does. A
 * submission that this session has sent already matches nothing: its own report is not a known problem that should stop it,
 * and sending it again answers with the first receipt.
 */
export const finding_match_request_schema = z.strictObject({
  description: report_fields.description,
  submission_id: finding_submission_id_schema.optional(),
});
export type FindingMatchRequest = z.infer<typeof finding_match_request_schema>;

/** `strong`: likely the same bug, so an agent is stopped before it files. `weak`: worth a look. The cut is the bridge's. */
export const FINDING_STRENGTHS = ['strong', 'weak'] as const;
export type FindingStrength = (typeof FINDING_STRENGTHS)[number];

/**
 * One problem, by its head's id and description. `state` and `fix` are the problem's (`finding_problem`), and `strength`
 * is that of its closest finding.
 */
export const finding_match_schema = z.object({
  id: finding_id_schema,
  description: report_fields.description,
  state: finding_state_schema,
  fix: finding_fix_schema.nullable(),
  strength: z.enum(FINDING_STRENGTHS),
});
export type FindingMatch = z.infer<typeof finding_match_schema>;

/** 200 for a match: the closest first, each problem once. Empty when nothing is alike. */
export const finding_match_reply_schema = z
  .object({ matches: z.array(finding_match_schema).max(FINDING_MATCHES_MAX) })
  .refine(({ matches }) => new Set(matches.map((match) => match.id)).size === matches.length, 'a problem matches once')
  .refine(({ matches }) => matches.every((match, i) => i === 0 || match.strength === 'weak' || matches[i - 1]!.strength === 'strong'), 'a strong match comes before a weak one');
export type FindingMatchReply = z.infer<typeof finding_match_reply_schema>;

// ── Refusals ──────────────────────────────────────────────────────────────────────────────────────────────────

/**
 * Every refusal, with its status; each one stored nothing. `invalid`: the request does not parse. `no_writer`: a
 * submission or a fix claim from no pane, or one the bridge cannot tie to a lineage. `not_operator`: an action without
 * the decision secret, so any session's. `stale_rev`: the finding has moved past `if_rev`. `stale_group`: the problem is not the one
 * the group decision names, or `id` is not its head. `stale_note`: the note is not at the rev to promote.
 * `submission_conflict`: this producer already used the submission id for another body. `unknown_finding`: `id`,
 * `repeats` or a linked finding is not in the store. `bad_transition`: the decision does not apply to its state, or to
 * that of any finding of the problem. `group_cycle`: the finding to group under is in this one's own problem.
 * `not_grouped`: there is nothing to ungroup it from.
 * `not_a_note`: the value to promote is not text. `off`: the Shared memory switch. `full`: a cap would be passed
 * (a submission and a promotion meet the store's earlier: FINDING_STORE_DECISION_BYTES).
 */
export const FINDING_REFUSALS = {
  invalid: 400,
  no_writer: 403,
  not_operator: 403,
  stale_rev: 409,
  stale_group: 409,
  stale_note: 409,
  submission_conflict: 409,
  unknown_finding: 422,
  bad_transition: 422,
  group_cycle: 422,
  not_grouped: 422,
  not_a_note: 422,
  off: 503,
  full: 507,
} as const;
export type FindingRefusal = keyof typeof FINDING_REFUSALS;

const error_schema = z.string().max(FINDING_ERROR_MAX);

/** The 409s, each with what a reader needs to decide again. */
export const finding_conflict_reply_schema = z.discriminatedUnion('code', [
  z.object({ ok: z.literal(false), code: z.literal('stale_rev'), error: error_schema, current: finding_record_schema }),
  /** The whole problem that `id` is in now, its head first: the head is another finding when `id` was grouped since. */
  z.object({ ok: z.literal(false), code: z.literal('stale_group'), error: error_schema, current: problem_schema }),
  /** The note as it stands, or null when it is gone. */
  z.object({ ok: z.literal(false), code: z.literal('stale_note'), error: error_schema, current: memory_record_schema.nullable() }),
  /** The finding the submission id already made, repeated or claimed a fix for. */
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
