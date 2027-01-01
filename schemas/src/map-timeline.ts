/** One feature in event time. known_at also limits observations. A file is selected by its project, result and opaque id. */
import { z } from 'zod';
import { map_cited_schema, map_named_feature_schema } from './map-direction.ts';
import { MAP_FEATURES_MAX, map_feature_id_schema } from './map-features.ts';
import {
  MAP_PAGE_MAX,
  MAP_REPLY_MAX,
  MAP_REV_MAX,
  map_project_id_schema,
  map_record_id_schema,
  map_result_schema,
  map_scope_schema,
  map_source_reply_schema,
  map_tree_reply_schema,
} from './project-map.ts';

export const MAP_TIMELINE_OPS = { timeline_at: 'operator' } as const;
export const MAP_FILE_ID_RE = /^file-[0-9a-f]{12}$/;
const count = z.int().min(0).max(MAP_REV_MAX);
const file_id = z.string().regex(MAP_FILE_ID_RE);
const line = map_result_schema.shape.title;
export const map_timeline_request_schema = z
  .strictObject({
    op: z.literal('timeline_at'),
    project: map_project_id_schema,
    feature: map_feature_id_schema.nullable(),
    cutoff: count.nullable(),
    known_at: count.nullable(),
    ref: map_record_id_schema.nullable(),
    file: file_id.nullable(),
  })
  .refine(({ file, ref }) => !file || ref?.startsWith('result-'), 'a file belongs to a result');
export type TimelineRequest = z.infer<typeof map_timeline_request_schema>;

export const map_dated_file_schema = z.strictObject({
  id: file_id,
  path: map_scope_schema.shape.paths.element,
  symbol: map_result_schema.shape.outcome,
});
export const map_moment_schema = z.strictObject({
  source: map_cited_schema,
  observed_at: count,
  recorded: z.boolean(),
  record: map_record_id_schema.nullable(),
  revision: line.nullable(),
  detail: map_result_schema.shape.outcome,
  files: z.array(map_dated_file_schema).max(MAP_REPLY_MAX),
  more: count,
});
export type Moment = z.infer<typeof map_moment_schema>;

export const map_timeline_reply_schema = z
  .strictObject({
    selection: map_timeline_request_schema,
    read_at: count,
    version: count,
    features: z.array(map_named_feature_schema).max(MAP_FEATURES_MAX),
    events: z.array(map_moment_schema).max(MAP_REPLY_MAX),
    gaps: z.array(line).max(MAP_PAGE_MAX),
    tree: map_tree_reply_schema.nullable(),
    excerpt: map_source_reply_schema.shape.excerpt,
  })
  .refine(({ selection, events, features, tree, excerpt, read_at }) => {
    const { project, cutoff, known_at, feature, ref, file } = selection;
    if ((cutoff ?? 0) > read_at || (known_at ?? 0) > read_at || (feature && !features.some((f) => f.id === feature))) return false;
    if (ref && !events.some((e) => e.record === ref && (!file || e.files.some((f) => f.id === file)))) return false;
    if (excerpt && !file) return false;
    if (tree) {
      const page = tree.page;
      if (file || page.selection.project !== project || page.selection.ref !== ref || page.selection.known_at !== known_at) return false;
      if (
        cutoff !== null &&
        (page.records.some((r) => r.effective_at === null || r.effective_at > cutoff) ||
          [...page.sources, ...page.edges].some((r) => r.effective_at !== null && r.effective_at > cutoff))
      )
        return false;
    }
    return events.every((e) => (cutoff === null || (e.source.at !== null && e.source.at <= cutoff)) && (known_at === null || (e.recorded && e.observed_at <= known_at)));
  }, 'evidence belongs to this selection and date');
export type TimelineReply = z.infer<typeof map_timeline_reply_schema>;
