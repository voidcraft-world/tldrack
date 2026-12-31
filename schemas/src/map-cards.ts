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
 */
import { z } from 'zod';

import { finding_link_schema, finding_submission_id_schema } from './findings.ts';
import {
  MAP_EVIDENCE_MAX,
  MAP_REFUSALS,
  MAP_SCOPE_REASONS,
  map_absent_schema,
  map_card_next_schema,
  map_error_reply_schema,
  map_project_id_schema,
  map_project_schema,
  map_record_id_schema,
  map_ref_schema,
  map_result_schema,
  map_source_schema,
} from './project-map.ts';

export const MAP_CARD_ROUTE = '/turn/result';
/** What a writer may cite: the bridge adds the turn itself, and the step or the run it was for. */
export const MAP_CARD_EVIDENCE_MAX = 18;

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
