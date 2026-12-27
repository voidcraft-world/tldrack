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
 *   open     the counts, the newest page (the runs or the lessons of the tab that is shown), and the one lesson being read with
 *            its source and history, every LESSONS_OPEN_POLL_MS. Lessons are read on to the oldest, because the order they are
 *            drawn in and a press on all of them are about every one (`whole`). An older one moves too, so all are read
 *            again when a count moved, after a press, or after LESSONS_EVERY_POLLS polls. A scope preview is asked once per press, never polled.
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
    LESSON_PAGE_STATES,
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
    type LessonPageReply,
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
/** Every lesson of the tab is read again after so many polls: about a minute. */
export const LESSONS_EVERY_POLLS = 12;
/** A preview tries a scope on every recent step of the repository, so it may take longer than a read of what is stored. */
const PREVIEW_TIMEOUT_MS = 10_000;
/** A comparison reads the record of every run that a compared step is in. */
const COMPARISON_TIMEOUT_MS = 15_000;

// ── what the section draws ───────────────────────────────────────────────────

export type LessonsCount = SectionCount<LessonCounts>;

/** `waiting` and `runs` are runs: those that wait, or all. `lessons` is every lesson, and the rest are one standing each, or `applied`. */
export const LESSONS_TABS = ['waiting', 'runs', 'lessons', ...LESSON_PAGE_STATES] as const;
export type LessonsTab = (typeof LESSONS_TABS)[number];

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

/** What an open section holds. `failed` keeps what was read before it. */
export interface LessonsList {
    tab: LessonsTab;
    status: 'loading' | 'ready' | 'missing' | 'failed';
    error?: string;
    /** Newest first. Empty on a tab of lessons, as `lessons` is on a tab of runs. */
    runs: readonly LessonRun[];
    lessons: readonly LessonRecord[];
    /** On a tab of lessons: the oldest was read, so none is missing. */
    whole: boolean;
    /** Steps that started with no assignment because storing it failed. Only on a tab of lessons that was read. */
    unassigned?: number;
    /** Older runs were not read. Lessons are read to the oldest without a press. */
    more: boolean;
    more_loading: boolean;
    detail: LessonsDetail | null;
    /** Null while it is folded, which asks nothing. Another tab leaves it. */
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
    /** Open, or show another tab. */
    z.strictObject({ do: z.literal('open'), tab: z.enum(LESSONS_TABS) }),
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
    /** Older rows. */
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

type RunsTab = 'waiting' | 'runs';
const is_runs_tab = (tab: LessonsTab): tab is RunsTab => tab === 'waiting' || tab === 'runs';

/** Whether a tab may hold this lesson. By its date, `kept` and `expired` differ on the bridge's clock alone (file header). */
function tab_holds(tab: LessonsTab, { state, applied }: LessonRecord): boolean {
    if (tab === 'applied') return Boolean(applied);
    return tab === 'lessons' || state === (tab === 'expired' ? 'kept' : tab);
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
type HeldList = Omit<LessonsList, 'runs' | 'lessons' | 'more' | 'more_loading' | 'detail'> & {
    runs: Pages<LessonRun, string>;
    lessons: Pages<LessonRecord>;
    detail: HeldDetail | null;
};

/** What one poll read of a tab: a page of runs, or the lessons to the oldest. */
type TabRead = { runs: Read<LessonRunsReply> } | { lessons: Pages<LessonRecord>; last: Read<LessonPageReply>; all: boolean };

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
    /** Every lesson of the tab is to be read again, and the polls since that was done. */
    let due = false;
    let polls = 0;

    // ── reads ────────────────────────────────────────────────────────────────

    const read_lessons = <T>(request: LessonReadRequestInput, schema: z.ZodType<T>, timeout_ms?: number): Promise<Read<T>> =>
        reads.read(LESSONS_ROUTE, lessons_query(request), schema, { timeout_ms });

    /** The newest page of runs, or the one from before `before_run`. */
    const read_runs = async (tab: RunsTab, limit: number, before_run?: string): Promise<Read<LessonRunsReply>> =>
        only(
            await read_lessons({ runs: tab === 'waiting' ? 'waiting' : 'all', limit, before_run }, lesson_runs_reply_schema),
            (reply) => tab === 'runs' || reply.runs.every(lesson_run_listed),
            OTHER_ANSWER
        );

    async function read_lesson_page(tab: Exclude<LessonsTab, RunsTab>, before?: number): Promise<Read<LessonPageReply>> {
        const request = { state: tab === 'lessons' ? undefined : tab, limit: LESSONS_PAGE_MAX, before };
        const result = await read_lessons(request, lesson_page_reply_schema);
        // A bridge from before `applied` was a state refuses the question, and nothing else is wrong with it.
        if (tab === 'applied' && result.kind === 'failed' && result.code === 'invalid') return { kind: 'missing' };
        return only(result, (reply) => reply.lessons.every((lesson) => tab_holds(tab, lesson)), OTHER_ANSWER);
    }

    async function read_tab(asked: HeldList): Promise<TabRead> {
        const { tab, runs, lessons } = asked;
        if (is_runs_tab(tab)) {
            // As many as are held: owned by `findings-client.ts` `poll` — see the note there.
            const limit = Math.min(Math.max(runs.items.length, LESSONS_PAGE_DEFAULT), LESSONS_PAGE_MAX);
            return { runs: await read_runs(tab, limit) };
        }
        polls += 1;
        const all = due || polls >= LESSONS_EVERY_POLLS;
        // Put down before it is read, so that a count that moves meanwhile asks for another.
        due = false;
        const { pages, result } = await read_to_end(
            all ? NO_PAGES : lessons,
            (before) => read_lesson_page(tab, before),
            (reply) => ({ items: reply.lessons, next_before: reply.next_before }),
            by_seq,
            () => list === asked && reads.may_ask()
        );
        return { lessons: pages, last: result, all };
    }

    const read_detail = async (id: string, before?: number): Promise<Read<LessonDetailReply>> =>
        only(
            await read_lessons({ id, before }, lesson_detail_reply_schema),
            ({ lesson }) => lesson === null || lesson.id === id,
            OTHER_ANSWER
        );

    // ── folding answers in ───────────────────────────────────────────────────

    const open_list = (tab: LessonsTab, status: { status: LessonsList['status']; error?: string }): HeldList => ({
        tab,
        ...status,
        runs: NO_PAGES,
        lessons: NO_PAGES,
        whole: false,
        detail: null,
        comparison: null,
    });

    /** The bridge has no lessons, or has them switched off: nothing held is true any more. */
    function settle_closed(results: readonly (Read<unknown> | null)[]): boolean {
        const closed = reads.closed(results);
        if (closed === null) return false;
        count = closed;
        list = list && open_list(list.tab, closed);
        return true;
    }

    function settle_runs(held: HeldList, result: Read<LessonRunsReply>, fold: typeof fold_head): void {
        settle_status(held, result);
        if (result.kind !== 'ok') return;
        const { runs, next_before_run } = result.reply;
        // The schema holds the cursor to the page's last run.
        const last = next_before_run === null ? undefined : runs.at(-1);
        held.runs = fold(held.runs, { items: runs, next_before: last === undefined ? null : by_end(last) }, by_end);
    }

    function settle_lessons(held: HeldList, { lessons, last, all }: Extract<TabRead, { lessons: unknown }>): void {
        if (last.kind === 'missing') {
            held.status = 'missing';
            delete held.error;
            return;
        }
        settle_status(held, last);
        const ok = last.kind === 'ok';
        // What was held past the point a full reading stopped at is old, and better than nothing.
        held.lessons = all && !ok ? fold_head(held.lessons, lessons, by_seq) : lessons;
        held.whole = held.lessons.next_before === null && (ok || held.whole);
        if (ok) held.unassigned = last.reply.unassigned;
        if (all && ok) polls = 0;
        else if (all) due = true;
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
        const get = () =>
            Promise.all([
                reads.read(LESSONS_COUNTS_ROUTE, '', lesson_counts_reply_schema),
                asked && read_tab(asked),
                detail && read_detail(detail.id),
            ]);
        await reads.ask_quiet('poll', get, ([counts, tab, one]) => {
            const page = tab && ('runs' in tab ? tab.runs : tab.last);
            // A tab that this bridge does not know is missing alone.
            if (settle_closed([counts, asked?.tab === 'applied' && page?.kind === 'missing' ? null : page, one])) return;
            const before = JSON.stringify(count);
            count = count_of(counts);
            if (JSON.stringify(count) !== before) due = true;
            if (asked && tab) {
                if ('runs' in tab) settle_runs(asked, tab.runs, fold_head);
                else settle_lessons(asked, tab);
            }
            // `unread` may have put it away meanwhile.
            if (detail && one && asked?.detail === detail) settle_detail(detail, one, fold_head);
        });
    }

    async function more(): Promise<void> {
        const asked = list;
        if (asked === null || !is_runs_tab(asked.tab) || !has_older(asked, asked.runs)) return;
        const { tab, runs } = asked;
        const before = runs.next_before === null ? undefined : run_at(runs.next_before);
        await reads.ask_drawn(
            'more',
            () => read_runs(tab, LESSONS_PAGE_DEFAULT, before),
            (result) => {
                if (!settle_closed([result])) settle_runs(asked, result, fold_tail);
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
        const { tab, runs, lessons, detail } = list;
        if (current.kind === 'run') {
            const { run } = current;
            const items = runs.items.map((held) => (held.run === run.run ? run : held));
            list.runs = { ...runs, items: tab === 'waiting' ? items.filter(lesson_run_listed) : items };
            return;
        }
        const { lesson } = current;
        // An expired lesson whose date moved is not expired any more.
        const moved = lessons.items.some((held) => held.id === lesson.id && held.expires_at !== lesson.expires_at);
        const leaves = !tab_holds(tab, lesson) || (tab === 'expired' && moved);
        const items = lessons.items.flatMap((held) => (held.id !== lesson.id ? [held] : leaves ? [] : [lesson]));
        list.lessons = { ...lessons, items };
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
            due = true;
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
                if (list !== null && list.status !== 'missing' && list.tab === command.tab) return;
                list = { ...open_list(command.tab, { status: 'loading' }), comparison: list?.comparison ?? null };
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
                reads.restart();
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
        const { runs, lessons, detail, ...rest } = held;
        return {
            ...rest,
            runs: runs.items,
            lessons: lessons.items,
            more: is_runs_tab(held.tab) && has_older(held, runs),
            more_loading: reads.is_out('more'),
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
