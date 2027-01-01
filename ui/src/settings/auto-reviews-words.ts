/**
 * What the automatic reviews say of themselves, in Settings and on FINDINGS alike: whether they run, what holds them and how to
 * get past it, what they used, and why a pull request got none. What each word of the wire means: owned by
 * `schemas/src/reviews.ts` — see the notes there. When it is read: owned by `use-auto-reviews.ts`.
 *
 * A PRICE NOBODY REPORTED IS NEVER A ZERO. A sum that misses one says "at least"; with no price known it says so and is no number.
 *
 * Pure, and it loads no schema: FEATURES reads the switch's own words from here before it draws anything of the rest.
 */
import type {
    REVIEW_AUTO_FEATURE,
    ReviewAuto,
    ReviewAutoDay,
    ReviewAutoNeed,
    ReviewAutoSkip,
    ReviewAutoWait,
} from '@tldrack/schemas/reviews.ts';

import { plural, usd } from '../agent-rack/review-basics.ts';
import { UNAVAILABLE_WORDS } from '../agent-rack/review-words.ts';

/** The row of `GET /features` they stand in. */
export const AUTO_REVIEWS_KEY: typeof REVIEW_AUTO_FEATURE = 'auto_reviews';
export const AUTO_REVIEWS_NAME = 'Auto-reviews';
/** The switch's two words, on then off. */
export const AUTO_SWITCH_WORDS = ['RUNNING', 'PAUSED'] as const;

/** The switches they need, as Settings titles them. */
export const NEED_TITLES: Readonly<Record<ReviewAutoNeed, string>> = {
    adversarial_review: 'Adversarial review',
    shared_memory: 'Shared memory',
};
const NEEDS = Object.keys(NEED_TITLES) as ReviewAutoNeed[];

/** The switches they need that are off, from a list of switches. */
export function needs_of(features: readonly { key: string; on: boolean }[]): ReviewAutoNeed[] {
    return NEEDS.filter((need) => features.some(({ key, on }) => key === need && !on));
}

/** What one press of the switch sends. RUN turns on what they cannot do without in the same write; PAUSE turns off nothing else. */
export function switch_changes(on: boolean, needs: readonly ReviewAutoNeed[]): Record<string, boolean> {
    return { [AUTO_REVIEWS_KEY]: on, ...(on ? Object.fromEntries(needs.map((need) => [need, true])) : {}) };
}

const needs_text = (needs: readonly ReviewAutoNeed[]): string => needs.map((need) => NEED_TITLES[need]).join(' and ');

/** What RUN turns on beside them, said before the press; null when it is nothing. */
export function also_on_text({ on, needs }: Pick<ReviewAuto, 'on' | 'needs'>): string | null {
    return on || !needs.length ? null : `RUN also turns on ${needs_text(needs)}.`;
}

export const PITCH = 'Checks each new pull request for bugs. Uses your Claude plan.';
export const LIST_PRICE_ABOUT = 'Counts against your Claude plan. Not billed separately.';

/** Off, and nothing to show of an earlier day: one line says what it is in place of the numbers. */
export function is_unused({ on, days, recent, now }: Pick<ReviewAuto, 'on' | 'days' | 'recent' | 'now'>): boolean {
    return !on && !recent.length && now === null && days.every(({ reviews }) => reviews === 0);
}

// ── whether they run ─────────────────────────────────────────────────────────

/** What keeps them from starting. `about` is the whole sentence; `commands` are what the operator runs in a terminal. */
export interface Held {
    text: string;
    about: string;
    commands: readonly string[];
}

/** A command in it loses its backticks: this is drawn as text, and the command stands beside it with its COPY. */
const sentence = (words: string): string => `${words.charAt(0).toUpperCase()}${words.slice(1)}.`.replaceAll('`', '');
const unavailable = (reason: keyof typeof UNAVAILABLE_WORDS, text: string, ...commands: string[]): Held => ({
    text,
    about: sentence(UNAVAILABLE_WORDS[reason]),
    commands,
});

export const HELD_WORDS: Readonly<Record<ReviewAutoWait, Held>> = {
    off: unavailable('off', 'Adversarial review is off'),
    platform: unavailable('platform', 'This machine cannot run reviews'),
    client_version: unavailable('client_version', 'Claude needs a safety check', 'tldrack review prove'),
    no_login: unavailable('no_login', 'Needs a login', 'claude setup-token', 'tldrack review login'),
    login_refused: unavailable('login_refused', 'The login file is not right', 'tldrack review status'),
    not_subscription: unavailable('not_subscription', 'The login is not on a Claude plan', 'tldrack review status'),
    canary_failed: unavailable('canary_failed', 'The safety check failed'),
    plan_unknown: unavailable('plan_unknown', 'Your plan’s use is not known yet'),
    plan_window: {
        text: 'Plan is nearly full',
        about: 'They wait until your Claude plan has room again, so that the rest is yours to use.',
        commands: [],
    },
    day_full: {
        text: 'Daily limit reached',
        about: 'New pull requests are skipped until midnight, or until you raise the limit.',
        commands: [],
    },
    busy: { text: 'Another review is running', about: 'They run one at a time, and start when it is over.', commands: [] },
    store_full: {
        text: 'No room for more reports',
        about: 'They have used their share of the reviews this machine keeps. REVIEW on a session still works.',
        commands: [],
    },
    failing: {
        text: 'The last reviews failed',
        about: 'They were sent and brought no report, so no more are sent. Pause and run them again to try once more.',
        commands: [],
    },
};

/** `held` is null unless they are on and cannot start one. Pausing is the operator's own, and holds nothing. */
export interface AutoState {
    word: 'RUNNING' | 'PAUSED' | 'WAITING';
    held: Held | null;
}

/** RUNNING is said only of ones that would start. One under way is no hold, and neither is another's while none waits for it. */
export function auto_state({ on, needs, waits, now, waiting }: Pick<ReviewAuto, 'on' | 'needs' | 'waits' | 'now' | 'waiting'>): AutoState {
    if (!on) return { word: 'PAUSED', held: null };
    if (needs.length) {
        const text = `Needs ${needs_text(needs)}`;
        return { word: 'WAITING', held: { text, about: `${text}, which is off.`, commands: [] } };
    }
    if (waits === null || (waits === 'busy' && (now !== null || waiting === 0))) return { word: 'RUNNING', held: null };
    return { word: 'WAITING', held: HELD_WORDS[waits] };
}

// ── what they used ───────────────────────────────────────────────────────────

/** `38s`, `8m 12s`, `1h 5m`. */
export function duration_text(ms: number): string {
    const seconds = Math.max(0, Math.round(ms / 1000));
    const [minutes, hours] = [Math.floor(seconds / 60), Math.floor(seconds / 3600)];
    if (hours) return `${hours}h ${minutes % 60}m`;
    return minutes ? `${minutes}m ${seconds % 60}s` : `${seconds}s`;
}

/** `950`, `4.8k`, `412k`, `1.2M`. */
export function count_text(count: number): string {
    // 999,500 already rounds up to a million.
    const [unit, mark] = count >= 999_500 ? [1_000_000, 'M'] : count >= 1000 ? [1000, 'k'] : [1, ''];
    const part = count / unit;
    return `${part < 9.95 && unit > 1 ? Number(part.toFixed(1)) : Math.round(part)}${mark}`;
}

/** The day's price at list price, with what is not known of it. */
export function price_text({ list_usd, unknown }: Pick<ReviewAutoDay, 'list_usd' | 'unknown'>): string {
    if (list_usd === null) return unknown ? 'price unknown' : 'price not in yet';
    return `${unknown ? 'at least ' : ''}${usd(list_usd)}`;
}

/** Why a day's numbers are short of the whole, or null when they are not. */
export function unknown_text({ unknown }: Pick<ReviewAutoDay, 'unknown'>): string | null {
    return unknown ? `${plural(unknown, 'review')} did not say what ${unknown === 1 ? 'it' : 'they'} used.` : null;
}

const WEEKDAY = new Intl.DateTimeFormat('en-US', { weekday: 'short', timeZone: 'UTC' });

/** One day as the charts draw it. `share` is its part of the busiest day, 0 to 1. */
export interface DayBar {
    day: string;
    name: string;
    reviews: number;
    bugs: number;
    today: boolean;
    share: number;
    /** The day in one sentence: what a pointer and a screen reader are given. */
    about: string;
}

export function day_bars(days: readonly ReviewAutoDay[]): DayBar[] {
    const most = Math.max(1, ...days.map(({ reviews }) => reviews));
    return days.map((day, index) => {
        const { reviews, bugs, input_tokens, output_tokens, duration_ms } = day;
        const today = index === days.length - 1;
        const name = today ? 'Today' : WEEKDAY.format(new Date(`${day.day}T00:00:00Z`));
        const used = `${plural(bugs, 'bug')}, ${duration_text(duration_ms)}, ${count_text(input_tokens)} tokens in, ${count_text(output_tokens)} out, ${price_text(day)}`;
        const about = `${name}: ${plural(reviews, 'review')}${reviews ? `, ${used}` : ''}`;
        return { day: day.day, name, reviews, bugs, today, share: reviews / most, about };
    });
}

// ── a pull request that got none ─────────────────────────────────────────────

export const SKIP_WORDS: Readonly<Record<ReviewAutoSkip, { text: string; about: string }>> = {
    docs_only: { text: 'Only docs', about: 'It changes only docs and pictures.' },
    reviewed: { text: 'Already reviewed', about: 'This work already has a review, or its LEAD run has one planned.' },
    session_gone: { text: 'Session closed', about: 'Its session closed before its work could be read.' },
    unsupported: { text: 'Agent not supported', about: 'Reviews read Claude Code and Codex sessions, and another agent made it.' },
    no_evidence: { text: 'Could not read it', about: 'GitHub or the checkout did not give its changes.' },
    too_large: { text: 'Too large', about: 'It is too large for one review.' },
    too_old: { text: 'Waited too long', about: 'Its turn did not come within two hours, or you paused them while it waited.' },
    day_full: { text: 'Daily limit reached', about: 'The limit of that day was used up.' },
    closed: { text: 'Closed first', about: 'It was closed without merging before its turn came.' },
    gave_up: { text: 'Could not start', about: 'Each try ended before anything was sent.' },
};
