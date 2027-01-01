/**
 * The fix jobs of the findings page (`FixDesk.vue`), whatever each is about: when they are read, and how a press is sent. What a
 * job is, the routes and the refusals: owned by `schemas/src/fixes.ts` — see the notes there. What a row says of them:
 * `fix-rows.ts`. Which late answers are dropped, and how a press gets the decision secret: owned by `agent-rack/section-reads.ts`.
 *
 * WHAT IS ASKED. The counts and the newest page of jobs, every FIX_POLL_MS while the page is on screen. The rest of the jobs is
 * read once, and again when a count moved, after a press, or after FIX_EVERY_POLLS polls: an older job can move too. Until the
 * oldest was read `whole` is false, and nobody knows that a problem or a lesson has no job. A bridge from before the routes is
 * `missing`.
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
    fix_checks_reply_schema,
    fix_closed_reply_schema,
    fix_counts_reply_schema,
    fix_error_reply_schema,
    fix_finish_off_reply_schema,
    fix_finish_reply_schema,
    fix_limit_reply_schema,
    fix_page_reply_schema,
    fix_start_now_reply_schema,
    fix_start_reply_schema,
    fix_stop_queued_reply_schema,
    fix_stop_reply_schema,
    fix_suggest_reply_schema,
    fixes_query,
    type FixAction,
    type FixCounts,
    type FixJob,
    type FixOutcome,
    type FixPageReply,
    type FixStart,
    type FixStarted,
} from '@tldrack/schemas/fixes.ts';

import { readable_name } from '../agent-rack/findings-view.ts';
import { NO_PAGES, fold_head, type Pages } from '../agent-rack/paged-reads.ts';
import { create_section_reads, only, read_failure, read_to_end, settle_status, type Read } from '../agent-rack/section-reads.ts';
import type { PollerIoDeps } from '../agent-rack/plugin-poller.ts';
import type { BaseUrl } from '../agent-rack/worktree-client.ts';
import { can_take_back, type RepositoryChecks } from './fix-finish.ts';
import type { FixWords } from './fix-words.ts';
import { counted, one_line } from './problems-view.ts';

export const FIX_POLL_MS = 5_000;
/** How many of those go by before every job is read again: a minute. */
export const FIX_EVERY_POLLS = 12;
/** The bridge looks into the repositories for it. */
const SUGGEST_TIMEOUT_MS = 30_000;
/** The bridge asks GitHub for it. */
const CHECKS_TIMEOUT_MS = 30_000;
/** Sessions in one request to close: each takes tmux a moment, and a request has five seconds. */
export const CLOSE_AT_ONCE = 10;

/** Which press is out: one of these, the id of the job that is being stopped, or `finishing` or `starting_now` of the one that it is about. */
type FixActing = 'start' | 'limit' | 'stop_queued' | 'close' | 'finish_off' | FixJob['id'];
export const finishing = (id: FixJob['id']): FixActing => `finish ${id}`;
export const starting_now = (id: FixJob['id']): FixActing => `start_now ${id}`;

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

/** Where each subject would be fixed, as far as the bridge can tell, and every repository that a job can work in. */
export interface Suggested {
    repositories: readonly string[];
    by_id: ReadonlyMap<string, string>;
    /** A START may ask that its jobs finish by themselves. */
    can_finish: boolean;
}

export interface FixJobs {
    view: () => FixJobsView;
    /** Null: another press is out, or the page went away. */
    start: (press: FixStart) => Promise<Started | null>;
    /** What came of it; null when it was not sent. */
    stop: (job: FixJob) => Promise<FixJobsView['said']>;
    /** Have a queued job wait for no pull request. What came of it, as of a stop. */
    start_now: (job: FixJob) => Promise<FixJobsView['said']>;
    stop_queued: () => Promise<void>;
    /** Have a job finish by itself, or not. */
    finish: (job: FixJob, on: boolean) => Promise<void>;
    /** Take it away from every job. */
    finish_off: () => Promise<void>;
    set_limit: (limit: number) => Promise<void>;
    close_sessions: (jobs: readonly string[]) => Promise<void>;
    suggest: (ids: readonly string[]) => Promise<{ ok: true; suggested: Suggested } | { ok: false; error: string }>;
    /** Whether the pull requests of each repository get checks. No answer is one that GitHub cannot say. */
    checks: (repositories: readonly string[]) => Promise<RepositoryChecks>;
    /** Read everything now: the page was opened, or is come back to. */
    refresh: () => void;
    dispose: () => void;
}

export interface FixJobsDeps extends PollerIoDeps {
    base_url: BaseUrl;
    words: FixWords;
    on_change: () => void;
    visible: () => boolean;
}

const by_seq = ({ seq }: FixJob): number => seq;
const NO_ANSWER = 'No answer. It may have been carried out: look at what shows here before you press again.';

export function create_fix_jobs(deps: FixJobsDeps): FixJobs {
    const { words } = deps;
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
        // It is drawn only while the switch is on: owned by the tab that hosts it.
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

    /** The jobs to the oldest: all of them again, or else the newest page and whatever was never reached. */
    const read_jobs = (all: boolean): Promise<{ pages: Pages<FixJob>; result: Read<FixPageReply> }> =>
        read_to_end(all ? NO_PAGES : pages, read_page, ({ jobs, next_before }) => ({ items: jobs, next_before }), by_seq, reads.may_ask);

    async function poll(): Promise<void> {
        if (!reads.may_ask() || reads.is_out('jobs')) return;
        polls += 1;
        const all = due || polls >= FIX_EVERY_POLLS;
        due = false;
        let used = false;
        await reads.ask_quiet(
            'jobs',
            () => Promise.all([reads.read(FIXES_COUNTS_ROUTE, '', fix_counts_reply_schema), read_jobs(all)]),
            ([counted_now, { pages: read, result }]) => {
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
    async function tell<T>(
        what: FixActing,
        action: FixAction,
        schema: z.ZodType<T>,
        words: (reply: T) => string
    ): Promise<FixJobsView['said']> {
        const answer = await press(what, async () => {
            const answer = await post(action, schema);
            if (answer?.kind === 'ok') said = { ok: true, text: words(answer.reply) };
            else if (answer) said = { ok: false, text: answer.kind === 'lost' ? answer.error : `Nothing was done: ${answer.error}` };
            return answer;
        });
        return answer && said;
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
                if (state === 'ready') return `Set aside. Its pull request stays as it is on GitHub, and ${words.go} can be pressed again.`;
                return job.session === null
                    ? 'Stopped before it was started.'
                    : `Stopped. The session ${readable_name(job.session.name)} stays open, and is told to do no more for it.`;
            }),
        start_now: ({ id }) =>
            tell(starting_now(id), { action: 'start_now', job: id }, fix_start_now_reply_schema, ({ job }) => {
                show([job]);
                if (job.state !== 'queued') return 'It had started already.';
                return 'It waits for no pull request any more, and starts when its turn comes.';
            }),
        stop_queued: async () => {
            await tell(
                'stop_queued',
                { action: 'stop_queued' },
                fix_stop_queued_reply_schema,
                ({ stopped }) => `Stopped ${counted(stopped, 'queued job')}. What is at work goes on.`
            );
        },
        finish: async ({ id }, on) => {
            await tell(finishing(id), { action: 'finish', job: id, on }, fix_finish_reply_schema, ({ job }) => {
                show([job]);
                return on
                    ? 'Auto-merge requested. The rack will show any blockers on this row.'
                    : 'Taken back. Its pull request is yours to merge.';
            });
        },
        finish_off: async () => {
            await tell('finish_off', { action: 'finish_off' }, fix_finish_off_reply_schema, ({ off, left }) => {
                show(pages.items.filter((job) => can_take_back(job) && !left.includes(job.id)).map((job) => ({ ...job, finish: null })));
                const sent = left.length ? ` The merge of ${counted(left.length, 'other')} was sent already.` : '';
                return `Taken back from ${counted(off, words.job)}. What they open is yours to merge.${sent}`;
            });
        },
        set_limit: async (limit) => {
            await tell('limit', { action: 'limit', limit }, fix_limit_reply_schema, (reply) => {
                if (counts) counts = { ...counts, limit: reply.limit };
                return `At most ${reply.limit} at once from now on. What is at work goes on.`;
            });
        },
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
            let can_finish = false;
            for (let at = 0; at < ids.length; at += FIX_SUBJECTS_MAX) {
                const suggest = ids.slice(at, at + FIX_SUBJECTS_MAX);
                const answer = only(
                    await reads.read(FIXES_ROUTE, fixes_query({ suggest }), fix_suggest_reply_schema, { timeout_ms: SUGGEST_TIMEOUT_MS }),
                    ({ suggested }) => suggested.length === suggest.length && suggested.every(({ subject }, i) => subject === suggest[i]),
                    `the bridge answered about other ${words.kind}s`
                );
                if (answer.kind !== 'ok') return { ok: false, error: answer.kind === 'missing' ? 'this bridge cannot tell' : answer.error };
                ({ repositories } = answer.reply);
                can_finish = answer.reply.finish === true;
                for (const { subject, repository } of answer.reply.suggested) if (repository !== null) by_id.set(subject, repository);
            }
            return { ok: true, suggested: { repositories, by_id, can_finish } };
        },
        checks: async (repositories) => {
            const checks = [...repositories];
            const answer = only(
                await reads.read(FIXES_ROUTE, fixes_query({ checks }), fix_checks_reply_schema, { timeout_ms: CHECKS_TIMEOUT_MS }),
                ({ checks: said }) => said.length === checks.length && said.every(({ repository }, i) => repository === checks[i]),
                'the bridge answered about other repositories'
            );
            const said = answer.kind === 'ok' ? answer.reply.checks : checks.map((repository) => ({ repository, checks: null }));
            return new Map(said.map((one) => [one.repository, one.checks]));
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
    /** The subjects that have a new job. */
    queued: readonly string[];
    left: readonly { id: string; outcome: Exclude<FixOutcome, 'queued'> }[];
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
            else left.push({ id: subject, outcome });
        }
    }
    return { of, queued, left, stopped: null };
}

/** What came of START, in one line. `line_of`: a subject in one line. */
export function sent_text({ of, queued, left, stopped }: SentStarts, line_of: (id: string) => string, words: FixWords): string {
    const said = [`${queued.length} of ${counted(of, words.job)} queued.`];
    const named = left.map(({ id, outcome }) => `“${one_line(line_of(id), 80)}” (${words.left[outcome]})`);
    if (named.length) said.push(`Left ${named.length}: ${named.join(', ')}.`);
    if (stopped?.lost)
        said.push('The bridge did not answer, so the rest may be queued too. SEND AGAIN repeats the same press, and starts nothing twice.');
    else if (stopped) said.push(`Then it stopped: ${stopped.error.replace(/\.$/, '')}. SEND AGAIN goes on from there.`);
    return said.join(' ');
}

export { new_press } from '../utils/new-press.ts';
