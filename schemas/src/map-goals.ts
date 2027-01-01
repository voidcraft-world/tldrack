/**
 * What a project of the map is for: the goals that the operator sets, in the operator's order, and how each of them was before. This file
 * owns the shapes and what a page may send. `bridge/tldrack/project_map/goal_routes.py` is its Python twin, and one exchange defines both:
 * tests/fixtures/map-goals.json. How a change is kept, and what was meant at another time: owned by
 * `bridge/tldrack/project_map/goals.py`, see the note there.
 *
 * - **A goal is an intent and never a result.** It says what is wanted (`intent`), the cases that would show it (`cases`) and what is not
 *   meant (`exclusions`). Nothing here says that a case holds: that is for evidence, which a goal points at and never copies. A goal that
 *   is `ended` is one that the operator no longer pursues, and its `reason` says why, or its `act` that it was undone.
 * - **A goal is sent whole.** To rename it, to give it another owner or to move its border is `revise_goal` with the goal as it should be.
 *   A case that is there keeps its `id`, in another goal of the project too. A new one has `new-1`, `new-2` and so on.
 * - **Priority is the order**, and is said nowhere else. `order_goals` sends every open goal (MAP_GOALS_OPEN). A new one comes last.
 * - **Nothing is written over.** A change of a goal names the `rev` of the goal that it was made from, a change of the order that of the
 *   order, and `undo_goals` that of the last change. Each older version stays, and `goals` shows all of it as it was at a revision, at a
 *   time, or when a decision was made.
 * - **A goal links and does not own.** Features, plans and decisions may be linked by many goals. Two goals may overlap. When one leaves
 *   out a feature that another one is about, both stand and the reply names it (`conflicts`).
 * - **They are the operator's alone**, to read too. No session is told of a goal, and none can draft, accept, change or order one.
 *
 * They are ops of `POST /map` (`project-map.ts`), with the refusals of that, and strict like all of it.
 */
import { z } from 'zod';

import { finding_submission_id_schema } from './finding-parts.ts';
import { map_feature_id_schema } from './map-features.ts';
import { PLAN_ID, PLAN_KEY } from './plan.ts';
import { MAP_PAGE_DEFAULT, MAP_PAGE_MAX, MAP_REV_MAX, map_abandoned_schema, map_error_reply_schema, map_project_id_schema, map_project_schema, map_record_id_schema } from './project-map.ts';

/** Goals of one project, those that are over too. */
export const MAP_GOALS_MAX = 200;
export const MAP_GOAL_CASES_MAX = 30;
export const MAP_GOAL_EXCLUSIONS_MAX = 20;
/** Features, plans and decisions that one goal links, each. */
export const MAP_GOAL_LINKS_MAX = 50;
/** Goals that one is split into. */
export const MAP_GOAL_PARTS_MAX = 10;
export const MAP_GOAL_ID_RE = /^goal-[0-9a-f]{12}$/;
export const MAP_CASE_ID_RE = /^case-[0-9a-f]{12}$/;
export const MAP_NEW_CASE_RE = /^new-[1-9][0-9]{0,2}$/;
/**
 * `draft`: written down, and not accepted. `active`: what the project is for now. `parked`: set aside, with a reason. `ended`: no longer
 * pursued, with a reason. `split`: others took its place, and each of them names it.
 */
export const MAP_GOAL_STATES = ['draft', 'active', 'parked', 'ended', 'split'] as const;
export type MapGoalState = (typeof MAP_GOAL_STATES)[number];
/** The states of a goal that has a place in the order. */
export const MAP_GOALS_OPEN = ['draft', 'active', 'parked'] as const;
/** The states that come with a reason. */
export const MAP_GOALS_REASONED = ['parked', 'ended'] as const;
/** What made a version, or an order. */
export const MAP_GOAL_ACTS = ['create', 'revise', 'split', 'order', 'undo'] as const;
export type MapGoalAct = (typeof MAP_GOAL_ACTS)[number];

const count_schema = z.int().min(0).max(MAP_REV_MAX);
const rev_schema = count_schema.min(1);
const line_schema = map_project_schema.shape.label;
const words_schema = map_abandoned_schema.shape.reason;
const distinct = (values: readonly unknown[]) => new Set(values).size === values.length;
const has = <T extends string>(values: readonly T[], value: string): value is T => (values as readonly string[]).includes(value);

export const map_goal_id_schema = z.string().regex(MAP_GOAL_ID_RE);
export const map_case_id_schema = z.string().regex(MAP_CASE_ID_RE);
/** A case that there is, or one that is new in this goal. */
export const map_case_key_schema = z.union([map_case_id_schema, z.string().regex(MAP_NEW_CASE_RE)]);
const decision_id_schema = map_record_id_schema.startsWith('decision-');
const goal_ids_schema = z.array(map_goal_id_schema).max(MAP_GOALS_MAX).refine(distinct, 'a goal is there once');

// ── What a goal says ──────────────────────────────────────────────────────────────────────────────────────────

const case_of = <T extends z.ZodType<string>>(id: T) => z.strictObject({ id, title: line_schema, conditions: line_schema.nullable() });
/** Something that has to hold. `conditions`: when it has to, such as a load or a setting. */
export const map_goal_case_schema = case_of(map_case_id_schema);
export type MapGoalCase = z.infer<typeof map_goal_case_schema>;

const exclusion_of = <T extends z.ZodType<string>>(id: T) =>
  z
    .strictObject({ title: line_schema, feature: map_feature_id_schema.nullable(), case: id.nullable() })
    .refine((each: { feature: string | null; case?: string | null }) => each.feature === null || each.case === null, { path: ['case'], message: 'is of a feature or of a case, or of neither' });
/** What is not meant. One that names a `feature` keeps the goal out of it. One that names a `case` of the goal leaves it in sight and asks no proof of it. */
export const map_goal_exclusion_schema = exclusion_of(map_case_id_schema);
export type MapGoalExclusion = z.infer<typeof map_goal_exclusion_schema>;

/** A plan, or one step of it. */
export const map_goal_plan_schema = z.strictObject({ plan: z.string().regex(PLAN_KEY), step: z.string().regex(PLAN_ID).nullable() });
export type MapGoalPlan = z.infer<typeof map_goal_plan_schema>;

const says_of = <T extends z.ZodType<string>>(id: T) => ({
  title: line_schema,
  owner: line_schema.nullable(),
  intent: words_schema,
  cases: z.array(case_of(id)).max(MAP_GOAL_CASES_MAX),
  exclusions: z.array(exclusion_of(id)).max(MAP_GOAL_EXCLUSIONS_MAX),
  /** When to look at the goal again. */
  revisit: words_schema,
  features: z.array(map_feature_id_schema).max(MAP_GOAL_LINKS_MAX).refine(distinct, 'a link is there once'),
  plans: z
    .array(map_goal_plan_schema)
    .max(MAP_GOAL_LINKS_MAX)
    .refine((plans) => distinct(plans.map(({ plan, step }) => `${plan}/${step ?? ''}`)), 'a link is there once'),
  decisions: z.array(decision_id_schema).max(MAP_GOAL_LINKS_MAX).refine(distinct, 'a link is there once'),
});
/** A goal as the operator sends it. */
export const map_goal_says_schema = z.strictObject(says_of(map_case_key_schema));
export type MapGoalSays = z.infer<typeof map_goal_says_schema>;

/** What the parts of a goal may not say together, or null. An `active` goal says what is wanted, and has a case to prove. */
function torn(state: MapGoalState, { intent, cases, exclusions, features }: Pick<MapGoalSays, 'intent' | 'cases' | 'exclusions' | 'features'>): { path: Array<string | number>; message: string } | null {
  if (!distinct(cases.map(({ id }) => id))) return { path: ['cases'], message: 'a case is there once' };
  if (!distinct(cases.map(({ title, conditions }) => JSON.stringify([title, conditions])))) return { path: ['cases'], message: 'two cases say two things' };
  const ids = new Set(cases.map(({ id }) => id));
  const linked = new Set(features);
  for (const [i, { feature, case: of }] of exclusions.entries()) {
    if (feature !== null && linked.has(feature)) return { path: ['exclusions', i, 'feature'], message: 'is not one that the goal is about' };
    if (of !== null && !ids.has(of)) return { path: ['exclusions', i, 'case'], message: 'is a case of this goal' };
  }
  for (const named of [exclusions.map(({ title }) => title), exclusions.flatMap(({ feature }) => feature ?? []), exclusions.flatMap((each) => each.case ?? [])]) {
    if (!distinct(named)) return { path: ['exclusions'], message: 'a thing is left out once' };
  }
  if (state !== 'active') return null;
  if (intent === null) return { path: ['intent'], message: 'is there when a goal is active' };
  const out = new Set(exclusions.map((each) => each.case));
  return cases.some(({ id }) => !out.has(id)) ? null : { path: ['cases'], message: 'has one to prove when a goal is active' };
}

// ── Requests ──────────────────────────────────────────────────────────────────────────────────────────────────

const limit_schema = z.int().min(1).max(MAP_PAGE_MAX);
const press_of = { press: finding_submission_id_schema, project: map_project_id_schema };
const open_schema = z.enum(MAP_GOALS_OPEN);
const check_says = (state: MapGoalState, says: MapGoalSays, at: Array<string | number>, ctx: z.RefinementCtx): boolean => {
  const wrong = torn(state, says);
  if (wrong) ctx.addIssue({ code: 'custom', path: [...at, ...wrong.path], message: wrong.message });
  return wrong === null;
};
const check_goal = ({ state, reason, says }: { state: MapGoalState; reason: string | null; says: MapGoalSays }, ctx: z.RefinementCtx) => {
  if (check_says(state, says, ['says'], ctx) && reason === null && has(MAP_GOALS_REASONED, state)) ctx.addIssue({ code: 'custom', path: ['reason'], message: 'is there when a goal is set aside or ended' });
};

/**
 * All goals, as they are. `rev` and `known_at`: as they were then. `decision`: as they were when that decision was made, which is the
 * time it has and not the time that the map learned of it. At most one of the three.
 */
export const map_goals_request_schema = z
  .strictObject({ op: z.literal('goals'), project: map_project_id_schema, rev: count_schema.optional(), known_at: count_schema.optional(), decision: decision_id_schema.optional() })
  .refine(({ rev, known_at, decision }) => [rev, known_at, decision].filter((each) => each !== undefined).length < 2, { path: ['rev'], message: 'one moment at a time' });
/** Every version of one goal, the newest first. */
export const map_goal_history_request_schema = z.strictObject({
  op: z.literal('goal_history'),
  project: map_project_id_schema,
  goal: map_goal_id_schema,
  limit: limit_schema.default(MAP_PAGE_DEFAULT),
  before: rev_schema.optional(),
});
/** A new goal. `press` is made once by the client, so the same request again makes no second one. It holds for every op below. */
export const map_create_goal_request_schema = z
  .strictObject({ op: z.literal('create_goal'), ...press_of, state: open_schema, reason: words_schema, says: map_goal_says_schema })
  .superRefine(check_goal);
/** The goal as it should be, and where it should stand. To accept a draft, to park, to end and to take up again are this too. */
export const map_revise_goal_request_schema = z
  .strictObject({ op: z.literal('revise_goal'), ...press_of, goal: map_goal_id_schema, if_rev: rev_schema, state: z.enum([...MAP_GOALS_OPEN, 'ended']), reason: words_schema, says: map_goal_says_schema })
  .superRefine(check_goal);
export const map_goal_part_schema = z.strictObject({ state: z.enum(['draft', 'active']), says: map_goal_says_schema });
export type MapGoalPart = z.infer<typeof map_goal_part_schema>;
/** An open goal in parts, which take its place in the order. Together they have all that it has: each case, exclusion and link is in one or more of them. */
export const map_split_goal_request_schema = z
  .strictObject({ op: z.literal('split_goal'), ...press_of, goal: map_goal_id_schema, if_rev: rev_schema, reason: words_schema, parts: z.array(map_goal_part_schema).min(2).max(MAP_GOAL_PARTS_MAX) })
  .superRefine(({ parts }, ctx) => {
    for (const [i, { state, says }] of parts.entries()) if (!check_says(state, says, ['parts', i, 'says'], ctx)) return;
  });
/** Every open goal, the most important first. `if_rev` is that of the order. */
export const map_order_goals_request_schema = z.strictObject({ op: z.literal('order_goals'), ...press_of, if_rev: rev_schema, goals: goal_ids_schema });
/** Take the last change back, all of it, whatever it was. A goal that it made is `ended`. Once more takes the undo back. `if_rev` is that of the change. */
export const map_undo_goals_request_schema = z.strictObject({ op: z.literal('undo_goals'), ...press_of, if_rev: rev_schema });

/** Who may ask each: see `MAP_OPS`. */
export const MAP_GOAL_OPS = {
  goals: 'operator',
  goal_history: 'operator',
  create_goal: 'operator',
  revise_goal: 'operator',
  split_goal: 'operator',
  order_goals: 'operator',
  undo_goals: 'operator',
} as const;
export type MapGoalOp = keyof typeof MAP_GOAL_OPS;
export const map_goal_request_schema = z.discriminatedUnion('op', [
  map_goals_request_schema,
  map_goal_history_request_schema,
  map_create_goal_request_schema,
  map_revise_goal_request_schema,
  map_split_goal_request_schema,
  map_order_goals_request_schema,
  map_undo_goals_request_schema,
]);
export type MapGoalRequest = z.input<typeof map_goal_request_schema>;

// ── Replies ───────────────────────────────────────────────────────────────────────────────────────────────────

/**
 * One version of a goal. `rev` is the revision of the project that made it so, `at` when that was, `act` what was done and `reason` why, in
 * the operator's words. `split_from` is the goal that it was a part of.
 */
export const map_goal_schema = z
  .strictObject({
    id: map_goal_id_schema,
    rev: rev_schema,
    at: count_schema,
    act: z.enum(MAP_GOAL_ACTS).exclude(['order']),
    reason: words_schema,
    state: z.enum(MAP_GOAL_STATES),
    split_from: map_goal_id_schema.nullable(),
    ...says_of(map_case_id_schema),
  })
  .superRefine((goal, ctx) => {
    if (!check_says(goal.state, goal, [], ctx)) return;
    if (goal.split_from === goal.id) ctx.addIssue({ code: 'custom', path: ['split_from'], message: 'is another goal' });
  });
export type MapGoal = z.infer<typeof map_goal_schema>;

/** The open goals, the most important first. `rev` is the last change that touched it, and 0 before there is a goal. */
export const map_goal_order_schema = z.strictObject({ rev: count_schema, goals: goal_ids_schema });
export type MapGoalOrder = z.infer<typeof map_goal_order_schema>;
/** The last change, which is what an undo takes back. */
export const map_goal_change_schema = z.strictObject({ rev: rev_schema, at: count_schema, act: z.enum(MAP_GOAL_ACTS), reason: words_schema, goals: goal_ids_schema });
export type MapGoalChange = z.infer<typeof map_goal_change_schema>;
/** A feature that some open goals are about and others leave out. */
export const map_goal_conflict_schema = z.strictObject({ feature: map_feature_id_schema, linked_by: goal_ids_schema.min(1), excluded_by: goal_ids_schema.min(1) });
export type MapGoalConflict = z.infer<typeof map_goal_conflict_schema>;

const is_open = ({ state }: { state: MapGoalState }) => has(MAP_GOALS_OPEN, state);

/**
 * 200 for `goals`. `rev` is the revision of the project that it shows, and `as_of` the time that was asked for, or that the decision was
 * made at. `goals` has the open ones in their order, and then those that are over, the last one first. None: nothing was written down yet.
 */
export const map_goals_reply_schema = z
  .strictObject({
    project: map_project_schema,
    rev: count_schema,
    as_of: count_schema.nullable(),
    last: map_goal_change_schema.nullable(),
    order: map_goal_order_schema,
    goals: z.array(map_goal_schema).max(MAP_GOALS_MAX),
    conflicts: z.array(map_goal_conflict_schema).max(MAP_GOALS_MAX * MAP_GOAL_EXCLUSIONS_MAX),
  })
  .superRefine(({ rev, as_of, last, order, goals, conflicts }, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    const ids = new Set(goals.map(({ id }) => id));
    if (ids.size !== goals.length) return issue(['goals'], 'a goal is there once');
    if ((last === null) !== (goals.length === 0)) return issue(['last'], 'is there once a goal was written down');
    if (last !== null && last.rev > rev) return issue(['last', 'rev'], 'is not newer than the view');
    if (last !== null && as_of !== null && last.at > as_of) return issue(['last', 'at'], 'is not newer than the view');
    if (order.rev > (last?.rev ?? 0)) return issue(['order', 'rev'], 'is not newer than the last change');
    const open = goals.filter(is_open).map(({ id }) => id);
    if (open.length !== order.goals.length || order.goals.some((id, i) => goals[i]!.id !== id || open[i] !== id)) return issue(['order', 'goals'], 'are the open ones, and come first');
    for (const [i, goal] of goals.entries()) {
      if (goal.rev > last!.rev) return issue(['goals', i, 'rev'], 'is not newer than the last change');
      if (i > open.length && goal.rev > goals[i - 1]!.rev) return issue(['goals', i, 'rev'], 'the last one first');
      if (goal.split_from !== null && !ids.has(goal.split_from)) return issue(['goals', i, 'split_from'], 'is a goal that there is');
    }
    if (!distinct(conflicts.map(({ feature }) => feature))) return issue(['conflicts'], 'a feature is there once');
    for (const [i, { linked_by, excluded_by }] of conflicts.entries()) {
      if (linked_by.some((id) => !open.includes(id))) return issue(['conflicts', i, 'linked_by'], 'are open');
      if (excluded_by.some((id) => !open.includes(id) || linked_by.includes(id))) return issue(['conflicts', i, 'excluded_by'], 'are open, and others');
    }
  });
export type MapGoalsReply = z.infer<typeof map_goals_reply_schema>;

/** 200 for `goal_history`. `next_before` asks for the next page. */
export const map_goal_history_reply_schema = z
  .strictObject({ project: map_project_schema, goal: map_goal_id_schema, versions: z.array(map_goal_schema).max(MAP_PAGE_MAX), next_before: rev_schema.nullable() })
  .superRefine(({ goal, versions, next_before }, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    for (const [i, each] of versions.entries()) {
      if (each.id !== goal) return issue(['versions', i, 'id'], 'is the goal that was asked for');
      if (i > 0 && each.rev >= versions[i - 1]!.rev) return issue(['versions', i, 'rev'], 'the newest first');
    }
    if (next_before !== null && next_before !== versions.at(-1)?.rev) return issue(['next_before'], 'is the last of the page');
  });
export type MapGoalHistoryReply = z.infer<typeof map_goal_history_reply_schema>;

/**
 * 200 for every other op: the goals that it changed, as they are after it, and the order. A goal that was split comes before its parts, which
 * are in the order that they were sent. `replayed`: it was so before, and nothing was kept. The same press says what it came to then.
 */
export const map_goal_receipt_schema = z
  .strictObject({ ok: z.literal(true), rev: rev_schema, goals: z.array(map_goal_schema).max(MAP_GOALS_MAX), order: map_goal_order_schema, replayed: z.boolean() })
  .superRefine(({ rev, goals, order }, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    if (!distinct(goals.map(({ id }) => id))) return issue(['goals'], 'a goal is there once');
    if (order.rev > rev) return issue(['order', 'rev'], 'is not newer than the change');
    for (const [i, goal] of goals.entries()) {
      if (goal.rev > rev) return issue(['goals', i, 'rev'], 'is not newer than the change');
      if (is_open(goal) !== order.goals.includes(goal.id)) return issue(['order', 'goals'], 'are the open ones');
    }
  });
export type MapGoalReceipt = z.infer<typeof map_goal_receipt_schema>;

export const map_goal_reply_schemas = {
  goals: map_goals_reply_schema,
  goal_history: map_goal_history_reply_schema,
  create_goal: map_goal_receipt_schema,
  revise_goal: map_goal_receipt_schema,
  split_goal: map_goal_receipt_schema,
  order_goals: map_goal_receipt_schema,
  undo_goals: map_goal_receipt_schema,
} as const satisfies Readonly<Record<MapGoalOp, z.ZodType>>;

// ── Refusals ──────────────────────────────────────────────────────────────────────────────────────────────────

/** What a stale change was of, as it is: one goal, or with null the order or the last change. */
export const map_goals_current_schema = z.strictObject({ kind: z.literal('goals'), goal: map_goal_id_schema.nullable(), rev: count_schema });
/**
 * A refusal of MAP_REFUSALS. `stale_rev`: somebody changed it since `if_rev`. `unknown_ref`: the project has no such goal, case, feature,
 * decision or plan. `bad_transition`: the goal is over or was split, there is nothing to undo, or nobody knows when that decision was made.
 * `ahead`: that moment is still to come. `full`: the project has all the goals or changes that it may have.
 */
export const map_goals_error_schema = z
  .strictObject({ ...map_error_reply_schema.shape, current: map_goals_current_schema.optional() })
  .refine(({ code, current }) => (code === 'stale_rev') === (current !== undefined), { path: ['current'], message: 'a stale revision, and no other refusal, comes with what it is now' })
  .refine(({ code, reason }) => (code === 'unplaced') === (reason !== undefined), { path: ['reason'], message: 'an unplaced project, and no other refusal, comes with why' });
export type MapGoalsError = z.infer<typeof map_goals_error_schema>;
