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
    review_pull_number,
    review_same_target,
    review_unsaved,
    type ReviewBranchOffer,
    type ReviewCapability,
    type ReviewConcernKind,
    type ReviewCounts,
    type ReviewOffer,
    type ReviewOmission,
    type ReviewPullOffer,
    type ReviewSave,
    type ReviewStatus,
    type ReviewTarget,
    type ReviewVerdict,
} from '@tldrack/schemas/reviews.ts';

import type { OfferedTarget, ReviewsCapability, ReviewsOutcome, ReviewsView } from './review-client.ts';
import { plural } from './review-basics.ts';
import { CLEAN_WORDS, INCOMPLETE_WORDS, UNAVAILABLE_WORDS, short_revision } from './review-words.ts';

/** The live row of each lineage. A label is reused; a lineage never is, so a row is found by nothing else. */
export type ReviewSources = Readonly<Record<string, { session: string; label: string }>>;

export const OFFER_NONE_WORDS: Readonly<Record<Extract<ReviewOffer, { state: 'none' }>['reason'], string>> = {
    busy: 'Its turn is not over. This changes by itself when it is.',
    no_turn: 'It has not finished a turn yet.',
    no_transcript: 'Its conversation cannot be read, so there is nothing to check.',
    unsupported_client: 'Reviews read Claude Code and Codex sessions, and this one runs another agent.',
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
    unrelated: 'not known to be this session’s',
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
    pull_request: 'A pull request',
    branch: 'The whole branch',
    turn: 'The whole finished turn',
    commit: 'One commit',
    artifact: 'One delivered file',
    reply: 'The final reply only',
};

/** `1:05`. */
function clock_text(seconds: number): string {
    const whole = Math.max(0, Math.floor(seconds));
    return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
}

/** What was or would be read: `Pull request #12`, `The whole branch`. */
export function subject_text(target: ReviewTarget): string {
    const pull = review_pull_number(target);
    return pull === null ? SCOPE_WORDS[target.scope] : `Pull request #${pull}`;
}

export function scope_text(target: ReviewTarget): string {
    return `${subject_text(target)} · ${short_revision(target.revision)}`;
}

/** `merged into main · 3 commits · 5 changed files · 12 checks passed`. */
export function pull_text({ state, base, commits, files, checks }: ReviewPullOffer): string {
    const at = { open: `open, into ${base}`, merged: `merged into ${base}`, closed: 'closed, never merged' }[state];
    const ran = checks && [
        checks.failed ? `${plural(checks.failed, 'check')} failed` : '',
        checks.pending ? `${plural(checks.pending, 'check')} not done` : '',
        checks.passed ? `${plural(checks.passed, 'check')} passed` : '',
    ];
    return [at, plural(commits, 'commit'), plural(files, 'changed file'), ...(ran ?? ['no checks'])].filter(Boolean).join(' · ');
}

const UNREAD_WORDS: Readonly<Record<NonNullable<ReviewOffer['pulls_unread']>[number]['reason'], string>> = {
    github: 'GitHub did not answer for it',
    commits: 'its commits are not in this session’s checkout',
    too_large: 'it is too large for one review',
};
export function unread_text(unread: NonNullable<ReviewOffer['pulls_unread']>): string {
    return `Not offered: ${unread.map(({ number, reason }) => `#${number} (${UNREAD_WORDS[reason]})`).join(', ')}.`;
}

/**
 * What is picked before the operator picks: the most whole piece of finished work. A branch with work that no pull request here
 * has at its head comes first, then the session's own pull request that is open or merged, then the whole turn. Never a pull
 * request it only linked or closed unmerged, and never a narrower part: those are the operator's to choose, so it is null.
 */
export function first_pick(offer: ReviewOffer, targets: readonly OfferedTarget[]): OfferedTarget | null {
    const pulls = offer.pulls ?? [];
    const of = (wanted: ReviewTarget | undefined) => (wanted && targets.find(({ target }) => review_same_target(target, wanted))) ?? null;
    const branch = offer.state === 'none' ? undefined : offer.branch;
    if (branch && !pulls.some(({ target }) => target.revision === branch.target.revision)) return of(branch.target);
    const pull = pulls.find(({ made, state }) => made && state !== 'closed');
    return of(pull?.target) ?? of(branch?.target) ?? (offer.state === 'ready' ? of(offer.target) : null);
}

/** What there is of a branch to review, by its name. */
export function branch_text({ name, base, commits, files }: Omit<ReviewBranchOffer, 'target'>): string {
    return `${name}: ${commits ? plural(commits, 'commit') : 'no commit yet'} and ${plural(files, 'changed file')} since ${base}`;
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
    return `Uses at most ${plural(turns, 'turn')}, ${clock_text(seconds)} minutes and $${list_usd.toFixed(2)} at list price, counted against your plan.`;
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
    if (counts === null) return `Incomplete: ${reason === null ? 'no reason given' : INCOMPLETE_WORDS[reason]}`;
    if (review_outcome(review) === 'clean') return CLEAN_WORDS;
    const defects = counts.defects ? plural(counts.defects, 'confirmed defect') : 'No defect found';
    return counts.unproven ? `${defects} · ${unproven_text(counts)}` : defects;
}

const unproven_text = ({ unproven, tasks }: Pick<ReviewCounts, 'unproven' | 'tasks'>): string =>
    `${unproven} of ${plural(tasks, 'claim')} not proven`;

/** How a review reads at a glance. `none`: it is not over, or it ended without a report. */
export type ReviewTone = 'good' | 'bad' | 'unsure' | 'none';
export function tone_of({ state, counts }: Pick<ReviewStatus, 'state' | 'counts'>): ReviewTone {
    if (counts === null || (state !== 'complete' && state !== 'incomplete')) return 'none';
    return counts.defects ? 'bad' : counts.unproven ? 'unsure' : 'good';
}

/** The answer a report opens with: what was found, then what that is worth. Null while there is no report. */
export function verdict_of({ state, counts }: Pick<ReviewStatus, 'state' | 'counts'>): { head: string; more: string } | null {
    if (counts === null || tone_of({ state, counts }) === 'none') return null;
    const { defects, unproven, tasks } = counts;
    const rest = unproven ? `${unproven_text(counts)}: what it was given could not settle ${unproven === 1 ? 'it' : 'them'}.` : '';
    if (defects) return { head: `${plural(defects, 'defect')} found`, more: rest || `${plural(tasks, 'claim')} checked.` };
    if (unproven) return { head: 'No defect found, but not all proven', more: rest };
    return { head: 'No defect found', more: tasks === 1 ? 'Its one claim held.' : `All ${tasks} claims held.` };
}

/** A text's first sentence, and the rest of it: a card is read by its head. A short text is all head. */
export function head_and_rest(text: string): [head: string, rest: string] {
    const whole = text.trim();
    const end = /[.!?][)"’”`]?\s+(?=[\p{Lu}\d"“`(])/gu;
    end.lastIndex = 24; // `1. ` ends no sentence worth a head
    const found = whole.length > 140 ? end.exec(whole) : null;
    return found ? [whole.slice(0, found.index + found[0].trimEnd().length), whole.slice(found.index + found[0].length)] : [whole, ''];
}

/** What moved since, or null while it is still the work that was reviewed. */
export function freshness_text({ freshness, target }: Pick<ReviewStatus, 'freshness' | 'target'>): string | null {
    if (freshness.state === 'current') return null;
    if (freshness.state === 'unknown') return 'Whether the work has changed since is not known: its source cannot be read any more.';
    const { moved, now } = freshness;
    if (moved === 'turn') return 'Out of date: the session has finished another turn since. This report is about the older one.';
    if (target.scope === 'branch' && now === null) return 'Out of date: the session’s checkout is not on that branch any more.';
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
