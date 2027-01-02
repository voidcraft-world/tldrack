/**
 * The texts that only an earlier version of a thing has, so that the operator can choose one of them to erase. This file owns the shapes.
 * `bridge/tldrack/project_map/older.py` is its Python twin and owns what is older, and one exchange defines both: tests/fixtures/map-older.json.
 *
 * - **Each row has the address that `preview_erase` takes** (`map-erase.ts`), with the project of the request. A page shows that preview before any press.
 * - **A text is there once**, at the newest version that has it, and never when the newest version of the thing has it too, or when it is erased.
 * - **A goal brings the readings of each case that no goal has now**, so a row can be of a `case-` that the request did not name.
 * - **`more` counts what is left out** behind the newest MAP_OLDER_TEXTS_MAX. An erase of one that is listed makes room for the next.
 * - **The words are for the dialog that asked**: no page keeps them, and none puts them in an address, a log or an error.
 *
 * It is an op of `POST /map` (`project-map.ts`) for the operator alone, with the refusals of that, and strict like all of it.
 */
import { z } from 'zod';

import { map_erase_place_schema, map_preview_erase_reply_schema, map_preview_erase_request_schema } from './map-erase.ts';

/** Who may ask it: see `MAP_OPS`. */
export const MAP_OLDER_OPS = { older_texts: 'operator' } as const;
/** Things of one request. */
export const MAP_OLDER_REFS_MAX = 1000;
/** Texts of one reply. */
export const MAP_OLDER_TEXTS_MAX = 200;

const { project, part } = map_preview_erase_request_schema.shape;
const { ref, rev, at, field } = map_erase_place_schema.shape;
const { project: project_ref, read_at, text, more } = map_preview_erase_reply_schema.shape;

export const map_older_request_schema = z.strictObject({
  op: z.literal('older_texts'),
  project,
  refs: z.array(ref).min(1).max(MAP_OLDER_REFS_MAX).refine((refs) => new Set(refs).size === refs.length, 'each is there once'),
});
export type MapOlderRequest = z.infer<typeof map_older_request_schema>;

/** `rev` is a version of the features when `ref` is a feature. */
export const map_older_text_schema = z.strictObject({ ref, part, rev, at, field, text });
export type MapOlderText = z.infer<typeof map_older_text_schema>;

/** 200 for `older_texts`. */
export const map_older_reply_schema = z.strictObject({ project: project_ref, read_at, texts: z.array(map_older_text_schema).max(MAP_OLDER_TEXTS_MAX), more });
export type MapOlderReply = z.infer<typeof map_older_reply_schema>;
