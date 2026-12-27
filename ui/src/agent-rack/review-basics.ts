/**
 * What a page needs of reviews before it draws any: a few small texts. Reviews start off,
 * so their words and components are chunks of their own (`PlanReviews.vue`, `plans/LaunchReviews.vue`): owned by
 * `shared-memory-client.ts` — see OFF THE FIRST PAINT there. Import nothing here that brings those along.
 */
import type { LeadReviewChoice } from '@tldrack/schemas/lead.ts';

export const plural = (count: number, one: string): string => `${count} ${one}${count === 1 ? '' : 's'}`;

/** At list price, as `$8.00`. */
export const usd = (amount: number): string => `$${amount.toFixed(2)}`;

/** The most a run's reviews may use together, at list price. */
export function review_usd_max({ calls_max, list_usd_max }: Pick<LeadReviewChoice, 'calls_max' | 'list_usd_max'>): number {
    return calls_max * list_usd_max;
}
