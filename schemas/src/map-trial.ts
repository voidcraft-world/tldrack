/**
 * The trial of the map in one project: when it is on, which finished work it is judged by, and what the operator lets it collect. This file
 * owns the shapes and what a page may send. `bridge/tldrack/project_map/trial_routes.py` is its Python twin, and one exchange defines both:
 * tests/fixtures/map-trial.json. What makes a batch: owned by `bridge/tldrack/project_map/trial.py`, see the note there.
 *
 * - **Nothing is collected before `begin_trial`, and nothing after `withdraw_trial`**, which removes all that was. A page asks the operator
 *   first, and never begins one by itself.
 * - **Later replies have a consent of their own**, `allow_replies`, which starts off. With it, `sample_followup` looks at what the operator
 *   typed next after some turns that ended since. That is a cue for what to look at again. It is no verdict on the turn, and only pilot_summary gives aggregate counts of these guesses.
 * - **`begin_trial` and `trial_batch` read every run of the project**, so a page sends them on a press. `trial` reads none.
 * - **`begun` is that of the `trial` reply that the page was drawn from.** What belongs to a trial that is over is refused as `off`.
 * - **`press` is new for each press and the same when one is sent again.**
 * - **A page says which view it showed, never whether that was the one the trial asked for**: `sampled` in the reply says so.
 * - **Silence is no answer.** What the operator did not say is null, and a page never fills it in.
 * - **They are the operator's alone**: no session is told that there is a trial, and no reply that one gets changes with it.
 *
 * They are ops of `POST /map` (`project-map.ts`), with the refusals of that, and strict like all of it.
 */
import { z } from 'zod';

import { finding_submission_id_schema } from './finding-parts.ts';
import { MAP_REV_MAX, MAP_RUN_RE, MAP_STEP_RE, map_coverage_schema, map_project_id_schema, map_project_schema, map_record_id_schema } from './project-map.ts';

/** How a case is read: the ordinary close of the work, the card of its result, or the project's return view. */
export const MAP_TRIAL_VIEWS = ['close', 'card', 'return'] as const;
export type MapTrialView = (typeof MAP_TRIAL_VIEWS)[number];
/** What the operator says of a record. `missed`: it mattered, and the map did not bring it up. */
export const MAP_TRIAL_RATINGS = ['useful', 'already_answered', 'too_vague', 'missed'] as const;
export type MapTrialRating = (typeof MAP_TRIAL_RATINGS)[number];
/** What became of the choice in a decision. */
export const MAP_TRIAL_CHOICES = ['waiting', 'answered', 'deferred', 'stopped'] as const;
/** What a decision lacks to count: docs/PROJECT_MAP_TRIAL.md has each in words. */
export const MAP_TRIAL_LACKS = ['choice', 'investigation', 'outcome', 'own_outcome'] as const;
/** What became of a record of the batch since it was taken. */
export const MAP_TRIAL_SINCE = ['gone', 'decided', 'changed', 'asked', 'contradicted', 'replaced'] as const;
export const MAP_TRIAL_SECONDS_MAX = 86400;
export const MAP_TRIAL_OPENS_MAX = 1000;

const count_schema = z.int().min(0).max(MAP_REV_MAX);
const least_one_schema = count_schema.min(1);
const seconds_schema = z.int().min(0).max(MAP_TRIAL_SECONDS_MAX);
const view_schema = z.enum(MAP_TRIAL_VIEWS);
const ok_schema = z.literal(true);

// ── Requests ──────────────────────────────────────────────────────────────────────────────────────────────────

/**
 * `trial`: what is on and how much was kept. `begin_trial`: the operator starts one, or goes on with the one that is on. `trial_batch`: the
 * inventory anew, until there is a batch. `withdraw_trial`: end it and remove all that it kept.
 */
export const map_trial_request_schema = z.strictObject({ op: z.literal('trial'), project: map_project_id_schema });
// Older callers omit begun. The panel sends the start count with every write.
export const map_trial_settings_request_schema = z.strictObject({ op: z.enum(['begin_trial', 'trial_batch', 'withdraw_trial']), project: map_project_id_schema, begun: count_schema.optional() })
  .refine(({op, begun}) => op === 'begin_trial' || begun !== 0, {path: ['begun']});
export const map_trial_compare_request_schema = z.strictObject({ op: z.literal('compare_briefs'), project: map_project_id_schema, begun: least_one_schema, on: z.boolean() });
/** `on: false` removes all that came of looking at replies. */
export const map_trial_allow_request_schema = z.strictObject({ op: z.literal('allow_replies'), project: map_project_id_schema, begun: least_one_schema.optional(), on: z.boolean() });
/**
 * The operator has read `case` in `view`. `seconds`: from opening it to the answer. `opens`: how many of its sources were opened.
 * `chosen_after`: the seconds until the first choice whose reason cites something on record, and null when there was none.
 */
export const map_trial_exposure_request_schema = z
  .strictObject({
    op: z.literal('record_exposure'),
    project: map_project_id_schema,
    begun: least_one_schema,
    press: finding_submission_id_schema,
    case: map_record_id_schema,
    view: view_schema,
    seconds: seconds_schema,
    opens: z.int().min(0).max(MAP_TRIAL_OPENS_MAX),
    chosen_after: seconds_schema.nullable(),
  })
  .refine(({ seconds, chosen_after }) => chosen_after === null || chosen_after <= seconds, { path: ['chosen_after'], message: 'within the reading' });
/** What the operator says of `record`. `changed`: whether the check that it proposed changed a choice. A later one takes its place, and both null takes it back. */
export const map_trial_rating_request_schema = z.strictObject({
  op: z.literal('rate_result'),
  project: map_project_id_schema,
  begun: least_one_schema,
  press: finding_submission_id_schema,
  record: map_record_id_schema,
  rating: z.enum(MAP_TRIAL_RATINGS).nullable(),
  changed: z.boolean().nullable(),
});
/** Draw from the turns that ended since the consent, and look for what was typed after each. The bridge draws, and a page names none. */
export const map_trial_sample_request_schema = z.strictObject({ op: z.enum(['sample_followup', 'pilot_summary']), project: map_project_id_schema, begun: least_one_schema });

/** Who may ask each: see `MAP_OPS`. */
export const MAP_TRIAL_OPS = {
  pilot_summary: 'operator',
  compare_briefs: 'operator',
  trial: 'operator',
  begin_trial: 'operator',
  trial_batch: 'operator',
  withdraw_trial: 'operator',
  allow_replies: 'operator',
  record_exposure: 'operator',
  rate_result: 'operator',
  sample_followup: 'operator',
} as const;
export type MapTrialOp = keyof typeof MAP_TRIAL_OPS;
export const map_trial_any_request_schema = z.discriminatedUnion('op', [
  map_trial_request_schema,
  map_trial_settings_request_schema,
  map_trial_compare_request_schema,
  map_trial_allow_request_schema,
  map_trial_exposure_request_schema,
  map_trial_rating_request_schema,
  map_trial_sample_request_schema,
]);
export type MapTrialRequest = z.infer<typeof map_trial_any_request_schema>;

// ── The inventory ─────────────────────────────────────────────────────────────────────────────────────────────

/** A record at the revision that was read. */
const pin_schema = z.tuple([map_record_id_schema, count_schema]);

/** What is fixed when a trial begins: how many decisions and quiet cases make a batch, the views, and how long each case may be read. */
export const map_trial_rules_schema = z.strictObject({ version: least_one_schema, decisions: least_one_schema, quiet: least_one_schema, views: z.array(view_schema).min(1), seconds: least_one_schema });
export type MapTrialRules = z.infer<typeof map_trial_rules_schema>;

/** A decision of the project. `same_as`: the decision that this one was taken for. */
export const map_trial_case_schema = z
  .strictObject({
    id: map_record_id_schema,
    rev: count_schema,
    counts: z.boolean(),
    choice: z.enum(MAP_TRIAL_CHOICES).nullable(),
    investigations: z.array(pin_schema),
    outcomes: z.array(pin_schema),
    missing: z.array(z.enum(MAP_TRIAL_LACKS)),
    same_as: map_record_id_schema.nullable(),
  })
  .refine(({ counts, missing, same_as }) => counts === (missing.length === 0 && same_as === null), { path: ['counts'], message: 'when nothing is missing and it is no repeat' });
export type MapTrialCase = z.infer<typeof map_trial_case_schema>;

/** Resolved from visible sources for this reply only. A missing place says nothing about the decision. */
const label = map_project_schema.shape.label.nullable();
export const map_trial_place_schema = z.strictObject({
  run: z.string().regex(MAP_RUN_RE).nullable(),
  title: label,
  step: z.string().regex(MAP_STEP_RE).nullable(),
  name: label,
  session: label,
  at: count_schema,
}).refine(({ run, title, step, name, session }) =>
  (step === null) === (name === null) && (run !== null || (!title && !step && !!session)));
/** No entry means no place could be established. Several distinct steps cannot identify one close. */
const places_schema = z.record(map_record_id_schema, map_trial_place_schema.or(z.literal('multiple')));
export type MapTrialPlace = z.infer<typeof map_trial_place_schema>;

/**
 * What finished work the project has at `rev`. `gap`: some of its history is missing. `workers`: those behind what counts, and all there are.
 * `reading`: which case is read in which view, in that order. It is empty until there is a batch.
 */
export const map_trial_inventory_schema = z
  .strictObject({
    rev: count_schema,
    gap: z.boolean(),
    found: z.strictObject({ decisions: count_schema, quiet: count_schema }),
    missing: z.array(z.strictObject({ what: z.enum(['decisions', 'quiet']), have: count_schema, need: count_schema })),
    workers: z.strictObject({ counted: count_schema, recorded: count_schema }),
    decisions: z.array(map_trial_case_schema),
    left_out: count_schema,
    quiet: z.array(pin_schema),
    reading: z.array(z.strictObject({ case: map_record_id_schema, view: view_schema })),
  })
  .refine(({ reading }) => new Set(reading.map((turn) => turn.case)).size === reading.length, { path: ['reading'], message: 'a case is read once' });
export type MapTrialInventory = z.infer<typeof map_trial_inventory_schema>;

// ── Replies ───────────────────────────────────────────────────────────────────────────────────────────────────

/** `sampled`: the readings that the batch asked for. `drawn`: turns whose later reply is looked for. `replied`: those that have one. */
export const map_trial_kept_schema = z.strictObject({ readings: count_schema, sampled: count_schema, ratings: count_schema, drawn: count_schema, replied: count_schema });
export type MapTrialKept = z.infer<typeof map_trial_kept_schema>;

/** 200 for `trial`. `rules` null: none is on. `begun`: how often one was, which outlives each. `replies_since` null: later replies are not looked at. */
export const map_trial_reply_schema = z
  .strictObject({
    places: places_schema,
    project: map_project_schema,
    begun: count_schema,
    began_rev: count_schema.nullable(),
    rules: map_trial_rules_schema.nullable(),
    batch: map_trial_inventory_schema.nullable(),
    replies_since: count_schema.nullable(),
    comparing: z.boolean(),
    kept: map_trial_kept_schema,
  })
  .superRefine(({ begun, began_rev, rules, batch, replies_since, comparing, kept }, ctx) => {
    const issue = (path: string[], message: string) => ctx.addIssue({ code: 'custom', path, message });
    if ((rules === null) !== (began_rev === null)) return issue(['began_rev'], 'there while a trial is on');
    if (rules !== null && begun === 0) return issue(['begun'], 'counts the trial that is on');
    if (rules === null && (comparing || batch !== null || replies_since !== null || Object.values(kept).some(Boolean))) return issue(['rules'], 'there when anything is kept');
    if (kept.sampled > kept.readings) return issue(['kept', 'sampled'], 'some of the readings');
    if (kept.replied > kept.drawn) return issue(['kept', 'replied'], 'some of those that were drawn');
  });
export type MapTrialReply = z.infer<typeof map_trial_reply_schema>;

/** 200 for `begin_trial` and `trial_batch`. `later`: what became of the records of the batch since. Show it beside every verdict. */
export const map_trial_batch_reply_schema = z
  .strictObject({
    places: places_schema,
    project: map_project_schema,
    begun: least_one_schema,
    began_rev: count_schema,
    rules: map_trial_rules_schema,
    ready: z.boolean(),
    inventory: map_trial_inventory_schema,
    later: z.array(z.strictObject({ id: map_record_id_schema, what: z.enum(MAP_TRIAL_SINCE), rev: count_schema.nullable() })),
  })
  .superRefine(({ ready, inventory }, ctx) => {
    const issue = (path: string[], message: string) => ctx.addIssue({ code: 'custom', path, message });
    if (ready !== (inventory.missing.length === 0)) return issue(['ready'], 'nothing is missing');
    if (ready !== inventory.reading.length > 0) return issue(['inventory', 'reading'], 'there once there is a batch');
  });
export type MapTrialBatchReply = z.infer<typeof map_trial_batch_reply_schema>;

/** 200 for `withdraw_trial`, also when none was on. */
export const map_trial_withdrawn_reply_schema = z.strictObject({ ok: ok_schema, begun: count_schema });
export type MapTrialWithdrawnReply = z.infer<typeof map_trial_withdrawn_reply_schema>;
/** 200 for `allow_replies`. `since` null: it is off. */
export const map_trial_allow_reply_schema = z.strictObject({ ok: ok_schema, since: count_schema.nullable() });
export type MapTrialAllowReply = z.infer<typeof map_trial_allow_reply_schema>;
/** 200 for `record_exposure`. `place`: which reading of the case it was. `sampled`: it is the one that the batch asked for. */
export const map_trial_exposure_reply_schema = z
  .strictObject({ ok: ok_schema, case: map_record_id_schema, place: least_one_schema, sampled: z.boolean(), replayed: z.boolean() })
  .refine(({ place, sampled }) => !sampled || place === 1, { path: ['sampled'], message: 'the first reading of a case' });
export type MapTrialExposureReply = z.infer<typeof map_trial_exposure_reply_schema>;
/** 200 for `rate_result`. */
export const map_trial_rating_reply_schema = z.strictObject({ ok: ok_schema, record: map_record_id_schema, replayed: z.boolean() });
export type MapTrialRatingReply = z.infer<typeof map_trial_rating_reply_schema>;
/** 200 for `sample_followup`. `coverage`: whether the session ledger could be read. `drawn` and `new_replies` are of this press. */
export const map_trial_sample_reply_schema = z.strictObject({ ok: ok_schema, coverage: map_coverage_schema, drawn: count_schema, new_replies: count_schema });
export type MapTrialSampleReply = z.infer<typeof map_trial_sample_reply_schema>;

/** Counts and sums only. Seconds to choice use chosen as denominator. Difference and leave-one-run-out limits are in basis points. */
const points_schema = z.int().min(-10000).max(10000);
export const map_compare_reply_schema = z.strictObject({
  ok: ok_schema,
});
export const map_view_totals_schema = z.strictObject({
  view: view_schema,
  replay: z.boolean(),
  quiet: z.boolean(),
  assigned: count_schema,
  read: count_schema,
  seconds: count_schema,
  opens: count_schema,
  chosen: count_schema,
  choice_seconds: count_schema,
  matched: count_schema,
  matched_seconds: count_schema,
  matched_choices: count_schema,
}).refine(row => row.matched_choices <= row.matched && row.matched <= row.read && row.read <= row.assigned && row.chosen <= row.read, { path: ['read'] });
export const map_rating_totals_schema = z.strictObject({
  useful: count_schema,
  already_answered: count_schema,
  too_vague: count_schema,
  missed: count_schema,
  unrated: count_schema,
  changed: count_schema,
  answered: count_schema,
});
export const map_reply_totals_schema = z.strictObject({
  continuation: count_schema,
  doubt: count_schema,
  correction: count_schema,
  direction: count_schema,
  unknown: count_schema,
  missing: count_schema,
});
/** Null exposure means the bridge has no delivery reader. Only first deliveries with a recorded size count toward bytes. */
export const map_exposure_totals_schema = z.strictObject({ sized: count_schema, bytes: count_schema, lookup: count_schema });
export const map_arm_totals_schema = z.strictObject({
  assigned: count_schema,
  observed: count_schema,
  questions: count_schema,
  known: count_schema,
  corrected: count_schema,
  checked: count_schema,
  repeated: count_schema,
  timed: count_schema,
  seconds: count_schema,
  reviews: count_schema,
  priced: count_schema,
  micro_usd: count_schema,
  problems: count_schema,
  exposure: map_exposure_totals_schema.nullable(),
  missing: count_schema,
}).refine(arm => arm.missing + arm.known === arm.assigned && arm.corrected <= arm.known && arm.known <= arm.observed && arm.observed <= arm.assigned, { path: ['known'] })
  .refine(arm => arm.exposure === null || Math.max(arm.exposure.sized, arm.exposure.lookup) <= arm.assigned, { path: ['exposure'] });
export const map_difference_schema = z.strictObject({
  points: points_schema,
  low: points_schema,
  high: points_schema,
  runs: count_schema,
  usable: count_schema,
  least: points_schema.nullable(),
  most: points_schema.nullable(),
}).refine(diff => diff.low <= diff.points && diff.points <= diff.high && diff.usable <= diff.runs);
export const map_summary_reply_schema = z.strictObject({
  project: map_project_schema,
  begun: least_one_schema,
  reviewed: count_schema,
  repeats: count_schema,
  other: count_schema,
  over: count_schema,
  views: z.array(map_view_totals_schema).max(MAP_TRIAL_VIEWS.length * 4),
  ratings: map_rating_totals_schema,
  replies: map_reply_totals_schema,
  findings_on: z.boolean(),
  reviews_on: z.boolean(),
  no_match: count_schema,
  failed: count_schema,
  brief: map_arm_totals_schema,
  excerpt: map_arm_totals_schema,
  difference: map_difference_schema.nullable(),
}).refine(row => (row.difference !== null) === Boolean(row.brief.known && row.excerpt.known), { path: ['difference'] });
export type MapPilotSummary = z.infer<typeof map_summary_reply_schema>;

export const map_trial_reply_schemas = {
  compare_briefs: map_compare_reply_schema,
  pilot_summary: map_summary_reply_schema,
  trial: map_trial_reply_schema,
  begin_trial: map_trial_batch_reply_schema,
  trial_batch: map_trial_batch_reply_schema,
  withdraw_trial: map_trial_withdrawn_reply_schema,
  allow_replies: map_trial_allow_reply_schema,
  record_exposure: map_trial_exposure_reply_schema,
  rate_result: map_trial_rating_reply_schema,
  sample_followup: map_trial_sample_reply_schema,
} as const satisfies Readonly<Record<MapTrialOp, z.ZodType>>;
