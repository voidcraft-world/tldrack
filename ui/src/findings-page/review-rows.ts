/**
 * The reviews as the strip on FINDINGS lists them: one row per review, whoever asked for it, and one per pull request that waits for
 * an automatic one or got none. What a status means: owned by `schemas/src/reviews.ts`; the words for a whole review: by
 * `agent-rack/review-view.ts`, and for a skipped one: by `settings/auto-reviews-words.ts` — see the notes there.
 *
 * TWO READS MAKE ONE LIST. The automatic ones come with their pull request's title, the client's statuses are of every review and are
 * read more often. A review that both have is one row: the title of the one, the state of the other.
 *
 * NO GAP IS HIDDEN. While older reviews are not read yet, nothing older than the oldest one read is listed: a pull request below
 * it would look like the next one down, with reviews missing in between. MORE brings both.
 *
 * Pure: it runs under bare `node --test`.
 */
import {
    review_outcome,
    review_pull_number,
    review_unsaved,
    type ReviewAuto,
    type ReviewAutoRow,
    type ReviewStatus,
} from '@tldrack/schemas/reviews.ts';

import { plural, usd } from '../agent-rack/review-basics.ts';
import { status_text, subject_text, unsaved_text, type ReviewSources } from '../agent-rack/review-view.ts';
import { SKIP_WORDS, duration_text } from '../settings/auto-reviews-words.ts';

/** How a row reads at a glance. `unsure`: a report that leaves something open. `none`: no report. */
export type ReviewMark = 'waiting' | 'running' | 'bug' | 'ok' | 'unsure' | 'none' | 'skipped';

export interface ReviewRow {
    key: string;
    /** When it was asked for, or its pull request first seen. */
    at: number;
    /** Its pull request, or null for a branch or a turn. */
    number: number | null;
    title: string;
    mark: ReviewMark;
    word: string;
    /** The whole of what the word is short for. */
    about: string;
    time: string;
    price: string;
    /** The review that a press opens. */
    review: string | null;
    /** The pull request on GitHub, of an automatic one. */
    url: string | null;
}

/** Its live row's name, else the one it had when it was reviewed. `sources` is null until the live rows were read, and then nothing
 *  is said of whether it is closed. */
export function review_label({ target, label }: Pick<ReviewStatus, 'target' | 'label'>, sources: ReviewSources | null): string {
    if (sources === null) return label;
    return sources[target.lineage]?.label ?? `${label} (closed)`;
}

/** A bug that is not on FINDINGS is said in the word itself: a phone shows no `about`. */
function bugs_word(defects: number, unsaved: number): string {
    if (!unsaved) return plural(defects, 'bug');
    return `${plural(defects, 'bug')}, ${unsaved < defects ? `${unsaved} ` : ''}not saved`;
}

function result_of(review: ReviewStatus, now_ms: number): Pick<ReviewRow, 'mark' | 'word' | 'about' | 'time' | 'price'> {
    const about = [status_text(review, now_ms / 1000), unsaved_text(review)].filter(Boolean).join(' · ');
    const { counts, usage, sent_at, ended_at, reason } = review;
    if (ended_at === null) {
        const time = sent_at === null ? '' : duration_text(now_ms - sent_at * 1000);
        return { mark: 'running', word: sent_at === null ? 'Starting' : 'Reviewing', about, time, price: '' };
    }
    // Sent, and nobody said what it used: that is no zero, so its price has a sign of its own. Its time is known, but for one that was
    // interrupted: why is owned by `schemas/src/reviews.ts` `review_auto_day_schema` — see the note there.
    const ran_ms = usage?.duration_ms ?? (sent_at === null || reason === 'interrupted' ? null : (ended_at - sent_at) * 1000);
    const time = ran_ms === null ? '' : duration_text(ran_ms);
    const price = sent_at === null ? '' : usage?.list_usd != null ? usd(usage.list_usd) : '$?';
    const used = { about, time, price };
    if (counts === null) return { ...used, mark: 'none', word: reason === 'cancelled' ? 'Cancelled' : 'No report' };
    if (counts.defects) return { ...used, mark: 'bug', word: bugs_word(counts.defects, review_unsaved(review).length) };
    return review_outcome(review) === 'clean'
        ? { ...used, mark: 'ok', word: 'No bug' }
        : { ...used, mark: 'unsure', word: 'No bug, not all proven' };
}

function row_of_pull(
    { repo, number, title, url, seen_at, state, reason }: ReviewAutoRow,
    review: ReviewStatus | null,
    now_ms: number
): ReviewRow {
    const pull = { key: `${repo}#${number}`, at: review?.requested_at ?? seen_at, number, title, url, review: review?.id ?? null };
    if (review !== null) return { ...pull, ...result_of(review, now_ms) };
    const none = { time: '', price: '' };
    if (state === 'skipped' && reason !== null)
        return { ...pull, ...none, mark: 'skipped', word: SKIP_WORDS[reason].text, about: SKIP_WORDS[reason].about };
    return { ...pull, ...none, mark: 'waiting', word: 'Waiting', about: 'It is reviewed when its turn comes.' };
}

function row_of_review(review: ReviewStatus, sources: ReviewSources | null, now_ms: number): ReviewRow {
    const number = review_pull_number(review.target);
    const label = review_label(review, sources);
    const title = number === null ? `${label} · ${subject_text(review.target)}` : label;
    return { key: review.id, at: review.requested_at, number, title, url: null, review: review.id, ...result_of(review, now_ms) };
}

export interface ReviewRowsFrom {
    auto: Pick<ReviewAuto, 'recent'> | null;
    /** Every review as last read, newest first. */
    reviews: readonly ReviewStatus[];
    /** The bridge has older ones than those. */
    more: boolean;
    sources: ReviewSources | null;
}

/** Newest first. A review opens only while there is a client to read it: `can_read`. */
export function review_rows({ auto, reviews, more, sources }: ReviewRowsFrom, now_ms: number, can_read = true): ReviewRow[] {
    const read = new Map(reviews.map((review) => [review.id, review]));
    const pulls = (auto?.recent ?? []).map((row) => row_of_pull(row, (row.review && read.get(row.review.id)) ?? row.review, now_ms));
    const named = new Set(pulls.map(({ review }) => review));
    const others = reviews.filter(({ id }) => !named.has(id)).map((review) => row_of_review(review, sources, now_ms));
    const oldest = more ? Math.min(...reviews.map(({ requested_at }) => requested_at)) : 0;
    return [...pulls, ...others]
        .filter(({ at }) => at >= oldest)
        .sort((a, b) => b.at - a.at)
        .map((row) => (can_read ? row : { ...row, review: null }));
}

/** One session's own, as `reviews` has them: an automatic one goes by its pull request here too. */
export function rows_of_session(
    auto: ReviewRowsFrom['auto'],
    reviews: readonly ReviewStatus[],
    sources: ReviewSources | null,
    now_ms: number
): ReviewRow[] {
    const ids = new Set(reviews.map(({ id }) => id));
    const recent = (auto?.recent ?? []).filter(({ review }) => review !== null && ids.has(review.id));
    return review_rows({ auto: { recent }, reviews, more: false, sources }, now_ms);
}

/** The automatic review's pull request, which its report is headed by. */
export function pull_of_review(auto: Pick<ReviewAuto, 'recent'> | null, id: string): ReviewAutoRow | null {
    return auto?.recent.find(({ review }) => review?.id === id) ?? null;
}
