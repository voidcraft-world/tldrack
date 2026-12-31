import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import type { z } from 'zod';

import * as map from '../src/project-map.ts';

/** tests/fixtures/project-map.json: its `about` says how it is read. `bridge/tests/test_map_wire.py` replays it too. */
interface Step {
  note: string;
  request: map.MapRequestInput;
  status: number;
  reply: Record<string, unknown>;
}
interface Case {
  why: string;
  step: string;
  of: 'request' | 'reply';
  at: Array<string | number>;
  value?: unknown;
  absent?: true;
  repeat?: [string, number];
  digest?: true;
}
interface Body {
  why: string;
  body: string | [string, string, number, string];
  pad?: number;
}
const fixture = JSON.parse(readFileSync(new URL('./fixtures/project-map.json', import.meta.url), 'utf8')) as {
  exchange: Step[];
  standings: Array<{ why: string; reply: string; record: string; standing: map.MapQuestionStanding | null; gaps: map.MapAbsent[]; can_settle: boolean }>;
  accepted: Case[];
  refused: Array<Case & { refused_at: string }>;
  bodies: { accepted: Array<Body & { request: map.MapRequestInput }>; refused: Array<Body & { refused_at: string }> };
};
const { exchange, standings, accepted, refused, bodies } = fixture;

function step_of(note: string): Step {
  const found = exchange.filter((step) => step.note === note);
  assert.equal(found.length, 1, note);
  return found[0]!;
}

const reply_schema = ({ request, status }: Step): z.ZodType => (status === 200 ? map.map_reply_schemas[request.op] : map.map_error_reply_schema);

/** The place of the first thing that is wrong, or null. */
function refused_at(root: 'request' | 'reply', parsed: z.ZodSafeParseResult<unknown>): string | null {
  return parsed.success ? null : [root, ...parsed.error.issues[0]!.path].join('.');
}

function changed({ step, of, at, value, absent, repeat }: Case): unknown {
  const root = { it: structuredClone(step_of(step)[of]) } as Record<string | number, unknown>;
  const path = ['it', ...at];
  const last = path.pop()!;
  const parent = path.reduce((node, key) => node[key] as Record<string | number, unknown>, root);
  if (absent) delete parent[last];
  else parent[last] = repeat ? repeat[0].repeat(repeat[1]) : value;
  return root.it;
}

/** Where a case is refused. A request goes through its body, as a route has it. */
function checked(one: Case): string | null {
  const value = changed(one);
  if (one.of === 'request') return refused_at('request', map.parse_map_request(JSON.stringify(value)));
  return refused_at('reply', reply_schema(step_of(one.step)).safeParse(value));
}

function body_of({ body, pad }: Body): string {
  const text = typeof body === 'string' ? body : body[0] + body[1].repeat(body[2]) + body[3];
  return text.padEnd(pad ?? 0);
}

describe('the exchange of the project map', () => {
  for (const step of exchange) {
    it(`reads: ${step.note}`, () => {
      const parsed = map.parse_map_request(JSON.stringify(step.request));
      assert.equal(refused_at('request', parsed), null);
      assert.deepEqual(parsed.data, 'limit' in step.request || !['runs', 'select', 'history', 'search'].includes(step.request.op) ? step.request : { ...step.request, limit: map.MAP_PAGE_DEFAULT });
      assert.deepEqual(reply_schema(step).parse(step.reply), step.reply);
      if (step.status !== 200) assert.equal(step.status, map.MAP_REFUSALS[step.reply.code as map.MapRefusal]);
    });
  }

  it('holds every op, refusal, kind, state, relation and basis there is, but for the ones named here', () => {
    const seen = new Set<unknown>();
    JSON.stringify(exchange, (_, value: unknown) => (typeof value === 'string' ? (seen.add(value), value) : value));
    const words = [
      ...Object.keys(map.MAP_OPS),
      ...Object.keys(map.MAP_REFUSALS).filter((code) => code !== 'invalid'),
      ...map.MAP_SOURCE_KINDS,
      ...map.MAP_NODE_KINDS.filter((kind) => kind !== 'source'),
      ...map.MAP_ACTOR_KINDS,
      ...map.MAP_PROOF_KINDS,
      ...map.MAP_IDEA_STATES,
      ...Object.keys(map.MAP_IDEA_CHANGES),
      ...map.MAP_COVERAGE_STATES,
      ...map.MAP_ABSENT_STATES,
      ...map.MAP_STANDINGS,
      ...Object.keys(map.MAP_RELATIONS),
    ];
    assert.deepEqual(words.filter((word) => !seen.has(word)), ['replaces']);
  });

  it('moves an idea as its decisions say', () => {
    let decided = 0;
    let before: map.Idea | undefined;
    for (const { note, request, status, reply } of exchange) {
      const idea = status === 200 ? (reply.idea as map.Idea | undefined) : undefined;
      if (request.op === 'decide' && idea !== undefined) {
        assert.equal(before!.rev, request.if_rev, note);
        assert.equal(map.map_idea_next(before!.state, request.decision), idea.state, note);
        assert.ok(idea.rev > before!.rev, note);
        decided += 1;
      } else if (request.op === 'decide') {
        assert.ok(status === 409 || map.map_idea_next(before!.state, request.decision) === null, note);
      }
      before = idea ?? before;
    }
    assert.equal(decided, Object.keys(map.MAP_IDEA_CHANGES).length);
  });

  it('gives the same path in two projects two ids, each of its project and its locator', () => {
    const sources = exchange.flatMap(({ reply }) => [...((reply.sources ?? []) as map.SourceRef[]), ...(reply.source ? [reply.source as map.SourceRef] : [])]);
    for (const { id, project, locator } of sources) {
      assert.equal(id, `src-${createHash('sha256').update(map.map_source_key(project, locator), 'utf8').digest('hex').slice(0, 16)}`);
    }
    const files = sources.filter(({ locator }) => locator.kind === 'file' && locator.path === 'src/queue.ts');
    assert.equal(new Set(files.map(({ project }) => project)).size, 2);
    assert.equal(new Set(files.map(({ id }) => id)).size, 2);
  });
});

describe('an edge', () => {
  it('has the id that its project, its relation and its ends give it, however it is known', () => {
    const edges = exchange.flatMap(({ reply }) => (reply.edges ?? []) as map.Edge[]);
    assert.ok(edges.length > 0);
    for (const edge of edges) {
      assert.equal(edge.id, `edge-${createHash('sha256').update(map.map_edge_key(edge.project, edge), 'utf8').digest('hex').slice(0, 12)}`);
    }
  });
});

describe('what is taken and what is refused', () => {
  for (const one of accepted) it(`takes: ${one.why}`, () => assert.equal(checked(one), null));
  for (const one of refused) it(`refuses: ${one.why}`, () => assert.equal(checked(one), one.digest ? null : one.refused_at));

  for (const one of bodies.accepted) {
    it(`takes a body: ${one.why}`, () => assert.deepEqual(map.parse_map_request(body_of(one)).data, one.request));
  }
  for (const one of bodies.refused) {
    it(`refuses a body: ${one.why}`, () => assert.equal(refused_at('request', map.parse_map_request(body_of(one))), one.refused_at));
  }

  it('never quotes what it refuses', () => {
    const { request } = step_of('The operator pins an idea');
    for (const title of ['PLANTED\nPLANTED', ' PLANTED']) {
      const parsed = map.parse_map_request(JSON.stringify({ ...request, title }));
      assert.ok(!parsed.success && !parsed.error.message.includes('PLANTED'));
    }
  });
});

describe('what a reply lets a reader say', () => {
  for (const { why, reply: note, record: id, standing, gaps, can_settle } of standings) {
    it(why, () => {
      const reply = map.map_select_reply_schema.parse(step_of(note).reply);
      const record = reply.records.find((one) => one.id === id)!;
      assert.equal(record.kind === 'result' ? null : map.map_question_standing(record, reply), standing);
      assert.deepEqual(map.map_gaps(record, reply), gaps);
      assert.equal(map.map_can_settle(record), can_settle);
    });
  }

  it('requires every scoped ground of a closed question, with an unchecked answer left unknown', () => {
    const page = map.map_select_reply_schema.parse(step_of('A run: a report with no commit, a merge, a claim, and links that go round').reply);
    const [asked, , idea, , answer, report] = page.records;
    assert.ok(asked && idea && answer && report);
    page.selection.ref = report.id;
    page.next_before = null;
    const suggested = page.edges.find((edge) => edge.relation === 'settles');
    assert.ok(suggested);
    const branches = [
      { id: answer.id, status: 'settled', grounds: [answer.id] },
      { id: idea.id, status: 'unknown', grounds: [] },
    ];
    const unknown: map.MapTreeBranch = { id: asked.id, status: 'unknown', grounds: [] };
    const read = (last: map.MapTreeBranch) => map.map_tree_reply_schema.safeParse({ page, branches: [...branches, last] }).success;
    assert.ok(read(unknown));
    const exact = { ...suggested, standing: 'exact' as const, basis: 'stored_id' as const };
    page.edges = [exact, { ...exact, id: 'edge-000000000099', from_id: answer.id }];
    assert.ok(!read({ id: asked.id, status: 'settled', grounds: [report.id] }));
    assert.ok(read({ id: asked.id, status: 'settled', grounds: [report.id, answer.id] }));
    page.coverage = page.coverage.map(({ kind }) => ({ kind, state: 'covered', reason: null }));
    page.edges = [{ ...exact, from_id: 'result-000000000099' }];
    page.absent = [{ id: 'result-000000000099', state: 'elsewhere', reason: null }];
    branches[1]!.status = 'open';
    assert.ok(read(unknown));
    assert.ok(!read({ ...unknown, status: 'open' }));
  });

  it('says that a source changed only when both ends are known', () => {
    const [then, now] = ['1', '2'].map((digit) => digit.repeat(40)) as [string, string];
    assert.equal(map.map_freshness({ revision: then, latest: then }), 'same');
    assert.equal(map.map_freshness({ revision: then, latest: now }), 'changed');
    assert.equal(map.map_freshness({ revision: then, latest: null }), 'unknown');
    assert.equal(map.map_freshness({ revision: null, latest: now }), 'unknown');
  });

  it('follows a long chain, a diamond and a ring to their ends', () => {
    const id = (n: number) => `result-${String(n).padStart(12, '0')}`;
    const chain = Array.from({ length: 20_000 }, (_, n) => ({ from_id: id(n), to_id: id(n + 1) }));
    assert.equal(map.map_goes_round(chain), false);
    assert.equal(map.map_goes_round([...chain, { from_id: id(20_000), to_id: id(0) }]), true);
    const diamond = [[1, 2], [1, 3], [2, 4], [3, 4]].map(([from, to]) => ({ from_id: id(from!), to_id: id(to!) }));
    assert.equal(map.map_goes_round(diamond), false);
    assert.equal(map.map_goes_round([]), false);
  });
});
