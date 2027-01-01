/**
 * What is worth reading today of a project of the map: at most so many cards a day, each with the reason that it is there. This file owns
 * the shapes and what a page may send. `bridge/tldrack/project_map/digest_routes.py` is its Python twin, and one exchange defines both:
 * tests/fixtures/map-digest.json. What makes a card worth reading, and how a slot is taken: owned by
 * `bridge/tldrack/project_map/digest.py`, see the note there.
 *
 * - **Three things, kept apart.** Whether the work is over is the card's `standing`, and a provisional one is not checked, never
 *   unfinished. Whether it is worth reading is `why`. Whether it was seen is `seen_at`. None of them is the rack's mark of a finished turn.
 * - **`allocate_slots` takes slots, and `digest` does not.** A page sends the first when the operator opens the digest. To draw it
 *   again, to come back to it and to restore a tab send `digest`. Both answer the same. Sent twice, `allocate_slots` shows nothing twice.
 * - **The day is a local date of the bridge's machine, and its slots are for all projects together.** A reply is of its own project, and
 *   does not say how many are taken. An empty list is an answer: nothing that came up needs reading, or there was no slot for it.
 * - **All else is still there.** What found no slot is in the list of cards (`map-cards.ts`) and in a search, like everything.
 * - **They are the operator's alone**: no session is told what was shown or seen, and no reply that one gets changes with it.
 *
 * They are ops of `POST /map` (`project-map.ts`), with the refusals of that, and strict like all of it.
 */
import { z } from 'zod';

import { MAP_REV_MAX, map_project_id_schema, map_project_schema, map_record_id_schema, map_result_schema } from './project-map.ts';

/** Cards that are shown in a day when the operator set no limit, and the most that they can set. 0 shows none. */
export const MAP_DIGEST_DEFAULT = 3;
export const MAP_DIGEST_MAX = 10;
/**
 * `assumption`: the card contradicts something that the project holds. `criterion`: what it was held to has changed since. `trade_off`: a
 * further check would change a decision, and the card names it.
 */
export const MAP_WORTH_KINDS = ['assumption', 'criterion', 'trade_off'] as const;
export type MapWorthKind = (typeof MAP_WORTH_KINDS)[number];
export const MAP_DAY_RE = /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/;

const count_schema = z.int().min(0).max(MAP_REV_MAX);
const limit_schema = z.int().min(0).max(MAP_DIGEST_MAX);
const result_id_schema = map_record_id_schema.startsWith('result-');
const words_schema = map_result_schema.shape.outcome.unwrap();

// ── Requests ──────────────────────────────────────────────────────────────────────────────────────────────────

/** `digest`: what has a slot today. `allocate_slots`: the same, once what is new was given the slots that are left. */
export const map_digest_request_schema = z.strictObject({ op: z.enum(['digest', 'allocate_slots']), project: map_project_id_schema });
/** The operator opened `card`, here or anywhere else. `rev` is that of the reply that it was opened from: what came after was not seen. */
export const map_seen_request_schema = z.strictObject({ op: z.literal('mark_seen'), project: map_project_id_schema, card: result_id_schema, rev: count_schema.min(1) });
/** How many a day, for all projects. A lower one holds at once, and what was shown past it comes back with a higher one. */
export const map_digest_limit_request_schema = z.strictObject({ op: z.literal('digest_limit'), limit: limit_schema });

/** Who may ask each: see `MAP_OPS`. */
export const MAP_DIGEST_OPS = { digest: 'operator', allocate_slots: 'operator', mark_seen: 'operator', digest_limit: 'operator' } as const;
export type MapDigestOp = keyof typeof MAP_DIGEST_OPS;
export const map_digest_any_request_schema = z.discriminatedUnion('op', [map_digest_request_schema, map_seen_request_schema, map_digest_limit_request_schema]);
export type MapDigestRequest = z.infer<typeof map_digest_any_request_schema>;

// ── Replies ───────────────────────────────────────────────────────────────────────────────────────────────────

/** Why a card is there. `text` is somebody's own words. `ref` is the record that they are about, and null for a trade-off: the card says it itself. */
export const map_worth_schema = z
  .strictObject({ kind: z.enum(MAP_WORTH_KINDS), text: words_schema, ref: map_record_id_schema.nullable() })
  .refine(({ kind, ref }) => (kind === 'trade_off') === (ref === null), { path: ['ref'], message: 'what a criterion or an assumption is about, and no trade-off has one' });
export type MapWorth = z.infer<typeof map_worth_schema>;

export const map_digest_entry_schema = z
  .strictObject({ card: map_result_schema, why: map_worth_schema, shown_at: count_schema, seen_at: count_schema.nullable() })
  .refine(({ card }) => card.card !== undefined && card.card !== null, { path: ['card', 'card'], message: 'only a card is shown' });
export type MapDigestEntry = z.infer<typeof map_digest_entry_schema>;

/** 200 for `digest` and `allocate_slots`. `entries` are in the order that they were given a slot. What is no longer so since is left out. */
export const map_digest_reply_schema = z
  .strictObject({ project: map_project_schema, rev: count_schema, day: z.string().regex(MAP_DAY_RE), limit: limit_schema, entries: z.array(map_digest_entry_schema).max(MAP_DIGEST_MAX) })
  .superRefine(({ project, rev, limit, entries }, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    for (const [i, { card }] of entries.entries()) {
      if (card.project !== project.id) return issue(['entries', i, 'card', 'project'], 'one project at a time');
      if (card.rev > rev) return issue(['entries', i, 'card', 'rev'], 'newer than the view');
    }
    if (new Set(entries.map(({ card }) => card.id)).size !== entries.length) return issue(['entries'], 'a card is there once');
    if (entries.length > limit) return issue(['entries'], 'no more than the limit');
  });
export type MapDigestReply = z.infer<typeof map_digest_reply_schema>;

/** 200 for `mark_seen`. `seen_at` null: nothing makes this card worth reading, so there was nothing to keep. `replayed`: it was seen before. */
export const map_seen_reply_schema = z
  .strictObject({ ok: z.literal(true), card: result_id_schema, seen_at: count_schema.nullable(), replayed: z.boolean() })
  .refine(({ seen_at, replayed }) => !replayed || seen_at !== null, { path: ['seen_at'], message: 'what was kept before has its time' });
export type MapSeenReply = z.infer<typeof map_seen_reply_schema>;

/** 200 for `digest_limit`. */
export const map_digest_limit_reply_schema = z.strictObject({ ok: z.literal(true), limit: limit_schema });
export type MapDigestLimitReply = z.infer<typeof map_digest_limit_reply_schema>;

export const map_digest_reply_schemas = {
  digest: map_digest_reply_schema,
  allocate_slots: map_digest_reply_schema,
  mark_seen: map_seen_reply_schema,
  digest_limit: map_digest_limit_reply_schema,
} as const satisfies Readonly<Record<MapDigestOp, z.ZodType>>;
