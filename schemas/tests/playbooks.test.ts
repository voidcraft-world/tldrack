import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import type { z } from 'zod';

import * as playbooks from '../src/playbooks.ts';
import { type Answer, type Claim, type Live, NOT_OPERATOR, OFF, ReferencePlaybooks, type Session, type Starts, type World } from './reference-playbooks.ts';

/** tests/fixtures/playbooks-exchange.json: its `about` says how it is read. `bridge/tests/test_playbook_wire.py` replays it too. */
type Path = Array<string | number>;
interface Step {
  note: string;
  at: number;
  as?: string;
  off?: true;
  act?: { action: string };
  starts?: Starts;
  verb?: { verb: string; text?: string };
  times?: number;
  propose?: unknown;
  read?: string;
  skills?: string;
  claim?: Claim;
  start?: { lineage: string; event: 'up' | 'lost' };
  live?: Live[];
  hears?: { lineage: string; line: string };
  hold?: { run: string; step: string; line: string };
  row?: string;
  status?: number;
  reply?: Record<string, unknown>;
}
interface Case {
  why: string;
  of: string;
  at: Path;
  value?: unknown;
  repeat?: [string, number];
  fill?: [unknown, number];
  absent?: true;
}
interface Fold extends Pick<playbooks.PlaybookVersion, 'by' | 'run' | 'back_to'> {
  why: string;
  pinned: boolean;
  after: number;
  folds: boolean;
}
/** A step by its id: what it waits for, its title when that is not its id, its place when that is not 0, 0, and the loop it ends. */
type Cards = Record<string, { after: string[]; title?: string; at?: [number, number]; again?: playbooks.PlaybookAgain }>;
type Body = { written: playbooks.PlaybookWritten; whole: playbooks.PlaybookBody };
const exchange = JSON.parse(readFileSync(new URL('./fixtures/playbooks-exchange.json', import.meta.url), 'utf8')) as {
  world: World;
  sessions: Record<string, Session>;
  bodies: Record<string, Body>;
  scenarios: Array<{ name: string; steps: Step[] }>;
  requests: Record<string, Record<string, unknown>>;
  accepted: Case[];
  refused: Array<Case & { refused_at: string }>;
  reads: Array<{ why: string; read?: string; skills?: string }>;
  others: Array<{ note: string; status: number; reply: Record<string, unknown> }>;
  waves: Array<{ why: string; after: Record<string, string[]>; waves: Record<string, number> | null }>;
  layouts: Array<{ why: string; steps: Array<Pick<playbooks.PlaybookStep, 'id' | 'after'> & { position?: playbooks.PlaybookPosition }>; places: Array<[number, number]> }>;
  folds: Fold[];
  joins: Array<{ why: string; run: Cards; rounds?: Record<string, number>; added?: playbooks.PlaybookAdded[]; states: Record<string, playbooks.PlaybookStepState>; base: Cards; draft: Cards; joined: { after: Record<string, string[]>; places: number[][]; added: string[]; waits: string[]; ids: Record<string, string>; again?: Record<string, playbooks.PlaybookAgain> } | null }>;
  loops: Array<{ why: string; steps: Cards; loops: playbooks.PlaybookLoop[] }>;
  looping: Array<{ why: string; run: unknown }>;
};

/** A value with the bodies it names put in. */
function filled(value: unknown, as: keyof Body): unknown {
  if (value === null || typeof value !== 'object') return value;
  if (Array.isArray(value)) return value.map((one) => filled(one, as));
  if ('$' in value) return structuredClone(exchange.bodies[value.$ as string]![as]);
  return Object.fromEntries(Object.entries(value).map(([name, one]) => [name, filled(one, as)]));
}
/** A value with # as a number, in every text of it. */
const numbered = <Value>(value: Value, n: number): Value => JSON.parse(JSON.stringify(value).replaceAll('#', String(n))) as Value;

const scenarios = exchange.scenarios.map(({ name, steps }) => ({
  name,
  steps: steps.map((step): Step => ({ ...(filled(step, 'written') as Step), ...(step.reply && { reply: filled(step.reply, 'whole') as Record<string, unknown> }) })),
}));
/** Each run of a playbook with a loop, by its `why`. */
const looping = new Map(exchange.looping.map(({ why, run }) => [why, filled(run, 'whole') as playbooks.PlaybookRun]));
const steps = scenarios.flatMap((scenario) => scenario.steps);
const answered = steps.filter((step) => step.reply !== undefined);

/** The reply of the one step whose note starts with `note`. */
function reply_to<Reply>(note: string): Reply {
  const found = answered.filter((step) => step.note.startsWith(note));
  assert.equal(found.length, 1, note);
  return found[0]!.reply as Reply;
}

const accepts = (schema: z.ZodType, value: unknown) => schema.safeParse(value).success;
const query = (text: string) => new URLSearchParams(text);
const directory_of = (text: string) => playbooks.playbook_skills_request_schema.safeParse(Object.fromEntries(query(text)));

const ACTION_REPLIES: Record<string, z.ZodType> = {
  run: playbooks.playbook_start_reply_schema,
  done: playbooks.playbook_run_action_reply_schema,
  skip: playbooks.playbook_run_action_reply_schema,
  retry: playbooks.playbook_run_action_reply_schema,
  join: playbooks.playbook_run_action_reply_schema,
  stop: playbooks.playbook_run_action_reply_schema,
  close_sessions: playbooks.playbook_closed_reply_schema,
  discard: playbooks.playbook_discarded_reply_schema,
  delete: playbooks.playbook_discarded_reply_schema,
  describe: playbooks.playbook_described_reply_schema,
};
const VERB_REPLIES: Record<string, z.ZodType> = {
  brief: playbooks.playbook_brief_reply_schema,
  sub: playbooks.playbook_sub_reply_schema,
  caveat: playbooks.playbook_caveat_reply_schema,
  ask: playbooks.playbook_ask_reply_schema,
  done: playbooks.playbook_finish_reply_schema,
};
/** What a reply is read with, by the schemas this package publishes. Null: what the bridge tells itself has no wire. */
function reply_schema({ status, act, verb, propose, read, skills }: Step): z.ZodType | null {
  if (status === 409) return playbooks.playbook_conflict_reply_schema;
  if (status !== 200) return playbooks.playbook_error_reply_schema;
  if (act !== undefined) return ACTION_REPLIES[act.action] ?? playbooks.playbook_saved_reply_schema;
  if (verb !== undefined) return VERB_REPLIES[verb.verb]!;
  if (propose !== undefined) return playbooks.playbook_propose_reply_schema;
  if (skills !== undefined) return playbooks.playbook_skills_reply_schema;
  if (read === undefined) return null;
  const asked = query(read);
  if (asked.has('run')) return playbooks.playbook_run_reply_schema;
  if (asked.has('runs')) return playbooks.playbook_runs_reply_schema;
  if (asked.has('draft')) return playbooks.playbook_draft_reply_schema;
  if (asked.has('rev')) return playbooks.playbook_version_reply_schema;
  return asked.has('id') ? playbooks.playbook_detail_reply_schema : playbooks.playbook_list_reply_schema;
}

/** One step on the reference store. Null: it has no reply. */
function replayed(store: ReferencePlaybooks, step: Step): Answer | null {
  const { act, verb, propose, read, skills, claim, start, live, hears, hold, row, at } = step;
  const session = exchange.sessions[step.as ?? ''];
  if (step.off) return OFF;
  if (act !== undefined) return step.as === 'operator' ? store.act(playbooks.playbook_action_schema.parse(act), at, step.starts) : NOT_OPERATOR;
  if (verb !== undefined) {
    const verbs = Array.from({ length: step.times ?? 1 }, (_, n) => (step.times === undefined ? verb : numbered(verb, n + 1)));
    return verbs.map((one) => store.verb(playbooks.playbook_verb_schema.parse(one), session, at)).at(-1)!;
  }
  if (propose !== undefined) return store.propose(playbooks.playbook_propose_schema.parse(propose), session, at);
  if (read !== undefined) return store.read(playbooks.parse_playbooks_query(query(read)).data!);
  if (skills !== undefined) return store.skills(directory_of(skills).data!.directory);
  if (claim !== undefined) return store.claim(claim, at);
  if (start !== undefined) return store.settle_start(start.lineage, start.event);
  if (row !== undefined) return store.row(row);
  if (live !== undefined) store.sees(live);
  if (hears !== undefined) store.hears(hears.lineage, hears.line);
  if (hold !== undefined) store.hold(hold.run, hold.step, hold.line);
  return null;
}

const REQUEST_SCHEMAS = { action: playbooks.playbook_action_schema, verb: playbooks.playbook_verb_schema, draft: playbooks.playbook_propose_schema };
const kind_of = (request: Record<string, unknown>) => ('action' in request ? 'action' : 'verb' in request ? 'verb' : 'draft');

/** Where the parser of its route refuses a request, or null. */
function refused_at(kind: keyof typeof REQUEST_SCHEMAS, request: unknown): string | null {
  const parsed = REQUEST_SCHEMAS[kind].safeParse(request);
  return parsed.success ? null : [kind, ...parsed.error.issues[0]!.path].join('.');
}

function changed({ of, at, value, repeat, fill, absent }: Case): unknown {
  const root = { it: structuredClone(exchange.requests[of]) as unknown };
  const path: Path = ['it', ...at];
  const last = path.pop()!;
  const parent = path.reduce<Record<string | number, unknown>>((node, key) => node[key] as Record<string | number, unknown>, root);
  if (absent) delete parent[last];
  else if (fill) parent[last] = Array.from({ length: fill[1] }, (_, n) => numbered(fill[0], n + 1));
  else parent[last] = repeat ? repeat[0].repeat(repeat[1]) : value;
  return root.it;
}

describe('the exchange of playbooks', () => {
  for (const { name, steps: played } of scenarios) {
    it(`replays: ${name}`, () => {
      const store = new ReferencePlaybooks(exchange.world);
      for (const step of played) {
        const got = replayed(store, step);
        if (step.reply === undefined) {
          assert.equal(got, null, step.note);
          continue;
        }
        const { error: _wording, ...expected } = step.reply;
        assert.equal(got?.status, step.status, step.note);
        assert.deepEqual(got?.reply, expected, step.note);
      }
    });
  }

  it('reads every reply through the published schemas, with no field they would drop', () => {
    for (const step of answered) assert.deepEqual(reply_schema(step)?.parse(step.reply) ?? step.reply, step.reply, step.note);
    for (const { note, reply } of exchange.others) assert.deepEqual(playbooks.playbook_error_reply_schema.parse(reply), reply, note);
    for (const { row, reply } of answered) if (row !== undefined && reply!.playbook !== null) assert.deepEqual(playbooks.playbook_session_schema.parse(reply!.playbook), reply!.playbook);
  });

  it('holds every action, verb, refusal, state and need there is, and every change of a step', () => {
    const taken = answered.filter(({ status }) => status === 200);
    assert.deepEqual(new Set(taken.flatMap(({ act }) => act?.action ?? [])), new Set([...playbooks.PLAYBOOK_ACTIONS, ...playbooks.PLAYBOOK_DRAFT_ACTIONS]));
    assert.deepEqual(new Set(taken.flatMap(({ verb }) => verb?.verb ?? [])), new Set(playbooks.PLAYBOOK_VERBS));

    const refused = [...answered, ...exchange.others].flatMap(({ status, reply }) => {
      const { code } = reply as { code?: playbooks.PlaybookRefusal };
      if (code !== undefined) assert.equal(status, playbooks.PLAYBOOK_REFUSALS[code], code);
      return code ?? [];
    });
    assert.deepEqual(new Set(refused), new Set(Object.keys(playbooks.PLAYBOOK_REFUSALS)));

    const runs = answered.flatMap(({ reply }) => (typeof reply!.run === 'object' && reply!.run !== null ? [reply!.run as playbooks.PlaybookRun] : []));
    const run_steps = runs.flatMap((run) => run.steps);
    assert.deepEqual(new Set(runs.map(({ state }) => state)), new Set(playbooks.PLAYBOOK_RUN_STATES));
    assert.deepEqual(new Set(run_steps.map(({ state }) => state)), new Set(playbooks.PLAYBOOK_STEP_STATES));
    assert.deepEqual(new Set(run_steps.flatMap(({ needs }) => needs ?? [])), new Set(Object.keys(playbooks.PLAYBOOK_NEEDS)));
    assert.deepEqual(new Set(taken.flatMap(({ reply }) => (reply!.sub_step as playbooks.PlaybookSubStep | undefined)?.state ?? [])), new Set(playbooks.PLAYBOOK_SUB_STEP_STATES));

    const versions = answered.flatMap(({ reply }) => (reply!.versions as playbooks.PlaybookVersion[] | undefined) ?? []);
    assert.deepEqual(new Set(versions.map(({ by }) => by)), new Set(playbooks.PLAYBOOK_AUTHORS));
    assert.deepEqual(new Set(versions.flatMap(({ changes }) => changes.steps.map(({ change }) => change))), new Set(playbooks.PLAYBOOK_STEP_CHANGE_KINDS));
  });

  it('completes each written body the one way', () => {
    for (const [name, { written, whole }] of Object.entries(exchange.bodies)) {
      assert.deepEqual(playbooks.playbook_written_schema.parse(written), whole, name);
      assert.deepEqual(playbooks.playbook_body_schema.parse(whole), whole, name);
      // Byte for byte: a body from before a field was added is stored as it always was.
      assert.equal(JSON.stringify(playbooks.playbook_written_schema.parse(written)), JSON.stringify(whole), name);
      assert.equal(JSON.stringify(playbooks.playbook_written_schema.parse(whole)), JSON.stringify(playbooks.playbook_written_schema.parse(written)), `${name}, sent whole`);
    }
  });
});

describe('a request', () => {
  it('is taken as each base of the cases', () => {
    for (const [name, request] of Object.entries(exchange.requests)) assert.equal(refused_at(kind_of(request), request), null, name);
  });
  for (const one of exchange.accepted) it(`is taken: ${one.why}`, () => assert.equal(refused_at(kind_of(exchange.requests[one.of]!), changed(one)), null));
  for (const one of exchange.refused) it(`is refused: ${one.why}`, () => assert.equal(refused_at(kind_of(exchange.requests[one.of]!), changed(one)), one.refused_at));

  it('is refused as a read it cannot be', () => {
    for (const { why, read, skills } of exchange.reads) {
      assert.equal(read === undefined ? directory_of(skills!).success : playbooks.parse_playbooks_query(query(read)).success, false, why);
    }
  });

  it('is built as its query, and read back the same', () => {
    const [id, run, draft] = ['P-00000001', 'RUN-00000001', 'DRAFT-00000001'];
    const reads: playbooks.PlaybookReadRequestInput[] = [{ show: 'archived' }, { id }, { id, before: 3 }, { id, rev: 2 }, { run }, { runs: id, limit: 5, before: 4 }, { draft }];
    for (const read of reads) assert.deepEqual(playbooks.parse_playbooks_query(query(playbooks.playbooks_query(read))).data, read);
    assert.deepEqual(playbooks.parse_playbooks_query(query('')).data, { show: 'live' });
    assert.deepEqual(playbooks.parse_playbooks_query(query(`runs=${id}`)).data, { runs: id, limit: playbooks.PLAYBOOK_RUNS_PAGE_DEFAULT });
    const directory = '/srv/a & b/größe=1';
    assert.deepEqual(directory_of(playbooks.playbooks_query({ directory })).data, { directory });
  });

  it('fits its body with every character escaped', () => {
    const wide = (count: number) => '🍲'.repeat(count);
    const notes = Array.from({ length: playbooks.PLAYBOOK_STEPS_MAX }, (_, n) => ({ step: `S${n}`, text: wide(playbooks.PLAYBOOK_NOTE_MAX) }));
    const largest = { action: 'run', id: 'P-00000001', if_rev: 1, note: wide(playbooks.PLAYBOOK_NOTE_MAX), notes };
    assert.ok(accepts(playbooks.playbook_action_schema, largest));
    const escaped = JSON.stringify(largest).replace(/[^\x00-\x7f]/g, (unit) => `\\u${unit.charCodeAt(0).toString(16)}`);
    assert.ok(escaped.length < playbooks.PLAYBOOK_POST_MAX_BYTES);
    // A character takes at most three times its bytes once it is escaped.
    assert.ok(playbooks.PLAYBOOK_MAX_BYTES * 3 < playbooks.PLAYBOOK_POST_MAX_BYTES);
  });
});

it('only explicit parallel starts share a directory, and a repeated request finds its own run', () => {
  const store = new ReferencePlaybooks(exchange.world);
  const directory = exchange.world.directories[0]!.path;
  const body = { format: playbooks.PLAYBOOK_FORMAT, title: 'Reports', parallel: true, steps: [{ kind: 'agent', id: 'report', title: 'Report', directory, instruction: 'Read the notes' }] };
  assert.equal(playbooks.playbook_written_schema.safeParse({ ...body, parallel: 1 }).success, false);
  store.act(playbooks.playbook_save_schema.parse({ action: 'save', body, if_rev: 0 }), 1);
  const start = (request_id: string) => store.act(playbooks.playbook_start_schema.parse({ action: 'run', id: 'P-00000001', if_rev: 1, request_id }), 2);
  for (const request of ['first', 'second']) {
    const { run, replayed } = playbooks.playbook_start_reply_schema.parse(start(request).reply);
    assert.equal(replayed, false);
    assert.equal(store.claim({ run: run.id, lineage: crypto.randomUUID() }, 3).reply.step, 'report');
  }
  const replay = playbooks.playbook_start_reply_schema.parse(start('first').reply);
  assert.equal(replay.replayed, true);
  assert.equal(replay.run.request_id, 'first');
});

describe('the order of the steps', () => {
  it('gives each step its wave, and none in a loop', () => {
    for (const { why, after, waves } of exchange.waves) {
      const got = playbooks.playbook_waves(Object.entries(after).map(([id, names]) => ({ id, after: names })));
      assert.deepEqual(got && Object.fromEntries(got), waves, why);
    }
  });

  it('frees a step once each it follows is done or skipped', () => {
    const after = [{ id: 'A', after: [] }, { id: 'B', after: [] }, { id: 'C', after: ['A', 'B'] }];
    const freed = (...states: playbooks.PlaybookStepState[]) => playbooks.playbook_freed(after, new Map(after.map(({ id }, at) => [id, states[at]!])));
    assert.deepEqual(freed('waiting', 'waiting', 'waiting'), ['A', 'B']);
    assert.deepEqual(freed('done', 'running', 'waiting'), []);
    assert.deepEqual(freed('done', 'skipped', 'waiting'), ['C']);
    assert.deepEqual(freed('done', 'skipped', 'ready'), []);
  });

  it('takes the new steps of a draft into a run that is open', () => {
    const body = (steps: Cards) => ({ steps: Object.entries(steps).map(([id, { after, title = id, at: [x, y] = [0, 0], again }]) => ({ id, kind: again ? 'agent' : 'you', title, after, position: { x, y }, ...(again && { again }) })) }) as playbooks.PlaybookBody;
    for (const { why, run, added, states, base, draft, joined, rounds = {} } of exchange.joins) {
      const loops = Object.entries(rounds).map(([step, round]) => ({ step, round }));
      const got = playbooks.playbook_joined({ body: body(run), added, loops }, new Map(Object.entries(states)), body(base), body(draft));
      const places = got?.body.steps.slice(-got.added.length).map(({ position: { x, y } }) => [x, y]);
      const again = got?.body.steps.flatMap((step) => (step.kind === 'agent' && step.again ? [[step.id, step.again] as const] : [])) ?? [];
      assert.deepEqual(got && { ...(again.length > 0 && { again: Object.fromEntries(again) }), after: Object.fromEntries(got.body.steps.map(({ id, after }) => [id, after])), places, added: got.added, waits: got.waits, ids: Object.fromEntries(got.ids) }, joined, why);
    }
  });

  it('names the steps of each loop', () => {
    for (const { why, steps: cards, loops } of exchange.loops) {
      assert.deepEqual(playbooks.playbook_loops(Object.entries(cards).map(([id, { after, again }]) => ({ id, after, again }))), loops, why);
    }
  });

  it('says what is wrong with each loop, each with its own words', () => {
    const body = structuredClone(exchange.requests.loop!.body) as { steps: Array<Record<string, unknown>> };
    const said = (change: (steps: Array<Record<string, unknown>>) => void) => {
      const steps = structuredClone(body.steps);
      change(steps);
      return playbooks.playbook_written_schema.safeParse({ ...body, steps }).error?.issues.map(({ path, message }) => `${path.join('.')} ${message}`);
    };
    const again = (from: string) => ({ from, rounds: 3 });
    assert.equal(said(() => {}), undefined);
    assert.deepEqual(said((steps) => {
      steps[0]!.again = again('bake');
      steps[1]!.again = again('note');
      (steps[4]!.after as string[]).push('fix');
    }), [
      'steps.0.again.from names a step of this playbook',
      'steps.1.again.from names this step or one that comes before it',
      'steps.4.after.1 names a step inside a loop: a step outside it follows the last one',
    ]);
    // Which steps are inside is not clear while two loops share one, so only that is said.
    assert.deepEqual(said((steps) => {
      steps[1]!.again = again('mix');
      (steps[4]!.after as string[]).push('fix');
    }), ['steps.3.again shares a step with another loop']);
  });

  it('lays out what has no place, and leaves the rest', () => {
    for (const { why, steps: loose, places } of exchange.layouts) {
      const placed = playbooks.playbook_laid_out(loose.map((step) => ({ kind: 'you' as const, title: 'Look', ...step })));
      assert.deepEqual(placed.map(({ position }) => [position.x, position.y]), places, why);
    }
  });
});

describe('a step’s states', () => {
  it('change exactly as the table says', () => {
    const allowed = Object.keys(playbooks.PLAYBOOK_STEP_CHANGES).flatMap((event) =>
      playbooks.PLAYBOOK_STEP_STATES.flatMap((state) => {
        const to = playbooks.playbook_next_state(state, event as playbooks.PlaybookStepEvent);
        return to === null ? [] : [`${state} ${event} ${to}`];
      }),
    );
    assert.deepEqual(allowed, [
      'waiting free ready', 'ready claim starting', 'starting up running', 'starting lost ready', 'running finish done',
      'ready done done', 'running done done',
      'waiting skip skipped', 'ready skip skipped', 'running skip skipped',
      'running retry ready',
      'done again waiting', 'skipped again waiting',
    ]);
    for (const state of playbooks.PLAYBOOK_SETTLED) assert.deepEqual(allowed.filter((change) => change.startsWith(state)), [`${state} again waiting`], `${state} is final, but for a next round`);
  });

  it('allow no run that contradicts itself', () => {
    const { run } = reply_to<playbooks.PlaybookRunReply>('One step runs, one is held');
    const { run: over } = reply_to<playbooks.PlaybookRunReply>('The run is over, with what it offers');
    const { run: turn } = reply_to<playbooks.PlaybookRunReply>('It needs you');
    const with_step = (from: playbooks.PlaybookRun | null, at: number, change: object) => ({ ...from, steps: from!.steps.map((step, n) => (n === at ? { ...step, ...change } : step)) });
    const observed = with_step(run, 0, { observed_tasks: { done: 1, total: 1 } });
    assert.deepEqual(playbooks.playbook_run_schema.parse(observed), observed);
    assert.deepEqual(playbooks.playbook_run_schema.parse({ ...run, colour: 1 }), run, 'what a newer bridge adds is dropped');
    const bad: Array<[string, unknown]> = [
      ['more tasks done than exist', with_step(run, 0, { observed_tasks: { done: 2, total: 1 } })],
      ['tasks on a settled step', with_step(over, 0, { observed_tasks: { done: 1, total: 1 } })],
      ['an open run with an end', { ...run, ended_at: 1 }],
      ['an open run that is done', { ...run, state: 'done', ended_at: 1, rev: 2 }],
      ['a run that is over at rev 1', { ...over, rev: 1 }],
      ['a done run with a step at work', { ...over, steps: run!.steps }],
      ['steps that are not its body’s', { ...run, steps: run!.steps.slice(1) }],
      ['an open run that teaches', { ...run, learned: over!.learned }],
      ['a version of another run', { ...over, taught: [{ rev: 2, at: 1, by: 'run', run: 'RUN-00000009', back_to: null, previous: 1, changes: { fields: [], steps: [] } }] }],
      ['a step before its turn', with_step(run, 2, { state: 'ready', needs: 'you' })],
      ['a step that waits for nothing', with_step(turn, 2, { state: 'waiting', needs: null })],
      ['a YOU step whose turn needs nobody', with_step(turn, 2, { needs: null })],
      ['a step at work with no session', with_step(run, 0, { session: null, started_at: null })],
      ['a session of no attempt', with_step(run, 0, { attempt: 0 })],
      ['a need of another state', with_step(run, 0, { needs: 'held', line: 'Busy' })],
      ['a held step that does not say why', with_step(run, 1, { line: null })],
      ['a line for no need', with_step(run, 0, { line: 'Busy' })],
      ['a need once the run is over', with_step(over, 0, { needs: 'gone' })],
      ['a done step nobody settled', with_step(over, 0, { by: null })],
      ['an agent that says nothing', with_step(over, 0, { result: null })],
      ['a skip by an agent', with_step(over, 0, { state: 'skipped', result: null })],
      ['a joined step that is not its last', { ...run, added: [{ step: run!.steps[0]!.step, saved_as: null }] }],
      ['a time with a fraction', { ...run, started_at: 1.5 }],
      ['sub-steps out of order', with_step(over, 0, { sub_steps: [...over!.steps[0]!.sub_steps].reverse() })],
    ];
    for (const [why, value] of bad) assert.equal(accepts(playbooks.playbook_run_schema, value), false, why);
  });

  it('are read of a run in any round of its loop', () => {
    for (const [why, run] of looping) assert.deepEqual(playbooks.playbook_run_schema.parse(run), run, why);
    assert.deepEqual(new Set([...looping.values()].flatMap(({ loops }) => loops!.map(({ ended }) => ended))), new Set([null, 'green', 'stopped']));
  });

  it('allow no loop that contradicts its run', () => {
    const second = looping.get('In its second round')!;
    const green = [...looping.values()].find(({ loops }) => loops![0]!.ended === 'green')!;
    const [loop] = second.loops!;
    const [round] = loop!.past;
    const with_loop = (run: playbooks.PlaybookRun, change: object) => ({ ...run, loops: [{ ...run.loops![0]!, ...change }] });
    const with_past = (at: number, change: object) => with_loop(second, { past: [{ round: 1, steps: round!.steps.map((step, n) => (n === at ? { ...step, ...change } : step)) }] });
    const { loops: _loops, ...bare } = second;
    const { run: plain } = reply_to<playbooks.PlaybookRunReply>('One step runs, one is held');
    const bad: Array<[string, unknown]> = [
      ['a loop that is not said', bare],
      ['a loop its body does not have', { ...plain, loops: second.loops }],
      ['no loop, said as a list', { ...plain, loops: [] }],
      ['other rounds than its body’s', with_loop(second, { rounds: 5 })],
      ['a round past the last', with_loop(second, { round: 5, past: [1, 2, 3, 4].map((n) => ({ ...round, round: n })) })],
      ['a round that is missing', with_loop(second, { round: 3 })],
      ['rounds out of order', with_loop(green, { past: [...green.loops![0]!.past].reverse() })],
      ['a round without one of its steps', with_loop(second, { past: [{ round: 1, steps: round!.steps.slice(1) }] })],
      ['a round that was not settled', with_past(0, { state: 'running' })],
      ['a round that does not say why another was needed', with_past(2, { result: null })],
      ['a skipped step with a result', with_past(1, { state: 'skipped', result: 'Seen.' })],
      ['an artifact nobody asked for', with_past(0, { delivery: { key: '1-1', id: 'a'.repeat(24), revision: 'b'.repeat(64) } })],
      ['green while its last step waits', with_loop(second, { ended: 'green' })],
      ['spent with rounds left', with_loop(green, { ended: 'spent' })],
      ['no end once its last step is done', with_loop(green, { ended: null })],
      ['no end once the run is over', with_loop(looping.get('Stopped in its second round')!, { ended: null })],
    ];
    for (const [why, value] of bad) assert.equal(accepts(playbooks.playbook_run_schema, value), false, why);
  });

  it('end a loop as spent only in its last round, when its agent asked for another', () => {
    const green = [...looping.values()].find(({ loops }) => loops![0]!.ended === 'green')!;
    const [loop] = green.loops!;
    const spent = { ...green, loops: [{ ...loop!, round: 4, ended: 'spent', past: [...loop!.past, { ...loop!.past[1]!, round: 3 }] }] };
    assert.ok(accepts(playbooks.playbook_run_schema, spent));
    const by_hand = { ...spent, steps: spent.steps.map((step) => (step.step === loop!.step ? { ...step, by: 'operator' } : step)) };
    assert.equal(accepts(playbooks.playbook_run_schema, by_hand), false);
  });

  it('fit the store at the most steps and rounds, with all that each may record', () => {
    const { PLAYBOOK_STEPS_MAX, PLAYBOOK_ROUNDS_MAX, PLAYBOOK_SUB_STEPS_MAX, PLAYBOOK_CAVEATS_MAX, PLAYBOOK_LINE_MAX, PLAYBOOK_STORE_MAX_BYTES } = playbooks;
    const line = (n: number) => `${n} `.padEnd(PLAYBOOK_LINE_MAX, 'x');
    const ids = Array.from({ length: PLAYBOOK_STEPS_MAX }, (_, n) => `S${n}`);
    const work = ids.map((id, n) => ({
      id, kind: 'agent', title: 'Knead', directory: '/srv/projects/recipe-box', instruction: 'Knead it.', after: ids.slice(Math.max(0, n - 1), n),
      ...(n === PLAYBOOK_STEPS_MAX - 1 && { again: { from: 'S0', rounds: PLAYBOOK_ROUNDS_MAX } }),
    }));
    const body = playbooks.playbook_written_schema.parse({ format: playbooks.PLAYBOOK_FORMAT, title: 'Knead', steps: work });
    const wrote = {
      result: line(0),
      started_at: 1,
      ended_at: 2,
      sub_steps: Array.from({ length: PLAYBOOK_SUB_STEPS_MAX }, (_, n) => ({ n: n + 1, text: line(n), state: 'done' })),
      caveats: Array.from({ length: PLAYBOOK_CAVEATS_MAX }, (_, n) => ({ text: line(n), again: true })),
    };
    const past = Array.from({ length: PLAYBOOK_ROUNDS_MAX - 1 }, (_, n) => ({ round: n + 1, steps: ids.map((step) => ({ step, state: 'done', ...wrote })) }));
    const session = { lineage: exchange.sessions['agent-1']!.lineage, name: null };
    const run = {
      ...looping.get('In its second round'), state: 'done', rev: 2, ended_at: 3, body,
      steps: ids.map((step) => ({ step, state: 'done', rev: 50, attempt: 10, note: null, needs: null, line: null, session, by: 'agent', ...wrote })),
      loops: [{ step: ids.at(-1), round: PLAYBOOK_ROUNDS_MAX, rounds: PLAYBOOK_ROUNDS_MAX, ended: 'spent', past }],
    };
    const largest = playbooks.playbook_run_schema.parse(run);
    // A character is at most four bytes.
    assert.ok(JSON.stringify(largest).length * 4 < PLAYBOOK_STORE_MAX_BYTES / 4);
    assert.equal(accepts(playbooks.playbook_run_schema, { ...run, loops: [{ ...run.loops[0], past: [...past, { ...past[0], round: PLAYBOOK_ROUNDS_MAX }] }] }), false);
  });

  it('move no rev but their own', () => {
    const { run } = reply_to<playbooks.PlaybookRunReply>('One step runs, one is held');
    const { run: asked } = reply_to<playbooks.PlaybookRunReply>('The step asks, and shows the question');
    assert.ok(asked!.steps[0]!.sub_steps.length > 0 && asked!.steps[0]!.caveats.length > 0);
    assert.deepEqual(asked!.steps.map(({ rev }) => rev), run!.steps.map(({ rev }) => rev));
    assert.equal(asked!.rev, run!.rev);
  });
});

describe('a playbook’s versions', () => {
  it('fold only a plain save into the next one', () => {
    for (const { why, pinned, after, folds, ...last } of exchange.folds) assert.equal(playbooks.playbook_folds({ ...last, at: 1000 }, pinned, 1000 + after), folds, why);
  });

  it('say what changed, by step', () => {
    const { two, two_reworded, two_shorter } = exchange.bodies;
    assert.deepEqual(playbooks.playbook_changes(two!.whole, two!.whole), { fields: [], steps: [] });
    assert.deepEqual(playbooks.playbook_changes(two!.whole, two_reworded!.whole), { fields: ['summary'], steps: [{ step: 'S1', title: 'Tidy the recipe box', change: 'changed', fields: ['instruction'] }] });
    const { steps: changes } = playbooks.playbook_changes(two!.whole, two_shorter!.whole);
    assert.deepEqual(changes.map(({ step, change }) => `${step} ${change}`), ['S1 changed', 'S3 added', 'S2 removed']);
    const turned = structuredClone(two!.whole);
    turned.steps[1] = { id: 'S2', kind: 'you', title: 'Tidy the tide table', after: ['S1'], position: turned.steps[1]!.position };
    assert.deepEqual(playbooks.playbook_changes(two!.whole, turned).steps[0]!.fields, ['kind', 'directory', 'instruction', 'skills', 'ask_first', 'caveats', 'usual']);
  });

  it('allow none that contradicts itself', () => {
    const [version] = reply_to<playbooks.PlaybookDetailReply>('All its versions').versions;
    const none = { run: null, back_to: null };
    assert.ok(accepts(playbooks.playbook_version_schema, { ...version, ...none }));
    for (const bad of [{ previous: version!.rev }, { back_to: version!.rev }, { by: 'run' }, { by: 'draft', run: 'RUN-00000001' }, { by: 'draft', back_to: 1 }]) {
      assert.equal(accepts(playbooks.playbook_version_schema, { ...version, ...none, ...bad }), false, JSON.stringify(bad));
    }
  });

  it('are changed by a run in nothing but known caveats and usual sub-steps', () => {
    const { versions } = reply_to<playbooks.PlaybookDetailReply>('Every version, and whose it is');
    const learned = versions.filter(({ by }) => by === 'run');
    assert.equal(learned.length, 2);
    for (const { changes } of learned) {
      assert.deepEqual(changes.fields, []);
      for (const { change, fields } of changes.steps) assert.ok(change === 'changed' && fields.every((name) => name === 'caveats' || name === 'usual'));
    }
  });
});

describe('refusals', () => {
  it('quote nothing of what they refused', () => {
    for (const { act, verb, propose, status, reply } of answered) {
      if (status === 200) continue;
      for (const text of JSON.stringify(act ?? verb ?? propose ?? {}).match(/[^"]{12,}/g) ?? []) assert.ok(!String(reply!.error).includes(text), text);
    }
  });

  it('carry what is there now with every 409', () => {
    const conflicts = answered.filter(({ status }) => status === 409);
    assert.ok(conflicts.every(({ reply }) => ('playbook' in reply!) !== ('run' in reply!)));
  });

  it('leave 404 to a bridge from before the route', () => {
    assert.ok(!Object.values(playbooks.PLAYBOOK_REFUSALS).includes(404 as never));
  });
});
