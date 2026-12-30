/**
 * The rules in the header of `src/playbooks.ts`, in the fewest lines and without the store's caps. Replaying
 * fixtures/playbooks-exchange.json through it proves the fixture says what that header says, so a store that replays the
 * fixture too agrees with both. It stands in for four parts of the bridge: the store, the engine that claims and starts
 * steps, the rack's live sessions, which it is told, and what a finished run teaches.
 */
import {
  PLAYBOOKS_FEATURE,
  PLAYBOOK_CAVEATS_MAX,
  PLAYBOOK_LINES_MAX,
  PLAYBOOK_REFUSALS,
  PLAYBOOK_RUN_CHANGES,
  PLAYBOOK_SESSIONS_MAX,
  PLAYBOOK_SETTLED,
  PLAYBOOK_SUB_STEPS_MAX,
  PLAYBOOK_VERSIONS_PAGE,
  type Playbook,
  type PlaybookAction,
  type PlaybookAgentStep,
  type PlaybookBody,
  type PlaybookBriefLoop,
  type PlaybookBriefReply,
  type PlaybookCaveat,
  type PlaybookDraft,
  type PlaybookLearned,
  type PlaybookNeed,
  type PlaybookPropose,
  type PlaybookReadRequest,
  type PlaybookRefusal,
  type PlaybookRow,
  type PlaybookRun,
  type PlaybookRunLoop,
  type PlaybookRunRow,
  type PlaybookRunStep,
  type PlaybookSession,
  type PlaybookSkillsReply,
  type PlaybookStepEvent,
  type PlaybookVerb,
  type PlaybookVersion,
  playbook_changes,
  playbook_folds,
  playbook_freed,
  playbook_joined,
  playbook_loops,
  playbook_next_state,
  playbook_unready,
} from '../src/playbooks.ts';

export interface Answer {
  status: number;
  reply: Record<string, unknown>;
}
export interface Session {
  lineage: string;
  name: string;
}
/** What the rack sees of a live session: `idle` is a turn that ended. */
export type Live = Session & { doing: 'working' | 'asks' | 'idle' };
export interface World {
  directories: Array<{ label: string; path: string }>;
  skills: Record<string, PlaybookSkillsReply['skills']>;
}
/** A claim: the lineage made for it, and the directories some other work holds. */
export interface Claim {
  run: string;
  lineage: string;
  busy?: string[];
}
/** What starting a session for DESCRIBE IT comes to: its name, or null when no account can. */
export type Starts = string | null;

/** A run as it is stored: what is read from live sessions, and what it teaches, is added to each reply. */
type StoredStep = Omit<PlaybookRunStep, 'needs' | 'line' | 'session'> & { lineage: string | null };
/** `earlier`: what each step came to in the rounds of its loop that are over, the oldest first, with the session that did it. */
type StoredRun = Omit<PlaybookRun, 'steps' | 'learned' | 'taught' | 'loops'> & { steps: StoredStep[]; loops: PlaybookRunLoop[]; earlier: Earlier[] };
type Earlier = StoredStep & { round: number };
interface Held {
  record: Omit<Playbook, 'open_run'>;
  versions: Array<{ entry: PlaybookVersion; body: PlaybookBody }>;
}
type Made = Pick<PlaybookVersion, 'by'> & Partial<Pick<PlaybookVersion, 'run' | 'back_to'>>;
type Target = { run: StoredRun; step: StoredStep };

const ok = (reply: Record<string, unknown> = {}): Answer => ({ status: 200, reply: { ok: true, ...reply } });
const answer = (reply: Record<string, unknown>): Answer => ({ status: 200, reply });
const refuse = (code: PlaybookRefusal, more: Record<string, unknown> = {}): Answer => ({ status: PLAYBOOK_REFUSALS[code], reply: { ok: false, code, ...more } });
const same = (one: unknown, other: unknown) => JSON.stringify(one) === JSON.stringify(other);
const is_settled = ({ state }: Pick<StoredStep, 'state'>) => (PLAYBOOK_SETTLED as readonly string[]).includes(state);
const numbered = (prefix: string, n: number) => `${prefix}-${String(n).padStart(8, '0')}`;

export const OFF = refuse('off', { feature: PLAYBOOKS_FEATURE });
export const NOT_OPERATOR = refuse('not_operator');
export const NO_SESSION = refuse('no_session');

export class ReferencePlaybooks {
  private readonly held = new Map<string, Held>();
  private readonly runs = new Map<string, StoredRun>();
  private readonly drafts = new Map<string, PlaybookDraft>();
  private readonly world: World;
  private live = new Map<string, Live>();
  private readonly questions = new Map<string, string>();
  private readonly holds = new Map<string, string>();
  private drafted = 0;

  constructor(world: World) {
    this.world = world;
  }

  // ── What the bridge does itself ──

  /** The live sessions as they are now. A question goes once its session works again, or is gone. */
  sees(sessions: Live[]): void {
    const before = this.live;
    this.live = new Map(sessions.map((session) => [session.lineage, session]));
    for (const lineage of this.questions.keys()) {
      const doing = this.live.get(lineage)?.doing;
      if (doing === undefined || (doing === 'working' && before.get(lineage)?.doing !== 'working')) this.questions.delete(lineage);
    }
  }

  hears(lineage: string, line: string): void {
    this.questions.set(lineage, line);
  }

  hold(run: string, step: string, line: string): void {
    this.holds.set(`${run} ${step}`, line);
  }

  claim({ run: id, lineage, busy = [] }: Claim, at: number): Answer {
    const run = this.runs.get(id)!;
    const at_work = (one: StoredRun) => (one.state === 'open' ? one.steps.filter(({ state }) => state === 'starting' || state === 'running') : []);
    if (run.state !== 'open' || at_work(run).length >= PLAYBOOK_SESSIONS_MAX) return answer({ step: null });
    const exclusive = [...this.runs.values()].filter((one) => one.id === id || one.playbook !== run.playbook);
    const taken = new Set([...busy, ...exclusive.flatMap((one) => at_work(one).map(({ step }) => agent_step(one.body, step)!.directory))]);
    const step = run.steps.find((one) => {
      const work = agent_step(run.body, one.step);
      return one.state === 'ready' && work !== null && !taken.has(work.directory);
    });
    if (step === undefined) return answer({ step: null });
    this.move(step, 'claim');
    Object.assign(step, { lineage, attempt: step.attempt + 1, started_at: at });
    this.holds.delete(`${id} ${step.step}`);
    return answer({ step: step.step });
  }

  /** The session of a `starting` step is there (`up`), or never came (`lost`). */
  settle_start(lineage: string, event: 'up' | 'lost'): Answer {
    const { run, step } = this.holder(lineage)!;
    this.move(step, event);
    if (event === 'lost') Object.assign(step, { lineage: null, started_at: null });
    return answer({ run: run.id, step: step.step, state: step.state });
  }

  /** What the snapshot says on the row of a session. */
  row(lineage: string): Answer {
    const found = this.holder(lineage) ?? this.passed(lineage);
    if (found === null) return answer({ playbook: null });
    const { run, step } = found;
    const { title } = run.body.steps.find(({ id }) => id === step.step)!;
    return answer({ playbook: { run: run.id, playbook: run.playbook, step: step.step, title: run.body.title, step_title: title } satisfies PlaybookSession });
  }

  // ── The operator's actions ──

  act(action: PlaybookAction, at: number, starts: Starts = null): Answer {
    switch (action.action) {
      case 'save':
        return action.id === undefined ? this.create(action.body, 'operator', at) : this.change(action.id, action.if_rev, action.body, { by: 'operator' }, at);
      case 'archive':
      case 'delete':
      case 'undo':
      case 'run':
        return this.on_playbook(action, at);
      case 'accept':
        return this.accept(action, at);
      case 'join':
        return this.join(action, at);
      case 'discard':
        return this.drafts.delete(action.draft) ? ok() : refuse('unknown_draft');
      case 'describe':
        return this.describe(action, starts);
      case 'done':
      case 'skip':
      case 'retry':
        return this.on_step(action, at);
      default:
        return this.on_run(action, at);
    }
  }

  private on_playbook(action: Extract<PlaybookAction, { action: 'archive' | 'delete' | 'undo' | 'run' }>, at: number): Answer {
    const target = this.held.get(action.id);
    if (target === undefined) return refuse('unknown_playbook');
    const { record } = target;
    const open = this.open_run(action.id);
    if (action.action === 'run') return this.start(target, action, at);
    if (action.action === 'undo') {
      const back = target.versions.find(({ entry }) => entry.rev === action.to);
      if (!record.archived && back !== undefined && same(back.body, record.body)) return ok({ playbook: this.playbook(target) });
      if (record.rev !== action.if_rev) return refuse('stale_rev', { playbook: this.playbook(target) });
      if (back === undefined) return refuse('unknown_revision');
      record.archived = false;
      this.write(target, back.body, { by: 'operator', back_to: action.to }, at);
      return ok({ playbook: this.playbook(target) });
    }
    if (record.rev !== action.if_rev) return refuse('stale_rev', { playbook: this.playbook(target) });
    if (open !== undefined) return refuse('run_open', { run: this.whole(open) });
    if (action.action === 'delete') return this.remove(action.id);
    if (record.archived) return refuse('bad_state');
    record.archived = true;
    return ok({ playbook: this.playbook(target) });
  }

  /** A playbook goes with its runs and the drafts of a change to it, unless a session of it is at work. */
  private remove(id: string): Answer {
    const runs = [...this.runs.values()].filter(({ playbook }) => playbook === id);
    const at_work = (lineage: string | null) => (this.live.get(lineage ?? '')?.doing ?? 'idle') !== 'idle' || this.questions.has(lineage ?? '');
    if (runs.some(({ steps, earlier }) => [...steps, ...earlier].some(({ lineage }) => at_work(lineage)))) return refuse('session_alive');
    for (const run of runs) this.runs.delete(run.id);
    for (const draft of this.drafts.values()) if (draft.playbook === id) this.drafts.delete(draft.id);
    this.held.delete(id);
    return ok();
  }

  private start({ record }: Held, { if_rev, note: said, notes = [], request_id }: Extract<PlaybookAction, { action: 'run' }>, at: number): Answer {
    const { id, rev, body } = record;
    const note = said ?? null;
    const note_of = (step: string) => notes.find((one) => one.step === step)?.text ?? null;
    const missing = body.steps.flatMap((step) =>
      step.kind === 'agent' ? step.skills.filter((skill) => !this.world.skills[step.directory]?.some(({ name }) => name === skill)).map((skill) => ({ step: step.id, skill })) : [],
    );
    const open = this.open_run(id, body.parallel ? request_id : undefined);
    if (open !== undefined) {
      const again = open.request_id === request_id && open.playbook_rev === if_rev && open.note === note && notes.length === open.steps.filter((step) => step.note !== null).length && notes.every(({ step, text }) => open.steps.some((one) => one.step === step && one.note === text));
      return again ? ok({ run: this.whole(open), replayed: true, missing }) : refuse('run_open', { run: this.whole(open) });
    }
    if (rev !== if_rev) return refuse('stale_rev', { playbook: this.playbook(this.held.get(id)!) });
    if (record.archived) return refuse('bad_state');
    if (notes.some(({ step }) => !body.steps.some((one) => one.id === step))) return refuse('unknown_step');
    const unready = playbook_unready(body);
    if (body.steps.length === 0 || unready.length > 0) return refuse('not_runnable', { steps: unready });
    const unsaved = this.unsaved(body);
    if (unsaved.length > 0) return refuse('unknown_directory', { steps: unsaved });
    const seq = this.runs.size + 1;
    const steps = body.steps.map((step): StoredStep => ({ ...new_step(step.id), note: note_of(step.id) }));
    const run: StoredRun = { id: numbered('RUN', seq), seq, playbook: id, playbook_rev: rev, state: 'open', note, started_at: at, ended_at: null, rev: 1, body, steps, loops: loops_of(body), earlier: [] };
    if (request_id) run.request_id = request_id;
    // A step with nothing before it starts as `ready`: that is where it begins, not a change it makes.
    for (const step of steps) if (playbook_freed(body.steps, states_of(run)).includes(step.step)) step.state = 'ready';
    this.runs.set(run.id, run);
    return ok({ run: this.whole(run), replayed: false, missing });
  }

  private on_step(action: Extract<PlaybookAction, { action: 'done' | 'skip' | 'retry' }>, at: number): Answer {
    const run = this.runs.get(action.run);
    if (run === undefined) return refuse('unknown_run');
    const step = run.steps.find((one) => one.step === action.step);
    if (step === undefined) return refuse('unknown_step');
    if (step.rev !== action.if_rev) return refuse('stale_rev', { run: this.whole(run) });
    if (run.state !== 'open') return refuse('run_over');
    if (playbook_next_state(step.state, action.action) === null) return refuse('bad_state');
    if (action.action === 'retry') {
      if (this.live.has(step.lineage!)) return refuse('session_alive');
      this.move(step, 'retry');
      Object.assign(step, { lineage: null, started_at: null });
    } else {
      this.settle({ run, step }, action.action, 'operator', action.action === 'done' ? (action.text ?? null) : null, at);
    }
    return ok({ run: this.whole(run) });
  }

  private on_run(action: Extract<PlaybookAction, { action: 'stop' | 'close_sessions' | 'keep' }>, at: number): Answer {
    const run = this.runs.get(action.run);
    if (run === undefined) return refuse('unknown_run');
    if (action.action === 'keep') return this.keep(run, action, at);
    if (run.rev !== action.if_rev) return refuse('stale_rev', { run: this.whole(run) });
    if (action.action === 'stop') {
      if (run.state !== 'open') return refuse('run_over');
      this.end(run, PLAYBOOK_RUN_CHANGES.stop.open, at);
      return ok({ run: this.whole(run) });
    }
    if (run.state === 'open') return refuse('bad_state');
    const there = [...run.earlier, ...run.steps].filter(({ lineage }) => lineage !== null && this.live.has(lineage));
    const idle = there.filter(({ lineage }) => this.live.get(lineage!)!.doing === 'idle');
    for (const { lineage } of idle) this.live.delete(lineage!);
    const has = (some: StoredStep[], name: string) => some.some(({ step }) => step === name);
    const left = run.steps.map(({ step }) => step).filter((name) => has(there.filter((one) => !idle.includes(one)), name));
    return ok({ closed: run.steps.map(({ step }) => step).filter((name) => has(idle, name) && !left.includes(name)), left });
  }

  private keep(run: StoredRun, { if_rev, items }: Extract<PlaybookAction, { action: 'keep' }>, at: number): Answer {
    const target = this.held.get(run.playbook)!;
    const { record } = target;
    if (record.rev !== if_rev) return refuse('stale_rev', { playbook: this.playbook(target) });
    if (run.state === 'open' || record.archived) return refuse('bad_state');
    const offered = this.learned(run);
    const picked = items.map((item) => offered.find(({ step, kind, text }) => same([step, kind, text], [item.step, item.kind, item.text])));
    if (picked.includes(undefined)) return refuse('not_offered');
    const { body, left } = with_lines(record.body, picked as PlaybookLearned[]);
    if (left > 0) return refuse('full');
    this.write(target, body, { by: 'operator', run: run.id }, at);
    return ok({ playbook: this.playbook(target) });
  }

  private accept({ draft: id, if_rev, body }: Extract<PlaybookAction, { action: 'accept' }>, at: number): Answer {
    const draft = this.drafts.get(id);
    if (draft === undefined) return refuse('unknown_draft');
    if (draft.playbook === null) {
      if (if_rev !== 0) return refuse('invalid');
      this.drafts.delete(id);
      return this.create(body ?? draft.body, 'draft', at);
    }
    const target = this.held.get(draft.playbook)!;
    if (target.record.rev !== if_rev || target.record.rev !== draft.rev) return refuse('stale_rev', { playbook: this.playbook(target) });
    if (target.record.archived) return refuse('bad_state');
    this.drafts.delete(id);
    this.write(target, body ?? draft.body, { by: 'draft' }, at);
    return ok({ playbook: this.playbook(target) });
  }

  /** The new steps of a draft go into the open run, and with `save` the draft is a version of the playbook too. */
  private join({ draft: id, run: run_id, if_rev, waits, save, body: edited }: Extract<PlaybookAction, { action: 'join' }>, at: number): Answer {
    const draft = this.drafts.get(id);
    if (draft === undefined) return refuse('unknown_draft');
    const run = this.runs.get(run_id);
    if (run === undefined) return refuse('unknown_run');
    if (run.rev !== if_rev) return refuse('stale_rev', { run: this.whole(run) });
    if (draft.playbook !== run.playbook) return refuse('bad_state');
    const target = this.held.get(run.playbook)!;
    if (target.record.rev !== draft.rev) return refuse('stale_rev', { playbook: this.playbook(target) });
    if (run.state !== 'open') return refuse('run_over');
    const body = edited ?? draft.body;
    const joined = playbook_joined(run, states_of(run), target.record.body, body);
    if (joined === null || !same(joined.waits, waits)) return refuse('bad_state');
    const fresh = { ...body, steps: joined.body.steps.filter((step) => joined.added.includes(step.id)) };
    if (playbook_unready(fresh).length > 0) return refuse('not_runnable', { steps: playbook_unready(fresh) });
    if (this.unsaved(fresh).length > 0) return refuse('unknown_directory', { steps: this.unsaved(fresh) });
    run.body = joined.body;
    run.loops = loops_of(run.body).map((loop) => run.loops.find(({ step }) => step === loop.step) ?? loop);
    run.steps.push(...joined.added.map(new_step));
    run.added = [...(run.added ?? []), ...joined.added.map((step) => ({ step, saved_as: null }))];
    // Also one that joined alone before: the draft had it, so the playbook has it now.
    const saved = new Map([...joined.ids].map(([is, step]) => [step, is]));
    if (save) run.added = run.added.map(({ step, saved_as }) => ({ step, saved_as: saved_as ?? saved.get(step) ?? null }));
    const freed = playbook_freed(run.body.steps, states_of(run));
    for (const step of run.steps) if (freed.includes(step.step)) step.state = 'ready';
    this.drafts.delete(id);
    if (save) this.write(target, body, { by: 'draft' }, at);
    return ok({ run: this.whole(run) });
  }

  private describe({ directory, id, if_rev }: Extract<PlaybookAction, { action: 'describe' }>, starts: Starts): Answer {
    const refused = id === undefined ? null : this.changeable(id, if_rev);
    if (refused !== null) return refused;
    if (!this.world.directories.some(({ path }) => path === directory)) return refuse('unknown_directory');
    return starts === null ? refuse('cannot_start') : ok({ session: starts, directory });
  }

  // ── A step's agent, and any session ──

  verb(verb: PlaybookVerb, session: Session | undefined, at: number): Answer {
    const target = session === undefined ? null : this.holder(session.lineage);
    if (target === null) return this.too_late(verb, session);
    const { run, step } = target;
    if (run.state === 'open' && step.state === 'starting') this.move(step, 'up');
    if (verb.verb === 'brief') return this.brief(target);
    const open = () => step.sub_steps.filter(({ state }) => state !== 'done');
    if (verb.verb === 'done' && step.state === 'done') return ok({ result: step.result, open: open(), replayed: true, ...loop_now(target) });
    if (run.state !== 'open') return refuse('run_over');
    if (step.state !== 'running') return refuse('bad_state');
    switch (verb.verb) {
      case 'sub': {
        if (verb.text === undefined) {
          const row = step.sub_steps.find(({ n }) => n === verb.n);
          if (row === undefined) return refuse('unknown_sub_step');
          row.state = verb.state!;
          return ok({ sub_step: { ...row } });
        }
        const known = step.sub_steps.find(({ text }) => text === verb.text);
        if (known === undefined && step.sub_steps.length === PLAYBOOK_SUB_STEPS_MAX) return refuse('full');
        const row = known ?? { n: step.sub_steps.length + 1, text: verb.text, state: 'todo' as const };
        if (known === undefined) step.sub_steps.push(row);
        return ok({ sub_step: { ...row } });
      }
      case 'caveat': {
        const known = step.caveats.find(({ text }) => text === verb.text);
        if (known === undefined && step.caveats.length === PLAYBOOK_CAVEATS_MAX) return refuse('full');
        const row: PlaybookCaveat = known ?? { text: verb.text, again: false };
        row.again ||= verb.again;
        if (known === undefined) step.caveats.push(row);
        return ok({ caveat: { ...row } });
      }
      case 'ask':
        this.questions.set(step.lineage!, verb.text);
        return ok();
      default: {
        const loop = playbook_loops(run.body.steps).find((one) => one.step === step.step);
        const unsettled = run.steps.filter((one) => one !== step && loop?.steps.includes(one.step) && !is_settled(one)).map((one) => one.step);
        if (verb.again && loop === undefined) return refuse('bad_state');
        if (verb.again && unsettled.length > 0) return refuse('bad_state', { steps: unsettled });
        const left = open(); // a next round takes them from the step
        this.settle(target, 'finish', 'agent', verb.text, at, verb.again);
        return ok({ result: verb.text, open: left, replayed: false, ...loop_now(target) });
      }
    }
  }

  /** A session that holds no step. The `done` of an earlier round, sent again, has the answer it had, and nothing else is taken. */
  private too_late(verb: PlaybookVerb, session: Session | undefined): Answer {
    const target = session === undefined ? null : this.passed(session.lineage);
    if (target === null || verb.verb !== 'done' || target.step.state !== 'done') return refuse('no_step');
    const { result, sub_steps } = target.step;
    return ok({ result, open: sub_steps.filter(({ state }) => state !== 'done'), replayed: true, ...loop_now(target) });
  }

  propose({ id, if_rev, body, replaces }: PlaybookPropose, session: Session | undefined, at: number): Answer {
    if (session === undefined) return NO_SESSION;
    const refused = id === undefined ? null : this.changeable(id, if_rev);
    if (refused !== null) return refused;
    const unsaved = this.unsaved(body);
    if (unsaved.length > 0) return refuse('unknown_directory', { steps: unsaved });
    const known = [...this.drafts.values()].find((one) => one.by.lineage === session.lineage && one.playbook === (id ?? null) && one.rev === if_rev && same(one.body, body));
    if (known !== undefined) return ok({ draft: known.id });
    if (replaces !== undefined) {
      const old = this.drafts.get(replaces);
      if (old?.by.lineage !== session.lineage || old.playbook !== (id ?? null)) return refuse('unknown_draft');
      this.drafts.delete(replaces);
    }
    this.drafted += 1;
    const draft = numbered('DRAFT', this.drafted);
    this.drafts.set(draft, { id: draft, at, by: { lineage: session.lineage, name: session.name }, playbook: id ?? null, rev: if_rev, body });
    return ok({ draft });
  }

  private brief({ run, step }: Target): Answer {
    const { title, kind: _kind, id, after, position: _position, directory: _directory, again: _again, ...work } = agent_step(run.body, step.step)!;
    const before = after.map((name) => {
      const loop = run.loops.find((one) => one.step === name);
      return { ...came_to(run, run.steps.find((one) => one.step === name)!), ...(loop?.ended === 'spent' && { spent: loop.rounds }) };
    });
    const { note, sub_steps, caveats: met } = step;
    const own = run.earlier.filter((one) => one.step === step.step);
    const attempt = step.attempt - (own.at(-1)?.attempt ?? 0);
    const inside = playbook_loops(run.body.steps).find(({ steps }) => steps.includes(step.step));
    const brief = { playbook: run.body.title, step: id, title, ...work, run_note: run.note, note, before, attempt, sub_steps, met } satisfies Omit<PlaybookBriefReply, 'ok'>;
    if (inside === undefined) return ok(brief);
    const { round, rounds } = run.loops.find((one) => one.step === inside.step)!;
    const earlier = run.earlier.filter((one) => inside.steps.includes(one.step));
    const loop: PlaybookBriefLoop = {
      round,
      rounds,
      last: inside.step === step.step,
      before: earlier.filter((one) => one.round === round - 1).map((one) => came_to(run, one)),
      tried: own.filter((one) => one.round < round - 1 && one.result !== null).map((one) => ({ round: one.round, result: one.result! })),
      met: once(earlier.flatMap(({ caveats }) => caveats)).filter(({ text }) => !work.caveats.includes(text)),
    };
    return ok({ ...brief, loop });
  }

  // ── Reads ──

  read(request: PlaybookReadRequest): Answer {
    if ('run' in request) {
      const run = this.runs.get(request.run);
      return answer({ run: run === undefined ? null : this.whole(run) });
    }
    if ('draft' in request) return answer({ draft: this.drafts.get(request.draft) ?? null });
    if ('runs' in request) {
      const { runs: id, limit, before } = request;
      const over = this.newest_runs().filter((run) => run.playbook === id && run.state !== 'open' && (before === undefined || run.seq < before));
      const runs = over.slice(0, limit).map((run) => this.run_row(run));
      return answer({ runs, next_before: over.length > limit ? runs.at(-1)!.seq : null });
    }
    if ('id' in request) {
      const target = this.held.get(request.id);
      const versions = [...(target?.versions ?? [])].reverse();
      if ('rev' in request) {
        const found = versions.find(({ entry }) => entry.rev === request.rev);
        return answer({ version: found === undefined ? null : { ...found.entry, body: found.body } });
      }
      const { before } = request;
      const older = versions.map(({ entry }) => entry).filter(({ rev }) => before === undefined || rev < before);
      const shown = older.slice(0, PLAYBOOK_VERSIONS_PAGE);
      return answer({ playbook: target === undefined ? null : this.playbook(target), versions: shown, next_before: older.length > shown.length ? shown.at(-1)!.rev : null });
    }
    const all = [...this.held.values()].reverse();
    return answer({
      playbooks: all.filter(({ record }) => record.archived === (request.show === 'archived')).map((one) => this.playbook_row(one)),
      archived: all.filter(({ record }) => record.archived).length,
      runs: this.newest_runs().filter(({ state }) => state === 'open').map((run) => this.run_row(run)),
      drafts: [...this.drafts.values()].reverse().map(({ body, ...draft }) => ({ ...draft, title: body.title })),
      writers: [],
      directories: this.world.directories,
    });
  }

  skills(directory: string): Answer {
    if (!this.world.directories.some(({ path }) => path === directory)) return refuse('unknown_directory');
    return answer({ directory, skills: this.world.skills[directory] ?? [] });
  }

  // ── Parts ──

  private create(body: PlaybookBody, by: 'operator' | 'draft', at: number): Answer {
    const id = numbered('P', this.held.size + 1);
    const entry: PlaybookVersion = { rev: 1, at, by, run: null, back_to: null, previous: null, changes: playbook_changes(null, body) };
    const made: Held = { record: { id, rev: 1, updated_at: at, archived: false, body }, versions: [{ entry, body }] };
    this.held.set(id, made);
    return ok({ playbook: this.playbook(made) });
  }

  private change(id: string, if_rev: number, body: PlaybookBody, made: Made, at: number): Answer {
    const target = this.held.get(id);
    if (target === undefined) return refuse('unknown_playbook');
    if (!target.record.archived && same(target.record.body, body)) return ok({ playbook: this.playbook(target) });
    const refused = this.changeable(id, if_rev);
    if (refused !== null) return refused;
    this.write(target, body, made, at);
    return ok({ playbook: this.playbook(target) });
  }

  /** Why nothing can be written to a playbook, or null. */
  private changeable(id: string, if_rev: number): Answer | null {
    const target = this.held.get(id);
    if (target === undefined) return refuse('unknown_playbook');
    if (target.record.rev !== if_rev) return refuse('stale_rev', { playbook: this.playbook(target) });
    return target.record.archived ? refuse('bad_state') : null;
  }

  private write({ record, versions }: Held, body: PlaybookBody, { by, run = null, back_to = null }: Made, at: number): void {
    if (same(record.body, body)) return;
    const last = versions.at(-1)!.entry;
    const pinned = [...this.runs.values()].some((one) => one.playbook === record.id && one.playbook_rev === last.rev);
    const plain = by === 'operator' && run === null && back_to === null;
    if (plain && playbook_folds(last, pinned, at)) versions.pop();
    const before = versions.at(-1);
    const rev = record.rev + 1;
    versions.push({ entry: { rev, at, by, run, back_to, previous: before?.entry.rev ?? null, changes: playbook_changes(before?.body ?? null, body) }, body });
    Object.assign(record, { rev, updated_at: at, body });
  }

  private move(step: StoredStep, event: PlaybookStepEvent): void {
    step.state = playbook_next_state(step.state, event)!;
    step.rev += 1;
  }

  /** End a step, free what waited for it, and end the run when nothing is left. `again`: another round of the loop it ends. */
  private settle({ run, step }: Target, event: 'finish' | 'done' | 'skip', by: 'agent' | 'operator', result: string | null, at: number, again = false): void {
    this.move(step, event);
    Object.assign(step, { by, result, ended_at: at });
    const loop = run.loops.find((one) => one.step === step.step);
    if (loop && again && loop.round < loop.rounds) this.next_round(run, loop);
    else if (loop) loop.ended = again ? 'spent' : event === 'skip' ? 'stopped' : 'green';
    for (const id of playbook_freed(run.body.steps, states_of(run))) this.move(run.steps.find((one) => one.step === id)!, 'free');
    if (!run.steps.every(is_settled)) return;
    this.end(run, PLAYBOOK_RUN_CHANGES.settle.open, at);
    const target = this.held.get(run.playbook)!;
    if (target.record.body.learn === 'auto') this.write(target, with_lines(target.record.body, this.learned(run).filter(({ again }) => again)).body, { by: 'run', run: run.id }, at);
  }

  /** Keep what each step of the loop came to, and have it wait again as one that never ran, but for its rev and its attempts. */
  private next_round(run: StoredRun, loop: PlaybookRunLoop): void {
    const { steps: inside } = playbook_loops(run.body.steps).find((one) => one.step === loop.step)!;
    const steps = run.steps.filter(({ step }) => inside.includes(step));
    run.earlier.push(...steps.map((step) => ({ ...structuredClone(step), round: loop.round })));
    const kept = steps.map(({ step, state, result, started_at, ended_at, sub_steps, caveats }) => ({ step, state: state as 'done' | 'skipped', result, started_at, ended_at: ended_at!, sub_steps, caveats }));
    loop.past.push({ round: loop.round, steps: kept });
    loop.round += 1;
    for (const step of steps) {
      this.move(step, 'again');
      const { state: _state, rev: _rev, attempt: _attempt, note: _note, ...nothing } = new_step(step.step);
      Object.assign(step, nothing);
    }
  }

  private end(run: StoredRun, state: 'done' | 'stopped', at: number): void {
    Object.assign(run, { state, rev: run.rev + 1, ended_at: at });
    for (const loop of run.loops) loop.ended ??= 'stopped';
  }

  private learned(run: StoredRun): PlaybookLearned[] {
    const { record } = this.held.get(run.playbook)!;
    if (run.state === 'open' || record.archived) return [];
    const before = this.newest_runs().find((one) => one.playbook === run.playbook && one.state === 'done' && one.seq < run.seq);
    return run.steps.flatMap(({ step }) => {
      const now = agent_step(record.body, step);
      if (now === null || alone(run, step)) return [];
      const given = agent_step(run.body, step)!;
      const told = before && agent_step(before.body, step)?.usual;
      const earlier = before ? parts(before, step).filter((text) => !alone(before, step) && !told?.includes(text)) : [];
      return [
        ...met(run, step).filter(({ text }) => ![...now.caveats, ...given.caveats].includes(text)).map(({ text, again }) => ({ step, kind: 'caveat' as const, text, again })),
        ...parts(run, step).filter((text) => ![...now.usual, ...given.usual].includes(text)).map((text) => ({ step, kind: 'usual' as const, text, again: earlier.includes(text) })),
      ];
    });
  }

  private unsaved({ steps }: PlaybookBody): string[] {
    return steps.flatMap((step) => (step.kind === 'agent' && !this.world.directories.some(({ path }) => path === step.directory) ? [step.id] : []));
  }

  /** The step that holds a lineage. A step started again holds its newest one only. */
  private holder(lineage: string): Target | null {
    for (const run of this.runs.values()) for (const step of run.steps) if (step.lineage === lineage) return { run, step };
    return null;
  }

  /** What a step came to in the earlier round that this lineage worked on it. */
  private passed(lineage: string): Target | null {
    for (const run of this.runs.values()) for (const step of run.earlier) if (step.lineage === lineage) return { run, step };
    return null;
  }

  private open_run(playbook: string, request_id?: string): StoredRun | undefined {
    return this.newest_runs().find((run) => run.playbook === playbook && run.state === 'open' && (!request_id || !run.body.parallel || run.request_id === request_id));
  }

  private newest_runs(): StoredRun[] {
    return [...this.runs.values()].reverse();
  }

  private playbook({ record: { body, ...record } }: Held): Playbook {
    return structuredClone({ ...record, open_run: this.open_run(record.id)?.id ?? null, body });
  }

  private playbook_row({ record }: Held): PlaybookRow {
    const { id, rev, updated_at, archived, body } = record;
    const last = this.newest_runs().find((run) => run.playbook === id && run.state !== 'open');
    const last_run = last === undefined ? null : { id: last.id, state: last.state as 'done' | 'stopped', ended_at: last.ended_at! };
    return { id, rev, updated_at, archived, open_run: this.open_run(id)?.id ?? null, title: body.title, summary: body.summary, steps: body.steps.length, last_run };
  }

  /** What a step waits for, from its session as the rack sees it now. */
  private needs(run: StoredRun, { step, state, lineage }: StoredStep): { needs: PlaybookNeed | null; line: string | null } {
    if (run.state !== 'open') return { needs: null, line: null };
    if (state === 'ready') {
      if (agent_step(run.body, step) === null) return { needs: 'you', line: null };
      const why = this.holds.get(`${run.id} ${step}`);
      return why === undefined ? { needs: null, line: null } : { needs: 'held', line: why };
    }
    if (state !== 'running') return { needs: null, line: null };
    const session = this.live.get(lineage!);
    if (session === undefined) return { needs: 'gone', line: null };
    if (session.doing === 'asks' || this.questions.has(lineage!)) return { needs: 'asks', line: this.questions.get(lineage!) ?? null };
    return { needs: session.doing === 'idle' ? 'stopped' : null, line: null };
  }

  private whole(run: StoredRun): PlaybookRun {
    const steps = run.steps.map(({ lineage, ...step }) => ({ ...step, ...this.needs(run, { lineage, ...step }), session: lineage === null ? null : { lineage, name: this.live.get(lineage)?.name ?? null } }));
    const taught = this.held.get(run.playbook)!.versions.map(({ entry }) => entry).filter((version) => version.run === run.id).reverse();
    const { loops, earlier: _earlier, ...bare } = run;
    return structuredClone({ ...bare, steps, learned: this.learned(run), taught, ...(loops.length > 0 && { loops }) });
  }

  private run_row(run: StoredRun): PlaybookRunRow {
    const { rev: _rev, body, steps, added: _added, loops: _loops, earlier: _earlier, ...row } = run;
    return {
      ...row,
      title: body.title,
      steps: steps.map((step, at) => ({ step: step.step, title: body.steps[at]!.title, state: step.state, needs: this.needs(run, step).needs })),
      caveats: steps.flatMap(({ step }) => met(run, step).map((caveat) => ({ step, ...caveat }))),
    };
  }
}

/** It joined the run, and the playbook has no step that it is, or has it under another id. */
const alone = (run: StoredRun, step: string) => !!run.added?.some((one) => one.step === step && one.saved_as !== step);

const new_step = (step: string): StoredStep => ({ step, state: 'waiting', rev: 1, attempt: 0, note: null, lineage: null, result: null, by: null, started_at: null, ended_at: null, sub_steps: [], caveats: [] });

/** The loops of a body, as a run of it begins. */
const loops_of = (body: PlaybookBody): PlaybookRunLoop[] => playbook_loops(body.steps).map(({ step, rounds }) => ({ step, round: 1, rounds, ended: null, past: [] }));
/** How the loop that a step ends stands, for the answer to its `done`. */
function loop_now({ run, step }: Target): { loop?: Pick<PlaybookRunLoop, 'round' | 'rounds' | 'ended'> } {
  const loop = run.loops.find((one) => one.step === step.step);
  return loop ? { loop: { round: loop.round, rounds: loop.rounds, ended: loop.ended } } : {};
}
const came_to = (run: StoredRun, { step, state, result }: StoredStep) => ({ title: run.body.steps.find(({ id }) => id === step)!.title, state: state as 'done' | 'skipped', result });

/** Each caveat once, and for the next run too once one of them said so. */
const once = (caveats: PlaybookCaveat[]): PlaybookCaveat[] => [...new Set(caveats.map(({ text }) => text))].map((text) => ({ text, again: caveats.some((one) => one.text === text && one.again) }));
const in_each_round = (run: StoredRun, step: string) => [...run.earlier, ...run.steps].filter((one) => one.step === step);
const met = (run: StoredRun, step: string) => once(in_each_round(run, step).flatMap(({ caveats }) => caveats));
const parts = (run: StoredRun, step: string) => [...new Set(in_each_round(run, step).flatMap(({ sub_steps }) => sub_steps.map(({ text }) => text)))];

const states_of = (run: StoredRun) => new Map(run.steps.map(({ step, state }) => [step, state]));

function agent_step({ steps }: PlaybookBody, id: string): PlaybookAgentStep | null {
  const step = steps.find((one) => one.id === id);
  return step?.kind === 'agent' ? step : null;
}

/** A body with the picked lines added, and how many of them had no room. */
function with_lines(body: PlaybookBody, items: PlaybookLearned[]): { body: PlaybookBody; left: number } {
  const changed = structuredClone(body);
  let left = 0;
  for (const { step, kind, text } of items) {
    const lines = agent_step(changed, step)![kind === 'caveat' ? 'caveats' : 'usual'];
    if (lines.length < PLAYBOOK_LINES_MAX) lines.push(text);
    else left += 1;
  }
  return { body: changed, left };
}
