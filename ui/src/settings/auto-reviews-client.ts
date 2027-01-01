/**
 * The bridge's automatic reviews for a page: `GET /reviews/auto`, and the daily limit on `POST /reviews/action`. What they are, the
 * shapes and the bounds: owned by `schemas/src/reviews.ts` — see the notes there. The switch is a row of `GET /features`, and
 * `features-client.ts` is its only writer.
 */
import {
    REVIEWS_ACTION_ROUTE,
    REVIEWS_AUTO_ROUTE,
    review_auto_limit_reply_schema,
    review_auto_schema,
    type ReviewAuto,
    type ReviewAutoLimit,
    type ReviewAutoLimitReply,
} from '@tldrack/schemas/reviews.ts';

import { bridge_read, operator_write, type BridgeResult } from './bridge-call.ts';

export const fetch_auto_reviews = (): Promise<BridgeResult<ReviewAuto>> =>
    bridge_read(REVIEWS_AUTO_ROUTE, review_auto_schema, 'an automatic reviews status');

/** The reply is the limit as the bridge keeps it. */
export function save_auto_limit(limit: number): Promise<BridgeResult<ReviewAutoLimitReply>> {
    const action: ReviewAutoLimit = { action: 'auto_limit', limit };
    return operator_write(REVIEWS_ACTION_ROUTE, action, review_auto_limit_reply_schema, 'a daily limit');
}
