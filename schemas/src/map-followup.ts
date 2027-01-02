/**
 * What came of an approved text of `map-proposals.ts`, brought back beside the question that it was approved for. This file owns the shapes.
 * `bridge/tldrack/project_map/followup_routes.py` is its Python twin, and one exchange defines both: tests/fixtures/map-followup.json. What
 * counts as an answer, which work is of a text and how a playbook is known: owned by `bridge/tldrack/project_map/followup.py`, see the
 * note there.
 *
 * - **Only a result that the operator read against the case answers** (`role: 'answer'`). A note that was added, a draft that was accepted, a run
 *   that ended and a merge are `work`, `books` or a `delivery`, and a page never calls one an answer. One that the operator read against another
 *   case (`other_case`) waits for nobody and is no answer either: `others` has the case and the reading.
 * - **An answer settles nothing.** `record` is the saved idea or decision as it stands. Only the operator closes it, where it always was.
 * - **`standing` says what proves a link**: an id (`exact`), the operator (`confirmed`, `rejected`) or nothing yet (`suggested`), and then the page
 *   asks. `link` is what `correct_link` of `map-links.ts` takes for it.
 * - **Everything is read again at each look**, so a result that was removed has no words here (`lost`). `gap`: some of it could not be read.
 * - **`question` is stable**: the same project and question have the same id, whatever text, goal or step was approved for it.
 *
 * It is an op of `POST /map` (`project-map.ts`), with the refusals of that, and strict like all of it. It changes nothing.
 */
import { z } from 'zod';

import { MAP_CASE_STATES, map_case_evidence_schema, map_case_reading_schema, map_case_ref_schema } from './map-cases.ts';
import { MAP_EVIDENCE_STANDINGS } from './map-direction.ts';
import { MAP_GOAL_STATES, map_case_id_schema, map_goal_id_schema, map_goal_schema } from './map-goals.ts';
import { map_note_step_schema } from './map-handoff.ts';
import { MAP_LINK_RE } from './map-links.ts';
import {
  MAP_PROPOSAL_EVIDENCE_MAX,
  MAP_PROPOSAL_SIDES,
  map_proposal_id_schema,
  map_proposal_schema,
  map_question_ref_schema,
  map_target_ref_schema,
} from './map-proposals.ts';
import { MAP_GOAL_CHECKS, map_case_reads_schema } from './map-questions.ts';
import { MAP_NODE_KINDS, map_coverage_schema, map_project_id_schema, map_project_schema, map_record_id_schema, map_ref_schema, map_source_id_schema } from './project-map.ts';

/** Approved versions of one reply. It says how many more there are. */
export const MAP_FOLLOWED_MAX = 50;
/** Steps of LEAD runs, playbooks, runs of one playbook, results, and things that are left, of one trail. */
export const MAP_TRAIL_WORK_MAX = 50;
export const MAP_TRAIL_BOOKS_MAX = 20;
export const MAP_TRAIL_RUNS_MAX = 20;
export const MAP_TRAIL_RESULTS_MAX = 100;
export const MAP_TRAIL_LEFT_MAX = 100;
export const MAP_QUESTION_ID_RE = /^question-[0-9a-f]{12}$/;
export const MAP_TRAIL_STANDINGS = ['exact', 'suggested', 'confirmed', 'rejected'] as const;
export type MapTrailStanding = (typeof MAP_TRAIL_STANDINGS)[number];
/** `superseded`: a later version of the playbook is without the text. */
export const MAP_BOOK_STATES = ['draft', 'saved', 'superseded', 'archived'] as const;
export type MapBookState = (typeof MAP_BOOK_STATES)[number];
/**
 * What a result is to the question, in the order that they come: the operator read it for the case or against it, nobody read it yet, the operator
 * read it only against another case or under another goal, a merge that says nothing of what was measured, the operator read it as of something else,
 * it is not known to come after the approval, or it cannot be read now.
 */
export const MAP_TRAIL_ROLES = ['answer', 'unread', 'other_case', 'delivery', 'elsewhere', 'apart', 'lost'] as const;
export type MapTrailRole = (typeof MAP_TRAIL_ROLES)[number];
/**
 * Where the question stands: results speak for it and against it, one side only, an answer does not hold as it was read (`lapsed`), a result waits to be
 * read, what was read is of another case, work is merged or read and nothing of it tested this, work is under way, it ended with nothing, or no run
 * of it is known.
 */
export const MAP_TRAIL_STATES = ['contested', 'answered', 'lapsed', 'unread', 'other_case', 'untested', 'under_way', 'no_result', 'not_run'] as const;
export type MapTrailState = (typeof MAP_TRAIL_STATES)[number];
/** What is uncertain still: a link to say, a result to read, what speaks against the case, an answer that went stale or was lost, a merge that tested nothing. */
export const MAP_TRAIL_LEFT = ['link', 'unread', 'contrary', 'stale', 'lost', 'delivery'] as const;
export type MapTrailLeft = (typeof MAP_TRAIL_LEFT)[number];

/** Who may ask it: see `MAP_OPS`. */
export const MAP_FOLLOWUP_OPS = { trace_followup: 'operator' } as const;

const { at: count_schema, rev: rev_schema, title: line_schema } = map_goal_schema.shape;
const words_schema = map_case_evidence_schema.shape.said;
const ref_schema = z.union([map_ref_schema, map_case_ref_schema]);
const question_id_schema = z.string().regex(MAP_QUESTION_ID_RE);
const distinct = (values: readonly unknown[]) => new Set(values).size === values.length;

/** One approved version, by the question that it is of. */
export const map_trail_name_schema = z.strictObject({ question: question_id_schema, proposal: map_proposal_id_schema, version: rev_schema });
export type MapTrailName = z.infer<typeof map_trail_name_schema>;
/** `follow`: without it the newest. */
export const map_followup_request_schema = z.strictObject({ op: z.literal('trace_followup'), project: map_project_id_schema, follow: map_trail_name_schema.optional() });
export type MapFollowupRequest = z.infer<typeof map_followup_request_schema>;

/** One approved version in the list. `asks` null: its words were removed. `target` null: it was for a new plan. */
export const map_followed_schema = z.strictObject({
  ...map_trail_name_schema.shape,
  at: count_schema,
  asks: words_schema,
  goal: map_goal_id_schema,
  target: map_target_ref_schema.nullable(),
});
export type MapFollowed = z.infer<typeof map_followed_schema>;

export const map_trail_goal_schema = z.strictObject({ id: map_goal_id_schema, rev: rev_schema, title: line_schema, state: z.enum(MAP_GOAL_STATES) });
/** The saved idea, decision or result that the question is about, as it is now. */
export const map_asked_record_schema = z.strictObject({ ref: map_record_id_schema, kind: z.enum(MAP_NODE_KINDS).exclude(['source']), title: line_schema, state: line_schema.nullable() });
/** What the approval rested on. `title` null: it cannot be read now. */
export const map_before_schema = z.strictObject({ ref: ref_schema, side: z.enum(MAP_PROPOSAL_SIDES), title: line_schema.nullable() });

export const map_link_to_say_schema = z.strictObject({ record: map_record_id_schema, link: z.string().regex(MAP_LINK_RE), event: count_schema });
/** A step of a LEAD run that delivers the plan step. */
export const map_work_schema = z
  .strictObject({
    source: map_source_id_schema,
    run: line_schema,
    step: line_schema,
    title: line_schema,
    state: line_schema,
    standing: z.enum(MAP_TRAIL_STANDINGS),
    link: map_link_to_say_schema.nullable(),
  })
  .refine(({ standing, link }) => standing === 'suggested' || (link === null) === (standing === 'exact'), { path: ['link'], message: 'is there for what the operator said, and not for what an id proves' });
export type MapWork = z.infer<typeof map_work_schema>;

export const map_book_run_schema = z.strictObject({ run: line_schema, rev: rev_schema, state: line_schema, step: line_schema, at: count_schema, ended_at: count_schema.nullable() });
/** A playbook, or a draft of one, with the text in it. `rev`: the last version with it. `id` null: a draft of no playbook yet. */
export const map_book_schema = z
  .strictObject({
    id: line_schema.nullable(),
    draft: line_schema.nullable(),
    title: line_schema,
    rev: rev_schema.nullable(),
    state: z.enum(MAP_BOOK_STATES),
    standing: z.enum(MAP_TRAIL_STANDINGS).extract(['exact', 'suggested']),
    runs: z.array(map_book_run_schema).max(MAP_TRAIL_RUNS_MAX),
  })
  .refine(({ id, draft, state }) => (draft !== null) === (state === 'draft') && (id !== null || state === 'draft'), { path: ['draft'], message: 'is there for a draft' });
export type MapBook = z.infer<typeof map_book_schema>;

const SAID = ['said', 'limits', 'conditions', 'maker', 'at', 'link'] as const;
const evidence = map_case_evidence_schema.shape;
/** One result. `by`: the work that it came of, null when no id says so. `reading`: what the operator made of it. `others`: the same for or against any other case. */
export const map_came_schema = z
  .strictObject({
    ref: map_case_ref_schema,
    role: z.enum(MAP_TRAIL_ROLES),
    title: line_schema.nullable(),
    said: words_schema,
    limits: words_schema,
    conditions: line_schema.nullable(),
    maker: line_schema.nullable(),
    at: count_schema.nullable(),
    standing: z.enum(MAP_EVIDENCE_STANDINGS),
    coverage: map_coverage_schema,
    source: evidence.source,
    link: evidence.link,
    reading: map_case_reading_schema.nullable(),
    others: map_case_reads_schema.refine((others) => others.every(({ reading }) => reading.verdict !== 'elsewhere'), 'are for a case or against it'),
    by: z.strictObject({ ref: line_schema, standing: z.enum(MAP_TRAIL_STANDINGS).exclude(['rejected']) }).nullable(),
  })
  .superRefine((said, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: 'custom', path: [path], message });
    const { role, title, reading, others } = said;
    const lost = role === 'lost';
    if ((title === null) !== lost) return issue('title', 'is there when it can be read, and not when it cannot');
    if (lost) return SAID.some((name) => said[name] !== null) ? issue('title', 'goes with all that the record said') : undefined;
    const unread = role === 'unread' || role === 'other_case' || role === 'delivery';
    if (unread && others.length > 0 !== (role === 'other_case')) return issue('role', 'is what the operator made of it');
    if ((reading === null) !== unread) return issue('reading', 'is what makes a result an answer');
    if (reading && (reading.verdict === 'elsewhere') !== (role === 'elsewhere')) issue('role', 'is what the operator made of it');
  });
export type MapCame = z.infer<typeof map_came_schema>;

const case_words = { title: line_schema, conditions: line_schema.nullable() };
/** The case that the question is of. `was`: what it came to when the text was approved, null when nobody can say. */
export const map_case_then_schema = z.strictObject({ id: map_case_id_schema, ...case_words, was: z.enum(MAP_CASE_STATES).nullable(), now: z.enum(MAP_CASE_STATES) });
export const map_left_schema = z.strictObject({ why: z.enum(MAP_TRAIL_LEFT), ref: ref_schema });
export const map_next_ask_schema = z.strictObject({ question: map_question_ref_schema, text: words_schema.unwrap(), check: words_schema, stop: words_schema, came_back: z.boolean() });
/** The check that the goal asks next, and what it follows from. `asks`: the question that is about it, if one is. `same`: it is this one still. `came_back`: a check that was approved for it did. */
export const map_next_check_schema = z
  .strictObject({
    case: map_case_id_schema,
    ...case_words,
    kind: z.enum(MAP_GOAL_CHECKS),
    same: z.boolean(),
    asks: map_next_ask_schema.nullable(),
    cites: z.array(map_case_ref_schema).min(1).max(2),
  })
  .refine(({ same, asks }) => asks !== null || !same, { path: ['same'], message: 'is of a question' });
export type MapNextCheck = z.infer<typeof map_next_check_schema>;
/** `sessions`: how many different ones are behind what answers it now. */
export const map_trail_answer_schema = z.strictObject({ state: z.enum(MAP_TRAIL_STATES), sessions: count_schema });

/**
 * `approval`: the version as it was approved, its words included. `step`: the plan step as it is now. `books` null: PLAYBOOKS is off, or cannot be read.
 * `more`: results that did not fit. `nearby`: later results beside the case that nobody read against it and no id ties to this. `stop`: nothing of the goal is left to
 * check. `next` null without it: nothing justified is known.
 */
export const map_trail_schema = z
  .strictObject({
    question: question_id_schema,
    approval: map_proposal_schema,
    goal: map_trail_goal_schema.nullable(),
    step: map_note_step_schema.nullable(),
    record: map_asked_record_schema.nullable(),
    before: z.array(map_before_schema).max(MAP_PROPOSAL_EVIDENCE_MAX),
    work: z.array(map_work_schema).max(MAP_TRAIL_WORK_MAX),
    books: z.array(map_book_schema).max(MAP_TRAIL_BOOKS_MAX).nullable(),
    results: z.array(map_came_schema).max(MAP_TRAIL_RESULTS_MAX),
    more: count_schema,
    nearby: count_schema,
    answer: map_trail_answer_schema,
    case: map_case_then_schema.nullable(),
    left: z.array(map_left_schema).max(MAP_TRAIL_LEFT_MAX),
    next: map_next_check_schema.nullable(),
    stop: z.boolean(),
    gap: z.boolean(),
  })
  .superRefine(({ approval, results, answer, next, stop }, ctx) => {
    const issue = (path: string[], message: string) => ctx.addIssue({ code: 'custom', path, message });
    if (approval.act !== 'approve') return issue(['approval', 'act'], 'is an approval');
    if (!distinct(results.map(({ ref }) => ref))) return issue(['results'], 'a result is there once');
    const places = results.map(({ role }) => MAP_TRAIL_ROLES.indexOf(role));
    if (places.some((place, i) => i > 0 && place < places[i - 1]!)) return issue(['results'], 'has the answers first');
    const fresh = new Set(results.flatMap(({ role, reading }) => (role === 'answer' && reading && !reading.stale.length ? [reading.verdict] : [])));
    const { state } = answer;
    if ((state === 'answered' || state === 'contested') !== fresh.size > 0 || (state === 'contested') !== fresh.size > 1)
      return issue(['answer', 'state'], 'is what the operator read since, and nothing else answers');
    if (stop && next) issue(['stop'], 'leaves no next check');
  });
export type MapTrail = z.infer<typeof map_trail_schema>;

/** 200 for `trace_followup`. `followed`: every approved version, the newest first. `trail` null: nothing was approved yet. */
export const map_followup_reply_schema = z
  .strictObject({
    project: map_project_schema,
    rev: count_schema,
    read_at: count_schema,
    followed: z.array(map_followed_schema).max(MAP_FOLLOWED_MAX),
    more: count_schema,
    trail: map_trail_schema.nullable(),
  })
  .superRefine(({ followed, trail }, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: 'custom', path: [path], message });
    if (!distinct(followed.map(({ proposal, version }) => `${proposal} ${version}`))) return issue('followed', 'an approved version is there once');
    if ((trail === null) !== (followed.length === 0)) issue('trail', 'is there once a text was approved');
  });
export type MapFollowupReply = z.infer<typeof map_followup_reply_schema>;
