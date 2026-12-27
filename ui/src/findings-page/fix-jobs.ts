/**
 * The fix jobs of the findings page (`FixDesk.vue`): when they are read, and how a press is sent. What a job is, the routes and
 * the refusals: owned by `schemas/src/fixes.ts` — see the notes there. What a problem's row says of them: `fix-rows.ts`. Which
 * late answers are dropped, and how a press gets the decision secret: owned by `agent-rack/section-reads.ts`.
 *
 * WHAT IS ASKED. The counts and the newest page of jobs, every FIX_POLL_MS while the page is on screen. The rest of the jobs is
 * read once, and again when a count moved, after a press, or after FIX_EVERY_POLLS polls: an older job can move too. Until the
 * oldest was read `whole` is false, and nobody knows that a problem has no job. A bridge from before the routes is `missing`.
 *
 * ONE PRESS IS OUT AT A TIME. A second one meanwhile does nothing.
 *
 * A START IS NEVER REPEATED BY ITSELF. No answer means that the jobs may be there. The operator can send the same press again,
 * with the same id, which starts nothing twice (`send_starts`).
 *
 * A server error with no code says that tmux or the store did not answer, so nobody knows what became of the press.
 *
 * Free of the DOM: it runs under bare `node --test`.
 */
import type { z } from 'zod';

import {
    FIXES_ACTION_ROUTE,
    FIXES_COUNTS_ROUTE,
    FIXES_PAGE_MAX,
    FIXES_ROUTE,
    FIX_SUBJECTS_MAX,
    fix_closed_reply_schema,
    fix_counts_reply_schema,
    fix_error_reply_schema,
    fix_limit_reply_schema,
    fix_page_reply_schema,
    fix_start_reply_schema,
    fix_stop_queued_reply_schema,
    fix_stop_reply_schema,
    fix_suggest_reply_schema,
    fixes_query,
    type FixAction,
    type FixCounts,
    type FixJob,
    type FixPageReply,
    type FixStart,
    type FixStarted,
} from '@tldrack/schemas/fixes.ts';

import { NO_PAGES, fold_head, fold_tail, type Pages } from '../agent-rack/paged-reads.ts';
import { create_section_reads, only, read_failure, settle_status, type Read } from '../agent-rack/section-reads.ts';
import type { PollerIoDeps } from '../agent-rack/plugin-poller.ts';
import type { BaseUrl } from '../agent-rack/worktree-client.ts';
import { LEFT_WORDS } from './fix-rows.ts';
import { counted, one_line } from './problems-view.ts';

export const FIX_POLL_MS = 5_000;
/** How many of those go by before every job is read again: a minute. */
export const FIX_EVERY_POLLS = 12;
/** The bridge looks into the repositories for it. */
const SUGGEST_TIMEOUT_MS = 30_000;
/** Sessions in one request to close: each takes tmux a moment, and a request has five seconds. */
export const CLOSE_AT_ONCE = 10;

/** Which press is out: one of these, or the id of the job that is being stopped. */
type FixActing = 'start' | 'limit' | 'stop_queued' | 'close' | FixJob['id'];

export interface FixJobsView {
    status: 'loading' | 'ready' | 'missing' | 'failed';
    error?: string;
    /** Newest first. */
    jobs: readonly FixJob[];
    whole: boolean;
    /** Null while the bridge has not said. */
    counts: FixCounts | null;
    acting: FixActing | null;
    /** What came of the last press, but a start's. `ok` is false when it may not have been carried out. */
    said: { ok: boolean; text: string } | null;
}

/** What one start got back. `lost`: no answer, so it may have started. `refused`: nothing was started. */
export type Started = { kind: 'ok'; subjects: readonly FixStarted[] } | { kind: 'lost' | 'refused'; error: string };

/** Where each problem would be fixed, as far as the bridge can tell, and every repository that a job can work in. */
export interface Suggested {
    repositories: readonly string[];
    by_id: ReadonlyMap<string, string>;
}

export interface FixJobs {
    view: () => FixJobsView;
    /** Null: another press is out, or the page went away. */
    start: (press: FixStart) => Promise<Started | null>;
    stop: (job: FixJob) => Promise<void>;
    stop_queued: () => Promise<void>;
    set_limit: (limit: number) => Promise<void>;
    close_sessions: (jobs: readonly string[]) => Promise<void>;
    suggest: (ids: readonly string[]) => Promise<{ ok: true; suggested: Suggested } | { ok: false; error: string }>;
    /** Read everything now: the page was opened, or is come back to. */
    refresh: () => void;
    dispose: () => void;
}

export interface FixJobsDeps extends PollerIoDeps {
    base_url: BaseUrl;
    on_change: () => void;
    visible: () => boolean;
}

const by_seq = ({ seq }: FixJob): number => seq;
const NO_ANSWER = 'No answer. It may have been carried out: look at what shows here before you press again.';

export function create_fix_jobs(deps: FixJobsDeps): FixJobs {
    let status: FixJobsView['status'] = 'loading';
    let error: string | undefined;
    let pages: Pages<FixJob> = NO_PAGES;
    let whole = false;
    let counts: FixCounts | null = null;
    let acting: FixActing | null = null;
    let said: FixJobsView['said'] = null;
    /** Every job is to be read again, and the polls since they last were. */
    let due = true;
    let polls = 0;

    const reads = create_section_reads({
        ...deps,
        // The tab is drawn only while the switch is on.
        enabled: () => true,
        on_failure: () => {},
        refusals: fix_error_reply_schema,
        pace: () => FIX_POLL_MS,
        poll: () => void poll(),
        signature: () => JSON.stringify([status, error, whole, counts, pages]),
        forget,
        forget_count: () => {},
    });

    function forget(): void {
        pages = NO_PAGES;
        whole = false;
        counts = null;
    }

    const read_page = (before?: number): Promise<Read<FixPageReply>> =>
        reads.read(FIXES_ROUTE, fixes_query({ limit: FIXES_PAGE_MAX, before }), fix_page_reply_schema);

    /** Read the jobs to the oldest: all of them again, or else the newest page and whatever was never reached. */
    async function read_jobs(all: boolean): Promise<{ read: Pages<FixJob>; result: Read<FixPageReply> }> {
        let read: Pages<FixJob> = all ? NO_PAGES : pages;
        let result = await read_page();
        for (let fold: typeof fold_head = fold_head; result.kind === 'ok'; fold = fold_tail) {
            read = fold(read, { items: result.reply.jobs, next_before: result.reply.next_before }, by_seq);
            if (read.next_before === null || !reads.may_ask()) break;
            result = await read_page(read.next_before);
        }
        return { read, result };
    }

    async function poll(): Promise<void> {
        if (!reads.may_ask() || reads.is_out('jobs')) return;
        polls += 1;
        const all = due || polls >= FIX_EVERY_POLLS;
        due = false;
        let used = false;
        await reads.ask_quiet(
            'jobs',
            () => Promise.all([reads.read(FIXES_COUNTS_ROUTE, '', fix_counts_reply_schema), read_jobs(all)]),
            ([counted_now, { read, result }]) => {
                used = true;
                const closed = reads.closed([counted_now, result]);
                if (closed !== null) {
                    ({ status } = closed);
                    error = closed.status === 'failed' ? closed.error : undefined;
                    forget();
                    due = true;
                    return;
                }
                const held: { status: string; error?: string } = { status };
                settle_status(held, result.kind === 'ok' ? counted_now : result);
                status = held.status === 'ready' ? 'ready' : 'failed';
                ({ error } = held);
                const next = counted_now.kind === 'ok' ? counted_now.reply : null;
                if (!all && JSON.stringify(next) !== JSON.stringify(counts)) due = true;
                counts = next;
                const ok = result.kind === 'ok';
                // What was held past the point where a reading stopped is old, and better than nothing.
                pages = all && !ok ? fold_head(pages, read, by_seq) : read;
                whole = pages.next_before === null && (ok || whole);
                if (all) polls = 0;
                if (!ok) due = true;
            }
        );
        // An answer that came too late was not used.
        if (all && !used) due = true;
    }

    /** Draw the jobs that a press brought back, without waiting for the reread. */
    function show(brought: readonly FixJob[]): void {
        const by_id = new Map([...pages.items, ...brought].map((job) => [job.id, job]));
        pages = { ...pages, items: [...by_id.values()].sort((a, b) => b.seq - a.seq) };
    }

    type Answered<T> = { kind: 'ok'; reply: T } | { kind: 'lost' | 'refused'; error: string };

    /** One request of a press. Null: the page went away. */
    async function post<T>(action: FixAction, schema: z.ZodType<T>): Promise<Answered<T> | null> {
        const posted = await reads.post(FIXES_ACTION_ROUTE, action);
        if (posted === null || reads.is_disposed()) return null;
        if ('unsent' in posted) return { kind: 'refused', error: posted.unsent };
        const { status: code, body } = posted;
        const parsed = code === 200 ? schema.safeParse(body) : null;
        if (parsed?.success) return { kind: 'ok', reply: parsed.data };
        // A success that cannot be read is no refusal.
        const failure = read_failure(fix_error_reply_schema, code === 200 ? 0 : code, body, NO_ANSWER);
        return { kind: failure.status === 'unknown' ? 'lost' : 'refused', error: failure.error };
    }

    /** One press, drawn as out until its answer is in. Everything is read again after it. */
    async function press<T>(what: FixActing, send: () => Promise<T | null>): Promise<T | null> {
        if (acting !== null || !reads.may_ask()) return null;
        acting = what;
        said = null;
        deps.on_change();
        const answer = await send();
        acting = null;
        if (reads.is_disposed()) return null;
        due = true;
        reads.restart();
        deps.on_change();
        return answer;
    }

    /** A press that is one request, and what is said of its answer. */
    async function tell<T>(what: FixActing, action: FixAction, schema: z.ZodType<T>, words: (reply: T) => string): Promise<void> {
        await press(what, async () => {
            const answer = await post(action, schema);
            if (answer?.kind === 'ok') said = { ok: true, text: words(answer.reply) };
            else if (answer) said = { ok: false, text: answer.kind === 'lost' ? answer.error : `Nothing was done: ${answer.error}` };
            return answer;
        });
    }

    return {
        view: () => ({
            status,
            ...(error === undefined ? {} : { error }),
            jobs: pages.items,
            whole,
            counts,
            acting,
            said,
        }),
        start: (action) =>
            press('start', async (): Promise<Started | null> => {
                const answer = await post(action, fix_start_reply_schema);
                if (answer?.kind !== 'ok') return answer;
                const { subjects } = answer.reply;
                const answers =
                    subjects.length === action.subjects.length && subjects.every((one, i) => one.subject === action.subjects[i].id);
                if (!answers) return { kind: 'lost', error: NO_ANSWER };
                show(subjects.flatMap(({ job }) => job ?? []));
                return { kind: 'ok', subjects };
            }),
        stop: ({ id, state }) =>
            tell(id, { action: 'stop', job: id }, fix_stop_reply_schema, ({ job }) => {
                show([job]);
                if (state === 'ready') return 'Set aside. Its pull request stays as it is on GitHub, and FIX can be pressed again.';
                return job.session === null
                    ? 'Stopped before it was started.'
                    : `Stopped. The session ${job.session.name} stays open, and is told to do no more for it.`;
            }),
        stop_queued: () =>
            tell(
                'stop_queued',
                { action: 'stop_queued' },
                fix_stop_queued_reply_schema,
                ({ stopped }) => `Stopped ${counted(stopped, 'queued job')}. What is at work goes on.`
            ),
        set_limit: (limit) =>
            tell('limit', { action: 'limit', limit }, fix_limit_reply_schema, (reply) => {
                if (counts) counts = { ...counts, limit: reply.limit };
                return `At most ${reply.limit} at once from now on. What is at work goes on.`;
            }),
        close_sessions: async (jobs) => {
            await press('close', async () => {
                let closed = 0;
                let left = 0;
                for (let at = 0; at < jobs.length; at += CLOSE_AT_ONCE) {
                    const answer = await post(
                        { action: 'close_sessions', jobs: jobs.slice(at, at + CLOSE_AT_ONCE) },
                        fix_closed_reply_schema
                    );
                    if (answer?.kind !== 'ok') {
                        if (answer) said = { ok: false, text: `Closed ${counted(closed, 'session')}, then it stopped. ${answer.error}` };
                        return null;
                    }
                    closed += answer.reply.closed.length;
                    left += answer.reply.left.length;
                }
                said = {
                    ok: left === 0,
                    text: `Closed ${counted(closed, 'session')}.${left ? ` Left ${left} open: only an idle one is closed.` : ''}`,
                };
                return null;
            });
        },
        suggest: async (ids) => {
            const by_id = new Map<string, string>();
            let repositories: readonly string[] = [];
            for (let at = 0; at < ids.length; at += FIX_SUBJECTS_MAX) {
                const suggest = ids.slice(at, at + FIX_SUBJECTS_MAX);
                const answer = only(
                    await reads.read(FIXES_ROUTE, fixes_query({ suggest }), fix_suggest_reply_schema, { timeout_ms: SUGGEST_TIMEOUT_MS }),
                    ({ suggested }) => suggested.length === suggest.length && suggested.every(({ subject }, i) => subject === suggest[i]),
                    'the bridge answered about other problems'
                );
                if (answer.kind !== 'ok') return { ok: false, error: answer.kind === 'missing' ? 'this bridge cannot tell' : answer.error };
                ({ repositories } = answer.reply);
                for (const { subject, repository } of answer.reply.suggested) if (repository !== null) by_id.set(subject, repository);
            }
            return { ok: true, suggested: { repositories, by_id } };
        },
        refresh: () => {
            due = true;
            reads.restart();
        },
        dispose: reads.controls.dispose,
    };
}

// ── many starts from one press ───────────────────────────────────────────────

/** What came of START, so far. */
export interface SentStarts {
    of: number;
    /** The problems that have a new job. */
    queued: readonly string[];
    left: readonly { id: string; why: string }[];
    /** Where it stopped, and why. `rest` was not answered: when it is `lost`, the first of it may have started. */
    stopped: { lost: boolean; error: string; rest: readonly FixStart[] } | null;
}

export const NOT_SENT: SentStarts = { of: 0, queued: [], left: [], stopped: null };

const PAGE_GONE = 'Another press was out, or this page was hidden.';

/**
 * Send the starts one after another, on top of what came of those before them, and stop at the first that has no answer or is
 * refused. To go on after that, send `stopped.rest`: the same presses under the same ids.
 */
export async function send_starts(
    presses: readonly FixStart[],
    send: (press: FixStart) => Promise<Started | null>,
    before: SentStarts = NOT_SENT
): Promise<SentStarts> {
    const queued = [...before.queued];
    const left = [...before.left];
    const of = before.of || presses.reduce((sum, { subjects }) => sum + subjects.length, 0);
    for (const [at, press] of presses.entries()) {
        const answer = await send(press);
        if (answer?.kind !== 'ok') {
            const { lost, error } = answer ? { lost: answer.kind === 'lost', error: answer.error } : { lost: false, error: PAGE_GONE };
            return { of, queued, left, stopped: { lost, error, rest: presses.slice(at) } };
        }
        for (const { subject, outcome } of answer.subjects) {
            if (outcome === 'queued') queued.push(subject);
            else left.push({ id: subject, why: LEFT_WORDS[outcome] });
        }
    }
    return { of, queued, left, stopped: null };
}

/** What came of START, in one line. `line_of`: the start of a problem's report. */
export function sent_text({ of, queued, left, stopped }: SentStarts, line_of: (id: string) => string): string {
    const said = [`${queued.length} of ${counted(of, 'fix job')} queued.`];
    if (left.length) said.push(`Left ${left.length}: ${left.map(({ id, why }) => `“${one_line(line_of(id), 80)}” (${why})`).join(', ')}.`);
    if (stopped?.lost)
        said.push('The bridge did not answer, so the rest may be queued too. SEND AGAIN repeats the same press, and starts nothing twice.');
    else if (stopped) said.push(`Then it stopped: ${stopped.error.replace(/\.$/, '')}. SEND AGAIN goes on from there.`);
    return said.join(' ');
}

/** A press's id. A page over plain HTTP has no `randomUUID`. */
export const new_press = (): string =>
    Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, '0')).join('');
