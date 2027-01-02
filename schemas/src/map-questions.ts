/**
 * The question of a project of the map that is worth answering next, and at most two others that are about something else. This file owns
 * the shapes and what a page may send. `bridge/tldrack/project_map/question_routes.py` is its Python twin, and one exchange defines both:
 * tests/fixtures/map-questions.json. What asks a question, and what orders them: owned by `bridge/tldrack/project_map/questions.py`, see
 * the note there.
 *
 * - **Ask on a press.** The reply opens the runs that it rests on. Nothing is kept, and where the operator left the project does not move.
 * - **Every `text` is somebody's own words**, and null when nobody said it. What a kind or a code means is this file's, and a page says it
 *   in words of its own. It never fills a null with a guess.
 * - **No questions is an answer.** With nothing in `left_out`, no run `unread` and no `gap`, nothing open could change a decision. Else a
 *   page says what was left out and why, or what was not read, and not that the project is quiet.
 * - **Nothing is done with one.** It starts no session, assigns nobody, and settles or promotes no idea. It is not a row's next step
 *   (`next-step.ts`), which names a control of the rack.
 * - **It is the operator's alone.** `order.near` follows from what they opened last. The reply does not name that.
 *
 * An op of `POST /map` (`project-map.ts`), with the refusals of that, and strict like all of it.
 */
import { z } from 'zod';

import { map_case_reading_schema, map_case_ref_schema } from './map-cases.ts';
import { map_case_id_schema, map_goal_id_schema } from './map-goals.ts';
import { map_revisit_notice_schema } from './map-revisit.ts';
import {
  MAP_EVIDENCE_MAX,
  MAP_PAGE_MAX,
  MAP_REPLY_MAX,
  MAP_REV_MAX,
  map_project_id_schema,
  map_project_schema,
  map_record_id_schema,
  map_record_schema,
  map_ref_schema,
  map_result_schema,
  map_source_schema,
} from './project-map.ts';

export const MAP_QUESTIONS_MAX = 3;
/**
 * `contrary`: a result contradicts something that still holds. `criterion`: what a card was held to has changed since. `next_decision`: a
 * card names a decision that a further check would change. `missing_check`: the operator decided it, and no proof of it can be opened any
 * more. `idea`: an idea that the operator keeps open. `revisit`: a closed branch that something contrary came against since, with its notice in
 * `revisits`. It comes only to a request that asks for it.
 */
export const MAP_QUESTION_KINDS = ['contrary', 'criterion', 'next_decision', 'missing_check', 'idea', 'revisit'] as const;
/**
 * The smallest check that tells the two outcomes apart. `test`: the one that somebody wrote down. `repeat`: the contrary result again,
 * under the conditions in `text`. `compare`: hold the result against the words in `text`, which needs no new run. `weakest`: nobody wrote
 * one down, and `text` is what the card does not show, so what a check has to show. `proof`: bring back what `text` names, or do it again.
 */
export const MAP_CHECK_KINDS = ['test', 'repeat', 'compare', 'weakest', 'proof'] as const;
/** Where an outcome leads. `change`: the decision that is named. `replace`, `reopen`, `settle`, `decline`: what is at stake. `keep`: all stays as it is. */
export const MAP_LEADS_TO = ['change', 'replace', 'reopen', 'settle', 'decline', 'keep'] as const;
/**
 * Why something that asks is not a question here. `routine`: it names no decision that its answer would change. `no_check`: an open idea
 * with no test. `no_scope`: a contrary result that does not say where it holds. `answered`, `parked`. `proposed`: only sessions ask it.
 * `unavailable`: a source that it rests on cannot be opened.
 */
export const MAP_LEFT_OUT = ['routine', 'no_check', 'no_scope', 'answered', 'parked', 'proposed', 'unavailable'] as const;
/**
 * What orders questions, the first fact first, and the values of each in their order.
 * - `near`: it is about what the operator opened last, it is linked to that, it is not, or nothing was opened.
 * - `consequence`: something that the operator decided could be wrong, something that is named would be otherwise, or nothing is decided yet.
 * - `cost`: reading is enough, a check is written down, or nobody said what one takes.
 */
export const MAP_QUESTION_ORDER = {
  near: ['same', 'linked', 'elsewhere', 'unknown'],
  consequence: ['decided', 'named', 'undecided'],
  cost: ['read', 'stated', 'unknown'],
} as const;
export const MAP_AHEAD_BY = ['near', 'consequence', 'cost', 'newest'] as const;
export type MapAheadBy = (typeof MAP_AHEAD_BY)[number];
/** Whose a newer result is: the session that asked, or another one on the same step. */
export const MAP_NEWER_BY = ['session', 'step'] as const;
/** Newer results that one question names. A page may show fewer of them until a press, and says so. */
export const MAP_NEWER_MAX = 20;
/** Results that one question names of an approved check that came back, the newest, and readings of one record. */
export const MAP_CAME_BACK_MAX = 20;
export const MAP_CASE_READS_MAX = 20;

const count_schema = z.int().min(0).max(MAP_REV_MAX);
const words_schema = map_result_schema.shape.outcome.unwrap();
const distinct = (refs: readonly string[]) => new Set(refs).size === refs.length;
const TWICE = { message: 'names something twice' };

/**
 * `since`: the revision of the reply that the page shows. What stood then and has an answer now comes back in `answered`. `revisits`: may
 * invite to reconsider a closed branch. Each invitation that comes back took a slot of the day (`map-digest.ts`), so it is for a press that
 * opens or refreshes the questions, and never for a poll.
 * `goal`: compare its cases instead of asking what changed since a previous read. Only related questions come back.
 * `known_at`: compare as of that second, without current notices or the last inspection.
 */
export const map_questions_request_schema = z.strictObject({
  op: z.literal('next_questions'),
  project: map_project_id_schema,
  since: count_schema.optional(),
  revisits: z.boolean().optional(),
  goal: map_goal_id_schema.optional(),
  known_at: count_schema.optional(),
}).refine(({ goal, since }) => goal === undefined || since === undefined, { path: ['since'], message: 'one goal at one time' })
  .refine(({ goal, known_at, revisits }) => known_at === undefined || (goal !== undefined && !revisits), { path: ['known_at'], message: 'a goal without current notices' });
export type MapQuestionsRequest = z.infer<typeof map_questions_request_schema>;
/** Who may ask it: see `MAP_OPS`. */
export const MAP_QUESTION_OPS = { next_questions: 'operator' } as const;

/** What could turn out otherwise. `ref` null: a card names the decision in its own words, and nothing holds it. */
export const map_at_stake_schema = z.strictObject({ text: words_schema, ref: map_record_id_schema.nullable() });
/** What raised it, and when that came. `ref` is where to read it. */
export const map_why_now_schema = z.strictObject({ text: words_schema.nullable(), ref: map_ref_schema.nullable(), since: count_schema });
/** `ref` is what says it. */
export const map_question_check_schema = z.strictObject({ kind: z.enum(MAP_CHECK_KINDS), text: words_schema.nullable(), ref: map_ref_schema });
export const map_question_outcome_schema = z.strictObject({ leads_to: z.enum(MAP_LEADS_TO), text: words_schema.nullable() });
/** `ahead_by`: the first fact that puts it before the next one. Null: it is the last, or nothing tells the two apart. */
export const map_question_order_schema = z.strictObject({
  near: z.enum(MAP_QUESTION_ORDER.near),
  consequence: z.enum(MAP_QUESTION_ORDER.consequence),
  cost: z.enum(MAP_QUESTION_ORDER.cost),
  ahead_by: z.enum(MAP_AHEAD_BY).nullable(),
});

export const map_newer_result_schema = z.strictObject({ ref: map_record_id_schema.startsWith('result-'), by: z.enum(MAP_NEWER_BY) });
/**
 * The results of the same session or step that came after the question and that the question does not rest on. Not there: none came.
 * `count` is of all of them. `results` names them in the order they came: each one, or past MAP_NEWER_MAX the first after the question and,
 * as the last, the newest. It says when they came and whose they are, and not that they are about the same thing. So a page says "newer",
 * never "against", and never that the question is answered.
 */
export const map_newer_schema = z
  .strictObject({
    count: count_schema.min(1),
    results: z.array(map_newer_result_schema).max(MAP_NEWER_MAX).refine((results) => distinct(results.map(({ ref }) => ref)), TWICE),
  })
  .refine(({ count, results }) => Math.min(count, MAP_NEWER_MAX) === results.length, { path: ['count'], message: 'of all of them, and only past the bound are some not named' });

/** What the operator made of one record against one case. `goal`: the one that has the case now. */
export const map_case_read_schema = z.strictObject({ goal: map_goal_id_schema, case: map_case_id_schema, reading: map_case_reading_schema });
export type MapCaseRead = z.infer<typeof map_case_read_schema>;
export const map_case_reads_schema = z.array(map_case_read_schema).max(MAP_CASE_READS_MAX).refine((reads) => distinct(reads.map((read) => read.case)), TWICE);
export const map_came_result_schema = z.strictObject({ ref: map_newer_result_schema.shape.ref, readings: map_case_reads_schema });
/**
 * What came of a check that the operator approved for the question, by the links of its trail (`map-followup.ts`). Not there: nothing did.
 * `readings` empty: nobody read it yet. It settles nothing and moves no question, and a page no longer recommends a check that was read.
 */
export const map_came_back_schema = z
  .strictObject({
    count: count_schema.min(1),
    results: z.array(map_came_result_schema).max(MAP_CAME_BACK_MAX).refine((results) => distinct(results.map(({ ref }) => ref)), TWICE),
  })
  .refine(({ count, results }) => Math.min(count, MAP_CAME_BACK_MAX) === results.length, { path: ['count'], message: 'of all of them, and only past the bound are some not named' });
export type MapCameBack = z.infer<typeof map_came_back_schema>;

interface RestsOn {
  id: string;
  at_stake: z.infer<typeof map_at_stake_schema>;
  why_now: z.infer<typeof map_why_now_schema>;
  check: z.infer<typeof map_question_check_schema>;
  evidence: string[];
}
/** What a question is made of. Another that asks the same (`also`) is not. */
const rests_on = ({ id, at_stake, why_now, check, evidence }: RestsOn) => [id, at_stake.ref, why_now.ref, check.ref, ...evidence].filter((ref) => ref !== null);

/**
 * `id` is the record that asks, and `evidence` starts with it. `outcomes`: what the check can find, first the one that turns the direction.
 * `stop`: what would make the check unnecessary. Null: nobody said, so one run of the check is where to stop. `also`: the others that ask
 * the same. How many they are moves nothing. `newer`: see `map_newer_schema`. `came_back`: see `map_came_back_schema`.
 */
export const map_question_schema = z
  .strictObject({
    id: map_record_id_schema,
    kind: z.enum(MAP_QUESTION_KINDS),
    question: words_schema,
    at_stake: map_at_stake_schema,
    why_now: map_why_now_schema,
    check: map_question_check_schema,
    outcomes: z.array(map_question_outcome_schema).max(2),
    stop: words_schema.nullable(),
    evidence: z.array(map_ref_schema).max(MAP_EVIDENCE_MAX).refine(distinct, TWICE),
    also: z.array(map_ref_schema).max(MAP_PAGE_MAX).refine(distinct, TWICE),
    order: map_question_order_schema,
    newer: map_newer_schema.optional(),
    came_back: map_came_back_schema.optional(),
  })
  .refine(({ kind, at_stake }) => (kind === 'next_decision') === (at_stake.ref === null), { path: ['at_stake', 'ref'], message: 'the record at stake. A card names its decision only in words' })
  .refine(({ outcomes }) => new Set(outcomes.map(({ leads_to }) => leads_to)).size === 2, { path: ['outcomes'], message: 'two that lead to different things' })
  .refine(({ id, evidence }) => evidence[0] === id, { path: ['evidence'], message: 'starts with the record that asks' })
  .refine(({ check, order }) => (order.cost === 'stated') === ((check.kind === 'test' || check.kind === 'repeat') && check.text !== null), { path: ['order', 'cost'], message: 'stated when somebody wrote the check down' })
  .refine((question) => question.newer === undefined || !question.newer.results.some(({ ref }) => rests_on(question).includes(ref)), { path: ['newer', 'results'], message: 'results that the question does not rest on' });
export type MapQuestion = z.infer<typeof map_question_schema>;

export const map_left_out_schema = z.strictObject({ why: z.enum(MAP_LEFT_OUT), count: count_schema.min(1) });
/** `by` is what answered it: another record, or the idea itself once the operator closed it. */
export const map_answered_schema = z.strictObject({ question: map_record_id_schema, by: map_record_id_schema });

const named_by = (question: MapQuestion) => [
  ...rests_on(question),
  ...question.also,
  ...[...(question.newer?.results ?? []), ...(question.came_back?.results ?? [])].map(({ ref }) => ref),
];

/** The first fact that puts `first` before `after`, or null. `wrong`: it is not before it. */
function ahead_by(first: MapQuestion, after: MapQuestion): MapAheadBy | 'wrong' | null {
  for (const fact of ['near', 'consequence', 'cost'] as const) {
    const values: readonly string[] = MAP_QUESTION_ORDER[fact];
    const apart = values.indexOf(after.order[fact]) - values.indexOf(first.order[fact]);
    if (apart !== 0) return apart > 0 ? fact : 'wrong';
  }
  const newer = first.why_now.since - after.why_now.since;
  if (newer === 0) return null;
  return newer > 0 ? 'newest' : 'wrong';
}

/** The notices of the questions that are a `revisit`, in their order. `more`: the others that stand, with a slot or without. */
export const map_revisits_schema = z.strictObject({ notices: z.array(map_revisit_notice_schema).max(MAP_QUESTIONS_MAX), more: count_schema, dismissed: count_schema, unavailable: count_schema });

/** One reading per side to inspect. A basis on another case explains why to extend a test, never proof for the new case. */
export const MAP_GOAL_CHECKS = ['conflict', 'stale', 'deepen', 'widen'] as const;
export const map_question_citation_schema = z.strictObject({ case: map_case_id_schema, ref: map_case_ref_schema, reading: map_case_reading_schema });
export const map_goal_check_schema = z.strictObject({
  case: map_case_id_schema,
  kind: z.enum(MAP_GOAL_CHECKS),
  basis: map_question_citation_schema.nullable(),
  against: map_question_citation_schema.nullable(),
  /** Index into the same shortlist when a question cites a reading of this case. */
  question: count_schema.nullable(),
}).refine(({ case: id, kind, basis, against }) => {
  if (against && (against.case !== id || against.reading.verdict !== 'contradicts')) return false;
  if (basis && basis.reading.verdict !== 'supports') return false;
  if (kind === 'conflict') return !!against && (!basis || basis.case === id);
  if (!basis || against) return false;
  if (kind === 'stale') return basis.case === id && basis.reading.stale.length > 0;
  return basis.case !== id && !basis.reading.stale.length;
}, 'only current support of another case can be extended');
export const map_question_comparison_schema = z.strictObject({
  goal: map_goal_id_schema,
  goal_rev: count_schema.min(1),
  as_of: count_schema.nullable(),
  stop: z.boolean(),
  checks: z.array(map_goal_check_schema).max(MAP_QUESTIONS_MAX),
}).refine(({ stop, checks }) => (!stop || !checks.length) && distinct(checks.map((item) => item.case)), 'one check per case or stop');

/**
 * `sources` and `records` are all that the questions and the answers name. What those cite in turn is a selection of its own. `unread` is how
 * many runs of the project were never opened, and `gap` says that not all of what was read could be looked at. `revisits` is there when it was asked for, and what its notices name is
 * said in them.
 */
export const map_questions_reply_schema = z
  .strictObject({
    project: map_project_schema,
    rev: count_schema,
    read_at: count_schema,
    questions: z.array(map_question_schema).max(MAP_QUESTIONS_MAX),
    answered: z.array(map_answered_schema).max(MAP_PAGE_MAX),
    left_out: z.array(map_left_out_schema).max(MAP_LEFT_OUT.length),
    unread: count_schema,
    gap: z.boolean(),
    sources: z.array(map_source_schema).max(MAP_REPLY_MAX),
    records: z.array(map_record_schema).max(MAP_REPLY_MAX),
    revisits: map_revisits_schema.optional(),
    comparison: map_question_comparison_schema.optional(),
  })
  .superRefine(({ project, rev, read_at, questions, answered, left_out, sources, records, revisits, comparison }, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    for (const [name, items] of [['sources', sources], ['records', records]] as const) {
      for (const [i, item] of items.entries()) {
        if (item.project !== project.id) return issue([name, i, 'project'], 'one project at a time');
        if ('rev' in item && item.rev > rev) return issue([name, i, 'rev'], 'newer than the view');
      }
    }
    const held = new Set([...sources, ...records].map(({ id }) => id));
    if (held.size !== sources.length + records.length) return issue(['records'], 'each is there once');
    for (const [i, question] of questions.entries()) {
      if (question.why_now.since > read_at) return issue(['questions', i, 'why_now', 'since'], 'after the time of the view');
      if (named_by(question).some((ref) => !held.has(ref))) return issue(['questions', i], 'names only what is in the reply');
      const after = questions[i + 1];
      const expected = after === undefined ? null : ahead_by(question, after);
      if (expected === 'wrong') return issue(['questions'], 'in the order of what is said of each');
      if (question.order.ahead_by !== expected) return issue(['questions', i, 'order', 'ahead_by'], 'the first fact that puts it before the next');
    }
    if (!distinct(questions.map(({ id, kind, at_stake }) => [id, kind, at_stake.ref].join(' ')))) return issue(['questions'], 'a question is there once');
    for (const [i, said] of answered.entries()) {
      for (const name of ['question', 'by'] as const) if (!held.has(said[name])) return issue(['answered', i, name], 'is in the reply');
    }
    if (!distinct(answered.map(({ question }) => question))) return issue(['answered'], 'each is there once');
    if (!distinct(left_out.map(({ why }) => why))) return issue(['left_out'], 'each is there once');
    if (comparison) {
      const { as_of, goal_rev, checks } = comparison;
      if (goal_rev > rev || (as_of !== null && (as_of > read_at || revisits))) return issue(['comparison'], 'one goal at the requested time');
      for (const { question, basis, against } of checks) {
        if (question !== null && question >= questions.length) return issue(['comparison'], 'unknown question');
        for (const cite of [basis, against]) {
          if (cite && (cite.reading.rev > rev || (as_of !== null && cite.reading.at > as_of))) return issue(['comparison'], 'reading after this view');
        }
      }
    }
    const invited = questions.filter(({ kind }) => kind === 'revisit').map(({ at_stake }) => at_stake.ref);
    if (invited.join() !== (revisits?.notices ?? []).map(({ branch }) => branch.id).join()) issue(['revisits'], 'has the notice of each question that is one');
  });
export type MapQuestionsReply = z.infer<typeof map_questions_reply_schema>;
