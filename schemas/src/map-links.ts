/** The operator's link inspector on POST /map. Python twin in bridge/tldrack/project_map/hint_routes.py. */
import { z } from 'zod';
import { finding_submission_id_schema, finding_text_schema } from './finding-parts.ts';
import {
  MAP_BASES,
  MAP_EVIDENCE_MAX,
  MAP_PAGE_MAX,
  MAP_REV_MAX,
  MAP_TEXT_MAX,
  MAP_TEXT_RE,
  map_edge_schema,
  map_project_id_schema,
  map_project_schema,
  map_record_id_schema,
  map_ref_schema,
  map_source_id_schema,
} from './project-map.ts';

export const MAP_LINK_OPS = { links: 'operator', correct_link: 'operator' } as const;
export const MAP_LINK_RE = /^[0-9a-f]{64}$/;
export const MAP_LINK_STATES = ['exact', 'suggested', 'confirmed', 'rejected', 'hidden'] as const;
export const MAP_LINK_ACTIONS = ['confirm', 'reject', 'hide', 'undo'] as const;
export const MAP_LINK_TERMS_MAX = 3;

const count = z.int().min(0).max(MAP_REV_MAX);
const selection = { project: map_project_id_schema, record: map_record_id_schema };
const line = map_project_schema.shape.label;
const link = z.string().regex(MAP_LINK_RE);
const distinct = (ids: string[]) => new Set(ids).size === ids.length;

export const map_links_request_schema = z.strictObject({ op: z.literal('links'), ...selection, dismissed: z.boolean() });
export const map_correction_schema = z.strictObject({
  op: z.literal('correct_link'),
  ...selection,
  link,
  action: z.enum(MAP_LINK_ACTIONS),
  if_event: count,
  press: finding_submission_id_schema,
});
export const map_link_schema = z
  .strictObject({
    link,
    from_id: map_ref_schema,
    to_id: map_ref_schema,
    title: line,
    standing: z.enum(MAP_LINK_STATES),
    basis: map_edge_schema.shape.basis,
    terms: z.array(line).max(MAP_LINK_TERMS_MAX),
    why: finding_text_schema(MAP_TEXT_MAX * 4)
      .regex(MAP_TEXT_RE)
      .refine((text) => [...text].length <= MAP_TEXT_MAX && text.trim() === text && !/[\t\n\r]/.test(text)),
    sources: z.array(map_source_id_schema).min(1).max(MAP_EVIDENCE_MAX).refine(distinct),
    event: count,
  })
  .refine(({ from_id, to_id, standing, basis, event }) => {
    if (from_id === to_id || (!event && (standing === 'rejected' || standing === 'hidden'))) return false;
    const bases: readonly string[] = standing === 'exact' ? MAP_BASES.exact : standing === 'confirmed' && !event ? MAP_BASES.confirmed : MAP_BASES.suggested;
    return bases.includes(basis);
  });
export const map_links_reply_schema = z.strictObject({
  ...selection,
  rev: count.min(1),
  links: z
    .array(map_link_schema)
    .max(MAP_PAGE_MAX)
    .refine((rows) => distinct(rows.map((row) => row.link))),
  more: z.boolean(),
});
export const map_correction_reply_schema = z.strictObject({ ok: z.literal(true), event: count.min(1) });

export type MapLink = z.infer<typeof map_link_schema>;
export type MapCorrection = z.infer<typeof map_correction_schema>;
export type MapLinksReply = z.infer<typeof map_links_reply_schema>;
