/**
 * What a page needs of reviews before it draws any: the switch, a report's address, and two small sums. Reviews start off,
 * so their words and components are chunks of their own (`PlanReviews.vue`, `plans/LaunchReviews.vue`): owned by
 * `shared-memory-client.ts` — see OFF THE FIRST PAINT there. Import nothing here that brings those along.
 */
import type { LeadReviewChoice } from '@tldrack/schemas/lead.ts';
import { REVIEW_ID_RE } from '@tldrack/schemas/review-summary.ts';

/** The operator's switch for every review, off until they turn it on (`bridge/tldrack/features.py`). */
export const REVIEWS_FEATURE = 'adversarial_review';

export const plural = (count: number, one: string): string => `${count} ${one}${count === 1 ? '' : 's'}`;

/** At list price, as `$8.00`. */
export const usd = (amount: number): string => `$${amount.toFixed(2)}`;

/** The most a run's reviews may use together, at list price. */
export function review_usd_max({ calls_max, list_usd_max }: Pick<LeadReviewChoice, 'calls_max' | 'list_usd_max'>): number {
    return calls_max * list_usd_max;
}

// ── a report by its address ──────────────────────────────────────────────────
//
// `<rack page>#review=audit-…` opens that report in the rack's REVIEWS section (`AgentRackComponent.vue`), so the PLANS
// page can link one it cannot draw. On the rack itself `at` is empty: the link stays in the document.

const REVIEW_HASH = '#review=';

export function review_address(at: string, id: string): string {
    return `${at}${REVIEW_HASH}${id}`;
}

/** The review an address names, or null for any other hash. */
export function addressed_review(hash: string): string | null {
    const id = hash.startsWith(REVIEW_HASH) ? hash.slice(REVIEW_HASH.length) : '';
    return REVIEW_ID_RE.test(id) ? id : null;
}
