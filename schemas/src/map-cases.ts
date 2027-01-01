/**
 * Which cases of a goal something shows, which nothing does, and what is near one without showing it. This file owns the shapes and what a
 * page may send. `bridge/tldrack/project_map/case_routes.py` is its Python twin, and one exchange defines both:
 * tests/fixtures/map-cases.json. What a case comes to, what is near one and when a reading is stale: owned by
 * `bridge/tldrack/project_map/coverage.py`, see the note there.
 *
 * - **The cases that a goal names are the denominator** (`map-goals.ts`). `of` leaves out those that the goal excludes, and `tally` has them
 *   apart. There is no score, and what records measured is never added up: a count here is a number of cases or of records.
 * - **A record shows a case once the operator read it against that case** (`read_case`), with why, and with what it was measured under. Until
 *   then it is `unread`: it is near, `near` says why, and it is neither for the case nor against it.
 * - **A case is `unmeasured` when nothing that can be read and is not stale is for it or against it.** That is no word on whether work is
 *   needed. It is `unavailable` when what was read for it or against it cannot be read now, which is not a gap.
 * - **One record against a case is enough for `contradicted`**, whatever is for it. `conflicting`: both were said.
 * - **Nothing is hidden.** A stale record stays in its group and says why it is stale, a case that is left out keeps its records, and a
 *   finding or review that is switched off keeps its place with no word of what it says. `more` is how many near ones are not shown.
 * - **They are the operator's alone**, as the goals are: no session reads one.
 *
 * They are ops of `POST /map` (`project-map.ts`), with the refusals of that, and strict like all of it.
 */
import { z } from 'zod';

import { finding_submission_id_schema } from './finding-parts.ts';
import { finding_id_schema, finding_link_schema } from './findings.ts';
import { MAP_EVIDENCE_STANDINGS } from './map-direction.ts';
import { MAP_GOALS_MAX, MAP_GOAL_CASES_MAX, MAP_GOAL_STATES, map_case_id_schema, map_goal_case_schema, map_goal_id_schema } from './map-goals.ts';
import {
  MAP_REV_MAX,
  map_abandoned_schema,
  map_actor_schema,
  map_coverage_schema,
  map_error_reply_schema,
  map_project_id_schema,
  map_project_schema,
  map_record_id_schema,
  map_scope_schema,
  map_source_id_schema,
} from './project-map.ts';
import { review_id_schema } from './review-summary.ts';

/** Records that one case is read against. */
export const MAP_CASE_READ_MAX = 100;
/** Records that were not read against a case, as far as one reply shows them. */
export const MAP_CASE_NEAR_MAX = 50;
/** One thing that a review looked at, as the project's history names it. */
export const MAP_REVIEWED_RE = /^review-[0-9a-f]{12}$/;
/** What a case can be read against: a result of the map, a reported bug, or one thing that a review looked at. */
export const MAP_CASE_KINDS = ['result', 'finding', 'review'] as const;
export type MapCaseKind = (typeof MAP_CASE_KINDS)[number];
export const MAP_CASE_STATES = ['supported', 'contradicted', 'unmeasured', 'unavailable', 'excluded'] as const;
export type MapCaseState = (typeof MAP_CASE_STATES)[number];
/** What the operator makes of a record for a case. `elsewhere`: it measured something else, and says nothing of this case. */
export const MAP_CASE_VERDICTS = ['supports', 'contradicts', 'elsewhere'] as const;
export type MapCaseVerdict = (typeof MAP_CASE_VERDICTS)[number];
/** Where a record is beside a case. Each is in one: what cannot be read now is `unavailable`, whatever was made of it. */
export const MAP_CASE_GROUPS = ['supports', 'contradicts', 'elsewhere', 'unavailable', 'unread'] as const;
export type MapCaseGroup = (typeof MAP_CASE_GROUPS)[number];
/** Why a reading is stale: the case says something else since, the record or its source does, or another result replaced it. */
export const MAP_CASE_STALE = ['case', 'record', 'replaced'] as const;
/** Why a record is near: a link says it contradicts one that was read, or it is work on a decision, a plan or a feature that the goal links. */
export const MAP_CASE_NEAR = ['contradicts', 'decision', 'plan', 'feature'] as const;
export type MapCaseNear = (typeof MAP_CASE_NEAR)[number];

/** Who may ask them: see `MAP_OPS`. */
export const MAP_CASE_OPS = { cases_at: 'operator', case_evidence: 'operator', read_case: 'operator' } as const;
export type MapCaseOp = keyof typeof MAP_CASE_OPS;

const count_schema = z.int().min(0).max(MAP_REV_MAX);
const rev_schema = count_schema.min(1);
const line_schema = map_project_schema.shape.label;
const words_schema = map_abandoned_schema.shape.reason;
const distinct = (values: readonly unknown[]) => new Set(values).size === values.length;
/** The kind of a record by its id. */
const kind_of = (ref: string): string => (ref.startsWith('f-') ? 'finding' : ref.split('-')[0]!);
/** What the operator read for a case or against it, and not what measured something else. */
const tells = (verdict: string) => verdict === 'supports' || verdict === 'contradicts';

export const map_case_ref_schema = z.union([map_record_id_schema.startsWith('result-'), finding_id_schema, z.string().regex(MAP_REVIEWED_RE)]);

// ── Requests ──────────────────────────────────────────────────────────────────────────────────────────────────

/** Every open goal with its tally, and the cases of one: `goal`, or else the first that is active. `known_at`: as it was then. */
export const map_cases_request_schema = z.strictObject({ op: z.literal('cases_at'), project: map_project_id_schema, goal: map_goal_id_schema.optional(), known_at: count_schema.optional() });
const case_of = { project: map_project_id_schema, goal: map_goal_id_schema, goal_rev: rev_schema, case: map_case_id_schema };
/** Every record beside one case of a goal at the revision that was seen. */
export const map_case_evidence_request_schema = z.strictObject({ op: z.literal('case_evidence'), ...case_of, known_at: count_schema.optional() });
/**
 * What the operator makes of one record for one case. `if_read` is the `rev` of the reading that it takes the place of, 0 for none.
 * `verdict` null takes that one back, and then there is no `reason` and nothing it was measured under (`conditions`). `press` is made once by
 * the client, so the same request again keeps nothing more.
 */
export const map_read_case_request_schema = z
  .strictObject({
    op: z.literal('read_case'),
    press: finding_submission_id_schema,
    ...case_of,
    ref: map_case_ref_schema,
    if_read: count_schema,
    verdict: z.enum(MAP_CASE_VERDICTS).nullable(),
    reason: line_schema.nullable(),
    conditions: line_schema.nullable(),
  })
  .superRefine(({ verdict, reason, conditions }, ctx) => {
    if ((verdict === null) !== (reason === null)) ctx.addIssue({ code: 'custom', path: ['reason'], message: 'says why a record is read so, and goes with the reading that is taken back' });
    else if (verdict === null && conditions !== null) ctx.addIssue({ code: 'custom', path: ['conditions'], message: 'are of a reading' });
  });
export const map_case_request_schema = z.discriminatedUnion('op', [map_cases_request_schema, map_case_evidence_request_schema, map_read_case_request_schema]);
export type MapCaseRequest = z.input<typeof map_case_request_schema>;

// ── What a case comes to ──────────────────────────────────────────────────────────────────────────────────────

const counts_of = <T extends string>(names: readonly T[]) => z.strictObject(Object.fromEntries(names.map((name) => [name, count_schema])) as Record<T, typeof count_schema>);

/**
 * One case. `excluded` is why the goal asks no proof of it, in the goal's words. `counts` has every record beside it by its group, and
 * `stale` is how many of those for it and against it are.
 */
export const map_case_row_schema = z.strictObject({
  ...map_goal_case_schema.shape,
  state: z.enum(MAP_CASE_STATES),
  excluded: line_schema.nullable(),
  counts: counts_of(MAP_CASE_GROUPS),
  stale: count_schema,
  conflicting: z.boolean(),
});
export type MapCaseRow = z.infer<typeof map_case_row_schema>;

type Issue = (path: Array<string | number>, message: string) => void;
const issue_of =
  (ctx: z.RefinementCtx): Issue =>
  (path, message) =>
    ctx.addIssue({ code: 'custom', path, message });

/** What the parts of a case may not say together, as far as they say it without the records. True: they may. */
function adds_up({ state, excluded, counts, stale, conflicting }: MapCaseRow, at: Array<string | number>, issue: Issue): boolean {
  const told = counts.supports + counts.contradicts;
  if (stale > told) return (issue([...at, 'stale'], 'is of what is for the case or against it'), false);
  let can: readonly MapCaseState[] = counts.unavailable > 0 ? ['unmeasured', 'unavailable'] : ['unmeasured'];
  if (counts.supports > stale) can = ['supported'];
  if (counts.contradicts > 0) can = ['contradicted'];
  if (excluded !== null) can = ['excluded'];
  if (!can.includes(state)) return (issue([...at, 'state'], 'is what its records come to'), false);
  if (conflicting && told + counts.unavailable < 2) return (issue([...at, 'conflicting'], 'takes two records'), false);
  return true;
}

/** An open goal, or the one that was asked for. `of` is how many cases it asks proof of, and `tally` has every case by what it comes to. */
export const map_case_goal_schema = z.strictObject({ id: map_goal_id_schema, rev: rev_schema, title: line_schema, state: z.enum(MAP_GOAL_STATES), of: count_schema, tally: counts_of(MAP_CASE_STATES) });
export type MapCaseGoal = z.infer<typeof map_case_goal_schema>;

/** What a look at one kind of record came to. One that is `unavailable` is unknown, and never none. */
export const map_case_area_schema = z.strictObject({ kind: z.enum(MAP_CASE_KINDS), ...map_coverage_schema.shape }).superRefine(({ state, reason }, ctx) => {
  for (const { path, message } of map_coverage_schema.safeParse({ state, reason }).error?.issues ?? []) ctx.addIssue({ code: 'custom', path: [...path], message });
});
export type MapCaseArea = z.infer<typeof map_case_area_schema>;

/** `rev` is the revision of the project that it shows, `read_at` when it was read and `as_of` the time that was asked for. */
const about = { project: map_project_schema, rev: count_schema, read_at: count_schema, as_of: count_schema.nullable() };
const coverage_schema = z
  .array(map_case_area_schema)
  .max(MAP_CASE_KINDS.length)
  .refine((areas) => areas.map(({ kind }) => kind).join() === MAP_CASE_KINDS.join(), 'has each kind once, in their order');

/** 200 for `cases_at`. `cases` are those of `goal`, in its order. No goal: nothing was written down yet, and nothing was looked for. */
export const map_cases_reply_schema = z
  .strictObject({
    ...about,
    goals: z.array(map_case_goal_schema).max(MAP_GOALS_MAX),
    goal: map_goal_id_schema.nullable(),
    cases: z.array(map_case_row_schema).max(MAP_GOAL_CASES_MAX),
    coverage: coverage_schema,
  })
  .superRefine(({ rev, goals, goal, cases }, ctx) => {
    const issue = issue_of(ctx);
    if (!distinct(goals.map(({ id }) => id))) return issue(['goals'], 'a goal is there once');
    for (const [i, each] of goals.entries()) {
      if (each.rev > rev) return issue(['goals', i, 'rev'], 'is not newer than the view');
      const all = MAP_CASE_STATES.reduce((sum, state) => sum + each.tally[state], 0);
      if (each.of !== all - each.tally.excluded) return issue(['goals', i, 'of'], 'is every case that the goal asks proof of');
    }
    const shown = goals.find(({ id }) => id === goal);
    if ((shown === undefined) !== (goals.length === 0) || (goal === null) !== (shown === undefined)) return issue(['goal'], 'is one of the goals, once there is one');
    if (!distinct(cases.map(({ id }) => id))) return issue(['cases'], 'a case is there once');
    for (const [i, each] of cases.entries()) if (!adds_up(each, ['cases', i], issue)) return;
    if (MAP_CASE_STATES.some((state) => cases.filter((each) => each.state === state).length !== (shown?.tally[state] ?? 0))) issue(['cases'], 'are those that the goal counts');
  });
export type MapCasesReply = z.infer<typeof map_cases_reply_schema>;

// ── What is beside a case ─────────────────────────────────────────────────────────────────────────────────────

export const map_case_words_schema = map_goal_case_schema.omit({ id: true });
/** What the operator made of a record at `at`. `case` is what the case said then. */
export const map_case_reading_schema = z.strictObject({
  rev: rev_schema,
  at: count_schema,
  verdict: z.enum(MAP_CASE_VERDICTS),
  reason: line_schema,
  /** What it was measured under, as the operator read it. */
  conditions: line_schema.nullable(),
  case: map_case_words_schema,
  stale: z.array(z.enum(MAP_CASE_STALE)).max(MAP_CASE_STALE.length).refine(distinct, 'a reason is there once'),
});
export type MapCaseReading = z.infer<typeof map_case_reading_schema>;

/**
 * One record beside a case. `said` and `limits` are its own words for what came of it and its weakest point, `scope` what it says it is of,
 * `state` how it is proved or where it stands, and `standing` whether it is of the revision that was delivered. Where to open it: a result is
 * `ref`, its source is `source`, a finding or a review is `owner`, and a pull request is `link`.
 */
export const map_case_evidence_schema = z
  .strictObject({
    ref: map_case_ref_schema,
    kind: z.enum(MAP_CASE_KINDS),
    group: z.enum(MAP_CASE_GROUPS),
    near: z.array(z.enum(MAP_CASE_NEAR)).max(MAP_CASE_NEAR.length).refine(distinct, 'a reason is there once'),
    /** Null: it is gone or switched off, and only its id is left. */
    title: line_schema.nullable(),
    state: line_schema.nullable(),
    said: words_schema,
    limits: words_schema,
    scope: map_scope_schema.nullable(),
    actor: map_actor_schema.nullable(),
    /** When it came to be, and when the map or the history last read it. */
    effective_at: count_schema.nullable(),
    observed_at: count_schema.nullable(),
    standing: z.enum(MAP_EVIDENCE_STANDINGS),
    coverage: map_coverage_schema,
    source: map_source_id_schema.nullable(),
    owner: z.union([finding_id_schema, review_id_schema]).nullable(),
    link: finding_link_schema.nullable(),
    reading: map_case_reading_schema.nullable(),
  })
  .superRefine(({ ref, kind, group, near, title, coverage, owner, reading }, ctx) => {
    const issue = issue_of(ctx);
    if (kind !== kind_of(ref)) return issue(['kind'], 'is that of its id');
    const lost = coverage.state === 'unavailable' || coverage.reason === 'removed';
    if (group !== (lost ? 'unavailable' : (reading?.verdict ?? 'unread'))) return issue(['group'], 'is what was made of it, when it can be read');
    if (reading === null && near.length === 0) return issue(['near'], 'says why it is here when nobody read it');
    if (title === null && !lost) return issue(['title'], 'is there when it can be read');
    if (owner !== null && kind !== (owner.startsWith('f-') ? 'finding' : 'review')) issue(['owner'], 'is of its kind');
  });
export type MapCaseEvidence = z.infer<typeof map_case_evidence_schema>;

/** 200 for `case_evidence`: what was read against the case, the last reading first, and then what was not, the nearest first. */
export const map_case_evidence_reply_schema = z
  .strictObject({
    ...about,
    goal: map_goal_id_schema,
    goal_rev: rev_schema,
    case: map_case_row_schema,
    evidence: z.array(map_case_evidence_schema).max(MAP_CASE_READ_MAX + MAP_CASE_NEAR_MAX),
    more: count_schema,
    coverage: coverage_schema,
  })
  .superRefine(({ rev, goal_rev, case: row, evidence, more }, ctx) => {
    const issue = issue_of(ctx);
    if (goal_rev > rev) return issue(['goal_rev'], 'is not newer than the view');
    if (!adds_up(row, ['case'], issue)) return;
    if (!distinct(evidence.map(({ ref }) => ref))) return issue(['evidence'], 'a record is there once');
    for (const group of MAP_CASE_GROUPS) {
      const left = row.counts[group] - evidence.filter((each) => each.group === group).length;
      if (left < 0 || left > (group === 'unavailable' || group === 'unread' ? more : 0)) return issue(['case', 'counts', group], 'counts the records of its group');
    }
    if (MAP_CASE_GROUPS.reduce((sum, group) => sum + row.counts[group], 0) !== evidence.length + more) return issue(['more'], 'is how many are left out');
    const held = evidence.flatMap(({ group, reading }) => (reading === null ? [] : [{ group, reading }]));
    if (row.stale !== held.filter(({ group, reading }) => tells(group) && reading.stale.length > 0).length) return issue(['case', 'stale'], 'counts the stale ones');
    const said = new Set(held.map(({ reading }) => reading.verdict));
    if (row.conflicting !== (said.has('supports') && said.has('contradicts'))) return issue(['case', 'conflicting'], 'is one for the case and one against it');
    const gone = held.some(({ group, reading }) => group === 'unavailable' && tells(reading.verdict));
    if ((row.state === 'unavailable' && !gone) || (row.state === 'unmeasured' && gone)) return issue(['case', 'state'], 'is what its records come to');
    for (const [i, { reading }] of held.entries()) {
      if (reading.rev > rev || (i > 0 && reading.rev >= held[i - 1]!.reading.rev)) return issue(['evidence', i, 'reading', 'rev'], 'is the last one first, and not newer than the view');
    }
    if (evidence.slice(0, held.length).some(({ reading }) => reading === null)) issue(['evidence'], 'has what was read first');
  });
export type MapCaseEvidenceReply = z.infer<typeof map_case_evidence_reply_schema>;

/** 200 for `read_case`. `rev` is that of the reading. `replayed`: it was so before, and nothing was kept. */
export const map_case_receipt_schema = z.strictObject({ ok: z.literal(true), rev: rev_schema, case: map_case_id_schema, ref: map_case_ref_schema, replayed: z.boolean() });
export type MapCaseReceipt = z.infer<typeof map_case_receipt_schema>;

export const map_case_reply_schemas = {
  cases_at: map_cases_reply_schema,
  case_evidence: map_case_evidence_reply_schema,
  read_case: map_case_receipt_schema,
} as const satisfies Readonly<Record<MapCaseOp, z.ZodType>>;

// ── Refusals ──────────────────────────────────────────────────────────────────────────────────────────────────

/** What a stale request was of, as it is: the goal's revision, and that of the last reading of the record, 0 for none. */
export const map_cases_current_schema = z.strictObject({ kind: z.literal('cases'), goal: map_goal_id_schema, goal_rev: rev_schema, read: count_schema });
/**
 * A refusal of MAP_REFUSALS. `stale_rev`: the goal is not at `goal_rev`, or the record was read since. `unknown_ref`: the project has no such
 * goal, the goal no such case, or the project no such record to read now. `bad_transition`: what cannot be read is not read against a case,
 * and there is nothing to take back. `ahead`: that moment is still to come. `full`: there are all the readings that there may be.
 */
export const map_cases_error_schema = z
  .strictObject({ ...map_error_reply_schema.shape, current: map_cases_current_schema.optional() })
  .refine(({ code, current }) => (code === 'stale_rev') === (current !== undefined), { path: ['current'], message: 'a stale revision, and no other refusal, comes with what it is now' })
  .refine(({ code, reason }) => (code === 'unplaced') === (reason !== undefined), { path: ['reason'], message: 'an unplaced project, and no other refusal, comes with why' });
export type MapCasesError = z.infer<typeof map_cases_error_schema>;
