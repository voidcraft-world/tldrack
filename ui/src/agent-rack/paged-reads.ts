/**
 * What the sections that read a bounded page at a time share (`findings-client.ts`, `review-client.ts`, `lessons-client.ts`): one press
 * parsed, one checked read, and how a page folds into those already held. When to ask, and which answers are too late to use, stay each
 * section's own.
 *
 * Free of the DOM, like `devices-client.ts`: it runs under bare `node --test`.
 */
import type { z } from 'zod';

import type { FetchImpl } from './worktree-client.ts';

const READ_TIMEOUT_MS = 2500;

export type Answer<T> =
    | { kind: 'ok'; reply: T }
    /** 404: a bridge from before the route. */
    | { kind: 'missing' }
    /** Any other refusal, its body unread. */
    | { kind: 'refused'; status: number; body: unknown }
    | { kind: 'failed'; error: string };

/** A rack action's JSON value as one of a section's commands; null for anything else. */
export function parse_command<T>(value: unknown, schema: z.ZodType<T>): T | null {
    if (typeof value !== 'string') return null;
    try {
        const parsed = schema.safeParse(JSON.parse(value));
        return parsed.success ? parsed.data : null;
    } catch {
        return null;
    }
}

/** A read whose question belongs in no URL: the same request, as a POST of `body`. */
export const posting =
    (do_fetch: FetchImpl, body: unknown): FetchImpl =>
    (input, init) =>
        do_fetch(input, { ...init, method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

/** Never throws. `timeout_ms` is for a read the bridge does real work for. */
export async function read_checked<T>(
    url: string,
    schema: z.ZodType<T>,
    fetch_impl: FetchImpl,
    timeout_ms = READ_TIMEOUT_MS
): Promise<Answer<T>> {
    let response: Response;
    try {
        response = await fetch_impl(url, { signal: AbortSignal.timeout(timeout_ms) });
    } catch {
        return { kind: 'failed', error: 'the bridge did not answer' };
    }
    if (response.status === 404) return { kind: 'missing' };
    const body: unknown = await response.json().catch(() => null);
    if (!response.ok) return { kind: 'refused', status: response.status, body };
    const parsed = schema.safeParse(body);
    return parsed.success
        ? { kind: 'ok', reply: parsed.data }
        : { kind: 'failed', error: 'the bridge sent an answer this page cannot read' };
}

/** What a page is ordered by, highest first: a number, or text that sorts the same way. */
type Place = number | string;

/** Items newest first and the cursor for older ones (null: none), which is the `place` of the last item read. */
export interface Pages<T, At extends Place = number> {
    readonly items: readonly T[];
    readonly next_before: At | null;
}

export const NO_PAGES: Pages<never, never> = { items: [], next_before: null };

/**
 * A reread from the newest. It replaces what it covers and keeps the older items already loaded, unless it stops
 * above everything held: then items between the two were never read, and MORE starts again from its cursor.
 */
export function fold_head<T, At extends Place>(held: Pages<T, At>, reply: Pages<T, At>, place: (item: T) => At): Pages<T, At> {
    const cut = reply.next_before;
    const [newest] = held.items;
    if (cut === null || newest === undefined || place(newest) < cut) return reply;
    const older = held.items.filter((item) => place(item) < cut);
    return older.length === 0 ? reply : { items: [...reply.items, ...older], next_before: held.next_before };
}

/** The page MORE asked for. A reread may have landed first, so only what lies past the cursor held now is new. */
export function fold_tail<T, At extends Place>(held: Pages<T, At>, reply: Pages<T, At>, place: (item: T) => At): Pages<T, At> {
    const cursor = held.next_before;
    if (cursor === null) return held;
    const next = reply.next_before;
    return {
        items: [...held.items, ...reply.items.filter((item) => place(item) < cursor)],
        next_before: next !== null && cursor < next ? cursor : next,
    };
}
