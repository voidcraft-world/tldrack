/**
 * A card: what a turn says came of its own work, on the project map. `project-map.ts` owns what is stored, a `result` with a `card` on
 * it. This file owns how one is written and how one is read. `bridge/tldrack/project_map/cards.py` is its Python twin, and
 * tests/fixtures/map-cards.json is replayed by both.
 *
 * - **A session writes a card about the turn it is in**, with `tldrack turn result`: `POST /turn/result`. The request never says who
 *   asks, which project, which conversation or which turn, and a field that tries to is refused. The bridge proves each of them.
 * - **One turn, one card.** Written again in the same turn, it is the same card at a new revision, and what it said before stays in its
 *   history. No other turn can change it.
 * - **It is a claim, and provisional.** That a turn says it is done proves nothing (`map_claim_proof_schema`).
 * - **`next` null is an answer**: nothing is left to decide. It is never left out, so that nobody has to guess.
 * - **`press`** is made once for each time the command runs, so a request that is sent again keeps nothing twice.
 * - **A card settles when somebody opens it**, and only on what the bridge itself can check (`MAP_CARD_ENDS`). What it says stays the
 *   turn's own claim: that its step was merged does not prove each word of it. `session` says how it stands and why, and which other
 *   cards its conversation left.
 * - **A turn's own messages are the operator's to read** (`words`), and are in no other reply.
 */
import { z } from 'zod';

import { finding_link_schema, finding_submission_id_schema } from './finding-parts.ts';
import {
  MAP_CARD_STANDINGS,
  MAP_EVIDENCE_MAX,
  MAP_PAGE_DEFAULT,
  MAP_PAGE_MAX,
  MAP_REFUSALS,
  MAP_REV_MAX,
  MAP_SCOPE_REASONS,
  map_absent_schema,
  map_card_next_schema,
  map_coverage_schema,
  map_error_reply_schema,
  map_project_id_schema,
  map_project_schema,
  map_record_id_schema,
  map_ref_schema,
  map_result_schema,
  map_source_id_schema,
  map_source_schema,
} from './project-map.ts';

export const MAP_CARD_ROUTE = '/turn/result';
/** What a writer may cite: the bridge adds the turn itself, the step or the run it was for, and the report or the merge that ended it. */
export const MAP_CARD_EVIDENCE_MAX = 17;

const distinct = (values: readonly unknown[]) => new Set(values).size === values.length;
const result_id_schema = map_record_id_schema.startsWith('result-');
const said = map_result_schema.shape;
const words_schema = said.outcome.unwrap();

/** The body of `POST /turn/result`. `pr` is a link to look at, and no proof of anything. */
export const map_card_write_schema = z.strictObject({
  press: finding_submission_id_schema,
  title: said.title,
  outcome: words_schema,
  /** What was done to find that out. */
  how: words_schema,
  /** What it does not show. */
  weakest: words_schema,
  next: map_card_next_schema.nullable(),
  scope: said.scope,
  pr: finding_link_schema.nullable(),
  evidence: z.array(map_ref_schema).max(MAP_CARD_EVIDENCE_MAX).refine(distinct, 'evidence is cited once'),
});
export type MapCardWrite = z.infer<typeof map_card_write_schema>;

/** 200 for a card that is kept. It has none of its words: they are the writer's own. `replayed`: it was there already. */
export const map_card_receipt_schema = z.strictObject({
  ok: z.literal(true),
  project: map_project_schema,
  card: result_id_schema,
  rev: said.rev,
  replayed: z.boolean(),
});
export type MapCardReceipt = z.infer<typeof map_card_receipt_schema>;

/**
 * Every refusal of a write, with its status: those of the map (MAP_REFUSALS) and these. None of them stored anything, and none is a
 * reason for a turn not to end.
 *
 * - `no_turn`: the session is in no turn now. It ended, or it was cut off.
 * - `not_main`: a subagent asked. The turn is its session's.
 * - `unproven_turn`: nothing shows which turn asks, or that this one does.
 */
export const MAP_CARD_REFUSALS = { not_main: 403, no_turn: 409, unproven_turn: 409 } as const;
const REFUSALS = { ...MAP_REFUSALS, ...MAP_CARD_REFUSALS };
export type MapCardRefusal = keyof typeof REFUSALS;
export const map_card_error_schema = z
  .strictObject({
    ok: z.literal(false),
    code: z.enum(Object.keys(REFUSALS) as [MapCardRefusal, ...MapCardRefusal[]]),
    error: map_error_reply_schema.shape.error,
    reason: z.enum(MAP_SCOPE_REASONS).optional(),
  })
  .refine(({ code, reason }) => (code === 'unplaced') === (reason !== undefined), { path: ['reason'], message: 'an unplaced project, and no other refusal, comes with why' });
export type MapCardError = z.infer<typeof map_card_error_schema>;

/** `POST /map {op: 'card'}`: one result, whoever wrote it, with the sources that it cites. A run that nobody opened has none yet. */
export const map_card_request_schema = z.strictObject({ op: z.literal('card'), project: map_project_id_schema, card: result_id_schema });
export type MapCardRequest = z.infer<typeof map_card_request_schema>;

/** 200 for `card`. A record that it cites is in `absent` as `elsewhere`: it is a card, or a page, of its own. */
export const map_card_reply_schema = z
  .strictObject({
    project: map_project_schema,
    card: map_result_schema,
    sources: z.array(map_source_schema).max(MAP_EVIDENCE_MAX),
    absent: z.array(map_absent_schema).max(MAP_EVIDENCE_MAX),
  })
  .superRefine(({ project, card, sources, absent }, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    if (card.project !== project.id) return issue(['card', 'project'], 'one project at a time');
    const other = sources.findIndex((source) => source.project !== project.id);
    if (other !== -1) return issue(['sources', other, 'project'], 'one project at a time');
    const held = [...sources, ...absent].map(({ id }) => id);
    if (!distinct(held)) return issue(['absent'], 'a thing is there once, or absent');
    const lost = card.evidence.findIndex((ref) => !held.includes(ref));
    if (lost !== -1) return issue(['card', 'evidence', lost], 'in the reply, or in its absent');
  });
export type MapCardReply = z.infer<typeof map_card_reply_schema>;

// ── How a card stands, and the conversation it is of ──────────────────────────────────────────────────────────

const at_schema = z.int().min(0).max(MAP_REV_MAX);
const count_schema = z.int().min(0).max(MAP_REV_MAX);
const standing_schema = z.enum(MAP_CARD_STANDINGS);
const turn_source_schema = map_source_schema.refine(({ locator }) => locator.kind === 'turn', { path: ['locator', 'kind'], message: 'a turn' });

/** What settled a card: the saved report or the verified merge of its step, or that its turn is over. */
export const MAP_CARD_ENDS = ['report', 'merge', 'turn'] as const;
export type MapCardEnd = (typeof MAP_CARD_ENDS)[number];
/**
 * Why a card is provisional. `turn`: nothing shows that its turn is over. `step`: its step is still open. `unindexed`: the session
 * ledger does not have the turn yet. `ledger`: that cannot be read. `open_pr`: the step closed while its pull request was open.
 * `other_commit`: what was merged is not the commit that the card or the close names. `unproven`: the step closed with no report or
 * merge that holds. `abandoned`: the step was. `unread`: its run cannot be read. `full`: the map had no room.
 */
export const MAP_CARD_WAITS = ['turn', 'step', 'unindexed', 'ledger', 'open_pr', 'other_commit', 'unproven', 'abandoned', 'unread', 'full'] as const;
export type MapCardWait = (typeof MAP_CARD_WAITS)[number];
/** What is wrong since with what settled it. The card stays as it was: `changed`, `removed`, or it cannot be read. */
export const MAP_CARD_DOUBTS = ['changed', 'removed', 'unreadable'] as const;
export type MapCardDoubt = (typeof MAP_CARD_DOUBTS)[number];

/** `source` is what settled it. */
export const map_card_ending_schema = z
  .strictObject({ standing: standing_schema, by: z.enum(MAP_CARD_ENDS).nullable(), source: map_source_id_schema.nullable(), wait: z.enum(MAP_CARD_WAITS).nullable(), doubt: z.enum(MAP_CARD_DOUBTS).nullable() })
  .refine(({ standing, by }) => (standing === 'settled') === (by !== null), { path: ['by'], message: 'a settled card, and no other, says what settled it' })
  .refine(({ by, source }) => (by === null) === (source === null), { path: ['source'], message: 'what settled it is a source' })
  .refine(({ standing, wait }) => (standing === 'settled') === (wait === null), { path: ['wait'], message: 'a provisional card, and no other, says what it waits for' })
  .refine(({ standing, doubt }) => standing === 'settled' || doubt === null, { path: ['doubt'], message: 'only what settled a card can be in doubt' });
export type MapCardEnding = z.infer<typeof map_card_ending_schema>;

/** A card in a list. `standing` null: its words were removed. */
export const map_card_row_schema = z.strictObject({ id: result_id_schema, rev: said.rev, title: said.title, standing: standing_schema.nullable(), effective_at: said.effective_at, observed_at: said.observed_at });
export type MapCardRow = z.infer<typeof map_card_row_schema>;

/** `POST /map {op: 'session'}`: how a card stands, once it was settled if it can be, and what else its conversation left. */
export const map_card_session_request_schema = z.strictObject({ op: z.literal('session'), project: map_project_id_schema, card: result_id_schema });
export type MapCardSessionRequest = z.infer<typeof map_card_session_request_schema>;
/**
 * 200 for `session`. `ending` null: the card's words were removed, so nothing can be said of it. The rest is read off the session
 * ledger, and `coverage` says whether it could be. `turns` counts those of the conversation, over every file that it was resumed in
 * (`resumed`), and `place` is this one's. `cards` are the cards of this project that those turns left, in the order of the turns. A
 * turn that left none is only counted: nobody read what it said. `cut`: there are more cards than are here.
 */
export const map_card_session_reply_schema = z
  .strictObject({
    project: map_project_schema,
    card: result_id_schema,
    source: turn_source_schema,
    ending: map_card_ending_schema.nullable(),
    coverage: map_coverage_schema,
    turns: count_schema,
    place: count_schema.min(1).nullable(),
    resumed: count_schema,
    asked_at: at_schema.nullable(),
    ended_at: at_schema.nullable(),
    cards: z.array(map_card_row_schema).max(MAP_PAGE_MAX),
    cut: z.boolean(),
  })
  .superRefine(({ project, card, source, coverage, turns, place, cards }, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    if (source.project !== project.id) return issue(['source', 'project'], 'one project at a time');
    if ((coverage.state === 'covered' || coverage.state === 'partial') !== (place !== null)) return issue(['place'], 'a turn that was found has its place, and no other');
    if (place !== null && place > turns) return issue(['place'], 'one of the turns');
    if (!distinct(cards.map(({ id }) => id))) return issue(['cards'], 'a card is there once');
    if (!cards.some(({ id }) => id === card)) return issue(['cards'], 'the card that was asked about is one of them');
  });
export type MapCardSessionReply = z.infer<typeof map_card_session_reply_schema>;

// ── The messages of a turn ────────────────────────────────────────────────────────────────────────────────────

/** Messages of a turn that are shown, the last ones. */
export const MAP_TURN_MESSAGES_MAX = 40;
/** Whose a message is. `machine`: a notification or a summary. `peer`: another agent. */
export const MAP_TURN_ROLES = ['human', 'agent', 'machine', 'peer'] as const;
/** `POST /map {op: 'words'}`: what was said in a turn that left a card. The operator's alone, and it is stored nowhere. */
export const map_turn_words_request_schema = z.strictObject({ op: z.literal('words'), project: map_project_id_schema, source: map_source_id_schema });
export type MapTurnWordsRequest = z.infer<typeof map_turn_words_request_schema>;
/** `seq` is the message's place in its conversation file. `cut`: of a message, there is more of it. Of the reply, there are older ones. */
export const map_turn_message_schema = z.strictObject({ seq: count_schema, role: z.enum(MAP_TURN_ROLES), at: at_schema.nullable(), text: words_schema, cut: z.boolean() });
export type MapTurnMessage = z.infer<typeof map_turn_message_schema>;
export const map_turn_words_reply_schema = z
  .strictObject({ project: map_project_schema, source: turn_source_schema, coverage: map_coverage_schema, messages: z.array(map_turn_message_schema).max(MAP_TURN_MESSAGES_MAX), cut: z.boolean() })
  .superRefine(({ project, source, coverage, messages }, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    if (source.project !== project.id) return issue(['source', 'project'], 'one project at a time');
    if (messages.length > 0 && coverage.state !== 'covered' && coverage.state !== 'partial') return issue(['messages'], 'only a turn that was read has words');
    const late = messages.findIndex(({ seq }, i) => i > 0 && seq <= messages[i - 1]!.seq);
    if (late !== -1) return issue(['messages', late, 'seq'], 'oldest first');
  });
export type MapTurnWordsReply = z.infer<typeof map_turn_words_reply_schema>;

// ── The cards of a project ────────────────────────────────────────────────────────────────────────────────────

const filter_schema = said.title;
/**
 * `POST /map {op: 'cards'}`: the cards that turns of a project left, newest first. `title` is a part of it, whatever the case. `since`
 * and `until` hold what happened then, both ends included, or when the map learned of it if nobody recorded that. `evidence` is what a card cites: an id
 * of the map, a run, a step, a decision, a conversation or a turn, or the start of a commit or a digest. A further page names the
 * `rev` of the first.
 */
export const map_cards_request_schema = z
  .strictObject({
    op: z.literal('cards'),
    project: map_project_id_schema,
    title: filter_schema.nullable(),
    evidence: filter_schema.nullable(),
    since: at_schema.nullable(),
    until: at_schema.nullable(),
    limit: z.int().min(1).max(MAP_PAGE_MAX).default(MAP_PAGE_DEFAULT),
    rev: said.rev.optional(),
    before: said.rev.optional(),
  })
  .refine(({ since, until }) => since === null || until === null || since <= until, { path: ['until'], message: 'not before it starts' })
  .refine(({ rev, before }) => before === undefined || (rev !== undefined && before <= rev), { path: ['before'], message: 'a further page is of the revision of the first' });
export type MapCardsRequest = z.infer<typeof map_cards_request_schema>;
/** 200 for `cards`. `next_before` can be older than the last card, as in a search: that far the page looked. */
export const map_cards_reply_schema = z
  .strictObject({ project: map_project_schema, rev: count_schema, cards: z.array(map_card_row_schema).max(MAP_PAGE_MAX), next_before: said.rev.nullable() })
  .superRefine(({ rev, cards, next_before }, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    for (const [i, card] of cards.entries()) {
      if (card.rev > rev) return issue(['cards', i, 'rev'], 'newer than the view');
      if (i > 0 && card.rev >= cards[i - 1]!.rev) return issue(['cards', i, 'rev'], 'newest first');
    }
    if (!distinct(cards.map(({ id }) => id))) return issue(['cards'], 'a card is there once');
    if (next_before !== null && next_before > (cards.at(-1)?.rev ?? rev)) return issue(['next_before'], 'no newer than the last card');
  });
export type MapCardsReply = z.infer<typeof map_cards_reply_schema>;

/** The ops of `/map` that this file has, who may ask each (as MAP_OPS says it), and its reply. */
export const MAP_CARD_OPS = { card: 'reader', session: 'reader', cards: 'reader', words: 'operator' } as const;
export const map_card_requests = { card: map_card_request_schema, session: map_card_session_request_schema, cards: map_cards_request_schema, words: map_turn_words_request_schema } as const;
export const map_card_replies = { card: map_card_reply_schema, session: map_card_session_reply_schema, cards: map_cards_reply_schema, words: map_turn_words_reply_schema } as const;
