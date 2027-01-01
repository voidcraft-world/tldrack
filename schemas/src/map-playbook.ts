/** A command released by the operator for a project pane. Only the receipt comes back from submission.
 * Its Python twin is bridge/tldrack/project_map/playbook_handoff.py. */
import { z } from 'zod';
import { map_proposal_id_schema } from './map-proposals.ts';
import { MAP_DIGEST_RE, MAP_TEXT_RE, map_project_id_schema } from './project-map.ts';
import { playbook_agent_step_schema, PLAYBOOK_STEPS_MAX, PLAYBOOKS_MAX, playbook_draft_id_schema, playbook_row_schema } from './playbooks.ts';

export const MAP_HANDOFF_RE = /^[0-9a-f]{32}$/;
export const MAP_PLAYBOOK_OPS = {
  playbook_choices: 'operator',
  prepare_playbook_draft: 'operator',
  playbook_receipt: 'operator',
  submit_playbook_draft: 'session',
} as const;

const project = map_project_id_schema;
const handle = z.string().regex(MAP_HANDOFF_RE);
const choice = z.string().regex(MAP_DIGEST_RE);
const { id, rev, title } = playbook_row_schema.shape;
export const choices_request = z.strictObject({ op: z.literal('playbook_choices'), project });
export const prepare_request = z.strictObject({ op: z.literal('prepare_playbook_draft'), project, proposal: map_proposal_id_schema, version: z.number().int().positive(), choice });
export const delivery_request = z.strictObject({ op: z.enum(['playbook_receipt', 'submit_playbook_draft']), project, handle });
export const book_choice = z.strictObject({
  choice, book: id, rev, title: title.regex(MAP_TEXT_RE),
  directory: playbook_agent_step_schema.shape.directory.regex(MAP_TEXT_RE),
});
export type BookChoice = z.infer<typeof book_choice>;
export const choices_reply = z.strictObject({ choices: z.array(book_choice).max(PLAYBOOKS_MAX * PLAYBOOK_STEPS_MAX) });
export const prepared = z.strictObject({ handle });
export const receipt = z.strictObject({ draft: playbook_draft_id_schema.nullable() });
