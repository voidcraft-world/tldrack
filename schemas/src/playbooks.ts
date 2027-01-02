/**
 * Playbooks: procedures the operator repeats, drawn once as steps on a board and run again with a note. This file owns the
 * shapes, the bounds, the state changes and the rules between them. `bridge/tldrack/playbooks/wire.py` is its Python twin.
 * Both replay tests/fixtures/playbooks-exchange.json: every request, reply, refusal and state change there is.
 *
 * What is stored:
 *
 * - **Playbook, step, playbook run.** A *playbook* is a body (`playbook_body_schema`) with an id and a `rev`. Its *steps*
 *   are an agent's work in one directory, or YOU: something only the operator does. A *playbook run* is one pass through
 *   it, and has nothing to do with a LEAD run. It keeps a copy of the whole body, so a later edit never changes a run.
 * - **A body is written short and kept whole.** What a request leaves out of a body gets its default, and a step with no
 *   position is laid out (`playbook_laid_out`). Optional additions can stay absent on existing versions.
 * - **An order, not a schedule.** A step starts once every step in its `after` is settled. Which steps can go side by side
 *   (`playbook_waves`) is worked out from that and never stored.
 * - **A loop repeats steps of one run** (`again`, `playbook_loops`): its last step says whether another round is needed. `after`
 *   stays without a loop, so the order and the waves are those of one round. RUN approves the most rounds a loop may take.
 * - **A step's id is for good.** What a run learned finds its step again by id, so a page never gives a used id to a new step.
 * - **A playbook's `rev`** goes up by one with every version, and a body that is there already writes none. So a save or an
 *   undo sent twice is no conflict: the second one changes nothing and answers with the playbook, whatever its `if_rev`.
 * - **Versions are kept, and quick edits are one version.** A save takes the place of the version before it when
 *   `playbook_folds` says so. The rev still goes up, so a list of versions can skip a number. Nothing else ever goes.
 * - **A run that is over never changes**, whatever its steps were doing. STOP starts nothing more and moves no step: a
 *   session that is at work stays, and its next verb is refused with `run_over`.
 *
 * Who asks, and for what:
 *
 * - **The operator's page** POSTs an *action* to PLAYBOOKS_ACTION_ROUTE, with the decision secret. `run` starts agents that
 *   may merge and push, and nothing but this action starts a playbook run.
 * - **A step's agent** POSTs a *verb* to PLAYBOOK_STEP_ROUTE. It is known by its pane, then its lineage, then the one step
 *   that holds that lineage. A verb from the session of a `starting` step proves that it is up, so the step runs from then on.
 * - **Any rack session** may POST a *draft* to PLAYBOOK_DRAFT_ROUTE. A draft cannot run. Only `accept` makes it a playbook.
 * - **Who is never in a request.** Requests are strict, so one that names a session, an author, a step's holder or a state
 *   that the bridge keeps is refused.
 * - **`if_rev` is the rev of what the action is about.** For a playbook that is its own, for `stop` and `close_sessions`
 *   the run's, for a step its own. So a press is not refused because some other step moved, or because an agent added a
 *   line: sub-steps and caveats move no rev. A stale one gets a 409 with the playbook or the run as it stands.
 * - **Text is data.** Every note, question, sub-step, caveat and result is bounded and is drawn as text. They are answered
 *   on these routes only: never in a refusal, the snapshot, an event, a log or a phone push. The titles of a playbook and a
 *   step may be on a session's row (`playbook_session_schema`).
 *
 * `needs` is what a step waits for beyond its turn. It is read from the live sessions for each reply, and never stored.
 * Every time is in whole seconds since the epoch, on the bridge's clock.
 */
import { z } from 'zod';

import { FINDING_ERROR_MAX, finding_paged, finding_text_schema } from './findings.ts';
import { launch_directory_schema } from './launch-directories.ts';
import { LESSON_LINE_RE } from './lessons.ts';
import { PLAYBOOK_TITLE_MAX, playbook_id_schema, playbook_run_id_schema, playbook_step_id_schema as step_id_schema } from './playbook-session.ts';
import { session_lineage_schema } from './session-lineage.ts';
import { MEMORY_REV_MAX, type MemoryValue, memory_author_schema, memory_value_bytes, query_fields, query_string } from './shared-memory.ts';

/** The ids, a title's bound and what a session's row says of its step: owned by `playbook-session.ts` — see the note there. */
export * from './playbook-session.ts';

export const PLAYBOOK_FORMAT = 'tldrack-playbook/1';

// ── Bounds ────────────────────────────────────────────────────────────────────────────────────────────────────
// Over a bound is a refusal, never a silent cut. A character is a Unicode code point, as Python counts.

export const PLAYBOOK_STEPS_MAX = 40;
export const PLAYBOOK_SUMMARY_MAX = 1000;
export const PLAYBOOK_INSTRUCTION_MAX = 4000;
export const PLAYBOOK_DIRECTORY_MAX = 4096;
export const PLAYBOOK_SKILLS_MAX = 6;
/** Known caveats of one step, and its usual sub-steps: so many of each. */
export const PLAYBOOK_LINES_MAX = 20;
/** Every one-line text: a caveat, a sub-step, a question, a result. One bound, so that what a run learned always fits. */
export const PLAYBOOK_LINE_MAX = 500;
/** The operator's note for a run, and the one for each step. */
export const PLAYBOOK_NOTE_MAX = 2000;
/** How far from the middle of the board a step can be, each way. */
export const PLAYBOOK_POSITION_MAX = 100_000;
/** The room a step takes when it is laid out: one column for each wave, one row for each step in it. */
export const PLAYBOOK_COLUMN = 320;
export const PLAYBOOK_ROW = 160;
/** What an agent adds to its step in one run. */
export const PLAYBOOK_SUB_STEPS_MAX = 40;
export const PLAYBOOK_CAVEATS_MAX = 20;
/** The rounds of a loop, the first pass among them. One round is no loop. */
export const PLAYBOOK_ROUNDS_MIN = 2;
export const PLAYBOOK_ROUNDS_MAX = 10;
/** Sessions of one playbook run at work at once. */
export const PLAYBOOK_SESSIONS_MAX = 3;
/** One body as compact UTF-8 JSON, with every field. */
export const PLAYBOOK_MAX_BYTES = 256 * 1024;
/** A `POST` to any of the routes, with room for a client that escapes every character. */
export const PLAYBOOK_POST_MAX_BYTES = 1024 * 1024;
/** Saves of the operator's that follow each other this closely are one version. */
export const PLAYBOOK_FOLD_SECONDS = 10 * 60;
/**
 * What the store holds. Nothing is ever dropped to make room: past a cap, what would add to it is refused (`full`). How a
 * step or a run ends is never refused for room.
 */
export const PLAYBOOKS_MAX = 200;
/** Of each playbook, so that one that is full never stops another from being saved. */
export const PLAYBOOK_VERSIONS_MAX = 1000;
export const PLAYBOOK_RUNS_MAX = 2000;
export const PLAYBOOK_DRAFTS_MAX = 20;
export const PLAYBOOK_STORE_MAX_BYTES = 256 * 1024 * 1024;
/** Items one KEEP takes. A longer list takes another press. */
export const PLAYBOOK_KEEP_MAX = 200;
/** What DESCRIBE IT takes: as NEW PLAN's `about` does. */
export const PLAYBOOK_ABOUT_MAX = 20_000;
export const PLAYBOOK_RUNS_PAGE_DEFAULT = 20;
export const PLAYBOOK_RUNS_PAGE_MAX = 50;
/** Versions in one detail reply; `before` reads further back. */
export const PLAYBOOK_VERSIONS_PAGE = 50;
export const PLAYBOOK_SKILLS_SHOWN = 500;

// ── Routes ────────────────────────────────────────────────────────────────────────────────────────────────────

/** GET: the list, one playbook, one version, one run, a page of past runs, or one draft. */
export const PLAYBOOKS_ROUTE = '/playbooks';
/** GET: the skills a session started in one saved directory would have. */
export const PLAYBOOKS_SKILLS_ROUTE = '/playbooks/skills';
/** POST: the operator's actions, with the decision secret. */
export const PLAYBOOKS_ACTION_ROUTE = '/playbooks/action';
/** POST: the verbs of a step's agent, known by its pane. */
export const PLAYBOOK_STEP_ROUTE = '/playbook/step';
/** POST: a draft from any rack session, known by its pane. */
export const PLAYBOOK_DRAFT_ROUTE = '/playbook/draft';
/** The switch, by the name `features.py` gives it. A 503 `off` names it. */
export const PLAYBOOKS_FEATURE = 'playbooks';

// ── Parts ─────────────────────────────────────────────────────────────────────────────────────────────────────

/** In full, as a run's is: `D-` and 8 hex digits is a decision in the operator's inbox (`bridge/tldrack/inbox.py`). */
export const PLAYBOOK_DRAFT_RE = /^DRAFT-[0-9a-f]{8}$/;
/** A skill by its name, without the slash. One of a plugin is `plugin:skill`. */
export const PLAYBOOK_SKILL_RE = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$/;
/** An absolute path. Which ones are saved launch directories is the bridge's to ask. */
export const PLAYBOOK_DIRECTORY_RE = /^\/[^\x00-\x1f\x7f]*$/;
/** Text with line breaks and tabs, and no other control character: it is printed in a terminal. */
export const PLAYBOOK_TEXT_RE = /^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]*$/;

const distinct = (values: readonly unknown[]) => new Set(values).size === values.length;
/** A check between fields, and where it is said to fail: spread into `refine`. */
const rule = <Value>(check: (value: Value) => boolean, path: string, message: string): [(value: Value) => boolean, { path: string[]; message: string }] => [check, { path: [path], message }];
const at_most = (max: number) => [(text: string) => [...text].length <= max, `at most ${max} characters`] as const;

/** Text that may be empty: a playbook is saved while it is being written. */
const draft_text_schema = (max: number) =>
  z
    .string()
    .max(max * 2)
    .regex(PLAYBOOK_TEXT_RE)
    .refine((text) => !/\p{Cs}/u.test(text), 'text is valid Unicode (no lone surrogates)')
    .refine(...at_most(max));
/** Text that says something. */
const text_schema = (max: number) => finding_text_schema(max * 4).regex(PLAYBOOK_TEXT_RE).refine(...at_most(max));
/** One line of it: `LESSON_LINE_RE` is owned by lessons.ts — see the note there. */
const line_schema = (max: number) => text_schema(max).refine((text) => LESSON_LINE_RE.test(text) && text === text.trim(), 'one line, trimmed');

export const playbook_draft_id_schema = z.string().regex(PLAYBOOK_DRAFT_RE);
const title_schema = line_schema(PLAYBOOK_TITLE_MAX);
const agent_line_schema = line_schema(PLAYBOOK_LINE_MAX);
const note_schema = text_schema(PLAYBOOK_NOTE_MAX);
const directory_schema = draft_text_schema(PLAYBOOK_DIRECTORY_MAX).regex(PLAYBOOK_DIRECTORY_RE);
const rev_schema = z.int().min(1).max(MEMORY_REV_MAX);
/** 0: there is nothing yet. */
const from_rev_schema = z.int().min(0).max(MEMORY_REV_MAX);
const at_schema = z.int().min(0).max(MEMORY_REV_MAX);
const seq_schema = z.int().min(1).max(MEMORY_REV_MAX);

// ── A body ────────────────────────────────────────────────────────────────────────────────────────────────────

/** `ask`: the operator picks what to keep of a run. `auto`: a finished run adds its own `again` items (`playbook_learned_schema`). */
export const PLAYBOOK_LEARNS = ['ask', 'auto'] as const;
export type PlaybookLearn = (typeof PLAYBOOK_LEARNS)[number];
/** `agent`: a session works on it. `you`: no session; it waits for the operator's `done`. */
export const PLAYBOOK_STEP_KINDS = ['agent', 'you'] as const;
export type PlaybookStepKind = (typeof PLAYBOOK_STEP_KINDS)[number];

const place_schema = z.int().min(-PLAYBOOK_POSITION_MAX).max(PLAYBOOK_POSITION_MAX);
/** Whole numbers: a fraction has more than one spelling in JSON, and an undo gives back the same bytes. */
export const playbook_position_schema = z.strictObject({ x: place_schema, y: place_schema });
export type PlaybookPosition = z.infer<typeof playbook_position_schema>;

const after_schema = z.array(step_id_schema).max(PLAYBOOK_STEPS_MAX).refine(distinct, 'a step is named once');
const skills_schema = z.array(z.string().regex(PLAYBOOK_SKILL_RE)).max(PLAYBOOK_SKILLS_MAX).refine(distinct, 'a skill is named once');
const lines_schema = z.array(agent_line_schema).max(PLAYBOOK_LINES_MAX).refine(distinct, 'a line is there once');

/**
 * A step that ends a loop: `from` is the step a next round starts at, this one or one that comes before it, and `rounds` the
 * most there can be, the first pass among them. Which steps repeat, and what may not be: `playbook_loops`, `loop_problems`.
 */
export const playbook_again_schema = z.strictObject({ from: step_id_schema, rounds: z.int().min(PLAYBOOK_ROUNDS_MIN).max(PLAYBOOK_ROUNDS_MAX) });
export type PlaybookAgain = z.infer<typeof playbook_again_schema>;

const step_fields = {
  id: step_id_schema,
  title: title_schema,
  /** The steps that must be settled first. */
  after: after_schema,
  position: playbook_position_schema,
};
const agent_fields = {
  directory: directory_schema,
  /** Empty while it is being written. A run needs an instruction or a skill (`playbook_unready`). */
  instruction: draft_text_schema(PLAYBOOK_INSTRUCTION_MAX),
  skills: skills_schema,
  /** The agent shows what it is about to do and waits for a yes. An instruction to the agent, not a lock. */
  ask_first: z.boolean(),
  /** What earlier runs ran into. */
  caveats: lines_schema,
  /** The parts this step usually has. */
  usual: lines_schema,
  artifact: title_schema.optional(),
  /** Left out: the step ends no loop. */
  again: playbook_again_schema.optional(),
};
export const playbook_you_step_schema = z.object({ kind: z.literal('you'), ...step_fields });
export type PlaybookYouStep = z.infer<typeof playbook_you_step_schema>;
export const playbook_agent_step_schema = z.object({ kind: z.literal('agent'), ...step_fields, ...agent_fields });
export type PlaybookAgentStep = z.infer<typeof playbook_agent_step_schema>;
export const playbook_step_schema = z.discriminatedUnion('kind', [playbook_agent_step_schema, playbook_you_step_schema]);
export type PlaybookStep = z.infer<typeof playbook_step_schema>;

/**
 * Each step's wave: 1 with nothing before it, else one past the latest step it follows. Null when `after` has a loop. A
 * plan's steps are counted the same way (`bridge/tldrack/plan_doc.py` `waves`).
 */
export function playbook_waves(steps: ReadonlyArray<Pick<PlaybookStep, 'id' | 'after'>>): Map<string, number> | null {
  const waves = new Map<string, number>();
  for (let wave = 1; waves.size < steps.length; wave += 1) {
    const next = steps.filter(({ id, after }) => !waves.has(id) && after.every((name) => waves.has(name)));
    if (next.length === 0) return null;
    for (const { id } of next) waves.set(id, wave);
  }
  return waves;
}

/** What the order and the loops of a body are worked out from. */
type Ordered = Pick<PlaybookStep, 'id' | 'after'> & { again?: PlaybookAgain | undefined };

/** A loop of a body. `step` is its last step, the one with `again`, and `steps` is every step of it, in the order of the body. */
export interface PlaybookLoop extends PlaybookAgain {
  step: string;
  steps: string[];
}

/**
 * The loops of a body, in the order of their last steps. A loop is `from`, its last step, and each step that lies between
 * them: one that follows `from` and that the last step follows, directly or through others. The engine and the board both ask
 * this, and work it out nowhere else. A loop has no `steps` when its `from` does not come before its last step.
 */
export function playbook_loops(steps: readonly Ordered[]): PlaybookLoop[] {
  const after = new Map(steps.map((step) => [step.id, step.after]));
  /** A step and all that comes before it. */
  const up_to = (id: string): Set<string> => {
    const found = new Set([id]);
    for (const one of found) for (const name of after.get(one) ?? []) found.add(name);
    return found;
  };
  return steps.flatMap(({ id, again }) => {
    if (again === undefined) return [];
    const reached = up_to(id);
    return [{ step: id, ...again, steps: steps.map((step) => step.id).filter((name) => reached.has(name) && up_to(name).has(again.from)) }];
  });
}

/**
 * What is wrong with the loops of a body whose `after` holds, each with its place under `steps`. Two loops share no step. And
 * a step outside a loop follows none of its steps but the last: it would run between two rounds. A loop that breaks the first
 * rule is not asked about the second.
 */
function loop_problems(steps: readonly Ordered[]): Array<{ path: Array<string | number>; message: string }> {
  const found: Array<{ path: Array<string | number>; message: string }> = [];
  const place = new Map(steps.map(({ id }, at) => [id, at]));
  const loop_of = new Map<string, PlaybookLoop>();
  const shared = new Set<PlaybookLoop>();
  for (const loop of playbook_loops(steps)) {
    const at = place.get(loop.step)!;
    if (loop.steps.length === 0) {
      found.push({ path: [at, 'again', 'from'], message: place.has(loop.from) ? 'names this step or one that comes before it' : 'names a step of this playbook' });
      continue;
    }
    const others = loop.steps.flatMap((name) => loop_of.get(name) ?? []);
    if (others.length > 0) {
      found.push({ path: [at, 'again'], message: 'shares a step with another loop' });
      for (const one of [loop, ...others]) shared.add(one);
    }
    for (const name of loop.steps) loop_of.set(name, loop);
  }
  steps.forEach(({ id, after }, at) => {
    after.forEach((name, n) => {
      const loop = loop_of.get(name);
      if (loop === undefined || shared.has(loop) || name === loop.step || loop.steps.includes(id)) return;
      found.push({ path: [at, 'after', n], message: 'names a step inside a loop: a step outside it follows the last one' });
    });
  });
  return found;
}

/** Where a step of a written body may have no position yet. */
type Unplaced<Step> = Step extends PlaybookStep ? Omit<Step, 'position'> & { position?: PlaybookPosition | undefined } : never;

/**
 * Every step with a position: one that has none goes into its wave's column, at the first row where it is not on top of
 * another step. The ones that have a position stay where they are. `after` has no loop.
 */
export function playbook_laid_out(steps: ReadonlyArray<Unplaced<PlaybookStep>>): PlaybookStep[] {
  const waves = playbook_waves(steps)!;
  const taken = steps.flatMap(({ position }) => position ?? []);
  return steps.map((step) => {
    if (step.position !== undefined) return step as PlaybookStep;
    const position = { x: (waves.get(step.id)! - 1) * PLAYBOOK_COLUMN, y: 0 };
    while (taken.some(({ x, y }) => Math.abs(x - position.x) < PLAYBOOK_COLUMN && Math.abs(y - position.y) < PLAYBOOK_ROW)) position.y += PLAYBOOK_ROW;
    taken.push(position);
    return { ...step, position } as PlaybookStep;
  });
}

/** The rules between steps: ids that are there once, `after` that names steps of this body and has no loop, and those of `again`. */
function check_order(steps: readonly Ordered[], ctx: z.RefinementCtx): void {
  const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path: ['steps', ...path], message });
  const ids = new Set(steps.map(({ id }) => id));
  if (ids.size !== steps.length) return issue([], 'an id is there twice');
  let known = true;
  steps.forEach(({ after }, at) => {
    after.forEach((name, place) => {
      if (ids.has(name)) return;
      known = false;
      issue([at, 'after', place], 'names a step of this playbook');
    });
  });
  if (!known) return;
  if (playbook_waves(steps) === null) return issue([], 'have a loop in `after`');
  for (const { path, message } of loop_problems(steps)) issue(path, message);
}

const body_fields = {
  format: z.literal(PLAYBOOK_FORMAT),
  title: title_schema,
  summary: draft_text_schema(PLAYBOOK_SUMMARY_MAX),
  learn: z.enum(PLAYBOOK_LEARNS),
  /** Absent on earlier playbooks. Only true allows concurrent runs in the same directories. */
  parallel: z.boolean().optional(),
};

/** A body as it is stored, run and answered. */
export const playbook_body_schema = z
  .object({ ...body_fields, steps: z.array(playbook_step_schema).max(PLAYBOOK_STEPS_MAX) })
  .superRefine(({ steps }, ctx) => check_order(steps, ctx));
export type PlaybookBody = z.infer<typeof playbook_body_schema>;

const written_fields = { ...step_fields, after: after_schema.default([]), position: playbook_position_schema.optional() };
const written_step_schema = z.discriminatedUnion('kind', [
  z.strictObject({
    kind: z.literal('agent'),
    ...written_fields,
    ...agent_fields,
    instruction: agent_fields.instruction.default(''),
    skills: skills_schema.default([]),
    ask_first: z.boolean().default(false),
    caveats: lines_schema.default([]),
    usual: lines_schema.default([]),
  }),
  z.strictObject({ kind: z.literal('you'), ...written_fields }),
]);

/** A body as a request writes it. What it reads is a whole `PlaybookBody`. */
export const playbook_written_schema = z
  .strictObject({
    ...body_fields,
    summary: body_fields.summary.default(''),
    learn: body_fields.learn.default('ask'),
    steps: z.array(written_step_schema).max(PLAYBOOK_STEPS_MAX).default([]),
  })
  .superRefine(({ steps }, ctx) => check_order(steps, ctx))
  .transform((body): PlaybookBody => ({ ...body, steps: playbook_laid_out(body.steps) }))
  // One order of fields, whatever was left out: the same body is the same bytes.
  .pipe(playbook_body_schema)
  .refine((body) => memory_value_bytes(body as unknown as MemoryValue) <= PLAYBOOK_MAX_BYTES, `a playbook is at most ${PLAYBOOK_MAX_BYTES} bytes of compact JSON`);
export type PlaybookWritten = z.input<typeof playbook_written_schema>;

/** The agent steps that say nothing yet: no instruction and no skill. A playbook with one, or with no step, cannot run (`not_runnable`). */
export function playbook_unready({ steps }: Pick<PlaybookBody, 'steps'>): string[] {
  return steps.flatMap((step) => (step.kind === 'agent' && !/[^ \t\r\n]/.test(step.instruction) && step.skills.length === 0 ? [step.id] : []));
}

// ── What changed ──────────────────────────────────────────────────────────────────────────────────────────────

export const PLAYBOOK_CHANGED_FIELDS = ['title', 'summary', 'learn', 'parallel'] as const;
export const PLAYBOOK_CHANGED_STEP_FIELDS = ['kind', 'title', 'after', 'position', 'directory', 'instruction', 'skills', 'ask_first', 'caveats', 'usual', 'artifact', 'again'] as const;
export const PLAYBOOK_STEP_CHANGE_KINDS = ['added', 'removed', 'changed'] as const;

export const playbook_step_change_schema = z
  .object({
    step: step_id_schema,
    title: title_schema,
    change: z.enum(PLAYBOOK_STEP_CHANGE_KINDS),
    /** Which of its fields, for `changed`. A step that was only moved has `position` alone. */
    fields: z.array(z.enum(PLAYBOOK_CHANGED_STEP_FIELDS)),
  })
  .refine(({ change, fields }) => (change === 'changed') === fields.length > 0, { path: ['fields'], message: 'a changed step, and no other, says what changed' });
export const playbook_changes_schema = z.object({ fields: z.array(z.enum(PLAYBOOK_CHANGED_FIELDS)), steps: z.array(playbook_step_change_schema).max(2 * PLAYBOOK_STEPS_MAX) });
export type PlaybookChanges = z.infer<typeof playbook_changes_schema>;

const same = (one: unknown, other: unknown) => JSON.stringify(one) === JSON.stringify(other);

/** What `to` changed: its own steps in their order, then the ones that are gone. With no `from`, every step was added. */
export function playbook_changes(from: PlaybookBody | null, to: PlaybookBody): PlaybookChanges {
  const before = new Map(from?.steps.map((step) => [step.id, step]));
  const steps = to.steps.flatMap((step): PlaybookChanges['steps'] => {
    const { id, title } = step;
    const old = before.get(id);
    if (old === undefined) return [{ step: id, title, change: 'added', fields: [] }];
    before.delete(id);
    const fields = PLAYBOOK_CHANGED_STEP_FIELDS.filter((name) => !same((old as Partial<PlaybookAgentStep>)[name], (step as Partial<PlaybookAgentStep>)[name]));
    return fields.length === 0 ? [] : [{ step: id, title, change: 'changed', fields }];
  });
  const removed = [...before.values()].map(({ id, title }) => ({ step: id, title, change: 'removed' as const, fields: [] }));
  return { fields: from === null ? [] : PLAYBOOK_CHANGED_FIELDS.filter((name) => (from[name] ?? false) !== (to[name] ?? false)), steps: [...steps, ...removed] };
}

// ── A playbook and its versions ───────────────────────────────────────────────────────────────────────────────

/** Whose version it is: the operator's own, UPDATE ITSELF's at the end of a run, or an accepted draft's. */
export const PLAYBOOK_AUTHORS = ['operator', 'run', 'draft'] as const;
export type PlaybookAuthor = (typeof PLAYBOOK_AUTHORS)[number];

export const playbook_version_schema = z
  .object({
    rev: rev_schema,
    at: at_schema,
    by: z.enum(PLAYBOOK_AUTHORS),
    /** The playbook run it was learned from, by itself or with KEEP. */
    run: playbook_run_id_schema.nullable(),
    /** The rev an undo brought back. */
    back_to: rev_schema.nullable(),
    /** The version before it: what an undo of this one goes back to. Null for the first. */
    previous: rev_schema.nullable(),
    /** Since `previous`. */
    changes: playbook_changes_schema,
  })
  .superRefine((version, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: 'custom', path: [path], message });
    if (version.previous !== null && version.previous >= version.rev) issue('previous', 'comes before it');
    if (version.back_to !== null && (version.back_to >= version.rev || version.by !== 'operator' || version.run !== null)) issue('back_to', 'the operator’s undo to an earlier rev');
    if (version.by === 'run' ? version.run === null : version.by === 'draft' && version.run !== null) issue('run', 'a version a run made, and no draft, names it');
  });
export type PlaybookVersion = z.infer<typeof playbook_version_schema>;

/**
 * Whether a save at `at` takes the place of `last`, the newest version: a plain save of the operator's, less than
 * PLAYBOOK_FOLD_SECONDS ago, that no run has used (`pinned`).
 */
export function playbook_folds(last: Pick<PlaybookVersion, 'at' | 'by' | 'run' | 'back_to'>, pinned: boolean, at: number): boolean {
  return last.by === 'operator' && last.run === null && last.back_to === null && !pinned && at - last.at < PLAYBOOK_FOLD_SECONDS;
}

const playbook_fields = {
  id: playbook_id_schema,
  rev: rev_schema,
  /** When its newest version was written. */
  updated_at: at_schema,
  /** Out of the list until an `undo` brings it back. Its runs and versions stay. */
  archived: z.boolean(),
  /** Newest open run, or null. The list includes all open runs separately. */
  open_run: playbook_run_id_schema.nullable(),
};
const archive_is_idle = rule(({ archived, open_run }: { archived: boolean; open_run: string | null }) => !(archived && open_run !== null), 'open_run', 'an archived playbook has no open run');

export const playbook_schema = z.object({ ...playbook_fields, body: playbook_body_schema }).refine(...archive_is_idle);
export type Playbook = z.infer<typeof playbook_schema>;

// ── A playbook run ────────────────────────────────────────────────────────────────────────────────────────────

export const PLAYBOOK_RUN_STATES = ['open', 'done', 'stopped'] as const;
export type PlaybookRunState = (typeof PLAYBOOK_RUN_STATES)[number];
/** `settle`: its last step is settled. `stop`: the operator's. */
export const PLAYBOOK_RUN_CHANGES = {
  settle: { open: 'done' },
  stop: { open: 'stopped' },
} as const satisfies Record<string, Partial<Record<PlaybookRunState, PlaybookRunState>>>;

export const PLAYBOOK_STEP_STATES = ['waiting', 'ready', 'starting', 'running', 'done', 'skipped'] as const;
export type PlaybookStepState = (typeof PLAYBOOK_STEP_STATES)[number];
/** A settled step never changes, but for a next round of its loop (`again`), and what follows it may go on. */
export const PLAYBOOK_SETTLED = ['done', 'skipped'] as const satisfies readonly PlaybookStepState[];

/**
 * Every change a run's step can make, and only while its run is open. The bridge's own: `free` (what it follows is
 * settled), `claim` (an agent step takes a new session's lineage, and one step is claimed once), `up` (that session is
 * there), `lost` (it never came), `again` (another round of its loop: every step of it at once, its last one too). `finish` is
 * its agent's `done`. `done`, `skip` and `retry` are the operator's. While a session is being started (`starting`) no press
 * applies: a moment later it runs, or it is `ready` again.
 */
export const PLAYBOOK_STEP_CHANGES: Readonly<Record<string, Readonly<Partial<Record<PlaybookStepState, PlaybookStepState>>>>> = {
  free: { waiting: 'ready' },
  claim: { ready: 'starting' },
  up: { starting: 'running' },
  lost: { starting: 'ready' },
  finish: { running: 'done' },
  done: { ready: 'done', running: 'done' },
  skip: { waiting: 'skipped', ready: 'skipped', running: 'skipped' },
  retry: { running: 'ready' },
  again: { done: 'waiting', skipped: 'waiting' },
};
export type PlaybookStepEvent = 'free' | 'claim' | 'up' | 'lost' | 'finish' | 'done' | 'skip' | 'retry' | 'again';

/** The state `event` leaves a step in, or null when it does not apply to `state` (`bad_state`). */
export function playbook_next_state(state: PlaybookStepState, event: PlaybookStepEvent): PlaybookStepState | null {
  return PLAYBOOK_STEP_CHANGES[event]![state] ?? null;
}

const is_settled = (state: PlaybookStepState | undefined) => (PLAYBOOK_SETTLED as readonly (string | undefined)[]).includes(state);

/** The steps that wait for nothing more: each `waiting` one whose `after` is all settled. The first ones of a new run too. */
export function playbook_freed(steps: ReadonlyArray<Pick<PlaybookStep, 'id' | 'after'>>, states: ReadonlyMap<string, PlaybookStepState>): string[] {
  return steps.filter(({ id, after }) => states.get(id) === 'waiting' && after.every((name) => is_settled(states.get(name)))).map(({ id }) => id);
}

/** Where a card goes that another one may be in the way of: its own place, or below them all. It is then one of them. */
export function playbook_clear_place(position: PlaybookPosition, there: PlaybookPosition[]): PlaybookPosition {
  const room = { x: 260, y: 140 };
  const taken = there.some(({ x, y }) => Math.abs(x - position.x) < room.x && Math.abs(y - position.y) < room.y);
  const below = Math.min(PLAYBOOK_POSITION_MAX, Math.max(...there.map(({ y }) => y)) + room.y);
  const place = taken ? { x: position.x, y: below } : position;
  there.push(place);
  return place;
}

/** What JOIN makes of an open run: its body with the new steps at the end, their ids there, and the steps that now wait for one of them. */
export interface PlaybookJoined {
  body: PlaybookBody;
  added: string[];
  waits: string[];
  /** By its id in the draft, the id in the run of each step that is there now. */
  ids: Map<string, string>;
}
const again_of = (step: PlaybookStep) => (step.kind === 'agent' ? step.again : undefined);
const same_work = (one: PlaybookStep, other: PlaybookStep): boolean => {
  const work = (step: PlaybookStep) => [step.kind, step.title, ...(step.kind === 'agent' ? [step.directory, step.instruction, step.artifact] : [])];
  return same(work(one), work(other));
};
/**
 * The steps that are new in a draft, added to an open run. `base` is the version the draft was written against: a step is new
 * when neither that one nor the run has it. Nothing else of the draft reaches the run, but for one thing: a step of the run that
 * still waits also waits for the new ones that the draft puts before it. One that has begun does not. An id the run has already
 * gets a number, and a card gets a place that is free. Null: no step is new, one follows a step this run does not have, the run
 * would have too many, they would wait for each other, or the run would have a loop that breaks a rule (`loop_problems`). Nor
 * does a step of a loop that has begun wait for a new one: each of its rounds is of the same steps. `loops`, of the run as
 * the bridge has it, says which round each is in.
 *
 * WHICH STEP OF THE RUN ONE OF THE DRAFT IS. An id is not enough, because the run can have got one of its own that the playbook
 * gave to another step since (`added`). A step of the playbook is the one the run started with, or the one that was saved under
 * that id as it joined. One that joined the run alone is meant by its id with the same work: that is how a second request
 * builds on the first.
 */
export function playbook_joined(
  { body: run, added = [], loops = [] }: { body: PlaybookBody; added?: readonly PlaybookAdded[] | undefined; loops?: ReadonlyArray<{ step: string; round: number }> | undefined },
  states: ReadonlyMap<string, PlaybookStepState>,
  base: PlaybookBody,
  draft: PlaybookBody,
): PlaybookJoined | null {
  const known = new Set(base.steps.map(({ id }) => id));
  const there = new Map(run.steps.map((step) => [step.id, step]));
  const joined = new Set(added.map(({ step }) => step));
  const saved = new Map(added.flatMap(({ step, saved_as }) => (saved_as === null ? [] : [[saved_as, step] as const])));
  const ids = new Map<string, string>();
  for (const step of draft.steps) {
    const { id } = step;
    const at = there.get(id);
    const as = !known.has(id) ? undefined : at && !joined.has(id) ? id : saved.get(id);
    if (as !== undefined) ids.set(id, as);
    else if (at && joined.has(id) && same_work(at, step)) ids.set(id, id);
  }
  const fresh = draft.steps.filter(({ id }) => !known.has(id) && !ids.has(id));
  const taken = new Set([...there.keys(), ...draft.steps.map(({ id }) => id)]);
  const called = new Map<string, string>();
  for (const { id } of fresh) {
    let name = id;
    for (let n = 2; there.has(id) && taken.has(name); n++) name = `${id.slice(0, 13)}-${n}`;
    taken.add(name);
    called.set(id, name);
  }
  for (const [id, name] of called) ids.set(id, name);
  if (fresh.length === 0 || run.steps.length + fresh.length > PLAYBOOK_STEPS_MAX) return null;
  if (fresh.some((step) => step.after.some((id) => !ids.has(id)) || (again_of(step) && !ids.has(again_of(step)!.from)))) return null;
  const before = new Map<string, string[]>();
  for (const { id, after } of draft.steps) {
    const at = ids.get(id);
    if (at !== undefined && !called.has(id) && !before.has(at))
      before.set(
        at,
        after.flatMap((name) => called.get(name) ?? []),
      );
  }
  const waits = run.steps.flatMap(({ id }) => (states.get(id) === 'waiting' && before.get(id)?.length ? [id] : []));
  const round_of = new Map(loops.map(({ step, round }) => [step, round]));
  const begun = (loop: PlaybookLoop) => (round_of.get(loop.step) ?? 1) > 1 || loop.steps.some((id) => !['waiting', 'ready'].includes(states.get(id)!));
  if (playbook_loops(run.steps).some((loop) => loop.steps.some((id) => waits.includes(id)) && begun(loop))) return null;
  const steps = run.steps.map((step) =>
    waits.includes(step.id) ? { ...step, after: [...step.after, ...(before.get(step.id) ?? [])] } : step,
  );
  const places = run.steps.map(({ position }) => position);
  const more = fresh.map((step) => ({
    ...step,
    id: ids.get(step.id)!,
    after: step.after.map((id) => ids.get(id)!),
    position: playbook_clear_place(step.position, places),
    ...(again_of(step) && { again: { ...again_of(step)!, from: ids.get(again_of(step)!.from)! } }),
  }));
  const body = { ...run, steps: [...steps, ...more] };
  return playbook_waves(body.steps) === null || loop_problems(body.steps).length > 0 ? null : { body, added: more.map(({ id }) => id), waits, ids };
}

/**
 * What a step waits for, and the one state it can be said of. `asks`: its session waits for an answer, or its agent said
 * so with `ask`. `stopped`: its turn ended with neither a question nor a `done`. `gone`: it has no session any more. `held`: its turn has come and it cannot start yet,
 * because its directory is busy, PLAYBOOK_SESSIONS_MAX are at work, or no account can start a session. `you`: a YOU step
 * whose turn has come.
 */
export const PLAYBOOK_NEEDS = {
  asks: 'running',
  stopped: 'running',
  gone: 'running',
  held: 'ready',
  you: 'ready',
} as const satisfies Record<string, PlaybookStepState>;
export type PlaybookNeed = keyof typeof PLAYBOOK_NEEDS;
/** The ones only the operator can end. A `held` step goes on by itself. */
export const PLAYBOOK_NEEDS_OPERATOR = ['asks', 'stopped', 'gone', 'you'] as const satisfies readonly PlaybookNeed[];
const needs_schema = z.enum(Object.keys(PLAYBOOK_NEEDS) as [PlaybookNeed, ...PlaybookNeed[]]).nullable();

export const PLAYBOOK_SUB_STEP_STATES = ['todo', 'doing', 'done'] as const;
export type PlaybookSubStepState = (typeof PLAYBOOK_SUB_STEP_STATES)[number];
/** What its agent can move a sub-step to, from any state. */
export const PLAYBOOK_SUB_STEP_MOVES = ['doing', 'done'] as const satisfies readonly PlaybookSubStepState[];

/** `n` is its number in the step, from 1. */
export const playbook_sub_step_schema = z.object({ n: z.int().min(1).max(PLAYBOOK_SUB_STEPS_MAX), text: agent_line_schema, state: z.enum(PLAYBOOK_SUB_STEP_STATES) });
export type PlaybookSubStep = z.infer<typeof playbook_sub_step_schema>;
/** `again`: the next run will meet it too. */
export const playbook_caveat_schema = z.object({ text: agent_line_schema, again: z.boolean() });
export type PlaybookCaveat = z.infer<typeof playbook_caveat_schema>;

const sub_steps_schema = z.array(playbook_sub_step_schema).max(PLAYBOOK_SUB_STEPS_MAX).refine((rows) => rows.every(({ n }, at) => n === at + 1), 'are numbered in order');
const caveats_schema = z.array(playbook_caveat_schema).max(PLAYBOOK_CAVEATS_MAX);

/** One step of one run. Its title, kind and instruction are in the run's body. */
/** The exact Canvas snapshot delivered by the session. No source path or caller-provided URL. */
const delivery_schema = z.object({
  key: z.string().regex(/^[0-9]{1,6}-[0-9]{1,12}$/),
  id: z.string().regex(/^[a-f0-9]{24}$/),
  revision: z.string().regex(/^[a-f0-9]{64}$/),
});

export const playbook_run_step_schema = z
  .object({
    /** Live counts from the current attempt. Only an explicit result settles the step. */
    observed_tasks: z.object({ done: z.int().nonnegative(), total: z.int().positive() }).refine((t) => t.done <= t.total).optional(),
    step: step_id_schema,
    delivery: delivery_schema.optional(),
    state: z.enum(PLAYBOOK_STEP_STATES),
    /** 1, then one more for each change of `state`. A next round goes on counting: a press on the round before is stale. */
    rev: rev_schema,
    /** Sessions started for it, in every round. */
    attempt: z.int().min(0).max(MEMORY_REV_MAX),
    /** The operator's, for this run. */
    note: note_schema.nullable(),
    needs: needs_schema,
    /** The question of `asks` (null when the bridge does not have it), why it is `held`, or what more there is to say. */
    line: agent_line_schema.nullable(),
    /** The session of its newest attempt, from the claim on. `name` is what the rack calls it now, null when it is not there. */
    session: z.object({ lineage: session_lineage_schema.shape.id, name: memory_author_schema.shape.name.nullable() }).nullable(),
    /** What it finished with. The operator can leave it out. */
    result: agent_line_schema.nullable(),
    /** Who settled it. */
    by: z.enum(['agent', 'operator']).nullable(),
    /** When its newest attempt was claimed. */
    started_at: at_schema.nullable(),
    ended_at: at_schema.nullable(),
    /** What its agents added, in every attempt. In a loop, of this round: the ones before it are in `loops`. */
    sub_steps: sub_steps_schema,
    caveats: caveats_schema,
  })
  .superRefine((step, ctx) => {
    const issue = (path: string, message: string) => ctx.addIssue({ code: 'custom', path: [path], message });
    const settled = is_settled(step.state);
    const at_work = step.state === 'starting' || step.state === 'running';
    if (step.observed_tasks && (step.state !== 'running' || !step.session?.name)) issue('observed_tasks', 'requires a live running step');
    if (settled !== (step.ended_at !== null)) issue('ended_at', 'a step has an end exactly when it is settled');
    if (settled !== (step.by !== null)) issue('by', 'somebody settled a settled step');
    if (step.state === 'skipped' && step.by === 'agent') issue('by', 'only the operator skips');
    if (step.result !== null && step.state !== 'done') issue('result', 'only a done step has a result');
    if (step.result === null && step.by === 'agent') issue('result', 'an agent says what it finished with');
    if ((step.session === null) !== (step.started_at === null)) issue('started_at', 'a step has a start exactly when it has a session');
    if (!settled && at_work !== (step.session !== null)) issue('session', 'a step has a session from its claim on');
    if (step.session !== null && step.attempt === 0) issue('attempt', 'a session is an attempt');
    if (step.needs !== null && PLAYBOOK_NEEDS[step.needs] !== step.state) issue('needs', 'not of a step in this state');
    if (step.needs === null ? step.line !== null : step.needs === 'held' && step.line === null) issue('line', 'a held step says why, and one that needs nothing says nothing');
  });
export type PlaybookRunStep = z.infer<typeof playbook_run_step_schema>;

// ── What a run learned ────────────────────────────────────────────────────────────────────────────────────────

export const PLAYBOOK_LEARNED_KINDS = ['caveat', 'usual'] as const;
export type PlaybookLearnedKind = (typeof PLAYBOOK_LEARNED_KINDS)[number];

const learned_fields = { step: step_id_schema, kind: z.enum(PLAYBOOK_LEARNED_KINDS), text: agent_line_schema };
/**
 * A line a run that is over offers to its playbook: a caveat it met (`caveat`), or a sub-step (`usual`). It is worked out
 * against the playbook as it is now, and never stored: a text its step has already, or a step that is gone, is not offered.
 * Nor is a text the step had when it was run: it is no news, and the operator may have taken it out since. `again`: the agent
 * said so of a caveat, or the `done` run before this one offered the same sub-step as news of its own. Those are what
 * `learn: auto` adds, and only when the run is `done`. What a loop recorded in several rounds is one line, and `again` once it
 * was in any. Nothing learned ever changes anything but `caveats` and `usual`.
 */
export const playbook_learned_schema = z.object({ ...learned_fields, again: z.boolean() });
export type PlaybookLearned = z.infer<typeof playbook_learned_schema>;

/** A step that joined an open run. `saved_as`: its id in the playbook, when the draft was accepted with the same press. Null: it is
 *  in this run alone, and then nothing it learned is offered to the playbook. */
const playbook_added_schema = z.strictObject({ step: step_id_schema, saved_as: step_id_schema.nullable() });
export type PlaybookAdded = z.infer<typeof playbook_added_schema>;

/** How a loop ended. `green`: its last step was done and asked for no more. `spent`: the last round there could be asked for
 *  another. `stopped`: the operator skipped its last step, or stopped the run before it was settled. */
export const PLAYBOOK_LOOP_ENDS = ['green', 'spent', 'stopped'] as const;
export type PlaybookLoopEnd = (typeof PLAYBOOK_LOOP_ENDS)[number];

/** What one step came to in a round that is over. It was settled: no other round begins before each step of the loop is. */
export const playbook_round_step_schema = z
  .object({
    step: step_id_schema,
    delivery: delivery_schema.optional(),
    state: z.enum(PLAYBOOK_SETTLED),
    result: agent_line_schema.nullable(),
    /** Null: no session worked on it. */
    started_at: at_schema.nullable(),
    ended_at: at_schema,
    sub_steps: sub_steps_schema,
    caveats: caveats_schema,
  })
  .refine(...rule(({ state, result }: { state: string; result: string | null }) => state === 'done' || result === null, 'result', 'only a done step has a result'));
export type PlaybookRoundStep = z.infer<typeof playbook_round_step_schema>;
/** A round that is over, with each step of its loop in the order of the body. The result of the last one says why another was needed. */
export const playbook_round_schema = z.object({ round: z.int().min(1).max(PLAYBOOK_ROUNDS_MAX - 1), steps: z.array(playbook_round_step_schema).min(1).max(PLAYBOOK_STEPS_MAX) });
export type PlaybookRound = z.infer<typeof playbook_round_schema>;

/**
 * One loop of a run. `step` is its last step, and which others it has is `playbook_loops` of the run's body. How its steps
 * stand in this round is in the run's own `steps`.
 *
 * It fits: 40 steps in one loop of 10 rounds, each with all that its agent may add in characters of four bytes, take a fifth
 * of what the store may hold. Every line counts there from the moment it is added, and a next round only moves it.
 */
export const playbook_run_loop_schema = z.object({
  step: step_id_schema,
  round: z.int().min(1).max(PLAYBOOK_ROUNDS_MAX),
  /** The most there can be: the body's. */
  rounds: playbook_again_schema.shape.rounds,
  /** Null while it can still go on. */
  ended: z.enum(PLAYBOOK_LOOP_ENDS).nullable(),
  /** The rounds before this one, the first of them first. */
  past: z.array(playbook_round_schema).max(PLAYBOOK_ROUNDS_MAX - 1),
});
export type PlaybookRunLoop = z.infer<typeof playbook_run_loop_schema>;

const run_fields = {
  id: playbook_run_id_schema,
  /** Its place in the store, given once: a page is newest first by it. */
  seq: seq_schema,
  playbook: playbook_id_schema,
  /** The rev of the playbook that was run. */
  playbook_rev: rev_schema,
  request_id: step_id_schema.optional(),
  state: z.enum(PLAYBOOK_RUN_STATES),
  note: note_schema.nullable(),
  started_at: at_schema,
  ended_at: at_schema.nullable(),
};
const has_an_end = rule(({ state, ended_at }: { state: PlaybookRunState; ended_at: number | null }) => (state === 'open') === (ended_at === null), 'ended_at', 'a run has an end exactly when it is over');

/** A step that was to deliver an artifact did, when its agent finished it, and no other one has any. */
const delivers = (work: PlaybookStep, { state, delivery }: Pick<PlaybookRoundStep, 'delivery'> & { state: PlaybookStepState }) =>
  !!delivery === (state === 'done' && work.kind === 'agent' && !!work.artifact);

/** The loops of a run against its body and against how its steps stand. */
function check_loops({ state, body, steps, loops = [] }: { state: PlaybookRunState; body: PlaybookBody; steps: PlaybookRunStep[]; loops?: PlaybookRunLoop[] | undefined }, ctx: z.RefinementCtx): void {
  const of_body = playbook_loops(body.steps);
  const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path: ['loops', ...path], message });
  if (!same(loops.map(({ step }) => step), of_body.map(({ step }) => step))) return issue([], 'are those of its body, in order');
  loops.forEach(({ step, round, rounds, ended, past }, at) => {
    const loop = of_body[at]!;
    const last = steps.find((one) => one.step === step)!;
    if (rounds !== loop.rounds || round > rounds) issue([at, 'round'], 'is at most the rounds of its body');
    if (!same(past.map((one) => one.round), Array.from({ length: round - 1 }, (_, n) => n + 1))) issue([at, 'past'], 'are the rounds before this one, in order');
    past.forEach((one, n) => {
      if (!same(one.steps.map((stood) => stood.step), loop.steps)) return issue([at, 'past', n, 'steps'], 'are those of the loop, in order');
      if (one.steps.find((stood) => stood.step === step)!.result === null) issue([at, 'past', n, 'steps'], 'say why another round was needed');
      if (!one.steps.every((stood) => delivers(body.steps.find(({ id }) => id === stood.step)!, stood))) issue([at, 'past', n, 'steps'], 'have the artifacts they were to deliver');
    });
    const ends: ReadonlyArray<PlaybookLoopEnd | null> =
      last.state === 'done' ? (round === rounds && last.by === 'agent' ? ['green', 'spent'] : ['green']) : last.state === 'skipped' || state !== 'open' ? ['stopped'] : [null];
    if (!ends.includes(ended)) issue([at, 'ended'], 'says how its last step was settled, once it is');
  });
}

/** One playbook run, whole. */
export const playbook_run_schema = z
  .object({
    ...run_fields,
    /** 1 while it is open, 2 once it is over: a step has a rev of its own. */
    rev: rev_schema,
    /** The playbook as it was run, and after its steps the ones that were `added`. */
    body: playbook_body_schema,
    /** One for each step of `body`, in its order. */
    steps: z.array(playbook_run_step_schema).min(1).max(PLAYBOOK_STEPS_MAX),
    /** What it offers now. Empty while it is open, or when its playbook is archived. */
    learned: z.array(playbook_learned_schema),
    /** The versions it led to, newest first: by itself, or with KEEP. */
    taught: z.array(playbook_version_schema),
    /** The steps the operator added with `join` while it was open. Left out when there is none. */
    added: z.array(playbook_added_schema).min(1).max(PLAYBOOK_STEPS_MAX).optional(),
    /** One for each loop of `body`, in the order of `playbook_loops`. Left out when it has none. */
    loops: z.array(playbook_run_loop_schema).min(1).max(PLAYBOOK_STEPS_MAX).optional(),
  })
  .refine(...has_an_end)
  .superRefine((run, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    if (!same(run.steps.map(({ step }) => step), run.body.steps.map(({ id }) => id))) return issue(['steps'], 'are those of its body, in order');
    const states = new Map(run.steps.map(({ step, state }) => [step, state]));
    run.steps.forEach(({ state, needs, session, delivery, by }, at) => {
      const work = run.body.steps[at]!;
      if (!delivers(work, { state, delivery }) || (delivery && by !== 'agent'))
        issue(['steps', at, 'delivery'], 'a declared artifact is delivered by its agent on completion');
      const { kind, after } = run.body.steps[at]!;
      if (state !== 'waiting' && state !== 'skipped' && !after.every((name) => is_settled(states.get(name)))) issue(['steps', at, 'state'], 'what it follows is settled first');
      if (kind === 'you' && session !== null) issue(['steps', at, 'session'], 'a YOU step has none');
      if (run.state === 'open' ? state === 'ready' && (needs === 'you') !== (kind === 'you') : needs !== null) issue(['steps', at, 'needs'], 'a YOU step whose turn has come needs you, and a run that is over needs nothing');
    });
    if (playbook_freed(run.body.steps, states).length > 0) issue(['steps'], 'one waits for nothing');
    if (run.state !== 'stopped' && (run.state === 'done') !== [...states.values()].every(is_settled)) issue(['state'], 'a run is done exactly when each step is settled');
    if ((run.state === 'open') !== (run.rev === 1)) issue(['rev'], 'a run has changed once it is over');
    if (run.state === 'open' && run.learned.length + run.taught.length > 0) issue(['learned'], 'a run teaches once it is over');
    if (run.taught.some((version) => version.run !== run.id)) issue(['taught'], 'names this run');
    if (run.added && !same(run.added.map(({ step }) => step), run.steps.slice(-run.added.length).map(({ step }) => step))) issue(['added'], 'are its last steps, in order');
    check_loops(run, ctx);
  });
export type PlaybookRun = z.infer<typeof playbook_run_schema>;

/** One playbook run in a list: how each step stands or ended, and the caveats it met, in a loop those of every round, each once. */
export const playbook_run_row_schema = z
  .object({
    ...run_fields,
    /** The playbook's, as it was run. */
    title: title_schema,
    steps: z.array(z.object({ step: step_id_schema, title: title_schema, state: z.enum(PLAYBOOK_STEP_STATES), needs: needs_schema, artifact: title_schema.optional(), delivery: delivery_schema.optional() })).min(1).max(PLAYBOOK_STEPS_MAX),
    caveats: z.array(z.object({ step: step_id_schema, ...playbook_caveat_schema.shape })).max(PLAYBOOK_STEPS_MAX * PLAYBOOK_CAVEATS_MAX * PLAYBOOK_ROUNDS_MAX),
  })
  .refine(...has_an_end);
export type PlaybookRunRow = z.infer<typeof playbook_run_row_schema>;

// ── A draft ───────────────────────────────────────────────────────────────────────────────────────────────────

const draft_fields = {
  id: playbook_draft_id_schema,
  at: at_schema,
  /** The session that wrote it, by its pane. */
  by: memory_author_schema,
  /** The playbook it changes and the rev it was written against. Null and 0: a new one. */
  playbook: playbook_id_schema.nullable(),
  rev: from_rev_schema,
};
const changes_or_new = rule(({ playbook, rev }: { playbook: string | null; rev: number }) => (playbook === null) === (rev === 0), 'rev', 'a change names the rev it changes');
/** A draft never changes. It goes when it is accepted or discarded. */
export const playbook_draft_schema = z.object({ ...draft_fields, body: playbook_body_schema }).refine(...changes_or_new);
export type PlaybookDraft = z.infer<typeof playbook_draft_schema>;
export const playbook_draft_row_schema = z.object({ ...draft_fields, title: title_schema }).refine(...changes_or_new);
export type PlaybookDraftRow = z.infer<typeof playbook_draft_row_schema>;

// ── An action: POST /playbooks/action ─────────────────────────────────────────────────────────────────────────

const names_its_rev = rule(({ id, if_rev }: { id?: string | undefined; if_rev: number }) => (id === undefined) === (if_rev === 0), 'if_rev', '0 for a new playbook, else the rev that was read');
const of_playbook = { id: playbook_id_schema, if_rev: rev_schema };
const of_run = { run: playbook_run_id_schema, if_rev: rev_schema };
const of_step = { ...of_run, step: step_id_schema };

/** Write a version. With no `id` and `if_rev` 0 it makes a playbook, and the bridge gives the id. */
export const playbook_save_schema = z.strictObject({ action: z.literal('save'), id: playbook_id_schema.optional(), if_rev: from_rev_schema, body: playbook_written_schema }).refine(...names_its_rev);
/** Take a playbook out of the list. It writes no version. */
export const playbook_archive_schema = z.strictObject({ action: z.literal('archive'), ...of_playbook });
/**
 * Remove a playbook for good, archived or not, with its versions, its runs and the drafts of a change to it. Nothing brings
 * it back. It is refused while a run of it is open, or while the session of a step of any of its runs is at work.
 */
export const playbook_delete_schema = z.strictObject({ action: z.literal('delete'), ...of_playbook });
/** Write the body of an earlier version, `to`, as a new one. It also brings an archived playbook back, whose newest version `to` may be. */
export const playbook_undo_schema = z.strictObject({ action: z.literal('undo'), ...of_playbook, to: rev_schema });
/**
 * Start a playbook run, with a note for the run and for any of its steps. RUN approves what the steps say. The same
 * request again while open gets that run. Parallel playbooks use a fresh request_id for each intentional start.
 */
export const playbook_start_schema = z.strictObject({
  action: z.literal('run'),
  ...of_playbook,
  note: note_schema.optional(),
  notes: z
    .array(z.strictObject({ step: step_id_schema, text: note_schema }))
    .max(PLAYBOOK_STEPS_MAX)
    .refine((notes) => distinct(notes.map(({ step }) => step)), 'a step has one note')
    .optional(),
  request_id: step_id_schema.optional(),
});
/** Settle a step by hand: a YOU step, or work that was finished without its agent. `text` is its result. */
export const playbook_done_schema = z.strictObject({ action: z.literal('done'), ...of_step, text: agent_line_schema.optional() });
/** `skip`: settle it undone. `retry`: a new session for a step whose session is gone; what it recorded stays. */
export const playbook_step_action_schema = z.strictObject({ action: z.enum(['skip', 'retry']), ...of_step });
/** `stop`: start nothing more. `close_sessions`: of a run that is over, close the sessions that are idle and still its own. */
export const playbook_run_action_schema = z.strictObject({ action: z.enum(['stop', 'close_sessions']), ...of_run });
/** Add lines a run offers to its playbook, as one version. `if_rev` is the playbook's. */
export const playbook_keep_schema = z.strictObject({
  action: z.literal('keep'),
  ...of_run,
  items: z
    .array(z.strictObject(learned_fields))
    .min(1)
    .max(PLAYBOOK_KEEP_MAX)
    .refine((items) => distinct(items.map(({ step, kind, text }) => JSON.stringify([step, kind, text]))), 'an item is named once'),
});
/** Make a draft a playbook, or a version of the one it changes, as it is or as the operator edited it. `if_rev` is that playbook's, 0 for a new one. */
export const playbook_accept_schema = z.strictObject({ action: z.literal('accept'), draft: playbook_draft_id_schema, if_rev: from_rev_schema, body: playbook_written_schema.optional() });
/**
 * JOIN: add the new steps of a draft to the open run of its playbook, once: owned by `playbook_joined`, see the note there.
 * `if_rev` is the run's. `waits` are the steps that will wait for the new ones, as the operator saw them: when one has begun
 * meanwhile this is `bad_state`. The playbook stays as it is unless `save` is true, which also accepts the draft. The draft goes.
 */
export const playbook_join_schema = z.strictObject({
  action: z.literal('join'),
  draft: playbook_draft_id_schema,
  ...of_run,
  waits: z.array(step_id_schema).max(PLAYBOOK_STEPS_MAX),
  save: z.boolean(),
  body: playbook_written_schema.optional(),
});
/** Delete a draft. It never changes, so there is no rev to name. */
export const playbook_discard_schema = z.strictObject({ action: z.literal('discard'), draft: playbook_draft_id_schema });
/** DESCRIBE IT: start a session in a saved directory that writes a draft of a new playbook. With `id`, ASK: it answers a question about that one, or writes a change to it. The bridge writes its prompt. */
export const playbook_describe_schema = z
  .strictObject({ action: z.literal('describe'), about: text_schema(PLAYBOOK_ABOUT_MAX), directory: directory_schema, id: playbook_id_schema.optional(), if_rev: from_rev_schema })
  .refine(...names_its_rev);

export const PLAYBOOK_ACTIONS = ['save', 'archive', 'delete', 'undo', 'run', 'done', 'skip', 'retry', 'stop', 'close_sessions', 'keep'] as const;
export const PLAYBOOK_DRAFT_ACTIONS = ['accept', 'join', 'discard', 'describe'] as const;
export const playbook_action_schema = z.discriminatedUnion('action', [
  playbook_save_schema,
  playbook_archive_schema,
  playbook_delete_schema,
  playbook_undo_schema,
  playbook_start_schema,
  playbook_done_schema,
  playbook_step_action_schema,
  playbook_run_action_schema,
  playbook_keep_schema,
  playbook_accept_schema,
  playbook_join_schema,
  playbook_discard_schema,
  playbook_describe_schema,
]);
export type PlaybookAction = z.infer<typeof playbook_action_schema>;
export type PlaybookActionInput = z.input<typeof playbook_action_schema>;

/** 200 for `save`, `archive`, `undo`, `keep` and `accept`: the playbook as it stands after it. */
export const playbook_saved_reply_schema = z.object({ ok: z.literal(true), playbook: playbook_schema });
export type PlaybookSavedReply = z.infer<typeof playbook_saved_reply_schema>;
/** 200 for `done`, `skip`, `retry`, `stop` and `join`: the run as it stands after it. */
export const playbook_run_action_reply_schema = z.object({ ok: z.literal(true), run: playbook_run_schema });
export type PlaybookRunActionReply = z.infer<typeof playbook_run_action_reply_schema>;
/** 200 for `run`. `replayed`: it was open already. `missing`: skills a step names that its directory does not have. The run started all the same. */
export const playbook_start_reply_schema = z.object({
  ok: z.literal(true),
  run: playbook_run_schema,
  replayed: z.boolean(),
  missing: z.array(z.object({ step: step_id_schema, skill: z.string().regex(PLAYBOOK_SKILL_RE) })).max(PLAYBOOK_STEPS_MAX * PLAYBOOK_SKILLS_MAX),
});
export type PlaybookStartReply = z.infer<typeof playbook_start_reply_schema>;
/** 200 for `close_sessions`: the steps whose session was closed, and those whose session is not idle. A session that is gone is in
 *  neither. A step of a loop had one in each round: it is in `left` while any of them is, and in `closed` once they all are. */
export const playbook_closed_reply_schema = z.object({ ok: z.literal(true), closed: z.array(step_id_schema).max(PLAYBOOK_STEPS_MAX), left: z.array(step_id_schema).max(PLAYBOOK_STEPS_MAX) });
export type PlaybookClosedReply = z.infer<typeof playbook_closed_reply_schema>;
/** 200 for `discard` and `delete`. */
export const playbook_discarded_reply_schema = z.object({ ok: z.literal(true) });
/** 200 for `describe`: the session that writes the draft. */
export const playbook_described_reply_schema = z.object({ ok: z.literal(true), session: memory_author_schema.shape.name, directory: directory_schema });
export type PlaybookDescribedReply = z.infer<typeof playbook_described_reply_schema>;

// ── A verb: POST /playbook/step ───────────────────────────────────────────────────────────────────────────────

/** Read the step's whole job. It can be read again at any time, also once the step is settled. */
export const playbook_brief_schema = z.strictObject({ verb: z.literal('brief') });
/** `text` alone adds a sub-step, and the same text again is the one that is there. `n` with `state` moves one. */
export const playbook_sub_schema = z
  .strictObject({ verb: z.literal('sub'), text: agent_line_schema.optional(), n: z.int().min(1).max(PLAYBOOK_SUB_STEPS_MAX).optional(), state: z.enum(PLAYBOOK_SUB_STEP_MOVES).optional() })
  .refine(({ text, n, state }) => (text === undefined ? n !== undefined && state !== undefined : n === undefined && state === undefined), 'has a text, or a number and a state');
/** Record what this run ran into. The same text again is one caveat, and `again` stays once it was said. */
export const playbook_note_caveat_schema = z.strictObject({ verb: z.literal('caveat'), text: agent_line_schema, again: z.boolean().default(false) });
/** Show a question on the step until the session works again after it. It is answered in the session, and kept nowhere. */
export const playbook_ask_schema = z.strictObject({ verb: z.literal('ask'), text: agent_line_schema });
/**
 * Settle the step. `text` goes to the steps after it. A step that is done answers with the result it has. `again`, from the last
 * step of a loop alone: another round is needed, and `text` says why. In the last round it ends the loop as `spent`. From any
 * other step it is `bad_state`, and so it is while a step of the loop is not settled: one was skipped before what it follows.
 * A session of an earlier round holds no step (`no_step`), but its `done`, sent again, still gets the result it had.
 */
export const playbook_finish_schema = z.strictObject({ verb: z.literal('done'), text: agent_line_schema, artifact: directory_schema.optional(), again: z.boolean().optional() });

export const PLAYBOOK_VERBS = ['brief', 'sub', 'caveat', 'ask', 'done'] as const;
export const playbook_verb_schema = z.discriminatedUnion('verb', [playbook_brief_schema, playbook_sub_schema, playbook_note_caveat_schema, playbook_ask_schema, playbook_finish_schema]);
export type PlaybookVerb = z.infer<typeof playbook_verb_schema>;

const came_to = { title: title_schema, state: z.enum(PLAYBOOK_SETTLED), result: agent_line_schema.nullable() };
/** What the brief of a step in a loop says of its rounds. In the first one the three lists are empty. */
export const playbook_brief_loop_schema = z.object({
  round: playbook_run_loop_schema.shape.round,
  rounds: playbook_run_loop_schema.shape.rounds,
  /** It is the step that ends the loop, or asks for another round. */
  last: z.boolean(),
  /** What each step of the round before this one came to, in the order of the body. */
  before: z.array(z.object(came_to)).max(PLAYBOOK_STEPS_MAX),
  /** What this step finished with in the rounds before that one, the first of them first. */
  tried: z.array(z.object({ round: playbook_round_schema.shape.round, result: agent_line_schema })).max(PLAYBOOK_ROUNDS_MAX - 2),
  /** The caveats of every step in every round before this one, each once, without those that the step lists already. */
  met: z.array(playbook_caveat_schema).max(PLAYBOOK_STEPS_MAX * PLAYBOOK_CAVEATS_MAX * (PLAYBOOK_ROUNDS_MAX - 1)),
});
export type PlaybookBriefLoop = z.infer<typeof playbook_brief_loop_schema>;
/**
 * 200 for `brief`: what the brief says. Its words, its order and the rules under it are the bridge's
 * (`bridge/tldrack/playbooks/brief.py`), which prints each text here so that it cannot pass for one of them.
 */
export const playbook_brief_reply_schema = z.object({
  ok: z.literal(true),
  /** The playbook's title. */
  playbook: title_schema,
  step: step_id_schema,
  title: title_schema,
  instruction: agent_fields.instruction,
  skills: skills_schema,
  ask_first: z.boolean(),
  /** What earlier runs left on the step. */
  caveats: lines_schema,
  usual: lines_schema,
  artifact: title_schema.optional(),
  /** The operator's, for this run and for this step. */
  run_note: note_schema.nullable(),
  note: note_schema.nullable(),
  /** The steps it follows, and what each finished with. `spent`: it ends a loop that was not green after so many rounds. */
  before: z.array(z.object({ ...came_to, spent: playbook_again_schema.shape.rounds.optional() })).max(PLAYBOOK_STEPS_MAX),
  /** Over 1: this is a retry, and the two lists below are what the sessions before this one recorded, with its own. In a loop
   *  all three are of this round. */
  attempt: seq_schema,
  sub_steps: sub_steps_schema,
  met: caveats_schema,
  /** Left out for a step of no loop. */
  loop: playbook_brief_loop_schema.optional(),
});
export type PlaybookBriefReply = z.infer<typeof playbook_brief_reply_schema>;
/** 200 for `sub`: the sub-step, with the number that moves it. */
export const playbook_sub_reply_schema = z.object({ ok: z.literal(true), sub_step: playbook_sub_step_schema });
export type PlaybookSubReply = z.infer<typeof playbook_sub_reply_schema>;
/** 200 for `caveat`. */
export const playbook_caveat_reply_schema = z.object({ ok: z.literal(true), caveat: playbook_caveat_schema });
export type PlaybookCaveatReply = z.infer<typeof playbook_caveat_reply_schema>;
/** 200 for `ask`. */
export const playbook_ask_reply_schema = z.object({ ok: z.literal(true) });
/** 200 for `done`: the result the step has (null: the operator settled it without one), and the sub-steps that were left open.
 *  `loop`, from the last step of one alone: how it stands now, so after `again` in the round that begins. */
export const playbook_finish_reply_schema = z.object({
  ok: z.literal(true),
  result: agent_line_schema.nullable(),
  open: z.array(playbook_sub_step_schema).max(PLAYBOOK_SUB_STEPS_MAX),
  replayed: z.boolean(),
  loop: playbook_run_loop_schema.pick({ round: true, rounds: true, ended: true }).optional(),
});
export type PlaybookFinishReply = z.infer<typeof playbook_finish_reply_schema>;

// ── A draft: POST /playbook/draft ─────────────────────────────────────────────────────────────────────────────

/** Propose a playbook, or with `id` a change to one. `if_rev` is the rev it was written against, 0 for a new one. The same
 *  one again from the same session, while it waits, is the draft that is there: an answer that was lost can be asked for again.
 *  `replaces`: a draft of this session that still waits, of the same playbook. The new one takes its place. */
export const playbook_propose_schema = z.strictObject({ id: playbook_id_schema.optional(), if_rev: from_rev_schema, body: playbook_written_schema, replaces: playbook_draft_id_schema.optional() }).refine(...names_its_rev);
export type PlaybookPropose = z.infer<typeof playbook_propose_schema>;
export const playbook_propose_reply_schema = z.object({ ok: z.literal(true), draft: playbook_draft_id_schema });
export type PlaybookProposeReply = z.infer<typeof playbook_propose_reply_schema>;

// ── Reads ─────────────────────────────────────────────────────────────────────────────────────────────────────

/** `?[show=]`: the playbooks, `live` ones unless it says `archived`, with every open run and draft. */
export const playbook_list_request_schema = z.strictObject({ show: z.enum(['live', 'archived']).default('live') });
/** `?id=[&before=]`: one playbook and its newest versions; `before` is a `rev`. */
export const playbook_detail_request_schema = z.strictObject({ id: playbook_id_schema, before: rev_schema.optional() });
/** `?id=&rev=`: one version of it, with its body. */
export const playbook_version_request_schema = z.strictObject({ id: playbook_id_schema, rev: rev_schema });
/** `?run=`: one playbook run. */
export const playbook_run_request_schema = z.strictObject({ run: playbook_run_id_schema });
/** `?runs=[&limit=][&before=]`: the runs of one playbook that are over, newest first; `before` is the last reply's `next_before`, a `seq`. */
export const playbook_runs_request_schema = z.strictObject({
  runs: playbook_id_schema,
  limit: z.int().min(1).max(PLAYBOOK_RUNS_PAGE_MAX).default(PLAYBOOK_RUNS_PAGE_DEFAULT),
  before: seq_schema.optional(),
});
/** `?draft=`: one draft. */
export const playbook_draft_request_schema = z.strictObject({ draft: playbook_draft_id_schema });
export const playbook_read_request_schema = z.union([
  playbook_detail_request_schema,
  playbook_version_request_schema,
  playbook_run_request_schema,
  playbook_runs_request_schema,
  playbook_draft_request_schema,
  playbook_list_request_schema,
]);
export type PlaybookReadRequest = z.infer<typeof playbook_read_request_schema>;
export type PlaybookReadRequestInput = z.input<typeof playbook_read_request_schema>;
/** `GET /playbooks/skills?directory=`. */
export const playbook_skills_request_schema = z.strictObject({ directory: directory_schema });
export type PlaybookSkillsRequest = z.infer<typeof playbook_skills_request_schema>;

/** A `GET /playbooks` request from its query string: owned by shared-memory.ts `query_fields` — see the note there. */
export function parse_playbooks_query(params: URLSearchParams): z.ZodSafeParseResult<PlaybookReadRequest> {
  return playbook_read_request_schema.safeParse(query_fields(params, ['limit', 'before', 'rev']));
}

/** The query string (no `?`) for any of the reads, or for the skills of a directory. What is undefined is left out. */
export function playbooks_query(request: PlaybookReadRequestInput | PlaybookSkillsRequest): string {
  return query_string({ ...request });
}

/** One playbook in the list. */
export const playbook_row_schema = z
  .object({
    ...playbook_fields,
    title: title_schema,
    summary: body_fields.summary,
    /** How many it has. */
    steps: z.int().min(0).max(PLAYBOOK_STEPS_MAX),
    /** The newest of its runs that is over. */
    last_run: z.object({ id: playbook_run_id_schema, state: z.enum(['done', 'stopped']), ended_at: at_schema }).nullable(),
  })
  .refine(...archive_is_idle);
export type PlaybookRow = z.infer<typeof playbook_row_schema>;

/** A session that DESCRIBE IT started, while no draft of it has come, or one that ASK started about a `playbook`, for as long as
 *  it is there: `drafted` says whether it has proposed. `asks` waits for the operator's answers, `writing` works, and `idle` does
 *  neither. `label` is the rack's name for it. */
export const playbook_writer_schema = z.object({
  session: z.string().min(1),
  /** What its drafts are known by: its name can change. Absent from a bridge that predates it. */
  lineage: session_lineage_schema.shape.id.optional(),
  label: z.string().nullable(),
  state: z.enum(['writing', 'asks', 'idle']),
  /** Null: it writes a new one. So it is from a bridge that predates ASK. */
  playbook: playbook_id_schema.nullable().default(null),
  drafted: z.boolean().default(false),
});
export type PlaybookWriter = z.infer<typeof playbook_writer_schema>;

/** 200 for the list, the newest playbook, run and draft first. `directories` are the saved launch directories a step can name. */
export const playbook_list_reply_schema = z
  .object({
    playbooks: z.array(playbook_row_schema).max(PLAYBOOKS_MAX),
    /** How many are archived. */
    archived: z.int().min(0).max(PLAYBOOKS_MAX),
    runs: z.array(playbook_run_row_schema).max(PLAYBOOK_RUNS_MAX),
    drafts: z.array(playbook_draft_row_schema).max(PLAYBOOK_DRAFTS_MAX),
    /** The oldest first. None from a bridge that predates them. */
    writers: z.array(playbook_writer_schema).default([]),
    directories: z.array(launch_directory_schema),
  })
  .refine(({ runs }) => runs.every(({ state }) => state === 'open'), { path: ['runs'], message: 'are open' });
export type PlaybookListReply = z.infer<typeof playbook_list_reply_schema>;

/** 200 for one playbook. One that is not there is `playbook: null` with no versions, not a 404 (a 404 is a bridge from before the route). */
export const playbook_detail_reply_schema = z
  .object({ playbook: playbook_schema.nullable(), versions: z.array(playbook_version_schema).max(PLAYBOOK_VERSIONS_PAGE), next_before: rev_schema.nullable() })
  .refine(({ versions, next_before }) => finding_paged(versions.map(({ rev }) => rev), next_before), 'versions are newest first by rev, and the cursor is the last rev')
  .refine(({ playbook, versions }) => (versions[0]?.rev ?? 0) <= (playbook?.rev ?? 0), 'no version is newer than its playbook');
export type PlaybookDetailReply = z.infer<typeof playbook_detail_reply_schema>;
/** 200 for one version. Null: there is none at that rev, or a later save took its place. */
export const playbook_version_reply_schema = z.object({ version: z.object({ ...playbook_version_schema.shape, body: playbook_body_schema }).nullable() });
export type PlaybookVersionReply = z.infer<typeof playbook_version_reply_schema>;
/** 200 for one run, or null. */
export const playbook_run_reply_schema = z.object({ run: playbook_run_schema.nullable() });
export type PlaybookRunReply = z.infer<typeof playbook_run_reply_schema>;
/** 200 for a page of past runs. `next_before` is null when this page reached the oldest. */
export const playbook_runs_reply_schema = z
  .object({ runs: z.array(playbook_run_row_schema).max(PLAYBOOK_RUNS_PAGE_MAX), next_before: seq_schema.nullable() })
  .refine(({ runs, next_before }) => finding_paged(runs.map(({ seq }) => seq), next_before), 'a page is newest first by seq, and its cursor is its last seq')
  .refine(({ runs }) => runs.every(({ state }) => state !== 'open'), { path: ['runs'], message: 'are over' });
export type PlaybookRunsReply = z.infer<typeof playbook_runs_reply_schema>;
/** 200 for one draft, or null. */
export const playbook_draft_reply_schema = z.object({ draft: playbook_draft_schema.nullable() });
export type PlaybookDraftReply = z.infer<typeof playbook_draft_reply_schema>;

/** `directory`: the project's own. `account`: a Claude account's. */
export const PLAYBOOK_SKILL_SOURCES = ['directory', 'account'] as const;
/** 200 for the skills of a directory. `about` is the start of what the skill says of itself. `partial`: only some of the accounts that can launch have it. */
export const playbook_skills_reply_schema = z.object({
  directory: directory_schema,
  skills: z
    .array(z.object({ name: z.string().regex(PLAYBOOK_SKILL_RE), about: agent_line_schema.nullable(), from: z.enum(PLAYBOOK_SKILL_SOURCES), partial: z.boolean() }))
    .max(PLAYBOOK_SKILLS_SHOWN)
    .refine((skills) => distinct(skills.map(({ name }) => name)), 'a name is there once'),
});
export type PlaybookSkillsReply = z.infer<typeof playbook_skills_reply_schema>;

// ── Refusals ──────────────────────────────────────────────────────────────────────────────────────────────────

/**
 * Every refusal, with its status; each one stored nothing and started nothing. A request that parses is asked in this
 * order: what it is about, its rev, the state, what it names, the room. Only `run` asks for an open run before its rev.
 *
 * - `invalid`: it does not parse, or an accept of a new playbook names a rev.
 * - `not_operator`: an action without the decision secret. `no_session`: a draft from no rack session. `no_step`: a verb
 *   from a session that holds no step, also one whose step was started again or went on to a next round.
 * - `stale_rev`: what the action is about has moved past `if_rev`. `run_open`: this playbook has an open run, blocking
 *   a start, archive or delete. Both carry the thing as it stands.
 * - `unknown_…`: no such thing. `unknown_directory` is one that is not a saved launch directory, `unknown_revision` also
 *   one that a later save took the place of.
 * - `bad_state`: the action does not apply to the state it is in (PLAYBOOK_STEP_CHANGES, an archived playbook, a run that
 *   is still open). `run_over`: the playbook run has ended.
 * - `session_alive`: a retry while the old session is there, or a delete while a session of the playbook is at work.
 * - `not_runnable`: no steps, or an agent step that says nothing. `not_offered`: a KEEP of a line the run does not offer.
 * - `cannot_start`: no session was started for DESCRIBE IT, such as when no account can. A step is `held` instead.
 * - `off`: the switch PLAYBOOKS_FEATURE. `full`: a cap would be passed.
 *
 * `unknown_directory` and `not_runnable` name the `steps` they are about.
 */
export const PLAYBOOK_REFUSALS = {
  invalid: 400,
  not_operator: 403,
  no_session: 403,
  no_step: 403,
  stale_rev: 409,
  run_open: 409,
  unknown_playbook: 422,
  unknown_revision: 422,
  unknown_run: 422,
  unknown_step: 422,
  unknown_sub_step: 422,
  unknown_draft: 422,
  unknown_directory: 422,
  bad_state: 422,
  run_over: 422,
  session_alive: 422,
  not_runnable: 422,
  not_offered: 422,
  off: 503,
  cannot_start: 503,
  full: 507,
} as const;
export type PlaybookRefusal = keyof typeof PLAYBOOK_REFUSALS;

const error_schema = z.string().max(FINDING_ERROR_MAX);

/** A 409, with what a reader needs to decide again: the playbook or the run, as it stands. */
export const playbook_conflict_reply_schema = z.union([
  z.object({ ok: z.literal(false), code: z.literal('stale_rev'), error: error_schema, playbook: playbook_schema }),
  z.object({ ok: z.literal(false), code: z.enum(['stale_rev', 'run_open']), error: error_schema, run: playbook_run_schema }),
]);
export type PlaybookConflictReply = z.infer<typeof playbook_conflict_reply_schema>;

/** Any refusal. One made before the route's own checks (an Origin, a missing database) may carry no `code`. `feature` comes with `off`. */
export const playbook_error_reply_schema = z.object({
  ok: z.literal(false).optional(),
  code: z.enum(Object.keys(PLAYBOOK_REFUSALS) as [PlaybookRefusal, ...PlaybookRefusal[]]).optional(),
  feature: z.string().max(80).optional(),
  steps: z.array(step_id_schema).max(PLAYBOOK_STEPS_MAX).optional(),
  error: error_schema,
});
export type PlaybookErrorReply = z.infer<typeof playbook_error_reply_schema>;
