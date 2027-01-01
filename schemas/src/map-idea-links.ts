/** Only the operator reads these links. The first question is the selected one. Its neighbours share a goal.
 * A link names the press that created it. When a finding is unavailable, the operator can
 * still remove its link without being told which finding or anything about it. */
import { z } from 'zod';
import { finding_submission_id_schema } from './finding-parts.ts';
import { finding_id_schema, finding_state_schema } from './findings.ts';
import { MAP_GOALS_MAX, map_goal_id_schema, map_goal_schema } from './map-goals.ts';
import { MAP_DIGEST_RE, MAP_REPLY_MAX, MAP_REV_MAX, map_abandoned_schema, map_idea_id_schema, map_idea_schema, map_project_id_schema, map_project_schema } from './project-map.ts';

export const MAP_IDEA_LINK_OPS = { idea_links: 'operator', link_idea: 'operator', attach_finding: 'operator', remove_idea_link: 'operator' } as const;
const link = z.string().regex(MAP_DIGEST_RE);
const rev = z.int().min(1).max(MAP_REV_MAX);
const of_idea = { project: map_project_id_schema, idea: map_idea_id_schema };
const change = { ...of_idea, if_rev: rev, press: finding_submission_id_schema };
const line = map_project_schema.shape.label;
const distinct = (ids: string[]) => new Set(ids).size === ids.length;

export const map_idea_links_request_schema = z.strictObject({ op: z.literal('idea_links'), ...of_idea });
export const map_link_idea_schema = z.strictObject({ op: z.literal('link_idea'), ...change, goal: map_goal_id_schema, goal_rev: rev });
export const map_attach_finding_schema = z.strictObject({ op: z.literal('attach_finding'), ...change, finding: finding_id_schema });
export const map_remove_idea_link_schema = z.strictObject({ op: z.literal('remove_idea_link'), ...change, link });
export const map_link_receipt_schema = z.strictObject({ ok: z.literal(true), replayed: z.boolean() });
export const map_linked_finding_schema = z.strictObject({
  id: finding_id_schema,
  state: finding_state_schema,
  title: line,
  actor: line,
  reason: map_abandoned_schema.shape.reason,
});
export const map_finding_link_schema = z.strictObject({ link, finding: map_linked_finding_schema.nullable() });
export const map_goal_question_schema = z.strictObject({
  idea: map_idea_schema,
  goals: z.record(map_goal_id_schema, link),
  findings: z.array(map_finding_link_schema).max(MAP_REPLY_MAX)
    .refine((rows) => distinct(rows.map((row) => row.link)) && distinct(rows.flatMap(({ finding }) => finding ? [finding.id] : []))),
});
export const map_idea_links_schema = z.strictObject({
  ...of_idea,
  goals: z.array(map_goal_schema).max(MAP_GOALS_MAX),
  questions: z.array(map_goal_question_schema).min(1).max(MAP_REPLY_MAX),
  findings_on: z.boolean(),
}).refine(({ project, idea, goals, questions, findings_on }) => {
  const ids = new Set(goals.map((goal) => goal.id));
  return ids.size === goals.length && questions[0]?.idea.id === idea && distinct(questions.map((row) => row.idea.id)) &&
    questions.every((row) => row.idea.project === project && Object.keys(row.goals).every((id) => ids.has(id)) && (findings_on || row.findings.every((entry) => entry.finding === null)));
});

export type MapIdeaLinks = z.infer<typeof map_idea_links_schema>;
