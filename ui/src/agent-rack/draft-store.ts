/**
 * Text the operator typed and has not sent yet, kept in `localStorage` as one record of drafts per store.
 *
 * ONE OWNER of what every such store must get right: anything malformed is dropped alone, the oldest go
 * past `max`, a draft ends at `max_age_ms`, every write reads the store again first so two windows keep
 * each other's drafts, and with storage blocked or full the drafts last as long as the page. What a
 * draft holds, and when it goes, belongs to each store (`answer-drafts.ts`, `artifact-review.ts`).
 */
import type { z } from 'zod';

export interface DraftStore<Draft extends { at: number }> {
    parse: (raw: string | null, now: number) => Record<string, Draft>;
    read: (now?: number) => Record<string, Draft>;
    write: (drafts: Record<string, Draft>) => Record<string, Draft>;
    /** Keep `draft` under `key`, first; null removes it. */
    put: (key: string, draft: Draft | null, now?: number) => Record<string, Draft>;
}

export function make_draft_store<Draft extends { at: number }>(
    storage_key: string,
    schema: z.ZodType<Draft>,
    max: number,
    max_age_ms: number
): DraftStore<Draft> {
    let blocked: Record<string, Draft> | null = null;

    function parse(raw: string | null, now: number): Record<string, Draft> {
        let body: unknown;
        try {
            body = JSON.parse(raw ?? '{}');
        } catch {
            return {};
        }
        if (typeof body !== 'object' || body === null) return {};
        const kept = Object.entries(body).flatMap(([key, value]) => {
            const parsed = schema.safeParse(value);
            return parsed.success && now - parsed.data.at < max_age_ms ? [[key, parsed.data] as const] : [];
        });
        return Object.fromEntries(kept.toSorted(([, a], [, b]) => b.at - a.at).slice(0, max));
    }

    function read(now = Date.now()): Record<string, Draft> {
        if (blocked) return blocked;
        try {
            return parse(localStorage.getItem(storage_key), now);
        } catch {
            return {};
        }
    }

    function write(drafts: Record<string, Draft>): Record<string, Draft> {
        try {
            if (Object.keys(drafts).length > 0) localStorage.setItem(storage_key, JSON.stringify(drafts));
            else localStorage.removeItem(storage_key);
            blocked = null;
        } catch {
            blocked = drafts;
        }
        return drafts;
    }

    function put(key: string, draft: Draft | null, now = Date.now()): Record<string, Draft> {
        const { [key]: _, ...rest } = read(now);
        return write(draft ? { [key]: draft, ...rest } : rest);
    }

    return { parse, read, write, put };
}
