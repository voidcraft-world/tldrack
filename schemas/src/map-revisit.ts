/**
 * The closed branches of a project that are worth another look, each with what came against it since. This file owns the shapes and what a
 * page may send. `bridge/tldrack/project_map/revisit_routes.py` is its Python twin, and one exchange defines both:
 * tests/fixtures/map-revisit.json. Which branch, what is one fact and what a dismissal is of: owned by
 * `bridge/tldrack/project_map/revisit.py`, see the note there.
 *
 * - **A notice is an invitation.** It opens, closes and starts nothing. `branch` has the reason that closed it and the state that it is in, as
 *   they are. A page offers the operator's own controls for that, and says "came after", never "was wrong".
 * - **It is there for a fact that came after the branch was closed**, for a branch that an active goal names. No notice is an answer: nothing
 *   that the operator read, and no known link, is against a closed branch. `unavailable` counts what cannot be read now.
 * - **Every text is somebody's own words**, and null when nobody said it. `branch.revisit` is the operator's own condition for another look.
 *   Nobody says here that it is met: a page shows it as it was written.
 * - **`missing` is what is not shown**, and no reason by itself (`map-cases.ts`).
 * - **It comes unasked only with the next question** (`map-questions.ts`, `revisits`), within the daily limit of the reading digest. The list
 *   here is for a press, takes no slot and has the dismissed ones last.
 * - **They are the operator's alone**, as the goals are: no session reads one.
 *
 * They are ops of `POST /map` (`project-map.ts`), with the refusals of that, and strict like all of it.
 */
import { z } from 'zod';

import { finding_submission_id_schema } from './finding-parts.ts';
import { MAP_CASE_KINDS, MAP_CASE_STALE, map_case_evidence_schema, map_case_ref_schema } from './map-cases.ts';
import { MAP_DAY_RE } from './map-digest.ts';
import { MAP_GOALS_MAX, map_case_id_schema, map_goal_case_schema, map_goal_id_schema, map_goal_schema } from './map-goals.ts';
import { MAP_DIGEST_RE, map_project_id_schema, map_project_schema, map_record_id_schema } from './project-map.ts';

/** Facts, missing cases and other branches that one notice names. `more` counts the rest. */
export const MAP_REVISIT_PARTS_MAX = 10;
/** Notices of one reply. It says how many more there are. */
export const MAP_REVISITS_MAX = 50;
/** How near a fact is: a link to the branch itself, to what the branch rests on or to a case that this supported, or only a goal of both. */
export const MAP_REVISIT_RELEVANCE = ['link', 'evidence', 'goal'] as const;
/** Whether one fact at least still is what the operator read. */
export const MAP_REVISIT_FRESH = ['fresh', 'stale'] as const;
/** What the check costs, as far as anybody said: reading is enough, somebody wrote it down, or nobody did. */
export const MAP_REVISIT_COST = ['read', 'stated', 'unknown'] as const;
/** As `MAP_CHECK_KINDS` (`map-questions.ts`), for what a closed branch can be held to. */
export const MAP_REVISIT_CHECKS = ['compare', 'repeat', 'test', 'weakest'] as const;
/** By which way a fact is against the branch: a link to it, a link to what it rests on, or the operator's reading of a case. */
export const MAP_REVISIT_PATHS = ['link', 'evidence', 'case'] as const;
/** What the operator can do with the branch when the check goes against it. */
export const MAP_REVISIT_TURNS = ['replace', 'reopen'] as const;
export const MAP_REVISIT_MISSING = ['contradicted', 'unmeasured', 'unavailable'] as const;
/** The states of a closed branch, by its kind. */
export const MAP_REVISIT_STATES = { decision: ['answered'], idea: ['settled', 'parked', 'declined'] } as const;

/** Who may ask them: see `MAP_OPS`. */
export const MAP_REVISIT_OPS = { revisits: 'operator', dismiss_revisit: 'operator' } as const;
export type MapRevisitOp = keyof typeof MAP_REVISIT_OPS;

const { at: count_schema, rev: rev_schema, title: line_schema } = map_goal_schema.shape;
const words_schema = map_case_evidence_schema.shape.said;
const key_schema = z.string().regex(MAP_DIGEST_RE);
const distinct = (values: readonly unknown[]) => new Set(values).size === values.length;

export const map_branch_id_schema = z.union([map_record_id_schema.startsWith('decision-'), map_record_id_schema.startsWith('idea-')]);

// ── Requests ──────────────────────────────────────────────────────────────────────────────────────────────────

export const map_revisits_request_schema = z.strictObject({ op: z.literal('revisits'), project: map_project_id_schema });
/**
 * Hear no more of this evidence for this branch, or, with `dismissed` false, hear of it again. `key` is that of the notice that was seen.
 * `press` is made once by the client, so the same request again keeps nothing more.
 */
export const map_dismiss_revisit_request_schema = z.strictObject({
  op: z.literal('dismiss_revisit'),
  press: finding_submission_id_schema,
  project: map_project_id_schema,
  branch: map_branch_id_schema,
  key: key_schema,
  dismissed: z.boolean(),
});
export const map_revisit_request_schema = z.discriminatedUnion('op', [map_revisits_request_schema, map_dismiss_revisit_request_schema]);
export type MapRevisitRequest = z.input<typeof map_revisit_request_schema>;

// ── A notice ──────────────────────────────────────────────────────────────────────────────────────────────────

const stated = { id: map_branch_id_schema, kind: z.enum(['decision', 'idea']), state: z.enum(['answered', 'settled', 'parked', 'declined']), title: line_schema };
/** The branch as it was closed: `rev` and `at` are of that. `answer` is a decision's. */
export const map_revisit_branch_schema = z.strictObject({
  ...stated,
  answer: words_schema,
  reason: words_schema,
  revisit: words_schema,
  rev: rev_schema,
  at: count_schema,
});
export const map_other_branch_schema = z.strictObject(stated);
export const map_revisit_goal_schema = z.strictObject({ id: map_goal_id_schema, rev: rev_schema, title: line_schema });

/** `goal`, `case` and its `title` are there for a reading. `reason`: what the operator, or the link, says of the fact there. */
export const map_revisit_path_schema = z
  .strictObject({
    by: z.enum(MAP_REVISIT_PATHS),
    goal: map_goal_id_schema.nullable(),
    case: map_case_id_schema.nullable(),
    title: line_schema.nullable(),
    reason: words_schema,
  })
  .superRefine((path, ctx) => {
    const wrong = (['goal', 'case', 'title'] as const).find((name) => (path[name] !== null) !== (path.by === 'case'));
    if (wrong) ctx.addIssue({ code: 'custom', path: [wrong], message: 'is there for what was read against a case' });
  });

/**
 * One premise that changed. `said` is the record's own word for what came of it, `conditions` and `revision` what it was measured under and
 * on, and `at` when it came against the branch. `stale`: why it is not what was read any more. `repeats`: how many other records are of the same
 * test. `known`: it was in a notice that the operator dismissed. Where to open it is as in `map_case_evidence_schema`.
 */
export const map_revisit_fact_schema = z
  .strictObject({
    ref: map_case_ref_schema,
    kind: z.enum(MAP_CASE_KINDS),
    title: line_schema,
    said: words_schema,
    conditions: words_schema,
    revision: line_schema.nullable(),
    at: count_schema,
    stale: z.array(z.enum(MAP_CASE_STALE)).max(MAP_CASE_STALE.length).refine(distinct, 'a reason is there once'),
    paths: z.array(map_revisit_path_schema).min(1).max(MAP_REVISIT_PARTS_MAX),
    repeats: count_schema,
    source: map_case_evidence_schema.shape.source,
    owner: map_case_evidence_schema.shape.owner,
    known: z.boolean(),
  })
  .refine(({ ref, kind }) => kind === (ref.startsWith('f-') ? 'finding' : ref.split('-')[0]), { path: ['kind'], message: 'is that of its id' });
export type MapRevisitFact = z.infer<typeof map_revisit_fact_schema>;

/** A case of a goal of the branch that nothing supports now. `stale`: how many of the records for it and against it are. */
export const map_missing_case_schema = z.strictObject({
  goal: map_goal_id_schema,
  case: map_case_id_schema,
  title: map_goal_case_schema.shape.title,
  conditions: map_goal_case_schema.shape.conditions,
  state: z.enum(MAP_REVISIT_MISSING),
  stale: count_schema,
});
/** The smallest check that could come out either way. `ref` is what says it. `text` null: nobody wrote one down. */
export const map_revisit_check_schema = z.strictObject({ kind: z.enum(MAP_REVISIT_CHECKS), text: words_schema, ref: z.union([map_case_ref_schema, map_branch_id_schema]) });
export const map_revisit_order_schema = z.strictObject({ relevance: z.enum(MAP_REVISIT_RELEVANCE), fresh: z.enum(MAP_REVISIT_FRESH), cost: z.enum(MAP_REVISIT_COST) });
export const map_revisit_more_schema = z.strictObject({ also: count_schema, facts: count_schema, missing: count_schema });

const COST: Partial<Record<(typeof MAP_REVISIT_CHECKS)[number], (typeof MAP_REVISIT_COST)[number]>> = { compare: 'read', weakest: 'unknown' };

/**
 * One closed branch to reconsider. `also`: the other branches that the same facts are against, which have no notice of their own for them.
 * `facts` has what is new first. `key` is of the branch and all its evidence. `shown_on`: the last day that it had a slot of.
 */
export const map_revisit_notice_schema = z
  .strictObject({
    key: key_schema,
    branch: map_revisit_branch_schema,
    also: z.array(map_other_branch_schema).max(MAP_REVISIT_PARTS_MAX),
    goals: z.array(map_revisit_goal_schema).min(1).max(MAP_GOALS_MAX),
    facts: z.array(map_revisit_fact_schema).min(1).max(MAP_REVISIT_PARTS_MAX),
    missing: z.array(map_missing_case_schema).max(MAP_REVISIT_PARTS_MAX),
    more: map_revisit_more_schema,
    check: map_revisit_check_schema,
    turn: z.enum(MAP_REVISIT_TURNS),
    order: map_revisit_order_schema,
    dismissed: z.boolean(),
    shown_on: z.string().regex(MAP_DAY_RE).nullable(),
  })
  .superRefine((notice, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    const { branch, also, facts, missing, more, check, turn, order, dismissed } = notice;
    for (const [path, each] of [[['branch'], branch] as const, ...also.map((other, i) => [['also', i], other] as const)]) {
      if (!each.id.startsWith(`${each.kind}-`)) return issue([...path, 'id'], 'is an id of its kind');
      if (!(MAP_REVISIT_STATES[each.kind] as readonly string[]).includes(each.state)) return issue([...path, 'state'], 'is one that closes a branch of its kind');
    }
    for (const name of ['also', 'facts', 'missing'] as const) if (more[name] > 0 && notice[name].length < MAP_REVISIT_PARTS_MAX) return issue(['more', name], 'is how many found no room');
    if (!distinct([branch.id, ...also.map(({ id }) => id)])) return issue(['also'], 'a branch is there once');
    if (!distinct(facts.map(({ ref }) => ref))) return issue(['facts'], 'a fact is there once');
    if (!distinct(missing.map((each) => each.case))) return issue(['missing'], 'a case is there once');
    const [first] = facts;
    if (!first) return;
    if (check.ref !== (check.kind === 'test' ? branch.id : first.ref)) return issue(['check', 'ref'], 'is the first fact, or the idea whose test it is');
    if (check.text === null && check.kind !== 'weakest') return issue(['check', 'text'], 'is there when somebody wrote the check down');
    if ((turn === 'replace') !== (branch.kind === 'decision')) return issue(['turn'], 'is what can be done with a branch of its kind');
    if (order.cost !== (COST[check.kind] ?? 'stated')) return issue(['order', 'cost'], 'is that of the check');
    if (first.known !== dismissed) return issue(['dismissed'], 'is so when nothing in it is new, and what is new comes first');
    if ((branch.kind === 'decision') !== (branch.answer !== null)) issue(['branch', 'answer'], 'is that of a decision');
  });
export type MapRevisitNotice = z.infer<typeof map_revisit_notice_schema>;

// ── Replies ───────────────────────────────────────────────────────────────────────────────────────────────────

/** 200 for `revisits`: those that stand in their order, and then the dismissed ones. `unavailable` is a number of facts. */
export const map_revisits_reply_schema = z
  .strictObject({ project: map_project_schema, rev: count_schema, read_at: count_schema, notices: z.array(map_revisit_notice_schema).max(MAP_REVISITS_MAX), more: count_schema, unavailable: count_schema })
  .superRefine(({ rev, notices }, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    if (!distinct(notices.map(({ branch }) => branch.id))) return issue(['notices'], 'a branch is there once');
    for (const [i, { branch, dismissed }] of notices.entries()) {
      if (branch.rev > rev) return issue(['notices', i, 'branch', 'rev'], 'is not newer than the view');
      if (i > 0 && notices[i - 1]!.dismissed && !dismissed) return issue(['notices'], 'have the dismissed ones last');
    }
  });
export type MapRevisitsReply = z.infer<typeof map_revisits_reply_schema>;

/**
 * 200 for `dismiss_revisit`. `replayed`: it was so before, and nothing was kept. Else a refusal of `MAP_REFUSALS`: `unknown_ref` when there is
 * nothing to reconsider about that branch now, `bad_transition` when the evidence is not what `key` was of, or there is nothing to bring back.
 */
export const map_revisit_receipt_schema = z.strictObject({ ok: z.literal(true), rev: rev_schema, branch: map_branch_id_schema, dismissed: z.boolean(), replayed: z.boolean() });
export type MapRevisitReceipt = z.infer<typeof map_revisit_receipt_schema>;

export const map_revisit_reply_schemas = { revisits: map_revisits_reply_schema, dismiss_revisit: map_revisit_receipt_schema } as const satisfies Readonly<Record<MapRevisitOp, z.ZodType>>;
