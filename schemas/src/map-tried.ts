/**
 * What one result of the map was tried against, for the operator alone: the findings, the reviews and the lessons of the runs on its
 * tree, each with its verdict, the reason for that and what both rest on. This file owns the shapes and what a page may send.
 * `bridge/tldrack/project_map/tried_wire.py` is its Python twin, and one exchange defines both: tests/fixtures/map-tried.json. How a row
 * is found: owned by `bridge/tldrack/project_map/review_sources.py`, see the note there.
 *
 * - **It is no part of the tree's reply, and none of its ids is an id of the map.** A worker and a LEAD read the tree too, and must not
 *   even learn that there is something here: owned by `bridge/tldrack/project_map/visibility.py`, see the note there. So this is an op of
 *   its own, a page asks for it with the decision secret, and no session's pane is answered.
 * - **A page asks for it after it drew the tree**, with the `rev` and the `known_at` of that. It opens no run and stores nothing, so to
 *   look at it changes nothing that anybody else sees.
 * - **`about` is the step or the run on that tree** which the row is of. `id` opens the row on the page of its own kind.
 * - **`standing` is about the revision.** `current`: what the row is of is what the step delivered. `stale`: that was another one, so the
 *   row says nothing of what was merged. `unknown`: one of the two is not recorded. A lesson is always that: it is of a whole run.
 * - **A kind that is not there says why** (`coverage`), as the map's own do: `off` is a switch, `none_recorded` is that there is none.
 *
 * It is an op of `POST /map` (`project-map.ts`), with the refusals of that, and strict like all of it.
 */
import { z } from 'zod';

import { FINDING_REVISION_RE, FINDING_STATES, finding_id_schema, finding_link_schema, finding_text_schema } from './findings.ts';
import { LESSON_VERDICTS, lesson_id_schema } from './lessons.ts';
import {
  MAP_REV_MAX,
  MAP_TEXT_RE,
  map_coverage_schema,
  map_project_id_schema,
  map_project_schema,
  map_record_id_schema,
  map_result_schema,
  map_selection_schema,
  map_source_id_schema,
} from './project-map.ts';
import { REVIEW_VERDICTS, review_id_schema } from './reviews.ts';

/** Who may ask it: see `MAP_OPS`. */
export const MAP_TRIED_OPS = { tried: 'operator' } as const;
export const MAP_TRIED_KINDS = ['finding', 'review', 'lesson'] as const;
export type MapTriedKind = (typeof MAP_TRIED_KINDS)[number];
export const MAP_TRIED_STANDINGS = ['current', 'stale', 'unknown'] as const;
export const MAP_TRIED_MAX = 50;
export const MAP_TRIED_CITED_MAX = 10;
export const MAP_TRIED_EXCERPT_MAX = 1000;

const at_schema = z.int().min(0).max(MAP_REV_MAX);
const rev_schema = z.int().min(1).max(MAP_REV_MAX);
const result_id_schema = map_record_id_schema.startsWith('result-');
const words_schema = map_result_schema.shape.outcome.unwrap();
const label_schema = map_result_schema.shape.title;
const excerpt_schema = finding_text_schema(MAP_TRIED_EXCERPT_MAX * 4)
  .regex(MAP_TEXT_RE)
  .refine((text) => [...text].length <= MAP_TRIED_EXCERPT_MAX, `at most ${MAP_TRIED_EXCERPT_MAX} characters`);

/** `rev` and `known_at` are those of the tree that is on the page. */
export const map_tried_request_schema = z.strictObject({
  op: z.literal('tried'),
  project: map_project_id_schema,
  ref: result_id_schema,
  known_at: at_schema.nullable(),
  rev: rev_schema,
});
export type MapTriedRequest = z.infer<typeof map_tried_request_schema>;

/**
 * What a verdict rests on, in the words it was read in. `source`: that is on the tree too. `text` is null when only its name was kept,
 * and `cut` says that there is more of it. `link` is a link to look at, and no proof of anything.
 */
export const map_tried_citation_schema = z.strictObject({
  source: map_source_id_schema.nullable(),
  label: label_schema,
  text: excerpt_schema.nullable(),
  cut: z.boolean(),
  link: finding_link_schema.nullable(),
});
export type MapTriedCitation = z.infer<typeof map_tried_citation_schema>;

const row_fields = <Kind extends MapTriedKind, Id extends z.ZodType, Verdict extends z.ZodType>(kind: Kind, id: Id, verdict: Verdict) =>
  z.strictObject({
    kind: z.literal(kind),
    id,
    about: map_source_id_schema,
    /** What was reported, checked or tried. */
    what: words_schema,
    verdict,
    /** Why the verdict is that. Null: nobody said. */
    reason: words_schema.nullable(),
    /** When it was reported, when the review ended, or when the lesson was drafted. */
    at: at_schema,
    revision: z.string().regex(FINDING_REVISION_RE).nullable(),
    standing: z.enum(MAP_TRIED_STANDINGS),
    citations: z.array(map_tried_citation_schema).max(MAP_TRIED_CITED_MAX),
  });

/** One row. A verdict is in the words of its own kind: where the operator left a finding, what a reviewer said, whether it helped. */
export const map_tried_row_schema = z
  .discriminatedUnion('kind', [
    row_fields('finding', finding_id_schema, z.enum(FINDING_STATES)),
    row_fields('review', review_id_schema, z.enum(REVIEW_VERDICTS)),
    row_fields('lesson', lesson_id_schema, z.enum(LESSON_VERDICTS)),
  ])
  .refine(({ standing, revision }) => standing !== 'current' || revision !== null, { path: ['standing'], message: 'only a revision is current' });
export type MapTriedRow = z.infer<typeof map_tried_row_schema>;

export const map_tried_area_schema = z
  .strictObject({ kind: z.enum(MAP_TRIED_KINDS), ...map_coverage_schema.shape })
  .superRefine(({ state, reason }, ctx) => {
    const wrong = map_coverage_schema.safeParse({ state, reason });
    if (!wrong.success) ctx.addIssue({ code: 'custom', path: wrong.error.issues[0]!.path, message: wrong.error.issues[0]!.message });
  });
export type MapTriedArea = z.infer<typeof map_tried_area_schema>;

/** 200 for `tried`. The newest row is first, and `cut` says that there are more than a reply can hold. */
export const map_tried_reply_schema = z
  .strictObject({
    project: map_project_schema,
    selection: map_selection_schema,
    rev: rev_schema,
    read_at: at_schema,
    rows: z.array(map_tried_row_schema).max(MAP_TRIED_MAX),
    coverage: z.array(map_tried_area_schema).max(MAP_TRIED_KINDS.length),
    cut: z.boolean(),
  })
  .superRefine(({ project, selection, rows, coverage }, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    if (selection.project !== project.id) return issue(['selection', 'project'], 'the project that was asked about');
    if (!result_id_schema.safeParse(selection.ref).success) return issue(['selection', 'ref'], 'a result');
    if (coverage.length !== MAP_TRIED_KINDS.length || coverage.some(({ kind }, i) => kind !== MAP_TRIED_KINDS[i])) return issue(['coverage'], 'each kind once, in their order');
    const looked = new Set(coverage.filter(({ state }) => state === 'covered' || state === 'partial').map(({ kind }) => kind));
    for (const [i, row] of rows.entries()) {
      if (selection.known_at !== null && row.at > selection.known_at) return issue(['rows', i, 'at'], 'not after what was known');
      if (i > 0 && row.at > rows[i - 1]!.at) return issue(['rows', i, 'at'], 'newest first');
      if (!looked.has(row.kind)) return issue(['rows', i, 'kind'], 'of a kind that was looked at');
    }
  });
export type MapTriedReply = z.infer<typeof map_tried_reply_schema>;
