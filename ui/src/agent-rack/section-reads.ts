/**
 * How an open-or-folded section asks its bridge (`findings-client.ts`, `lessons-client.ts`): one pace, one read of a kind
 * out at a time, the answers that come too late to use, and one press sent with the decision secret. What is asked, and
 * how an answer folds into what is held, stays each section's own.
 *
 * A COUNT IS A NUMBER THE BRIDGE JUST GAVE, OR IT SAYS WHY THERE IS NONE. `SectionCount` holds numbers only when it is
 * `ready`, so a caller cannot draw a missing count as zero. A failed read drops the last count: a stale "0 open" is the
 * same lie.
 *
 * A LATE ANSWER IS DROPPED, NEVER MERGED. Whatever makes an answer still out untrue starts a new generation: another
 * thing shown, coming back to the page, a settled action. A read is used only in the generation that asked it, and only
 * while the page is on screen.
 *
 * AN OLDER BRIDGE answers 404. The section says so and stops asking until it is opened, folded or the page is come
 * back to.
 *
 * A PRESS IS SENT ONCE. Only a 403, which stored nothing, is sent again, once, with a fresh secret (`decision-secret.ts`
 * `with_decision_secret`). No answer means nobody knows whether it landed, so it is never repeated here.
 *
 * Free of the DOM, like `devices-client.ts`: it runs under bare `node --test`.
 */
import { z } from 'zod';

import { decision_secret_cache, with_decision_secret } from './decision-secret.ts';
import { post_with_secret } from './lead-client.ts';
import { fold_head, fold_tail, posting, read_checked, type Pages } from './paged-reads.ts';
import { press_fate } from './press-fate.ts';
import type { SectionBrowser, SectionBrowserDeps } from './switched-section.ts';
import { poller_io } from './worktree-client.ts';

/** An error sentence, as drawn. */
const ERROR_CHARS = 200;
export const error_text = (error: string): string => error.slice(0, ERROR_CHARS);

/** Numbers only when the bridge just gave them (file header). `missing`: a bridge from before the route. */
export type SectionCount<Counts> =
    { status: 'loading' } | { status: 'ready'; counts: Counts } | { status: 'missing' } | { status: 'failed'; error: string };

export type Read<T> =
    | { kind: 'ok'; reply: T }
    /** 404: a bridge from before the route. */
    | { kind: 'missing' }
    /** The bridge says the switch is off, before this page has read that. */
    | { kind: 'off'; error: string }
    /** `code`: the bridge refused, and named why. */
    | { kind: 'failed'; error: string; code?: string };

export function count_of<Counts>(result: Read<Counts>): SectionCount<Counts> {
    if (result.kind === 'ok') return { status: 'ready', counts: result.reply };
    return result.kind === 'missing' ? { status: 'missing' } : { status: 'failed', error: result.error };
}

/** An answer to another question than the one asked is no answer. */
export function only<T>(result: Read<T>, asked: (reply: T) => boolean, error: string): Read<T> {
    return result.kind !== 'ok' || asked(result.reply) ? result : { kind: 'failed', error };
}

/** Whether MORE has anything to ask for. */
export const has_older = ({ status }: { status: string }, { next_before }: { next_before: unknown }): boolean =>
    status === 'ready' && next_before !== null;

/**
 * Read a list to its oldest item: the newest page over what is held in `from`, then whatever lies past it. It stops at the first
 * read that fails, whose result it returns beside what was read, and once nobody waits for the rest (`goes_on`).
 */
export async function read_to_end<T, Reply, At extends number | string = number>(
    from: Pages<T, At>,
    get: (before?: At) => Promise<Read<Reply>>,
    page_of: (reply: Reply) => Pages<T, At>,
    place: (item: T) => At,
    goes_on: () => boolean
): Promise<{ pages: Pages<T, At>; result: Read<Reply> }> {
    let pages = from;
    let result = await get();
    for (let fold: typeof fold_head = fold_head; result.kind === 'ok'; fold = fold_tail) {
        pages = fold(pages, page_of(result.reply), place);
        if (pages.next_before === null || !goes_on()) break;
        result = await get(pages.next_before);
    }
    return { pages, result };
}

/** A read that failed is said, and what was read before it stays. */
export function settle_status(held: { status: string; error?: string }, result: Read<unknown>): void {
    held.status = result.kind === 'ok' ? 'ready' : 'failed';
    if (result.kind === 'failed') held.error = result.error;
    else delete held.error;
}

/** The presses every such section takes, beside its own. */
export const SECTION_COMMANDS = [
    z.strictObject({ do: z.literal('fold') }),
    /** Put away the row being read. */
    z.strictObject({ do: z.literal('unread') }),
    /** Older history of the row being read. */
    z.strictObject({ do: z.literal('more_history') }),
    /** Put away what came of the last press. */
    z.strictObject({ do: z.literal('clear') }),
] as const;

/** What a press got back. Null: the section went away before it was sent. `unsent`: there is no secret to send it with. */
export type Posted = { status: number; body: unknown } | { unsent: string } | null;

/** A refusal in the bridge's words, or its status when it gave none. */
type Refusal<Code extends string> = { code?: Code; error: string };
type Refusals<Code extends string> = z.ZodType<{ code?: Code; error: string }>;

function refusal<Code extends string>(refusals: Refusals<Code>, status: number, body: unknown): Refusal<Code> {
    const { code, error = '' } = refusals.safeParse(body).data ?? {};
    return { ...(code !== undefined ? { code } : {}), error: error_text(error.trim() || `the bridge answered ${status}`) };
}

/**
 * What an answer to a press means when it is neither a success nor a conflict that can be read. Status 0 is no answer at
 * all. A refusal stores nothing. What says nothing either way: owned by `press-fate.ts` — see the note there.
 */
export function read_failure<Code extends string>(
    refusals: Refusals<Code>,
    status: number,
    body: unknown,
    unknown_error: string
): { status: 'unknown'; error: string } | ({ status: 'refused' } & Refusal<Code>) {
    const refused = refusal(refusals, status, body);
    return press_fate(status, refused.code !== undefined) === 'unknown'
        ? { status: 'unknown', error: unknown_error }
        : { status: 'refused', ...refused };
}

export interface SectionReadsDeps<Code extends string> extends SectionBrowserDeps {
    /** The section's own refusals, as its routes answer them. */
    refusals: Refusals<Code>;
    /** How long to rest between two polls of what is shown now. */
    pace: () => number;
    poll: () => void;
    /** All a poll can change on screen, as text: one that changes none of it repaints nothing. */
    signature: () => string;
    /** Forget everything held and every answer still out. */
    forget: () => void;
    /** Forget the count, which a fold keeps. */
    forget_count: () => void;
}

export interface SectionReads {
    may_ask: () => boolean;
    is_disposed: () => boolean;
    /** One read, checked: a GET, or a POST of `body` for a question whose text belongs in no URL. Never throws. */
    read: <T>(route: string, query: string, schema: z.ZodType<T>, how?: { timeout_ms?: number; body?: unknown }) => Promise<Read<T>>;
    /** Ask for what is shown, unless a poll is out already, and `use` the answers if they are not too late. */
    ask_quiet: <T>(slot: string, read: () => Promise<T>, use: (answer: T) => void) => Promise<void>;
    /** `ask_quiet` for a button: it is drawn as out, and again as over. */
    ask_drawn: <T>(slot: string, read: () => Promise<T>, use: (answer: T) => void) => Promise<void>;
    is_out: (slot: string) => boolean;
    /** The count that says why nothing can be shown (an older bridge, or the switch is off), or null: fold the answers in. */
    closed: (results: readonly (Read<unknown> | null)[]) => Extract<SectionCount<never>, { status: 'missing' | 'failed' }> | null;
    post: (route: string, body: unknown) => Promise<Posted>;
    /** Every answer still out is too late from now on. */
    drop: () => void;
    /** Drop them, ask at once, and then at the pace of what is shown. While off or disposed it only stops. */
    restart: () => void;
    /** What the switch, and coming back to the page, do to a section. */
    controls: Pick<SectionBrowser<never, never>, 'refresh' | 'reset' | 'dispose'>;
}

export function create_section_reads<Code extends string>(deps: SectionReadsDeps<Code>): SectionReads {
    const { do_fetch, start_timer, stop_timer } = poller_io(deps);
    let generation = 0;
    /** The generation whose read of a slot is out, so a poll or a second press does not stack another. */
    const out = new Map<string, number>();
    let timer: ReturnType<typeof setInterval> | null = null;
    let disposed = false;

    const may_ask = (): boolean => !disposed && deps.enabled() && deps.visible();
    const is_out = (slot: string): boolean => out.get(slot) === generation;

    function stop(): void {
        if (timer !== null) stop_timer(timer);
        timer = null;
    }

    function drop(): void {
        generation += 1;
    }

    function restart(): void {
        drop();
        stop();
        if (disposed || !deps.enabled()) return;
        timer = start_timer(deps.poll, deps.pace());
        deps.poll();
    }

    async function read<T>(
        route: string,
        query: string,
        schema: z.ZodType<T>,
        { timeout_ms, body }: { timeout_ms?: number; body?: unknown } = {}
    ): Promise<Read<T>> {
        const url = deps.base_url(query === '' ? route : `${route}?${query}`);
        const answer = await read_checked(url, schema, body === undefined ? do_fetch : posting(do_fetch, body), timeout_ms);
        if (answer.kind !== 'refused') return answer;
        const { code, error } = refusal(deps.refusals, answer.status, answer.body);
        return code === 'off' ? { kind: 'off', error } : { kind: 'failed', error, ...(code === undefined ? {} : { code }) };
    }

    async function ask<T>(slot: string, get: () => Promise<T>, use: (answer: T) => void): Promise<void> {
        if (!may_ask() || is_out(slot)) return;
        const mine = generation;
        out.set(slot, mine);
        const answer = await get();
        if (out.get(slot) === mine) out.delete(slot);
        if (mine === generation && may_ask()) use(answer);
    }

    const ask_quiet = <T>(slot: string, get: () => Promise<T>, use: (answer: T) => void): Promise<void> =>
        ask(slot, get, (answer) => {
            const before = deps.signature();
            use(answer);
            if (deps.signature() !== before) deps.on_change();
        });

    async function ask_drawn<T>(slot: string, get: () => Promise<T>, use: (answer: T) => void): Promise<void> {
        if (!may_ask() || is_out(slot)) return;
        const asked = ask(slot, get, use);
        deps.on_change();
        await asked;
        if (!disposed) deps.on_change();
    }

    function closed(results: readonly (Read<unknown> | null)[]): ReturnType<SectionReads['closed']> {
        const off = results.find((result) => result?.kind === 'off');
        if (off?.kind === 'off') {
            deps.on_failure();
            return { status: 'failed', error: off.error };
        }
        if (results.some((result) => result?.kind === 'missing')) {
            stop();
            return { status: 'missing' };
        }
        if (results.some((result) => result?.kind === 'failed')) deps.on_failure();
        return null;
    }

    async function post(route: string, body: unknown): Promise<Posted> {
        const sent = await with_decision_secret(
            decision_secret_cache(deps.base_url, do_fetch),
            async (secret) => {
                // The secret was fetched first, and the rack may have gone away or been switched off meanwhile.
                if (disposed || !deps.enabled()) return null;
                return post_with_secret(deps.base_url(route), body, secret, do_fetch);
            },
            (result) => result?.status === 403
        );
        return sent.ok ? sent.result : { unsent: sent.error };
    }

    return {
        may_ask,
        is_disposed: () => disposed,
        read,
        ask_quiet,
        ask_drawn,
        is_out,
        closed,
        post,
        drop,
        restart,
        controls: {
            refresh: restart,
            reset: () => {
                deps.forget();
                deps.forget_count();
                restart(); // the switch is off, so this only stops the timer
            },
            dispose: () => {
                disposed = true;
                deps.forget();
                restart();
            },
        },
    };
}
