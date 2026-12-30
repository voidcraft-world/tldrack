import { z } from 'zod';

/**
 * The bridge's `changed` event on `GET /events`, and the counts that `/snapshot` carries beside it: a hint that
 * one answer is worth reading again, never what it says.
 *
 * What a hint promises, how a lost one is found and when a domain is advertised: owned by
 * `bridge/tldrack/events.py` `ChangeHints` — see the note there.
 *
 * Both schemas drop a key they do not know: a newer bridge may add one, and an older page still reads the rest.
 */

/** Twin of `events.py` `CHANGE_DOMAINS`, pinned by `schemas/tests/twins.test.ts`. */
export const CHANGE_DOMAINS = ['plans', 'lead', 'worktree', 'playbooks'] as const;
export type ChangeDomain = (typeof CHANGE_DOMAINS)[number];

/** One life of the bridge. Compared for being the same, never for order. */
const epoch = z.string().regex(/^[0-9a-f]{16}$/);
const rev = z.number().int().nonnegative();

/** `event: changed`. `rev` counts the domain's changes in this epoch, from 1. */
export const changed_event_schema = z.object({ domain: z.enum(CHANGE_DOMAINS), epoch, rev: rev.min(1) });
export type ChangedEvent = z.infer<typeof changed_event_schema>;

/** `/snapshot`'s `changes`. `revs` holds the ADVERTISED domains alone, and may name one this page does not know. */
export const change_counts_schema = z.object({ epoch, revs: z.record(z.string(), rev) });
export type ChangeCounts = z.infer<typeof change_counts_schema>;
