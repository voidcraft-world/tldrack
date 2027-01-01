/**
 * ADVERSARIAL REVIEW: a pull request of a session, its branch or its last finished turn, challenged by a reviewer that can only return a report. What a review is, the
 * bounds, the routes and the refusals: owned by `schemas/src/reviews.ts` — see the note there. This file decides when to
 * ask, what a late answer is worth, and how a press is sent.
 *
 * WHAT IS ASKED, AND WHEN. The page's visibility gates every request, and so does the operator's switch, which starts off:
 * the capability says `off`, and any other route refuses with it. Then nothing is drawn and nothing held, and only the
 * capability is asked, every REVIEWS_REST_POLL_MS, until it says something else. The same holds until it first answers: a
 * read that failed does not say that reviews are on. A review needs no Shared memory. Only its confirmed defects do, and
 * the report says which are not saved. While reviews are on:
 *
 *   folded   whether the bridge can review, and the newest page of statuses, every REVIEWS_REST_POLL_MS. A status holds
 *            ids, counts and times, so no review text reaches a folded page. The rack is always folded: it
 *            draws each row's newest status, and the findings page opens the rest (`findings-window.ts`).
 *   open     the offer for the one session asked about, its own reviews or everyone's, and the one report being read,
 *            every REVIEWS_OPEN_POLL_MS.
 *   running  the same, every REVIEWS_RUNNING_POLL_MS, while any review held is not over.
 *
 * AN OFFER IS PINNED. It is asked for by lineage, once, and stays as it was read until the operator asks again: a row
 * that takes the focus, a rename or a new turn moves nothing under the button. START sends back the very target that was
 * drawn, and only while it is still the one held. Work that moved is the bridge's 409, which brings the offer as it is
 * now; the operator presses again. Only "the turn is not over" is asked again by itself, while it offers nothing to press.
 * It can take the bridge REVIEWS_WORK_TIMEOUT_MS, so it is out on its own: the polls go on beside it, and one is out for a
 * session at a time.
 *
 * ONE PRESS, ONE REVIEW. One action is out at a time, and a target that already has a review is never started again:
 * the review it has is shown instead. A 403, which stored nothing, is sent again once with a fresh secret
 * (`decision-secret.ts` `with_decision_secret`). No answer means nobody knows whether it landed (`unknown`), and the reread
 * says; starting again is safe, since the bridge answers with the attempt that exists.
 *
 * A LATE ANSWER IS DROPPED, NEVER MERGED: `findings-client.ts` has the same rule — see the note there.
 *
 * A PAGE THAT IS OWED is not forgotten. MORE that is pressed while the list is not read yet, or while its last read failed, says that
 * it is reading, and its page is read after the next good read of the list. So is one whose answer came too late to be used.
 *
 * AN OLDER BRIDGE answers 404. Nothing is drawn, no other route is asked, and it is asked again when the page is come
 * back to.
 *
 * Every text here is whatever a model or a session wrote: draw it by interpolation, never as markup.
 *
 * Free of the DOM, like `devices-client.ts`: it runs under bare `node --test`.
 */
import { z } from 'zod';

import {
    REVIEWS_ACTION_ROUTE,
    REVIEWS_CAPABILITY_ROUTE,
    REVIEWS_OFFER_ROUTE,
    REVIEWS_PAGE_DEFAULT,
    REVIEWS_PAGE_MAX,
    REVIEWS_ROUTE,
    REVIEWS_STATUS_ROUTE,
    review_action_reply_schema,
    review_action_schema,
    review_capability_schema,
    review_conflict_reply_schema,
    review_detail_reply_schema,
    review_error_reply_schema,
    review_id_schema,
    review_offer_request_schema,
    review_offer_schema,
    review_page_reply_schema,
    review_same_target,
    review_status_reply_schema,
    review_unsaved,
    reviews_query,
    type ReviewAction,
    type ReviewCapability,
    type ReviewDetailReply,
    type ReviewErrorReply,
    type ReviewOffer,
    type ReviewPageReply,
    type ReviewRefusal,
    type ReviewReport,
    type ReviewStatus,
    type ReviewStatusReply,
    type ReviewTarget,
    type ReviewUnavailableReason,
} from '@tldrack/schemas/reviews.ts';

import { decision_secret_cache, with_decision_secret } from './decision-secret.ts';
import { post_with_secret } from './lead-client.ts';
import { watch_page_return } from './page-return.ts';
import { NO_PAGES, fold_head, fold_tail, parse_command, read_checked, type Pages } from './paged-reads.ts';
import { poller_io, type PollerIoDeps } from './plugin-poller.ts';
import type { BaseUrl } from './worktree-client.ts';

export const REVIEWS_REST_POLL_MS = 15_000;
export const REVIEWS_OPEN_POLL_MS = 5_000;
export const REVIEWS_RUNNING_POLL_MS = 2_000;
/** How long the bridge has for an offer and for an action. Both read whole transcripts and run git, seconds on a busy machine. */
export const REVIEWS_WORK_TIMEOUT_MS = 30_000;

/** An error sentence, as drawn. */
const ERROR_CHARS = 200;

// ── what the section draws ───────────────────────────────────────────────────

/** `missing`: a bridge from before the route. `failed` says nothing about whether it can review. */
export type ReviewsCapability =
    { status: 'loading' } | { status: 'ready'; capability: ReviewCapability } | { status: 'missing' } | { status: 'failed'; error: string };

/** One thing the operator can have reviewed: the whole turn, or a narrower part of it. */
export interface OfferedTarget {
    /** The pull requests stand first, in the bridge's order, then the branch; the rest are of the last turn. */
    target: ReviewTarget;
    /** Claims to check. Null for a narrower part: the bridge does not say. */
    tasks: number | null;
    /** What a narrower part holds and what it does not. Null for everything else. */
    includes: string | null;
    leaves_out: string | null;
    /** The newest review of exactly this. Not null: it is shown, and START is not offered. */
    latest: string | null;
    /** That review, once read. */
    review: ReviewStatus | null;
}

/** The one session asked about. `lineage` is its identity: a name is a label, and can be another session's tomorrow. */
export interface ReviewsSource {
    lineage: string;
    /** One more per press, so the page can tell a press from a poll. */
    asked: number;
    status: 'loading' | 'ready' | 'failed';
    error?: string;
    offer: ReviewOffer | null;
    targets: readonly OfferedTarget[];
}

interface ReviewsList {
    /** `failed` keeps what was read before it. */
    status: 'loading' | 'ready' | 'failed';
    error?: string;
    /** Newest first: the source's own, or everyone's when there is none. */
    reviews: readonly ReviewStatus[];
    /** There are older ones than those, also while a reread is out or failed. */
    more: boolean;
    /** MORE was pressed, and its page is not there yet. */
    more_loading: boolean;
}

/** The report being read. `gone`: the store has no such review. */
interface ReviewsReport {
    id: string;
    status: 'loading' | 'ready' | 'gone' | 'failed';
    error?: string;
    review: ReviewStatus | null;
    /** Null on a `ready` one: the review has none, or none yet. */
    report: ReviewReport | null;
}

/** The last action and what came of it. `target` is the review's id, or the lineage of a start. */
export type ReviewsOutcome = { action: ReviewAction['action']; target: string } & (
    | { status: 'sending' }
    /** `started`: this press made the attempt. False: it existed already. */
    | { status: 'done'; id: string; started: boolean }
    /** The work is not what was offered. Nothing was started; the offer is the current one. */
    | { status: 'conflict'; code: ReviewRefusal; error: string }
    /** Refused: nothing was stored and nothing was sent to a model. */
    | { status: 'refused'; code?: ReviewRefusal; reason?: ReviewUnavailableReason; error: string }
    /** Sent, and no answer this page can read. */
    | { status: 'unknown'; error: string }
);

export interface ReviewsPanel {
    source: ReviewsSource | null;
    list: ReviewsList;
    report: ReviewsReport | null;
}

export interface ReviewsView {
    capability: ReviewsCapability;
    /** The newest reviews of every session, newest first, folded or open: what a row and Inspect draw from. */
    recent: readonly ReviewStatus[];
    /** Null while folded. */
    panel: ReviewsPanel | null;
    outcome: ReviewsOutcome | null;
}

// ── what the section is told ─────────────────────────────────────────────────

/** One press. Explicit, never a toggle: a relayed press lands once. */
const reviews_command_schema = z.discriminatedUnion('do', [
    /** Ask what of one session can be reviewed, or with no lineage show every review. */
    z.strictObject({ do: z.literal('open'), lineage: review_offer_request_schema.shape.lineage.optional() }),
    /** Read one review with its report. */
    z.strictObject({ do: z.literal('read'), id: review_id_schema }),
    z.strictObject({ do: z.literal('unread') }),
    /** Older reviews. */
    z.strictObject({ do: z.literal('more') }),
    z.strictObject({ do: z.literal('fold') }),
    z.strictObject({ do: z.literal('send'), action: review_action_schema }),
]);
export type ReviewsCommand = z.infer<typeof reviews_command_schema>;

/** The rack action's JSON value, re-validated on every hop; null for anything else. */
export function parse_reviews_command(value: unknown): ReviewsCommand | null {
    return parse_command(value, reviews_command_schema);
}

// ── one read, one action ─────────────────────────────────────────────────────

type Read<T> = { kind: 'ok'; reply: T } | { kind: 'missing' } | { kind: 'off' } | { kind: 'failed'; error: string };

/** A refusal in the bridge's words, or its status when it gave none. */
function refusal(status: number, body: unknown): Pick<ReviewErrorReply, 'code' | 'reason' | 'error'> {
    const parsed = review_error_reply_schema.safeParse(body);
    const { code, reason, error = '' } = parsed.data ?? {};
    return { code, reason, error: (error.trim() || `the bridge answered ${status}`).slice(0, ERROR_CHARS) };
}

const review_is_over = (review: Pick<ReviewStatus, 'ended_at'>): boolean => review.ended_at !== null;

/** The lineage an offer is about; null when it offers nothing. */
function offer_lineage(offer: ReviewOffer): string | null {
    if (offer.pulls?.[0]) return offer.pulls[0].target.lineage;
    if (offer.state === 'none') return null;
    // The schema holds every choice to one turn.
    return (offer.state === 'ready' ? offer.target : offer.choices[0]?.target)?.lineage ?? null;
}

const UNKNOWN_ERROR = 'no answer from the bridge, so it may have gone through. Look at its reviews before you press again';

interface Settled {
    outcome: ReviewsOutcome;
    review?: ReviewStatus;
    offer?: ReviewOffer;
}

/** What an answer to `action` means. `about` is the work it was sent for, when that is known. Status 0 is no answer. */
function read_outcome(action: ReviewAction, about: ReviewTarget | null, status: number, body: unknown): Settled {
    const head = outcome_head(action);
    if (status >= 200 && status < 300) {
        const parsed = review_action_reply_schema.safeParse(body);
        if (parsed.success) {
            const { review, started } = parsed.data;
            const same_work = about === null || review_same_target(review.target, about);
            const same_review = action.action === 'start' || action.action === 'rerun' || review.id === action.id;
            if (same_work && same_review) return { outcome: { ...head, status: 'done', id: review.id, started }, review };
        }
        return { outcome: { ...head, status: 'unknown', error: UNKNOWN_ERROR } };
    }
    const conflict = status === 409 ? review_conflict_reply_schema.safeParse(body).data : undefined;
    if (conflict !== undefined) {
        const { code, error, offer } = conflict;
        return { outcome: { ...head, status: 'conflict', code, error: error.slice(0, ERROR_CHARS) }, offer };
    }
    const { code, reason, error } = refusal(status, body);
    // A refusal stores nothing. A server error that is not one of the route's own says nothing either way.
    if (status === 0 || (status >= 500 && code === undefined)) return { outcome: { ...head, status: 'unknown', error: UNKNOWN_ERROR } };
    return { outcome: { ...head, status: 'refused', ...(code ? { code } : {}), ...(reason ? { reason } : {}), error } };
}

function outcome_head(action: ReviewAction): Pick<ReviewsOutcome, 'action' | 'target'> {
    return { action: action.action, target: action.action === 'start' ? action.target.lineage : action.id };
}

// ── the owner ────────────────────────────────────────────────────────────────

export interface ReviewOwnerDeps extends PollerIoDeps {
    base_url: BaseUrl;
    on_change: () => void;
    /** The page is on screen. Absent: the document says (`document.hidden`). */
    visible?: () => boolean;
}

export interface ReviewOwner {
    /** Undefined until the bridge is known to have the routes, and while reviews are off: no control and no section. */
    view: () => ReviewsView | undefined;
    /** A press, as `parse_reviews_command` reads it; anything else does nothing. */
    act: (value: unknown) => void;
    dispose: () => void;
}

type HeldSource = Omit<ReviewsSource, 'targets'>;
interface HeldPanel {
    source: HeldSource | null;
    status: ReviewsList['status'];
    error?: string;
    pages: Pages<ReviewStatus>;
    /** The file header's A PAGE THAT IS OWED. */
    owes_more: boolean;
    report: Omit<ReviewsReport, 'review'> | null;
}

const by_seq = (review: ReviewStatus): number => review.seq;

export function create_review_owner(deps: ReviewOwnerDeps): ReviewOwner {
    const { do_fetch, start_timer, stop_timer } = poller_io(deps);
    const visible = deps.visible ?? (() => !document.hidden);

    let capability: ReviewsCapability = { status: 'loading' };
    /** The bridge answered one of the routes with something other than a 404. */
    let has_routes = false;
    /** Ask whether it can review on the next poll, although the last answer was yes. */
    let capability_due = true;
    /** Each review as last read, whichever read brought it. The lists below say only which and in what order. */
    const held = new Map<string, ReviewStatus>();
    /** Reviews an offer named that the store does not have. */
    const gone = new Set<string>();
    let recent: readonly ReviewStatus[] = [];
    let panel: HeldPanel | null = null;
    let outcome: ReviewsOutcome | null = null;
    let sending: ReviewsOutcome | null = null;
    let asked = 0;
    /** Owned by the file header's A LATE ANSWER IS DROPPED. */
    let generation = 0;
    /** The generation whose read is out, so a poll or a second press does not stack another. */
    let poll_out: number | null = null;
    let more_out: number | null = null;
    /** The session whose offer is out. Its answer is for this very pick, however many polls went by. */
    let offer_out: HeldSource | null = null;
    let timer: { handle: ReturnType<typeof setInterval>; ms: number } | null = null;
    let disposed = false;

    const may_ask = (): boolean => !disposed && visible();
    const is_current = (mine: number): boolean => mine === generation && may_ask();
    const as_held = (review: ReviewStatus): ReviewStatus => held.get(review.id) ?? review;

    function note(reviews: readonly ReviewStatus[]): void {
        for (const review of reviews) held.set(review.id, review);
    }

    // ── reads ────────────────────────────────────────────────────────────────

    async function read<T>(route: string, query: string, schema: z.ZodType<T>, timeout_ms?: number): Promise<Read<T>> {
        const answer = await read_checked(deps.base_url(query === '' ? route : `${route}?${query}`), schema, do_fetch, timeout_ms);
        if (answer.kind !== 'refused') return answer;
        const { reason, error } = refusal(answer.status, answer.body);
        return reason === 'off' ? { kind: 'off' } : { kind: 'failed', error };
    }

    /** An answer to another question than the one asked is no answer. */
    function only<T>(result: Read<T>, mine: (reply: T) => boolean): Read<T> {
        return result.kind !== 'ok' || mine(result.reply) ? result : { kind: 'failed', error: 'the bridge answered about other work' };
    }

    async function read_page(lineage: string | undefined, limit: number, before?: number): Promise<Read<ReviewPageReply>> {
        const result = await read(REVIEWS_ROUTE, reviews_query({ lineage, limit, before }), review_page_reply_schema);
        return only(result, ({ reviews }) => lineage === undefined || reviews.every(({ target }) => target.lineage === lineage));
    }

    async function read_offer(lineage: string): Promise<Read<ReviewOffer>> {
        const result = await read(REVIEWS_OFFER_ROUTE, reviews_query({ lineage }), review_offer_schema, REVIEWS_WORK_TIMEOUT_MS);
        return only(result, (offer) => (offer_lineage(offer) ?? lineage) === lineage);
    }

    async function read_status(id: string): Promise<Read<ReviewStatusReply>> {
        const result = await read(REVIEWS_STATUS_ROUTE, reviews_query({ id }), review_status_reply_schema);
        return only(result, ({ review }) => review === null || review.id === id);
    }

    async function read_detail(id: string): Promise<Read<ReviewDetailReply>> {
        const result = await read(REVIEWS_ROUTE, reviews_query({ id }), review_detail_reply_schema);
        return only(result, ({ review }) => review === null || review.id === id);
    }

    // ── when ─────────────────────────────────────────────────────────────────

    function pace(): number | null {
        if (disposed || capability.status === 'missing') return null;
        const shown = [...recent, ...(panel?.pages.items ?? [])].map(as_held);
        const reading = panel?.report ? held.get(panel.report.id) : undefined;
        if (reading) shown.push(reading);
        if (shown.some((review) => !review_is_over(review))) return REVIEWS_RUNNING_POLL_MS;
        return panel === null ? REVIEWS_REST_POLL_MS : REVIEWS_OPEN_POLL_MS;
    }

    function sync_timer(): void {
        const ms = pace();
        if (timer?.ms === ms) return;
        if (timer !== null) stop_timer(timer.handle);
        timer = ms === null ? null : { handle: start_timer(() => void poll(), ms), ms };
    }

    /** A new generation, asked at once. */
    function restart(): void {
        generation += 1;
        capability_due = true;
        if (disposed || capability.status === 'missing') capability = { status: 'loading' };
        sync_timer();
        void poll();
    }

    // ── folding answers in ───────────────────────────────────────────────────

    const is_off = (): boolean =>
        capability.status === 'ready' && capability.capability.state === 'unavailable' && capability.capability.reason === 'off';

    /** Reviews are off: forget every one held. The bridge keeps them. */
    function settle_off(): void {
        capability = { status: 'ready', capability: { state: 'unavailable', reason: 'off' } };
        panel = null;
        outcome = null;
        recent = [];
        held.clear();
        gone.clear();
    }

    /** True when the bridge has no such route, or has reviews switched off: nothing else is worth asking. */
    function settle_closed(results: readonly (Read<unknown> | null)[]): boolean {
        if (results.some((result) => result?.kind === 'missing')) {
            capability = { status: 'missing' };
            has_routes = false;
            return true;
        }
        if (!results.some((result) => result?.kind === 'off')) return false;
        settle_off();
        return true;
    }

    function settle_capability(result: Read<ReviewCapability>): void {
        if (result.kind === 'ok') {
            capability = { status: 'ready', capability: result.reply };
            capability_due = false;
        } else if (result.kind === 'failed' && !is_off()) {
            // Off stays off through a bridge that hiccups: a section must not appear because of one.
            capability = { status: 'failed', error: result.error };
        }
        // `failed` may be no answer at all, which says nothing about the routes.
        if (result.kind === 'ok') has_routes = true;
    }

    function settle_page(into: HeldPanel, result: Read<ReviewPageReply>, fold: typeof fold_head): void {
        if (result.kind === 'ok') {
            const { reviews, next_before } = result.reply;
            note(reviews);
            into.pages = fold(into.pages, { items: reviews, next_before }, by_seq);
            into.status = 'ready';
            into.error = undefined;
        } else if (result.kind === 'failed') {
            into.status = 'failed';
            into.error = result.error;
        }
    }

    function settle_offer(source: HeldSource, result: Read<ReviewOffer>): void {
        if (result.kind === 'ok') {
            source.offer = result.reply;
            source.status = 'ready';
            source.error = undefined;
        } else if (result.kind === 'failed') {
            source.status = 'failed';
            source.error = result.error;
        }
    }

    function settle_report(into: NonNullable<HeldPanel['report']>, result: Read<ReviewDetailReply | ReviewStatusReply>): void {
        if (result.kind === 'failed') {
            into.status = 'failed';
            into.error = result.error;
        } else if (result.kind === 'ok') {
            const { review } = result.reply;
            if (review !== null) note([review]);
            if ('report' in result.reply) into.report = result.reply.report;
            into.status = review === null ? 'gone' : 'ready';
            into.error = undefined;
        }
    }

    /** Asked until there is something to press, and then left alone: the file header's AN OFFER IS PINNED. */
    const wants_offer = ({ status, offer }: HeldSource): boolean =>
        status !== 'ready' || (offer?.state === 'none' && offer.reason === 'busy' && !offer.pulls);

    /** A stored report never changes, so it is read whole once; its status goes on moving. */
    function next_report_read({
        id,
        status,
        report,
    }: NonNullable<HeldPanel['report']>): Promise<Read<ReviewDetailReply | ReviewStatusReply>> {
        const expected = held.get(id)?.counts != null;
        return report === null && (status !== 'ready' || expected) ? read_detail(id) : read_status(id);
    }

    /** Reviews the offer names that no page brought: at most one per choice. */
    function unread_reviews(): string[] {
        return offered_targets().flatMap(({ latest, review }) => (latest !== null && review === null ? [latest] : []));
    }

    /** What a poll could change on screen. The time freshness was checked at is not one of those. */
    function signature(): string {
        const report = panel?.report;
        return JSON.stringify([
            capability,
            has_routes,
            recent.map(({ id }) => id),
            [...held.values()].map((review) => ({ ...review, freshness: { ...review.freshness, checked_at: 0 } })),
            [...gone],
            panel && [
                panel.source,
                panel.status,
                panel.error,
                panel.owes_more,
                panel.pages.next_before,
                panel.pages.items.map(({ id }) => id),
            ],
            report && [report.id, report.status, report.error, report.report !== null],
        ]);
    }

    async function poll(): Promise<void> {
        if (!may_ask() || poll_out === generation) return;
        const mine = generation;
        poll_out = mine;
        const before = signature();
        await poll_once(mine);
        if (poll_out === mine) poll_out = null;
        if (!is_current(mine)) return;
        void read_owed();
        sync_timer();
        if (signature() !== before) deps.on_change();
    }

    async function poll_once(mine: number): Promise<void> {
        // First and alone, so an older bridge is asked for one route it does not have and not for five.
        const can = capability.status === 'ready' ? capability.capability.state : null;
        if (capability_due || can !== 'available') {
            const result = await read(REVIEWS_CAPABILITY_ROUTE, '', review_capability_schema);
            if (!is_current(mine) || settle_closed([result])) return;
            settle_capability(result);
            if (is_off()) return settle_off();
            // No route has answered yet, so whether reviews are on is not known: the file header's WHAT IS ASKED, AND WHEN.
            if (!has_routes) return;
        }
        const now = panel;
        const { source = null, report = null } = now ?? {};
        // As many as are held, so a change shows in every row one page can carry.
        const limit = Math.min(Math.max(now?.pages.items.length ?? 0, REVIEWS_PAGE_DEFAULT), REVIEWS_PAGE_MAX);
        if (source && wants_offer(source)) void ask_offer(source);
        const [everyone, own, one] = await Promise.all([
            read_page(undefined, source === null ? limit : REVIEWS_PAGE_DEFAULT),
            source && read_page(source.lineage, limit),
            report && next_report_read(report),
        ]);
        if (!is_current(mine) || settle_closed([everyone, own, one])) return;
        if (everyone.kind === 'ok') {
            has_routes = true;
            note(everyone.reply.reviews);
            recent = everyone.reply.reviews.slice(0, REVIEWS_PAGE_DEFAULT);
        }
        if (now) settle_page(now, own ?? everyone, fold_head);
        if (report && one) settle_report(report, one);
        await read_named(mine);
    }

    /** The reviews an offer names that no page brought. */
    async function read_named(mine: number): Promise<void> {
        const unread = unread_reviews();
        const statuses = await Promise.all(unread.map(read_status));
        if (!is_current(mine) || settle_closed(statuses)) return;
        unread.forEach((id, i) => {
            const result = statuses[i];
            if (result?.kind !== 'ok') return;
            if (result.reply.review === null) gone.add(id);
            else note([result.reply.review]);
        });
    }

    async function ask_offer(source: HeldSource): Promise<void> {
        if (offer_out === source) return;
        offer_out = source;
        const result = await read_offer(source.lineage);
        if (offer_out === source) offer_out = null;
        if (!may_ask() || panel?.source !== source) return;
        const before = signature();
        if (!settle_closed([result])) settle_offer(source, result);
        sync_timer();
        if (signature() === before) return;
        deps.on_change();
        const drawn = signature();
        await read_named(generation);
        if (!disposed && signature() !== drawn) deps.on_change();
    }

    /** A list that was never read may have older ones. */
    const may_have_more = ({ status, pages }: HeldPanel): boolean =>
        pages.next_before !== null || (status !== 'ready' && !pages.items.length);

    function more(): void {
        if (!may_ask() || panel === null || panel.owes_more || !may_have_more(panel)) return;
        panel.owes_more = true;
        void read_owed();
        deps.on_change(); // MORE shows it is out
    }

    async function read_owed(): Promise<void> {
        const now = panel;
        if (!now?.owes_more || now.status !== 'ready' || more_out === generation) return;
        if (now.pages.next_before === null) {
            now.owes_more = false;
            return;
        }
        const mine = generation;
        more_out = mine;
        const result = await read_page(now.source?.lineage, REVIEWS_PAGE_DEFAULT, now.pages.next_before);
        if (more_out === mine) more_out = null;
        // Of an answer that is too late the page is still owed.
        if (is_current(mine)) {
            now.owes_more = false;
            if (!settle_closed([result])) settle_page(now, result, fold_tail);
        }
        sync_timer();
        if (!disposed) deps.on_change();
    }

    // ── presses ──────────────────────────────────────────────────────────────

    /** The offer's targets, each with the newest review of exactly that work. */
    function offered_targets(): OfferedTarget[] {
        const offer = panel?.source?.offer;
        if (!offer) return [];
        const whole = { includes: null, leaves_out: null };
        const pulls = (offer.pulls ?? []).map((pull) => ({ ...pull, ...whole }));
        const of_turn =
            offer.state === 'none'
                ? []
                : offer.state === 'ready'
                  ? [{ ...offer, ...whole }]
                  : offer.choices.map((choice) => ({ ...choice, tasks: null }));
        const of_branch = offer.state !== 'none' && offer.branch ? [{ ...offer.branch, ...whole }] : [];
        return [...pulls, ...of_branch, ...of_turn].map(({ target, tasks, includes, leaves_out, latest: named }) => {
            const known = [...held.values()].filter((review) => review_same_target(review.target, target));
            const newest = known.sort((a, b) => b.seq - a.seq)[0];
            const latest = newest?.id ?? (named !== null && gone.has(named) ? null : named);
            return { target, tasks, includes, leaves_out, latest, review: newest ?? null };
        });
    }

    /** The redundant half of what the page disables. The bridge checks all of it again. */
    function may_send(action: ReviewAction): boolean {
        const review = action.action === 'start' ? undefined : held.get(action.id);
        if (action.action === 'cancel') return review === undefined || !review_is_over(review);
        if (action.action === 'retry_save') return review === undefined || review_unsaved(review).length > 0;
        const can = capability.status === 'ready' ? capability.capability : null;
        if (can?.state !== 'available' || !can.models.includes(action.model)) return false;
        if (action.action === 'rerun') return review !== undefined && review_is_over(review);
        return offered_targets().some(({ target, latest }) => latest === null && review_same_target(target, action.target));
    }

    async function send(action: ReviewAction): Promise<void> {
        if (sending !== null || !may_ask() || !may_send(action)) return;
        const about = action.action === 'start' ? action.target : (held.get(action.id)?.target ?? null);
        sending = { ...outcome_head(action), status: 'sending' };
        outcome = null;
        deps.on_change();
        const sent = await with_decision_secret(
            decision_secret_cache(deps.base_url, do_fetch),
            // The secret was fetched first, and the rack may have gone away meanwhile.
            async (secret) =>
                disposed ? null : post_with_secret(deps.base_url(REVIEWS_ACTION_ROUTE), action, secret, do_fetch, REVIEWS_WORK_TIMEOUT_MS),
            (result) => result?.status === 403
        );
        sending = null;
        if (disposed) return;
        if (!sent.ok) outcome = { ...outcome_head(action), status: 'refused', error: sent.error };
        else if (sent.result !== null) settle_action(action, about, read_outcome(action, about, sent.result.status, sent.result.body));
        // Whatever came back, a read asked before it may be older than it.
        restart();
        deps.on_change();
    }

    function settle_action(action: ReviewAction, about: ReviewTarget | null, settled: Settled): void {
        const { review, offer } = settled;
        outcome = settled.outcome;
        if (outcome.status === 'refused' && outcome.reason === 'off') return settle_off();
        if (outcome.status === 'refused' && outcome.reason !== undefined) {
            capability = { status: 'ready', capability: { state: 'unavailable', reason: outcome.reason } };
        }
        if (review) {
            note([review]);
            if (!recent.some(({ id }) => id === review.id)) recent = [review, ...recent];
            // A rerun is another review: whoever was reading the old one follows the new one.
            if (action.action === 'rerun' && panel?.report?.id === action.id && review.id !== action.id) {
                panel.report = { id: review.id, status: 'loading', report: null };
            }
        }
        const source = panel?.source;
        if (offer && source && source.lineage === about?.lineage && (offer_lineage(offer) ?? source.lineage) === source.lineage) {
            settle_offer(source, { kind: 'ok', reply: offer });
        }
    }

    const open_panel = (source: HeldSource | null): HeldPanel => ({
        source,
        status: 'loading',
        pages: NO_PAGES,
        owes_more: false,
        report: null,
    });

    function act(command: ReviewsCommand): void {
        switch (command.do) {
            case 'open': {
                const { lineage } = command;
                const source = panel?.source ?? null;
                // Shown already, or a second press while the first is still being answered: nothing more to ask.
                const shown = panel !== null && panel.report === null && source?.lineage === lineage;
                if (shown && (source === null || source.status === 'loading')) return;
                if (lineage !== undefined) outcome = null;
                panel = open_panel(lineage === undefined ? null : { lineage, asked: ++asked, status: 'loading', offer: null });
                break;
            }
            case 'fold': {
                if (panel === null) return;
                panel = null;
                outcome = null;
                const kept = recent.map(as_held);
                held.clear();
                note(kept);
                gone.clear();
                break;
            }
            case 'read':
                if (panel?.report?.id === command.id) return;
                panel ??= open_panel(null);
                panel.report = { id: command.id, status: 'loading', report: null };
                outcome = null;
                break;
            case 'unread':
                if (!panel?.report) return;
                panel.report = null;
                outcome = null;
                break;
            case 'more':
                more();
                return;
            case 'send':
                void send(command.action);
                return;
        }
        restart();
        deps.on_change();
    }

    function panel_view({ source, status, error, pages, owes_more, report }: HeldPanel): ReviewsPanel {
        return {
            source: source && { ...source, targets: offered_targets() },
            list: {
                status,
                ...(error !== undefined ? { error } : {}),
                reviews: pages.items.map(as_held),
                more: pages.next_before !== null,
                more_loading: owes_more,
            },
            report: report && { ...report, review: held.get(report.id) ?? null },
        };
    }

    // Coming back reads at once: the other half of resting while hidden (`page-return.ts` owns why).
    const stop_return = watch_page_return((how) => {
        if (how === 'visible' && !disposed) restart();
    });
    restart();

    return {
        view: () =>
            !is_off() && (has_routes || panel !== null)
                ? { capability, recent: recent.map(as_held), panel: panel && panel_view(panel), outcome: sending ?? outcome }
                : undefined,
        act: (value) => {
            const command = parse_reviews_command(value);
            if (command !== null && !disposed) act(command);
        },
        dispose: () => {
            stop_return();
            disposed = true;
            panel = null;
            recent = [];
            held.clear();
            generation += 1;
            sync_timer();
        },
    };
}
