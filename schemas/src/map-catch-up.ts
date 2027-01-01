/**
 * POST /map for the operator. Omit both bounds to refresh the project and read from the reviewed point.
 * Keep the first reply's since, rev and reviewed_rev. Page with that same (since, rev] and next_after as after.
 * Only a press acknowledges through that rev with that reviewed_rev. A gap means the history is incomplete.
 * The operator's last inspection is private to return_point and independent of this read.
 */
import { z } from 'zod';

import { LEAD_STEP_STATES } from './lead.ts';
import {
  MAP_PAGE_DEFAULT,
  MAP_PAGE_MAX,
  MAP_REV_MAX,
  map_edge_schema,
  map_project_id_schema,
  map_project_schema,
  map_record_schema,
  map_ref_schema,
  map_source_id_schema,
  map_source_schema,
  map_decision_schema,
} from './project-map.ts';

export const MAP_CATCH_UP_OPS = { changes_since: 'operator' } as const;
export const MAP_CHANGE_KINDS = [
  'verified',
  'missing',
  'contrary',
  'reversal',
  'decision',
  'idea',
  'question',
  'attempt',
  'active',
  'source',
  'link',
  'activity',
] as const;
export const MAP_CHANGE_ID_RE = /^(?:(?:map|lead)-[1-9][0-9]*|work-[1-9][0-9]*-[A-Za-z][A-Za-z0-9_-]{0,15})$/;
export const DIGEST_LIMIT = 3;

const count = z.int().min(0).max(MAP_REV_MAX);
const revision = count.min(1);
const change_id = z.string().regex(MAP_CHANGE_ID_RE);
export const map_changes_request_schema = z
  .strictObject({
    op: z.literal('changes_since'),
    project: map_project_id_schema,
    limit: z.int().min(1).max(MAP_PAGE_MAX).default(MAP_PAGE_DEFAULT),
    since: count.optional(),
    rev: count.optional(),
    after: change_id.optional(),
  })
  .refine(
    ({ since, rev, after }) =>
      (since === undefined && rev === undefined && after === undefined) || (since !== undefined && rev !== undefined && since <= rev),
    'a further page needs both bounds'
  );
export type MapChangesRequest = z.input<typeof map_changes_request_schema>;

/**
 * Each event occurs once. group is a decision, idea or source, null for unassigned work. line identifies
 * the step within it. state is the step at the upper bound. activity says what happened then.
 * item gives the citation, including the exact record version or edge. previous names the earlier revision.
 * effective_at is unknown when null. A worker question is shown only while open at the cutoff.
 */
export const map_change_schema = z
  .strictObject({
    id: change_id,
    rev: revision,
    previous: revision.nullable(),
    group: map_ref_schema.nullable(),
    line: map_source_id_schema.nullable(),
    state: z.enum(LEAD_STEP_STATES).nullable(),
    kind: z.enum(MAP_CHANGE_KINDS),
    activity: map_project_schema.shape.label.nullable(),
    question: map_decision_schema.shape.detail,
    effective_at: count.nullable(),
    observed_at: count,
    item: z.union([map_source_schema, map_record_schema, map_edge_schema]),
  })
  .refine(({ rev, previous }) => previous === null || previous < rev)
  .refine(({ effective_at, observed_at }) => effective_at === null || effective_at <= observed_at)
  .refine(({ item, rev }) => ('latest' in item ? item.latest === null : item.rev === rev))
  .refine(({ kind, item }) => (kind === 'verified') === ('proof' in item && item.proof.kind !== 'claim'));
export type MapChange = z.infer<typeof map_change_schema>;

/**
 * The digest shows one row per group. Evidence, decisions, ideas and open questions come first, followed by
 * groups with only attempts or active work. Within each tier the newest representative comes first.
 * Both latest rows consider the whole project through rev, even on an empty page.
 */
export const map_changes_reply_schema = z
  .strictObject({
    project: map_project_schema,
    since: count,
    rev: count,
    read_at: count,
    reviewed_rev: count,
    gap: z.boolean(),
    total: count,
    digest: z.array(map_change_schema).max(DIGEST_LIMIT),
    latest_investigation: map_change_schema.nullable(),
    latest_recorded: map_change_schema.nullable(),
    changes: z.array(map_change_schema).max(MAP_PAGE_MAX),
    next_after: change_id.nullable(),
  })
  .refine(({ since, rev }) => since <= rev)
  .refine(({ changes, next_after }) => next_after === null || changes.at(-1)?.id === next_after)
  .refine(({ changes, digest, since, total }) =>
    [changes, digest].every(
      (rows) => rows.length <= total && new Set(rows.map((row) => row.id)).size === rows.length && rows.every((row) => row.rev > since)
    )
  )
  .refine(({ changes, digest, latest_investigation, latest_recorded, project, rev, read_at }) =>
    [...changes, ...digest, latest_investigation, latest_recorded].every(
      (row) => row === null || (row.item.project === project.id && row.rev <= rev && row.observed_at <= read_at)
    )
  );
export type MapChangesReply = z.infer<typeof map_changes_reply_schema>;
