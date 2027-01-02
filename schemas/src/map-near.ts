/**
 * POST /map from a session's pane. The repository comes only from that pane.
 * Rows are fallible data. Each names a record or assignment, a source behind it and why it matched.
 * bridge/tldrack/project_map/near_routes.py checks the same exchange.
 */
import { z } from 'zod';

import { finding_text_schema } from './finding-parts.ts';
import { MAP_SEARCH_LOOK_MAX, MAP_TEXT_RE, map_project_schema, map_project_id_schema, map_record_id_schema, map_ref_schema, map_scope_schema, map_source_id_schema } from './project-map.ts';

export const MAP_NEAR_OPS = { near: 'reader' } as const;
export const MAP_NEAR_LIMITS = { tried: 2, contrary: 1, decided: 1, open: 1, active: 2, question: 1, check: 2 } as const;
export const MAP_NEAR_TEXT_BYTES = 232;
export const MAP_NEAR_WHY_BYTES = 64;
/** Includes the CLI's labels, citations, separators and final newline. */
export const MAP_NEAR_MAX_BYTES = 4096;

export const map_near_request_schema = z.strictObject({ op: z.literal('near'), path: map_scope_schema.shape.paths.element });
export type MapNearRequest = z.infer<typeof map_near_request_schema>;

type Kind = keyof typeof MAP_NEAR_LIMITS;
const line = (bytes: number) => finding_text_schema(bytes).regex(MAP_TEXT_RE).refine((text) => !/[\t\n\r]/.test(text) && text.trim() === text);
export const map_near_row_schema = z.strictObject({
  kind: z.enum(Object.keys(MAP_NEAR_LIMITS) as Kind[]),
  ref: map_ref_schema,
  source: map_source_id_schema,
  why: line(MAP_NEAR_WHY_BYTES),
  text: line(MAP_NEAR_TEXT_BYTES),
});
export type MapNearRow = z.infer<typeof map_near_row_schema>;

function bounded_rows<T extends z.ZodType<{ kind: string }>>(row: T, limits: Record<string, number>) {
  const total = Object.values(limits).reduce((count, n) => count + n, 0);
  return z.array(row).max(total).superRefine((rows, ctx) => {
    const left = { ...limits };
    rows.forEach(({ kind }, i) => {
      if (--left[kind]! < 0) ctx.addIssue({ code: 'custom', path: [i], message: 'too many rows of this kind' });
    });
  });
}

export const map_near_reply_schema = z.strictObject({
  project: map_project_id_schema,
  rows: bounded_rows(map_near_row_schema, MAP_NEAR_LIMITS),
});
export type MapNearReply = z.infer<typeof map_near_reply_schema>;

/** The pane's on-demand review (bridge/tldrack/project_map/review.py). Only the open count in the visible window. */
export const MAP_REVIEW_OPS = { review: 'reader' } as const;
export const MAP_REVIEW_LIMITS = { result: 2, decision: 1, duplicate: 2, stale: 1, changed: 2, check: 3, open: 1 } as const;
export const map_review_request_schema = z.strictObject({ op: z.literal('review') });
export const map_review_row_schema = z.strictObject({
  kind: z.enum(Object.keys(MAP_REVIEW_LIMITS) as (keyof typeof MAP_REVIEW_LIMITS)[]),
  ref: map_record_id_schema,
  source: map_source_id_schema,
  related: map_record_id_schema.nullable(),
  text: line(MAP_NEAR_TEXT_BYTES),
});
export const map_review_reply_schema = z.strictObject({
  project: map_project_id_schema,
  open: z.int().min(0).max(MAP_SEARCH_LOOK_MAX),
  rows: bounded_rows(map_review_row_schema, MAP_REVIEW_LIMITS),
});
export type MapReviewReply = z.infer<typeof map_review_reply_schema>;

/** Text lookup in the same pane-visible evidence as near. The count is windowed. */
export const MAP_RECALL_OPS = { recall: 'reader' } as const;
export const map_recall_request_schema = z.strictObject({
  op: z.literal('recall'),
  text: map_project_schema.shape.label,
  kind: z.enum(['all', 'decision', 'idea', 'result']),
  related: z.boolean(),
  semantic: z.boolean().optional(),
}).refine((request) => !request.semantic || request.related);
export const map_recall_reply_schema = z.strictObject({
  project: map_project_id_schema,
  matches: z.int().min(0).max(MAP_SEARCH_LOOK_MAX),
  rows: z.array(map_near_row_schema.extend({
    kind: z.enum(['decision', 'idea', 'result']),
    ref: map_record_id_schema,
  })).max(20),
  embedded: z.int().min(0).max(128).optional(),
}).refine(({ matches, rows }) => rows.length === Math.min(20, matches)
  && new Set(rows.map((row) => row.ref)).size === rows.length
  && rows.every((row) => row.ref.startsWith(row.kind + '-')));
