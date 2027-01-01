/**
 * Messages between the rack's sessions: the wire of `/tells`. This file owns the shapes, the words and the bounds;
 * `bridge/tldrack/session_tell.py` holds the same (tests/twins.test.ts), and owns who may send and receive, how a target is found
 * and what the limits count.
 *
 * - **A session's** (`POST`): `send` one, `list` the sessions that take one now, and ask what became of one (`receipt`). Who asks
 *   is the pane (`X-VC-Pane`), never a field, and a page sends nothing. A session has its own receipts: another's is `no_tell`, as
 *   one that never was.
 * - **The operator's page's** (`GET`): the newest messages, and those that were refused once both ends were known. A request that
 *   names a pane is refused. `text` is what an agent wrote: draw it as text, never as markup.
 * - **`state`.** `queued` waits for its moment, and `reason` says for what, null until it was tried. `delivered` went in and was
 *   sent. `dropped` will not go any more, and `refused` never waited: `reason` says why of both.
 * - **`press`** names one send. The same again is answered with the first receipt (`replayed`), as are the same words to the same
 *   session a moment later.
 *
 * Times are epoch seconds. Replies strip what they do not know, so an older page reads a newer bridge. Requests are strict.
 */
import { z } from 'zod';

export const SESSION_TELLS_ROUTE = '/tells';

/** Characters in a message, as code points. */
export const TELL_TEXT_MAX = 20_000;
export const TELL_TARGET_MAX = 200;
export const TELL_BODY_MAX_BYTES = 256 * 1024;
/** Messages in one `GET`. */
export const TELLS_SHOWN_MAX = 100;
/** Characters of a message in a `GET`, as code points. `truncated` says that there is more. */
export const TELL_TEXT_SHOWN_MAX = 4000;

export const TELL_STATES = ['queued', 'delivered', 'dropped', 'refused'] as const;
export type TellState = (typeof TELL_STATES)[number];
/** What a `limit` refusal was for: how many wait for one target, a pair both ways, one sender, the whole rack. */
export const TELL_LIMITS = ['waiting', 'pair', 'sender', 'rack'] as const;
/** Each refusal's code and its HTTP status. `failed` alone leaves open whether a message was sent. */
export const TELL_REFUSALS = {
  invalid: 400,
  no_writer: 403,
  not_operator: 403,
  sender_closed: 403,
  closed: 409,
  paused: 409,
  held: 409,
  itself: 409,
  ambiguous: 409,
  press_conflict: 409,
  no_session: 410,
  no_tell: 410,
  limit: 429,
  failed: 500,
  off: 503,
  unreadable: 503,
  unstored: 503,
} as const;
export type TellRefusal = keyof typeof TELL_REFUSALS;

export const TELL_ID_RE = /^M-[1-9][0-9]{0,11}$/;
export const TELL_PRESS_RE = /^[A-Za-z0-9_-]{8,64}$/;

const text_of = (max: number) => z.string().refine((text) => [...text].length <= max, `at most ${max} characters`);
const said_schema = (max: number) => text_of(max).refine((text) => text.trim() !== '', 'not blank');
const id_schema = z.string().regex(TELL_ID_RE);
const session_schema = z.string().min(1);

// ── A session's: POST /tells ──────────────────────────────────────────────────────────────────────────────────

export const tell_send_request_schema = z.strictObject({
  op: z.literal('send'),
  /** A tmux name, an auto_name or a title, whole. */
  to: said_schema(TELL_TARGET_MAX),
  text: said_schema(TELL_TEXT_MAX),
  press: z.string().regex(TELL_PRESS_RE),
});
export const tell_request_schema = z.discriminatedUnion('op', [
  tell_send_request_schema,
  z.strictObject({ op: z.literal('list') }),
  z.strictObject({ op: z.literal('receipt'), id: id_schema }),
]);
export type TellRequest = z.infer<typeof tell_request_schema>;

/** What became of one message, for its sender. */
export const tell_receipt_schema = z.object({
  id: id_schema,
  at: z.number(),
  /** The target's tmux name as it is now. */
  to: session_schema,
  state: z.enum(TELL_STATES),
  reason: z.string().nullable(),
  delivered_at: z.number().nullable(),
});
export type TellReceipt = z.infer<typeof tell_receipt_schema>;

const sender_schema = z.object({ session: session_schema });

/** 200 for a send. `sender`: the session that the bridge took the caller for. */
export const tell_sent_reply_schema = z.object({ ok: z.literal(true), tell: tell_receipt_schema, sender: sender_schema, replayed: z.boolean() });
export type TellSentReply = z.infer<typeof tell_sent_reply_schema>;
/** 200 for a receipt. */
export const tell_receipt_reply_schema = z.object({ ok: z.literal(true), tell: tell_receipt_schema });
/** 200 for a list. One that takes no message now is not in it. */
export const tell_list_reply_schema = z.object({
  ok: z.literal(true),
  sender: sender_schema,
  sessions: z.array(
    z.object({
      session: session_schema,
      auto_name: z.string().nullable(),
      agent: z.enum(['claude', 'codex']),
      repo: z.string().nullable(),
      state: z.string(),
    }),
  ),
});
export type TellListReply = z.infer<typeof tell_list_reply_schema>;

// ── The operator's page's: GET /tells ─────────────────────────────────────────────────────────────────────────

export const session_tell_schema = z.object({
  id: id_schema,
  at: z.number(),
  /** Both ends by their tmux names as they are now, or were last. */
  from: session_schema,
  to: session_schema,
  /** What the rack's page calls each end, while it is there and has such a name: its `auto_name`. */
  from_name: z.string().min(1).optional(),
  to_name: z.string().min(1).optional(),
  text: text_of(TELL_TEXT_SHOWN_MAX),
  truncated: z.boolean(),
  state: z.enum(TELL_STATES),
  reason: z.string().nullable(),
  /** `refused`: how often the same was refused between these two, this time included. Absent for once. The row is the newest. */
  times: z.number().int().min(2).optional(),
});
export type SessionTell = z.infer<typeof session_tell_schema>;

/** Newest first. While the switch is off `enabled` is false and `tells` is empty. */
export const session_tells_reply_schema = z.object({ enabled: z.boolean(), tells: z.array(session_tell_schema).max(TELLS_SHOWN_MAX) });
export type SessionTellsReply = z.infer<typeof session_tells_reply_schema>;

// ── Refusals ──────────────────────────────────────────────────────────────────────────────────────────────────

const refusal_codes = Object.keys(TELL_REFUSALS) as [TellRefusal, ...TellRefusal[]];

export const tell_refusal_schema = z.object({
  ok: z.literal(false),
  code: z.enum(refusal_codes),
  error: z.string(),
  /** `off`: the switch. */
  feature: z.string().optional(),
  /** `ambiguous`: the tmux names to choose from. */
  sessions: z.array(session_schema).optional(),
  /** `limit`: which one, and when one more can go, or null when that is not known. */
  limit: z.enum(TELL_LIMITS).optional(),
  frees_at: z.number().nullable().optional(),
});
export type TellRefusalReply = z.infer<typeof tell_refusal_schema>;
