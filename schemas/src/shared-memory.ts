/**
 * Shared memory: the wire of `GET` and `POST /memory`, where the rack's sessions keep small JSON values under a key
 * and a scope, and every write names the revision it read. This file owns the shapes, the bounds and the browser's
 * paging; the bridge's store owns how a revision is allocated and how a scope is resolved, and must hold the same
 * bounds (a Python twin: pin it in tests/twins.test.ts beside the store).
 *
 * - **Scope.** A request names a scope's kind, never its id: the bridge resolves the id from the writing pane
 *   (`X-VC-Pane`), so one session cannot write into another's run or session scope by naming it. `rack` is every
 *   session on the bridge and the operator's view; `run` is one LEAD run's lead and workers; `session` is one session,
 *   keyed by its lineage so a rename keeps it. A request carrying an id or an author is refused (requests are strict).
 * - **Revision.** Every record has a positive `rev`. Each successful `set` takes the next number from a counter that
 *   never goes back (one per scope or one per store: the store's choice); an `rm` takes none. So within a scope no two
 *   records share a rev, and a key deleted and made again gets a rev past every rev it had: a writer holding an old
 *   rev can never land on the new record. Rev order is write order: the list is newest first by rev, and its cursor
 *   is a rev.
 * - **Compare and set.** `set` and `rm` both carry `if_rev`, the rev the writer read. `if_rev: 0` means "the key does
 *   not exist": it is the only way to create, and `rm` never takes it. A mismatch is a 409 carrying the record as it
 *   stands (`current`, null when the key is gone); the writer rereads and decides, and a client never retries the
 *   overwrite on its own.
 * - **Values stay on this route.** A value is read only through `GET /memory`: never in a hook reply, the snapshot or
 *   a log line.
 */
import { z } from 'zod';

import { session_lineage_schema } from './session-lineage.ts';

export const MEMORY_ROUTE = '/memory';

export const MEMORY_SCOPES = ['rack', 'run', 'session'] as const;
export type MemoryScope = (typeof MEMORY_SCOPES)[number];
export const memory_scope_schema = z.enum(MEMORY_SCOPES);

// ── Bounds ────────────────────────────────────────────────────────────────────────────────────────────────────

/** Characters in a key, and in a list prefix. */
export const MEMORY_KEY_MAX = 128;
/** A value's size: the UTF-8 bytes of its compact JSON (`JSON.stringify(v)`; Python `json.dumps(v, separators=(",", ":"), ensure_ascii=False)`). */
export const MEMORY_VALUE_MAX_BYTES = 16 * 1024;
/** Nesting of arrays and objects in a value; a scalar is depth 0. Keeps every reader's recursion shallow. */
export const MEMORY_VALUE_MAX_DEPTH = 32;
/** A `POST /memory` body: the largest value plus its envelope, with room for a client that does not send compact JSON. */
export const MEMORY_BODY_MAX_BYTES = 2 * MEMORY_VALUE_MAX_BYTES + 4096;
/** Keys one scope may hold. A create past it is refused (`full`); nothing is ever evicted to make room. */
export const MEMORY_SCOPE_MAX_KEYS = 1000;
/** Value bytes one scope may hold, summed over its keys. */
export const MEMORY_SCOPE_MAX_BYTES = 2 * 1024 * 1024;
/** Value bytes the whole store may hold, every scope together. */
export const MEMORY_STORE_MAX_BYTES = 64 * 1024 * 1024;
/** Records in one list reply when the request names no limit: what the CLI prints. */
export const MEMORY_LIST_DEFAULT = 50;
/** Records in one list reply, at most. With the value cap, a reply stays under ~3.2 MB. */
export const MEMORY_LIST_MAX = 200;
/** Records the browser asks for at a time (`memory_page_merge` owns the rest of its paging). */
export const MEMORY_PAGE_SIZE = 25;
/** Records the browser holds at once: there MORE stops (`memory_can_page_more`) and the CLI reads further back. */
export const MEMORY_BROWSER_MAX_RECORDS = 200;
/** How often an open, visible Memory section rereads its first page. Closed or hidden, it makes no request. */
export const MEMORY_BROWSER_POLL_MS = 5_000;
/** The largest rev or cursor a reader accepts: past it a JS number is no longer exact. */
export const MEMORY_REV_MAX = Number.MAX_SAFE_INTEGER;

// ── Keys and values ───────────────────────────────────────────────────────────────────────────────────────────

/**
 * `observations/k3f9`: segments of letters, digits, `.`, `_` and `-`, joined by `/`. Each segment starts with a letter
 * or digit, so no key is `.`, `..` or reads as a CLI flag, and none needs quoting in a shell.
 */
export const MEMORY_KEY_RE = /^[A-Za-z0-9][A-Za-z0-9._-]*(?:\/[A-Za-z0-9][A-Za-z0-9._-]*)*$/;
/**
 * A list prefix: empty, or the start of some key (`observations/`, `obs`). Matched as literal text, never as a
 * pattern: `_` and `.` are characters, so a SQL store compares with `substr`, not `LIKE`.
 */
export const MEMORY_PREFIX_RE = /^(?:[A-Za-z0-9][A-Za-z0-9._-]*(?:\/[A-Za-z0-9][A-Za-z0-9._-]*)*\/?)?$/;

export const memory_key_schema = z.string().max(MEMORY_KEY_MAX).regex(MEMORY_KEY_RE);
export const memory_prefix_schema = z.string().max(MEMORY_KEY_MAX).regex(MEMORY_PREFIX_RE);

export type MemoryValue = null | boolean | number | string | MemoryValue[] | { [key: string]: MemoryValue };

const utf8 = new TextEncoder();

/**
 * Why `value` cannot be stored, or null when it can. Walked without recursion and stopped at the depth cap before
 * anything serializes it, so a hostile value costs a bounded walk. Only what `JSON.parse` makes is a value: plain
 * objects, arrays, strings, finite numbers, booleans and null.
 */
export function memory_value_issue(value: unknown): string | null {
  const stack: Array<[unknown, number]> = [[value, 0]];
  while (stack.length > 0) {
    const [node, depth] = stack.pop()!;
    if (node === null || typeof node === 'string' || typeof node === 'boolean') continue;
    if (typeof node === 'number') {
      if (!Number.isFinite(node)) return 'a number in a value must be finite';
      continue;
    }
    if (typeof node !== 'object') return `a value is JSON, never ${typeof node}`;
    const proto = Object.getPrototypeOf(node) as unknown;
    if (!Array.isArray(node) && proto !== Object.prototype && proto !== null) return 'a value holds plain objects only';
    if (depth >= MEMORY_VALUE_MAX_DEPTH) return `a value nests at most ${MEMORY_VALUE_MAX_DEPTH} deep`;
    for (const child of Array.isArray(node) ? node : Object.values(node)) stack.push([child, depth + 1]);
  }
  if (memory_value_bytes(value as MemoryValue) > MEMORY_VALUE_MAX_BYTES) return `a value is at most ${MEMORY_VALUE_MAX_BYTES} bytes of compact JSON`;
  return null;
}

/** A value's size as the bounds count it (`MEMORY_VALUE_MAX_BYTES`). */
export function memory_value_bytes(value: MemoryValue): number {
  return utf8.encode(JSON.stringify(value)).length;
}

export const memory_value_schema = z.custom<MemoryValue>().superRefine((value, ctx) => {
  const issue = memory_value_issue(value);
  if (issue !== null) ctx.addIssue({ code: 'custom', message: issue });
});

const rev_schema = z.int().min(1).max(MEMORY_REV_MAX);
/** The rev a writer read: 0 for "absent", the only way to create. */
const if_rev_schema = z.int().min(0).max(MEMORY_REV_MAX);

// ── A record ──────────────────────────────────────────────────────────────────────────────────────────────────

/** Who wrote a record: the session's lineage (stable) and its name when it wrote (a label; names change). */
export const memory_author_schema = z.object({
  lineage: session_lineage_schema.shape.id,
  name: z.string().min(1).max(200),
});
export type MemoryAuthor = z.infer<typeof memory_author_schema>;

export const memory_record_schema = z.object({
  scope: memory_scope_schema,
  key: memory_key_schema,
  value: memory_value_schema,
  rev: rev_schema,
  author: memory_author_schema,
  /** Epoch seconds of the write that made this rev. */
  updated_at: z.number().finite().nonnegative(),
});
export type MemoryRecord = z.infer<typeof memory_record_schema>;

// ── Reads: GET /memory?… ──────────────────────────────────────────────────────────────────────────────────────

/** `?scope=&key=`: one record. */
export const memory_get_request_schema = z.strictObject({
  scope: memory_scope_schema,
  key: memory_key_schema,
});
export type MemoryGetRequest = z.infer<typeof memory_get_request_schema>;

/** `?scope=[&prefix=][&limit=][&before=]`: newest first; `before` is the last reply's `next_before`. */
export const memory_list_request_schema = z.strictObject({
  scope: memory_scope_schema,
  prefix: memory_prefix_schema.default(''),
  limit: z.int().min(1).max(MEMORY_LIST_MAX).default(MEMORY_LIST_DEFAULT),
  before: rev_schema.optional(),
});
export type MemoryListRequest = z.infer<typeof memory_list_request_schema>;
export type MemoryListRequestInput = z.input<typeof memory_list_request_schema>;

/** A read names a key (get) or not (list), never both: a key with a prefix, a limit or a cursor matches neither. */
export const memory_read_request_schema = z.union([memory_get_request_schema, memory_list_request_schema]);
export type MemoryReadRequest = z.infer<typeof memory_read_request_schema>;

const QUERY_INT_RE = /^(?:0|[1-9]\d{0,15})$/;

/**
 * A query string's parameters as a strict request schema reads them. One in `ints` that is a plain decimal integer
 * becomes a number; one given twice becomes an array, which no field accepts.
 */
export function query_fields(params: URLSearchParams, ints: readonly string[]): Record<string, unknown> {
  const raw: Record<string, unknown> = {};
  for (const name of new Set(params.keys())) {
    const values = params.getAll(name);
    const value = values[0]!;
    raw[name] = values.length > 1 ? values : ints.includes(name) && QUERY_INT_RE.test(value) ? Number(value) : value;
  }
  return raw;
}

/** The query string (no `?`) of a strict request: `query_fields` read backwards. What is undefined is left out. */
export function query_string(fields: Readonly<Record<string, string | number | undefined>>): string {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(fields)) if (value !== undefined) params.set(name, String(value));
  return params.toString();
}

/**
 * A read request from its query string. Every parameter at most once; `limit` and `before` are plain decimal
 * integers. What does not match either request is an error, never a guess.
 */
export function parse_memory_query(params: URLSearchParams): z.ZodSafeParseResult<MemoryReadRequest> {
  return memory_read_request_schema.safeParse(query_fields(params, ['limit', 'before']));
}

/** The query string (no `?`) a client sends for `request`. A default it would send unchanged is left out. */
export function memory_query(request: MemoryGetRequest | MemoryListRequestInput): string {
  const params = new URLSearchParams({ scope: request.scope });
  if ('key' in request) {
    params.set('key', request.key);
    return params.toString();
  }
  if (request.prefix) params.set('prefix', request.prefix);
  if (request.limit !== undefined && request.limit !== MEMORY_LIST_DEFAULT) params.set('limit', String(request.limit));
  if (request.before !== undefined) params.set('before', String(request.before));
  return params.toString();
}

/** 200 for a get. A key that is not there is `record: null`, not a 404 (a 404 is a bridge from before the route). */
export const memory_get_reply_schema = z.object({ record: memory_record_schema.nullable() });
export type MemoryGetReply = z.infer<typeof memory_get_reply_schema>;

/** 200 for a list. `next_before` is the cursor for the next, older page, or null when this page reached the end. */
export const memory_list_reply_schema = z
  .object({
    records: z.array(memory_record_schema).max(MEMORY_LIST_MAX),
    next_before: rev_schema.nullable(),
  })
  .superRefine((reply, ctx) => {
    for (let i = 1; i < reply.records.length; i++) {
      if (reply.records[i]!.rev >= reply.records[i - 1]!.rev) {
        ctx.addIssue({ code: 'custom', path: ['records', i, 'rev'], message: 'a list is newest first: revs strictly fall' });
        return;
      }
    }
    const last = reply.records.at(-1);
    if (reply.next_before !== null && last !== undefined && reply.next_before > last.rev) {
      ctx.addIssue({ code: 'custom', path: ['next_before'], message: 'the cursor is never newer than the last record' });
    }
  });
export type MemoryListReply = z.infer<typeof memory_list_reply_schema>;

// ── Writes: POST /memory ──────────────────────────────────────────────────────────────────────────────────────

/** Write `value` at `key` if its rev is still `if_rev` (0: if it does not exist yet). */
export const memory_set_request_schema = z.strictObject({
  op: z.literal('set'),
  scope: memory_scope_schema,
  key: memory_key_schema,
  if_rev: if_rev_schema,
  value: memory_value_schema,
});
export type MemorySetRequest = z.infer<typeof memory_set_request_schema>;

/** Remove `key` if its rev is still `if_rev`. Never 0: removing what is absent proves nothing. */
export const memory_rm_request_schema = z.strictObject({
  op: z.literal('rm'),
  scope: memory_scope_schema,
  key: memory_key_schema,
  if_rev: rev_schema,
});
export type MemoryRmRequest = z.infer<typeof memory_rm_request_schema>;

export const memory_write_request_schema = z.discriminatedUnion('op', [memory_set_request_schema, memory_rm_request_schema]);
export type MemoryWriteRequest = z.infer<typeof memory_write_request_schema>;

/** 200 for a set: the record as written, with its new rev. */
export const memory_set_reply_schema = z.object({ ok: z.literal(true), record: memory_record_schema });
export type MemorySetReply = z.infer<typeof memory_set_reply_schema>;

/** 200 for an rm: the rev that was removed. */
export const memory_rm_reply_schema = z.object({
  ok: z.literal(true),
  scope: memory_scope_schema,
  key: memory_key_schema,
  removed_rev: rev_schema,
});
export type MemoryRmReply = z.infer<typeof memory_rm_reply_schema>;

// ── Refusals ──────────────────────────────────────────────────────────────────────────────────────────────────

/**
 * Every refusal the route makes, with its status. `invalid`: the request does not parse. `no_writer`: a write from no
 * pane, or one the bridge cannot tie to a session lineage. `no_scope`: the pane has no such scope (`run` outside a
 * LEAD run). `stale_rev`: `if_rev` is not the key's rev. `full`: a cap would be passed (scope keys, scope bytes or
 * store bytes; the message says which); what is stored is kept.
 */
export const MEMORY_REFUSALS = { invalid: 400, no_writer: 403, stale_rev: 409, no_scope: 422, full: 507 } as const;
export type MemoryRefusal = keyof typeof MEMORY_REFUSALS;
const refusal_codes = Object.keys(MEMORY_REFUSALS) as [MemoryRefusal, ...MemoryRefusal[]];

/** Any refusal. A bridge that predates the codes sends `{error}` alone, so `code` may be absent. */
export const memory_error_reply_schema = z.object({
  ok: z.literal(false).optional(),
  code: z.enum(refusal_codes).optional(),
  error: z.string(),
});
export type MemoryErrorReply = z.infer<typeof memory_error_reply_schema>;

/** The 409: the record as it stands now, or null when the key is gone (or was never made). */
export const memory_conflict_reply_schema = z.object({
  ok: z.literal(false),
  code: z.literal('stale_rev'),
  error: z.string(),
  current: memory_record_schema.nullable(),
});
export type MemoryConflictReply = z.infer<typeof memory_conflict_reply_schema>;

// ── The browser's paging ──────────────────────────────────────────────────────────────────────────────────────

/** What an open Memory section holds: newest first, and the cursor for MORE (null: nothing older). */
export interface MemoryPageState {
  readonly records: readonly MemoryRecord[];
  readonly next_before: number | null;
}

export const MEMORY_EMPTY_PAGES: MemoryPageState = { records: [], next_before: null };

/**
 * Fold one list reply into what the section holds. `head` is a reread of the first page (on open and each poll):
 * it replaces the records it covers, keeps the older pages already loaded (a key it carries is dropped from them,
 * since it moved up), and when it reaches the end it is the whole list, so a removed key disappears. `tail` is the
 * page MORE fetched with `before: state.next_before`: appended, minus keys already held. Past
 * MEMORY_BROWSER_MAX_RECORDS the oldest are cut and the cursor points just past what is kept. Closing the section
 * returns to MEMORY_EMPTY_PAGES, and a reply that lands after it closed (or after a bridge switch) is dropped, not
 * merged.
 */
export function memory_page_merge(state: MemoryPageState, reply: MemoryListReply, at: 'head' | 'tail'): MemoryPageState {
  let records: MemoryRecord[];
  let next_before: number | null;
  if (at === 'head') {
    if (reply.next_before === null) {
      records = [...reply.records];
      next_before = null;
    } else {
      const fresh = new Set(reply.records.map((record) => record.key));
      const cut = reply.next_before;
      const older = state.records.filter((record) => record.rev < cut && !fresh.has(record.key));
      records = [...reply.records, ...older];
      next_before = older.length > 0 ? state.next_before : reply.next_before;
    }
  } else {
    const held = new Set(state.records.map((record) => record.key));
    records = [...state.records, ...reply.records.filter((record) => !held.has(record.key))];
    next_before = reply.next_before;
  }
  if (records.length > MEMORY_BROWSER_MAX_RECORDS) {
    records = records.slice(0, MEMORY_BROWSER_MAX_RECORDS);
    next_before = records.at(-1)!.rev;
  }
  return { records, next_before };
}

/** Whether MORE may fetch an older page: there is one, and the section is under MEMORY_BROWSER_MAX_RECORDS. */
export function memory_can_page_more(state: MemoryPageState): boolean {
  return state.next_before !== null && state.records.length < MEMORY_BROWSER_MAX_RECORDS;
}
