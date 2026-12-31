/**
 * Where the operator left a project of the map, so that they can go on from there: the last thing they opened, and how far they
 * reviewed what there is. This file owns the shapes and what a page may send. `bridge/tldrack/project_map/return_routes.py` is its
 * Python twin, and one exchange defines both: tests/fixtures/map-return.json. How a point is kept: owned by
 * `bridge/tldrack/project_map/return_point.py`, see the note there.
 *
 * - **Two points, moved apart.** `focus` is one source or record. `reviewed` is a revision of the project.
 * - **A page moves one only on a press of its own.** To open a question or a piece of evidence is one. To mark a batch as reviewed is
 *   another. To draw something, to hover over it, to restore a place, a tab in the background and a result that arrives are none.
 * - **Each point has a `rev` of its own**, that counts its moves, and 0 when it never had one. A move names the one that was read.
 *   Else it is `stale_rev`: another tab moved it, or this request was sent late. It is not sent again without asking for the point.
 *   The same move twice is one, and `replayed`.
 * - **What a point holds is told by `return_point` alone**, which looks at it again first. A move and a refusal say only how the point
 *   stands. They are the operator's alone: no session is told where somebody looked.
 *
 * They are ops of `POST /map` (`project-map.ts`), with the refusals of that, and strict like all of it.
 */
import { z } from 'zod';

import { MAP_REV_MAX, map_error_reply_schema, map_project_id_schema, map_project_schema, map_record_schema, map_ref_schema, map_source_schema } from './project-map.ts';

export const MAP_RETURN_POINTS = ['focus', 'reviewed'] as const;
export type MapReturnPointName = (typeof MAP_RETURN_POINTS)[number];

/** Whether what is in focus has moved on. `unknown`: nothing newer is stored, and nobody can tell what it is at. */
export const MAP_RETURN_CHANGES = ['same', 'changed', 'unknown'] as const;

const at_schema = z.int().min(0).max(MAP_REV_MAX);
const rev_schema = z.int().min(1).max(MAP_REV_MAX);
const count_schema = z.int().min(0).max(MAP_REV_MAX);
const point_schema = z.enum(MAP_RETURN_POINTS);

// ── Requests ──────────────────────────────────────────────────────────────────────────────────────────────────

/** Both points as they are. It reads the run of what is in focus again, as opening that does. */
export const map_return_request_schema = z.strictObject({ op: z.literal('return_point'), project: map_project_id_schema });
/**
 * The operator opened `ref`. `rev` and `known_at` are those of the reply it was opened from (`select`): the bridge takes the revision
 * of the thing itself from them.
 */
export const map_remember_request_schema = z.strictObject({
  op: z.literal('remember_focus'),
  project: map_project_id_schema,
  if_rev: count_schema,
  ref: map_ref_schema,
  rev: rev_schema,
  known_at: at_schema.nullable(),
});
/** The operator reviewed everything up to `through`: the `rev` of the view that they had, never the newest there is by now. It goes on, and only `undo_return` takes it back. */
export const map_acknowledge_request_schema = z.strictObject({ op: z.literal('acknowledge_through'), project: map_project_id_schema, if_rev: count_schema, through: rev_schema });
/**
 * `undo_return`: what the point held before the last move, and again to take that back. `clear_return`: nothing, which can be undone.
 * `forget_return`: nothing, and nothing to undo. It is taken for a project that is off or that moved, too.
 */
export const map_change_return_request_schema = z.strictObject({
  op: z.enum(['undo_return', 'clear_return', 'forget_return']),
  project: map_project_id_schema,
  point: point_schema,
  if_rev: count_schema,
});

/** Who may ask each: see `MAP_OPS`. */
export const MAP_RETURN_OPS = {
  return_point: 'operator',
  remember_focus: 'operator',
  acknowledge_through: 'operator',
  undo_return: 'operator',
  clear_return: 'operator',
  forget_return: 'operator',
} as const;
export type MapReturnOp = keyof typeof MAP_RETURN_OPS;
export const map_return_any_request_schema = z.discriminatedUnion('op', [
  map_return_request_schema,
  map_remember_request_schema,
  map_acknowledge_request_schema,
  map_change_return_request_schema,
]);
export type MapReturnRequest = z.infer<typeof map_return_any_request_schema>;

// ── Replies ───────────────────────────────────────────────────────────────────────────────────────────────────

const item_schema = z.union([map_source_schema, map_record_schema]);

/**
 * What is in focus. `rev`: the project's revision that made it what was looked at. `at`: when it was opened. `seen` is the thing as it
 * was then, `now` as it is, and `history` of a record has what is between them.
 */
export const map_focus_schema = z
  .strictObject({ ref: map_ref_schema, rev: rev_schema, known_at: at_schema.nullable(), at: at_schema, seen: item_schema, now: item_schema, changed: z.enum(MAP_RETURN_CHANGES) })
  .refine(({ ref, seen }) => seen.id === ref, { path: ['seen', 'id'], message: 'what is in focus' })
  .refine(({ ref, now }) => now.id === ref, { path: ['now', 'id'], message: 'what is in focus' })
  .refine(({ known_at, seen }) => known_at === null || seen.observed_at <= known_at, { path: ['seen', 'observed_at'], message: 'nothing is seen from before it was known' })
  .refine(({ rev, seen }) => !('rev' in seen) || seen.rev === rev, { path: ['seen', 'rev'], message: 'as it was looked at' })
  .refine(({ rev, now }) => !('rev' in now) || now.rev >= rev, { path: ['now', 'rev'], message: 'nothing goes back' })
  .refine(({ rev, now, changed }) => !('rev' in now) || (now.rev > rev) === (changed === 'changed'), { path: ['changed'], message: 'a record that has a later revision changed' });
export type MapFocus = z.infer<typeof map_focus_schema>;

const standing_fields = { rev: count_schema, can_undo: z.boolean() };
const NEVER = { path: ['rev'], message: 'a point that never moved holds nothing' };

/** `lost`: what was in focus is no longer the project's, so it was discarded. */
export const map_focus_state_schema = z
  .strictObject({ ...standing_fields, lost: z.boolean(), point: map_focus_schema.nullable() })
  .refine(({ rev, can_undo, lost, point }) => rev > 0 || (!can_undo && !lost && point === null), NEVER)
  .refine(({ lost, point }) => !lost || point === null, { path: ['lost'], message: 'what is lost is not shown' });
/** `through`: the last revision of the project that is reviewed. */
export const map_reviewed_schema = z.strictObject({ through: rev_schema, at: at_schema });
export const map_reviewed_state_schema = z
  .strictObject({ ...standing_fields, point: map_reviewed_schema.nullable() })
  .refine(({ rev, can_undo, point }) => rev > 0 || (!can_undo && point === null), NEVER);

/** 200 for `return_point`. `rev` is the project's newest revision: what is past `reviewed.point.through` is new. */
export const map_return_reply_schema = z
  .strictObject({ project: map_project_schema, rev: count_schema, read_at: at_schema, focus: map_focus_state_schema, reviewed: map_reviewed_state_schema })
  .superRefine(({ project, rev, focus, reviewed }, ctx) => {
    const issue = (path: string[], message: string) => ctx.addIssue({ code: 'custom', path, message });
    for (const name of ['seen', 'now'] as const) {
      const item = focus.point?.[name];
      if (item !== undefined && item.project !== project.id) return issue(['focus', 'point', name, 'project'], 'one project at a time');
    }
    if (focus.point !== null && focus.point.rev > rev) return issue(['focus', 'point', 'rev'], 'not newer than the project');
    const now = focus.point?.now;
    if (now !== undefined && 'rev' in now && now.rev > rev) return issue(['focus', 'point', 'now', 'rev'], 'not newer than the project');
    if (reviewed.point !== null && reviewed.point.through > rev) return issue(['reviewed', 'point', 'through'], 'not newer than the project');
  });
export type MapReturnReply = z.infer<typeof map_return_reply_schema>;

/** 200 for every other op: how the point stands after it. `replayed`: it already was like that, and nothing was kept. */
export const map_moved_reply_schema = z.strictObject({ ok: z.literal(true), point: point_schema, ...standing_fields, replayed: z.boolean() });
export type MapMovedReply = z.infer<typeof map_moved_reply_schema>;

export const map_return_reply_schemas = {
  return_point: map_return_reply_schema,
  remember_focus: map_moved_reply_schema,
  acknowledge_through: map_moved_reply_schema,
  undo_return: map_moved_reply_schema,
  clear_return: map_moved_reply_schema,
  forget_return: map_moved_reply_schema,
} as const satisfies Readonly<Record<MapReturnOp, z.ZodType>>;

// ── Refusals ──────────────────────────────────────────────────────────────────────────────────────────────────

/** A point as a refusal has it. */
export const map_return_current_schema = z.strictObject({ kind: z.literal('return_point'), point: point_schema, ...standing_fields });
/**
 * A refusal of MAP_REFUSALS. `unknown_ref`: the project has no such thing, or no longer. `ahead`: that revision is still to come.
 * `bad_transition`: more than `through` is reviewed already, or there is nothing to undo. `current` comes with `stale_rev`.
 */
export const map_return_error_schema = z
  .strictObject({ ...map_error_reply_schema.shape, current: map_return_current_schema.optional() })
  .refine(({ code, current }) => (code === 'stale_rev') === (current !== undefined), { path: ['current'], message: 'a stale revision, and no other refusal, comes with what it is now' })
  .refine(({ code, reason }) => (code === 'unplaced') === (reason !== undefined), { path: ['reason'], message: 'an unplaced project, and no other refusal, comes with why' });
export type MapReturnError = z.infer<typeof map_return_error_schema>;
