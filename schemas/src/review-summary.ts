/**
 * The part of the reviews wire that another wire shows: a review's id, its limits, its counts and why it has no report.
 * `reviews.ts` exports all of it and owns the rules around it: see the note there. It is a module of its own because
 * four pages load `lead.ts` before anything is drawn, and must not load the reports and findings with it.
 */
import { z } from 'zod';

import { CHECKLIST_MAX_ITEMS } from './plan.ts';

/** List price. On a subscription it is a measure of usage, not a charge. */
export const REVIEW_LIST_USD_MAX = 2;
/** The models an operator can pick: the client's own aliases. The one that ran is in `usage.model`. */
export const REVIEW_MODELS = ['sonnet', 'opus', 'fable', 'haiku'] as const;
export const review_model_schema = z.enum(REVIEW_MODELS);
export type ReviewModel = z.infer<typeof review_model_schema>;

/** Any checklist fits whole. */
export const REVIEW_TASKS_MAX = CHECKLIST_MAX_ITEMS;
export const REVIEW_OMISSIONS_MAX = 64;
export const REVIEW_CONCERNS_MAX = 40;

/** One attempt's id, stamped by the bridge. It is the `audit_id` of a finding's reviewer. */
export const REVIEW_ID_RE = /^audit-[0-9a-f]{12}$/;
export const review_id_schema = z.string().regex(REVIEW_ID_RE);
export const REVIEW_DIGEST_RE = /^sha256:[0-9a-f]{64}$/;

/**
 * Why nothing can be sent. `off`: the operator has not switched reviews on; every route but the capability then refuses with
 * it, and a page draws nothing of reviews. `platform`: no sandbox this bridge trusts. `client_version`: the client is
 * missing or its release was never proven (`tldrack review prove`). `no_login`: the operator added none (`tldrack review login`). `login_refused`:
 * its file is not private or not whole. `not_subscription`: a call would be, or was, billed another way. `canary_failed`:
 * the sandbox let the test program through. `plan_unknown`: no reading, or none recent enough, says how full the plan is
 * (`review_plan.py`, also for a plan with no five-hour window: `five_hour_limit: false` on the profile).
 * `plan_window`: the plan is at its stop (`claude_cli.py` PLAN_STOP_UTILIZATION) or in overage.
 */
export const REVIEW_UNAVAILABLE_REASONS = ['off', 'platform', 'client_version', 'no_login', 'login_refused', 'not_subscription', 'canary_failed', 'plan_unknown', 'plan_window'] as const;
export type ReviewUnavailableReason = (typeof REVIEW_UNAVAILABLE_REASONS)[number];

/**
 * Every reason an attempt is Incomplete, and whether anything had been sent by then: `before` used nothing, `after`
 * may have. The unavailable ones: REVIEW_UNAVAILABLE_REASONS. `evidence_missing`, `evidence_changed` (between offer and
 * launch) and `evidence_too_large`: the packet. `output_too_large`: stdout or stderr. `limit_reached`: turns or price.
 * `no_answer`: it ended without a structured one; plain text is not one. `invalid_answer`: the answer failed a check.
 * `interrupted`: the bridge stopped; the attempt is never sent again by itself. `missing_proof`: the one reason with a report.
 */
export const REVIEW_INCOMPLETE_REASONS = {
  off: 'before',
  platform: 'before',
  client_version: 'before',
  no_login: 'before',
  login_refused: 'before',
  not_subscription: 'either',
  canary_failed: 'before',
  plan_unknown: 'before',
  plan_window: 'either',
  evidence_missing: 'before',
  evidence_changed: 'before',
  evidence_too_large: 'before',
  cancelled: 'either',
  interrupted: 'either',
  timeout: 'after',
  limit_reached: 'after',
  output_too_large: 'after',
  client_error: 'after',
  no_answer: 'after',
  invalid_answer: 'after',
  missing_proof: 'after',
} as const satisfies Record<ReviewUnavailableReason, 'before' | 'either'> & Record<string, 'before' | 'after' | 'either'>;
export type ReviewIncompleteReason = keyof typeof REVIEW_INCOMPLETE_REASONS;
export const review_incomplete_reason_schema = z.enum(Object.keys(REVIEW_INCOMPLETE_REASONS) as [ReviewIncompleteReason, ...ReviewIncompleteReason[]]);

const count_schema = (max: number) => z.int().min(0).max(max);
export const review_counts_schema = z.object({
  tasks: z.int().min(1).max(REVIEW_TASKS_MAX),
  /** Tasks the evidence could not decide. */
  unproven: count_schema(REVIEW_TASKS_MAX),
  defects: count_schema(REVIEW_CONCERNS_MAX),
  missing_proof: count_schema(REVIEW_CONCERNS_MAX),
  improvements: count_schema(REVIEW_CONCERNS_MAX),
  omissions: count_schema(REVIEW_OMISSIONS_MAX),
});
export type ReviewCounts = z.infer<typeof review_counts_schema>;

/** What a call cost at list price (REVIEW_LIST_USD_MAX). Null: not reported, which is never zero. */
export const review_list_usd_schema = z.number().finite().nonnegative().nullable();
