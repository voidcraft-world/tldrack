/**
 * One follow-up of a goal as a text that the operator can hand on: what it would say, what it rests on, and whether an approved one still
 * holds. This file owns the shapes and what a page may send. `bridge/tldrack/project_map/proposal_routes.py` is its Python twin, and one
 * exchange defines both: tests/fixtures/map-proposals.json. What may travel, what a key is of and what breaks an approved text: owned by
 * `bridge/tldrack/project_map/proposals.py`, see the note there.
 *
 * - **An approval starts nothing.** It keeps one version of one text. No session, pull request, review, fix or job comes of it, and no goal,
 *   idea or plan changes. A preview keeps nothing at all, so to leave one is nothing to undo.
 * - **Nothing here is believed because it was suggested.** `evidence` is what the operator read `against` the case and `for` it. What only
 *   `asks` is beside that and is no evidence. `also` are others that ask the same, and counts for nothing. `independent` is how many other
 *   sessions did the work that was read.
 * - **Only `text` travels.** The rest is for the operator's eyes: it has the ids of the map and words that no worker may see. `parts` says which of
 *   somebody's words may not go (`blocked`), and a page shows those as staying here.
 * - **What is approved is what was reviewed.** A page sends the `key` of the preview that showed exactly this text. Null: it cannot be
 *   approved. `stale_rev` means that something moved: keep what the operator typed, and preview it again.
 * - **An approved text is good while `broken` is empty.** It is asked anew at each read, so what carries a text on reads it right before.
 * - **`there`: the step has the text by now.** It is then not as it was approved, so `broken` has `target`, and nothing is left to do.
 *   What adds it: `map-handoff.ts`.
 * - **They are the operator's alone**, to read too: no session previews, approves or declines one, or learns of it here.
 *
 * They are ops of `POST /map` (`project-map.ts`), with the refusals of that, and strict like all of it.
 */
import { z } from 'zod';

import { finding_submission_id_schema } from './finding-parts.ts';
import { MAP_CASE_READ_MAX, MAP_CASE_STALE, MAP_CASE_STATES, map_case_evidence_schema, map_case_ref_schema } from './map-cases.ts';
import { map_case_id_schema, map_goal_id_schema, map_goal_plan_schema, map_goal_schema } from './map-goals.ts';
import { MAP_CHECK_KINDS, MAP_QUESTION_KINDS, map_question_outcome_schema } from './map-questions.ts';
import { MAP_DIGEST_RE, MAP_EVIDENCE_MAX, MAP_PAGE_MAX, MAP_TEXT_RE, map_error_reply_schema, map_project_id_schema, map_project_schema, map_record_id_schema, map_ref_schema } from './project-map.ts';

/** Plan steps that one goal offers as a target. */
export const MAP_TARGETS_MAX = 50;
/** Evidence of one proposal: every reading of a case, and what the question rests on. */
export const MAP_PROPOSAL_EVIDENCE_MAX = MAP_CASE_READ_MAX + MAP_EVIDENCE_MAX + 4;
/** Characters of a text that is looked at. What may be approved is shorter: `room`. */
export const MAP_PROPOSAL_TEXT_MAX = 8000;
/** Proposals of one reply. It says how many more there are. */
export const MAP_PROPOSALS_MAX = 50;
export const MAP_PROPOSAL_ID_RE = /^proposal-[0-9a-f]{12}$/;
export const MAP_PROPOSAL_ACTS = ['approve', 'decline'] as const;
/** What a piece of evidence is to the case, in the order that they come. `asks`: it is the suggestion, or what only that rests on. */
export const MAP_PROPOSAL_SIDES = ['against', 'for', 'asks'] as const;
/** Why somebody's words do not travel: no worker may see them, they hold a secret or an id of the rack, or they repeat a lesson. */
export const MAP_PART_BLOCKED = ['access', 'secret', 'tracking', 'lesson'] as const;
/**
 * Why a text cannot be approved as it is. `private`: it quotes what no worker may see. `long`: its target has no room for it. `there`: the target
 * says it already.
 */
export const MAP_TEXT_BLOCKED = ['secret', 'tracking', 'lesson', 'private', 'long', 'there'] as const;
export type MapTextBlocked = (typeof MAP_TEXT_BLOCKED)[number];
/**
 * What does not hold any more of an approved text: there is a later version, the goal changed or is not active, the question is not asked in these
 * words, the evidence reads otherwise, a worker may no longer see what it is made of, the plan step moved on, it repeats a lesson now, or its words
 * were removed with a source.
 */
export const MAP_PROPOSAL_BROKEN = ['superseded', 'goal', 'question', 'evidence', 'access', 'target', 'lesson', 'purged'] as const;
export type MapProposalBroken = (typeof MAP_PROPOSAL_BROKEN)[number];

/** Who may ask them: see `MAP_OPS`. */
export const MAP_PROPOSAL_OPS = { preview_followup: 'operator', approve_text: 'operator', decline_text: 'operator', proposals: 'operator' } as const;
export type MapProposalOp = keyof typeof MAP_PROPOSAL_OPS;

const { at: count_schema, rev: rev_schema, title: line_schema } = map_goal_schema.shape;
const words_schema = map_case_evidence_schema.shape.said;
const key_schema = z.string().regex(MAP_DIGEST_RE);
const text_schema = z
  .string()
  .regex(MAP_TEXT_RE)
  .refine((text) => text.trim() !== '' && [...text].length <= MAP_PROPOSAL_TEXT_MAX, `1 to ${MAP_PROPOSAL_TEXT_MAX} characters`);
const distinct = (values: readonly unknown[]) => new Set(values).size === values.length;

export const map_proposal_id_schema = z.string().regex(MAP_PROPOSAL_ID_RE);
/** One question of `next_questions`, by what it is about: its `id`, its `kind` and the `ref` of what is at stake. */
export const map_question_ref_schema = z
  .strictObject({ id: map_record_id_schema, kind: z.enum(MAP_QUESTION_KINDS), ref: map_record_id_schema.nullable() })
  .refine(({ kind, ref }) => (kind === 'next_decision') === (ref === null), { path: ['ref'], message: 'is the record at stake, and a card names its decision only in words' });
export type MapQuestionRef = z.infer<typeof map_question_ref_schema>;
export const map_target_ref_schema = z.strictObject({ plan: map_goal_plan_schema.shape.plan, step: map_goal_plan_schema.shape.step.unwrap() });
export type MapTargetRef = z.infer<typeof map_target_ref_schema>;

// ── Requests ──────────────────────────────────────────────────────────────────────────────────────────────────

const named = { project: map_project_id_schema, goal: map_goal_id_schema, question: map_question_ref_schema, target: map_target_ref_schema.nullable() };
/** `target`: the plan step that would get it, or null for a plan that is not there yet. `text`: the operator's. Without it the draft is looked at. */
export const map_preview_followup_request_schema = z.strictObject({ op: z.literal('preview_followup'), ...named, text: text_schema.optional() });
/** `key` and `text` are those of one preview. `press` is made once by the client, so the same request again keeps nothing more. */
export const map_approve_text_request_schema = z.strictObject({ op: z.literal('approve_text'), press: finding_submission_id_schema, ...named, key: key_schema, text: text_schema });
/** Do not hand this on, or take an approval back. `if_version`: the last one that the page knows of, 0 when there is none. */
export const map_decline_text_request_schema = z.strictObject({ op: z.literal('decline_text'), press: finding_submission_id_schema, ...named, if_version: count_schema });
export const map_proposals_request_schema = z.strictObject({ op: z.literal('proposals'), project: map_project_id_schema });
export const map_proposal_request_schema = z.discriminatedUnion('op', [
  map_preview_followup_request_schema,
  map_approve_text_request_schema,
  map_decline_text_request_schema,
  map_proposals_request_schema,
]);
export type MapProposalRequest = z.input<typeof map_proposal_request_schema>;

// ── What a proposal is made of ────────────────────────────────────────────────────────────────────────────────

/** Somebody's words. `text` null: nobody said any. */
export const map_proposal_part_schema = z
  .strictObject({ text: words_schema, blocked: z.enum(MAP_PART_BLOCKED).nullable() })
  .refine(({ text, blocked }) => text !== null || blocked === null, { path: ['blocked'], message: 'is of words that somebody said' });
export const map_proposal_parts_schema = z.strictObject({ question: map_proposal_part_schema, check: map_proposal_part_schema, stop: map_proposal_part_schema });
export const map_proposal_goal_schema = z.strictObject({ id: map_goal_id_schema, rev: rev_schema, title: line_schema });
export const map_proposal_case_schema = z.strictObject({ id: map_case_id_schema, title: line_schema, conditions: line_schema.nullable(), state: z.enum(MAP_CASE_STATES) });
const outcomes_schema = z.array(map_question_outcome_schema).length(2);

const proof = {
  travels: z.boolean(),
  /** Where a person finds it without the map: a step of a run, a pull request or a file. Null: it is only on the map. */
  place: words_schema,
  /** The revision of the map at which the record became this, and the commit or digest that it names. Null: it says none. */
  rev: rev_schema.nullable(),
  revision: line_schema.nullable(),
  digest: key_schema,
};
const ref_schema = z.union([map_ref_schema, map_case_ref_schema]);
const placed = ({ place, travels }: { place: string | null; travels: boolean }) => place === null || travels;
const PLACED = { path: ['place'], message: 'is there for what a worker may see' };
/**
 * `title` null: it cannot be read now. `reason`: why the operator read it so. `stale`: why it is not what was read any more. `maker`: who wrote it, null when
 * nobody knows. `same`: by a session that is behind the question.
 */
export const map_proposal_evidence_schema = z
  .strictObject({
    ref: ref_schema,
    side: z.enum(MAP_PROPOSAL_SIDES),
    title: line_schema.nullable(),
    said: words_schema,
    reason: words_schema,
    stale: z.array(z.enum(MAP_CASE_STALE)).max(MAP_CASE_STALE.length),
    maker: line_schema.nullable(),
    same: z.boolean(),
    ...proof,
  })
  .refine(placed, PLACED)
  .refine(({ reason, side }) => (reason === null) === (side === 'asks'), { path: ['reason'], message: 'is there for what the operator read against the case' });
export type MapProposalEvidence = z.infer<typeof map_proposal_evidence_schema>;

export const map_also_asked_schema = z.strictObject({ ref: map_record_id_schema, title: line_schema, state: line_schema.nullable(), maker: line_schema.nullable(), same: z.boolean() });
export const map_other_proposal_schema = z.strictObject({
  proposal: map_proposal_id_schema,
  version: rev_schema,
  act: z.enum(MAP_PROPOSAL_ACTS),
  at: count_schema,
  goal: map_goal_id_schema,
  target: map_target_ref_schema.nullable(),
});
export const map_target_option_schema = z.strictObject({ ...map_target_ref_schema.shape, plan_title: line_schema, title: line_schema });
/** The step as it is now. `notes` is what it says already, and `revision` is of all that it says. */
export const map_target_schema = z.strictObject({ ...map_target_option_schema.shape, state: line_schema, notes: text_schema.nullable(), revision: key_schema });
export const map_text_state_schema = z
  .strictObject({ draft: text_schema.nullable(), now: text_schema.nullable(), blocked: z.enum(MAP_TEXT_BLOCKED).nullable(), room: count_schema })
  .refine(({ now, blocked }) => now !== null || blocked === null, { path: ['blocked'], message: 'is of a text' });

// ── What is kept ──────────────────────────────────────────────────────────────────────────────────────────────

export const map_kept_evidence_schema = z.strictObject({ ref: ref_schema, side: z.enum(MAP_PROPOSAL_SIDES), ...proof }).refine(placed, PLACED);
export const map_kept_target_schema = z.strictObject({ ...map_target_ref_schema.shape, revision: key_schema.nullable() });
/** What was approved: the `text` that travels, and beside it the question, its check, its outcomes and its stop as they were. */
export const map_proposal_says_schema = z.strictObject({ question: words_schema.unwrap(), check: words_schema, outcomes: outcomes_schema, stop: words_schema, text: text_schema });
/** One version of a proposal. `goal_rev` is the goal as it was, `rev` and `at` are of the press. `says` null: a decline, or its words were removed. */
export const map_proposal_schema = z
  .strictObject({
    proposal: map_proposal_id_schema,
    version: rev_schema,
    rev: rev_schema,
    at: count_schema,
    act: z.enum(MAP_PROPOSAL_ACTS),
    goal: map_goal_id_schema,
    goal_rev: rev_schema,
    case: map_case_id_schema.nullable(),
    question: map_question_ref_schema,
    target: map_kept_target_schema.nullable(),
    evidence: z.array(map_kept_evidence_schema).max(MAP_PROPOSAL_EVIDENCE_MAX),
    key: key_schema.nullable(),
    says: map_proposal_says_schema.nullable(),
    broken: z.array(z.enum(MAP_PROPOSAL_BROKEN)).refine(distinct, 'a reason is there once'),
    there: z.boolean(),
  })
  .superRefine((said, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: 'custom', path: [path], message });
    const approved = said.act === 'approve';
    for (const name of ['case', 'key'] as const) if ((said[name] !== null) !== approved) return issue(name, 'is there for an approval');
    if (said.evidence.length > 0 !== approved) return issue('evidence', 'is that of an approval');
    if (said.broken.length > 0 && !approved) return issue('broken', 'is of an approval');
    if ((said.says !== null) !== (approved && !said.broken.includes('purged'))) return issue('says', 'is there for an approval until what it was made of is removed');
    if (said.there && (said.says === null || said.target === null)) issue('there', 'is of a text that was approved for a step');
  });
export type MapProposal = z.infer<typeof map_proposal_schema>;

// ── Replies ───────────────────────────────────────────────────────────────────────────────────────────────────

/**
 * 200 for `preview_followup`. `parts` are the question, its check (of the kind `check`) and when to stop, as they were written. `kept`: the last version of
 * this very proposal. `targets`: the steps still to run of the plans that the goal links.
 */
export const map_preview_followup_reply_schema = z
  .strictObject({
    project: map_project_schema,
    rev: count_schema,
    read_at: count_schema,
    proposal: map_proposal_id_schema,
    goal: map_proposal_goal_schema,
    case: map_proposal_case_schema,
    question: map_question_ref_schema,
    parts: map_proposal_parts_schema,
    check: z.enum(MAP_CHECK_KINDS),
    outcomes: outcomes_schema,
    evidence: z.array(map_proposal_evidence_schema).min(1).max(MAP_PROPOSAL_EVIDENCE_MAX),
    independent: count_schema,
    also: z.array(map_also_asked_schema).max(MAP_PAGE_MAX),
    others: z.array(map_other_proposal_schema).max(MAP_PAGE_MAX),
    targets: z.array(map_target_option_schema).max(MAP_TARGETS_MAX),
    target: map_target_schema.nullable(),
    text: map_text_state_schema,
    key: key_schema.nullable(),
    kept: map_proposal_schema.nullable(),
  })
  .superRefine((reply, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    const { evidence, text, key } = reply;
    if (!distinct(evidence.map(({ ref }) => ref))) return issue(['evidence'], 'a piece of evidence is there once');
    if (reply.goal.rev > reply.rev) return issue(['goal', 'rev'], 'is not newer than the view');
    if (reply.parts.question.text === null) return issue(['parts', 'question', 'text'], 'is what is asked');
    const sides = evidence.map(({ side }) => MAP_PROPOSAL_SIDES.indexOf(side));
    if (sides.some((side, i) => i > 0 && side < sides[i - 1]!)) return issue(['evidence'], 'has what is against the case first, and what only asks last');
    const backed = evidence.some(({ side, title }) => side !== 'asks' && title !== null);
    if ((key !== null) !== (backed && text.now !== null && text.blocked === null)) return issue(['key'], 'is there for a text that may be approved: something that was read backs it, and nothing stops it');
    if (reply.kept && reply.kept.proposal !== reply.proposal) issue(['kept', 'proposal'], 'is this one');
  });
export type MapPreviewFollowupReply = z.infer<typeof map_preview_followup_reply_schema>;

/** 200 for `proposals`: the last version of each, the newest first. */
export const map_proposals_reply_schema = z
  .strictObject({ project: map_project_schema, rev: count_schema, read_at: count_schema, proposals: z.array(map_proposal_schema).max(MAP_PROPOSALS_MAX), more: count_schema })
  .superRefine(({ rev, proposals }, ctx) => {
    const issue = (message: string) => ctx.addIssue({ code: 'custom', path: ['proposals'], message });
    if (!distinct(proposals.map(({ proposal }) => proposal))) return issue('a proposal is there once');
    if (proposals.some((each, i) => each.rev > (i > 0 ? proposals[i - 1]!.rev : rev))) issue('come with the newest first, and none is newer than the view');
  });
export type MapProposalsReply = z.infer<typeof map_proposals_reply_schema>;

/** 200 for `approve_text` and `decline_text`. `replayed`: it was so before, and nothing was kept. */
export const map_proposal_receipt_schema = z.strictObject({ ok: z.literal(true), rev: rev_schema, proposal: map_proposal_schema, replayed: z.boolean() });
export type MapProposalReceipt = z.infer<typeof map_proposal_receipt_schema>;

export const map_proposal_reply_schemas = {
  preview_followup: map_preview_followup_reply_schema,
  approve_text: map_proposal_receipt_schema,
  decline_text: map_proposal_receipt_schema,
  proposals: map_proposals_reply_schema,
} as const satisfies Readonly<Record<MapProposalOp, z.ZodType>>;

// ── Refusals ──────────────────────────────────────────────────────────────────────────────────────────────────

/** The last version of the proposal that a stale press was of, 0 when there is none. */
export const map_proposals_current_schema = z.strictObject({ kind: z.literal('proposals'), proposal: map_proposal_id_schema, version: count_schema });
/**
 * A refusal of MAP_REFUSALS. `stale_rev`: what was reviewed is not how it is, or another version came since. `unknown_ref`: the goal does not ask that
 * question now, or links no such step that is still to run. `bad_transition`: the goal is not active, or nothing that can be read backs it. `invalid`: the
 * text may not travel. `full`: the project has all the approvals and declines that it may have.
 */
export const map_proposals_error_schema = z
  .strictObject({ ...map_error_reply_schema.shape, current: map_proposals_current_schema.optional() })
  .refine(({ code, current }) => (code === 'stale_rev') === (current !== undefined), { path: ['current'], message: 'a stale revision, and no other refusal, comes with what it is now' })
  .refine(({ code, reason }) => (code === 'unplaced') === (reason !== undefined), { path: ['reason'], message: 'an unplaced project, and no other refusal, comes with why' });
export type MapProposalsError = z.infer<typeof map_proposals_error_schema>;
