/**
 * Why a review has no report, in words, and what else every reading of a review says alike. A module of its own: a run's
 * reviews say these too (`lead-review-view.ts`), and `review-view.ts` brings the whole reviews wire with it. What each reason means: owned by `schemas/src/review-summary.ts` — see the note there.
 */
import type { ReviewIncompleteReason, ReviewUnavailableReason } from '@tldrack/schemas/review-summary.ts';

export const UNAVAILABLE_WORDS: Readonly<Record<ReviewUnavailableReason, string>> = {
    off: 'Adversarial review is off in Settings',
    platform: 'this machine has no sandbox the bridge trusts to hold the reviewer in',
    client_version: 'the Claude client is missing, or its version has not been proven safe for this. Run `tldrack review prove`',
    no_login: 'no login has been added. Run `claude setup-token`, then `tldrack review login`',
    login_refused: 'the login file is not private or not whole: `tldrack review status` says why',
    not_subscription: 'the login for reviews would be billed outside its subscription',
    canary_failed: 'the sandbox failed its safety check',
    plan_unknown:
        'there is no recent reading of the plan, as right after its five-hour window resets. Send a message in a rack session on the Claude profile reviews are logged in with (`tldrack review status` names it), then try again. If its plan has no five-hour window at all, say so with `"five_hour_limit": false` on the profile in profiles.json and restart the bridge',
    plan_window: 'the plan is close to its usage limit, or past it',
};

export const INCOMPLETE_WORDS: Readonly<Record<ReviewIncompleteReason, string>> = {
    ...UNAVAILABLE_WORDS,
    evidence_missing: 'the work could not be read any more',
    evidence_changed: 'the work changed between the offer and the start',
    evidence_too_large: 'the evidence is too large to send whole',
    cancelled: 'you cancelled it',
    interrupted: 'the bridge stopped while it ran',
    timeout: 'the reviewer ran out of time',
    limit_reached: 'the reviewer reached its turn or usage limit',
    output_too_large: 'the reviewer wrote more than is accepted',
    client_error: 'the Claude client failed',
    no_answer: 'the reviewer returned no answer that can be read',
    invalid_answer: 'the answer failed a check, and nothing of it was kept',
    missing_proof: 'some claims could not be proven either way',
};

export const CLEAN_WORDS = 'Clean: every claim held against its evidence';

/** The part of a revision a person compares: a commit's first 10, or a digest's. */
export function short_revision(revision: string): string {
    return revision.startsWith('sha256:') ? `digest ${revision.slice(7, 17)}` : `commit ${revision.slice(0, 10)}`;
}
