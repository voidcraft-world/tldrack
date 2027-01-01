import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import type { z } from 'zod';

import * as findings from '../src/findings.ts';
import * as fixes from '../src/fixes.ts';
import * as lessons from '../src/lessons.ts';
import { ReferenceRack, type Session, type Step, type World } from './reference-fixes.ts';

/** tests/fixtures/fixes-exchange.json: its `about` says how it is read. */
interface Asked {
  why: string;
  act?: unknown;
  verb?: unknown;
  read?: string;
  landed?: unknown;
}
const text = readFileSync(new URL('./fixtures/fixes-exchange.json', import.meta.url), 'utf8');
const exchange = JSON.parse(text) as {
  world: World;
  sessions: Record<string, Session>;
  scenarios: Array<{ name: string; steps: Step[] }>;
  invalid: Asked[];
  links: Array<{ ref: string; change: unknown; pull_request: string | null; commit?: string }>;
  landed: Array<{ note: string; request: fixes.FixLandedRequest; status: number; reply: fixes.FixLandedReply }>;
  others: Array<{ note: string; status: number; reply: { code?: fixes.FixRefusal } }>;
};
const steps = exchange.scenarios.flatMap((scenario) => scenario.steps);
const answered = steps.filter((step) => step.reply !== undefined);
const own = answered.filter(({ finding, lesson, claim }) => finding === undefined && lesson === undefined && claim === undefined);
const accepts = (schema: z.ZodType, value: unknown) => schema.safeParse(value).success;

/** The reply of the one step whose note starts with `note`. */
function reply_to<Reply>(note: string): Reply {
  const found = answered.filter((step) => step.note.startsWith(note));
  assert.equal(found.length, 1, note);
  return found[0]!.reply as Reply;
}

const ACTION_REPLIES: Record<string, z.ZodType> = {
  start: fixes.fix_start_reply_schema,
  stop: fixes.fix_stop_reply_schema,
  stop_queued: fixes.fix_stop_queued_reply_schema,
  start_now: fixes.fix_start_now_reply_schema,
  limit: fixes.fix_limit_reply_schema,
  close_sessions: fixes.fix_closed_reply_schema,
  finish: fixes.fix_finish_reply_schema,
  finish_off: fixes.fix_finish_off_reply_schema,
};
const VERB_REPLIES: Record<string, z.ZodType> = { brief: fixes.fix_brief_reply_schema, ready: fixes.fix_ready_reply_schema, cannot: fixes.fix_cannot_reply_schema };

/** The published schema a step's reply is read with. Null: no route gives it, or another exchange owns it. */
function reply_schema({ status, act, verb, read, count, finding, lesson }: Step): z.ZodType | null {
  if (finding?.read !== undefined) return new URLSearchParams(finding.read).has('id') ? findings.finding_detail_reply_schema : findings.finding_page_reply_schema;
  if (lesson !== undefined) {
    if (status === 409) return lessons.lesson_conflict_reply_schema;
    if (status !== 200) return lessons.lesson_error_reply_schema;
    if (lesson.read !== undefined) return lessons.lesson_detail_reply_schema;
    return lesson.act !== undefined && (lesson.act as { action: string }).action !== 'reflect' ? lessons.lesson_decide_reply_schema : null;
  }
  if (finding !== undefined) return null;
  if (status !== 200) return fixes.fix_error_reply_schema;
  if (act !== undefined) return ACTION_REPLIES[act.action]!;
  if (verb !== undefined) return VERB_REPLIES[verb.verb]!;
  if (count !== undefined) return fixes.fix_counts_reply_schema;
  if (read === undefined) return null;
  const asked = new URLSearchParams(read);
  if (asked.has('subjects')) return fixes.fix_subjects_reply_schema;
  if (asked.has('checks')) return fixes.fix_checks_reply_schema;
  return asked.has('suggest') ? fixes.fix_suggest_reply_schema : fixes.fix_page_reply_schema;
}

/** Whether the parser of a request takes it. */
function takes({ act, verb, read, landed }: Omit<Asked, 'why'>): boolean {
  if (act !== undefined) return accepts(fixes.fix_action_schema, act);
  if (verb !== undefined) return accepts(fixes.fix_verb_schema, verb);
  if (landed !== undefined) return accepts(fixes.fix_landed_request_schema, landed);
  return fixes.parse_fixes_query(new URLSearchParams(read)).success;
}

describe('the exchange of fix jobs', () => {
  for (const { name, steps: played } of exchange.scenarios) {
    it(`replays: ${name}`, () => {
      const rack = new ReferenceRack(exchange.world, exchange.sessions);
      for (const step of played) {
        const got = rack.play(step);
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
    for (const { note, reply } of exchange.others) assert.deepEqual(fixes.fix_error_reply_schema.parse(reply), reply, note);
    for (const { note, request, reply } of exchange.landed) {
      assert.deepEqual(fixes.fix_landed_request_schema.parse(request), request, note);
      assert.deepEqual(fixes.fix_landed_reply_schema.parse(reply), reply, note);
      assert.deepEqual(reply.fixes.map(({ ref }) => ref), request.fixes.map(({ ref }) => ref), note);
    }
  });

  it('holds every action, verb, outcome, refusal, state and answer there is', () => {
    const taken = own.filter(({ status }) => status === 200);
    assert.deepEqual(new Set(taken.flatMap(({ act }) => act?.action ?? [])), new Set(fixes.FIX_ACTIONS));
    assert.deepEqual(new Set(taken.flatMap(({ verb }) => verb?.verb ?? [])), new Set(fixes.FIX_VERBS));

    const refused = [...own, ...exchange.others].flatMap(({ status, reply }) => {
      const { code } = reply as { code?: fixes.FixRefusal };
      if (code !== undefined) assert.equal(status, fixes.FIX_REFUSALS[code], code);
      return code ?? [];
    });
    assert.deepEqual(new Set(refused), new Set(Object.keys(fixes.FIX_REFUSALS)));

    // `full` needs a store with 10,000 jobs, so the store's own tests hold it.
    const outcomes = taken.flatMap(({ act, reply }) => (act?.action === 'start' ? (reply as unknown as fixes.FixStartReply).subjects.map(({ outcome }) => outcome) : []));
    assert.deepEqual(new Set([...outcomes, 'full']), new Set(fixes.FIX_OUTCOMES));

    const jobs = taken.flatMap(({ reply }) => ((reply!.jobs ?? []) as Array<{ job?: fixes.FixJob }>).map((one) => one.job ?? (one as unknown as fixes.FixJob)));
    assert.deepEqual(new Set([...jobs.map(({ state }) => state), 'cannot']), new Set(fixes.FIX_STATES));
    const said = exchange.landed.flatMap(({ reply }) => reply.fixes);
    assert.deepEqual(new Set(said.map(({ state }) => state)), new Set(fixes.FIX_LANDED_STATES));
    assert.deepEqual(new Set(said.flatMap(({ reason }) => reason ?? [])), new Set(fixes.FIX_UNKNOWN_REASONS));
  });

  it('refuses every invalid request, and takes each one its steps send', () => {
    for (const asked of exchange.invalid) assert.equal(takes(asked), false, asked.why);
    for (const step of own) if (step.act ?? step.verb ?? step.read) assert.ok(takes(step), step.note);
  });

  it('never answers a session with what only the operator may read: that a step went without a lesson', () => {
    const held_out = steps.filter(({ lesson }) => lesson?.assign?.arm === 'held_out');
    assert.equal(held_out.length, 1);
    const { lesson } = reply_to<fixes.FixBriefReply>('The brief is the lesson');
    assert.deepEqual(lesson!.given.map(({ run, step }) => `${run} ${step}`), ['R0504-0a04 S1', 'R0503-0a03 S1', 'R0502-0a02 S1']);
    assert.ok(!('runs' in lesson!.lesson) && !JSON.stringify(lesson).includes('held_out'));
  });

  it('puts no text of a subject or a session in a refusal, a count or a receipt', () => {
    const words = ['servings', 'sorted', 'column', 'by date on purpose'];
    const quiet = own.filter(({ status, count, verb }) => status !== 200 || count !== undefined || (verb !== undefined && verb.verb !== 'brief'));
    assert.ok(quiet.length > 20);
    for (const { note, reply } of quiet) for (const word of words) assert.ok(!JSON.stringify(reply).toLowerCase().includes(word), note);
  });
});

describe('a job', () => {
  const [{ job: queued }] = reply_to<{ jobs: [{ job: fixes.FixJob }] }>('It says why it waits').jobs;
  const [{ job: ready }] = reply_to<{ jobs: [{ job: fixes.FixJob }] }>('The job is ready').jobs;
  const { job: set_aside } = reply_to<fixes.FixStopReply>('The pull request was closed and not merged');

  it('moves exactly as the table says', () => {
    const moves = fixes.FIX_STATES.flatMap((state) =>
      (Object.keys(fixes.FIX_CHANGES) as fixes.FixEvent[]).flatMap((event) => {
        const to = fixes.fix_next_state(state, event);
        return to === null ? [] : [`${state} ${event} ${to}`];
      }),
    );
    assert.deepEqual(moves, [
      'queued claim starting', 'queued stop stopped',
      'starting up working', 'starting lost queued', 'starting stop stopped',
      'working gone ended', 'working ready ready', 'working cannot cannot', 'working stop stopped',
      'ready stop stopped',
    ]);
  });

  it('holds its subject until it is settled, and with a pull request as long as that is what the subject waits with', () => {
    const standings: fixes.FixStanding[] = [...findings.FINDING_STANDINGS, ...lessons.LESSON_STATES];
    for (const state of fixes.FIX_STATES) {
      const held = standings.filter((standing) => fixes.fix_job_holds(state, standing));
      const expected = (fixes.FIX_UNSETTLED as readonly string[]).includes(state) ? standings : state === 'ready' ? ['fix_waits', 'kept', 'paused'] : [];
      assert.deepEqual(held, expected, state);
    }
    assert.deepEqual(standings.filter((standing) => !fixes.fix_can_start(standing)), ['resolved', 'dismissed', 'draft', 'dropped', 'retired']);
  });

  it('is read from a bridge that finishes nothing by itself', () => {
    const { finish, ...older } = ready;
    assert.equal(finish, null);
    assert.deepEqual(fixes.fix_job_schema.parse(older), older);
  });

  it('waits for the bridge or for the operator, and never for both', () => {
    assert.equal(new Set([...fixes.FIX_WAITS_ITSELF, ...fixes.FIX_WAITS_OPERATOR]).size, fixes.FIX_WAITS_ITSELF.length + fixes.FIX_WAITS_OPERATOR.length);
  });

  it('says in the history that it was resolved by itself, and on whose word', () => {
    const { history } = reply_to<findings.FindingDetailReply>('The problem says that it was resolved by itself');
    const entry = history.find(({ kind }) => kind === 'decided') as Extract<findings.FindingEntry, { kind: 'decided' }>;
    assert.deepEqual([entry.decision, entry.by_itself], ['resolve', { job: 'FIX-00000001', asked_at: entry.by_itself!.asked_at }]);
    assert.ok(entry.by_itself!.asked_at < entry.at);
  });

  const finishing: fixes.FixFinish = { asked_at: 1, waits: null, repairs: 0, merged_at: null, resolved_at: null };
  it('is no record that contradicts itself', () => {
    for (const job of [queued, ready, set_aside]) assert.deepEqual(fixes.fix_job_schema.parse({ ...job, colour: 1 }), job, 'what a newer bridge adds is dropped');
    const bad: Array<[string, unknown]> = [
      ['queued with a session', { ...queued, session: ready.session, started_at: 5 }],
      ['at work with no session', { ...queued, state: 'working', held: null }],
      ['started with no session', { ...queued, started_at: 5 }],
      ['queued and settled', { ...queued, settled_at: 5 }],
      ['ready and not settled', { ...ready, settled_at: null }],
      ['ready with no pull request', { ...ready, pr: null }],
      ['ready with an issue', { ...ready, pr: 'https://github.com/sample-org/recipe-box/issues/12' }],
      ['ready with a pull request written another way', { ...ready, pr: `${ready.pr}/files` }],
      ['ended with a pull request', { ...ready, state: 'ended' }],
      ['a cannot that does not say why', { ...ready, state: 'cannot', pr: null }],
      ['a reason of a ready job', { ...ready, reason: 'It is slow' }],
      ['held with its session up', { ...ready, held: 'no_account' }],
      ['waiting for a pull request with its session up', { ...ready, held: 'pull_open' }],
      ['held for no reason of the wire', { ...queued, held: 'pull_landed' }],
      ['a lesson that finishes by itself', { ...ready, subject: 'L-00000001', finish: finishing }],
      ['one at work that waits to be finished', { ...queued, finish: { ...finishing, waits: 'checks' } }],
      ['resolved and not merged', { ...ready, finish: { ...finishing, resolved_at: 5 } }],
      ['resolved, and waiting', { ...ready, finish: { ...finishing, waits: 'merging', merged_at: 5, resolved_at: 5 } }],
      ['repaired too often', { ...ready, finish: { ...finishing, repairs: fixes.FIX_REPAIRS_MAX + 1 } }],
    ];
    for (const [why, job] of bad) assert.equal(accepts(fixes.fix_job_schema, job), false, why);
  });

  it('waits for the pull request its problem came in with, and says whether that can still land', () => {
    const held = (note: string) => reply_to<{ jobs: [{ job: fixes.FixJob }] }>(note).jobs[0].job;
    const said = ['The job waits until GitHub says it', 'The job waits for the pull request', 'The job waits still', 'It waits until that branch is merged'].map(held);
    assert.deepEqual(said.map(({ state, held }) => [state, held]), [['queued', 'pull_unknown'], ['queued', 'pull_open'], ['queued', 'pull_closed'], ['queued', 'pull_elsewhere']]);
    assert.deepEqual(said.map(({ held }) => held).toSorted(), fixes.FIX_PULL_HOLDS.toSorted());
  });

  it('waits for no pull request once the operator has it started now, and still for what else holds it', () => {
    const said = ['The operator has it started now', 'The same press again: what else', 'START NOW of a job that has started'].map((note) => reply_to<fixes.FixStartNowReply>(note).job);
    assert.deepEqual(said.map(({ state, held }) => [state, held]), [['queued', null], ['queued', 'no_account'], ['working', null]]);
  });

  it('gives its id to the claim, so that a finding holds it once', () => {
    const { history } = reply_to<findings.FindingDetailReply>('The problem has the claim once');
    assert.deepEqual(history.flatMap((entry) => (entry.kind === 'claimed' ? [[entry.submission_id, entry.ref]] : [])), [[ready.id, ready.pr]]);
    assert.ok(accepts(findings.finding_submission_id_schema, ready.id));
  });
});

describe('what a press, a verb and a read say', () => {
  it('tells a job which pull request a report is from, and at which commit', () => {
    const { problem } = reply_to<fixes.FixBriefReply>('The brief holds every report');
    const [report] = problem!.reports;
    const pull = { url: 'https://github.com/sample-org/recipe-box/pull/690', revision: 'c0'.repeat(20) };
    assert.ok(!('pull' in report!), 'a report from no pull request says nothing of one');
    assert.deepEqual(fixes.fix_report_schema.parse({ ...report, pull }).pull, pull);
    for (const half of [null, { url: pull.url }, { ...pull, revision: 'main' }, { ...pull, url: 'pr-690' }]) assert.equal(accepts(fixes.fix_report_schema, { ...report, pull: half }), false, JSON.stringify(half));
  });

  it('refuses a request that says who asks', () => {
    for (const step of own.filter(({ act, verb }) => act ?? verb)) {
      const { act, verb } = step;
      for (const extra of ['session', 'lineage', 'author', 'state', 'by']) assert.equal(takes({ ...(act && { act: { ...act, [extra]: 'x' } }), ...(verb && { verb: { ...verb, [extra]: 'x' } }) }), false, `${step.note}: ${extra}`);
    }
  });

  it('counts a reason in bytes', () => {
    const cannot = (reason: string) => accepts(fixes.fix_verb_schema, { verb: 'cannot', reason });
    assert.ok(cannot('é'.repeat(fixes.FIX_REASON_MAX_BYTES / 2)));
    assert.equal(cannot(`${'é'.repeat(fixes.FIX_REASON_MAX_BYTES / 2)}x`), false);
  });

  it('leaves the body room for the largest press and the largest read', () => {
    const id = (n: number) => `f-${String(n).padStart(12, '0')}`;
    const repository = `${'r'.repeat(fixes.FIX_REPOSITORY_MAX - 9)}-0123abcd`;
    const many = <Value>(make: (n: number) => Value) => Array.from({ length: 100 }, (_, n) => make(n + 1));
    const press = { action: 'start', press: 'p'.repeat(80), subjects: many((n) => ({ id: id(n), if_rev: 500, repository })) };
    const read = { fixes: many((n) => ({ ref: `https://example.org/${String(n).padEnd(findings.FINDING_LINK_MAX - 20, 'x')}`, repository })) };
    assert.ok(accepts(fixes.fix_action_schema, press) && accepts(fixes.fix_landed_request_schema, read));
    for (const body of [press, read]) assert.ok(JSON.stringify(body).length < fixes.FIX_BODY_MAX_BYTES);
    assert.equal(accepts(fixes.fix_action_schema, { ...press, subjects: [...press.subjects, { id: id(101), if_rev: 1, repository }] }), false);
  });

  it('builds each read as its query, and reads the same one back', () => {
    const reads: fixes.FixReadRequestInput[] = [{ subjects: ['f-000000000001', 'L-00000001'] }, { suggest: ['L-00000001'] }, { checks: ['recipe-box-0123abcd', 'tide-table-4567cdef'] }, { subject: 'f-000000000001', state: 'cannot', limit: 5, before: 9 }];
    for (const read of reads) assert.deepEqual(fixes.parse_fixes_query(new URLSearchParams(fixes.fixes_query(read))).data, read);
    assert.deepEqual(fixes.parse_fixes_query(new URLSearchParams('')).data, { limit: fixes.FIXES_PAGE_DEFAULT });
  });

  it('suggests only a repository that a job can work in', () => {
    const reply = reply_to<fixes.FixSuggestReply>('Which repository each is about');
    assert.equal(accepts(fixes.fix_suggest_reply_schema, { ...reply, repositories: reply.repositories.slice(1) }), false);
  });

  it('has numbers in its counts and nothing else', () => {
    const counts = reply_to<fixes.FixCounts>('One waits its turn');
    assert.equal(accepts(fixes.fix_counts_reply_schema, { ...counts, newest: 'FIX-00000001' }), false);
  });

  it('answers what a press made with its job, and what it did not make with none', () => {
    const { subjects: [made] } = reply_to<{ subjects: [fixes.FixStarted] }>('One press for six');
    for (const wrong of [{ ...made, job: null }, { ...made, outcome: 'stale_rev' }]) assert.equal(accepts(fixes.fix_started_schema, wrong), false);
  });
});

describe('landed', () => {
  it('reads each link the one way, and sends no other host and no odd path anywhere', () => {
    for (const { ref, change, pull_request, commit } of exchange.links) {
      assert.deepEqual(fixes.fix_change(ref), change, ref);
      assert.equal(fixes.fix_pull_request(ref), pull_request, ref);
      if (pull_request !== null) assert.equal(fixes.fix_pull_request(pull_request), pull_request);
      assert.equal(fixes.fix_commit(ref), commit ?? null, ref);
      if (commit !== undefined) assert.equal(fixes.fix_commit(commit), commit);
    }
  });

  it('is unknown with a reason, and known without one', () => {
    const ref = 'https://github.com/sample-org/recipe-box/pull/12';
    for (const state of fixes.FIX_LANDED_STATES) {
      for (const reason of [null, 'failed']) assert.equal(accepts(fixes.fix_landed_schema, { ref, state, reason }), (state === 'unknown') === (reason !== null), state);
    }
  });
});

describe('an applied lesson', () => {
  const { lesson: applied } = reply_to<lessons.LessonDecideReply>('MARK FIXED: it is retired');
  const back = reply_to<lessons.LessonDetailReply>('The applied lesson came back');
  const claimed = reply_to<lessons.LessonDetailReply>('The lesson has the claim once');

  it('goes from a draft, kept or paused to retired, and from no other state', () => {
    assert.deepEqual(lessons.LESSON_STATES.map((state) => lessons.lesson_next_state(state, 'applied')), ['retired', 'retired', 'retired', null, null]);
    assert.ok(!(lessons.LESSON_DECISIONS as readonly string[]).includes('applied'), 'no list of plain buttons offers it');
    assert.equal(lessons.lesson_expires_at({ state: 'paused', expires_at: 1200 }, 'applied', 1000), 1200);
    assert.equal(lessons.lesson_expires_at({ state: 'draft', expires_at: null }, 'applied', 1000), 1000, 'a draft was never advice');
  });

  it('names the session that retired it, with what it saw, and on no other decision', () => {
    const by = { lineage: 'a0a0a0a0-0000-4000-8000-000000000001', name: 'sample-1' };
    const entry = { kind: 'decided', rev: 2, at: 5, decision: 'applied', from: 'draft', to: 'retired', reason: 'A test refuses it.', words: null, expires_at: 5, link: 'https://github.com/sample-org/recipe-box/pull/12', by };
    assert.ok(lessons.lesson_entry_schema.safeParse(entry).success);
    for (const wrong of [{ reason: null }, { decision: 'retire', from: 'kept', link: undefined }, { by: 'sample-1' }])
      assert.equal(lessons.lesson_entry_schema.safeParse({ ...entry, ...wrong }).success, false, JSON.stringify(wrong));
  });

  it('is asked for with a link, and never as a plain decision', () => {
    const act = { action: 'applied', id: applied.id, if_rev: 3 };
    assert.equal(accepts(lessons.lesson_action_schema, act), false);
    for (const link of ['http://example.org/1', '--help', '']) assert.equal(accepts(lessons.lesson_action_schema, { ...act, link }), false, link);
    assert.equal(accepts(lessons.lesson_action_schema, { action: 'retire', id: applied.id, if_rev: 3, link: applied.applied!.link }), false);
  });

  it('keeps recurring from three runs that it fits or two that taught it again', () => {
    const cases: Array<[number | undefined, number, boolean]> = [[2, 1, false], [3, 0, true], [0, 2, true], [undefined, 1, false], [undefined, 2, true]];
    for (const [runs, again, recurring] of cases) assert.equal(lessons.lesson_is_recurring({ again, ...(runs !== undefined && { runs }) }), recurring, `${runs} ${again}`);
  });

  it('is no record that contradicts itself', () => {
    const { lesson } = back;
    const bad: Array<[string, unknown]> = [
      ['applied and kept', { ...claimed.lesson, applied: applied.applied }],
      ['back and never applied', { ...lesson, applied: null }],
      ['back from a run of before', { ...lesson, came_back: { ...lesson!.came_back, at: lesson!.applied!.at } }],
      ['back from more runs than taught it', { ...lesson, came_back: { ...lesson!.came_back, runs: lesson!.again + 1 } }],
    ];
    for (const [why, record] of bad) assert.equal(accepts(lessons.lesson_record_schema, record), false, why);
  });

  it('has a history in which only `applied` names a link that ends it, and a claim changes nothing', () => {
    const entry = (kind: string) => back.history.find((one) => one.kind === kind)!;
    const { link: _link, ...without } = entry('decided') as lessons.LessonEntry & { link?: string };
    assert.equal(accepts(lessons.lesson_entry_schema, without), false);
    assert.equal(accepts(lessons.lesson_entry_schema, { ...entry('decided'), decision: 'retire' }), false);
    assert.ok(!('to' in entry('claimed')));
    assert.deepEqual([claimed.lesson!.state, claimed.lesson!.rev], ['kept', 3]);
  });

  it('is found by its own word on a page, and an older bridge that says none of it is still read', () => {
    assert.deepEqual(lessons.parse_lessons_query(new URLSearchParams('state=applied')).data, { state: 'applied', limit: lessons.LESSONS_PAGE_DEFAULT });
    const { runs: _runs, claim: _claim, applied: _applied, came_back: _back, ...older } = applied;
    assert.deepEqual(lessons.lesson_record_schema.parse(older), older);
  });
});
