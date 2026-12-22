/**
 * What the REVIEWS section, a row's review line and Inspect say (`ReviewPanel.vue`, `ReviewLine.vue`, `ReviewRun.vue`).
 * When the bridge is asked: owned by `review-client.ts` — see the note there. What each state and reason means: owned by
 * `schemas/src/reviews.ts`.
 *
 * WHAT IS NOT KNOWN IS SAID, NEVER ROUNDED. Usage nobody reported reads `unknown` and never 0; a review short of proof
 * reads Incomplete and never clean; work that moved, or cannot be read any more, is said beside the outcome.
 *
 * Pure, and imported only by those components: `findings-view.ts` owns why. It runs under bare `node --test`.
 */
import {
    review_outcome,
    review_unsaved,
    type ReviewCapability,
    type ReviewConcernKind,
    type ReviewIncompleteReason,
    type ReviewOffer,
    type ReviewOmission,
    type ReviewSave,
    type ReviewStatus,
    type ReviewTarget,
    type ReviewUnavailableReason,
    type ReviewVerdict,
} from '@tldrack/schemas/reviews.ts';

import type { ReviewsCapability, ReviewsOutcome, ReviewsView } from './review-client.ts';

/** The live row of one lineage, as `findings-view.ts` `FindingsSource`. */
export type ReviewSources = Readonly<Record<string, { session: string; label: string }>>;

const UNAVAILABLE_WORDS: Readonly<Record<ReviewUnavailableReason, string>> = {
    off: 'Adversarial review is off in Settings',
    platform: 'this machine has no sandbox the bridge trusts to hold the reviewer in',
    client_version: 'the Claude client is missing, or its version has not been proven safe for this',
    no_login: 'no login has been added. Run `claude setup-token`, then `tldrack review login`',
    login_refused: 'the login file is not private or not whole: `tldrack review status` says why',
    not_subscription: 'the login for reviews would be billed outside its subscription',
    canary_failed: 'the sandbox failed its safety check',
    plan_unknown: 'how full the plan is, is not known. Use that Claude profile in the rack, then try again',
    plan_window: 'the plan is close to its usage limit, or past it',
};

const INCOMPLETE_WORDS: Readonly<Record<ReviewIncompleteReason, string>> = {
    ...UNAVAILABLE_WORDS,
    evidence_missing: 'the turn could not be read any more',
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

export const OFFER_NONE_WORDS: Readonly<Record<Extract<ReviewOffer, { state: 'none' }>['reason'], string>> = {
    busy: 'Its turn is not over. This changes by itself when it is.',
    no_turn: 'It has not finished a turn yet.',
    no_transcript: 'Its conversation cannot be read, so there is nothing to check.',
    ambiguous: 'Its work cannot be told apart from another session’s, not even in part.',
};

export const NARROW_WORDS: Readonly<Record<Extract<ReviewOffer, { state: 'narrow' }>['why'], string>> = {
    shared_checkout: 'Another session works in the same checkout, so the whole turn cannot be reviewed.',
    too_large: 'The whole turn is too large to review at once.',
};

export const VERDICT_WORDS: Readonly<Record<ReviewVerdict, string>> = { held: 'Held', refuted: 'Refuted', unproven: 'Not proven' };

export const CONCERN_HEADS: Readonly<Record<ReviewConcernKind, string>> = {
    defect: 'CONFIRMED DEFECTS',
    missing_proof: 'MISSING PROOF',
    improvement: 'OPTIONAL IMPROVEMENTS',
};

export const OMISSION_WORDS: Readonly<Record<ReviewOmission['reason'], string>> = {
    missing: 'not found',
    truncated: 'only part of it was sent',
    too_large: 'too large to send',
    secret: 'text that looked secret was removed',
    unrelated: 'another session’s edit',
    unreadable: 'could not be read',
};

const UNSAVED_WORDS: Readonly<Record<Extract<ReviewSave, { state: 'unsaved' }>['reason'], string>> = {
    not_tried: 'saving was not tried yet',
    off: 'Shared memory is off (Settings → Features)',
    full: 'the findings store is full',
    unreachable: 'the findings store did not answer',
    refused: 'the findings store refused it',
};

const SCOPE_WORDS: Readonly<Record<ReviewTarget['scope'], string>> = {
    turn: 'The whole finished turn',
    commit: 'One commit',
    artifact: 'One delivered file',
    reply: 'The final reply only',
};

const plural = (count: number, one: string): string => `${count} ${one}${count === 1 ? '' : 's'}`;

/** `1:05`. */
function clock_text(seconds: number): string {
    const whole = Math.max(0, Math.floor(seconds));
    return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
}

/** The part of a revision a person compares: a commit's first 10, or a digest's. */
function short_revision(revision: string): string {
    return revision.startsWith('sha256:') ? `digest ${revision.slice(7, 17)}` : `commit ${revision.slice(0, 10)}`;
}

export function scope_text({ scope, revision }: ReviewTarget): string {
    return `${SCOPE_WORDS[scope]} · ${short_revision(revision)}`;
}

/** Why nothing can be started, or null when something can. */
export function cannot_start(capability: ReviewsCapability): string | null {
    switch (capability.status) {
        case 'loading':
            return 'Checking whether this bridge can run a review…';
        case 'missing':
            return 'This bridge has no reviews. Update it to run one.';
        case 'failed':
            return `Cannot tell whether a review can run: ${capability.error}.`;
        case 'ready':
            return capability.capability.state === 'available'
                ? null
                : `Reviews cannot run here: ${UNAVAILABLE_WORDS[capability.capability.reason]}.`;
    }
}

/** What one press may use, said before it. */
export function limits_text({ limits }: Extract<ReviewCapability, { state: 'available' }>): string {
    const { seconds, turns, list_usd } = limits;
    return `Extra usage, on top of the session’s own: at most ${plural(turns, 'turn')}, ${clock_text(seconds)} minutes and $${list_usd.toFixed(2)} at list price. On a subscription it counts against your plan’s limits.`;
}

/** What an attempt used. */
export function usage_text({ sent_at, usage }: Pick<ReviewStatus, 'sent_at' | 'usage' | 'ended_at'>): string {
    if (sent_at === null) return 'nothing: no model was called';
    if (usage === null) return 'unknown: a model was called and did not report it';
    const { model, input_tokens, output_tokens, turns, duration_ms, list_usd, plan } = usage;
    const percent = (part: number | null) => (part === null ? 'unknown' : `${Math.round(part * 100)}%`);
    return [
        model,
        `${input_tokens.toLocaleString('en-US')} tokens in, ${output_tokens.toLocaleString('en-US')} out`,
        plural(turns, 'turn'),
        clock_text(duration_ms / 1000),
        list_usd === null ? 'list price unknown' : `$${list_usd.toFixed(2)} at list price`,
        plan === null ? 'plan use unknown' : `plan at ${percent(plan.five_hour)} of 5 hours, ${percent(plan.seven_day)} of 7 days`,
    ].join(' · ');
}

/** How it ended, in one line. `now_s` is for one that has not. */
export function status_text(review: ReviewStatus, now_s: number): string {
    if (review.state === 'reserved') return 'Waiting to start';
    if (review.state === 'running') return `Running · ${clock_text(now_s - (review.sent_at ?? review.requested_at))}`;
    const { counts, reason } = review;
    const defects = counts?.defects ? plural(counts.defects, 'confirmed defect') : '';
    switch (review_outcome(review)) {
        case 'clean':
            return 'Clean: every claim held against its evidence';
        case 'defects':
            return defects;
        default:
            return `Incomplete: ${reason === null ? 'no reason given' : INCOMPLETE_WORDS[reason]}${defects ? ` · ${defects}` : ''}`;
    }
}

/** What moved since, or null while it is still the work that was reviewed. */
export function freshness_text({ freshness, target }: Pick<ReviewStatus, 'freshness' | 'target'>): string | null {
    if (freshness.state === 'current') return null;
    if (freshness.state === 'unknown') return 'Whether the work has changed since is not known: its source cannot be read any more.';
    const { moved, now } = freshness;
    if (moved === 'turn') return 'Out of date: the session has finished another turn since. This report is about the older one.';
    if (moved === 'evidence') return 'Out of date: what it was read from has changed since.';
    return `Out of date: it reviewed ${short_revision(target.revision)}, and ${now === null ? 'that is gone' : `the work is now at ${short_revision(now)}`}.`;
}

/** Why it cannot be run again, or null when it can. Work that moved gets a new review, never a rerun. */
export function cannot_rerun({ freshness }: Pick<ReviewStatus, 'freshness'>): string | null {
    if (freshness.state === 'current') return null;
    return freshness.state === 'stale'
        ? 'The work has moved, so this review cannot be run again. Review the session’s current work instead.'
        : 'Its source cannot be read any more, so it cannot be run again.';
}

/** `2 defects not saved to FINDINGS`, or null when every one is. */
export function unsaved_text(review: Pick<ReviewStatus, 'saves'>): string | null {
    const count = review_unsaved(review).length;
    return count === 0 ? null : `${plural(count, 'defect')} not saved to FINDINGS`;
}

export function save_text(save: ReviewSave | undefined): string {
    if (save === undefined) return 'Not saved to FINDINGS';
    if (save.state === 'unsaved') return `Not saved to FINDINGS: ${UNSAVED_WORDS[save.reason]}`;
    return `Saved to FINDINGS as ${save.finding}${save.rev > 1 ? ', beside an earlier report of it' : ''}`;
}

/** The head's readout, folded or open. */
export function head_text({ capability, recent }: Pick<ReviewsView, 'capability' | 'recent'>): string {
    const running = recent.filter((review) => review.ended_at === null).length;
    if (running) return `${running} running`;
    if (capability.status === 'loading') return 'checking…';
    if (capability.status === 'missing') return 'not on this bridge';
    if (capability.status === 'failed') return 'cannot read';
    if (capability.capability.state === 'unavailable') return 'cannot run';
    return recent.length ? 'ready' : 'none yet';
}

const NOT_DONE: Readonly<Record<ReviewsOutcome['action'], string>> = {
    start: 'Not started',
    rerun: 'Not started again',
    cancel: 'Not cancelled',
    retry_save: 'Not saved',
};

/** The last press in one line; null when what it did shows by itself. */
export function outcome_text(outcome: ReviewsOutcome | null): string | null {
    switch (outcome?.status) {
        case 'sending':
            return 'Sending…';
        case 'conflict':
            return `${NOT_DONE[outcome.action]}: ${outcome.error}. What can be reviewed now is shown instead.`;
        case 'refused':
            return `${NOT_DONE[outcome.action]}: ${outcome.reason ? UNAVAILABLE_WORDS[outcome.reason] : outcome.error}.`;
        case 'unknown':
            return `Not confirmed: ${outcome.error}.`;
        case 'done':
            return (outcome.action === 'start' || outcome.action === 'rerun') && !outcome.started
                ? 'This work already had a review, so nothing new was started.'
                : null;
        default:
            return null;
    }
}
