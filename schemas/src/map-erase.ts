/**
 * Erase one text of a project for good. This file owns the shapes and what a page has to show before the press.
 * `bridge/tldrack/project_map/erase_routes.py` is its Python twin, and one exchange defines both: tests/fixtures/map-erase.json. What is
 * found, what is erased and what stays: owned by `bridge/tldrack/project_map/erase.py`, see the note there.
 *
 * - **There is no undo.** A page shows the whole preview before it offers the press: the text, each of `things` and `places`, and what is in `left`.
 * - **`things` are of two groups.** The chosen one with its copies (`own`) always goes. The others only hold the same words, so the operator can leave
 *   each of them out: `others` of the request names those that go, and null is all that are listed. One that is left out keeps every byte, and so do
 *   the `unlisted` ones, which nobody was shown.
 * - **`key` is of that preview.** When anything in it changed since, the erase is `stale_rev` and nothing is erased: the page asks for the
 *   preview again and never presses by itself. `current.places` says how many places there are now, and 0 that somebody erased it already.
 * - **A text is named by where it stands**, never by its words, so the request that erases it has none. Only the preview has the text.
 * - **A marker with the time takes its place**, `[erased 2027-01-02 14:05 UTC #3]`, or `MAP_ERASED_SHORT` where a field has no room for it. A page draws it
 *   like any text. It is no state: what was answered, declined or settled still is.
 * - **`everywhere` is what happens later.** True: the map takes these words nowhere any more and answers with them nowhere. What somebody writes with
 *   them in it is refused as `invalid`, with the time and the number of the erase. False: the text is short, or something with the `whole` text was left out, so that is only so for what it was
 *   erased from and what is read live from the same source. The preview says it for when everything listed goes. The receipt says how it came out.
 *   Leaving out a thing that is not `whole`, which only begins like the text, changes nothing but that its beginning is not looked for later.
 * - **A cut copy counts as a copy**: a title that was made of the first line of a detail, or a line that ends in an ellipsis. It is in `places` like any other, with a
 *   marker that says how many words and marks it had, `#3.17`. Other marks at the ends, such as
 *   a full stop, or other capitals make no other text. A first line or sentence with fewer than 6 words is only looked for in the erase, and may be written again.
 * - **For a short text a page chooses no other thing by itself.** The first preview says `everywhere` false while nothing is left out, and then each of the other `things` starts
 *   unchosen: the same few words are in records that have nothing to do with this one. The page sends the chosen ones in `others`, never null.
 * - **`left` is what an erase does not reach**, each with an owner of its own. `has` null: nobody can say from here whether it has the words.
 * - **They are the operator's alone**: no session asks either.
 *
 * They are ops of `POST /map` (`project-map.ts`), with the refusals of that, and strict like all of it.
 */
import { z } from 'zod';

import { finding_submission_id_schema } from './finding-parts.ts';
import { map_goal_schema } from './map-goals.ts';
import { map_proposal_says_schema } from './map-proposals.ts';
import { MAP_DIGEST_RE, map_error_reply_schema, map_project_id_schema, map_project_schema } from './project-map.ts';

/** Places of one reply. `more` counts the rest of them. */
export const MAP_ERASE_PLACES_MAX = 500;
/** Other things that one preview lists. `unlisted` counts the rest, and the erase leaves those as they are. */
export const MAP_ERASE_THINGS_MAX = 200;
/** What has a text that can be erased. A case stands for what the operator read against it last. */
export const MAP_ERASE_REF_RE = /^(?:src-[0-9a-f]{16}|(?:result|decision|idea|edge|goal|case|proposal|feature)-[0-9a-f]{12})$/;
/** A case or an exclusion of a goal, or an outcome of an approved text, the first one 0. */
export const MAP_ERASE_PART_RE = /^(?:case-[0-9a-f]{12}|(?:exclusion|outcome)-[0-9]{1,2})$/;
/** Every field that can have words of somebody. One that a thing does not have is `unknown_ref`. */
export const MAP_ERASE_FIELDS = [
  'title',
  'reason',
  'answer',
  'detail',
  'test',
  'owner',
  'revisit',
  'outcome',
  'limits',
  'conditions',
  'how',
  'decision',
  'changes',
  'unless',
  'intent',
  'question',
  'check',
  'stop',
  'text',
  'name',
] as const;
/**
 * What an erase does not reach: the project's own name, the paths and the path patterns of files, what the rack keeps of its runs, steps and decisions, the saved
 * reports, the plans, the playbooks, the sessions with all that they were told, git with its host, and the copies of the disk. `parts`: a part of the text
 * that stands alone, or a copy that was cut in its first few words. Any longer cut copy is erased with the text. `guesses`: whoever has the
 * file of the map can test whether a guess is the text, and cannot read it there.
 */
export const MAP_ERASE_LEFT = ['label', 'paths', 'runs', 'reports', 'plans', 'playbooks', 'sessions', 'git', 'backups', 'parts', 'guesses'] as const;
/**
 * Whether the old bytes are out of the file. `owed`: something was using it, and the same press again, the next erase or
 * the next start of the bridge does it. Nothing answers with them either way. */
export const MAP_ERASE_FILE = ['clean', 'owed'] as const;

/** Who may ask them: see `MAP_OPS`. */
export const MAP_ERASE_OPS = { preview_erase: 'operator', erase_text: 'operator' } as const;
export type MapEraseOp = keyof typeof MAP_ERASE_OPS;

const { at: count_schema, rev: rev_schema, title: line_schema } = map_goal_schema.shape;
const ref_schema = z.string().regex(MAP_ERASE_REF_RE);
const field_schema = z.enum(MAP_ERASE_FIELDS);
const key_schema = z.string().regex(MAP_DIGEST_RE);

// ── Requests ──────────────────────────────────────────────────────────────────────────────────────────────────

/** One text. `rev`: the revision of the project that it is read at, or the version of a feature. Null is now. */
const chosen = {
  project: map_project_id_schema,
  ref: ref_schema,
  part: z.string().regex(MAP_ERASE_PART_RE).nullable(),
  rev: rev_schema.nullable(),
  field: field_schema,
};
export const map_preview_erase_request_schema = z.strictObject({ op: z.literal('preview_erase'), ...chosen });
/** `press` is made once by the client, so the same request again erases nothing more. */
export const map_erase_text_request_schema = z.strictObject({ op: z.literal('erase_text'), press: finding_submission_id_schema, ...chosen, key: key_schema, others: z.array(ref_schema).max(MAP_ERASE_THINGS_MAX).refine((others) => new Set(others).size === others.length, 'each is there once').nullable() });
export const map_erase_request_schema = z.discriminatedUnion('op', [map_preview_erase_request_schema, map_erase_text_request_schema]);
export type MapEraseRequest = z.infer<typeof map_erase_request_schema>;

// ── Replies ───────────────────────────────────────────────────────────────────────────────────────────────────

/** One field that has the words, in one version. `features`: `rev` is a version of the features. */
export const map_erase_place_schema = z.strictObject({
  ref: ref_schema,
  rev: rev_schema,
  at: count_schema,
  field: field_schema,
  features: z.boolean(),
});
export type MapErasePlace = z.infer<typeof map_erase_place_schema>;
/** One thing that has the words, as it is called now, or null when it has no name. `whole`: it has the whole text, and not only how it begins. `places`: how many fields have them, in all its versions. */
export const map_erase_thing_schema = z.strictObject({ ref: ref_schema, title: line_schema.nullable(), own: z.boolean(), whole: z.boolean(), places: rev_schema });
export type MapEraseThing = z.infer<typeof map_erase_thing_schema>;
export const map_erase_left_schema = z.strictObject({ place: z.enum(MAP_ERASE_LEFT), has: z.boolean().nullable() });

/** 200 for `preview_erase`. */
export const map_preview_erase_reply_schema = z.strictObject({
  project: map_project_schema,
  read_at: count_schema,
  text: map_proposal_says_schema.shape.text,
  everywhere: z.boolean(),
  things: z
    .array(map_erase_thing_schema)
    .min(1)
    .max(2 * MAP_ERASE_THINGS_MAX)
    .refine((things) => new Set(things.map(({ ref }) => ref)).size === things.length, 'each is there once'),
  unlisted: count_schema,
  places: z.array(map_erase_place_schema).min(1).max(MAP_ERASE_PLACES_MAX),
  more: count_schema,
  left: z
    .array(map_erase_left_schema)
    .length(MAP_ERASE_LEFT.length)
    .refine((left) => new Set(left.map(({ place }) => place)).size === left.length, 'each is there once'),
  key: key_schema,
});
export type MapPreviewEraseReply = z.infer<typeof map_preview_erase_reply_schema>;

/** What stands where the words were when the field has no room for the marker: one character, which is never longer than what it is put for. */
export const MAP_ERASED_SHORT = '␡';
/** What stands where the words were. */
export const MAP_ERASED_RE = /^\[erased \d{4}-\d\d-\d\d \d\d:\d\d UTC #\d{1,9}(?:\.\d{1,9})?\]$/;
/** 200 for `erase_text`. `places`: how many fields had the words. */
export const map_erase_receipt_schema = z.strictObject({
  ok: z.literal(true),
  project: map_project_id_schema,
  at: count_schema,
  marker: line_schema.regex(MAP_ERASED_RE),
  places: rev_schema,
  everywhere: z.boolean(),
  file: z.enum(MAP_ERASE_FILE),
  replayed: z.boolean(),
});
export type MapEraseReceipt = z.infer<typeof map_erase_receipt_schema>;

/** How many places a stale erase would reach now, 0 when the text is not there any more, and null when the map kept changing. */
export const map_erase_current_schema = z.strictObject({ kind: z.literal('erase'), places: count_schema.nullable() });
/**
 * A refusal of MAP_REFUSALS. `stale_rev`: see `key`. `unknown_ref`: no such thing, nothing is written there, or one of `others` was not in
 * the preview. `bad_transition`: a preview of what
 * is erased already. `off` and `unplaced`: nothing of such a project is read, so nothing of it is erased. `full`: it has all the erases it may have.
 */
export const map_erase_error_schema = z
  .strictObject({ ...map_error_reply_schema.shape, current: map_erase_current_schema.optional() })
  .refine(({ code, current }) => (code === 'stale_rev') === (current !== undefined), { path: ['current'], message: 'a stale revision, and no other refusal, comes with what it is now' });
export type MapEraseError = z.infer<typeof map_erase_error_schema>;

export const map_erase_reply_schemas = { preview_erase: map_preview_erase_reply_schema, erase_text: map_erase_receipt_schema } as const;
