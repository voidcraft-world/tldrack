/**
 * The project map: what a project's work led to, who decided what about it, and which questions are open, each with the
 * source that shows it. This file owns the shapes, the bounds and the truth rules between them.
 * `bridge/tldrack/project_map/wire.py` is its Python twin. One exchange defines both: tests/fixtures/project-map.json.
 *
 * What there is:
 *
 * - **A source** (`SourceRef`) is a thing that can be opened and checked: a run, its step, a saved report, a merge, a decision
 *   in the inbox, a plan step, a turn or a file. The map points at it and never replaces it.
 * - **A record** is what the map says: a *result*, a *decision* or an *idea*. It cites its evidence by id.
 * - **An edge** joins two of these, and says how that is known.
 * - **A selection** is what the operator has open: one source or record, and the time it is seen from.
 *
 * The rules:
 *
 * - **One project at a time.** Every source, record and edge names its project, and a reply holds one project's alone. A
 *   source's id is made of the project and the locator, so the same path in two projects is two sources. An id of another
 *   project is answered as one that does not exist (`unknown_ref`).
 * - **A result says what proves it.** A `report` is its saved bytes, and may have no commit. A `merge` is a head that was
 *   verified as merged. Everything else is a `claim`: a turn that says it is done, a closed step whose pull request is still open.
 * - **Only the operator answers a question.** An agent's words are a question, a claim or a `proposed` idea. The same holds
 *   for a `confirmed` edge, and for each state of an idea after `proposed`.
 * - **An edge is what it joins** (`map_edge_key`). Its id is made of the project, the relation and the two ends, in that order, and
 *   of nothing else. So two things are joined once in each way, a guess and what the operator makes of it are one edge at two
 *   revisions, and a run that is read again finds the edge it made. The store refuses another id. A reader does not check it.
 * - **How a link is known is part of it.** `exact` was stored by whoever made it. `suggested` was guessed, and one of several
 *   candidates is a guess too. `confirmed` is a suggestion that the operator accepted.
 * - **A branch closes with a scope and a reason** (`map_can_settle`): a proven result or the operator's answer that says where
 *   it holds and why. A merge alone closes nothing.
 * - **Missing is not unavailable, and neither is an open question.** `missing`: the place was read, and it is not there.
 *   `unavailable`: the place could not be read, so nothing is known. A question is `open` only when every place that could hold
 *   its answer was read (`map_question_standing`). Else it is `unknown`.
 * - **Nothing is dropped in silence.** Whatever a reply names and does not hold is in its `absent`, with why.
 * - **Two dates.** `effective_at` is when it happened, null when nobody recorded that. `observed_at` is when the rack learned
 *   of it, and it stays when the map is built again. A view of the past goes by `observed_at`: what was not known yet is not in it.
 *   A writer that reads a time off another clock, such as GitHub's, caps it at `observed_at`.
 * - **A revision is of the project.** Each change takes the next one, so no two records share one. A source has its own
 *   `revision`: the commit or the digest of what was read.
 *
 * Everything here is strict, replies too, which other wires are not. A reader that dropped a field it does not know could
 * show a claim without what qualifies it. Text is data someone else wrote: whoever draws it escapes it, and a refusal never quotes it.
 * A writer cleans and cuts a text before it stores it (MAP_TEXT_RE, MAP_TEXT_MAX).
 *
 * A request is a JSON body, reads included, so that no title or path is in a URL: `POST /map` takes each of them, and `GET /map` is
 * `projects` alone. It never says who asks: that is the pane's or the decision secret's to prove. Every time is in whole seconds
 * since the epoch, on the bridge's clock.
 */
import { z } from 'zod';

import { FINDING_ERROR_MAX, FINDING_REVISION_RE, FINDING_STAMP_RE, finding_link_schema, finding_paged, finding_submission_id_schema, finding_text_schema } from './finding-parts.ts';
import { PLAN_ID, PLAN_KEY } from './plan.ts';
import { MAP_PROJECT_ID_RE, MAP_RECORD_ID_RE } from './project-map-ids.ts';
import { session_lineage_schema } from './session-lineage.ts';

// ── Bounds ────────────────────────────────────────────────────────────────────────────────────────────────────

/** Every op of the map, as its JSON body. */
export const MAP_ROUTE = '/map';
/** Characters in a title, a label or a name: one line. */
export const MAP_LINE_MAX = 200;
/** Characters in any other text. The inbox takes as many for a question and for its answer. */
export const MAP_TEXT_MAX = 2000;
/** Characters of a source shown at once. */
export const MAP_EXCERPT_MAX = 8000;
export const MAP_PATH_MAX = 400;
export const MAP_SCOPE_PATHS_MAX = 20;
/** Sources or records that one record or edge cites. */
export const MAP_EVIDENCE_MAX = 20;
/** The largest revision and the last second a reader accepts: past it a JS number is no longer exact. */
export const MAP_REV_MAX = Number.MAX_SAFE_INTEGER;
/** Projects the operator may enroll, and so all of them in one reply. */
export const MAP_PROJECTS_MAX = 100;
/** Records in one page. */
export const MAP_PAGE_DEFAULT = 25;
export const MAP_PAGE_MAX = 100;
/** What comes with one page: sources, edges, and ids that are absent, each. */
export const MAP_REPLY_MAX = 1000;
/** Records that one page of a search looks through. */
export const MAP_SEARCH_LOOK_MAX = 2000;
/** A request's body, in UTF-8 bytes. */
export const MAP_BODY_MAX_BYTES = 64 * 1024;

// ── Ids and text ──────────────────────────────────────────────────────────────────────────────────────────────

export { MAP_PROJECT_ID_RE, MAP_RECORD_ID_RE };
/** The start of the SHA-256 of `map_source_key`, so an index that is built again gives a source the same id. */
export const MAP_SOURCE_ID_RE = /^src-[0-9a-f]{16}$/;
/** The start of the SHA-256 of `map_edge_key`. */
export const MAP_EDGE_ID_RE = /^edge-[0-9a-f]{12}$/;
export const MAP_COMMIT_RE = /^[0-9a-f]{40}$/;
export const MAP_DIGEST_RE = /^sha256:[0-9a-f]{64}$/;
export const MAP_RUN_RE = /^R\d{4}-[0-9a-f]{4}$/;
export const MAP_STEP_RE = /^[A-Za-z][A-Za-z0-9_-]{0,15}$/;
/** A decision's key in the inbox. */
export const MAP_DECISION_KEY_RE = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$/;
/** A repository's key: a directory's name and a hash. `lessons.ts` has the same, and importing it would put that wire on the map's page. */
export const MAP_REPOSITORY_RE = /^[a-z0-9]+(?:-[a-z0-9]+)*-[0-9a-f]{8}$/;
/** A path from the repository's root. Not absolute (`/`, `~`, a drive letter), no backslash, and no segment is empty, `.` or `..`. */
export const MAP_PATH_RE = /^(?!~|[A-Za-z]:)(?!.*\\)(?!(?:.*\/)?\.{0,2}(?:\/|$)).+$/;
/**
 * Text with line breaks and tabs, and no other control character. The characters that turn the direction of a text around are
 * refused too: with them a quote can read as something it does not say.
 */
export const MAP_TEXT_RE = /^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069\ufeff]*$/;

const distinct = (values: readonly unknown[]) => new Set(values).size === values.length;

const text_schema = (max: number) => finding_text_schema(max * 4).regex(MAP_TEXT_RE).refine((text) => [...text].length <= max, `at most ${max} characters`);
const line_schema = (max: number) => text_schema(max).refine((text) => !/[\t\n\r]/.test(text) && text === text.trim(), 'one line, trimmed');
const words_schema = text_schema(MAP_TEXT_MAX);
const title_schema = line_schema(MAP_LINE_MAX);
const path_schema = line_schema(MAP_PATH_MAX).regex(MAP_PATH_RE);
const at_schema = z.int().min(0).max(MAP_REV_MAX);
const rev_schema = z.int().min(1).max(MAP_REV_MAX);

export const map_project_id_schema = z.string().regex(MAP_PROJECT_ID_RE);
export const map_source_id_schema = z.string().regex(MAP_SOURCE_ID_RE);
export const map_record_id_schema = z.string().regex(MAP_RECORD_ID_RE);
export const map_idea_id_schema = map_record_id_schema.startsWith('idea-');
/** What can be cited, joined or selected. */
export const map_ref_schema = z.union([map_source_id_schema, map_record_id_schema]);
const evidence_schema = z.array(map_ref_schema).max(MAP_EVIDENCE_MAX).refine(distinct, 'evidence is cited once');

export const MAP_NODE_KINDS = ['source', 'result', 'decision', 'idea'] as const;
export type MapNodeKind = (typeof MAP_NODE_KINDS)[number];
/** What an id is of. */
export function map_node_kind(ref: string): MapNodeKind {
  const prefix = ref.slice(0, ref.lastIndexOf('-'));
  return MAP_NODE_KINDS.find((kind) => kind === prefix) ?? 'source';
}

// ── A project, an actor, a scope ──────────────────────────────────────────────────────────────────────────────

/** An enrolled project. The label is for the operator's eyes: two projects may share one. */
export const map_project_schema = z.strictObject({ id: map_project_id_schema, label: title_schema });
export type ProjectRef = z.infer<typeof map_project_schema>;

/**
 * Why nobody can say for sure which repository a project is. `unavailable`: the worktree plugin does not answer. `no_repository`:
 * there is none at its path. `not_served`: the plugin does not serve it. `ambiguous`: several fit. `moved`: it is not where it was,
 * or another one is there. `taken`: another project is this repository.
 */
export const MAP_SCOPE_REASONS = ['unavailable', 'no_repository', 'not_served', 'ambiguous', 'moved', 'taken'] as const;
/** A repository as the worktree plugin names it. A request never has a path: the bridge looks it up by this. */
const repository_schema = z.string().max(MAP_LINE_MAX).regex(MAP_REPOSITORY_RE);
/**
 * An enrolled project as only the operator sees it, also while it is off. `rev` is that of these settings, and of nothing that is
 * recorded. `standing`: why it cannot be read now, or null. `repository` is null once another one took its place.
 */
export const map_enrolled_schema = z.strictObject({
  kind: z.literal('project'),
  id: map_project_id_schema,
  label: title_schema,
  enabled: z.boolean(),
  rev: rev_schema,
  repository: repository_schema.nullable(),
  standing: z.enum(MAP_SCOPE_REASONS).nullable(),
  enrolled_at: at_schema,
});
export type MapEnrolled = z.infer<typeof map_enrolled_schema>;
/** A repository that can be enrolled. */
export const map_repository_schema = z.strictObject({ key: repository_schema, label: title_schema });
export type MapRepository = z.infer<typeof map_repository_schema>;

/**
 * Who did it, as the bridge proved it, and never as a request said it. A session is its lineage; the name is what it was
 * called then. `bridge`: read off what is stored. `unknown`: a name with no lineage is all that is left, which identifies nobody.
 */
export const MAP_ACTOR_KINDS = ['operator', 'session', 'bridge', 'unknown'] as const;
export const map_session_actor_schema = z.strictObject({ kind: z.literal('session'), lineage: session_lineage_schema.shape.id, name: title_schema });
export const map_actor_schema = z.discriminatedUnion('kind', [
  z.strictObject({ kind: z.literal('operator') }),
  map_session_actor_schema,
  z.strictObject({ kind: z.literal('bridge') }),
  z.strictObject({ kind: z.literal('unknown') }),
]);
export type MapActor = z.infer<typeof map_actor_schema>;

/**
 * Where something holds: in these files, at this commit, under these conditions. At least one of the three.
 * A path of a merged result can be a directory: owned by `bridge/tldrack/project_map/merge_scope.py`, see the note there.
 */
export const map_scope_schema = z
  .strictObject({
    paths: z.array(path_schema).max(MAP_SCOPE_PATHS_MAX).refine(distinct, 'a path is there once'),
    revision: z.string().regex(MAP_COMMIT_RE).nullable(),
    conditions: words_schema.nullable(),
  })
  .refine(({ paths, revision, conditions }) => paths.length > 0 || revision !== null || conditions !== null, 'a scope says something');
export type MapScope = z.infer<typeof map_scope_schema>;

// ── Coverage ──────────────────────────────────────────────────────────────────────────────────────────────────

/**
 * What a look at a place came to. `covered`: it was read. `partial`: it was read, and there is more. `missing`: it was read, and
 * what was looked for is not there. `unavailable`: it was not read, so nothing is known.
 */
export const MAP_COVERAGE_STATES = ['covered', 'partial', 'missing', 'unavailable'] as const;
export type MapCoverageState = (typeof MAP_COVERAGE_STATES)[number];

/**
 * Why, by state. `covered` needs no reason.
 *
 * - `limit`: a bound was reached. `older_unread`: what is older has no read of its own.
 * - `none_recorded`: nobody stored one. `removed`: it was there once.
 * - `off`: its switch is. `no_scoped_read`: no read of it keeps to one project. `unproven_scope`: nobody can tell which project
 *   it is of. `unreadable`: the read failed. `not_checked`: this reply did not look.
 */
export const MAP_COVERAGE_REASONS = {
  covered: [],
  partial: ['limit', 'older_unread'],
  missing: ['none_recorded', 'removed'],
  unavailable: ['off', 'no_scoped_read', 'unproven_scope', 'unreadable', 'not_checked'],
} as const satisfies Readonly<Record<MapCoverageState, readonly string[]>>;
export type MapCoverageReason = (typeof MAP_COVERAGE_REASONS)[MapCoverageState][number];
const reason_code_schema = z.enum(Object.values(MAP_COVERAGE_REASONS).flat() as [MapCoverageReason, ...MapCoverageReason[]]);

const explains = (state: MapCoverageState, reason: MapCoverageReason | null) => {
  const reasons: readonly string[] = MAP_COVERAGE_REASONS[state];
  return reason === null ? reasons.length === 0 : reasons.includes(reason);
};
const EXPLAINED = { path: ['reason'], message: 'a reason of its state, and none when it was covered' };

export const map_coverage_schema = z
  .strictObject({ state: z.enum(MAP_COVERAGE_STATES), reason: reason_code_schema.nullable() })
  .refine(({ state, reason }) => explains(state, reason), EXPLAINED);
export type MapCoverage = z.infer<typeof map_coverage_schema>;

// ── A source ──────────────────────────────────────────────────────────────────────────────────────────────────

const run_schema = z.string().regex(MAP_RUN_RE);
const step_schema = z.string().regex(MAP_STEP_RE);

/**
 * Where a source is. A step's id repeats in other runs, so its run comes with it. A plan's step is not a run's step, and a plan's
 * key is of one path: two mirrors of one plan are two sources. A turn is named by its conversation, never by a session's name.
 */
export const MAP_SOURCE_KINDS = ['run', 'step', 'report', 'merge', 'decision', 'plan_step', 'turn', 'file'] as const;
export type MapSourceKind = (typeof MAP_SOURCE_KINDS)[number];
export const map_locator_schema = z.discriminatedUnion('kind', [
  z.strictObject({ kind: z.literal('run'), run: run_schema }),
  z.strictObject({ kind: z.literal('step'), run: run_schema, step: step_schema }),
  z.strictObject({ kind: z.literal('report'), run: run_schema, step: step_schema }),
  z.strictObject({ kind: z.literal('merge'), run: run_schema, step: step_schema }),
  z.strictObject({ kind: z.literal('decision'), decision: z.string().regex(MAP_DECISION_KEY_RE) }),
  z.strictObject({ kind: z.literal('plan_step'), plan: z.string().regex(PLAN_KEY), step: z.string().regex(PLAN_ID) }),
  z.strictObject({ kind: z.literal('turn'), conversation: session_lineage_schema.shape.id, turn: z.string().regex(FINDING_STAMP_RE) }),
  z.strictObject({ kind: z.literal('file'), path: path_schema }),
]);
export type MapLocator = z.infer<typeof map_locator_schema>;

/** The fields of each kind's locator, in the order `map_source_key` writes them. */
export const MAP_LOCATOR_FIELDS = {
  run: ['run'],
  step: ['run', 'step'],
  report: ['run', 'step'],
  merge: ['run', 'step'],
  decision: ['decision'],
  plan_step: ['plan', 'step'],
  turn: ['conversation', 'turn'],
  file: ['path'],
} as const satisfies Readonly<Record<MapSourceKind, readonly string[]>>;

/**
 * What a source's id is the digest of. The project is in it, so an id says nothing about another project. The digest is the one
 * check this file cannot make: a browser hashes only asynchronously. The bridge makes it.
 */
export function map_source_key(project: string, locator: MapLocator): string {
  const values = locator as Readonly<Record<string, string>>;
  return JSON.stringify([project, locator.kind, ...MAP_LOCATOR_FIELDS[locator.kind].map((name) => values[name])]);
}

/** The kinds whose bytes can be named, and how. One of these that was read says which bytes it was. */
export const MAP_PINNED_BY: Readonly<Partial<Record<MapSourceKind, 'digest' | 'commit'>>> = { report: 'digest', merge: 'commit', file: 'commit' };
const pins = (kind: MapSourceKind, revision: string) => {
  const by = MAP_PINNED_BY[kind];
  return by === undefined || (by === 'digest' ? MAP_DIGEST_RE : MAP_COMMIT_RE).test(revision);
};

const was_read = ({ state }: MapCoverage) => state === 'covered' || state === 'partial';
const NOT_YET = { path: ['effective_at'], message: 'nothing is known before it happened' };
const happened = ({ effective_at, observed_at }: { effective_at: number | null; observed_at: number }) => effective_at === null || effective_at <= observed_at;

/** That the lead gave up a step of its run, when, and why in the lead's words. Null: nobody recorded that. It is no result, and no decision of the operator's. */
export const map_abandoned_schema = z.strictObject({ at: at_schema.nullable(), reason: words_schema.nullable() });

export const map_source_schema = z
  .strictObject({
    id: map_source_id_schema,
    project: map_project_id_schema,
    locator: map_locator_schema,
    title: title_schema,
    /** What was read when it was cited. Null: nothing pins it, so what it says may have changed since. */
    revision: z.string().regex(FINDING_REVISION_RE).nullable(),
    /** What it is at now. Null: nobody can tell. */
    latest: z.string().regex(FINDING_REVISION_RE).nullable(),
    observed_at: at_schema,
    effective_at: at_schema.nullable(),
    coverage: map_coverage_schema,
    /** Only on a step that its lead abandoned. */
    abandoned: map_abandoned_schema.optional(),
  })
  .refine(happened, NOT_YET)
  .refine(({ locator, coverage, revision }) => (revision === null ? MAP_PINNED_BY[locator.kind] === undefined || !was_read(coverage) : pins(locator.kind, revision)), {
    path: ['revision'],
    message: 'a report that was read has its digest, a merge or a file its commit',
  })
  .refine(({ locator, coverage, latest }) => latest === null || (was_read(coverage) && pins(locator.kind, latest)), { path: ['latest'], message: 'only a source that was read says what it is at' })
  .refine(({ locator, abandoned, observed_at }) => abandoned === undefined || (locator.kind === 'step' && (abandoned.at ?? 0) <= observed_at), { path: ['abandoned'], message: 'only a step is abandoned, once it happened' });
export type SourceRef = z.infer<typeof map_source_schema>;

export type MapFreshness = 'same' | 'changed' | 'unknown';
/** Whether a source still is what was cited. A recorded fact may be stale, and that nobody can tell is not that it is fresh. */
export function map_freshness({ revision, latest }: Pick<SourceRef, 'revision' | 'latest'>): MapFreshness {
  if (revision === null || latest === null) return 'unknown';
  return revision === latest ? 'same' : 'changed';
}

// ── The records ───────────────────────────────────────────────────────────────────────────────────────────────

const fact_fields = {
  project: map_project_id_schema,
  /** The project's revision that made it what it is. */
  rev: rev_schema,
  /** What it is about, in one line. Of a decision or an idea: the question. */
  title: title_schema,
  observed_at: at_schema,
  effective_at: at_schema.nullable(),
  /** Who made it what it is now. */
  actor: map_actor_schema,
  /** Null: nobody said where it holds. */
  scope: map_scope_schema.nullable(),
  /** Why, in the words of whoever said it. */
  reason: words_schema.nullable(),
  /** What would be a reason to look again. */
  revisit: words_schema.nullable(),
  evidence: evidence_schema,
};
const of_kind = (kind: Exclude<MapNodeKind, 'source'>) => map_record_id_schema.startsWith(`${kind}-`);
const OWN_PROOF = { path: ['evidence'], message: 'nothing is its own evidence' };
const cites_others = ({ id, evidence }: { id: string; evidence: readonly string[] }) => !evidence.includes(id);

export const MAP_PROOF_KINDS = ['report', 'merge', 'claim'] as const;
/** Its saved bytes. `commit` is the one it says it looked at. Null: it names none, and it is a report all the same. */
export const map_report_proof_schema = z.strictObject({ kind: z.literal('report'), digest: z.string().regex(MAP_DIGEST_RE), commit: z.string().regex(MAP_COMMIT_RE).nullable() });
/** A head that was verified as merged. One that was delivered by hand, before merges were stored, may name neither its pull request nor its commit. */
export const map_merge_proof_schema = z
  .strictObject({ kind: z.literal('merge'), head: z.string().regex(MAP_COMMIT_RE), commit: z.string().regex(MAP_COMMIT_RE).nullable(), pr: finding_link_schema.nullable(), by_hand: z.boolean() })
  .refine(({ pr, by_hand }) => pr !== null || by_hand, { path: ['pr'], message: 'a merge has its pull request, unless it was delivered by hand' });
/** Somebody says so. `pr` may be open, closed or anything else: it is no proof. */
export const map_claim_proof_schema = z.strictObject({ kind: z.literal('claim'), pr: finding_link_schema.nullable() });
export const map_proof_schema = z.discriminatedUnion('kind', [map_report_proof_schema, map_merge_proof_schema, map_claim_proof_schema]);
export type MapProof = z.infer<typeof map_proof_schema>;

/**
 * How a card stands. `provisional`: the turn that wrote it, or the step it was for, had not ended when it was written. `settled`: the
 * bridge has seen it end since. A session only ever leaves the first.
 */
export const MAP_CARD_STANDINGS = ['provisional', 'settled'] as const;
/** What there is to decide next. `changes`: the decision that a further check would change. `unless`: the outcome that would make it unnecessary. */
export const map_card_next_schema = z.strictObject({ decision: words_schema, changes: words_schema.nullable(), unless: words_schema.nullable() });
/** What only the turn that did the work can say of it, beside the result's own `outcome` and `limits`. `next` null: nothing is left to decide. */
export const map_card_schema = z.strictObject({ standing: z.enum(MAP_CARD_STANDINGS), how: words_schema, next: map_card_next_schema.nullable() });
export type MapCard = z.infer<typeof map_card_schema>;

export const map_result_schema = z
  .strictObject({
    id: of_kind('result'),
    kind: z.literal('result'),
    ...fact_fields,
    proof: map_proof_schema,
    /** Null: the source does not say it in a form that can be quoted. */
    outcome: words_schema.nullable(),
    /** Its weakest point: what it does not show. */
    limits: words_schema.nullable(),
    /** There when a turn wrote this result itself (`map-cards.ts`). Null: it did, and its words were removed since. */
    card: map_card_schema.nullable().optional(),
  })
  .refine(happened, NOT_YET)
  .refine(cites_others, OWN_PROOF)
  .refine(({ proof, evidence }) => proof.kind === 'claim' || evidence.length > 0, { path: ['evidence'], message: 'a proven result names its source' });
export type Result = z.infer<typeof map_result_schema>;

/** As the inbox has them. A question put off is still `asked`. `withdrawn`: its asker took it back. */
export const MAP_DECISION_STATES = ['asked', 'answered', 'dismissed', 'withdrawn'] as const;
export type MapDecisionState = (typeof MAP_DECISION_STATES)[number];
/** The states that only the operator can leave a decision in. */
export const MAP_OPERATOR_DECIDED = ['answered', 'dismissed'] as const satisfies readonly MapDecisionState[];

const is_one_of = (names: readonly string[], value: string) => names.includes(value);
const OPERATOR_ONLY = { path: ['actor'], message: 'only the operator leaves it in this state' };

export const map_decision_schema = z
  .strictObject({
    id: of_kind('decision'),
    kind: z.literal('decision'),
    ...fact_fields,
    state: z.enum(MAP_DECISION_STATES),
    /** What came with the question. */
    detail: words_schema.nullable(),
    answer: words_schema.nullable(),
  })
  .refine(happened, NOT_YET)
  .refine(cites_others, OWN_PROOF)
  .refine(({ state, answer }) => (state === 'answered') === (answer !== null), { path: ['answer'], message: 'an answered decision, and no other, has an answer' })
  .refine(({ state, actor }) => !is_one_of(MAP_OPERATOR_DECIDED, state) || actor.kind === 'operator', OPERATOR_ONLY);
export type Decision = z.infer<typeof map_decision_schema>;

export const MAP_IDEA_STATES = ['proposed', 'open', 'parked', 'declined', 'settled'] as const;
export type MapIdeaState = (typeof MAP_IDEA_STATES)[number];
/** Set aside or closed, so it says why. */
export const MAP_IDEA_REASONED = ['parked', 'declined', 'settled'] as const satisfies readonly MapIdeaState[];
/** The operator's decisions about an idea: from which states, and to which. Each is a new event, and what was said before stays. */
export const MAP_IDEA_CHANGES = {
  accept: { proposed: 'open' },
  park: { proposed: 'parked', open: 'parked' },
  decline: { proposed: 'declined', open: 'declined', parked: 'declined' },
  settle: { open: 'settled', parked: 'settled' },
  reopen: { parked: 'open', declined: 'open', settled: 'open' },
} as const satisfies Readonly<Record<string, Partial<Record<MapIdeaState, MapIdeaState>>>>;
export type MapIdeaDecision = keyof typeof MAP_IDEA_CHANGES;
const IDEA_DECISIONS = Object.keys(MAP_IDEA_CHANGES) as [MapIdeaDecision, ...MapIdeaDecision[]];

/** The state a decision leaves an idea in, or null when it does not apply (`bad_transition`). */
export function map_idea_next(state: MapIdeaState, decision: MapIdeaDecision): MapIdeaState | null {
  const changes: Partial<Record<MapIdeaState, MapIdeaState>> = MAP_IDEA_CHANGES[decision];
  return changes[state] ?? null;
}
/** Whether a decision has to say why. */
export const map_idea_reasoned = (decision: MapIdeaDecision): boolean => Object.values(MAP_IDEA_CHANGES[decision]).some((state) => is_one_of(MAP_IDEA_REASONED, state));

const idea_fields = {
  detail: words_schema.nullable(),
  /** The smallest check that would answer it. */
  test: words_schema.nullable(),
  /** Whose it is, in the operator's words. A label, which identifies nobody. */
  owner: title_schema.nullable(),
  /** Where it was found. It stays when that source is gone. */
  origin: map_source_id_schema.nullable(),
};
export const map_idea_schema = z
  .strictObject({ id: map_idea_id_schema, kind: z.literal('idea'), ...fact_fields, state: z.enum(MAP_IDEA_STATES), ...idea_fields })
  .refine(happened, NOT_YET)
  .refine(cites_others, OWN_PROOF)
  .refine(({ state, reason }) => reason !== null || !is_one_of(MAP_IDEA_REASONED, state), { path: ['reason'], message: 'an idea that is set aside or closed says why' })
  .refine(({ state, scope }) => state !== 'settled' || scope !== null, { path: ['scope'], message: 'a settled idea says where that holds' })
  .refine(({ state, actor }) => state === 'proposed' || actor.kind === 'operator', OPERATOR_ONLY);
export type Idea = z.infer<typeof map_idea_schema>;

export const map_record_schema = z.discriminatedUnion('kind', [map_result_schema, map_decision_schema, map_idea_schema]);
export type MapRecord = z.infer<typeof map_record_schema>;

/** Whether a record can close a branch: it is proven, or the operator's answer, and it says where it holds and why. */
export function map_can_settle(record: MapRecord): boolean {
  if (record.scope === null || record.reason === null) return false;
  return record.kind === 'result' ? record.proof.kind !== 'claim' : record.kind === 'decision' && record.state === 'answered';
}

// ── An edge ───────────────────────────────────────────────────────────────────────────────────────────────────

/**
 * How `from_id` stands to `to_id`, and what each may be.
 *
 * - `part_of`: a step of its run, a report or a decision of its step. `delivers`: a run's step, the plan step it was for.
 * - `follows`: it came of the other. Work comes back to a question, so these may go round.
 * - `raises`: it left a question. `settles`: it closes one. `contradicts`: it speaks against the other.
 * - `replaces`: the newer one of two of a kind. The older one stays.
 */
export const MAP_RELATIONS = {
  part_of: { from: ['source'], to: ['source'] },
  delivers: { from: ['source'], to: ['source'] },
  follows: { from: ['result', 'decision', 'idea'], to: ['result', 'decision', 'idea'] },
  raises: { from: ['result', 'decision'], to: ['decision', 'idea'] },
  settles: { from: ['result', 'decision'], to: ['decision', 'idea'] },
  contradicts: { from: ['result', 'decision'], to: ['result', 'decision', 'idea'] },
  replaces: { from: ['result', 'decision', 'idea'], to: ['result', 'decision', 'idea'] },
} as const satisfies Readonly<Record<string, { from: readonly MapNodeKind[]; to: readonly MapNodeKind[] }>>;
export type MapRelation = keyof typeof MAP_RELATIONS;
/** The relations that cannot go round: nothing is part of itself, or newer than itself. */
export const MAP_ACYCLIC_RELATIONS = ['part_of', 'replaces'] as const satisfies readonly MapRelation[];

export const MAP_STANDINGS = ['exact', 'suggested', 'confirmed'] as const;
export type MapStanding = (typeof MAP_STANDINGS)[number];
/**
 * What an edge rests on, by its standing. `stored_id`, `report_digest` and `verified_merge` were stored with the work.
 * `title_id` is an id read off a step's title, from before steps stored one. `ambiguous`: it fits, and so does another.
 * `shared_terms`, `shared_path`: a hint. `proposed`: a session says so.
 */
export const MAP_BASES = {
  exact: ['stored_id', 'report_digest', 'verified_merge'],
  suggested: ['title_id', 'ambiguous', 'shared_terms', 'shared_path', 'proposed'],
  confirmed: ['operator'],
} as const satisfies Readonly<Record<MapStanding, readonly string[]>>;
export type MapBasis = (typeof MAP_BASES)[MapStanding][number];
/** Who can give an edge its standing. */
export const MAP_STANDING_ACTORS = { exact: ['bridge'], suggested: ['bridge', 'session'], confirmed: ['operator'] } as const satisfies Readonly<Record<MapStanding, ReadonlyArray<MapActor['kind']>>>;

export const map_edge_schema = z
  .strictObject({
    id: z.string().regex(MAP_EDGE_ID_RE),
    project: map_project_id_schema,
    rev: rev_schema,
    from_id: map_ref_schema,
    to_id: map_ref_schema,
    relation: z.enum(Object.keys(MAP_RELATIONS) as [MapRelation, ...MapRelation[]]),
    standing: z.enum(MAP_STANDINGS),
    basis: z.enum(Object.values(MAP_BASES).flat() as [MapBasis, ...MapBasis[]]),
    observed_at: at_schema,
    effective_at: at_schema.nullable(),
    actor: map_actor_schema,
    reason: words_schema.nullable(),
    evidence: evidence_schema,
  })
  .refine(happened, NOT_YET)
  .refine(({ relation, from_id }) => is_one_of(MAP_RELATIONS[relation].from, map_node_kind(from_id)), { path: ['from_id'], message: 'the relation cannot start there' })
  .refine(({ relation, to_id }) => is_one_of(MAP_RELATIONS[relation].to, map_node_kind(to_id)), { path: ['to_id'], message: 'the relation cannot end there' })
  .refine(({ from_id, to_id }) => from_id !== to_id, { path: ['to_id'], message: 'an edge joins two things' })
  .refine(({ relation, from_id, to_id }) => relation !== 'replaces' || map_node_kind(from_id) === map_node_kind(to_id), { path: ['to_id'], message: 'one replaces another of its kind' })
  .refine(({ standing, basis }) => is_one_of(MAP_BASES[standing], basis), { path: ['basis'], message: 'a basis of its standing' })
  .refine(({ standing, actor }) => is_one_of(MAP_STANDING_ACTORS[standing], actor.kind), { path: ['actor'], message: 'the bridge finds an exact link, and only the operator confirms one' });
export type Edge = z.infer<typeof map_edge_schema>;

/** What an edge's id is the digest of: its project and what it joins, and never how that is known. The bridge makes the digest. */
export function map_edge_key(project: string, { relation, from_id, to_id }: Pick<Edge, 'relation' | 'from_id' | 'to_id'>): string {
  return JSON.stringify([project, relation, from_id, to_id]);
}

/** Whether edges of one kind go round. Walked without recursion: a long chain is no reason to fail. */
export function map_goes_round(edges: ReadonlyArray<Pick<Edge, 'from_id' | 'to_id'>>): boolean {
  const waiting = new Map<string, number>();
  const next = new Map<string, string[]>();
  for (const { from_id, to_id } of edges) {
    waiting.set(from_id, waiting.get(from_id) ?? 0);
    waiting.set(to_id, (waiting.get(to_id) ?? 0) + 1);
    next.set(from_id, [...(next.get(from_id) ?? []), to_id]);
  }
  const free = [...waiting].filter(([, before]) => before === 0).map(([id]) => id);
  let left = waiting.size;
  while (free.length > 0) {
    left -= 1;
    for (const id of next.get(free.pop()!) ?? []) {
      const before = waiting.get(id)! - 1;
      waiting.set(id, before);
      if (before === 0) free.push(id);
    }
  }
  return left > 0;
}

// ── A selection, and what a request says ──────────────────────────────────────────────────────────────────────

/** `ref` null: the whole project. `known_at` null: everything known now. Else only what the rack knew by then. */
export const map_selection_schema = z.strictObject({ project: map_project_id_schema, ref: map_ref_schema.nullable(), known_at: at_schema.nullable() });
export type MapSelection = z.infer<typeof map_selection_schema>;

const project_of = { project: map_project_id_schema };
const limit_schema = z.int().min(1).max(MAP_PAGE_MAX).default(MAP_PAGE_DEFAULT);

/** The projects that are switched on, by name. A session is told of its own alone. */
export const map_projects_request_schema = z.strictObject({ op: z.literal('projects') });
/** Every enrolled project with its settings, and the repositories that could be one. */
export const map_enrolled_request_schema = z.strictObject({ op: z.literal('enrolled') });
/**
 * Make a project of a repository, switched on. Asked again, it is the same one as it is. Where a project's repository was and
 * another one is now, this is refused as `moved`: `anew` says that it is another project.
 */
export const map_enroll_request_schema = z.strictObject({ op: z.literal('enroll'), repository: repository_schema, label: title_schema, anew: z.boolean() });
/** Rename a project or switch it, at the `rev` of its settings that was read. Null leaves a setting as it is. */
export const map_configure_request_schema = z
  .strictObject({ op: z.literal('configure'), ...project_of, if_rev: rev_schema, label: title_schema.nullable(), enabled: z.boolean().nullable() })
  .refine(({ label, enabled }) => label !== null || enabled !== null, { path: ['enabled'], message: 'a change changes something' });
/** Say which repository a project is now, wherever it was before. */
export const map_reconcile_request_schema = z.strictObject({ op: z.literal('reconcile'), ...project_of, if_rev: rev_schema, repository: repository_schema });
/** The project's LEAD runs, the newest first. `before` is the last one of the page before: a run that starts meanwhile moves no page. */
export const map_runs_request_schema = z.strictObject({ op: z.literal('runs'), ...project_of, limit: limit_schema, before: map_source_id_schema.optional() });
/**
 * What there is about a selection, newest first. A further page names the `rev` of the first one and its `next_before`, so it
 * is a page of the same view whatever has changed since. Asking for the first page of something a run holds, as it is now, reads that
 * run again first: nothing else does.
 */
export const map_select_request_schema = z
  .strictObject({ op: z.literal('select'), ...map_selection_schema.shape, limit: limit_schema, rev: rev_schema.optional(), before: rev_schema.optional() })
  .refine(({ rev, before }) => before === undefined || (rev !== undefined && before <= rev), { path: ['before'], message: 'a further page is of the revision of the first' });
/** Trace one result at the same time and, from a card, the same revision. */
export const map_tree_request_schema = z.strictObject({ op: z.literal('tree'), ...map_selection_schema.shape, ref: of_kind('result'), rev: rev_schema.optional() });
/** One source, to check what it says. */
export const map_source_request_schema = z.strictObject({ op: z.literal('source'), ...project_of, source: map_source_id_schema });
/** One record as it stood at each revision, newest first. */
export const map_history_request_schema = z.strictObject({ op: z.literal('history'), ...project_of, record: map_record_id_schema, limit: limit_schema, before: rev_schema.optional() });
/**
 * The records with every word of `text` in what they say, whatever the case, newest first. It looks through what the map has read
 * and opens no run. A further page is asked for as one of `select` is.
 */
export const map_search_request_schema = z
  .strictObject({ op: z.literal('search'), ...project_of, text: title_schema, known_at: at_schema.nullable(), limit: limit_schema, rev: rev_schema.optional(), before: rev_schema.optional() })
  .refine(({ rev, before }) => before === undefined || (rev !== undefined && before <= rev), { path: ['before'], message: 'a further page is of the revision of the first' });
/**
 * Keep an idea. `pin` is the operator's, and it is open at once. `propose` is a session's, and waits for the operator to accept it.
 * `press` is made once by the client, so the same request again keeps nothing twice.
 */
export const map_keep_request_schema = z.strictObject({
  op: z.enum(['pin', 'propose']),
  press: finding_submission_id_schema,
  ...project_of,
  title: title_schema,
  ...idea_fields,
  scope: map_scope_schema.nullable(),
  revisit: words_schema.nullable(),
  evidence: evidence_schema,
});
/** The fields the operator changed. Omitted fields keep their current values, including after a purge. */
export const map_edit_request_schema = z.strictObject({
  op: z.literal('edit'),
  press: finding_submission_id_schema,
  ...project_of,
  idea: map_idea_id_schema,
  if_rev: rev_schema,
  changes: z.strictObject({
    title: title_schema, detail: idea_fields.detail, test: idea_fields.test, owner: idea_fields.owner, revisit: words_schema.nullable(),
  }).partial().refine((fields) => Object.keys(fields).length > 0),
});

/**
 * The operator's decision about an idea, at the revision that was read. One that sets it aside or closes it says why, and may say
 * where that holds, what shows it and when to look again. `settle` always says where. The others leave all of that as it is.
 */
export const map_decide_request_schema = z
  .strictObject({
    op: z.literal('decide'),
    press: finding_submission_id_schema,
    ...project_of,
    idea: map_idea_id_schema,
    if_rev: rev_schema,
    decision: z.enum(IDEA_DECISIONS),
    reason: words_schema.nullable(),
    scope: map_scope_schema.nullable(),
    revisit: words_schema.nullable(),
    evidence: evidence_schema,
  })
  .refine(({ decision, reason }) => reason !== null || !map_idea_reasoned(decision), { path: ['reason'], message: 'an idea that is set aside or closed says why' })
  .refine(({ decision, scope }) => decision !== 'settle' || scope !== null, { path: ['scope'], message: 'a settled idea says where that holds' })
  .refine(({ decision, scope, revisit, evidence }) => map_idea_reasoned(decision) || (scope === null && revisit === null && evidence.length === 0), {
    path: ['decision'],
    message: 'an idea that opens keeps its scope, its evidence and what it waits for',
  });

/** What can be asked, and who may: anyone who may read the project, the operator, or a session. */
export const MAP_OPS = {
  projects: 'reader',
  enrolled: 'operator',
  enroll: 'operator',
  configure: 'operator',
  reconcile: 'operator',
  runs: 'reader',
  select: 'reader',
  tree: 'reader',
  source: 'reader',
  history: 'reader',
  search: 'reader',
  pin: 'operator',
  propose: 'session',
  edit: 'operator',
  decide: 'operator',
} as const;
export type MapOp = keyof typeof MAP_OPS;
export const map_request_schema = z.discriminatedUnion('op', [
  map_projects_request_schema,
  map_enrolled_request_schema,
  map_enroll_request_schema,
  map_configure_request_schema,
  map_reconcile_request_schema,
  map_runs_request_schema,
  map_select_request_schema,
  map_tree_request_schema,
  map_source_request_schema,
  map_history_request_schema,
  map_search_request_schema,
  map_keep_request_schema,
  map_edit_request_schema,
  map_decide_request_schema,
]);
export type MapRequest = z.infer<typeof map_request_schema>;
export type MapRequestInput = z.input<typeof map_request_schema>;

const utf8 = new TextEncoder();
const body_schema = z
  .string()
  .transform((body, ctx) => {
    // The length check first: a character is at least one byte, so a huge body is refused before it is encoded.
    if (body.length > MAP_BODY_MAX_BYTES || utf8.encode(body).length > MAP_BODY_MAX_BYTES) {
      ctx.addIssue({ code: 'custom', message: `at most ${MAP_BODY_MAX_BYTES} bytes of UTF-8` });
      return z.NEVER;
    }
    try {
      return JSON.parse(body) as unknown;
    } catch {
      ctx.addIssue({ code: 'custom', message: 'one JSON value' });
      return z.NEVER;
    }
  })
  .pipe(map_request_schema);

/** A request from its body, with its defaults. Its size is checked before anything reads it. A number is a number however it is written: `1.0` is 1. */
export function parse_map_request(body: string): z.ZodSafeParseResult<MapRequest> {
  return body_schema.safeParse(body);
}

// ── Replies ───────────────────────────────────────────────────────────────────────────────────────────────────

export const map_projects_reply_schema = z.strictObject({
  projects: z
    .array(map_project_schema)
    .max(MAP_PROJECTS_MAX)
    .refine((projects) => distinct(projects.map(({ id }) => id)), 'a project is there once'),
});
export type MapProjectsReply = z.infer<typeof map_projects_reply_schema>;

export const map_enrolled_reply_schema = z.strictObject({
  projects: z
    .array(map_enrolled_schema)
    .max(MAP_PROJECTS_MAX)
    .refine((projects) => distinct(projects.map(({ id }) => id)), 'a project is there once'),
  repositories: z
    .array(map_repository_schema)
    .max(MAP_REPLY_MAX)
    .refine((repositories) => distinct(repositories.map(({ key }) => key)), 'a repository is there once'),
});
export type MapEnrolledReply = z.infer<typeof map_enrolled_reply_schema>;

/** 200 for `enroll`, `configure` and `reconcile`: the project as it is after it. */
export const map_settings_reply_schema = z.strictObject({ ok: z.literal(true), project: map_enrolled_schema });
export type MapSettingsReply = z.infer<typeof map_settings_reply_schema>;

/**
 * One LEAD run. `source` is its id, to `select`. `record` is the newest result of it, else its newest decision, or null: where a
 * reader lands. `read`: the map holds the run, as it was when somebody last opened it. Else only its index is known.
 */
export const map_run_schema = z.strictObject({
  source: map_source_id_schema,
  run: z.string().regex(MAP_RUN_RE),
  title: title_schema,
  started_at: at_schema,
  ended_at: at_schema.nullable(),
  read: z.boolean(),
  record: z.strictObject({ id: map_record_id_schema, project: map_project_id_schema, title: title_schema }).nullable(),
});
export type MapRun = z.infer<typeof map_run_schema>;
/** 200 for `runs`. A run that recorded no repository is nobody's, so it is not here. */
export const map_runs_reply_schema = z
  .strictObject({ project: map_project_schema, runs: z.array(map_run_schema).max(MAP_PAGE_MAX), next_before: map_source_id_schema.nullable() })
  .superRefine(({ project, runs, next_before }, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    for (const [i, { record }] of runs.entries()) {
      if (record !== null && record.project !== project.id) return issue(['runs', i, 'record', 'project'], 'one project at a time');
    }
    if (!distinct(runs.map(({ source }) => source))) return issue(['runs'], 'a run is there once');
    if (next_before !== null && next_before !== runs.at(-1)?.source) return issue(['next_before'], 'the cursor is the last run');
  });
export type MapRunsReply = z.infer<typeof map_runs_reply_schema>;

/**
 * What a reply names and does not hold. `elsewhere`: it is there, on another page. The other two are as MAP_COVERAGE_STATES has
 * them. An id of another project is `missing`, as one that never was.
 */
export const MAP_ABSENT_STATES = ['elsewhere', 'missing', 'unavailable'] as const;
export const map_absent_schema = z
  .strictObject({ id: map_ref_schema, state: z.enum(MAP_ABSENT_STATES), reason: reason_code_schema.nullable() })
  .refine(({ state, reason }) => (state === 'elsewhere' ? reason === null : explains(state, reason)), EXPLAINED);
export type MapAbsent = z.infer<typeof map_absent_schema>;

/** What was looked at for this reply, by the kind of source. */
export const map_area_schema = z
  .strictObject({ kind: z.enum(MAP_SOURCE_KINDS), state: z.enum(MAP_COVERAGE_STATES), reason: reason_code_schema.nullable() })
  .refine(({ state, reason }) => explains(state, reason), EXPLAINED);
export type MapArea = z.infer<typeof map_area_schema>;

const list_schema = <Item extends z.ZodType>(item: Item) => z.array(item).max(MAP_REPLY_MAX);
const PAGED: Issue = { path: ['next_before'], message: "the cursor is the last record's revision" };
const falls = (records: readonly MapRecord[]) => records.findIndex(({ rev }, i) => i > 0 && rev >= records[i - 1]!.rev);

const select_reply_schema = z.strictObject({
  project: map_project_schema,
  selection: map_selection_schema,
  /** The project's revision that this is a view of. 0: nothing was ever recorded. */
  rev: z.int().min(0).max(MAP_REV_MAX),
  read_at: at_schema,
  records: z.array(map_record_schema).max(MAP_PAGE_MAX),
  sources: list_schema(map_source_schema),
  edges: list_schema(map_edge_schema),
  absent: list_schema(map_absent_schema),
  /** Every kind of source, once. */
  coverage: z.array(map_area_schema).length(MAP_SOURCE_KINDS.length),
  next_before: rev_schema.nullable(),
});
export type MapSelectReply = z.infer<typeof select_reply_schema>;
type Issue = { path: Array<string | number>; message: string };

/** The first thing in a reply that its parts, each fine alone, do not allow together. The twin asks in the same order. */
function select_reply_issue(reply: MapSelectReply): Issue | null {
  const { project, selection, records, sources, edges, absent } = reply;
  if (selection.project !== project.id) return { path: ['selection', 'project'], message: 'the project that was asked about' };
  if (selection.known_at !== null && selection.known_at > reply.read_at) return { path: ['selection', 'known_at'], message: 'no view of the future' };
  if (!distinct(reply.coverage.map(({ kind }) => kind))) return { path: ['coverage'], message: 'every kind of source, once' };

  const seen_from = selection.known_at ?? reply.read_at;
  const held = new Set<string>();
  for (const [list, items] of Object.entries({ records, sources, edges })) {
    for (const [i, item] of items.entries()) {
      if (item.project !== project.id) return { path: [list, i, 'project'], message: 'one project at a time' };
      if ('rev' in item && item.rev > reply.rev) return { path: [list, i, 'rev'], message: 'newer than the view' };
      if (item.observed_at > seen_from) return { path: [list, i, 'observed_at'], message: 'not known at that time' };
      if (held.has(item.id)) return { path: [list, i, 'id'], message: 'there once' };
      held.add(item.id);
    }
  }
  for (const [i, { id }] of absent.entries()) {
    if (held.has(id)) return { path: ['absent', i, 'id'], message: 'absent, and there once' };
    held.add(id);
  }

  const named: Array<[Array<string | number>, string | null]> = [[['selection', 'ref'], selection.ref]];
  for (const [i, record] of records.entries()) {
    named.push(...record.evidence.map((id, j): [Array<string | number>, string] => [['records', i, 'evidence', j], id]));
    if (record.kind === 'idea') named.push([['records', i, 'origin'], record.origin]);
  }
  for (const [i, edge] of edges.entries()) {
    named.push([['edges', i, 'from_id'], edge.from_id], [['edges', i, 'to_id'], edge.to_id]);
    named.push(...edge.evidence.map((id, j): [Array<string | number>, string] => [['edges', i, 'evidence', j], id]));
  }
  for (const [path, id] of named) if (id !== null && !held.has(id)) return { path, message: 'in the reply, or in its absent' };

  const by_id = new Map(records.map((record) => [record.id, record]));
  for (const [i, { relation, standing, from_id }] of edges.entries()) {
    const from = by_id.get(from_id);
    if (relation === 'settles' && standing !== 'suggested' && from !== undefined && !map_can_settle(from)) {
      return { path: ['edges', i, 'from_id'], message: 'a branch closes with a proven result or an answer, a scope and a reason' };
    }
  }
  const joined = new Set<string>();
  for (const [i, { relation, from_id, to_id }] of edges.entries()) {
    const join = `${relation} ${from_id} ${to_id}`;
    if (joined.has(join)) return { path: ['edges', i], message: 'joined once in each way' };
    joined.add(join);
  }
  // A guess may be wrong, and going round shows it. It is no reason to refuse what is known.
  for (const relation of MAP_ACYCLIC_RELATIONS) {
    if (map_goes_round(edges.filter((edge) => edge.relation === relation && edge.standing !== 'suggested'))) return { path: ['edges'], message: `${relation} goes round` };
  }

  const late = falls(records);
  if (late !== -1) return { path: ['records', late, 'rev'], message: 'newest first' };
  return finding_paged(records.map(({ rev }) => rev), reply.next_before) ? null : PAGED;
}

/** 200 for `select`: one page of records, with every source and edge that belongs to it. */
export const map_select_reply_schema = select_reply_schema.superRefine((reply, ctx) => {
  const wrong = select_reply_issue(reply);
  if (wrong !== null) ctx.addIssue({ code: 'custom', path: wrong.path, message: wrong.message });
});

/**
 * A tree includes the bounded selection across page boundaries. Only side branches need a standing and grounds. An idea that waits for
 * the operator to take it is `proposed`, never `open`. The sources have every step that the lead of the path's run abandoned, linked or not.
 */
export const map_tree_branch_schema = z.strictObject({
  id: map_record_id_schema,
  status: z.enum(['settled', 'parked', 'declined', 'open', 'unknown', 'proposed']),
  grounds: list_schema(map_record_id_schema),
});
export type MapTreeBranch = z.infer<typeof map_tree_branch_schema>;

export function map_event_order(a: MapRecord, b: MapRecord): number {
  return (a.effective_at ?? Infinity) - (b.effective_at ?? Infinity) || a.rev - b.rev;
}

function branch_of(question: Decision | Idea, page: MapSelectReply): MapTreeBranch | null {
  const { id, state } = question;
  if (state === 'answered' && !map_can_settle(question)) return null;
  if (state === 'parked' || state === 'declined') return { id, status: state, grounds: [id] };
  if (state === 'proposed') return { id, status: state, grounds: [] };
  const status = map_question_standing(question, page);
  if (status === 'dropped') return null;
  const closing = new Set(page.edges.filter((e) => e.to_id === id && e.relation === 'settles' && e.standing !== 'suggested').map((e) => e.from_id));
  if (status === 'open' && question.kind === 'decision' && page.absent.some((item) => closing.has(item.id))) return { id, status: 'unknown', grounds: [] };
  if (status !== 'settled') return { id, status, grounds: [] };
  const grounds = state === 'asked' ? page.records.filter((r) => closing.has(r.id)).sort(map_event_order).map((r) => r.id) : [id];
  return { id, status, grounds };
}

const tree_page = select_reply_schema.extend({ records: list_schema(map_record_schema), next_before: z.null() }).superRefine((page, ctx) => {
  const wrong = select_reply_issue(page);
  if (wrong) ctx.addIssue({ code: 'custom', ...wrong });
  if (!page.records.some((record) => record.kind === 'result' && record.id === page.selection.ref))
    ctx.addIssue({ code: 'custom', path: ['selection', 'ref'], message: 'a result on the path' });
});
export const map_tree_reply_schema = z.strictObject({ page: tree_page, branches: list_schema(map_tree_branch_schema) }).superRefine(({ page, branches }, ctx) => {
  const expected = new Map<string, MapTreeBranch>();
  for (const record of page.records) {
    const branch = record.kind === 'result' ? null : branch_of(record, page);
    if (branch) expected.set(branch.id, branch);
  }
  for (const [i, { id, status, grounds }] of branches.entries()) {
    const branch = expected.get(id);
    if (branch?.status !== status || branch.grounds.length !== grounds.length || grounds.some((ref, j) => ref !== branch.grounds[j])) {
      ctx.addIssue({ code: 'custom', path: ['branches', i], message: 'a unique branch with its checked standing and grounds' });
      return;
    }
    expected.delete(id);
  }
  if (expected.size) ctx.addIssue({ code: 'custom', path: ['branches'], message: 'every branch' });
});
export type MapTreeReply = z.infer<typeof map_tree_reply_schema>;

/** 200 for `source`. The excerpt is the source's own words, and null when it was not read. `cut`: there is more. */
export const map_source_reply_schema = z
  .strictObject({ project: map_project_schema, source: map_source_schema, excerpt: z.strictObject({ text: text_schema(MAP_EXCERPT_MAX), cut: z.boolean() }).nullable() })
  .refine(({ project, source }) => source.project === project.id, { path: ['source', 'project'], message: 'one project at a time' })
  .refine(({ source, excerpt }) => excerpt === null || was_read(source.coverage), { path: ['excerpt'], message: 'only a source that was read has words' });
export type MapSourceReply = z.infer<typeof map_source_reply_schema>;

/** 200 for `history`. What a revision cites is not in it: `select` it to see. */
export const map_history_reply_schema = z
  .strictObject({ project: map_project_schema, records: z.array(map_record_schema).max(MAP_PAGE_MAX), next_before: rev_schema.nullable() })
  .superRefine(({ project, records, next_before }, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    for (const [i, record] of records.entries()) {
      if (record.project !== project.id) return issue(['records', i, 'project'], 'one project at a time');
      if (record.id !== records[0]!.id) return issue(['records', i, 'id'], 'the history of one record');
    }
    const late = falls(records);
    if (late !== -1) return issue(['records', late, 'rev'], 'newest first');
    if (!finding_paged(records.map(({ rev }) => rev), next_before)) return issue(PAGED.path, PAGED.message);
  });
export type MapHistoryReply = z.infer<typeof map_history_reply_schema>;

/**
 * 200 for `search`. What a record cites is not in it, as in a history. `next_before` can be older than the last record: that far the
 * page looked, and there may be more. `unread` counts the runs, started by the time asked about, that this view holds nothing of.
 */
export const map_search_reply_schema = z
  .strictObject({
    project: map_project_schema,
    known_at: at_schema.nullable(),
    rev: z.int().min(0).max(MAP_REV_MAX),
    read_at: at_schema,
    records: z.array(map_record_schema).max(MAP_PAGE_MAX),
    unread: z.int().min(0).max(MAP_REV_MAX),
    next_before: rev_schema.nullable(),
  })
  .superRefine(({ project, known_at, rev, read_at, records, next_before }, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    if (known_at !== null && known_at > read_at) return issue(['known_at'], 'no view of the future');
    for (const [i, record] of records.entries()) {
      if (record.project !== project.id) return issue(['records', i, 'project'], 'one project at a time');
      if (record.rev > rev) return issue(['records', i, 'rev'], 'newer than the view');
      if (record.observed_at > (known_at ?? read_at)) return issue(['records', i, 'observed_at'], 'not known at that time');
    }
    if (!distinct(records.map(({ id }) => id))) return issue(['records'], 'a record is there once');
    const late = falls(records);
    if (late !== -1) return issue(['records', late, 'rev'], 'newest first');
    if (next_before !== null && next_before > (records.at(-1)?.rev ?? rev)) return issue(PAGED.path, 'the cursor is no newer than the last record');
  });
export type MapSearchReply = z.infer<typeof map_search_reply_schema>;

/** 200 for `pin`, `propose`, `edit` and `decide`: the idea as it stands after it. `replayed`: this press was here before. */
export const map_idea_reply_schema = z.strictObject({ ok: z.literal(true), idea: map_idea_schema, replayed: z.boolean() });
export type MapIdeaReply = z.infer<typeof map_idea_reply_schema>;

/** The reply to each op, at 200. */
export const map_reply_schemas = {
  projects: map_projects_reply_schema,
  enrolled: map_enrolled_reply_schema,
  enroll: map_settings_reply_schema,
  configure: map_settings_reply_schema,
  reconcile: map_settings_reply_schema,
  runs: map_runs_reply_schema,
  select: map_select_reply_schema,
  tree: map_tree_reply_schema,
  source: map_source_reply_schema,
  history: map_history_reply_schema,
  search: map_search_reply_schema,
  pin: map_idea_reply_schema,
  propose: map_idea_reply_schema,
  edit: map_idea_reply_schema,
  decide: map_idea_reply_schema,
} as const satisfies Readonly<Record<MapOp, z.ZodType>>;

// ── Refusals ──────────────────────────────────────────────────────────────────────────────────────────────────

/**
 * Every refusal, with its status. Each one stored nothing. A request that parses is asked in this order.
 *
 * - `invalid`: it does not parse. `off`: the switch, or this project's. `unsupported`: this bridge does not answer that yet.
 * - `not_operator`: no decision secret with what is the operator's. `no_session`: a `propose` that no session's pane sends, or a read
 *   that neither the rack's own page nor a session's pane sends.
 * - `unknown_project`: not enrolled, or not the project that the session which asks works in. `unplaced`: which repository it is
 *   cannot be told for sure, and `reason` says why.
 * - `unknown_ref`: no such id in this project. It never says that another project has it.
 * - `ahead`: a `rev` or a `known_at` that is still to come. A view of it would be a guess.
 * - `press_conflict`: this press was used for something else. `stale_rev`: the idea, or the project's settings, moved past `if_rev`,
 *   and `current` has it.
 * - `bad_transition`: the decision does not apply to the state it is in. `full`: there is no room.
 */
export const MAP_REFUSALS = {
  invalid: 400,
  not_operator: 403,
  no_session: 403,
  ahead: 409,
  press_conflict: 409,
  stale_rev: 409,
  unplaced: 409,
  unknown_project: 422,
  unknown_ref: 422,
  bad_transition: 422,
  unsupported: 501,
  off: 503,
  full: 507,
} as const;
export type MapRefusal = keyof typeof MAP_REFUSALS;

/** Any refusal. `current` comes with `stale_rev`, `reason` with `unplaced`, and neither with another. */
export const map_error_reply_schema = z
  .strictObject({
    ok: z.literal(false),
    code: z.enum(Object.keys(MAP_REFUSALS) as [MapRefusal, ...MapRefusal[]]),
    error: line_schema(FINDING_ERROR_MAX),
    current: z.discriminatedUnion('kind', [map_idea_schema, map_enrolled_schema]).optional(),
    reason: z.enum(MAP_SCOPE_REASONS).optional(),
  })
  .refine(({ code, current }) => (code === 'stale_rev') === (current !== undefined), { path: ['current'], message: 'a stale revision, and no other refusal, comes with what it is now' })
  .refine(({ code, reason }) => (code === 'unplaced') === (reason !== undefined), { path: ['reason'], message: 'an unplaced project, and no other refusal, comes with why' });
export type MapErrorReply = z.infer<typeof map_error_reply_schema>;

// ── What a reply lets a reader say ────────────────────────────────────────────────────────────────────────────

/** The kinds of source that can hold the answer to a question. */
export const MAP_ANSWER_KINDS = ['report', 'merge', 'decision'] as const satisfies readonly MapSourceKind[];

/** `unknown`: it has no answer here, and not every place that could hold one was read. */
export const MAP_QUESTION_STANDINGS = ['settled', 'dropped', 'open', 'unknown'] as const;
export type MapQuestionStanding = (typeof MAP_QUESTION_STANDINGS)[number];

/**
 * How a decision or an idea stands in a reply. An asked decision is settled by a link of a record that can settle, too. An
 * idea never is: only the operator settles it, so the link is a reason to ask and not an answer.
 */
export function map_question_standing(question: Decision | Idea, { records, edges, coverage }: Pick<MapSelectReply, 'records' | 'edges' | 'coverage'>): MapQuestionStanding {
  const { state } = question;
  if (state === 'answered' || state === 'settled') return 'settled';
  if (state === 'dismissed' || state === 'withdrawn' || state === 'declined') return 'dropped';
  if (question.kind === 'decision') {
    const closes = new Set(records.filter(map_can_settle).map(({ id }) => id));
    if (edges.some((edge) => edge.relation === 'settles' && edge.standing !== 'suggested' && edge.to_id === question.id && closes.has(edge.from_id))) return 'settled';
  }
  const looked = coverage.filter((area) => is_one_of(MAP_ANSWER_KINDS, area.kind));
  return looked.length === MAP_ANSWER_KINDS.length && looked.every((area) => area.state === 'covered' || area.state === 'missing') ? 'open' : 'unknown';
}

/** The evidence of a record that a reply cannot show in full, in the order it is cited, and what is known of each. */
export function map_gaps({ evidence }: Pick<MapRecord, 'evidence'>, { sources, absent }: Pick<MapSelectReply, 'sources' | 'absent'>): MapAbsent[] {
  const gaps = new Map<string, MapAbsent>(absent.map((one) => [one.id, one]));
  for (const { id, coverage } of sources) {
    if (coverage.state === 'missing' || coverage.state === 'unavailable') gaps.set(id, { id, state: coverage.state, reason: coverage.reason });
  }
  return evidence.flatMap((id) => gaps.get(id) ?? []);
}
