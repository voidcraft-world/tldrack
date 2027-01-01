/**
 * POST /map from a session's pane. The repository comes only from that pane.
 * Rows are fallible data. Each names a record or assignment, a source behind it and why it matched.
 * bridge/tldrack/project_map/near_routes.py checks the same exchange.
 */
import { z } from 'zod';

import { finding_text_schema } from './finding-parts.ts';
import { MAP_TEXT_RE, map_project_id_schema, map_ref_schema, map_scope_schema, map_source_id_schema } from './project-map.ts';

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

const total = Object.values(MAP_NEAR_LIMITS).reduce<number>((count, n) => count + n, 0);
export const map_near_reply_schema = z.strictObject({
  project: map_project_id_schema,
  rows: z.array(map_near_row_schema).max(total).superRefine((rows, ctx) => {
    const left = { ...MAP_NEAR_LIMITS };
    rows.forEach(({ kind }, i) => {
      if (--left[kind] < 0) ctx.addIssue({ code: 'custom', path: [i], message: 'too many rows of this kind' });
    });
  }),
});
export type MapNearReply = z.infer<typeof map_near_reply_schema>;
