/**
 * One approved text of `map-proposals.ts` on its way to the plan step that it is for. This file owns the shapes.
 * `bridge/tldrack/project_map/handoff.py` is its Python twin, and one exchange defines both: tests/fixtures/map-handoff.json. Who may have
 * what, and what has to hold when the note is written: owned by that module, see the note there.
 *
 * - **Neither op changes anything.** `show_note` is for the operator's page, `take_note` for `tldrack plan note --handoff <ref>`. Only that
 *   command writes, in the plan's own file, and only because the operator ran it.
 * - **`ref` is the `key` of the approval.** A session has it only from the operator, and it says nothing of the text or the plan.
 * - **`text` is there while nothing of the approval is broken.** A session is never told what is. `line` is the digest of the text as one line
 *   of a plan's notes, so that a note that is there already is known without it.
 * - **`path` null: the rack will not name the file**, because its path could not be in a prompt. The operator names it then.
 *
 * They are ops of `POST /map` (`project-map.ts`), with the refusals of that, and strict like all of it.
 */
import { z } from 'zod';

import { map_goal_schema } from './map-goals.ts';
import { MAP_PROPOSAL_EVIDENCE_MAX, map_proposal_evidence_schema, map_proposal_id_schema, map_proposal_schema, map_target_option_schema, map_target_schema } from './map-proposals.ts';
import { map_project_id_schema, map_project_schema } from './project-map.ts';

/** Who may ask them: see `MAP_OPS`. */
export const MAP_HANDOFF_OPS = { show_note: 'operator', take_note: 'session' } as const;

const { at: count_schema } = map_goal_schema.shape;
const digest_schema = map_target_schema.shape.revision;

export const map_show_note_request_schema = z.strictObject({ op: z.literal('show_note'), project: map_project_id_schema, proposal: map_proposal_id_schema });
export const map_take_note_request_schema = z.strictObject({ op: z.literal('take_note'), ref: digest_schema });
export const map_handoff_request_schema = z.discriminatedUnion('op', [map_show_note_request_schema, map_take_note_request_schema]);
export type MapHandoffRequest = z.infer<typeof map_handoff_request_schema>;

/** The step as the rack has it now, in any state. */
export const map_note_step_schema = z.strictObject({
  plan_title: map_target_option_schema.shape.plan_title,
  title: map_target_option_schema.shape.title,
  state: map_target_schema.shape.state,
});

/** 200 for `show_note`. `evidence`: what it rests on as that reads now, empty when nobody can say. `step` null: it is for a new plan, or is gone. */
export const map_show_note_reply_schema = z
  .strictObject({
    project: map_project_schema,
    rev: count_schema,
    read_at: count_schema,
    proposal: map_proposal_schema,
    evidence: z.array(map_proposal_evidence_schema).max(MAP_PROPOSAL_EVIDENCE_MAX),
    step: map_note_step_schema.nullable(),
  })
  .superRefine(({ proposal, evidence, step }, ctx) => {
    const issue = (path: string[], message: string) => ctx.addIssue({ code: 'custom', path, message });
    if (proposal.act !== 'approve') return issue(['proposal', 'act'], 'is an approval');
    if (!evidence.length && !proposal.broken.length) return issue(['evidence'], 'is there while the approval holds');
    if (step && !proposal.target) issue(['step'], 'is of a text that was approved for a step');
  });
export type MapShowNoteReply = z.infer<typeof map_show_note_reply_schema>;

/** A path that may be in a prompt: `bridge/tldrack/plan_ask.py` `path_for_prompt`. */
const path_schema = z
  .string()
  .max(512)
  .regex(/^\/[\p{L}\p{N} ._/+@%,=~-]*$/u)
  .refine((path) => path.trim() === path);

/** 200 for `take_note`. */
export const map_take_note_reply_schema = z
  .strictObject({
    project: map_project_id_schema,
    plan: map_target_option_schema.shape.plan,
    path: path_schema.nullable(),
    step: map_target_option_schema.shape.step,
    revision: digest_schema,
    line: digest_schema.nullable(),
    text: map_target_schema.shape.notes,
  })
  .refine(({ line, text }) => text === null || line !== null, { path: ['line'], message: 'is that of the text' });
export type MapTakeNoteReply = z.infer<typeof map_take_note_reply_schema>;

export const map_handoff_reply_schemas = { show_note: map_show_note_reply_schema, take_note: map_take_note_reply_schema } as const;
