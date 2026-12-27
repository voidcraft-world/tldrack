/**
 * The rack's FINDINGS: how many bugs are waiting while the section is folded, and the findings themselves only while
 * it is open. What a finding is, the bounds, the routes and the refusals: owned by `schemas/src/findings.ts` — see the
 * note there. This file decides when to ask, what a late answer is worth, and how a decision is sent.
 *
 * WHAT IS ASKED, AND WHEN. The switch (`shared_memory`) and the page's visibility gate every request, as they do for
 * the MEMORY section: owned by `shared-memory-client.ts` — see the note there. Within them:
 *
 *   folded   the counts route and nothing else, every FINDINGS_FOLDED_POLL_MS. No finding's text reaches the page.
 *   open     the counts, the page of findings (of one lineage or one state, if asked), that lineage's own counts, and
 *            the one finding being read with its history, every FINDINGS_OPEN_POLL_MS.
 *
 * What a count is when there is no number, which late answers are dropped, an older bridge, and how a press is sent: owned
 * by `section-reads.ts` — see the notes there. Opening, folding, another filter, another finding, coming back to the page
 * and a settled action each start a new generation. Folding, switching off and disposing also forget every finding held.
 *
 *   every    open on every finding there is, for the FINDINGS tab of the findings page. A problem's findings may be far
 *            apart in the store, so the list is read to its end. That is one request per FINDINGS_PAGE_MAX findings, so it
 *            is read again only when a count moved, a press settled, the page was come back to, or FINDINGS_EVERY_POLLS
 *            polls went by. Between those a poll reads the newest page. `whole` is false until the oldest was reached: what
 *            could not be read is asked for again from where the reading stopped.
 *
 * One action is out at a time and a second press meanwhile does nothing. Grouping several is one link after another, and
 * the first that is not stored ends it. A conflict brings back what stands now for the operator to decide again. No answer
 * is `unknown`. Every outcome rereads at once.
 *
 * Every text here is whatever some session wrote: draw it by interpolation, never as markup.
 *
 * Free of the DOM, like `devices-client.ts`: it runs under bare `node --test`.
 */
import { z } from 'zod';

import {
    FINDINGS_ACTION_ROUTE,
    FINDINGS_COUNTS_ROUTE,
    FINDINGS_MATCH_ROUTE,
    FINDINGS_PAGE_DEFAULT,
    FINDINGS_PAGE_MAX,
    FINDINGS_ROUTE,
    FINDING_GROUP_MAX,
    finding_action_reply_schema,
    finding_action_schema,
    finding_conflict_reply_schema,
    finding_counts_reply_schema,
    finding_detail_reply_schema,
    finding_error_reply_schema,
    finding_id_schema,
    finding_link_action_schema,
    finding_match_reply_schema,
    finding_page_reply_schema,
    finding_page_request_schema,
    findings_query,
    type FindingAction,
    type FindingCounts,
    type FindingDetailReply,
    type FindingEntry,
    type FindingMatch,
    type FindingPageReply,
    type FindingRecord,
    type FindingRefusal,
    type FindingState,
} from '@tldrack/schemas/findings.ts';
import type { PlanProgress } from '@tldrack/schemas/plan.ts';
import type { MemoryRecord } from '@tldrack/schemas/shared-memory.ts';

import { NO_PAGES, fold_head, fold_tail, parse_command, type Pages } from './paged-reads.ts';
import {
    SECTION_COMMANDS,
    count_of,
    create_section_reads,
    error_text,
    has_older,
    only,
    read_failure,
    settle_status,
    type Read,
    type SectionCount,
} from './section-reads.ts';
import { SHARED_MEMORY_FEATURE } from './shared-memory-client.ts';
import {
    create_switched_section,
    type SectionBrowser,
    type SectionBrowserDeps,
    type SectionOwner,
    type SectionOwnerDeps,
} from './switched-section.ts';

/** How often a folded, visible section rereads its count. */
export const FINDINGS_FOLDED_POLL_MS = 15_000;
/** How often an open, visible one rereads what it shows. */
export const FINDINGS_OPEN_POLL_MS = 5_000;
/** How many of those go by before a list of every finding is read to its end again: a minute. */
export const FINDINGS_EVERY_POLLS = 12;

// ── what the section draws ───────────────────────────────────────────────────

export type FindingsCount = SectionCount<FindingCounts>;

/** The finding being read. `gone`: the store has no such id. `failed` keeps what was read before it. */
export interface FindingsDetail {
    id: string;
    status: 'loading' | 'ready' | 'gone' | 'failed';
    error?: string;
    /** From the page until its own read lands, so the row opens at once. */
    finding: FindingRecord | null;
    /** Newest first. */
    history: readonly FindingEntry[];
    more: boolean;
    more_loading: boolean;
    /** Its session's checklist. Null or absent is unknown (`schemas/src/findings.ts` owns why). */
    progress?: PlanProgress | null;
}

/** The known problems that one finding's text looks like, the closest first. `missing`: a bridge from before the route. */
export interface FindingsAlike {
    id: string;
    status: 'loading' | 'ready' | 'missing' | 'failed';
    matches: readonly FindingMatch[];
}

/** What an open section holds. `failed` keeps the findings read before it. */
export interface FindingsList {
    /** The filter this list was asked with; absent is every session, every state. */
    lineage?: string;
    state?: FindingState;
    /** Asked for every finding. Present only then: the reading reached the oldest one, so nothing is missing below. */
    whole?: boolean;
    /** Asked for with `match`, and null before. */
    alike?: FindingsAlike | null;
    status: 'loading' | 'ready' | 'missing' | 'failed';
    error?: string;
    /** The filtered session's own counts, in every state. Present only with a `lineage`. */
    lineage_count?: FindingsCount;
    /** The filtered session's checklist, as `FindingsDetail.progress`. */
    progress?: PlanProgress | null;
    /** Newest first. */
    findings: readonly FindingRecord[];
    more: boolean;
    more_loading: boolean;
    detail: FindingsDetail | null;
}

/** The last action and what came of it. `rev` is the one the operator read. */
export type FindingsOutcome = {
    action: FindingAction['action'];
    /** The finding's id, or the note's key for a promotion. */
    target: string;
    rev: number;
    /** Grouping several: how many are stored, of how many. The rest of the outcome is about the last one sent. */
    batch?: { done: number; of: number };
} & (
    | { status: 'sending' }
    | { status: 'done'; id: string; state: FindingState }
    /** Someone moved it first. Nothing was stored: show this and ask again. */
    | { status: 'finding_conflict'; error: string; current: FindingRecord }
    /** The problem is not the one that was read. Nothing was stored: this is all of it now, its head first. */
    | { status: 'group_conflict'; error: string; current: readonly FindingRecord[] }
    /** The note as it stands, or null when it is gone. */
    | { status: 'note_conflict'; error: string; current: MemoryRecord | null }
    /** Refused, and nothing was stored. */
    | { status: 'refused'; code?: FindingRefusal; error: string }
    /** Sent, and no answer this page can read: it may have been stored. */
    | { status: 'unknown'; error: string }
);

export interface FindingsView {
    /** The whole rack's counts, folded or open. */
    count: FindingsCount;
    /** Null while folded. */
    list: FindingsList | null;
    outcome: FindingsOutcome | null;
}

// ── what the section is told ─────────────────────────────────────────────────

const { lineage: lineage_filter, state: state_filter } = finding_page_request_schema.shape;

/** One press. Explicit, never a toggle: a relayed press lands once. */
const findings_command_schema = z.discriminatedUnion('do', [
    /** Open, or show another session or state. */
    z.strictObject({ do: z.literal('open'), lineage: lineage_filter, state: state_filter }),
    /** Open on every finding there is. */
    z.strictObject({ do: z.literal('every') }),
    /** Read one finding and its history. */
    z.strictObject({ do: z.literal('read'), id: finding_id_schema }),
    /** Promote, link or decide. */
    z.strictObject({ do: z.literal('send'), action: finding_action_schema }),
    /** Put findings under the head `under`, each at the rev that was read. */
    z.strictObject({
        do: z.literal('group'),
        under: finding_id_schema,
        findings: z
            .array(z.strictObject({ id: finding_link_action_schema.shape.id, if_rev: finding_link_action_schema.shape.if_rev }))
            .min(1)
            .max(FINDING_GROUP_MAX - 1),
    }),
    /** Ask which known problems a held finding looks like. It stores nothing. */
    z.strictObject({ do: z.literal('match'), id: finding_id_schema }),
    ...SECTION_COMMANDS,
]);
export type FindingsCommand = z.infer<typeof findings_command_schema>;

/** The rack action's JSON value, re-validated on every hop; null for anything else. */
export function parse_findings_command(value: unknown): FindingsCommand | null {
    return parse_command(value, findings_command_schema);
}

// ── paging: owned by `paged-reads.ts` ────────────────────────────────────────

const by_seq = (finding: FindingRecord): number => finding.seq;
const by_rev = (entry: FindingEntry): number => entry.rev;

// ── one action ───────────────────────────────────────────────────────────────

function outcome_head(action: FindingAction): Pick<FindingsOutcome, 'action' | 'target' | 'rev'> {
    return action.action === 'promote'
        ? { action: action.action, target: action.key, rev: action.rev }
        : { action: action.action, target: action.id, rev: action.if_rev };
}

const UNKNOWN_ERROR = 'no answer: it may have been recorded, so read the finding again before deciding';

/** What an answer to `action` means, and the findings it brought: `whole` when they are all of one problem, its head first. */
interface Answered {
    outcome: FindingsOutcome;
    brought: readonly FindingRecord[];
    whole?: boolean;
}

function read_outcome(action: FindingAction, status: number, body: unknown): Answered {
    const head = outcome_head(action);
    const is_target = (finding: FindingRecord): boolean => action.action === 'promote' || finding.id === action.id;
    const is_group = 'group' in action && action.group === true;
    if (status >= 200 && status < 300) {
        const parsed = finding_action_reply_schema.safeParse(body);
        // A group decision answers with the whole problem. One finding alone does not say what became of the others.
        if (parsed.success && is_target(parsed.data.finding) && is_group === (parsed.data.members !== undefined)) {
            const { finding, members = [] } = parsed.data;
            return {
                outcome: { ...head, status: 'done', id: finding.id, state: finding.state },
                brought: [finding, ...members],
                whole: is_group,
            };
        }
        return { outcome: { ...head, status: 'unknown', error: UNKNOWN_ERROR }, brought: [] };
    }
    if (status === 409) {
        const parsed = finding_conflict_reply_schema.safeParse(body);
        if (parsed.success) {
            const conflict = parsed.data;
            const error = error_text(conflict.error);
            if (conflict.code === 'stale_rev' && is_target(conflict.current)) {
                return { outcome: { ...head, status: 'finding_conflict', error, current: conflict.current }, brought: [conflict.current] };
            }
            if (conflict.code === 'stale_group' && is_group && conflict.current.some(is_target)) {
                return {
                    outcome: { ...head, status: 'group_conflict', error, current: conflict.current },
                    brought: conflict.current,
                    whole: true,
                };
            }
            if (conflict.code === 'stale_note' && action.action === 'promote') {
                return { outcome: { ...head, status: 'note_conflict', error, current: conflict.current }, brought: [] };
            }
        }
    }
    return { outcome: { ...head, ...read_failure(finding_error_reply_schema, status, body, UNKNOWN_ERROR) }, brought: [] };
}

// ── the section ──────────────────────────────────────────────────────────────

interface HeldDetail {
    id: string;
    status: FindingsDetail['status'];
    error?: string;
    finding: FindingRecord | null;
    history: Pages<FindingEntry>;
    progress?: PlanProgress | null;
}

interface HeldList {
    lineage?: string;
    state?: FindingState;
    status: FindingsList['status'];
    error?: string;
    lineage_count?: FindingsCount;
    progress?: PlanProgress | null;
    /** Asked for every finding: `FindingsList.whole`. */
    whole?: boolean;
    alike?: FindingsAlike | null;
    pages: Pages<FindingRecord>;
    detail: HeldDetail | null;
}

function create_findings_browser(deps: SectionBrowserDeps): SectionBrowser<FindingsView, FindingsCommand> {
    const reads = create_section_reads({
        ...deps,
        refusals: finding_error_reply_schema,
        pace: () => (list === null ? FINDINGS_FOLDED_POLL_MS : FINDINGS_OPEN_POLL_MS),
        poll: () => void poll(),
        signature,
        forget,
        forget_count: () => {
            count = { status: 'loading' };
        },
    });

    let count: FindingsCount = { status: 'loading' };
    let list: HeldList | null = null;
    let outcome: FindingsOutcome | null = null;
    /** The action out now. It outlives a fold, so reopening cannot send a second one beside it. */
    let sending: FindingsOutcome | null = null;
    /** Moves only when what was held is forgotten, so an action's outcome survives a new filter but not a fold. */
    let epoch = 0;
    /** Every finding is to be read to the end again, and the polls since it last was. */
    let due = true;
    let polls = 0;

    const read_counts = (lineage?: string): Promise<Read<FindingCounts>> =>
        reads.read(FINDINGS_COUNTS_ROUTE, findings_query({ lineage }), finding_counts_reply_schema);

    /** A page that holds a finding the filter excludes is another question's answer. */
    async function read_page({ lineage, state }: HeldList, limit: number, before?: number): Promise<Read<FindingPageReply>> {
        const result = await reads.read(FINDINGS_ROUTE, findings_query({ lineage, state, limit, before }), finding_page_reply_schema);
        const asked = (finding: FindingRecord): boolean =>
            (lineage === undefined || finding.source.lineage === lineage) && (state === undefined || finding.state === state);
        return only(result, ({ findings }) => findings.every(asked), 'the bridge sent findings this page did not ask for');
    }

    async function read_detail(id: string, before?: number): Promise<Read<FindingDetailReply>> {
        const result = await reads.read(FINDINGS_ROUTE, findings_query({ id, before }), finding_detail_reply_schema);
        return only(result, ({ finding }) => finding === null || finding.id === id, 'the bridge sent another finding');
    }

    /** What the bridge said instead of an answer, for the whole section. True when there is nothing left to fold in. */
    function settle_closed(results: readonly (Read<unknown> | null)[]): boolean {
        const closed = reads.closed(results);
        if (closed === null) return false;
        count = closed;
        if (list !== null) {
            const { lineage, state, whole } = list;
            list = {
                lineage,
                state,
                ...(whole !== undefined ? { whole: false, alike: null } : {}),
                ...closed,
                ...(lineage !== undefined ? { lineage_count: closed } : {}),
                pages: NO_PAGES,
                detail: null,
            };
        }
        return true;
    }

    function settle_page(held: HeldList, result: Read<FindingPageReply>, fold: typeof fold_head): void {
        settle_status(held, result);
        if (result.kind !== 'ok') return;
        held.pages = fold(held.pages, { items: result.reply.findings, next_before: result.reply.next_before }, by_seq);
        held.progress = result.reply.progress;
    }

    function settle_detail(held: HeldDetail, result: Read<FindingDetailReply>, fold: typeof fold_head): void {
        settle_status(held, result);
        if (result.kind !== 'ok') return;
        const { finding, history, next_before } = result.reply;
        held.finding = finding;
        held.history = finding === null ? NO_PAGES : fold(held.history, { items: history, next_before }, by_rev);
        held.progress = result.reply.progress;
        if (finding === null) held.status = 'gone';
    }

    /**
     * Read the findings to the oldest: all of them again, or else the newest page and whatever was never reached. It stops
     * at the first read that fails, and at one whose answer nobody waits for.
     */
    async function read_every(asked: HeldList, all: boolean): Promise<{ pages: Pages<FindingRecord>; result: Read<FindingPageReply> }> {
        let pages: Pages<FindingRecord> = all ? NO_PAGES : asked.pages;
        let result = await read_page(asked, FINDINGS_PAGE_MAX);
        for (let fold: typeof fold_head = fold_head; result.kind === 'ok'; fold = fold_tail) {
            pages = fold(pages, { items: result.reply.findings, next_before: result.reply.next_before }, by_seq);
            if (pages.next_before === null || list !== asked || !reads.may_ask()) break;
            result = await read_page(asked, FINDINGS_PAGE_MAX, pages.next_before);
        }
        return { pages, result };
    }

    async function sweep(asked: HeldList): Promise<void> {
        if (reads.is_out('every')) return;
        polls += 1;
        const all = due || polls >= FINDINGS_EVERY_POLLS;
        // Put down before it is read, so that a count that moves meanwhile asks for another.
        due = false;
        let used = false;
        await reads.ask_quiet(
            'every',
            () => read_every(asked, all),
            ({ pages, result }) => {
                used = true;
                if (settle_closed([result])) return;
                settle_status(asked, result);
                const ok = result.kind === 'ok';
                // What was held past the point a full reading stopped at is old, and better than nothing.
                asked.pages = all && !ok ? fold_head(asked.pages, pages, by_seq) : pages;
                asked.whole = asked.pages.next_before === null && (ok || asked.whole === true);
                if (all && ok) polls = 0;
                if (all && !ok && asked.whole) due = true;
            }
        );
        if (all && !used) due = true;
    }

    async function match(asked: HeldList, alike: FindingsAlike): Promise<void> {
        const description = asked.pages.items.find(({ id }) => id === alike.id)?.description;
        if (description === undefined) return;
        await reads.ask_quiet(
            'match',
            () => reads.read(FINDINGS_MATCH_ROUTE, '', finding_match_reply_schema, { body: { description } }),
            (result) => {
                if (asked.alike !== alike) return;
                asked.alike = {
                    id: alike.id,
                    status: result.kind === 'ok' ? 'ready' : result.kind === 'missing' ? 'missing' : 'failed',
                    matches: result.kind === 'ok' ? result.reply.matches : [],
                };
            }
        );
    }

    /** What a poll could change on screen: a rev names a finding's whole content, since its history only grows. The
     *  problem it is in is not its content: that moves with its head. */
    function signature(): string {
        const { detail } = list ?? { detail: null };
        return JSON.stringify([
            count,
            list && [
                list.status,
                list.error,
                list.lineage_count,
                list.progress,
                list.pages.next_before,
                list.pages.items.map(({ id, rev, same_as }) => [id, rev, same_as]),
                list.whole,
                list.alike,
            ],
            detail && [
                detail.status,
                detail.error,
                detail.progress,
                detail.finding?.rev,
                detail.history.next_before,
                detail.history.items.map(by_rev),
            ],
        ]);
    }

    function poll(): Promise<void> {
        const asked = list;
        const detail = asked?.detail ?? null;
        // As many as are held, so a decision made elsewhere shows in every row one page can carry. A row past that
        // stays as it was read; deciding on it is still safe, since the bridge refuses a rev that has moved.
        const every = asked?.whole !== undefined;
        if (asked && every) void sweep(asked);
        if (asked?.alike?.status === 'loading') void match(asked, asked.alike);
        const limit = Math.min(Math.max(asked?.pages.items.length ?? 0, FINDINGS_PAGE_DEFAULT), FINDINGS_PAGE_MAX);
        return reads.ask_quiet(
            'poll',
            () =>
                Promise.all([
                    read_counts(),
                    asked && !every ? read_page(asked, limit) : null,
                    asked?.lineage === undefined ? null : read_counts(asked.lineage),
                    detail && read_detail(detail.id),
                ]),
            ([counts, page, lineage_counts, one]) => {
                if (settle_closed([counts, page, lineage_counts, one])) return;
                const before = count;
                count = count_of(counts);
                if (before.status !== 'loading' && JSON.stringify(count) !== JSON.stringify(before)) due = true;
                if (asked && page) settle_page(asked, page, fold_head);
                if (asked && lineage_counts) asked.lineage_count = count_of(lineage_counts);
                // `unread` may have put it away meanwhile.
                if (detail && one && asked?.detail === detail) settle_detail(detail, one, fold_head);
            }
        );
    }

    const can_page = (held: HeldList): boolean => has_older(held, held.pages);
    const can_page_history = (held: HeldDetail): boolean => has_older(held, held.history);

    async function more(): Promise<void> {
        const asked = list;
        if (asked === null || !can_page(asked)) return;
        await reads.ask_drawn(
            'more',
            () => read_page(asked, FINDINGS_PAGE_DEFAULT, asked.pages.next_before ?? undefined),
            (result) => {
                if (!settle_closed([result])) settle_page(asked, result, fold_tail);
            }
        );
    }

    async function more_history(): Promise<void> {
        const asked = list?.detail ?? null;
        if (asked === null || !can_page_history(asked)) return;
        await reads.ask_drawn(
            'history',
            () => read_detail(asked.id, asked.history.next_before ?? undefined),
            (result) => {
                if (list?.detail === asked && !settle_closed([result])) settle_detail(asked, result, fold_tail);
            }
        );
    }

    /** Draw what an action brought back, without waiting for the reread. */
    function show({ brought, whole }: Answered): void {
        const [head] = brought;
        if (list === null || head === undefined) return;
        const { state, pages, detail } = list;
        const by_id = new Map(brought.map((finding) => [finding.id, finding]));
        // All of a problem came back, so whatever else is held under its head has left it.
        const left = (held: FindingRecord): boolean => whole === true && held.same_as === head.id;
        const items = pages.items
            .map((held) => by_id.get(held.id) ?? (left(held) ? { ...held, same_as: null } : held))
            .filter((held) => state === undefined || held.state === state);
        const held = new Set(pages.items.map(({ id }) => id));
        // Only a list of every finding has a place for one that it did not hold yet.
        const joined = list.whole === true ? brought.filter(({ id }) => !held.has(id)) : [];
        list.pages = { ...pages, items: joined.length ? [...items, ...joined].sort((a, b) => b.seq - a.seq) : items };
        const read = detail && by_id.get(detail.id);
        if (read) detail.finding = read;
    }

    /** One press: one action, or the links of one grouping (`batch`), each sent once the one before it is stored. */
    async function send(actions: readonly FindingAction[], batch: boolean): Promise<void> {
        if (sending !== null || !reads.may_ask()) return;
        const mine = epoch;
        const head = (action: FindingAction, done: number) => ({
            ...outcome_head(action),
            ...(batch ? { batch: { done, of: actions.length } } : {}),
        });
        outcome = null;
        let settled: FindingsOutcome | null = null;
        for (const [at, action] of actions.entries()) {
            sending = { ...head(action, at), status: 'sending' };
            deps.on_change();
            const posted = await reads.post(FINDINGS_ACTION_ROUTE, action);
            if (reads.is_disposed()) return;
            if (mine !== epoch || posted === null) break;
            if ('unsent' in posted) {
                settled = { ...head(action, at), status: 'refused', error: posted.unsent };
                break;
            }
            const answer = read_outcome(action, posted.status, posted.body);
            const done = answer.outcome.status === 'done';
            settled = { ...answer.outcome, ...head(action, done ? at + 1 : at) };
            show(answer);
            if (!done) break;
            // A read asked before it may be older than it.
            reads.drop();
        }
        sending = null;
        if (mine === epoch) outcome = settled;
        // Whatever came back, a read asked before it may be older than it.
        due = true;
        reads.restart();
        if (outcome?.status === 'refused' && outcome.code === 'off') deps.on_failure();
        deps.on_change();
    }

    /** Forget every finding held and every answer still out. */
    function forget(): void {
        epoch += 1;
        list = null;
        outcome = null;
    }

    function act(command: FindingsCommand): void {
        if (reads.is_disposed()) return;
        switch (command.do) {
            case 'open': {
                const { lineage, state } = command;
                if (
                    list !== null &&
                    list.whole === undefined &&
                    list.status !== 'missing' &&
                    list.lineage === lineage &&
                    list.state === state
                )
                    return;
                list = {
                    lineage,
                    state,
                    status: 'loading',
                    ...(lineage !== undefined ? { lineage_count: { status: 'loading' } } : {}),
                    pages: NO_PAGES,
                    detail: null,
                };
                reads.restart();
                break;
            }
            case 'every':
                if (list?.whole !== undefined && list.status !== 'missing') return;
                list = { status: 'loading', whole: false, alike: null, pages: NO_PAGES, detail: null };
                due = true;
                reads.restart();
                break;
            case 'match':
                if (!list || list.alike?.id === command.id || !list.pages.items.some(({ id }) => id === command.id)) return;
                // A bridge without the route is asked again when the page is come back to, not for every finding.
                list.alike = { id: command.id, status: list.alike?.status === 'missing' ? 'missing' : 'loading', matches: [] };
                if (list.alike.status === 'loading') void match(list, list.alike);
                break;
            case 'fold':
                if (list === null) return;
                forget();
                reads.restart();
                break;
            case 'more':
                void more();
                return;
            case 'read': {
                if (list === null || list.detail?.id === command.id) return;
                const finding = list.pages.items.find(({ id }) => id === command.id) ?? null;
                list.detail = { id: command.id, status: 'loading', finding, history: NO_PAGES };
                reads.restart();
                break;
            }
            case 'unread':
                if (!list?.detail) return;
                list.detail = null;
                break;
            case 'more_history':
                void more_history();
                return;
            case 'send':
                void send([command.action], false);
                return;
            case 'group': {
                const link = { kind: 'repeat', finding: command.under } as const;
                void send(
                    command.findings.map((finding) => ({ action: 'link', ...finding, link })),
                    true
                );
                return;
            }
            case 'clear':
                if (outcome === null) return;
                outcome = null;
                break;
        }
        deps.on_change();
    }

    function detail_view({ id, status, error, finding, history, progress }: HeldDetail): FindingsDetail {
        return {
            id,
            status,
            ...(error !== undefined ? { error } : {}),
            finding,
            history: history.items,
            more: status === 'ready' && history.next_before !== null,
            more_loading: reads.is_out('history'),
            ...(progress !== undefined ? { progress } : {}),
        };
    }

    function list_view(held: HeldList): FindingsList {
        const { lineage, state, whole, alike, status, error, lineage_count, progress, pages, detail } = held;
        return {
            ...(lineage !== undefined ? { lineage } : {}),
            ...(state !== undefined ? { state } : {}),
            ...(whole !== undefined ? { whole, alike } : {}),
            status,
            ...(error !== undefined ? { error } : {}),
            ...(lineage_count !== undefined ? { lineage_count } : {}),
            ...(progress !== undefined ? { progress } : {}),
            findings: pages.items,
            more: can_page(held),
            more_loading: reads.is_out('more'),
            detail: detail && detail_view(detail),
        };
    }

    return {
        view: () => ({ count, list: list && list_view(list), outcome: sending ?? outcome }),
        act,
        ...reads.controls,
        refresh: () => {
            due = true;
            if (list?.alike?.status === 'missing') list.alike = { ...list.alike, status: 'loading' };
            reads.restart();
        },
    };
}

// ── the one thing the transport holds ────────────────────────────────────────

export type FindingsOwner = SectionOwner<FindingsView>;

/** The switch and the section together, started: owned by `switched-section.ts` — see the note there. */
export function create_findings_owner(deps: SectionOwnerDeps): FindingsOwner {
    return create_switched_section(deps, {
        key: SHARED_MEMORY_FEATURE,
        parse: parse_findings_command,
        create_browser: create_findings_browser,
    });
}
