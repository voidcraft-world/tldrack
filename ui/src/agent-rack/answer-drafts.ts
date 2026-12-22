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
 * How drafts are kept: owned by draft-store.ts — see the note there.
 */
import { z } from 'zod';
import { make_draft_store } from './draft-store.ts';

export const DRAFTS_KEY = 'tldrack:decision-drafts';
export const DRAFT_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000;
const MAX_DRAFTS = 50;

const draft_schema = z.object({ run: z.string(), text: z.string().min(1).max(2000), at: z.number() });
export type AnswerDraft = z.infer<typeof draft_schema>;
export type AnswerDrafts = Record<string, AnswerDraft>;

const store = make_draft_store(DRAFTS_KEY, draft_schema, MAX_DRAFTS, DRAFT_MAX_AGE_MS);

/** The stored drafts that still count, newest first. Anything malformed is dropped alone. */
export const parse_drafts = store.parse;
export const read_drafts = store.read;

/** Keep `text` for this decision; only whitespace is no draft. */
export function save_draft(run: string, key: string, text: string, now = Date.now()): AnswerDrafts {
    return store.put(key, text.trim() ? { run, text, at: now } : null, now);
}

/** Drop this run's drafts whose decision it no longer lists: answered here, or on another surface. */
export function settle_drafts(run: string, listed: readonly string[]): AnswerDrafts {
    const drafts = read_drafts();
    const kept = Object.entries(drafts).filter(([key, draft]) => draft.run !== run || listed.includes(key));
    return kept.length === Object.keys(drafts).length ? drafts : store.write(Object.fromEntries(kept));
}
