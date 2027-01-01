import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import * as findings from '../src/findings.ts';
import { MEMORY_VALUE_MAX_BYTES, memory_rm_reply_schema, memory_set_reply_schema, memory_write_request_schema } from '../src/shared-memory.ts';
import { type Answer, type Producer, ReferenceFindings } from './reference-findings.ts';

interface Step {
  note: string;
  as?: string;
  at: number;
  submit?: unknown;
  act?: unknown;
  fix?: unknown;
  /** Why GitHub does not show that the fix of this claim has landed. Absent when it does, and when it is not asked. */
  unproven?: findings.FindingResolution;
  memory?: { op: string };
  read?: string;
  count?: string;
  status: number;
  reply: Record<string, unknown>;
}
const fixture_text = readFileSync(new URL('./fixtures/findings-exchange.json', import.meta.url), 'utf8');
const exchange = JSON.parse(fixture_text) as {
  producers: Record<string, Producer>;
  steps: Step[];
  invalid: Array<{ why: string; submit?: unknown; act?: unknown }>;
  descriptions: Array<{ unit: string; times: number; keeps: number }>;
  problems: {
    steps: Step[];
    matches: Array<{ note: string; as: string; match: unknown; status: number; reply: Record<string, unknown> }>;
    standings: Array<{ why: string; findings: Parameters<typeof findings.finding_problem>[0] } & findings.FindingProblem>;
    invalid: Array<{ why: string; act?: unknown; fix?: unknown; match?: unknown }>;
  };
  pulls: { steps: Array<{ at: number; producer: Producer; submit: unknown }>; reply: findings.FindingDetailReply };
};
const { problems } = exchange;

const { finding_submission_schema, finding_action_schema, finding_record_schema, finding_entry_schema } = findings;
const accepts = (schema: { safeParse(value: unknown): { success: boolean } }, value: unknown) => schema.safeParse(value).success;

/** The one step whose note starts with `note`. */
function step(note: string, steps = exchange.steps): Step {
  const found = steps.filter((candidate) => candidate.note.startsWith(note));
  assert.equal(found.length, 1, note);
  return found[0]!;
}

/** The published schema a step's reply is read with. */
function reply_schema({ status, submit, fix, act, memory, count, read }: Step) {
  if (status === 409) return findings.finding_conflict_reply_schema;
  if (status !== 200) return findings.finding_error_reply_schema;
  if (memory !== undefined) return memory.op === 'set' ? memory_set_reply_schema : memory_rm_reply_schema;
  if (fix !== undefined) return findings.finding_fix_claim_reply_schema;
  if (submit !== undefined) return findings.finding_submission_reply_schema;
  if (act !== undefined) return findings.finding_action_reply_schema;
  if (count !== undefined) return findings.finding_counts_reply_schema;
  return new URLSearchParams(read).has('id') ? findings.finding_detail_reply_schema : findings.finding_page_reply_schema;
}

function run(store: ReferenceFindings, { as, at, submit, fix, unproven, act, memory, count, read }: Step): Answer {
  const producer = exchange.producers[as ?? '']!;
  if (fix !== undefined) return store.claim(findings.finding_fix_claim_schema.parse(fix), producer, at, unproven);
  if (submit !== undefined) return store.submit(finding_submission_schema.parse(submit), producer, at);
  if (act !== undefined) return store.act(finding_action_schema.parse(act), at, producer);
  if (memory !== undefined) return store.memory(memory_write_request_schema.parse(memory), producer, at);
  if (count !== undefined) return store.count(findings.parse_finding_counts_query(new URLSearchParams(count)).data!);
  return store.read(findings.parse_findings_query(new URLSearchParams(read)).data!);
}

/** A reply as a bridge from before problems gives it: `steps` hold those, so replaying them proves that the wire only grew. */
function from_before_problems(reply: Record<string, unknown>): Record<string, unknown> {
  const older = ({ same_as: _head, fix: _fix, decided_at: _decided, seen_at: _seen, ...record }: Record<string, unknown>) => record;
  const { problems: _problems, ...said } = reply;
  for (const name of ['finding', 'current']) if (said[name]) said[name] = older(said[name] as Record<string, unknown>);
  if (said.findings) said.findings = (said.findings as Record<string, unknown>[]).map(older);
  return said;
}

describe('the exchange: capture, promotion, decisions, history, paging, conflicts and counts', () => {
  it('reads every reply through the published schemas, with no field they would drop', () => {
    for (const each of [...exchange.steps, ...problems.steps]) {
      const parsed = reply_schema(each).safeParse(each.reply);
      assert.ok(parsed.success, `${each.note}: ${parsed.error?.message ?? ''}`);
      assert.deepEqual(parsed.data, each.reply, each.note);
    }
  });

  it('replays on the reference store, status for status and reply for reply', () => {
    const store = new ReferenceFindings();
    for (const each of exchange.steps) {
      const got = run(store, each);
      const { error: _wording, ...expected } = each.reply;
      assert.equal(got.status, each.status, each.note);
      assert.deepEqual(from_before_problems(got.reply), expected, each.note);
    }
  });

  it('covers an agent, a promoted note and a reviewer, every decision, every entry and every state', () => {
    const records = exchange.steps.flatMap(({ reply }) => [reply.finding, ...((reply.findings as unknown[]) ?? [])]).filter(Boolean) as findings.FindingRecord[];
    assert.deepEqual(new Set(records.map((record) => (record.note === null ? record.author.kind : 'note'))), new Set(['agent', 'note', 'reviewer']));
    assert.deepEqual(new Set(records.map((record) => record.state)), new Set(findings.FINDING_STATES));
    const decided = exchange.steps.filter((each) => each.act !== undefined && each.status === 200).map((each) => (each.act as { action: string }).action);
    assert.deepEqual(new Set(decided), new Set(['promote', 'link', ...findings.FINDING_DECISIONS]));
    const entries = exchange.steps.flatMap(({ reply }) => (reply.history as findings.FindingEntry[]) ?? []);
    assert.deepEqual(new Set(entries.map((entry) => entry.kind)), new Set(['captured', 'repeated', 'linked', 'decided']));
    const conflicts = exchange.steps.filter((each) => each.status === 409).map((each) => each.reply.code);
    assert.deepEqual(new Set(conflicts), new Set(['stale_rev', 'stale_note', 'submission_conflict']));
  });

  it('gives a retry the receipt of the first send, and another producer its own finding', () => {
    assert.deepEqual(step('A never saw the reply').reply, { ...step('A reports the lost label').reply, replayed: true });
    assert.deepEqual(step('B sends its repeat again').reply, { ...step('B sees the same bug').reply, replayed: true });
    assert.notEqual(step('B uses the same submission id').reply.id, step('A reports the lost label').reply.id);
  });

  it('keeps the promoted words and their author after the note is overwritten', () => {
    const { finding } = step('The promotion is sent again').reply as unknown as findings.FindingActionReply;
    assert.equal(finding.description, 'the board list flickers when it is sorted');
    assert.deepEqual(finding.author, exchange.producers['rs-dev-a']!.observer);
    assert.deepEqual([finding.impact, finding.evidence, finding.next_check], [null, [], null]);
  });
});

describe('the exchange: problems, fix claims, whole decisions, what comes back and matches', () => {
  const problem_step = (note: string) => step(note, problems.steps);
  const counted = (note: string) => (problem_step(note).reply as findings.FindingCounts).problems;
  const finding_of = (note: string) => (problem_step(note).reply as unknown as findings.FindingActionReply).finding;

  it('replays on the reference store, the new fields included, and then answers the matches', () => {
    const store = new ReferenceFindings();
    for (const each of problems.steps) {
      const got = run(store, each);
      const { error: _wording, ...expected } = each.reply;
      assert.equal(got.status, each.status, each.note);
      assert.deepEqual(got.reply, expected, each.note);
    }
    for (const { note, as, match, status, reply } of problems.matches) {
      assert.deepEqual(findings.finding_match_reply_schema.parse(reply), reply, note);
      assert.deepEqual(store.match(findings.finding_match_request_schema.parse(match), exchange.producers[as]!), { status, reply }, note);
    }
  });

  it('covers every new act, entry and refusal', () => {
    const replies = problems.steps.map((each) => each.reply);
    const codes = new Set(replies.map((reply) => reply.code).filter(Boolean));
    assert.deepEqual(
      codes,
      new Set(['group_cycle', 'not_grouped', 'stale_group', 'stale_rev', 'bad_transition', 'not_operator', 'no_writer', 'submission_conflict', 'unknown_finding']),
    );
    const kinds = new Set(replies.flatMap((reply) => (reply.history as findings.FindingEntry[]) ?? []).map((entry) => entry.kind));
    for (const kind of ['linked', 'ungrouped', 'claimed', 'decided'] as const) assert.ok(kinds.has(kind), kind);
    const refused = problems.steps.filter((each) => each.reply.code === 'not_operator').map((each) => (each.act as { action: string }).action);
    assert.deepEqual(refused, ['link', 'ungroup', 'resolve']);
  });

  it('groups under the head, and never under a member', () => {
    assert.equal(finding_of('A link to a grouped finding').same_as, 'f-000000000001');
    const { findings: all } = problem_step('It brought its member along').reply as unknown as findings.FindingPageReply;
    const heads = new Set(all.map((finding) => finding.same_as));
    assert.deepEqual(heads, new Set(['f-000000000001', null]));
    assert.equal((problem_step('Its member left with it').reply as unknown as findings.FindingDetailReply).finding?.same_as, 'f-000000000004');
  });

  it('decides about a problem whole, once every member was seen', () => {
    const stale = problem_step('Another tab resolves the problem without the member added since').reply as { current: findings.FindingRecord[] };
    assert.equal(stale.current.length, 4);
    assert.ok(stale.current.every((finding) => finding.state === 'open'));
    const { finding, members } = problem_step('With every member at its rev').reply as unknown as findings.FindingActionReply;
    assert.deepEqual([finding, ...members!].map((each) => each.state), Array(4).fill('resolved'));
    const mixed = problem_step('The whole is resolved: the dismissed member').reply as unknown as findings.FindingActionReply;
    assert.deepEqual(mixed.members!.map((each) => [each.state, each.rev]), [['resolved', 6], ['dismissed', 5], ['resolved', 6]]);
  });

  it('keeps a claim apart from a decision: it waits, it is receipted once, and it moves no state', () => {
    assert.deepEqual(problem_step('B never saw the reply').reply, { ...problem_step('B claims a fix').reply, replayed: true });
    assert.equal(problem_step('The same claim id with another pull request').reply.id, 'f-000000000002');
    assert.deepEqual(counted('Two problems wait with a fix'), { open: 0, fix_waits: 2, came_back: 0 });
    assert.deepEqual(counted('Reopened, it is open again'), { open: 1, fix_waits: 1, came_back: 0 });
  });

  it('resolves what a session proves only once it has landed, in its name, and never against the operator', () => {
    const came_of = (note: string) => (problem_step(note).reply as unknown as findings.FindingFixClaimReply).resolution;
    assert.equal(came_of('A says that a fix has landed, and it has not'), 'not_landed');
    assert.equal(came_of('Landed, the same claim resolves'), 'resolved');
    assert.equal(came_of('Reopened, a session resolves nothing'), 'decided');
    assert.equal(came_of('Nor does another one'), 'decided');
    assert.equal(came_of('The third bug came back, and no session resolves it'), 'came_back');
    const { finding, history } = problem_step('Its history names the session').reply as unknown as findings.FindingDetailReply;
    const [newest] = history;
    assert.ok(newest?.kind === 'decided' && newest.actor.kind === 'agent' && newest.reason === 'The clock reads the zone of the page');
    assert.equal(finding?.decided_by, 'agent');
    assert.equal(finding_of('The operator reopens it').decided_by, undefined);
  });

  it('says that a resolved problem came back, by a repeat and by a new report, until it is decided again', () => {
    assert.equal(problem_step('B meets the resolved bug again').status, 200);
    assert.equal(counted('It came back')?.came_back, 1);
    const { findings: resolved } = problem_step('The page says so').reply as unknown as findings.FindingPageReply;
    const head = resolved.find((finding) => finding.same_as === null)!;
    assert.ok(head.state === 'resolved' && head.seen_at! > head.decided_at!);
    assert.equal(finding_of('Grouped under the resolved head').state, 'open');
    assert.equal(counted('A report made after the resolve')?.came_back, 1);
    assert.equal(counted('No problem has come back now')?.came_back, 0);
  });
});

describe('where a problem stands', () => {
  it('says one word for each, in the order the operator reviews them, and the newest fix of any of its findings', () => {
    for (const { why, findings: said, ...expected } of problems.standings) assert.deepEqual(findings.finding_problem(said), expected, why);
    assert.deepEqual(new Set(problems.standings.map(({ standing }) => standing)), new Set(findings.FINDING_STANDINGS));
  });

  it('takes a resolve whose time an older bridge does not say as newer than everything', () => {
    assert.equal(findings.finding_problem([{ state: 'resolved', created_at: 1 }]).standing, 'resolved');
  });
});

describe('a request says what was seen, never who saw it or what was decided', () => {
  it('refuses every invalid request of the fixture', () => {
    for (const { why, submit, act } of exchange.invalid) {
      assert.equal(submit !== undefined ? accepts(finding_submission_schema, submit) : accepts(finding_action_schema, act), false, why);
    }
    for (const { why, act, fix, match } of problems.invalid) {
      const [schema, body] =
        act !== undefined ? [finding_action_schema, act] : fix !== undefined ? [findings.finding_fix_claim_schema, fix] : [findings.finding_match_request_schema, match];
      assert.equal(accepts(schema, body), false, why);
    }
  });

  it('takes a group decision about a full problem, and none larger, in the body it may send', () => {
    const decide = (count: number) => ({
      action: 'resolve',
      id: 'f-ffffffffffff',
      if_rev: findings.FINDING_HISTORY_MAX,
      reason: '\u0001'.repeat(findings.FINDING_NOTE_MAX_BYTES),
      group: true,
      members: Array.from({ length: count }, (_, i) => ({ id: `f-${String(i).padStart(12, '0')}`, if_rev: findings.FINDING_HISTORY_MAX })),
    });
    const full = decide(findings.FINDING_GROUP_MAX - 1);
    assert.ok(accepts(finding_action_schema, full));
    assert.ok(JSON.stringify(full).length < findings.FINDING_BODY_MAX_BYTES);
    assert.equal(accepts(finding_action_schema, decide(findings.FINDING_GROUP_MAX)), false);
    assert.ok(accepts(finding_action_schema, { ...full, members: [] }), 'a problem of one');
  });

  it('refuses any field a record has and a submission does not', () => {
    const submission = step('A reports the lost label').submit as findings.FindingSubmission;
    const { finding } = step('The lost label with its whole history').reply as { finding: findings.FindingRecord };
    for (const [name, value] of Object.entries(finding)) {
      if (!(name in submission)) assert.equal(accepts(finding_submission_schema, { ...submission, [name]: value }), false, name);
    }
  });

  it('takes the links people paste', () => {
    for (const link of ['https://example.com', 'https://example.com/', 'https://example.com:8443/a_b/c-d?q=1&r=[2]#L10-L20', 'https://a.example.com/~x/(y)/%20;z=@v1,*!$+']) {
      assert.ok(accepts(findings.finding_link_schema, link), link);
    }
    assert.equal(accepts(findings.finding_link_schema, `https://example.com/${'x'.repeat(findings.FINDING_LINK_MAX)}`), false);
  });

  it('takes a commit, a digest or a link as the evidence of a fix', () => {
    const link = (ref: string) => ({ action: 'link', id: 'f-000000000001', if_rev: 1, link: { kind: 'fix', ref } });
    for (const ref of ['a'.repeat(40), `sha256:${'b'.repeat(64)}`, 'https://example.com/changes/12']) assert.ok(accepts(finding_action_schema, link(ref)), ref);
    for (const ref of ['main', 'a'.repeat(39), 'changes/12']) assert.equal(accepts(finding_action_schema, link(ref)), false, ref);
  });
});

describe('text is bounded in bytes', () => {
  const base = { submission_id: 'sub-bounds-01', description: 'd', impact: 'i', evidence: [{ text: 'e' }], next_check: 'n' };
  const caps: Array<[string, number, (text: string) => unknown]> = [
    ['description', findings.FINDING_DESCRIPTION_MAX_BYTES, (text) => ({ ...base, description: text })],
    ['impact', findings.FINDING_NOTE_MAX_BYTES, (text) => ({ ...base, impact: text })],
    ['next_check', findings.FINDING_NOTE_MAX_BYTES, (text) => ({ ...base, next_check: text })],
    ['evidence', findings.FINDING_EVIDENCE_MAX_BYTES, (text) => ({ ...base, evidence: [{ text }] })],
  ];

  it('takes each field at its cap and refuses it one byte past, counting bytes and not characters', () => {
    for (const [name, cap, body] of caps) {
      assert.ok(accepts(finding_submission_schema, body('x'.repeat(cap))), name);
      assert.equal(accepts(finding_submission_schema, body('x'.repeat(cap + 1))), false, name);
      assert.ok(accepts(finding_submission_schema, body('é'.repeat(cap / 2))), name);
      assert.equal(accepts(finding_submission_schema, body(`${'é'.repeat(cap / 2)}x`)), false, name);
    }
    const reason = (text: string) => ({ action: 'defer', id: 'f-000000000001', if_rev: 1, reason: text });
    assert.ok(accepts(finding_action_schema, reason('x'.repeat(findings.FINDING_NOTE_MAX_BYTES))));
    assert.equal(accepts(finding_action_schema, reason('x'.repeat(findings.FINDING_NOTE_MAX_BYTES + 1))), false);
  });

  it('caps the items and the whole, and leaves the body room for the largest whole', () => {
    const items = (count: number, size: number) => ({ ...base, evidence: Array.from({ length: count }, () => ({ text: 'x'.repeat(size) })) });
    assert.ok(accepts(finding_submission_schema, items(findings.FINDING_EVIDENCE_MAX, 1000)));
    assert.equal(accepts(finding_submission_schema, items(findings.FINDING_EVIDENCE_MAX + 1, 1)), false, 'one item too many');
    assert.equal(accepts(finding_submission_schema, items(4, findings.FINDING_EVIDENCE_MAX_BYTES)), false, 'each item fits, the whole does not');
    assert.ok(2 * findings.FINDING_SUBMISSION_MAX_BYTES < findings.FINDING_BODY_MAX_BYTES);
    assert.ok(2 * (findings.FINDING_REPEATS_MAX + findings.FINDING_CLAIMS_MAX) < findings.FINDING_HISTORY_MAX);
    assert.ok(findings.FINDING_STORE_DECISION_BYTES < findings.FINDING_STORE_MAX_BYTES);
  });

  it('refuses text that is not Unicode, and keeps markup and control characters as text', () => {
    assert.equal(accepts(finding_submission_schema, { ...base, description: 'a\ud800b' }), false);
    assert.ok(accepts(finding_submission_schema, { ...base, description: '<img src=x onerror=alert(1)> \u001b[31m 🙂' }));
  });

  it('cuts a promoted note to whole characters, and refuses what is not a note', () => {
    for (const { unit, times, keeps } of exchange.descriptions) {
      assert.equal(findings.finding_note_description(unit.repeat(times)), unit.repeat(keeps), `${unit} × ${times}`);
    }
    assert.equal(findings.finding_note_description('\n  two\nlines '), 'two\nlines ');
    for (const value of ['', ' \n', 'a\udc00', 3, null, ['a'], { text: 'a' }]) assert.equal(findings.finding_note_description(value), null, JSON.stringify(value));
  });
});

describe('a record holds together', () => {
  const agent = (step('The lost label with its whole history').reply as { finding: findings.FindingRecord }).finding;
  const [review, promoted] = (step('The newest two findings').reply as unknown as findings.FindingPageReply).findings as [findings.FindingRecord, findings.FindingRecord];

  it('drops what a newer bridge adds', () => {
    assert.deepEqual(finding_record_schema.parse({ ...agent, priority: 1 }), agent);
  });

  it('refuses a finding from nowhere, from both origins, or with an observer out of place', () => {
    const bad: Array<[string, unknown]> = [
      ['no origin', { ...agent, submission_id: null }],
      ['two origins', { ...agent, note: promoted.note }],
      ['a submission without impact', { ...agent, impact: null }],
      ['an agent in another session', { ...agent, source: exchange.producers['rs-dev-b']!.place.source }],
      ['an audit of no revision', { ...review, revision: null }],
      ['an operator as the author', { ...agent, author: { kind: 'operator' } }],
      ['a note from a private or other key', { ...promoted, note: { ...promoted.note, key: 'notes/a' } }],
    ];
    for (const [why, record] of bad) assert.equal(accepts(finding_record_schema, record), false, why);
  });

  it('keeps the pull request that each audit read beside its finding and its repeat', () => {
    const { steps, reply } = exchange.pulls;
    const store = new ReferenceFindings();
    for (const { at, producer, submit } of steps) assert.equal(store.submit(finding_submission_schema.parse(submit), producer, at).status, 200);
    assert.deepEqual(store.read(findings.parse_findings_query(new URLSearchParams({ id: reply.finding!.id })).data!).reply, reply);
    assert.deepEqual(findings.finding_detail_reply_schema.parse(reply), reply);
    const [repeat] = reply.history;
    assert.ok(repeat?.kind === 'repeated' && repeat.pull !== reply.finding!.pull, 'each has its own');
  });

  it('takes a pull request from an audit alone, as a link or as none', () => {
    const { pull, ...without } = exchange.pulls.reply.finding!;
    assert.ok(typeof pull === 'string');
    for (const none of [without, { ...without, pull: null }]) assert.ok(accepts(finding_record_schema, none));
    for (const wrong of ['http://github.com/sample-org/recipe-box/pull/690', 'pr-690', 690, '']) assert.equal(accepts(finding_record_schema, { ...without, pull: wrong }), false, String(wrong));
    assert.ok(accepts(finding_record_schema, { ...agent, pull: null }));
    assert.equal(accepts(finding_record_schema, { ...agent, pull }), false, 'an agent works in its session, and reads no pull request');
  });

  it('refuses a finding under itself, and one that left Open with no decision', () => {
    const known = { ...agent, same_as: null, fix: null, decided_at: agent.updated_at, seen_at: agent.created_at };
    assert.ok(accepts(finding_record_schema, known));
    assert.equal(accepts(finding_record_schema, { ...known, same_as: agent.id }), false);
    assert.equal(accepts(finding_record_schema, { ...known, state: 'resolved', decided_at: null }), false);
  });

  it('holds a promoted note whole, past what its description keeps', () => {
    const text = 'x'.repeat(MEMORY_VALUE_MAX_BYTES - 2);
    const record = { ...promoted, note: { ...promoted.note, text }, description: findings.finding_note_description(text) };
    assert.ok(accepts(finding_record_schema, record));
  });

  it('allows exactly the transitions of the table, and Reopen always returns to Open', () => {
    const allowed = findings.FINDING_STATES.flatMap((state) =>
      findings.FINDING_DECISIONS.filter((decision) => findings.finding_next_state(state, decision) !== null).map((decision) => `${state} ${decision}`),
    );
    assert.deepEqual(allowed, [
      'open defer', 'open resolve', 'open dismiss',
      'deferred resolve', 'deferred dismiss', 'deferred reopen',
      'resolved reopen',
      'dismissed reopen',
    ]);
    assert.equal(findings.FINDING_TRANSITIONS.reopen.to, 'open');
  });

  it('refuses a history entry that decides nothing, or that an agent decided', () => {
    const decided = { kind: 'decided', rev: 2, at: 1, actor: { kind: 'operator' }, decision: 'defer', from: 'open', to: 'deferred', reason: 'r' };
    assert.ok(accepts(finding_entry_schema, decided));
    for (const change of [{ to: 'open' }, { from: 'resolved' }, { rev: 1 }, { reason: undefined }, { actor: agent.author }]) {
      assert.equal(accepts(finding_entry_schema, { ...decided, ...change }), false, JSON.stringify(change));
    }
    assert.equal(accepts(finding_entry_schema, { kind: 'captured', rev: 2, at: 1, actor: agent.author }), false, 'a second start');
  });
});

describe('reads', () => {
  it('counts without a word of any finding', () => {
    for (const { reply } of exchange.steps.filter((each) => each.count !== undefined)) {
      assert.deepEqual(Object.keys(reply), [...findings.FINDING_STATES]);
      assert.ok(Object.values(reply).every(Number.isInteger));
      for (const leak of [{ findings: [] }, { newest: 'f-000000000001' }, { lineage: 'x' }]) {
        assert.equal(accepts(findings.finding_counts_reply_schema, { ...reply, ...leak }), false, JSON.stringify(leak));
      }
      const { deferred: _deferred, ...partial } = reply;
      assert.equal(accepts(findings.finding_counts_reply_schema, partial), false, 'a missing count is unknown, never zero');
    }
  });

  it('refuses any other word beside the numbers of the problems', () => {
    const { reply } = problems.steps.find((each) => each.count !== undefined)!;
    assert.deepEqual(Object.keys(reply), [...findings.FINDING_STATES, 'problems']);
    for (const leak of [{ newest: 'f-000000000001' }, { open: undefined }]) {
      assert.equal(accepts(findings.finding_counts_reply_schema, { ...reply, problems: { ...(reply.problems as object), ...leak } }), false, JSON.stringify(leak));
    }
  });

  it('refuses matches past the cap, out of order, or of one problem twice', () => {
    const match = (n: number, strength: string) => ({ id: `f-00000000000${n}`, description: 'd', state: 'resolved', fix: null, strength });
    const takes = (...matches: unknown[]) => accepts(findings.finding_match_reply_schema, { matches });
    assert.ok(takes(match(1, 'strong'), match(2, 'strong'), match(3, 'weak'), match(4, 'weak'), match(5, 'weak')));
    assert.equal(takes(...[1, 2, 3, 4, 5, 6].map((n) => match(n, 'weak'))), false);
    assert.equal(takes(match(1, 'weak'), match(2, 'strong')), false);
    assert.equal(takes(match(1, 'strong'), match(1, 'weak')), false);
  });

  it('reads a page or a finding from its query string, and builds the same one back', () => {
    const lineage = exchange.producers['rs-dev-a']!.place.source.lineage;
    for (const request of [{ id: 'f-000000000001' }, { id: 'f-000000000001', before: 3 }, { state: 'deferred', lineage, limit: 5, before: 40 }] as const) {
      const query = findings.findings_query(request);
      assert.deepEqual(findings.parse_findings_query(new URLSearchParams(query)).data, request, query);
    }
    assert.deepEqual(findings.parse_findings_query(new URLSearchParams('')).data, { limit: findings.FINDINGS_PAGE_DEFAULT });
    assert.deepEqual(findings.parse_finding_counts_query(new URLSearchParams(findings.findings_query({ lineage }))).data, { lineage });
    assert.equal(findings.findings_query({ lineage: undefined }), '');
  });

  it('refuses a query that is neither, or that names a parameter twice', () => {
    for (const query of [
      'id=f-1',
      'id=f-000000000001&limit=5',
      'id=f-000000000001&state=open',
      'state=closed',
      'state=open&state=deferred',
      'lineage=rs-dev-a',
      'limit=0',
      `limit=${findings.FINDINGS_PAGE_MAX + 1}`,
      'before=0',
      'before=1e2',
      'text=label',
    ]) {
      assert.equal(findings.parse_findings_query(new URLSearchParams(query)).success, false, query);
    }
    for (const query of ['state=open', 'lineage=', 'limit=5']) assert.equal(findings.parse_finding_counts_query(new URLSearchParams(query)).success, false, query);
  });

  it('refuses a page or a history out of order, or a cursor that is not its last item', () => {
    const page = step('The newest two findings').reply as unknown as findings.FindingPageReply;
    const detail = step('The lost label with its whole history').reply as unknown as findings.FindingDetailReply;
    assert.equal(accepts(findings.finding_page_reply_schema, { ...page, findings: [...page.findings].reverse() }), false);
    assert.equal(accepts(findings.finding_page_reply_schema, { ...page, next_before: 4 }), false);
    assert.equal(accepts(findings.finding_page_reply_schema, { findings: [], next_before: 4 }), false);
    assert.equal(accepts(findings.finding_detail_reply_schema, { ...detail, history: [...detail.history].reverse() }), false);
    assert.equal(accepts(findings.finding_detail_reply_schema, { ...detail, finding: { ...detail.finding, rev: 5 } }), false, 'an entry past its finding');
    assert.equal(accepts(findings.finding_detail_reply_schema, { ...detail, finding: null }), false, 'a history of nothing');
  });
});

describe("one session's progress, beside one finding or a page of that session's", () => {
  const replies = [
    [findings.finding_detail_reply_schema, step('The lost label with its whole history').reply],
    [findings.finding_page_reply_schema, step('A page of one session').reply],
  ] as const;
  const progress = { done: 4, total: 4, current: null, title: 'Ship the import' };

  it('is kept as sent, and unknown when null or left out', () => {
    for (const [schema, said] of replies) {
      for (const reply of [{ ...said, progress }, { ...said, progress: null }, said]) assert.deepEqual(schema.parse(reply), reply);
    }
  });

  it('is a count of something, never a zero that stands for unknown', () => {
    for (const [schema, said] of replies) {
      for (const bad of [{ ...progress, total: 0 }, { ...progress, done: -1 }, { done: 4 }, '4/4', 0]) {
        assert.equal(accepts(schema, { ...said, progress: bad }), false);
      }
    }
  });

  it('is never in the counts', () => {
    const counts = { open: 2, deferred: 0, resolved: 0, dismissed: 0 };
    assert.ok(accepts(findings.finding_counts_reply_schema, counts));
    for (const said of [progress, null]) assert.equal(accepts(findings.finding_counts_reply_schema, { ...counts, progress: said }), false);
  });
});

describe('refusals', () => {
  it('bounds the message, reads one without a code, and never quotes the text it refused', () => {
    const { finding_error_reply_schema, FINDING_ERROR_MAX } = findings;
    assert.ok(accepts(finding_error_reply_schema, { error: 'x'.repeat(FINDING_ERROR_MAX) }));
    assert.equal(accepts(finding_error_reply_schema, { error: 'x'.repeat(FINDING_ERROR_MAX + 1) }), false);
    assert.equal(accepts(finding_error_reply_schema, { ok: false, code: 'nope', error: 'x' }), false);
    for (const { submit, reply } of exchange.steps.filter((each) => each.submit !== undefined && each.status !== 200)) {
      assert.ok(!JSON.stringify(reply).includes((submit as findings.FindingSubmission).description));
    }
  });

  it('answers a stale group with the whole problem, its head first', () => {
    const { reply } = problems.steps.find((each) => each.reply.code === 'stale_group')!;
    const [head, ...members] = reply.current as findings.FindingRecord[];
    const takes = (current: unknown[]) => accepts(findings.finding_conflict_reply_schema, { ...reply, current });
    assert.ok(takes([head, ...members]) && takes([head]));
    for (const current of [[], members, [...members, head]]) assert.equal(takes(current), false);
  });

  it('leaves 404 to a bridge from before the route', () => {
    assert.ok(!Object.values(findings.FINDING_REFUSALS).includes(404 as never));
  });
});
