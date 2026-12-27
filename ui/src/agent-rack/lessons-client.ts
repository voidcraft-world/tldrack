/**
 * LESSONS, for the findings page: how much waits for the operator while the section is folded, and the runs and lessons themselves
 * only while it is open. What a lesson is, the bounds, the routes and the refusals: owned by `schemas/src/lessons.ts` —
 * see the note there. This file decides when to ask, what a late answer is worth, and how a press is sent. The words
 * are `lessons-view.ts`, and a section needs those two files and no route.
 *
 * WHAT IS ASKED, AND WHEN. The switch (`lead_lessons`) and the page's visibility gate every request, as they do for
 * FINDINGS: owned by `switched-section.ts` — see the note there. Within them:
 *
 *   folded   the counts route and nothing else, every LESSONS_FOLDED_POLL_MS. No title and no lesson reaches the page.
 *   open     the counts, the lessons, the runs that wait or are being read, and the one lesson being read with its source and
 *            history, every LESSONS_OPEN_POLL_MS. Both lists are read on to the oldest, because the order they are drawn in and
 *            a press on all of them are about every one (`whole`). An older one moves too, so all are read
 *            again when a count moved, after a press, or after LESSONS_EVERY_POLLS polls. Runs that are over are a page at a
 *            time, and only once they are asked for (`runs`). A scope preview is asked once per press, never polled.
 *            So is the comparison of the two arms, and that read stores: owned by `bridge/tldrack/lessons/compare.py` —
 *            see WHO STORES there.
 *
 * What a count is when there is no number, which late answers are dropped, an older bridge, and how a press is sent: owned
 * by `section-reads.ts` — see the notes there. A preview and a comparison are the answers that outlive a poll: each is used
 * as long as it is still the one asked for. A bridge from before the comparison lacks that alone, so the rest goes on.
 *
 * THE CLOCK IS THE BRIDGE'S. Whether a kept lesson is expired is the bridge's answer, so a page is never refused, and
 * no row dropped, by this browser's clock.
 *
 * ONE PRESS IS OUT AT A TIME, and a second meanwhile does nothing. REFLECT ALL is one press: its runs go out one after
 * another, and it stops at the first answer that says the next would fare no better, so what it did not reach still
 * waits. No answer is `unknown`, never a success. Each outcome holds the action as it was sent, so what the operator
 * typed is still there beside the lesson as it stands. Every press ends in a reread.
 *
 * Every text here is whatever a model or a session wrote: draw it by interpolation, never as markup.
 *
 * Free of the DOM, like `devices-client.ts`: it runs under bare `node --test`.
 */
import { z } from 'zod';

import {
    LESSONS_ACTION_ROUTE,
    LESSONS_COMPARISON_ROUTE,
    LESSONS_COUNTS_ROUTE,
    LESSONS_FEATURE,
    LESSONS_PAGE_DEFAULT,
    LESSONS_PAGE_MAX,
    LESSONS_ROUTE,
    lesson_action_schema,
    lesson_comparison_query,
    lesson_comparison_reply_schema,
    lesson_comparison_request_schema,
    lesson_conflict_reply_schema,
    lesson_counts_reply_schema,
    lesson_decide_reply_schema,
    lesson_detail_reply_schema,
    lesson_error_reply_schema,
    lesson_id_schema,
    lesson_page_reply_schema,
    lesson_preview_reply_schema,
    lesson_reflect_reply_schema,
    lesson_reflect_schema,
    lesson_run_listed,
    lesson_runs_reply_schema,
    lesson_scope_schema,
    lessons_query,
    type LessonAction,
    type LessonAssignment,
    type LessonComparison,
    type LessonCounts,
    type LessonDetailReply,
    type LessonEntry,
    type LessonPreviewReply,
    type LessonReadRequestInput,
    type LessonRecord,
    type LessonRefusal,
    type LessonRun,
    type LessonRunsReply,
    type LessonScope,
    type LessonSource,
} from '@tldrack/schemas/lessons.ts';

import { NO_PAGES, fold_head, fold_tail, parse_command, type Pages } from './paged-reads.ts';
import {
    SECTION_COMMANDS,
    count_of,
    create_section_reads,
    error_text,
    has_older,
    only,
    read_failure,
    read_to_end,
    settle_status,
    type Read,
    type SectionCount,
} from './section-reads.ts';
import {
    create_switched_section,
    type SectionBrowser,
    type SectionBrowserDeps,
    type SectionOwner,
    type SectionOwnerDeps,
} from './switched-section.ts';

/** How often a folded, visible section rereads its counts. */
export const LESSONS_FOLDED_POLL_MS = 15_000;
/** How often an open, visible one rereads what it shows. */
export const LESSONS_OPEN_POLL_MS = 5_000;
/** Every lesson and every run that waits is read again after so many polls: about a minute. */
export const LESSONS_EVERY_POLLS = 12;
/** A preview tries a scope on every recent step of the repository, so it may take longer than a read of what is stored. */
const PREVIEW_TIMEOUT_MS = 10_000;
/** A comparison reads the record of every run that a compared step is in. */
const COMPARISON_TIMEOUT_MS = 15_000;

// ── what the section draws ───────────────────────────────────────────────────

export type LessonsCount = SectionCount<LessonCounts>;

/** Which past steps a scope fits. Without a `scope` it is the lesson's own. */
export type LessonsPreview = { scope?: LessonScope } & (
    { status: 'loading' } | { status: 'ready'; reply: LessonPreviewReply } | { status: 'failed'; error: string }
);

/** The lesson being read. `gone`: the store has no such id. `failed` keeps what was read before it. */
export interface LessonsDetail {
    id: string;
    status: 'loading' | 'ready' | 'gone' | 'failed';
    error?: string;
    /** From the page until its own read lands, so the row opens at once. */
    lesson: LessonRecord | null;
    /** What its run tried and the texts it cites. Null until its own read lands. */
    source: LessonSource | null;
    /** Newest first. */
    history: readonly LessonEntry[];
    more: boolean;
    more_loading: boolean;
    /** The newest steps that name it, and how many there are in all. Null until its own read lands. */
    steps: { assignments: readonly LessonAssignment[]; given: number; held_out: number } | null;
    preview: LessonsPreview | null;
}

/** Whether lessons helped, in one repository. `missing`: a bridge from before the route, and only this is missing. */
export interface LessonsComparison {
    /** The repository that was chosen. Absent: the bridge's own choice, which `report` names. */
    repository?: string;
    status: 'loading' | 'ready' | 'missing' | 'failed';
    error?: string;
    /** Those to choose from. Kept while another one is read. */
    repositories: readonly string[];
    /** Null until it was read, and when there is nothing to compare at all. */
    report: LessonComparison | null;
}

/** Every run that ended, those that are over included: a page at a time. */
export interface LessonsRuns {
    status: 'loading' | 'ready' | 'failed';
    error?: string;
    /** Newest first. */
    runs: readonly LessonRun[];
    /** Older ones were not read. */
    more: boolean;
    more_loading: boolean;
}

/** What an open section holds. `failed` keeps what was read before it. */
export interface LessonsList {
    /** `loading` until the lessons and the runs that wait were both read. */
    status: 'loading' | 'ready' | 'missing' | 'failed';
    error?: string;
    /** Newest first. */
    lessons: readonly LessonRecord[];
    /** The runs that wait or are being read, newest first. */
    waiting: readonly LessonRun[];
    /** The oldest of both was read, so none is missing. */
    whole: boolean;
    /** Steps that started with no assignment because storing it failed. */
    unassigned?: number;
    /** Null until it is asked for. */
    runs: LessonsRuns | null;
    detail: LessonsDetail | null;
    /** Null while it is folded, which asks nothing. */
    comparison: LessonsComparison | null;
}

/** What an action is about, as the bridge says it stands. */
export type LessonsCurrent = { kind: 'run'; run: LessonRun } | { kind: 'lesson'; lesson: LessonRecord };

/** What came of one action. `sent` is the action itself: the rev the operator read, and what they typed. */
export type LessonsOutcome = { sent: LessonAction } & (
    | { status: 'sending' }
    /** `replayed`: the run was being read already, so this press started nothing. */
    | { status: 'done'; current: LessonsCurrent; replayed: boolean }
    /** Someone moved it first. Nothing was stored: show this and ask again. */
    | { status: 'conflict'; error: string; current: LessonsCurrent }
    /** Refused, and nothing was stored. */
    | { status: 'refused'; code?: LessonRefusal; error: string }
    /** Sent, and no answer this page can read: it may have been stored. */
    | { status: 'unknown'; error: string }
);

/** The last press. `outcomes` is one per action sent so far; over with fewer than `total`, the rest were never sent. */
export interface LessonsPress {
    total: number;
    outcomes: readonly LessonsOutcome[];
}

export interface LessonsView {
    count: LessonsCount;
    /** Null while folded. */
    list: LessonsList | null;
    /** Null while folded, too. */
    press: LessonsPress | null;
    /** A press is out, so another does nothing. It stays true over a fold. */
    busy: boolean;
}

// ── what the section is told ─────────────────────────────────────────────────

const { run: run_field, if_rev: if_rev_field } = lesson_reflect_schema.shape;

/** One press. Explicit, never a toggle: a relayed press lands once. */
const lessons_command_schema = z.discriminatedUnion('do', [
    z.strictObject({ do: z.literal('open') }),
    /** Read the runs that are over too. */
    z.strictObject({ do: z.literal('runs') }),
    /** Read one lesson with its source and history. */
    z.strictObject({ do: z.literal('read'), id: lesson_id_schema }),
    /** Try the scope of the lesson being read, or this one in its place, on past steps. */
    z.strictObject({ do: z.literal('preview'), scope: lesson_scope_schema.optional() }),
    /** Open the comparison, or read it again, of this repository or of the bridge's own choice. */
    z.strictObject({ do: z.literal('compare'), repository: lesson_comparison_request_schema.shape.repo }),
    z.strictObject({ do: z.literal('uncompare') }),
    /** Reflect on one run, or decide about one lesson. A problem is pressed where it is drawn (`findings-page/problem-lesson.ts`). */
    z.strictObject({ do: z.literal('send'), action: lesson_action_schema.refine(({ action }) => action !== 'reflect_problem') }),
    z.strictObject({
        do: z.literal('reflect_all'),
        runs: z
            .array(z.strictObject({ run: run_field, if_rev: if_rev_field }))
            .min(1)
            .max(LESSONS_PAGE_MAX),
    }),
    /** Older runs. */
    z.strictObject({ do: z.literal('more') }),
    ...SECTION_COMMANDS,
]);
export type LessonsCommand = z.infer<typeof lessons_command_schema>;

/** The rack action's JSON value, re-validated on every hop; null for anything else. */
export function parse_lessons_command(value: unknown): LessonsCommand | null {
    return parse_command(value, lessons_command_schema);
}

// ── paging: owned by `paged-reads.ts` ────────────────────────────────────────

const by_seq = (lesson: LessonRecord): number => lesson.seq;
const by_rev = (entry: LessonEntry): number => entry.rev;
/** Runs are newest first by when they ended, then by id: text that sorts so, and ends in the id the next page is asked by. */
const by_end = ({ ended_at, run }: LessonRun): string => `${String(ended_at).padStart(16, '0')} ${run}`;
const run_at = (place: string): string => place.slice(place.indexOf(' ') + 1);

const OTHER_ANSWER = 'the bridge answered another question';

/** A page of runs. The schema holds the cursor to the page's last run. */
function runs_page({ runs, next_before_run }: LessonRunsReply): Pages<LessonRun, string> {
    const last = next_before_run === null ? undefined : runs.at(-1);
    return { items: runs, next_before: last === undefined ? null : by_end(last) };
}

// ── one action ───────────────────────────────────────────────────────────────

const UNKNOWN_ERROR = 'no answer: it may have been recorded, so look at what stands before pressing again';

/** `current` when it is what the action is about, else null. */
function about(
    action: LessonAction,
    reply: { run: LessonRun } | { lesson: LessonRecord } | { problem: unknown } | undefined
): LessonsCurrent | null {
    if (reply === undefined || 'problem' in reply || action.action === 'reflect_problem') return null;
    if ('run' in reply) return action.action === 'reflect' && reply.run.run === action.run ? { kind: 'run', run: reply.run } : null;
    return action.action !== 'reflect' && reply.lesson.id === action.id ? { kind: 'lesson', lesson: reply.lesson } : null;
}

/** What an answer to `sent` means. */
function read_outcome(sent: LessonAction, status: number, body: unknown): LessonsOutcome {
    if (status >= 200 && status < 300) {
        const reflected = sent.action === 'reflect' ? lesson_reflect_reply_schema.safeParse(body).data : undefined;
        const current = about(sent, reflected ?? lesson_decide_reply_schema.safeParse(body).data);
        return current === null
            ? { sent, status: 'unknown', error: UNKNOWN_ERROR }
            : { sent, status: 'done', current, replayed: reflected?.replayed ?? false };
    }
    if (status === 409) {
        const conflict = lesson_conflict_reply_schema.safeParse(body).data;
        const current = about(sent, conflict);
        if (conflict && current) return { sent, status: 'conflict', error: error_text(conflict.error), current };
    }
    return { sent, ...read_failure(lesson_error_reply_schema, status, body, UNKNOWN_ERROR) };
}

/** Whether the next run of REFLECT ALL may fare better: this answer was about its own run, not about the bridge. */
function goes_on(outcome: LessonsOutcome): boolean {
    if (outcome.status !== 'refused') return outcome.status !== 'unknown';
    return outcome.code === 'unknown_run' || outcome.code === 'bad_transition';
}

// ── the section ──────────────────────────────────────────────────────────────

type HeldDetail = Omit<LessonsDetail, 'history' | 'more' | 'more_loading'> & { history: Pages<LessonEntry> };
type HeldRuns = Pick<LessonsRuns, 'status' | 'error'> & { pages: Pages<LessonRun, string> };
type HeldList = Omit<LessonsList, 'lessons' | 'waiting' | 'runs' | 'detail'> & {
    lessons: Pages<LessonRecord>;
    waiting: Pages<LessonRun, string>;
    runs: HeldRuns | null;
    detail: HeldDetail | null;
};

/** What a list was read to, and how its last page went. */
type ReadPages<T, At extends number | string, Reply> = { pages: Pages<T, At>; result: Read<Reply> };

function create_lessons_browser(deps: SectionBrowserDeps): SectionBrowser<LessonsView, LessonsCommand> {
    const reads = create_section_reads({
        ...deps,
        refusals: lesson_error_reply_schema,
        pace: () => (list === null ? LESSONS_FOLDED_POLL_MS : LESSONS_OPEN_POLL_MS),
        poll: () => void poll(),
        // Not the revs alone: an attempt ends, and a lesson is seen again, at the same rev.
        signature: () => JSON.stringify([count, list]),
        forget,
        forget_count: () => {
            count = { status: 'loading' };
        },
    });

    let count: LessonsCount = { status: 'loading' };
    let list: HeldList | null = null;
    let press: LessonsPress | null = null;
    /** It outlives a fold, so reopening cannot send a second press beside the first. */
    let busy = false;
    /** Moves only when what was held is forgotten, so a press's outcomes survive another tab but not a fold. */
    let epoch = 0;
    /** One more for each reason to read both lists whole again, what it was when that was last done, and the polls since. */
    let moves = 0;
    let read_at = 0;
    let polls = 0;

    // ── reads ────────────────────────────────────────────────────────────────

    const read_lessons = <T>(request: LessonReadRequestInput, schema: z.ZodType<T>, timeout_ms?: number): Promise<Read<T>> =>
        reads.read(LESSONS_ROUTE, lessons_query(request), schema, { timeout_ms });

    /** The newest page of runs, or the one from before `before`: those that are listed as waiting, or all. */
    const read_runs = async (which: 'waiting' | 'all', limit: number, before?: string): Promise<Read<LessonRunsReply>> =>
        only(
            await read_lessons(
                { runs: which, limit, before_run: before === undefined ? undefined : run_at(before) },
                lesson_runs_reply_schema
            ),
            (reply) => which === 'all' || reply.runs.every(lesson_run_listed),
            OTHER_ANSWER
        );

    const read_all_lessons = (from: Pages<LessonRecord>, goes_on: () => boolean) =>
        read_to_end(
            from,
            (before) => read_lessons({ limit: LESSONS_PAGE_MAX, before }, lesson_page_reply_schema),
            ({ lessons, next_before }) => ({ items: lessons, next_before }),
            by_seq,
            goes_on
        );
    const read_waiting = (from: Pages<LessonRun, string>, goes_on: () => boolean) =>
        read_to_end(from, (before?: string) => read_runs('waiting', LESSONS_PAGE_MAX, before), runs_page, by_end, goes_on);

    /** As many runs as are held: owned by `findings-client.ts` `poll` — see the note there. */
    const read_held_runs = ({ pages }: HeldRuns): Promise<Read<LessonRunsReply>> =>
        read_runs('all', Math.min(Math.max(pages.items.length, LESSONS_PAGE_DEFAULT), LESSONS_PAGE_MAX));

    const read_detail = async (id: string, before?: number): Promise<Read<LessonDetailReply>> =>
        only(
            await read_lessons({ id, before }, lesson_detail_reply_schema),
            ({ lesson }) => lesson === null || lesson.id === id,
            OTHER_ANSWER
        );

    // ── folding answers in ───────────────────────────────────────────────────

    const open_list = (status: { status: LessonsList['status']; error?: string }): HeldList => ({
        ...status,
        lessons: NO_PAGES,
        waiting: NO_PAGES,
        whole: false,
        runs: null,
        detail: null,
        comparison: null,
    });

    /** The bridge has no lessons, or has them switched off: nothing held is true any more. */
    function settle_closed(results: readonly (Read<unknown> | null)[]): boolean {
        const closed = reads.closed(results);
        if (closed === null) return false;
        count = closed;
        list = list && open_list(closed);
        return true;
    }

    /** What was held past the point a full reading stopped at is old, and better than nothing. */
    const settle_pages = <T, At extends number | string>(
        held: Pages<T, At>,
        { pages, result }: ReadPages<T, At, unknown>,
        all: boolean,
        place: (item: T) => At
    ): Pages<T, At> => (all && result.kind !== 'ok' ? fold_head(held, pages, place) : pages);

    function settle_runs(held: HeldRuns, result: Read<LessonRunsReply>, fold: typeof fold_head): void {
        settle_status(held, result);
        if (result.kind === 'ok') held.pages = fold(held.pages, runs_page(result.reply), by_end);
    }

    function settle_detail(held: HeldDetail, result: Read<LessonDetailReply>, fold: typeof fold_head): void {
        settle_status(held, result);
        if (result.kind !== 'ok') return;
        const { lesson, source, history, next_before, assignments, given, held_out } = result.reply;
        held.lesson = lesson;
        held.source = source;
        held.steps = lesson && { assignments, given, held_out };
        held.history = lesson === null ? NO_PAGES : fold(held.history, { items: history, next_before }, by_rev);
        if (lesson === null) held.status = 'gone';
    }

    async function poll(): Promise<void> {
        const asked = list;
        const detail = asked?.detail ?? null;
        const runs = asked?.runs ?? null;
        const now = moves;
        const all = now !== read_at || polls + 1 >= LESSONS_EVERY_POLLS;
        const goes_on = (): boolean => list === asked && reads.may_ask();
        const get = () =>
            Promise.all([
                reads.read(LESSONS_COUNTS_ROUTE, '', lesson_counts_reply_schema),
                asked && read_all_lessons(all ? NO_PAGES : asked.lessons, goes_on),
                asked && read_waiting(all ? NO_PAGES : asked.waiting, goes_on),
                runs && read_held_runs(runs),
                detail && read_detail(detail.id),
            ]);
        await reads.ask_quiet('poll', get, ([counts, lessons, waiting, page, one]) => {
            if (settle_closed([counts, lessons && lessons.result, waiting && waiting.result, page, one])) return;
            const before = JSON.stringify(count);
            count = count_of(counts);
            if (JSON.stringify(count) !== before) moves += 1;
            if (asked && lessons && waiting) {
                const { result } = lessons;
                const ok = result.kind === 'ok' && waiting.result.kind === 'ok';
                settle_status(asked, result.kind === 'ok' ? waiting.result : result);
                asked.lessons = settle_pages(asked.lessons, lessons, all, by_seq);
                asked.waiting = settle_pages(asked.waiting, waiting, all, by_end);
                asked.whole = asked.lessons.next_before === null && asked.waiting.next_before === null && (ok || asked.whole);
                if (result.kind === 'ok') asked.unassigned = result.reply.unassigned;
                polls = all && ok ? 0 : polls + 1;
                if (all && ok) read_at = now;
            }
            if (runs && page && asked?.runs === runs) settle_runs(runs, page, fold_head);
            // `unread` may have put it away meanwhile.
            if (detail && one && asked?.detail === detail) settle_detail(detail, one, fold_head);
        });
    }

    /** The lesson that was just opened, without waiting for a poll. A list that is being read goes on. */
    async function open_detail(reading: HeldDetail): Promise<void> {
        await reads.ask_quiet(
            `read ${reading.id}`,
            () => read_detail(reading.id),
            (result) => {
                if (list?.detail === reading && !settle_closed([result])) settle_detail(reading, result, fold_head);
            }
        );
    }

    async function open_runs(): Promise<void> {
        if (list === null || list.runs !== null) return;
        const runs: HeldRuns = { status: 'loading', pages: NO_PAGES };
        list.runs = runs;
        await reads.ask_drawn(
            'runs',
            () => read_held_runs(runs),
            (result) => {
                if (list?.runs === runs && !settle_closed([result])) settle_runs(runs, result, fold_head);
            }
        );
    }

    async function more(): Promise<void> {
        const runs = list?.runs ?? null;
        if (runs === null || !has_older(runs, runs.pages)) return;
        const before = runs.pages.next_before ?? undefined;
        await reads.ask_drawn(
            'more',
            () => read_runs('all', LESSONS_PAGE_DEFAULT, before),
            (result) => {
                if (list?.runs === runs && !settle_closed([result])) settle_runs(runs, result, fold_tail);
            }
        );
    }

    async function more_history(): Promise<void> {
        const reading = list?.detail ?? null;
        if (reading === null || !has_older(reading, reading.history)) return;
        const get = () => read_detail(reading.id, reading.history.next_before ?? undefined);
        await reads.ask_drawn('history', get, (result) => {
            if (list?.detail === reading && !settle_closed([result])) settle_detail(reading, result, fold_tail);
        });
    }

    async function preview(scope: LessonScope | undefined): Promise<void> {
        const reading = list?.detail ?? null;
        if (!reads.may_ask() || reading === null) return;
        const asked = scope === undefined ? {} : { scope };
        const mine: LessonsPreview = { ...asked, status: 'loading' };
        reading.preview = mine;
        deps.on_change();
        const result = await read_lessons({ preview: reading.id, scope }, lesson_preview_reply_schema, PREVIEW_TIMEOUT_MS);
        // Another preview, another lesson, a fold and the switch each took it away.
        if (reads.is_disposed() || list?.detail !== reading || reading.preview !== mine) return;
        if (!settle_closed([result])) {
            if (result.kind === 'ok') reading.preview = { ...asked, status: 'ready', reply: result.reply };
            else if (result.kind === 'failed') reading.preview = { ...asked, status: 'failed', error: result.error };
        }
        deps.on_change();
    }

    async function compare(repository: string | undefined): Promise<void> {
        const before = list?.comparison;
        if (!reads.may_ask() || list === null) return;
        if (before?.status === 'loading' && before.repository === repository) return;
        const chosen = repository === undefined ? {} : { repository };
        const mine: LessonsComparison = { ...chosen, status: 'loading', repositories: before?.repositories ?? [], report: null };
        list.comparison = mine;
        deps.on_change();
        const result = only(
            await reads.read(LESSONS_COMPARISON_ROUTE, lesson_comparison_query({ repo: repository }), lesson_comparison_reply_schema, {
                timeout_ms: COMPARISON_TIMEOUT_MS,
            }),
            ({ report }) => repository === undefined || report === null || report.repository === repository,
            OTHER_ANSWER
        );
        // Another repository, a fold and the switch each took it away.
        if (reads.is_disposed() || list?.comparison !== mine) return;
        if (result.kind === 'ok') list.comparison = { ...mine, status: 'ready', ...result.reply };
        else if (result.kind === 'failed') list.comparison = { ...mine, status: 'failed', error: result.error };
        else if (result.kind === 'missing') list.comparison = { ...mine, status: 'missing' };
        else settle_closed([result]);
        deps.on_change();
    }

    // ── a press ──────────────────────────────────────────────────────────────

    /** Draw what an action brought back, without waiting for the reread. */
    function show(current: LessonsCurrent): void {
        if (list === null) return;
        const { lessons, waiting, runs, detail } = list;
        if (current.kind === 'run') {
            const { run } = current;
            const newer = (items: readonly LessonRun[]): LessonRun[] => items.map((held) => (held.run === run.run ? run : held));
            list.waiting = { ...waiting, items: newer(waiting.items).filter(lesson_run_listed) };
            if (runs) runs.pages = { ...runs.pages, items: newer(runs.pages.items) };
            return;
        }
        const { lesson } = current;
        list.lessons = { ...lessons, items: lessons.items.map((held) => (held.id === lesson.id ? lesson : held)) };
        if (detail?.id === lesson.id) detail.lesson = lesson;
    }

    async function send(actions: readonly LessonAction[]): Promise<void> {
        // A folded section shows nothing to decide about, and its outcome would bring text to the page.
        if (busy || list === null || !reads.may_ask()) return;
        const mine = epoch;
        const settled: LessonsOutcome[] = [];
        const say = (outcomes: readonly LessonsOutcome[]): void => {
            if (mine === epoch) press = { total: actions.length, outcomes };
        };
        busy = true;
        for (const action of actions) {
            say([...settled, { sent: action, status: 'sending' }]);
            deps.on_change();
            // One after another, so that a bridge that stops answering is asked once.
            const posted = await reads.post(LESSONS_ACTION_ROUTE, action);
            if (reads.is_disposed()) return;
            // Whatever came back, a read asked before it may be older than it.
            reads.drop();
            moves += 1;
            if (posted === null) break;
            const outcome: LessonsOutcome =
                'unsent' in posted
                    ? { sent: action, status: 'refused', error: posted.unsent }
                    : read_outcome(action, posted.status, posted.body);
            settled.push(outcome);
            say([...settled]);
            if (mine === epoch && 'current' in outcome) show(outcome.current);
            if (outcome.status === 'refused' && outcome.code === 'off') deps.on_failure();
            if (!goes_on(outcome)) break;
        }
        busy = false;
        reads.restart();
        deps.on_change();
    }

    // ── commands ─────────────────────────────────────────────────────────────

    /** Forget everything held and every answer still out. */
    function forget(): void {
        epoch += 1;
        list = null;
        press = null;
    }

    function act(command: LessonsCommand): void {
        if (reads.is_disposed()) return;
        switch (command.do) {
            case 'open':
                if (list !== null && list.status !== 'missing') return;
                list = open_list({ status: 'loading' });
                reads.restart();
                break;
            case 'fold':
                if (list === null) return;
                forget();
                reads.restart();
                break;
            case 'read': {
                if (list === null || list.detail?.id === command.id) return;
                const lesson = list.lessons.items.find(({ id }) => id === command.id) ?? null;
                list.detail = { id: command.id, status: 'loading', lesson, source: null, history: NO_PAGES, steps: null, preview: null };
                void open_detail(list.detail);
                break;
            }
            case 'unread':
                if (!list?.detail) return;
                list.detail = null;
                break;
            case 'uncompare':
                if (!list?.comparison) return;
                list.comparison = null;
                break;
            case 'clear':
                // One that is out says what it does until it is over.
                if (press === null || busy) return;
                press = null;
                break;
            // Each of these says itself what changed.
            case 'runs':
                return void open_runs();
            case 'more':
                return void more();
            case 'more_history':
                return void more_history();
            case 'preview':
                return void preview(command.scope);
            case 'compare':
                return void compare(command.repository);
            case 'send':
                return void send([command.action]);
            case 'reflect_all':
                return void send(command.runs.map((run) => ({ action: 'reflect', ...run })));
        }
        deps.on_change();
    }

    function list_view(held: HeldList): LessonsList {
        const { lessons, waiting, runs, detail, ...rest } = held;
        return {
            ...rest,
            lessons: lessons.items,
            waiting: waiting.items,
            runs: runs && {
                status: runs.status,
                ...(runs.error === undefined ? {} : { error: runs.error }),
                runs: runs.pages.items,
                more: has_older(runs, runs.pages),
                more_loading: reads.is_out('more'),
            },
            detail: detail && {
                ...detail,
                history: detail.history.items,
                more: has_older(detail, detail.history),
                more_loading: reads.is_out('history'),
            },
        };
    }

    return {
        view: () => ({ count, list: list && list_view(list), press, busy }),
        act,
        ...reads.controls,
    };
}

export type LessonsOwner = SectionOwner<LessonsView>;

/** The switch and the section together, started: owned by `switched-section.ts` — see the note there. */
export function create_lessons_owner(deps: SectionOwnerDeps): LessonsOwner {
    return create_switched_section(deps, { key: LESSONS_FEATURE, parse: parse_lessons_command, create_browser: create_lessons_browser });
}
