import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';

import {
  MEMORY_BODY_MAX_BYTES,
  MEMORY_BROWSER_MAX_RECORDS,
  MEMORY_EMPTY_PAGES,
  MEMORY_KEY_MAX,
  MEMORY_LIST_DEFAULT,
  MEMORY_LIST_MAX,
  MEMORY_PAGE_SIZE,
  MEMORY_REFUSALS,
  MEMORY_VALUE_MAX_BYTES,
  MEMORY_VALUE_MAX_DEPTH,
  type MemoryAuthor,
  type MemoryListReply,
  type MemoryReadRequest,
  type MemoryRecord,
  type MemoryWriteRequest,
  memory_can_page_more,
  memory_conflict_reply_schema,
  memory_error_reply_schema,
  memory_get_reply_schema,
  memory_key_schema,
  memory_list_reply_schema,
  memory_page_merge,
  memory_prefix_schema,
  memory_query,
  memory_record_schema,
  memory_rm_reply_schema,
  memory_set_reply_schema,
  memory_value_bytes,
  memory_value_issue,
  memory_write_request_schema,
  parse_memory_query,
} from '../src/shared-memory.ts';

// ── The two-agent exchange ────────────────────────────────────────────────────────────────────────────────────

interface ExchangeStep {
  note: string;
  pane: string;
  post?: unknown;
  get?: string;
  status: number;
  reply: Record<string, unknown>;
}
const exchange = JSON.parse(readFileSync(new URL('./fixtures/shared-memory-exchange.json', import.meta.url), 'utf8')) as {
  authors: Record<string, MemoryAuthor>;
  steps: ExchangeStep[];
};

/** The reply schema a step's status and request select. */
function reply_schema(step: ExchangeStep) {
  if (step.status === MEMORY_REFUSALS.stale_rev) return memory_conflict_reply_schema;
  if (step.status !== 200) return memory_error_reply_schema;
  if (step.get !== undefined) return new URLSearchParams(step.get).has('key') ? memory_get_reply_schema : memory_list_reply_schema;
  return (step.post as { op: string }).op === 'set' ? memory_set_reply_schema : memory_rm_reply_schema;
}

/**
 * The contract's semantics in the fewest lines: one scope map, one counter that never goes back, compare-and-set on
 * both writes, newest-first keyset paging. Replaying the fixture through it proves the fixture says what the header of
 * shared-memory.ts says, so a store that replays it too agrees with both.
 */
class ReferenceStore {
  private readonly records = new Map<string, MemoryRecord>();
  private counter = 0;

  write(request: MemoryWriteRequest, author: MemoryAuthor, at: number): { status: number; reply: unknown } {
    const id = `${request.scope}\u0000${request.key}`;
    const held = this.records.get(id) ?? null;
    if ((held?.rev ?? 0) !== request.if_rev) return { status: 409, reply: { ok: false, code: 'stale_rev', current: held } };
    if (request.op === 'rm') {
      this.records.delete(id);
      return { status: 200, reply: { ok: true, scope: request.scope, key: request.key, removed_rev: request.if_rev } };
    }
    const record = { scope: request.scope, key: request.key, value: request.value, rev: ++this.counter, author, updated_at: at };
    this.records.set(id, record);
    return { status: 200, reply: { ok: true, record } };
  }

  read(request: MemoryReadRequest): { status: number; reply: unknown } {
    if ('key' in request) return { status: 200, reply: { record: this.records.get(`${request.scope}\u0000${request.key}`) ?? null } };
    const matching = [...this.records.values()]
      .filter((r) => r.scope === request.scope && r.key.startsWith(request.prefix) && (request.before === undefined || r.rev < request.before))
      .sort((a, b) => b.rev - a.rev);
    const records = matching.slice(0, request.limit);
    return { status: 200, reply: { records, next_before: matching.length > request.limit ? records.at(-1)!.rev : null } };
  }
}

/** A reply without what the store words or clocks for itself. */
function comparable(reply: unknown): unknown {
  return JSON.parse(JSON.stringify(reply, (key, value: unknown) => (key === 'error' || key === 'updated_at' ? undefined : value)));
}

describe('the two-agent exchange: create, race, update, stale delete, recreate, list', () => {
  it('parses every request and every reply through the published schemas', () => {
    assert.ok(exchange.steps.length >= 10);
    for (const step of exchange.steps) {
      if (step.post !== undefined) assert.ok(memory_write_request_schema.safeParse(step.post).success, step.note);
      if (step.get !== undefined) assert.ok(parse_memory_query(new URLSearchParams(step.get)).success, step.note);
      const parsed = reply_schema(step).safeParse(step.reply);
      assert.ok(parsed.success, `${step.note}: ${parsed.error?.message ?? ''}`);
    }
  });

  it('holds every kind the step promises: create/create, update, stale delete, stale write on a deleted key, recreate', () => {
    const conflicts = exchange.steps.filter((step) => step.status === 409).map((step) => (step.post as { op: string; if_rev: number }));
    assert.ok(conflicts.some((post) => post.op === 'set' && post.if_rev === 0), 'a lost create');
    assert.ok(conflicts.some((post) => post.op === 'rm'), 'a stale delete');
    assert.ok(exchange.steps.some((step) => step.status === 409 && step.reply.current === null), 'a write on a deleted key');
    assert.deepEqual(Object.keys(exchange.authors).sort(), ['rs-dev-a', 'rs-dev-b']);
  });

  it('replays on the reference store, status for status and reply for reply', () => {
    const store = new ReferenceStore();
    for (const step of exchange.steps) {
      const author = exchange.authors[step.pane]!;
      const at = Number((step.reply.record as MemoryRecord | undefined)?.updated_at ?? 0);
      const got =
        step.post !== undefined
          ? store.write(memory_write_request_schema.parse(step.post), author, at)
          : store.read(parse_memory_query(new URLSearchParams(step.get)).data!);
      assert.equal(got.status, step.status, step.note);
      assert.deepEqual(comparable(got.reply), comparable(step.reply), step.note);
    }
  });

  it('gives a recreated key a rev past every rev it had, so the old revs stay stale', () => {
    const revs = exchange.steps
      .filter((step) => step.status === 200 && step.post !== undefined && (step.post as { op: string; key: string }).op === 'set')
      .map((step) => step.reply.record as MemoryRecord)
      .filter((written) => written.key === 'notes/build-cache')
      .map((written) => written.rev);
    assert.ok(revs.length >= 3, 'a create, an update and a recreation');
    for (let i = 1; i < revs.length; i++) assert.ok(revs[i]! > revs[i - 1]!, `rev ${revs[i]} after ${revs[i - 1]}`);
  });
});

// ── Requests ──────────────────────────────────────────────────────────────────────────────────────────────────

const set = { op: 'set', scope: 'rack', key: 'observations/x1', if_rev: 0, value: { a: 1 } };
const rm = { op: 'rm', scope: 'run', key: 'notes/a', if_rev: 4 };

describe('a write names the revision it read', () => {
  it('accepts a create, an update and a delete', () => {
    assert.ok(memory_write_request_schema.safeParse(set).success);
    assert.ok(memory_write_request_schema.safeParse({ ...set, scope: 'session', if_rev: 9, value: null }).success);
    assert.ok(memory_write_request_schema.safeParse(rm).success);
  });

  it('refuses a missing revision on both mutations', () => {
    const { if_rev: _set, ...set_without } = set;
    const { if_rev: _rm, ...rm_without } = rm;
    assert.equal(memory_write_request_schema.safeParse(set_without).success, false);
    assert.equal(memory_write_request_schema.safeParse(rm_without).success, false);
  });

  it('refuses a negative, fractional, textual or unsafe revision', () => {
    for (const if_rev of [-1, -0.5, 1.5, '1', null, Number.MAX_SAFE_INTEGER + 1, Number.NaN]) {
      assert.equal(memory_write_request_schema.safeParse({ ...set, if_rev }).success, false, `set ${String(if_rev)}`);
      assert.equal(memory_write_request_schema.safeParse({ ...rm, if_rev }).success, false, `rm ${String(if_rev)}`);
    }
  });

  it('keeps zero for creation: a delete from rev 0 is refused', () => {
    assert.equal(memory_write_request_schema.safeParse({ ...rm, if_rev: 0 }).success, false);
  });

  it('refuses an unknown scope and an unknown op', () => {
    for (const scope of ['global', 'mission', 'Rack', '', undefined]) {
      assert.equal(memory_write_request_schema.safeParse({ ...set, scope }).success, false, String(scope));
      assert.equal(parse_memory_query(new URLSearchParams({ scope: String(scope), key: 'a' })).success, false, String(scope));
    }
    assert.equal(memory_write_request_schema.safeParse({ ...set, op: 'put' }).success, false);
  });

  it('refuses a scope id or an author: the bridge resolves both from the pane', () => {
    assert.equal(memory_write_request_schema.safeParse({ ...set, scope_id: 'r1' }).success, false);
    assert.equal(memory_write_request_schema.safeParse({ ...set, author: exchange.authors['rs-dev-a'] }).success, false);
    assert.equal(memory_write_request_schema.safeParse({ ...rm, value: 1 }).success, false);
  });
});

describe('keys and prefixes are shell-safe paths', () => {
  it('accepts slash-joined segments', () => {
    for (const key of ['a', 'observations/k3f9q2', 'notes/build-cache', 'v1.2_x/y-z', 'A'.repeat(MEMORY_KEY_MAX)]) {
      assert.ok(memory_key_schema.safeParse(key).success, key);
    }
  });

  it('refuses a flag, a dot segment, an empty segment, a space, shell text and an overlong key', () => {
    for (const key of ['', '-rf', 'a/-x', '.', '..', 'a/../b', '/a', 'a/', 'a//b', 'a b', '$(x)', 'a;b', 'ä', 'A'.repeat(MEMORY_KEY_MAX + 1)]) {
      assert.equal(memory_key_schema.safeParse(key).success, false, key);
    }
  });

  it('takes a prefix that is the start of a key, trailing slash included', () => {
    for (const prefix of ['', 'obs', 'observations/', 'observations/k3']) assert.ok(memory_prefix_schema.safeParse(prefix).success, prefix);
    for (const prefix of ['/', '-', 'a//', '%', 'a_%']) assert.equal(memory_prefix_schema.safeParse(prefix).success, false, prefix);
  });
});

describe('a value is bounded JSON', () => {
  it('accepts every JSON shape', () => {
    for (const value of [null, true, 0, -1.5, '', 'text', [], {}, [1, 'a', null, { b: [false] }]]) {
      assert.equal(memory_value_issue(value), null, JSON.stringify(value));
    }
    assert.equal(memory_value_issue(Object.create(null) as object), null);
  });

  it('refuses what JSON cannot carry', () => {
    for (const value of [undefined, Number.NaN, Number.POSITIVE_INFINITY, () => 1, 1n, Symbol('s'), new Date(0), new Map(), [undefined], { a: Number.NaN }]) {
      assert.notEqual(memory_value_issue(value), null, String(value));
    }
  });

  it('caps nesting before anything serializes it', () => {
    let deep: unknown = 0;
    for (let i = 0; i < MEMORY_VALUE_MAX_DEPTH; i++) deep = [deep];
    assert.equal(memory_value_issue(deep), null);
    assert.match(memory_value_issue([deep]) ?? '', /nests/);
    let hostile: unknown = 0;
    for (let i = 0; i < 100_000; i++) hostile = { a: hostile };
    assert.match(memory_value_issue(hostile) ?? '', /nests/);
  });

  it('caps the compact UTF-8 bytes, exactly at the bound', () => {
    const fits = 'x'.repeat(MEMORY_VALUE_MAX_BYTES - 2);
    assert.equal(memory_value_bytes(fits), MEMORY_VALUE_MAX_BYTES);
    assert.equal(memory_value_issue(fits), null);
    assert.match(memory_value_issue(`${fits}x`) ?? '', /bytes/);
    assert.match(memory_value_issue('é'.repeat(MEMORY_VALUE_MAX_BYTES / 2)) ?? '', /bytes/, 'counts bytes, not characters');
  });

  it('leaves a body room for the largest value and its envelope', () => {
    const body = JSON.stringify({ ...set, key: 'k'.repeat(MEMORY_KEY_MAX), if_rev: Number.MAX_SAFE_INTEGER, value: 'x'.repeat(MEMORY_VALUE_MAX_BYTES - 2) });
    assert.ok(Buffer.byteLength(body) <= MEMORY_BODY_MAX_BYTES);
  });
});

describe('a read is a get or a list, from its query string', () => {
  it('reads a get and a list, with the list defaults', () => {
    assert.deepEqual(parse_memory_query(new URLSearchParams('scope=rack&key=a%2Fb')).data, { scope: 'rack', key: 'a/b' });
    assert.deepEqual(parse_memory_query(new URLSearchParams('scope=run')).data, { scope: 'run', prefix: '', limit: MEMORY_LIST_DEFAULT });
    assert.deepEqual(parse_memory_query(new URLSearchParams('scope=session&prefix=obs&limit=200&before=17')).data, {
      scope: 'session',
      prefix: 'obs',
      limit: MEMORY_LIST_MAX,
      before: 17,
    });
  });

  it('refuses a key beside list terms, a repeated parameter, an unknown one, and a bad number', () => {
    for (const query of [
      'scope=rack&key=a&prefix=a',
      'scope=rack&key=a&limit=5',
      'scope=rack&scope=run',
      'scope=rack&key=a&key=b',
      'scope=rack&scope_id=r1',
      'key=a',
      'scope=rack&limit=0',
      `scope=rack&limit=${MEMORY_LIST_MAX + 1}`,
      'scope=rack&limit=07',
      'scope=rack&limit=1e2',
      'scope=rack&limit=',
      'scope=rack&before=0',
      'scope=rack&before=-3',
    ]) {
      assert.equal(parse_memory_query(new URLSearchParams(query)).success, false, query);
    }
  });

  it('builds the query a client sends, and reads it back as the same request', () => {
    const requests = [
      { scope: 'rack', key: 'observations/x1' },
      { scope: 'run', prefix: 'notes/', limit: MEMORY_PAGE_SIZE, before: 40 },
      { scope: 'session' },
    ] as const;
    assert.equal(memory_query(requests[2]), 'scope=session');
    for (const request of requests) {
      const parsed = parse_memory_query(new URLSearchParams(memory_query(request)));
      assert.ok(parsed.success, memory_query(request));
      assert.deepEqual(parsed.data, 'key' in request ? request : { prefix: '', limit: MEMORY_LIST_DEFAULT, ...request });
    }
  });
});

// ── Replies ───────────────────────────────────────────────────────────────────────────────────────────────────

const author = exchange.authors['rs-dev-a']!;
function record(key: string, rev: number): MemoryRecord {
  return { scope: 'rack', key, value: key, rev, author, updated_at: 1797000000 + rev };
}

describe('replies', () => {
  it('reads a record from a newer bridge, dropping what it does not know', () => {
    const parsed = memory_record_schema.parse({ ...record('a', 3), shard: 2, author: { ...author, model: 'x' } });
    assert.deepEqual(parsed, record('a', 3));
  });

  it('refuses a record without a positive rev or an author lineage', () => {
    for (const bad of [{ ...record('a', 1), rev: 0 }, { ...record('a', 1), author: { name: 'rs-dev-a' } }, { ...record('a', 1), scope: 'mission' }]) {
      assert.equal(memory_record_schema.safeParse(bad).success, false);
    }
  });

  it('keeps a list newest first, its cursor no newer than its last record', () => {
    assert.ok(memory_list_reply_schema.safeParse({ records: [record('b', 5), record('a', 2)], next_before: 2 }).success);
    assert.ok(memory_list_reply_schema.safeParse({ records: [], next_before: null }).success);
    assert.equal(memory_list_reply_schema.safeParse({ records: [record('a', 2), record('b', 5)], next_before: null }).success, false);
    assert.equal(memory_list_reply_schema.safeParse({ records: [record('a', 2), record('b', 2)], next_before: null }).success, false);
    assert.equal(memory_list_reply_schema.safeParse({ records: [record('b', 5)], next_before: 6 }).success, false);
  });

  it('reads a 409 with the current record or null, and an older bridge’s bare error', () => {
    assert.ok(memory_conflict_reply_schema.safeParse({ ok: false, code: 'stale_rev', error: 'stale', current: record('a', 3) }).success);
    assert.ok(memory_conflict_reply_schema.safeParse({ ok: false, code: 'stale_rev', error: 'gone', current: null }).success);
    assert.equal(memory_conflict_reply_schema.safeParse({ ok: false, code: 'stale_rev', error: 'stale' }).success, false, 'current is always sent');
    assert.ok(memory_error_reply_schema.safeParse({ error: 'bad key' }).success);
    assert.equal(memory_error_reply_schema.safeParse({ ok: false, code: 'nope', error: 'x' }).success, false);
  });

  it('gives each refusal its own status, 404 left to a bridge that predates the route', () => {
    const statuses = Object.values(MEMORY_REFUSALS);
    assert.equal(new Set(statuses).size, statuses.length);
    assert.ok(!statuses.includes(404 as never));
    assert.equal(MEMORY_REFUSALS.stale_rev, 409);
  });
});

// ── The browser's paging ──────────────────────────────────────────────────────────────────────────────────────

function page(records: MemoryRecord[], next_before: number | null): MemoryListReply {
  return memory_list_reply_schema.parse({ records, next_before });
}

describe('the browser pages the scope newest first', () => {
  it('opens on the head, then MORE appends the older page from the cursor', () => {
    let state = memory_page_merge(MEMORY_EMPTY_PAGES, page([record('e', 9), record('d', 8)], 8), 'head');
    assert.ok(memory_can_page_more(state));
    state = memory_page_merge(state, page([record('c', 5), record('b', 3)], null), 'tail');
    assert.deepEqual(state.records.map((r) => r.key), ['e', 'd', 'c', 'b']);
    assert.equal(state.next_before, null);
    assert.equal(memory_can_page_more(state), false);
  });

  it('on a poll, an updated key moves up and the older pages it held are kept', () => {
    let state = memory_page_merge(MEMORY_EMPTY_PAGES, page([record('e', 9), record('d', 8)], 8), 'head');
    state = memory_page_merge(state, page([record('c', 5), record('b', 3)], 3), 'tail');
    state = memory_page_merge(state, page([record('c', 12), record('e', 9)], 9), 'head');
    assert.deepEqual(state.records.map((r) => `${r.key}${r.rev}`), ['c12', 'e9', 'd8', 'b3']);
    assert.equal(state.next_before, 3, 'MORE still continues past the oldest held');
  });

  it('on a poll that reaches the end, the head is the whole list: a removed key goes', () => {
    let state = memory_page_merge(MEMORY_EMPTY_PAGES, page([record('b', 4), record('a', 2)], null), 'head');
    state = memory_page_merge(state, page([record('a', 2)], null), 'head');
    assert.deepEqual(state.records.map((r) => r.key), ['a']);
  });

  it('never appends a key it holds, and never holds more than its cap', () => {
    let state = memory_page_merge(MEMORY_EMPTY_PAGES, page([record('b', 4)], 4), 'head');
    state = memory_page_merge(state, page([record('a', 2)], null), 'tail');
    state = memory_page_merge(state, page([record('a', 2)], null), 'tail');
    assert.deepEqual(state.records.map((r) => r.key), ['b', 'a']);

    const many = Array.from({ length: MEMORY_BROWSER_MAX_RECORDS + MEMORY_PAGE_SIZE }, (_, i) => record(`k${i}`, 10_000 - i));
    state = MEMORY_EMPTY_PAGES;
    for (let at = 0; at < many.length; at += MEMORY_PAGE_SIZE) {
      const chunk = many.slice(at, at + MEMORY_PAGE_SIZE);
      state = memory_page_merge(state, page(chunk, chunk.at(-1)!.rev), at === 0 ? 'head' : 'tail');
    }
    assert.equal(state.records.length, MEMORY_BROWSER_MAX_RECORDS);
    assert.equal(state.next_before, state.records.at(-1)!.rev);
    assert.equal(memory_can_page_more(state), false);
  });
});
