/**
 * What the operator has typed into a decision's ANSWER field and not sent yet, kept per decision.
 *
 * WHY IT IS STORED. The DECISIONS card is on the page only while its lead's row is open and its run is
 * known, so a reload, a bridge restart or a press on another row unmounts it, and the text went with
 * it. `localStorage`, not `sessionStorage`: POP OUT opens the same decisions in another window, and
 * what was typed on the card has to be there.
 *
 * WHEN A DRAFT GOES. Never on SEND: a send can be refused, and the text is then the only copy. It goes
 * when its run no longer lists the decision (`settle_drafts`), when the field is emptied, or after
 * `DRAFT_MAX_AGE_MS`. A decision's key is never used twice (`bridge/tldrack/inbox.py`), so a leftover
 * can never fill in another decision's answer.
 *
 * Every write reads the store again first, so two windows keep each other's drafts.
 */
import { z } from 'zod';

export const DRAFTS_KEY = 'tldrack:decision-drafts';
export const DRAFT_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000;
const MAX_DRAFTS = 50;

const draft_schema = z.object({ run: z.string(), text: z.string().min(1).max(2000), at: z.number() });
export type AnswerDraft = z.infer<typeof draft_schema>;
export type AnswerDrafts = Record<string, AnswerDraft>;

/** The stored drafts that still count, newest first. Anything malformed is dropped alone. */
export function parse_drafts(raw: string | null, now: number): AnswerDrafts {
    let body: unknown;
    try {
        body = JSON.parse(raw ?? '{}');
    } catch {
        return {};
    }
    if (typeof body !== 'object' || body === null) return {};
    const kept = Object.entries(body).flatMap(([key, value]) => {
        const parsed = draft_schema.safeParse(value);
        return parsed.success && now - parsed.data.at < DRAFT_MAX_AGE_MS ? [[key, parsed.data] as const] : [];
    });
    return Object.fromEntries(kept.toSorted(([, a], [, b]) => b.at - a.at).slice(0, MAX_DRAFTS));
}

/** With storage blocked, the drafts last as long as the page. */
let blocked: AnswerDrafts | null = null;

export function read_drafts(now = Date.now()): AnswerDrafts {
    if (blocked) return blocked;
    try {
        return parse_drafts(localStorage.getItem(DRAFTS_KEY), now);
    } catch {
        return {};
    }
}

function write_drafts(drafts: AnswerDrafts): AnswerDrafts {
    try {
        if (Object.keys(drafts).length > 0) localStorage.setItem(DRAFTS_KEY, JSON.stringify(drafts));
        else localStorage.removeItem(DRAFTS_KEY);
        blocked = null;
    } catch {
        blocked = drafts;
    }
    return drafts;
}

/** Keep `text` for this decision; only whitespace is no draft. */
export function save_draft(run: string, key: string, text: string, now = Date.now()): AnswerDrafts {
    const { [key]: _, ...rest } = read_drafts(now);
    return write_drafts(text.trim() ? { [key]: { run, text, at: now }, ...rest } : rest);
}

/** Drop this run's drafts whose decision it no longer lists: answered here, or on another surface. */
export function settle_drafts(run: string, listed: readonly string[]): AnswerDrafts {
    const drafts = read_drafts();
    const kept = Object.entries(drafts).filter(([key, draft]) => draft.run !== run || listed.includes(key));
    return kept.length === Object.keys(drafts).length ? drafts : write_drafts(Object.fromEntries(kept));
}
