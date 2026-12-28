/**
 * What the snapshot says of a session that holds a step of a playbook run, on its row as `playbook`: ids and the two titles,
 * and no other text of the run. And what it says of every session that works for a playbook, a chat about it too, as
 * `playbook_group`: the head the rack draws them under. A module of its own because the rack page reads it at its first paint, and `playbooks.ts` is
 * many times its size. The ids and the bound of a title are owned here for both.
 */
import { z } from 'zod';

export const PLAYBOOK_TITLE_MAX = 120;
export const PLAYBOOK_ID_RE = /^P-[0-9a-f]{8}$/;
/** Said in full, so that it is never read as a LEAD run's `R0412-0a1b`. */
export const PLAYBOOK_RUN_RE = /^RUN-[0-9a-f]{8}$/;
export const PLAYBOOK_STEP_RE = /^[A-Za-z][A-Za-z0-9_-]{0,15}$/;

export const playbook_id_schema = z.string().regex(PLAYBOOK_ID_RE);
export const playbook_run_id_schema = z.string().regex(PLAYBOOK_RUN_RE);
export const playbook_step_id_schema = z.string().regex(PLAYBOOK_STEP_RE);

/** A title as a row draws it. What the operator may write as one: owned by `playbooks.ts` `title_schema` — see the note there. */
const shown_title_schema = z
  .string()
  .max(PLAYBOOK_TITLE_MAX * 2) // a character is at most two of what this counts
  .regex(/^[^\x00-\x1f\x7f-\x9f\u2028\u2029]+$/);

export const playbook_session_schema = z.strictObject({
  run: playbook_run_id_schema,
  playbook: playbook_id_schema,
  step: playbook_step_id_schema,
  /** The playbook's. */
  title: shown_title_schema,
  step_title: shown_title_schema,
});
export type PlaybookSession = z.infer<typeof playbook_session_schema>;

export const playbook_group_schema = z.strictObject({
  playbook: playbook_id_schema,
  /** As the playbook has it now. A run at work keeps the title it began with, on the rows of its steps. */
  title: shown_title_schema,
  /** The open run, else the newest one that a session of the group holds a step of. A skipped step is in neither number. */
  run: z
    .strictObject({ id: playbook_run_id_schema, done: z.number().int().nonnegative(), total: z.number().int().nonnegative() })
    .optional(),
});
export type PlaybookGroup = z.infer<typeof playbook_group_schema>;
