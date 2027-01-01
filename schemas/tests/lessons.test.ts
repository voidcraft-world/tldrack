import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import { z } from 'zod';

import * as lessons from '../src/lessons.ts';
import * as reviews from '../src/reviews.ts';
import { type MemoryValue, memory_value_bytes } from '../src/shared-memory.ts';
import { type Answer, type Chosen, type Ended, type Imported, NOT_OPERATOR, NO_WORKER, OFF, type Past, ReferenceLessons, type Settled, type Worker } from './reference-lessons.ts';

/** tests/fixtures/lesson-drafts.json: its `note` says how a case is read. `bridge/tests/test_lesson_wire.py` replays it too. */
type Path = Array<string | number>;
interface Case {
  why: string;
  of: 'packet' | 'problem' | lessons.LessonOutcome;
  at: Path;
  value?: unknown;
  repeat?: [string, number];
  copies?: number;
  absent?: true;
}
const fixture = JSON.parse(readFileSync(new URL('./fixtures/lesson-drafts.json', import.meta.url), 'utf8')) as {
  packet: lessons.LessonPacket;
  problem: lessons.LessonProblemPacket;
  answers: Record<lessons.LessonOutcome, lessons.LessonAnswer>;
  accepted: Case[];
  refused: Array<Case & { refused_at: string }>;
};
const { packet, problem, answers } = fixture;

const sha256 = (text: string) => `sha256:${createHash('sha256').update(text, 'utf8').digest('hex')}`;
const place = (root: string, path: readonly PropertyKey[]) => [root, ...path].join('.');

/** Where a packet is refused, or null. The digest is the one check a schema cannot make: whoever holds the bytes does. */
function packet_refused_at(value: unknown, schema: typeof lessons.lesson_packet_schema | typeof lessons.lesson_problem_packet_schema = lessons.lesson_packet_schema): string | null {
  const parsed = schema.safeParse(value);
  if (!parsed.success) return place('packet', parsed.error.issues[0]!.path);
  const wrong = parsed.data.evidence.findIndex(({ text, digest }) => sha256(text) !== digest);
  return wrong < 0 ? null : place('packet', ['evidence', wrong, 'digest']);
}

/** Where an answer to the fixture's packet is refused, or null: its shape, then what it cites. */
function answer_refused_at(value: unknown): string | null {
  const parsed = lessons.lesson_answer_schema.safeParse(value);
  if (!parsed.success) return place('answer', parsed.error.issues[0]!.path);
  const issue = lessons.lesson_answer_issue(packet, parsed.data);
  return issue && place('answer', issue.path);
}

function changed({ of, at, value, repeat, copies, absent }: Case): unknown {
  const root = { it: structuredClone({ packet, problem, ...answers }[of]) as unknown };
  const path: Path = ['it', ...at];
  const last = path.pop()!;
  const parent = path.reduce<Record<string | number, unknown>>((node, key) => node[key] as Record<string | number, unknown>, root);
  if (absent) delete parent[last];
  else if (copies !== undefined) parent[last] = Array.from({ length: copies }, () => (parent[last] as unknown[])[0]);
  else parent[last] = repeat ? repeat[0].repeat(repeat[1]) : value;
  return root.it;
}
const refused_at = (one: Case) => {
  if (one.of === 'packet' || one.of === 'problem') return packet_refused_at(changed(one), one.of === 'packet' ? lessons.lesson_packet_schema : lessons.lesson_problem_packet_schema);
  return answer_refused_at(changed(one));
};

describe('the lessons of the fixture', () => {
  it('are a packet and one answer of each outcome, with no field a reader would drop', () => {
    assert.equal(packet_refused_at(packet), null);
    assert.deepEqual(lessons.lesson_packet_schema.parse(packet), packet);
    assert.equal(packet_refused_at(problem, lessons.lesson_problem_packet_schema), null);
    assert.deepEqual(lessons.lesson_problem_packet_schema.parse(problem), problem);
    assert.deepEqual(Object.keys(answers), [...lessons.LESSON_OUTCOMES]);
    for (const [name, answer] of Object.entries(answers)) {
      assert.equal(answer_refused_at(answer), null, name);
      assert.deepEqual(lessons.lesson_answer_schema.parse(answer), answer, name);
    }
  });

  it('show every kind of evidence', () => {
    assert.deepEqual(new Set([...packet.evidence, ...problem.evidence].map(({ kind }) => kind)), new Set(lessons.LESSON_EVIDENCE_KINDS));
  });

  for (const one of fixture.accepted) it(`accepts: ${one.why}`, () => assert.equal(refused_at(one), null));
  for (const one of fixture.refused) it(`refuses: ${one.why}`, () => assert.equal(refused_at(one), one.refused_at));
});

describe('a packet’s size', () => {
  it('is its compact JSON in UTF-8 bytes, at most 256 KiB', () => {
    const sized = (bytes: number) => {
      const copy = structuredClone(packet);
      const item = copy.evidence[0]!;
      item.text = 'é';
      item.text += 'x'.repeat(bytes - memory_value_bytes(copy as unknown as MemoryValue));
      item.digest = sha256(item.text);
      assert.equal(memory_value_bytes(copy as unknown as MemoryValue), bytes);
      return packet_refused_at(copy);
    };
    assert.equal(sized(lessons.LESSON_PACKET_MAX_BYTES), null);
    assert.equal(sized(lessons.LESSON_PACKET_MAX_BYTES + 1), 'packet');
  });
});

describe('a lesson in a brief', () => {
  it('fits in 500 characters with its id', () => {
    const longest = lessons.LESSON_DRAFT_MAX + 'L-0123abcd When : '.length;
    assert.ok(longest <= 500);
  });
});

// ── What is stored, asked and answered ────────────────────────────────────────────────────────────────────────

/** tests/fixtures/lessons-exchange.json: its `about` says how a step is read. */
interface Asked {
  act?: unknown;
  wrong?: unknown;
  read?: string;
}
interface Step extends Asked {
  note: string;
  as?: string;
  off?: true;
  at: number;
  count?: string;
  end?: Ended;
  settle?: Settled;
  import?: Imported;
  assign?: Chosen;
  brief?: true;
  status?: number;
  reply?: Record<string, unknown>;
}
const exchange = JSON.parse(readFileSync(new URL('./fixtures/lessons-exchange.json', import.meta.url), 'utf8')) as {
  switched_on: number;
  workers: Record<string, Worker>;
  past: Past[];
  steps: Step[];
  invalid: Array<Asked & { why: string }>;
  others: Array<{ note: string; status: number; reply: unknown }>;
  excerpts: Array<{ unit: string; times: number; keeps: number }>;
};
const accepts = (schema: { safeParse(value: unknown): { success: boolean } }, value: unknown) => schema.safeParse(value).success;
const answered = exchange.steps.filter((step) => step.reply !== undefined);

/** The reply of the one step whose note starts with `note`. */
function reply_to<Reply>(note: string): Reply {
  const found = answered.filter((step) => step.note.startsWith(note));
  assert.equal(found.length, 1, note);
  return found[0]!.reply as Reply;
}

/** What an import stores: no request's reply, and no shape of its own. */
const imported_schema = z.object({ reflection: lessons.lesson_reflection_schema, lesson: lessons.lesson_record_schema });

/** The published schema a step's reply is read with. */
function reply_schema({ status, act, wrong, count, read, settle, assign, import: imported }: Step): { parse(value: unknown): unknown } {
  if (status === 409) return lessons.lesson_conflict_reply_schema;
  if (status !== 200) return lessons.lesson_error_reply_schema;
  if (act !== undefined) {
    const { action } = act as lessons.LessonAction;
    if (action === 'reflect_problem') return lessons.lesson_reflect_problem_reply_schema;
    return action === 'reflect' ? lessons.lesson_reflect_reply_schema : lessons.lesson_decide_reply_schema;
  }
  if (wrong !== undefined) return lessons.lesson_wrong_reply_schema;
  if (count !== undefined) return lessons.lesson_counts_reply_schema;
  if (settle !== undefined) return lessons.lesson_reflection_schema;
  if (assign !== undefined) return lessons.lesson_assignment_schema;
  if (imported !== undefined) return imported_schema;
  if (read === undefined) return { parse: (value) => ({ lessons: (value as { lessons: unknown[] }).lessons.map((one) => lessons.lesson_known_schema.parse(one)) }) };
  const asked = new URLSearchParams(read);
  if (asked.has('id')) return lessons.lesson_detail_reply_schema;
  if (asked.has('preview')) return lessons.lesson_preview_reply_schema;
  if (asked.has('problem')) return lessons.lesson_problem_reply_schema;
  return asked.has('runs') ? lessons.lesson_runs_reply_schema : lessons.lesson_page_reply_schema;
}

function run(store: ReferenceLessons, { as, off, at, act, wrong, count, read, settle, assign, brief, import: imported }: Step): Answer {
  const worker = exchange.workers[as ?? ''];
  if (off) return OFF;
  if (settle !== undefined) return store.settle(settle, at);
  if (assign !== undefined) return store.assign(assign, at);
  if (imported !== undefined) return store.import(imported, at);
  if (act !== undefined) return as === 'operator' ? store.act(lessons.lesson_action_schema.parse(act), at) : NOT_OPERATOR;
  if (wrong !== undefined) return worker ? store.wrong(lessons.lesson_wrong_schema.parse(wrong), worker, at) : NO_WORKER;
  if (brief) return store.brief(worker!, at);
  if (count !== undefined) return store.count(at);
  return store.read(lessons.parse_lessons_query(new URLSearchParams(read)).data!, at);
}

/** Whether the parser of a request takes it. */
function takes({ act, wrong, read }: Asked): boolean {
  if (act !== undefined) return accepts(lessons.lesson_action_schema, act);
  if (wrong !== undefined) return accepts(lessons.lesson_wrong_schema, wrong);
  return lessons.parse_lessons_query(new URLSearchParams(read)).success;
}

describe('the exchange: reflections, decisions, assignments, wrong reports, reads and refusals', () => {
  it('reads every reply through the published schemas, with no field they would drop', () => {
    for (const step of answered) assert.deepEqual(reply_schema(step).parse(step.reply), step.reply, step.note);
    for (const { note, reply } of exchange.others) assert.deepEqual(lessons.lesson_error_reply_schema.parse(reply), reply, note);
  });

  it('replays on the reference store, status for status and reply for reply', () => {
    const store = new ReferenceLessons(exchange.switched_on, exchange.past);
    for (const step of exchange.steps) {
      if (step.end !== undefined) {
        store.end(step.end, step.at);
        continue;
      }
      const got = run(store, step);
      const { error: _wording, ...expected } = step.reply!;
      assert.equal(got.status, step.status, step.note);
      assert.deepEqual(got.reply, expected, step.note);
    }
  });

  it('holds every refusal, state, arm and state change there is', () => {
    const refused = [...answered, ...exchange.others].flatMap(({ status, reply }) => {
      const { code } = reply as { code?: lessons.LessonRefusal };
      if (code !== undefined) assert.equal(status, lessons.LESSON_REFUSALS[code], code);
      return code ?? [];
    });
    // A session that reads nothing is refused on a route of its own: bridge/tests/test_lesson_routes.py. What only a problem is
    // refused with is in the exchange below.
    const of_problems = ['unknown_problem', 'unknown_repository', 'too_few_reports'];
    assert.deepEqual(new Set([...refused, ...of_problems, 'no_reflection', 'not_landed']), new Set(Object.keys(lessons.LESSON_REFUSALS)));

    const attempts = exchange.steps.flatMap(({ settle, reply }) => (settle ? [(reply as lessons.LessonReflection).state] : []));
    assert.deepEqual(new Set(attempts), new Set(lessons.LESSON_REFLECTION_CHANGES.running));
    assert.deepEqual(new Set(exchange.steps.flatMap(({ assign, reply }) => (assign ? [reply!.arm] : []))), new Set(lessons.LESSON_ARMS));

    const { history } = reply_to<lessons.LessonDetailReply>('The lesson with its whole history');
    assert.deepEqual(new Set(history.map(({ kind }) => kind)), new Set(['drafted', 'decided', 'reported']));
    const states = answered.flatMap(({ reply }) => (reply!.lesson as lessons.LessonRecord | null)?.state ?? []);
    const listed = answered.flatMap(({ reply }) => ((reply!.lessons as lessons.LessonRecord[]) ?? []).map(({ state }) => state)).filter(Boolean);
    assert.deepEqual(new Set([...states, ...listed]), new Set(lessons.LESSON_STATES));
    const taken = exchange.steps.filter(({ act, status }) => act !== undefined && status === 200).map(({ act }) => (act as lessons.LessonAction).action);
    assert.deepEqual(new Set(taken), new Set(['reflect', ...lessons.LESSON_DECISIONS]));
  });

  it('holds a lesson imported from a run of before the switch as it holds any other', () => {
    const { reflection, lesson } = reply_to<z.infer<typeof imported_schema>>('A lesson kept in the backtest');
    const detail = reply_to<lessons.LessonDetailReply>('The imported lesson');
    assert.ok(reflection.ended_at! < exchange.switched_on);
    assert.deepEqual([reflection.run, reflection.attempt, reflection.state, reflection.lesson], [lesson.run, 1, 'lesson', lesson.id]);
    assert.deepEqual(detail.lesson, lesson);
    assert.deepEqual(detail.history.map((entry) => (entry.kind === 'decided' ? entry.decision : entry.kind)), ['keep', 'drafted']);
    assert.deepEqual(detail.history.map(({ at }) => at), [lesson.updated_at, reflection.ended_at]);
    assert.equal(lesson.expires_at, lesson.updated_at + lessons.LESSON_KEEP_SECONDS);
    // Its run is on no page, moves no count and cannot be pressed.
    assert.deepEqual(reply_to('No run is older than the first'), { runs: [], next_before_run: null });
    assert.deepEqual(reply_to('The import adds no run that waits'), reply_to('Only the run whose attempt was cut off waits'));
    assert.equal(reply_to<lessons.LessonErrorReply>('A press on the run of an imported lesson').code, 'unknown_run');
  });

  it('refuses every invalid request of the fixture, and takes each one its steps send', () => {
    for (const asked of exchange.invalid) assert.equal(takes(asked), false, asked.why);
    for (const step of exchange.steps) if (step.act ?? step.wrong ?? step.read) assert.ok(takes(step), step.note);
  });
});

describe('the exchange of a problem', () => {
  const problems = JSON.parse(readFileSync(new URL('./fixtures/lesson-problems.json', import.meta.url), 'utf8')) as Pick<typeof exchange, 'invalid' | 'others'> & { steps: Step[] };
  const replies = problems.steps.filter((step) => step.reply !== undefined);
  const reply = <Reply>(note: string) => {
    const found = replies.filter((step) => step.note.startsWith(note));
    assert.equal(found.length, 1, note);
    return found[0]!.reply as Reply;
  };

  it('reads every reply through the published schemas, with no field they would drop', () => {
    for (const step of replies) assert.deepEqual(reply_schema(step).parse(step.reply), step.reply, step.note);
    for (const { note, reply: said } of problems.others) assert.deepEqual(lessons.lesson_error_reply_schema.parse(said), said, note);
  });

  it('refuses every invalid request, and takes each one its steps send', () => {
    for (const asked of problems.invalid) assert.equal(takes(asked), false, asked.why);
    for (const step of problems.steps) if (step.act ?? step.read) assert.ok(takes(step), step.note);
  });

  it('answers with each refusal that only a problem has', () => {
    const codes = [...replies, ...problems.others].flatMap(({ status, reply: said }) => {
      const { code } = said as { code?: lessons.LessonRefusal };
      if (code !== undefined) assert.equal(status, lessons.LESSON_REFUSALS[code], code);
      return code ?? [];
    });
    assert.deepEqual(new Set(codes), new Set(['too_few_reports', 'unknown_problem', 'unknown_repository', 'stale_rev', 'bad_transition', 'off']));
  });

  it('says where a lesson is from, and counts problems beside runs', () => {
    const { lesson } = reply<lessons.LessonDetailReply>('The draft of a problem');
    assert.ok(lesson);
    assert.deepEqual([lesson.run, lesson.problem], [null, 'f-000000000001']);
    const [taught] = reply<lessons.LessonPageReply>('The lesson that two problems taught').lessons;
    assert.deepEqual([taught!.again, taught!.again_problems?.problems, taught!.again_problems?.problem], [0, 1, 'f-000000000003']);
    assert.equal(lessons.lesson_is_recurring({ again: 1, again_problems: taught!.again_problems }), true);
    assert.equal(lessons.lesson_is_recurring({ again: 0, again_problems: taught!.again_problems }), false);
    const { lesson: back } = reply<lessons.LessonDetailReply>('The applied lesson that came back');
    assert.deepEqual([back!.came_back, back!.came_back_problems?.problem], [null, 'f-000000000001']);
    for (const wrong of [{ run: 'R0412-0a1b' }, { problem: undefined }, { came_back_problems: { ...back!.came_back_problems, at: back!.applied!.at } }, { applied: null }])
      assert.equal(accepts(lessons.lesson_record_schema, { ...back, ...wrong }), false, JSON.stringify(wrong));
  });

  it('holds a reading to the attempt it shows', () => {
    const { problem: read } = reply<lessons.LessonProblemReply>('The problem that has its lesson');
    const of_a_run = { ...read!.reflection, run: 'R0412-0a1b', problem: undefined };
    for (const wrong of [{ rev: 1 }, { reflection: null }, { repository: null }, { reflection: of_a_run }])
      assert.equal(accepts(lessons.lesson_problem_schema, { ...read, ...wrong }), false, JSON.stringify(wrong));
  });
});

describe('the comparison', () => {
  const { replies, invalid } = JSON.parse(readFileSync(new URL('./fixtures/lesson-comparisons.json', import.meta.url), 'utf8')) as {
    replies: Record<string, lessons.LessonComparisonReply>;
    invalid: Array<{ why: string; query: string }>;
  };
  const schema = lessons.lesson_comparison_reply_schema;

  it('reads every reply the bridge gives, whole, one of each state', () => {
    for (const [name, reply] of Object.entries(replies)) assert.deepEqual(schema.parse(reply), reply, name);
    assert.deepEqual(new Set(Object.values(replies).flatMap(({ report }) => report?.state ?? [])), new Set(lessons.LESSON_COMPARISON_STATES));
  });

  it('refuses a result before the number is reached, a report of another repository, and a figure that is absent', () => {
    const { too_few, reached } = replies as Record<'too_few' | 'reached', lessons.LessonComparisonReply>;
    const report = too_few.report!;
    const { hours_to_merge: _, ...given } = report.arms.given;
    for (const change of [{ result: reached.report!.result }, { repository: 'third-app-0a1b2c3d' }, { since: null }, { words: ' ' }, { arms: { ...report.arms, given } }])
      assert.equal(accepts(schema, { ...too_few, report: { ...report, ...change } }), false, JSON.stringify(Object.keys(change)));
    assert.equal(accepts(schema, { ...reached, report: { ...reached.report, result: null } }), false);
    const none = { difference: null, low: null, high: null, by_runs: { runs: 9, low: null, high: null } };
    assert.ok(accepts(schema, { ...reached, report: { ...reached.report, result: none } }), 'an arm with no step gives no difference');
  });

  it('asks for one repository or none, and nothing else', () => {
    const parse = (query: string) => lessons.parse_lesson_comparison_query(new URLSearchParams(query));
    for (const { why, query } of invalid) assert.equal(parse(query).success, false, why);
    for (const read of [{}, { repo: 'sample-app-0a1b2c3d' }]) assert.deepEqual(parse(lessons.lesson_comparison_query(read)).data, read);
  });
});

describe('a request says what, never who', () => {
  const act = { action: 'keep', id: 'L-00000001', if_rev: 1 };
  const { lesson } = reply_to<lessons.LessonDecideReply>('KEEP with an edited lesson');

  it('refuses any field a lesson has and an action does not', () => {
    for (const [name, value] of Object.entries(lesson)) {
      const taken = ['id', 'cue', 'lesson', 'scope'].includes(name);
      assert.equal(accepts(lessons.lesson_action_schema, { ...act, [name]: value }), taken, name);
    }
  });

  it('holds an edit to the limits of a draft', () => {
    const { cue, scope } = lesson;
    const most = 'l'.repeat(lessons.LESSON_DRAFT_MAX - [...cue].length);
    assert.ok(accepts(lessons.lesson_action_schema, { ...act, cue, lesson: most }));
    assert.equal(accepts(lessons.lesson_action_schema, { ...act, cue, lesson: `${most}l` }), false);
    // One of the two alone parses, and is held to the other as it is stored.
    assert.ok(accepts(lessons.lesson_action_schema, { ...act, lesson: `${most}l` }));
    assert.deepEqual(lessons.lesson_edited(lesson, { lesson: most }), { cue, lesson: most, scope });
    assert.equal(lessons.lesson_edited(lesson, { lesson: `${most}l` }), null);
    for (const { why, of, at, ...change } of fixture.refused.filter((one) => one.of === 'lesson' && ['cue', 'lesson', 'scope'].includes(String(one.at[1])) && !one.absent)) {
      const answer = changed({ why, of, at, ...change }) as { lesson: lessons.LessonWords };
      assert.equal(accepts(lessons.lesson_action_schema, { ...act, cue: answer.lesson.cue, lesson: answer.lesson.lesson, scope: answer.lesson.scope }), false, why);
    }
  });

  it('leaves the body room for the largest action, with every character escaped', () => {
    const wide = (count: number) => '🍲'.repeat(count);
    const scope = {
      paths: Array.from({ length: lessons.LESSON_PATHS_MAX }, (_, at) => `${at}${wide(lessons.LESSON_PATH_MAX - 1)}`),
      terms: Array.from({ length: lessons.LESSON_TERMS_MAX }, (_, at) => `${at}${wide(lessons.LESSON_TERM_MAX - 1)}`),
    };
    const largest = { ...act, cue: wide(200), lesson: wide(200), scope };
    assert.ok(accepts(lessons.lesson_action_schema, largest));
    const escaped = JSON.stringify(largest).replace(/[^\x00-\x7f]/g, (unit) => `\\u${unit.charCodeAt(0).toString(16)}`);
    assert.ok(escaped.length < lessons.LESSON_BODY_MAX_BYTES);
  });

  it('builds each read as its query, and reads the same one back', () => {
    const scope = { paths: ['store/**/*.{sql,py}'], terms: ['a & b', 'größe=1'] };
    const reads: lessons.LessonReadRequestInput[] = [
      { id: 'L-00000001' },
      { id: 'L-00000001', before: 3 },
      { state: 'expired', limit: 5, before: 40 },
      { runs: 'waiting', limit: 5, before_run: 'R0412-0a1b' },
      { preview: 'L-00000001' },
      { preview: 'L-00000001', scope },
    ];
    for (const read of reads) assert.deepEqual(lessons.parse_lessons_query(new URLSearchParams(lessons.lessons_query(read))).data, read);
    assert.deepEqual(lessons.parse_lessons_query(new URLSearchParams('')).data, { limit: lessons.LESSONS_PAGE_DEFAULT });
  });
});

describe('a lesson’s states', () => {
  it('change exactly as the table says, and two of them are final', () => {
    const allowed = lessons.LESSON_STATES.flatMap((state) =>
      [...lessons.LESSON_DECISIONS, 'wrong' as const].flatMap((event) => {
        const to = lessons.lesson_next_state(state, event);
        return to === null ? [] : [`${state} ${event} ${to}`];
      }),
    );
    assert.deepEqual(allowed, [
      'draft keep kept', 'draft drop dropped',
      'kept renew kept', 'kept retire retired', 'kept wrong paused',
      'paused keep kept', 'paused retire retired', 'paused wrong paused',
      'retired wrong retired',
    ]);
  });

  it('never store that a lesson is expired', () => {
    assert.ok(!(lessons.LESSON_STATES as readonly string[]).includes('expired'));
    const kept = { state: 'kept', expires_at: 100 } as const;
    assert.deepEqual([99, 100].map((now) => lessons.lesson_standing(kept, now)), ['kept', 'expired']);
    assert.equal(lessons.lesson_standing({ state: 'paused', expires_at: 100 }, 101), 'paused');
  });

  it('give 60 days at KEEP and at RENEW, and leave a paused lesson’s date', () => {
    const days = 60 * 24 * 60 * 60;
    assert.equal(lessons.lesson_expires_at({ state: 'draft', expires_at: null }, 'keep', 1000), 1000 + days);
    assert.equal(lessons.lesson_expires_at({ state: 'paused', expires_at: 1200 }, 'keep', 1000), 1200);
    assert.equal(lessons.lesson_expires_at({ state: 'kept', expires_at: 1200 }, 'renew', 1000), 1000 + days);
    assert.equal(lessons.lesson_expires_at({ state: 'kept', expires_at: 1200 }, 'retire', 1000), 1200);
  });

  it('allow no record that contradicts itself', () => {
    const { lesson: kept } = reply_to<lessons.LessonDecideReply>('KEEP with an edited lesson');
    const [paused] = reply_to<lessons.LessonPageReply>('The paused lessons').lessons as [lessons.LessonRecord];
    assert.deepEqual(lessons.lesson_record_schema.parse({ ...kept, colour: 1, scope: { ...kept.scope, people: [] } }), kept, 'what a newer bridge adds is dropped');
    const bad: Array<[string, unknown]> = [
      ['a draft with a history', { ...kept, state: 'draft', expires_at: null }],
      ['a kept lesson with no date', { ...kept, expires_at: null }],
      ['a stored expiry', { ...kept, state: 'expired' }],
      ['a pause nobody asked for', { ...kept, state: 'paused' }],
      ['reports with no newest one', { ...paused, wrong: null }],
      ['words that fit no brief', { ...kept, lesson: 'l'.repeat(lessons.LESSON_DRAFT_MAX) }],
      ['a time with a fraction', { ...kept, at: 1.5 }],
    ];
    for (const [why, record] of bad) assert.equal(accepts(lessons.lesson_record_schema, record), false, why);
  });

  it('allow no entry that the table does not', () => {
    const { history } = reply_to<lessons.LessonDetailReply>('The lesson with its whole history');
    const retired = history.find((entry) => entry.kind === 'decided' && entry.decision === 'retire')!;
    const first = history.at(-1)!;
    const kept = history.find((entry) => entry.rev === 2)!;
    for (const change of [{ to: 'dropped' }, { from: 'draft' }, { rev: 1 }, { expires_at: null }, { words: (first as { words: unknown }).words }]) {
      assert.equal(accepts(lessons.lesson_entry_schema, { ...retired, ...change }), false, JSON.stringify(change));
    }
    for (const change of [{ words: null }, { reason: 'r' }]) assert.equal(accepts(lessons.lesson_entry_schema, { ...kept, ...change }), false, JSON.stringify(change));
    assert.equal(accepts(lessons.lesson_entry_schema, { ...first, rev: 2 }), false, 'a second draft');
  });
});

describe('an attempt', () => {
  const ended = reply_to<lessons.LessonReflection>('It drafts a lesson');

  it('is waiting to be pressed only where another try could give something', () => {
    const waits = (reflection: Partial<lessons.LessonReflection> | null) => lessons.lesson_run_waits({ reflection: reflection && { ...ended, ...reflection } });
    assert.ok(waits(null));
    for (const state of lessons.LESSON_REFLECTION_STATES) assert.equal(waits({ state, reason: null }), state === 'failed', state);
    for (const reason of Object.keys(lessons.LESSON_FAILED_REASONS) as lessons.LessonFailedReason[]) {
      assert.equal(waits({ state: 'failed', reason }), !(lessons.LESSON_NO_PACKET_REASONS as readonly string[]).includes(reason), reason);
      assert.ok(lessons.lesson_can_reflect({ reflection: { ...ended, state: 'failed', reason } }), reason);
    }
  });

  it('says a reason of its own kind, and what it sent and used', () => {
    const failed = reply_to<lessons.LessonReflection>('It is stopped at its cap');
    const bad: Array<[string, unknown]> = [
      ['a draft with no lesson', { ...ended, lesson: null }],
      ['a draft with a reason', { ...ended, reason: 'nothing_new' }],
      ['a draft of nothing sent', { ...ended, sent_at: null, usage: null }],
      ['an end still running', { ...ended, state: 'running', lesson: null }],
      ['a packet sent without its digest', { ...ended, packet_digest: null }],
      ['a failure with no reason', { ...failed, reason: null }],
      ['a failure for a reason of none', { ...failed, reason: 'no_friction' }],
      ['a failure in the model’s words', { ...failed, said: 'No.' }],
      ['a missing login after sending', { ...failed, reason: 'no_login' }],
      ['a cap reached with nothing sent', { ...failed, sent_at: null, usage: null }],
    ];
    for (const [why, attempt] of bad) assert.equal(accepts(lessons.lesson_reflection_schema, attempt), false, why);
    // A bill nobody could read is unknown, never zero.
    assert.ok(accepts(lessons.lesson_reflection_schema, { ...failed, usage: null }));
    assert.ok(accepts(lessons.lesson_reflection_schema, { ...ended, usage: null }), 'a rack session says nothing of its use');
  });

  it('fails for a review’s reasons with a review’s meaning', () => {
    const { REVIEW_INCOMPLETE_REASONS: known } = reviews;
    const shared = Object.entries(lessons.LESSON_FAILED_REASONS).filter(([reason]) => reason in known);
    assert.ok(reviews.REVIEW_UNAVAILABLE_REASONS.every((reason) => shared.some(([name]) => name === reason)));
    for (const [reason, when] of shared) assert.equal(when, known[reason as reviews.ReviewIncompleteReason], reason);
  });
});

describe('an assignment', () => {
  it('has lessons exactly when the step matched, and is read only when they were given', () => {
    const given = reply_to<lessons.LessonAssignment>('A step matches and is given');
    const one = given.lessons[0]!;
    const third = (id: string) => ({ ...one, id });
    assert.ok(accepts(lessons.lesson_assignment_schema, { ...given, lessons: [one, third('L-00000002')], read_at: 1 }));
    const bad: Array<[string, unknown]> = [
      ['a match with no lesson', { ...given, lessons: [] }],
      ['no match with a lesson', { ...given, arm: 'no_match' }],
      ['a held-out step that read it', { ...given, arm: 'held_out', read_at: 1 }],
      ['three lessons', { ...given, lessons: [one, third('L-00000002'), third('L-00000003')] }],
      ['one lesson twice', { ...given, lessons: [one, one] }],
      ['a match of nothing', { ...given, lessons: [{ ...one, match: { paths: [], terms: [] } }] }],
    ];
    for (const [why, row] of bad) assert.equal(accepts(lessons.lesson_assignment_schema, row), false, why);
  });
});

describe('reads', () => {
  it('count without a word of any lesson or run', () => {
    const counted = answered.filter(({ count, status }) => count !== undefined && status === 200);
    assert.ok(counted.length > 0);
    for (const { reply } of counted) {
      assert.ok(Object.values(reply!).every((value) => value === null || Number.isInteger(value)));
      for (const leak of [{ lessons: [] }, { cue: 'a step' }, { newest: 'L-00000001' }, { runs: ['R0412-0a1b'] }, { repository: 'recipe-box-0123abcd' }, { drafts: 'one' }]) {
        assert.equal(accepts(lessons.lesson_counts_reply_schema, { ...reply, ...leak }), false, JSON.stringify(leak));
      }
      const { expired: _expired, ...partial } = reply!;
      assert.equal(accepts(lessons.lesson_counts_reply_schema, partial), false, 'a missing count is unknown, never zero');
    }
    const none = { waiting: 0, oldest_waiting_at: null, drafts: 0, paused: 0, expired: 0 };
    for (const change of [{ waiting: 1 }, { oldest_waiting_at: 5 }, { stopped: 1 }]) assert.equal(accepts(lessons.lesson_counts_reply_schema, { ...none, ...change }), false);
    assert.equal(accepts(lessons.lesson_counts_reply_schema, none), true, 'a bridge from before `stopped` says nothing about it');
  });

  it('accepts older runs and checks the lead and summary separately from the reading session', () => {
    const [run] = reply_to<lessons.LessonRunsReply>('The newest two runs').runs;
    const context = { lead_name: 'kitchen', steps: 1, merges: 1, questions: 0, failed_checks: 1 };
    assert.ok(accepts(lessons.lesson_run_schema, run));
    assert.ok(accepts(lessons.lesson_run_schema, { ...run, context }));
    for (const bad of [{ questions: -1 }, { lead_name: 'two\nlines' }, { report: 'x'.repeat(lessons.LESSON_EXCERPT_MAX + 1) }]) {
      assert.equal(accepts(lessons.lesson_run_schema, { ...run, context: { ...context, ...bad } }), false);
    }
  });

  it('refuse a page out of order, or a cursor that is not its last item', () => {
    const page = reply_to<lessons.LessonRunsReply>('The newest two runs');
    for (const bad of [{ ...page, runs: [...page.runs].reverse() }, { ...page, next_before_run: 'R0412-0a1b' }, { runs: [], next_before_run: 'R0412-0a1b' }]) {
      assert.equal(accepts(lessons.lesson_runs_reply_schema, bad), false);
    }
    const listed = reply_to<lessons.LessonPageReply>('The newest lesson of two');
    assert.equal(accepts(lessons.lesson_page_reply_schema, { ...listed, next_before: 1 }), false);
  });

  it('hold one lesson together with its source, its history and its steps', () => {
    const detail = reply_to<lessons.LessonDetailReply>('The lesson with its whole history');
    const bad: Array<[string, unknown]> = [
      ['a lesson from nowhere', { ...detail, source: null }],
      ['a citation with no text', { ...detail, source: { ...detail.source, cited: detail.source!.cited.slice(1) } }],
      ['an entry past its lesson', { ...detail, lesson: { ...detail.lesson, rev: 5 } }],
      ['a step of another lesson', { ...detail, lesson: { ...detail.lesson, id: 'L-00000002' } }],
      ['steps nobody counted', { ...detail, given: 0 }],
      ['a history of nothing', { ...detail, lesson: null, source: null, assignments: [], given: 0, held_out: 0 }],
    ];
    for (const [why, reply] of bad) assert.equal(accepts(lessons.lesson_detail_reply_schema, reply), false, why);
  });

  it('call a scope broad past a third of the steps', () => {
    assert.equal(lessons.lesson_scope_is_broad({ steps: 9, matched: 3 }), false);
    assert.equal(lessons.lesson_scope_is_broad({ steps: 9, matched: 4 }), true);
    assert.equal(lessons.lesson_scope_is_broad({ steps: 0, matched: 0 }), false);
    assert.ok(lessons.lesson_scope_is_broad(reply_to<lessons.LessonPreviewReply>('A wider scope')));
  });

  it('keep the start of a cited text, from its first word', () => {
    for (const { unit, times, keeps } of exchange.excerpts) {
      assert.deepEqual(lessons.lesson_excerpt(`\n ${unit.repeat(times)}`), { text: unit.repeat(keeps), cut: keeps < times }, `${unit} × ${times}`);
    }
  });
});

describe('refusals', () => {
  it('quote nothing of what they refused, and tell a held-out step nothing', () => {
    for (const { act, wrong, status, reply } of answered) {
      if (status === 200) continue;
      const said = String(reply!.error);
      const { reason, lesson, cue } = (act ?? wrong ?? {}) as Record<string, string | undefined>;
      for (const text of [reason, lesson, cue]) assert.ok(text === undefined || !said.includes(text));
    }
    assert.deepEqual(reply_to('A held-out step was given nothing'), reply_to('The same answer for a lesson that is not there'));
  });

  it('leave 404 to a bridge from before the route', () => {
    assert.ok(!Object.values(lessons.LESSON_REFUSALS).includes(404 as never));
  });

  it('leave room for what the operator decides', () => {
    assert.ok(lessons.LESSON_WRONG_MAX < lessons.LESSON_HISTORY_MAX);
    assert.ok(lessons.LESSON_STORE_DECISION_BYTES < lessons.LESSON_STORE_MAX_BYTES);
  });
});
