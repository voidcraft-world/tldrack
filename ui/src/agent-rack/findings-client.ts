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
 * A COUNT IS A NUMBER THE BRIDGE JUST GAVE, OR IT SAYS WHY THERE IS NONE. `FindingsCount` holds numbers only when it is
 * `ready`, so a caller cannot draw a missing count as zero. A failed read drops the last count: a stale "0 open" is the
 * same lie.
 *
 * A LATE ANSWER IS DROPPED, NEVER MERGED. Opening, folding, another filter, another finding, coming back to the page
 * and a settled action each start a new generation; a read is used only in the generation that asked it, and only
 * while the page is on screen. Folding, switching off and disposing also forget every finding held.
 *
 * AN OLDER BRIDGE answers 404. The section says so and stops asking until it is opened, folded or the page is come
 * back to.
 *
 * A DECISION IS SENT ONCE. One action is out at a time and a second press meanwhile does nothing. Only a 403, which
 * stored nothing, is sent again, once, with a fresh secret (`lead-client.ts` `with_decision_secret`). A conflict brings
 * back what stands now for the operator to decide again. No answer means nobody knows whether it landed (`unknown`),
 * so it is never repeated here. Every outcome rereads at once.
 *
 * Every text here is whatever some session wrote: draw it by interpolation, never as markup.
 *
 * Free of the DOM, like `devices-client.ts`: it runs under bare `node --test`.
 */
import { z } from 'zod';

import {
    FINDINGS_ACTION_ROUTE,
    FINDINGS_COUNTS_ROUTE,
    FINDINGS_PAGE_DEFAULT,
    FINDINGS_PAGE_MAX,
    FINDINGS_ROUTE,
    finding_action_reply_schema,
    finding_action_schema,
    finding_conflict_reply_schema,
    finding_counts_reply_schema,
    finding_detail_reply_schema,
    finding_error_reply_schema,
    finding_id_schema,
    finding_page_reply_schema,
    finding_page_request_schema,
    findings_query,
    type FindingAction,
    type FindingCounts,
    type FindingEntry,
    type FindingRecord,
    type FindingRefusal,
    type FindingState,
} from '@tldrack/schemas/findings.ts';
import { plan_progress_schema, type PlanProgress } from '@tldrack/schemas/plan.ts';
import type { MemoryRecord } from '@tldrack/schemas/shared-memory.ts';

import { decision_secret_cache, post_with_secret, with_decision_secret } from './lead-client.ts';
import { watch_page_return } from './page-return.ts';
import { create_memory_switch } from './shared-memory-client.ts';
import { poller_io, type BaseUrl, type FetchImpl, type PollerIoDeps } from './worktree-client.ts';

/** How often a folded, visible section rereads its count. */
export const FINDINGS_FOLDED_POLL_MS = 15_000;
/** How often an open, visible one rereads what it shows. */
export const FINDINGS_OPEN_POLL_MS = 5_000;

const READ_TIMEOUT_MS = 2500;

/** An error sentence, as drawn. */
const ERROR_CHARS = 200;

// ── what the section draws ───────────────────────────────────────────────────

/** Numbers only when the bridge just gave them (file header). `missing`: a bridge from before the route. */
export type FindingsCount =
    { status: 'loading' } | { status: 'ready'; counts: FindingCounts } | { status: 'missing' } | { status: 'failed'; error: string };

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

/** What an open section holds. `failed` keeps the findings read before it. */
export interface FindingsList {
    /** The filter this list was asked with; absent is every session, every state. */
    lineage?: string;
    state?: FindingState;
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
} & (
    | { status: 'sending' }
    | { status: 'done'; id: string; state: FindingState }
    /** Someone moved it first. Nothing was stored: show this and ask again. */
    | { status: 'finding_conflict'; error: string; current: FindingRecord }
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
    z.strictObject({ do: z.literal('fold') }),
    /** Older findings. */
    z.strictObject({ do: z.literal('more') }),
    /** Read one finding and its history. */
    z.strictObject({ do: z.literal('read'), id: finding_id_schema }),
    z.strictObject({ do: z.literal('unread') }),
    /** Older history of the finding being read. */
    z.strictObject({ do: z.literal('more_history') }),
    /** Promote, link or decide. */
    z.strictObject({ do: z.literal('send'), action: finding_action_schema }),
    /** Put the last outcome away. */
    z.strictObject({ do: z.literal('clear') }),
]);
export type FindingsCommand = z.infer<typeof findings_command_schema>;

/** The rack action's JSON value, re-validated on every hop; null for anything else. */
export function parse_findings_command(value: unknown): FindingsCommand | null {
    if (typeof value !== 'string') return null;
    try {
        const parsed = findings_command_schema.safeParse(JSON.parse(value));
        return parsed.success ? parsed.data : null;
    } catch {
        return null;
    }
}

// Until the wire has `progress` (plan 2.3 owns it, in `schemas/src/findings.ts`): then this stub goes.
const progress = plan_progress_schema.nullable().optional();
const page_reply_schema = finding_page_reply_schema.safeExtend({ progress });
const detail_reply_schema = finding_detail_reply_schema.safeExtend({ progress });
type FindingPageReply = z.infer<typeof page_reply_schema>;
type FindingDetailReply = z.infer<typeof detail_reply_schema>;

// ── one read ─────────────────────────────────────────────────────────────────

type Read<T> =
    | { kind: 'ok'; reply: T }
    /** 404: a bridge from before the route. */
    | { kind: 'missing' }
    /** The bridge says the switch is off, before this page has read that. */
    | { kind: 'off'; error: string }
    | { kind: 'failed'; error: string };

/** A refusal in the bridge's words, or its status when it gave none. */
function refusal(status: number, body: unknown): { code?: FindingRefusal; error: string } {
    const parsed = finding_error_reply_schema.safeParse(body);
    const said = parsed.success ? parsed.data.error.trim() : '';
    return { code: parsed.data?.code, error: (said || `the bridge answered ${status}`).slice(0, ERROR_CHARS) };
}

/** Never throws. */
async function read<T>(url: string, schema: z.ZodType<T>, fetch_impl: FetchImpl): Promise<Read<T>> {
    let response: Response;
    try {
        response = await fetch_impl(url, { signal: AbortSignal.timeout(READ_TIMEOUT_MS) });
    } catch {
        return { kind: 'failed', error: 'the bridge did not answer' };
    }
    if (response.status === 404) return { kind: 'missing' };
    const body: unknown = await response.json().catch(() => null);
    if (!response.ok) {
        const { code, error } = refusal(response.status, body);
        return { kind: code === 'off' ? 'off' : 'failed', error };
    }
    const parsed = schema.safeParse(body);
    return parsed.success
        ? { kind: 'ok', reply: parsed.data }
        : { kind: 'failed', error: 'the bridge sent an answer this page cannot read' };
}

function count_of(result: Read<FindingCounts>): FindingsCount {
    if (result.kind === 'ok') return { status: 'ready', counts: result.reply };
    return result.kind === 'missing' ? { status: 'missing' } : { status: 'failed', error: result.error };
}

// ── paging ───────────────────────────────────────────────────────────────────

/** Items newest first and the cursor for older ones (null: none), of findings by `seq` or of history by `rev`. */
interface Pages<T> {
    readonly items: readonly T[];
    readonly next_before: number | null;
}

const NO_PAGES: Pages<never> = { items: [], next_before: null };

const by_seq = (finding: FindingRecord): number => finding.seq;
const by_rev = (entry: FindingEntry): number => entry.rev;

/**
 * A reread from the newest. It replaces what it covers and keeps the older items already loaded, unless it stops
 * above everything held: then items between the two were never read, and MORE starts again from its cursor.
 */
function fold_head<T>(held: Pages<T>, reply: Pages<T>, place: (item: T) => number): Pages<T> {
    const cut = reply.next_before;
    const [newest] = held.items;
    if (cut === null || newest === undefined || place(newest) < cut) return reply;
    const older = held.items.filter((item) => place(item) < cut);
    return older.length === 0 ? reply : { items: [...reply.items, ...older], next_before: held.next_before };
}

/** The page MORE asked for. A reread may have landed first, so only what lies past the cursor held now is new. */
function fold_tail<T>(held: Pages<T>, reply: Pages<T>, place: (item: T) => number): Pages<T> {
    const cursor = held.next_before;
    if (cursor === null) return held;
    const next = reply.next_before;
    return {
        items: [...held.items, ...reply.items.filter((item) => place(item) < cursor)],
        next_before: next === null ? null : Math.min(next, cursor),
    };
}

// ── one action ───────────────────────────────────────────────────────────────

function outcome_head(action: FindingAction): Pick<FindingsOutcome, 'action' | 'target' | 'rev'> {
    return action.action === 'promote'
        ? { action: action.action, target: action.key, rev: action.rev }
        : { action: action.action, target: action.id, rev: action.if_rev };
}

const UNKNOWN_ERROR = 'no answer: it may have been recorded, so read the finding again before deciding';

/** What an answer to `action` means. Status 0 is no answer at all. */
function read_outcome(action: FindingAction, status: number, body: unknown): { outcome: FindingsOutcome; finding: FindingRecord | null } {
    const head = outcome_head(action);
    const is_target = (finding: FindingRecord): boolean => action.action === 'promote' || finding.id === action.id;
    if (status >= 200 && status < 300) {
        const parsed = finding_action_reply_schema.safeParse(body);
        if (parsed.success && is_target(parsed.data.finding)) {
            const { finding } = parsed.data;
            return { outcome: { ...head, status: 'done', id: finding.id, state: finding.state }, finding };
        }
        return { outcome: { ...head, status: 'unknown', error: UNKNOWN_ERROR }, finding: null };
    }
    if (status === 409) {
        const parsed = finding_conflict_reply_schema.safeParse(body);
        if (parsed.success) {
            const conflict = parsed.data;
            const error = conflict.error.slice(0, ERROR_CHARS);
            if (conflict.code === 'stale_rev' && is_target(conflict.current)) {
                return { outcome: { ...head, status: 'finding_conflict', error, current: conflict.current }, finding: conflict.current };
            }
            if (conflict.code === 'stale_note' && action.action === 'promote') {
                return { outcome: { ...head, status: 'note_conflict', error, current: conflict.current }, finding: null };
            }
        }
    }
    const { code, error } = refusal(status, body);
    // A refusal stores nothing. A server error that is not one of the route's own says nothing either way.
    if (status === 0 || (status >= 500 && code === undefined))
        return { outcome: { ...head, status: 'unknown', error: UNKNOWN_ERROR }, finding: null };
    return { outcome: { ...head, status: 'refused', ...(code !== undefined ? { code } : {}), error }, finding: null };
}

// ── the section ──────────────────────────────────────────────────────────────

interface BrowserDeps extends PollerIoDeps {
    base_url: BaseUrl;
    on_change: () => void;
    /** The switch is on. Read before every request. */
    enabled: () => boolean;
    /** The page is on screen. Read before every request, and before an answer is used. */
    visible: () => boolean;
    /** A read failed: the switch is worth rereading. */
    on_failure: () => void;
}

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
    pages: Pages<FindingRecord>;
    detail: HeldDetail | null;
}

interface Browser {
    view: () => FindingsView;
    act: (command: FindingsCommand) => void;
    /** Ask now, dropping any answer still out: the switch came on, or the operator came back. */
    refresh: () => void;
    /** Fold, forget everything and stop asking: the switch went off. */
    reset: () => void;
    dispose: () => void;
}

function create_findings_browser(deps: BrowserDeps): Browser {
    const { do_fetch, start_timer, stop_timer } = poller_io(deps);

    let count: FindingsCount = { status: 'loading' };
    let list: HeldList | null = null;
    let outcome: FindingsOutcome | null = null;
    /** The action out now. It outlives a fold, so reopening cannot send a second one beside it. */
    let sending: FindingsOutcome | null = null;
    /** Owned by the file header's A LATE ANSWER IS DROPPED. */
    let generation = 0;
    /** Moves only when what was held is forgotten, so an action's outcome survives a new filter but not a fold. */
    let epoch = 0;
    /** The generation whose read is out, so a poll or a second press does not stack another. */
    let poll_out: number | null = null;
    let more_out: number | null = null;
    let history_out: number | null = null;
    let timer: ReturnType<typeof setInterval> | null = null;
    let disposed = false;

    const may_ask = (): boolean => !disposed && deps.enabled() && deps.visible();
    const is_current = (mine: number): boolean => mine === generation && may_ask();

    function url(route: string, query: string): string {
        return deps.base_url(query === '' ? route : `${route}?${query}`);
    }

    const read_counts = (lineage?: string): Promise<Read<FindingCounts>> =>
        read(url(FINDINGS_COUNTS_ROUTE, findings_query({ lineage })), finding_counts_reply_schema, do_fetch);

    /** A page that holds a finding the filter excludes is another question's answer. */
    async function read_page({ lineage, state }: HeldList, limit: number, before?: number): Promise<Read<FindingPageReply>> {
        const result = await read(url(FINDINGS_ROUTE, findings_query({ lineage, state, limit, before })), page_reply_schema, do_fetch);
        if (result.kind !== 'ok') return result;
        const asked = result.reply.findings.every(
            (finding) => (lineage === undefined || finding.source.lineage === lineage) && (state === undefined || finding.state === state)
        );
        return asked ? result : { kind: 'failed', error: 'the bridge sent findings this page did not ask for' };
    }

    async function read_detail(id: string, before?: number): Promise<Read<FindingDetailReply>> {
        const result = await read(url(FINDINGS_ROUTE, findings_query({ id, before })), detail_reply_schema, do_fetch);
        if (result.kind !== 'ok' || result.reply.finding === null || result.reply.finding.id === id) return result;
        return { kind: 'failed', error: 'the bridge sent another finding' };
    }

    function stop(): void {
        if (timer !== null) stop_timer(timer);
        timer = null;
    }

    /** A new generation, asked at once and then at the pace of what is shown. */
    function restart(): void {
        generation += 1;
        stop();
        if (disposed || !deps.enabled()) return;
        timer = start_timer(() => void poll(), list === null ? FINDINGS_FOLDED_POLL_MS : FINDINGS_OPEN_POLL_MS);
        void poll();
    }

    /** What the bridge said instead of an answer, for the whole section. True when there is nothing left to fold in. */
    function settle_refusal(results: readonly (Read<unknown> | null)[]): boolean {
        const off = results.find((result) => result?.kind === 'off');
        const missing = results.some((result) => result?.kind === 'missing');
        if (off === undefined && !missing) {
            if (results.some((result) => result?.kind === 'failed')) deps.on_failure();
            return false;
        }
        const error = off?.kind === 'off' ? off.error : undefined;
        count = error === undefined ? { status: 'missing' } : { status: 'failed', error };
        if (list !== null) {
            const { lineage, state } = list;
            list = {
                lineage,
                state,
                status: error === undefined ? 'missing' : 'failed',
                error,
                ...(lineage !== undefined ? { lineage_count: count } : {}),
                pages: NO_PAGES,
                detail: null,
            };
        }
        if (error === undefined) stop();
        else deps.on_failure();
        return true;
    }

    function settle_page(held: HeldList, result: Read<FindingPageReply>, fold: typeof fold_head): void {
        if (result.kind === 'ok') {
            held.pages = fold(held.pages, { items: result.reply.findings, next_before: result.reply.next_before }, by_seq);
            held.status = 'ready';
            held.error = undefined;
            held.progress = result.reply.progress;
        } else if (result.kind === 'failed') {
            held.status = 'failed';
            held.error = result.error;
        }
    }

    function settle_detail(held: HeldDetail, result: Read<FindingDetailReply>, fold: typeof fold_head): void {
        if (result.kind === 'ok') {
            const { finding, history, next_before } = result.reply;
            held.finding = finding;
            held.history = finding === null ? NO_PAGES : fold(held.history, { items: history, next_before }, by_rev);
            held.status = finding === null ? 'gone' : 'ready';
            held.error = undefined;
            held.progress = result.reply.progress;
        } else if (result.kind === 'failed') {
            held.status = 'failed';
            held.error = result.error;
        }
    }

    /** What a poll could change on screen: a rev names a finding's whole content, since its history only grows. */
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
                list.pages.items.map(({ id, rev }) => [id, rev]),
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

    async function poll(): Promise<void> {
        if (!may_ask() || poll_out === generation) return;
        const mine = generation;
        poll_out = mine;
        const asked = list;
        const detail = asked?.detail ?? null;
        // As many as are held, so a decision made elsewhere shows in every row one page can carry. A row past that
        // stays as it was read; deciding on it is still safe, since the bridge refuses a rev that has moved.
        const limit = Math.min(Math.max(asked?.pages.items.length ?? 0, FINDINGS_PAGE_DEFAULT), FINDINGS_PAGE_MAX);
        const [counts, page, lineage_counts, one] = await Promise.all([
            read_counts(),
            asked && read_page(asked, limit),
            asked?.lineage === undefined ? null : read_counts(asked.lineage),
            detail && read_detail(detail.id),
        ]);
        if (poll_out === mine) poll_out = null;
        if (!is_current(mine)) return;
        const before = signature();
        if (!settle_refusal([counts, page, lineage_counts, one])) {
            count = count_of(counts);
            if (asked && page) settle_page(asked, page, fold_head);
            if (asked && lineage_counts) asked.lineage_count = count_of(lineage_counts);
            // `unread` may have put it away meanwhile.
            if (detail && one && asked?.detail === detail) settle_detail(detail, one, fold_head);
        }
        if (signature() !== before) deps.on_change();
    }

    const can_page = (held: HeldList): boolean => held.status === 'ready' && held.pages.next_before !== null;
    const can_page_history = (held: HeldDetail): boolean => held.status === 'ready' && held.history.next_before !== null;

    async function more(): Promise<void> {
        const asked = list;
        if (!may_ask() || more_out === generation || asked === null || !can_page(asked)) return;
        const mine = generation;
        more_out = mine;
        deps.on_change(); // MORE shows it is out
        const result = await read_page(asked, FINDINGS_PAGE_DEFAULT, asked.pages.next_before ?? undefined);
        if (more_out === mine) more_out = null;
        if (is_current(mine) && !settle_refusal([result])) settle_page(asked, result, fold_tail);
        if (!disposed) deps.on_change();
    }

    async function more_history(): Promise<void> {
        const asked = list?.detail ?? null;
        if (!may_ask() || history_out === generation || asked === null || !can_page_history(asked)) return;
        const mine = generation;
        history_out = mine;
        deps.on_change();
        const result = await read_detail(asked.id, asked.history.next_before ?? undefined);
        if (history_out === mine) history_out = null;
        if (is_current(mine) && list?.detail === asked && !settle_refusal([result])) settle_detail(asked, result, fold_tail);
        if (!disposed) deps.on_change();
    }

    /** Draw a finding an action brought back, without waiting for the reread. */
    function show(finding: FindingRecord): void {
        if (list === null) return;
        const { state, pages, detail } = list;
        const items = pages.items
            .map((held) => (held.id === finding.id ? finding : held))
            .filter((held) => state === undefined || held.state === state);
        list.pages = { ...pages, items };
        if (detail?.id === finding.id) detail.finding = finding;
    }

    async function send(action: FindingAction): Promise<void> {
        if (sending !== null || !may_ask()) return;
        const mine = epoch;
        sending = { ...outcome_head(action), status: 'sending' };
        outcome = null;
        deps.on_change();
        const sent = await with_decision_secret(
            decision_secret_cache(deps.base_url, do_fetch),
            async (secret) => {
                // The secret was fetched first, and the rack may have gone away or been switched off meanwhile.
                if (disposed || !deps.enabled()) return null;
                return post_with_secret(deps.base_url(FINDINGS_ACTION_ROUTE), action, secret, do_fetch);
            },
            (result) => result?.status === 403
        );
        sending = null;
        if (disposed) return;
        if (mine === epoch) {
            if (!sent.ok) {
                outcome = { ...outcome_head(action), status: 'refused', error: sent.error };
            } else if (sent.result !== null) {
                const answer = read_outcome(action, sent.result.status, sent.result.body);
                outcome = answer.outcome;
                if (answer.finding !== null) show(answer.finding);
            }
        }
        // Whatever came back, a read asked before it may be older than it.
        restart();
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
        if (disposed) return;
        switch (command.do) {
            case 'open': {
                const { lineage, state } = command;
                if (list !== null && list.status !== 'missing' && list.lineage === lineage && list.state === state) return;
                list = {
                    lineage,
                    state,
                    status: 'loading',
                    ...(lineage !== undefined ? { lineage_count: { status: 'loading' } } : {}),
                    pages: NO_PAGES,
                    detail: null,
                };
                restart();
                break;
            }
            case 'fold':
                if (list === null) return;
                forget();
                restart();
                break;
            case 'more':
                void more();
                return;
            case 'read': {
                if (list === null || list.detail?.id === command.id) return;
                const finding = list.pages.items.find(({ id }) => id === command.id) ?? null;
                list.detail = { id: command.id, status: 'loading', finding, history: NO_PAGES };
                restart();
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
                void send(command.action);
                return;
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
            more_loading: history_out === generation,
            ...(progress !== undefined ? { progress } : {}),
        };
    }

    function list_view(held: HeldList): FindingsList {
        const { lineage, state, status, error, lineage_count, progress, pages, detail } = held;
        return {
            ...(lineage !== undefined ? { lineage } : {}),
            ...(state !== undefined ? { state } : {}),
            status,
            ...(error !== undefined ? { error } : {}),
            ...(lineage_count !== undefined ? { lineage_count } : {}),
            ...(progress !== undefined ? { progress } : {}),
            findings: pages.items,
            more: can_page(held),
            more_loading: more_out === generation,
            detail: detail && detail_view(detail),
        };
    }

    return {
        view: () => ({ count, list: list && list_view(list), outcome: sending ?? outcome }),
        act,
        refresh: restart,
        reset: () => {
            forget();
            count = { status: 'loading' };
            restart(); // the switch is off, so this only stops the timer
        },
        dispose: () => {
            disposed = true;
            forget();
            restart();
        },
    };
}

// ── the one thing the transport holds ────────────────────────────────────────

export interface FindingsOwnerDeps extends PollerIoDeps {
    base_url: BaseUrl;
    on_change: () => void;
    /** The page is on screen. Absent: the document says (`document.hidden`). */
    visible?: () => boolean;
}

export interface FindingsOwner {
    /** Undefined while the switch is not on, so no section is drawn. */
    view: () => FindingsView | undefined;
    /** A press, as `parse_findings_command` reads it; anything else, or a press while off, does nothing. */
    act: (value: unknown) => void;
    dispose: () => void;
}

/** The switch and the section together, started: `create_memory_owner`'s shape, with a folded section that counts. */
export function create_findings_owner(deps: FindingsOwnerDeps): FindingsOwner {
    const visible = deps.visible ?? (() => !document.hidden);
    const on = (): boolean => findings_switch.state() === true;
    const findings_switch = create_memory_switch({
        ...deps,
        on_change: () => {
            if (on()) browser.refresh();
            else browser.reset();
            deps.on_change();
        },
        wanted: visible,
    });
    const browser = create_findings_browser({
        ...deps,
        visible,
        enabled: on,
        on_failure: () => void findings_switch.tick(),
    });
    // Coming back reads at once: the other half of resting while hidden (`page-return.ts` owns why).
    const stop_return = watch_page_return((how) => {
        if (how !== 'visible') return;
        void findings_switch.tick();
        if (on()) browser.refresh();
    });
    findings_switch.start();
    return {
        view: () => (on() ? browser.view() : undefined),
        act: (value) => {
            const command = parse_findings_command(value);
            if (command !== null && on()) browser.act(command);
        },
        dispose: () => {
            stop_return();
            findings_switch.stop();
            browser.dispose();
        },
    };
}
