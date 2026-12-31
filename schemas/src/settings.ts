/**
 * The rack's settings as a list, and an agent's request to change some: the wire of `/settings`. This file owns the shapes, the
 * words and the bounds; `bridge/tldrack/settings_catalogue.py` and `settings_requests.py` hold the same (tests/twins.test.ts).
 *
 * - **A setting** (`setting_schema`) is drawn from the module that owns it at every read: its value, its default and its words.
 *   `marks` are what switching it on may do beyond this rack: `spends` the operator's plan or money, `sends` text off this
 *   machine, `acts` with no click.
 * - **A request** is one session's, and changes nothing. Its lines carry the value `seen` when it was asked and the value
 *   `asked`. Everything else on a line is the owner's, as it is now, its marks being those of THIS change. `reason` is the
 *   agent's own words: one plain line, to draw as text and never as markup.
 * - **The operator decides** with `POST /settings/decide`, behind the decision secret (`decision-secret.ts`): the keys they
 *   accept, or a dismissal. Each line then has an `outcome`. A line whose value moved is `stale` and is not applied.
 * - **A browser's setting** (`scope: browser`) lives in that browser alone. Its page reports what they are
 *   (`setting_browser_report_schema`), and only the browser named by a line's `client` may accept that line. The answer then
 *   says `page`: the page applies it and sends how that went (`setting_browser_results_schema`).
 *
 * Replies strip what they do not know, so an older page reads a newer bridge. Requests are strict.
 */
import { z } from 'zod';

export const SETTINGS_ROUTE = '/settings';
export const SETTINGS_REQUESTS_ROUTE = '/settings/requests';
export const SETTINGS_REQUEST_ROUTE = '/settings/request';
export const SETTINGS_WITHDRAW_ROUTE = '/settings/withdraw';
export const SETTINGS_DECIDE_ROUTE = '/settings/decide';
export const SETTINGS_BROWSER_ROUTE = '/settings/browser';

export const SETTING_KINDS = ['switch', 'choice', 'number', 'text'] as const;
export const SETTING_SCOPES = ['bridge', 'browser'] as const;
export const SETTING_MARKS = ['spends', 'sends', 'acts'] as const;
/** The Settings page's tabs that hold a setting, and `votes`, the rack's own panel. */
export const SETTING_TABS = ['directories', 'profiles', 'models', 'layout', 'appearance', 'terminal-fx', 'setup', 'features', 'plugins', 'votes'] as const;
/** The tabs a browser's report may name. */
export const BROWSER_TABS = ['layout', 'appearance', 'terminal-fx', 'features'] as const;
export const REQUEST_STATES = ['open', 'replaced', 'withdrawn', 'expired', 'dismissed', 'decided'] as const;
/** `page`: the browser that pressed is to apply it. `unknown`: accepted, and nobody can say whether it was applied. */
export const LINE_OUTCOMES = ['applied', 'stale', 'failed', 'declined', 'page', 'unknown'] as const;
/** Each refusal's code and its HTTP status. */
export const SETTING_REFUSALS = { invalid: 400, no_writer: 403, worker: 403, not_operator: 403, not_open: 409, other_browser: 409 } as const;

export type SettingMark = (typeof SETTING_MARKS)[number];
export type SettingTab = (typeof SETTING_TABS)[number];
export type LineOutcome = (typeof LINE_OUTCOMES)[number];

export const SETTING_TEXT_MAX = 1200;
export const SETTING_TITLE_MAX = 120;
export const SETTING_VALUE_MAX = 200;
export const SETTING_CHOICES_MAX = 128;
export const REPORT_SETTINGS_MAX = 80;
export const DEVICE_MAX = 40;
export const REQUEST_LINES_MAX = 40;
export const REQUEST_REASON_MAX = 300;
export const REQUEST_SECONDS = 86400;
/** How long after a decision the page has to say how a browser's line went; then the line reads `unknown`. */
export const PAGE_SECONDS = 300;
export const NOTE_MAX = 300;
/** A browser's setting is listed under this and its own key. */
export const BROWSER_PREFIX = 'browser.';

export const SETTING_KEY_RE = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$/;
export const CLIENT_RE = /^[A-Za-z0-9_-]{1,64}$/;

const key_schema = z.string().regex(SETTING_KEY_RE);
const client_schema = z.string().regex(CLIENT_RE);
/** A switch's boolean, a number, a choice's text; null is a choice that leaves the owner's default. */
export const setting_value_schema = z.union([z.boolean(), z.int(), z.string().max(SETTING_VALUE_MAX), z.null()]);
export type SettingValue = z.infer<typeof setting_value_schema>;

export const setting_choice_schema = z.object({
  value: z.string().max(SETTING_VALUE_MAX).nullable(),
  label: z.string(),
  note: z.string().nullable(),
});

// ── The list ──────────────────────────────────────────────────────────────────────────────────────────────────

export const setting_schema = z.object({
  key: key_schema,
  title: z.string(),
  tab: z.enum(SETTING_TABS),
  scope: z.enum(SETTING_SCOPES),
  kind: z.enum(SETTING_KINDS),
  value: setting_value_schema,
  default: setting_value_schema,
  differs: z.boolean(),
  applies: z.enum(['now', 'restart']),
  /** Saved, and waiting for the bridge's next start. */
  pending: z.boolean(),
  does: z.string(),
  cost: z.string().nullable(),
  marks: z.array(z.enum(SETTING_MARKS)),
  /** Why no request can change it, or null. */
  read_only: z.string().nullable(),
  /** `kind: choice`. */
  choices: z.array(setting_choice_schema).optional(),
  /** `kind: number`. */
  min: z.int().optional(),
  max: z.int().optional(),
  /** `scope: browser`: which one said it. */
  client: client_schema.optional(),
});
export type Setting = z.infer<typeof setting_schema>;

/** `GET /settings`. The list holds the settings of the browser that reported last, the first of `browsers`. */
export const settings_reply_schema = z.object({
  settings: z.array(setting_schema),
  browsers: z.array(z.object({ client: client_schema, device: z.string(), at: z.number() })),
});
export type SettingsReply = z.infer<typeof settings_reply_schema>;

// ── A request ─────────────────────────────────────────────────────────────────────────────────────────────────

export const settings_request_line_schema = z.object({
  key: key_schema,
  seen: setting_value_schema,
  asked: setting_value_schema,
  /** The setting is not there any more, or its browser is not: the owner's fields are then null. */
  gone: z.boolean(),
  now: setting_value_schema,
  title: z.string(),
  does: z.string().nullable(),
  cost: z.string().nullable(),
  /** Of this change. A line with one stands out, and starts unticked beside others. */
  marks: z.array(z.enum(SETTING_MARKS)),
  applies: z.enum(['now', 'restart']).nullable(),
  pending: z.boolean(),
  scope: z.enum(SETTING_SCOPES),
  client: client_schema.nullable(),
  device: z.string().nullable(),
  /** Null until the operator decided. */
  outcome: z.enum(LINE_OUTCOMES).nullable(),
  note: z.string().nullable(),
});
export type SettingsRequestLine = z.infer<typeof settings_request_line_schema>;

export const settings_request_schema = z.object({
  id: z.string(),
  session: z.string(),
  lineage: z.string(),
  reason: z.string(),
  state: z.enum(REQUEST_STATES),
  created_at: z.number(),
  expires_at: z.number(),
  closed_at: z.number().nullable(),
  lines: z.array(settings_request_line_schema),
  /** Its accepted lines are still being applied: an `unknown` among them is not the last word. */
  applying: z.boolean().optional(),
  /** Over, with every line run and none left for a page to apply. */
  settled: z.boolean(),
  /** A line that was applied waits for the bridge's next start. Nothing here restarts it. */
  restart_due: z.boolean(),
});
export type SettingsRequest = z.infer<typeof settings_request_schema>;

/** `GET /settings/requests`: the open ones, oldest first. */
export const settings_requests_reply_schema = z.object({
  requests: z.array(settings_request_schema),
  /** The bridge's process: another one holds no browser's report. */
  process: z.string().optional(),
});
/** `GET /settings/requests?id=`: that one, whatever became of it. */
export const settings_request_reply_schema = z.object({ request: settings_request_schema.nullable() });

/** `/snapshot`'s `settings_requests`, absent when none is open. */
export const settings_open_requests_schema = z.array(
  /** `lineage` is the asker: its name can change, and go to another session. */
  z.object({ id: z.string(), session: z.string(), lineage: z.string().optional(), lines: z.int(), created_at: z.number() }),
);
export type SettingsOpenRequest = z.infer<typeof settings_open_requests_schema>[number];

/** `POST /settings/request`, from a session's pane. A value may be the text a command carried: `on`, `48`. */
export const settings_ask_schema = z.strictObject({
  lines: z.array(z.strictObject({ key: z.string(), value: setting_value_schema })).min(1).max(REQUEST_LINES_MAX),
  reason: z.string().min(1),
});
export const settings_ask_reply_schema = z.object({
  ok: z.literal(true),
  request: settings_request_schema,
  /** The id of the open request it took the place of. */
  replaced: z.string().nullable(),
  note: z.string(),
});

/** `POST /settings/withdraw`, from the pane of the session that asked. */
export const settings_withdraw_schema = z.strictObject({ id: z.string() });

// ── The operator's ────────────────────────────────────────────────────────────────────────────────────────────

/** `POST /settings/decide`. `client`: the browser that presses, which a browser's line needs. */
export const settings_decide_schema = z.union([
  z.strictObject({ id: z.string(), accept: z.array(z.string()).min(1).max(REQUEST_LINES_MAX), client: client_schema.optional() }),
  z.strictObject({ id: z.string(), dismiss: z.literal(true) }),
]);
export type SettingsDecide = z.infer<typeof settings_decide_schema>;

/** What withdraw, decide and a browser's results answer. */
export const settings_moved_reply_schema = z.object({ ok: z.literal(true), request: settings_request_schema, note: z.string().optional() });

/** One of a browser's own settings, as its page says it. Its key gets `BROWSER_PREFIX`. */
export const browser_setting_schema = z.strictObject({
  key: z.string().max(64),
  title: z.string().min(1).max(SETTING_TITLE_MAX),
  tab: z.enum(BROWSER_TABS),
  kind: z.enum(SETTING_KINDS),
  value: setting_value_schema,
  default: setting_value_schema,
  does: z.string().min(1).max(SETTING_TEXT_MAX),
  cost: z.string().min(1).max(SETTING_TEXT_MAX).nullable().optional(),
  applies: z.enum(['now', 'restart']).optional(),
  marks: z.array(z.enum(SETTING_MARKS)).optional(),
  choices: z
    .array(
      z.strictObject({
        value: z.string().min(1).max(SETTING_VALUE_MAX).nullable(),
        label: z.string().min(1).max(SETTING_TITLE_MAX),
        note: z.string().min(1).max(SETTING_TEXT_MAX).nullable().optional(),
      }),
    )
    .min(1)
    .max(SETTING_CHOICES_MAX)
    .optional(),
  min: z.int().min(0).optional(),
  max: z.int().min(0).optional(),
  read_only: z.string().min(1).max(SETTING_TEXT_MAX).nullable().optional(),
});
export type BrowserSetting = z.infer<typeof browser_setting_schema>;

/** `POST /settings/browser`, a page's report of its own browser: kept in memory, the newest per `client`. */
export const setting_browser_report_schema = z.strictObject({
  op: z.literal('report'),
  client: client_schema,
  /** A plain name to tell browsers apart by: `Chrome on a Mac`. */
  device: z.string().min(1).max(DEVICE_MAX),
  settings: z.array(browser_setting_schema).max(REPORT_SETTINGS_MAX),
});
export const setting_browser_report_reply_schema = z.object({ ok: z.literal(true), settings: z.int() });

/** `POST /settings/browser`, how that browser's accepted lines went. */
export const setting_browser_results_schema = z.strictObject({
  op: z.literal('results'),
  id: z.string(),
  client: client_schema,
  results: z.array(z.strictObject({ key: key_schema, ok: z.boolean(), note: z.string().nullable().optional() })).min(1).max(REQUEST_LINES_MAX),
});

export const settings_refusal_schema = z.object({
  ok: z.literal(false),
  code: z.enum(Object.keys(SETTING_REFUSALS) as [keyof typeof SETTING_REFUSALS, ...(keyof typeof SETTING_REFUSALS)[]]),
  error: z.string(),
  note: z.string(),
  /** With `not_open`: what became of it. */
  state: z.enum(REQUEST_STATES).optional(),
});
