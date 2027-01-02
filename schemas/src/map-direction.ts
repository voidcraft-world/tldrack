/**
 * Where the work of a project of the map went, for the operator alone: into how many of its features (breadth), and how far into each
 * question (depth). This file owns the shapes and what a page may send. `bridge/tldrack/project_map/direction_routes.py` is its Python
 * twin, and one exchange defines both: tests/fixtures/map-direction.json. What an entry is, when it counts, and how it gets its place and
 * its questions: owned by `bridge/tldrack/project_map/direction.py`, see the note there.
 *
 * - **There is no score and no ratio.** Breadth is `current` and `prior` of `of`, and `of` can be 0: then nothing can belong to a feature,
 *   which is not the same as no work. Depth is the counts of a feature and the entries behind them, in their order.
 * - **Both windows have the same length and the same version of the features.** `after` is not in a window and `through` is.
 * - **An entry is one piece of work and is in `totals` once**, in however many features it is. So the cells of the features can come to
 *   more than the totals.
 * - **A feature has two figures, and every cell says in `work` which one it is.** `own` is the work of the feature itself: `current`, `prior`,
 *   `exceptions` and `partial` of its row. `own_and_below` is that and the work of every feature below it, with each entry once. So it is not
 *   the sum of the rows below, which can have an entry in common, and it is never more than `totals`. It names no entries:
 *   `map_branch_entries` has them. With no parents, both are the same.
 * - **Breadth and `touch` are of own work alone**: a feature is not touched by what was done below it.
 * - **`partial` of a figure** says that a record of it was lost, cut or unreadable, and below a feature it shows in its branch. That of the
 *   reply is of whole sources, and holds for every figure.
 * - **`further` is how many decisions and checks came after something else on their question.** An entry's `place` is its number there.
 * - **`touch` is about changes and decisions**: `new` has none before this window, `returning` has some but none in the window before, and
 *   `continuing` has. `unknown`: one that nobody dated may be the first.
 * - **What does not count is never silent.** `exceptions` has how many entries there are of each reason, up to the cutoff, and
 *   `feature_history` has each of them in its feature. `later` is how many are after the cutoff. `partial` and `coverage` say what could
 *   not be read: what was not read is unknown, never zero.
 * - **`unproven_merges` are pull requests that the saved index has as merged in a window and that nothing proves**, and `unproven_only` is
 *   how many features have only such merges there: "3 of 12 features with proven work, 5 more with merges that nothing proves". They are in
 *   no breadth, depth or `touch`, `feature_history` has them as `unproven`, and how many there are is not effort. Null: no index was read.
 * - **`groups` is for the page that drew top-level path groups before there were features**: each group with the features that have its
 *   entries now. An entry with paths in two groups is in both. The group with no path has what names no path.
 * - **`remapping` is the same entries under another version**, so what differs in it is a moved border and no work. By default that is the
 *   version in force when this window began. Null: it is the same one, or there was none.
 *
 * Both are ops of `POST /map` (`project-map.ts`), with the refusals of that: a cutoff that is still to come is `ahead`, and two windows that
 * have more entries than a reply can hold are `full`, never cut. Strict like all of it.
 */
import { z } from 'zod';

import { finding_link_schema } from './findings.ts';
import { type MapBranch, MAP_FEATURES_MAX, map_branches_of, map_feature_id_schema, map_tree_fault } from './map-features.ts';
import {
  MAP_PAGE_DEFAULT,
  MAP_PAGE_MAX,
  MAP_PATH_MAX,
  MAP_REPLY_MAX,
  MAP_REV_MAX,
  map_coverage_schema,
  map_project_id_schema,
  map_project_schema,
  map_result_schema,
  map_scope_schema,
} from './project-map.ts';

/** Who may ask them: see `MAP_OPS`. */
export const MAP_DIRECTION_OPS = { project_direction: 'operator', feature_history: 'operator' } as const;
export const MAP_ENTRY_KINDS = ['change', 'decision', 'experiment', 'verification', 'activity'] as const;
export type MapEntryKind = (typeof MAP_ENTRY_KINDS)[number];
export const MAP_BREADTH_KINDS = ['change', 'decision'] as const satisfies readonly MapEntryKind[];
export const MAP_DEPTH_KINDS = ['decision', 'experiment', 'verification'] as const satisfies readonly MapEntryKind[];
/** Why an entry does not count: nobody knows when it was, nothing proves it, nobody decided it yet, it is of another revision than the one
 * that was delivered, it is only planned, seen or suggested, or nothing says that it was this project's. */
export const MAP_DIRECTION_EXCEPTIONS = ['undated', 'unproven', 'unsettled', 'stale', 'planned', 'observation', 'advice', 'unscoped'] as const;
export type MapDirectionException = (typeof MAP_DIRECTION_EXCEPTIONS)[number];
export const MAP_WINDOWS = ['current', 'prior'] as const;
export type MapWindow = (typeof MAP_WINDOWS)[number];
/** Which of the two figures of a feature a number is: its own work, or that with everything below it. What is in no feature has only its own. */
export const MAP_WORK = ['own', 'own_and_below'] as const;
/** What put an entry in a feature: the operator's word on a record of it, its paths, what else is on its question, or what a plan names. */
export const MAP_PLACED_BY = ['override', 'path', 'linked', 'planned'] as const;
/** Why it is in none: no path is known, no feature has its paths, or the operator said so. */
export const MAP_UNPLACED = ['unknown', 'unmatched', 'nowhere'] as const;
export const MAP_TOUCHES = ['new', 'returning', 'continuing', 'unknown'] as const;
export type MapTouch = (typeof MAP_TOUCHES)[number];
export const MAP_EVIDENCE_KINDS = [
  'run',
  'step',
  'merge',
  'report',
  'decision',
  'plan_step',
  'pr',
  'finding',
  'review',
  'lesson',
  'fix',
  'ledger',
  'playbook',
  'coordinator',
  'idea',
] as const;
export const MAP_EVIDENCE_STANDINGS = ['current', 'stale', 'unknown'] as const;
export const MAP_DIRECTION_DAYS_DEFAULT = 14;
export const MAP_DIRECTION_DAYS_MAX = 366;
/** Records and paths that one entry shows. Its counts are of all of them. */
export const MAP_ENTRY_RECORDS_MAX = 20;
export const MAP_ENTRY_PATHS_MAX = 20;
export const MAP_ENTRY_QUESTIONS_MAX = 100;
export const MAP_ENTRY_ID_RE = /^entry-[0-9a-f]{12}$/;
/** An id of the map, or the one that a finding, a lesson or another owner gives its own. */
export const MAP_EVIDENCE_ID_RE = /^[A-Za-z]+-[0-9A-Za-z-]{1,64}$/;
export const MAP_LOCATOR_NAME_RE = /^[a-z]{1,20}$/;
const DAY_SECONDS = 86_400;

const count_schema = z.int().min(0).max(MAP_REV_MAX);
const rev_schema = z.int().min(1).max(MAP_REV_MAX);
const line_schema = map_result_schema.shape.title;
const path_schema = map_scope_schema.shape.paths.element;
const entry_id_schema = z.string().regex(MAP_ENTRY_ID_RE);
const ref_schema = z.string().regex(MAP_EVIDENCE_ID_RE);
const days_schema = z.int().min(1).max(MAP_DIRECTION_DAYS_MAX);
const once = (items: readonly unknown[]) => new Set(items).size === items.length;
const features_of = <Item extends z.ZodType>(item: Item) => z.array(item).max(MAP_FEATURES_MAX);

// ── A request ─────────────────────────────────────────────────────────────────────────────────────────────────

const asked = { project: map_project_id_schema, days: days_schema.default(MAP_DIRECTION_DAYS_DEFAULT), cutoff: count_schema.optional(), version: count_schema.optional() };

/** With no `cutoff` it is now, and with no `version` the newest. `against` is the version of `remapping`. */
export const map_direction_request_schema = z.strictObject({ op: z.literal('project_direction'), ...asked, against: rev_schema.optional() });
/** `feature` null: what is in none. For more, `after` is the last entry of a page, with the cutoff and the version of that page. */
export const map_feature_history_request_schema = z.strictObject({
  op: z.literal('feature_history'),
  ...asked,
  feature: map_feature_id_schema.nullable(),
  limit: z.int().min(1).max(MAP_PAGE_MAX).default(MAP_PAGE_DEFAULT),
  after: entry_id_schema.optional(),
});
export const map_directions_request_schema = z
  .discriminatedUnion('op', [map_direction_request_schema, map_feature_history_request_schema])
  .superRefine((said, ctx) => {
    const { cutoff, days, version } = said;
    if (cutoff !== undefined && !reaches(cutoff, days)) ctx.addIssue({ code: 'custom', path: ['cutoff'], message: 'has both windows before it' });
    else if ('after' in said && said.after !== undefined && (cutoff === undefined || version === undefined)) {
      ctx.addIssue({ code: 'custom', path: ['after'], message: 'is of the cutoff and the version of the first page' });
    }
  });
export type MapDirectionRequest = z.infer<typeof map_directions_request_schema>;

function reaches(cutoff: number, days: number): boolean {
  return cutoff >= 2 * days * DAY_SECONDS;
}

/** The two windows before a cutoff. */
export function map_direction_windows(cutoff: number, days: number): Record<MapWindow, { after: number; through: number }> {
  const split = cutoff - days * DAY_SECONDS;
  return { current: { after: split, through: cutoff }, prior: { after: split - days * DAY_SECONDS, through: split } };
}

// ── An entry ──────────────────────────────────────────────────────────────────────────────────────────────────

/** A record behind an entry. `proof`: it proves the delivery. `locator` opens it where its owner has it. */
export const map_cited_schema = z.strictObject({
  ref: ref_schema,
  kind: z.enum(MAP_EVIDENCE_KINDS),
  locator: z.record(z.string().regex(MAP_LOCATOR_NAME_RE), z.union([line_schema, count_schema])),
  title: line_schema,
  state: line_schema,
  at: count_schema.nullable(),
  standing: z.enum(MAP_EVIDENCE_STANDINGS),
  coverage: map_coverage_schema,
  proof: z.boolean(),
  link: finding_link_schema.nullable(),
});
export type MapCited = z.infer<typeof map_cited_schema>;

const shown_of = (shown: readonly unknown[], all: number, most: number) => shown.length === Math.min(all, most);

/** One piece of work, or something that does not count with why. `window` is null when nobody knows `at`. */
export const map_entry_schema = z
  .strictObject({
    id: entry_id_schema,
    kind: z.enum(MAP_ENTRY_KINDS),
    title: line_schema,
    state: line_schema,
    at: count_schema.nullable(),
    window: z.enum([...MAP_WINDOWS, 'earlier']).nullable(),
    exception: z.enum(MAP_DIRECTION_EXCEPTIONS).nullable(),
    features: features_of(z.strictObject({ feature: map_feature_id_schema, by: z.enum(MAP_PLACED_BY) })),
    unplaced: z.enum(MAP_UNPLACED).nullable(),
    questions: z.array(z.strictObject({ ref: ref_schema, place: rev_schema.nullable() })).min(1).max(MAP_ENTRY_QUESTIONS_MAX),
    paths: z.array(path_schema).max(MAP_ENTRY_PATHS_MAX),
    path_count: count_schema,
    records: z.array(map_cited_schema).min(1).max(MAP_ENTRY_RECORDS_MAX),
    record_count: count_schema,
  })
  .superRefine((entry, ctx) => {
    const wrong = (path: string, message: string) => ctx.addIssue({ code: 'custom', path: [path], message });
    const counts = entry.exception === null;
    if (!once(entry.features.map(({ feature }) => feature))) return wrong('features', 'a feature is there once');
    if (!once(entry.questions.map(({ ref }) => ref))) return wrong('questions', 'a question is there once');
    if (counts && (entry.at === null || entry.kind === 'activity')) return wrong('exception', 'is there for what has no time, and for what is no work');
    if ((entry.unplaced === null) !== entry.features.length > 0) return wrong('unplaced', 'says why it is in no feature');
    if (entry.questions.some(({ place }) => (place === null) === counts)) return wrong('questions', 'give a place to each entry that counts');
    if (!shown_of(entry.paths, entry.path_count, MAP_ENTRY_PATHS_MAX)) return wrong('path_count', 'counts all of them');
    if (!shown_of(entry.records, entry.record_count, MAP_ENTRY_RECORDS_MAX)) wrong('record_count', 'counts all of them');
  });
export type MapEntry = z.infer<typeof map_entry_schema>;

export const map_named_question_schema = z.strictObject({ ref: ref_schema, kind: z.enum(MAP_EVIDENCE_KINDS), title: line_schema });

// ── What both replies have ────────────────────────────────────────────────────────────────────────────────────

const window_schema = z.strictObject({ after: count_schema, through: count_schema });
export const map_evidence_area_schema = z
  .strictObject({ kind: z.enum(MAP_EVIDENCE_KINDS), ...map_coverage_schema.shape })
  .refine(({ state, reason }) => map_coverage_schema.safeParse({ state, reason }).success, { path: ['reason'], message: 'a reason of its state' });

const about = { project: map_project_schema, rev: count_schema, read_at: count_schema, cutoff: count_schema, days: days_schema, windows: z.strictObject({ current: window_schema, prior: window_schema }) };
const beside = { partial: z.boolean(), coverage: z.array(map_evidence_area_schema).max(MAP_EVIDENCE_KINDS.length) };
const questions_schema = z.array(map_named_question_schema).max(MAP_REPLY_MAX * MAP_ENTRY_QUESTIONS_MAX);

interface Both {
  read_at: number;
  cutoff: number;
  days: number;
  windows: Record<MapWindow, z.infer<typeof window_schema>>;
  coverage: Array<{ kind: string }>;
  entries: MapEntry[];
  questions: Array<{ ref: string }>;
}
type Wrong = { path: Array<string | number>; message: string } | null;
const wrong = (path: Array<string | number>, message: string): Wrong => ({ path, message });

/** What does not hold in the part that both replies have. */
function both_wrong({ read_at, cutoff, days, windows, coverage, entries, questions }: Both): Wrong {
  if (!reaches(cutoff, days)) return wrong(['cutoff'], 'has both windows before it');
  if (cutoff > read_at) return wrong(['cutoff'], 'is not after the read');
  const expected = map_direction_windows(cutoff, days);
  for (const name of MAP_WINDOWS) {
    const { after, through } = windows[name];
    if (after !== expected[name].after || through !== expected[name].through) return wrong(['windows', name], 'is as long as the other');
  }
  if (coverage.map(({ kind }) => kind).join() !== MAP_EVIDENCE_KINDS.join()) return wrong(['coverage'], 'has each kind once, in their order');
  for (const [place, { at, window }] of entries.entries()) {
    if (at !== null && at > cutoff) return wrong(['entries', place, 'at'], 'is not after the cutoff');
    const of = at === null ? null : (MAP_WINDOWS.find((name) => at > expected[name].after) ?? 'earlier');
    if (window !== of) return wrong(['entries', place, 'window'], 'is the one that its time is in');
  }
  if (!once(entries.map(({ id }) => id))) return wrong(['entries'], 'an entry is there once');
  const named = new Set(questions.map(({ ref }) => ref));
  const on = new Set(entries.flatMap((entry) => entry.questions.map(({ ref }) => ref)));
  if (named.size !== questions.length || named.size !== on.size || [...on].some((ref) => !named.has(ref))) return wrong(['questions'], 'are those of the entries');
  return null;
}

// ── How wide and how deep ─────────────────────────────────────────────────────────────────────────────────────

const counts_fields = { changes: count_schema, decisions: count_schema, experiments: count_schema, verifications: count_schema, further: count_schema };
export const map_direction_counts_schema = z.strictObject(counts_fields);
export type MapDirectionCounts = z.infer<typeof map_direction_counts_schema>;
const [OWN, OWN_AND_BELOW] = MAP_WORK;
const merges_schema = count_schema.nullable();
/** The own work of one feature in one window. `entries` are ids of those beside it, the oldest first. */
export const map_cell_schema = z.strictObject({ work: z.literal(OWN), ...counts_fields, unproven_merges: merges_schema, entries: z.array(entry_id_schema).max(MAP_REPLY_MAX) });
/** The work of a feature and of everything below it in one window. */
export const map_branch_cell_schema = z.strictObject({ work: z.literal(OWN_AND_BELOW), ...counts_fields, unproven_merges: merges_schema });
/** `exceptions` is how many entries of the feature do not count, whenever they were. `feature_history` has them. */
const cells_fields = { current: map_cell_schema, prior: map_cell_schema, exceptions: count_schema, partial: z.boolean() };
export const map_cells_schema = z.strictObject(cells_fields);
export const map_branch_cells_schema = z.strictObject({ ...cells_fields, current: map_branch_cell_schema, prior: map_branch_cell_schema });
export const map_unproven_only_schema = z.strictObject({ current: count_schema.nullable(), prior: count_schema.nullable() });
export const map_breadth_schema = z.strictObject({ current: count_schema, prior: count_schema, of: count_schema, unproven_only: map_unproven_only_schema });

const feature_fields = { id: map_feature_id_schema, slot: rev_schema, name: line_schema };
export const map_named_feature_schema = z.strictObject(feature_fields);
/** `mapped`: something can belong to it, so it is in `of`. `first_at` and `last_at` are of what counts, in and before the windows. */
export const map_direction_feature_schema = z.strictObject({
  ...feature_fields,
  parent: map_feature_id_schema.nullable(),
  mapped: z.boolean(),
  touch: z.enum(MAP_TOUCHES).nullable(),
  first_at: count_schema.nullable(),
  last_at: count_schema.nullable(),
  ...cells_fields,
  own_and_below: map_branch_cells_schema,
});
export type MapDirectionFeature = z.infer<typeof map_direction_feature_schema>;

export const map_group_schema = z
  .strictObject({
    path: z.string().min(1).max(MAP_PATH_MAX + 2).nullable(),
    entries: rev_schema,
    features: features_of(z.strictObject({ feature: map_feature_id_schema, entries: rev_schema })),
    unassigned: count_schema,
  })
  .superRefine(({ entries, features, unassigned }, ctx) => {
    const over = features.findIndex((row) => row.entries > entries);
    if (over >= 0) ctx.addIssue({ code: 'custom', path: ['features', over, 'entries'], message: 'are of the group' });
    else if (!once(features.map(({ feature }) => feature))) ctx.addIssue({ code: 'custom', path: ['features'], message: 'a feature is there once' });
    else if (unassigned > entries) ctx.addIssue({ code: 'custom', path: ['unassigned'], message: 'are of the group' });
  });

const ids_schema = features_of(map_feature_id_schema).refine(once, 'a feature is there once');
export const map_moved_schema = z.strictObject({ entry: entry_id_schema, before: ids_schema, after: ids_schema });
/** `moved` is each entry of the two windows that the other version has elsewhere. */
export const map_remapping_schema = z.strictObject({
  version: rev_schema,
  accepted_at: count_schema,
  features: features_of(map_named_feature_schema).refine((features) => once(features.map(({ id }) => id)), 'a feature is there once'),
  breadth: map_breadth_schema,
  moved: z.array(map_moved_schema).max(MAP_REPLY_MAX).refine((moved) => once(moved.map(({ entry }) => entry)), 'an entry is there once'),
});
export type MapRemapping = z.infer<typeof map_remapping_schema>;
export const map_exceptions_schema = z.strictObject({ reason: z.enum(MAP_DIRECTION_EXCEPTIONS), entries: rev_schema });

const further = ({ kind, questions }: MapEntry) => MAP_DEPTH_KINDS.some((each) => each === kind) && questions.some(({ place }) => place !== null && place > 1);

/** What entries come to. */
export function map_direction_counts(entries: readonly MapEntry[]): MapDirectionCounts {
  const of = (kind: MapEntryKind) => entries.filter((entry) => entry.kind === kind).length;
  return { changes: of('change'), decisions: of('decision'), experiments: of('experiment'), verifications: of('verification'), further: entries.filter(further).length };
}

/** The entries of each branch, in their order. An entry of two features of a branch is there once. */
export function map_branch_entries<Entry extends Pick<MapEntry, 'features'>>(features: readonly MapBranch[], entries: readonly Entry[]): Map<string, Entry[]> {
  const above = map_branches_of(features);
  const held = new Map<string, Entry[]>(features.map(({ id }) => [id, []]));
  for (const entry of entries) {
    for (const branch of new Set(entry.features.flatMap(({ feature }) => above.get(feature) ?? []))) held.get(branch)!.push(entry);
  }
  return held;
}

const COUNTS = Object.keys(counts_fields) as Array<keyof MapDirectionCounts>;
const same_counts = (a: MapDirectionCounts, b: MapDirectionCounts) => COUNTS.every((name) => a[name] === b[name]);
const same_set = (a: readonly string[], b: readonly string[]) => a.length === b.length && a.every((each) => b.includes(each));
const touched = ({ changes, decisions }: MapDirectionCounts) => changes + decisions > 0;

const direction_shape = z.strictObject({
  ...about,
  version: count_schema,
  latest: count_schema,
  breadth: map_breadth_schema,
  totals: z.strictObject({ current: map_direction_counts_schema, prior: map_direction_counts_schema }),
  features: features_of(map_direction_feature_schema),
  unassigned: map_cells_schema,
  entries: z.array(map_entry_schema).max(MAP_REPLY_MAX),
  questions: questions_schema,
  exceptions: z.array(map_exceptions_schema).max(MAP_DIRECTION_EXCEPTIONS.length),
  later: count_schema,
  groups: z.array(map_group_schema).max(MAP_REPLY_MAX * MAP_ENTRY_PATHS_MAX),
  remapping: map_remapping_schema.nullable(),
  ...beside,
});
export type MapDirectionReply = z.infer<typeof direction_shape>;

/** 200 for `project_direction`. `entries` has each entry of the two windows that counts, the oldest first. */
export const map_direction_reply_schema = direction_shape.superRefine((reply, ctx) => {
  const found = both_wrong(reply) ?? direction_wrong(reply);
  if (found) ctx.addIssue({ code: 'custom', ...found });
});

function direction_wrong(reply: MapDirectionReply): Wrong {
  const { entries, features, breadth, totals } = reply;
  if (reply.version > reply.latest) return wrong(['version'], 'is not newer than the newest');
  for (const [place, entry] of entries.entries()) {
    const before = entries[place - 1];
    if (entry.exception !== null || entry.window === 'earlier') return wrong(['entries', place], 'counts, and is in one of the windows');
    if (before && (entry.at! < before.at! || (entry.at === before.at && entry.id < before.id))) return wrong(['entries', place, 'at'], 'comes after the one before it');
  }
  for (const [place, feature] of features.entries()) {
    const found = cells_wrong(feature, entries.filter((entry) => entry.features.some((each) => each.feature === feature.id))) ?? touch_wrong(feature);
    if (found) return { ...found, path: ['features', place, ...found.path] };
  }
  const known = new Set(features.map(({ id }) => id));
  if (known.size !== features.length) return wrong(['features'], 'a feature is there once');
  const loose = cells_wrong(reply.unassigned, entries.filter((entry) => entry.features.length === 0));
  if (loose) return { ...loose, path: ['unassigned', ...loose.path] };
  const stray = entries.findIndex((entry) => entry.features.some(({ feature }) => !known.has(feature)));
  if (stray >= 0) return wrong(['entries', stray, 'features'], 'are in the list');
  for (const window of MAP_WINDOWS) {
    if (breadth[window] !== features.filter((feature) => touched(feature[window])).length) return wrong(['breadth', window], 'counts the features with a change or a decision');
    if (!same_counts(totals[window], map_direction_counts(entries.filter((entry) => entry.window === window)))) return wrong(['totals', window], 'counts each entry once');
    const only = breadth.unproven_only[window];
    const at = ['breadth', 'unproven_only', window];
    if ([...features, reply.unassigned].some((row) => (row[window].unproven_merges === null) !== (only === null))) return wrong(at, 'is unknown where the merges of each feature are');
    const bare = features.filter((row) => row[window].unproven_merges && row[window].entries.length === 0);
    if ((only ?? 0) !== bare.length) return wrong(at, 'counts the features with such merges and nothing that counts');
  }
  if (breadth.of !== features.filter(({ mapped }) => mapped).length) return wrong(['breadth', 'of'], 'counts the features that something can belong to');
  if (!once(reply.exceptions.map(({ reason }) => reason))) return wrong(['exceptions'], 'a reason is there once');
  const branch = branches_wrong(reply);
  if (branch) return branch;
  for (const [place, group] of reply.groups.entries()) {
    const row = group.features.findIndex(({ feature }) => !known.has(feature));
    if (row >= 0) return wrong(['groups', place, 'features', row, 'feature'], 'is in the list');
  }
  if (!once(reply.groups.map(({ path }) => path))) return wrong(['groups'], 'a group is there once');
  return reply.remapping && remapping_wrong(reply.remapping, reply);
}

function cells_wrong(cells: z.infer<typeof map_cells_schema>, held: readonly MapEntry[]): Wrong {
  for (const window of MAP_WINDOWS) {
    const within = held.filter((entry) => entry.window === window);
    if (cells[window].entries.join() !== within.map(({ id }) => id).join()) return wrong([window, 'entries'], 'are the entries of this window that belong here, in their order');
    if (!same_counts(cells[window], map_direction_counts(within))) return wrong([window], 'counts its entries');
  }
  return merges_wrong(cells);
}

function merges_wrong(cells: Merges): Wrong {
  const merges = MAP_WINDOWS.reduce((sum, window) => sum + (cells[window].unproven_merges ?? 0), 0);
  return merges > cells.exceptions ? wrong(['exceptions'], 'has the merges that nothing proves') : null;
}
type Merges = { exceptions: number } & Record<MapWindow, { unproven_merges: number | null }>;

/** What counts is counted again. What does not is held to what it can be: `_check_branches` of the Python twin says how. */
function branches_wrong({ features, entries, exceptions }: MapDirectionReply): Wrong {
  const fault = map_tree_fault(features);
  if (fault) return wrong(['features', fault.at, 'parent'], fault.message);
  const held = map_branch_entries(features, entries);
  const excepted = exceptions.reduce((sum, row) => sum + row.entries, 0);
  for (const [place, feature] of features.entries()) {
    const whole = feature.own_and_below;
    const parts = [feature, ...features.filter(({ parent }) => parent === feature.id).map(({ own_and_below }) => own_and_below)];
    const found = branch_wrong(whole, parts, held.get(feature.id)!) ?? (whole.exceptions > excepted ? wrong(['exceptions'], 'are of the project') : null);
    if (found) return { ...found, path: ['features', place, 'own_and_below', ...found.path] };
  }
  return null;
}

function branch_wrong(whole: MapDirectionFeature['own_and_below'], parts: ReadonlyArray<Merges & { partial: boolean }>, held: readonly MapEntry[]): Wrong {
  for (const window of MAP_WINDOWS) {
    if (!same_counts(whole[window], map_direction_counts(held.filter((entry) => entry.window === window)))) return wrong([window], 'counts each entry of the branch once');
    if (!is_union(whole[window].unproven_merges, parts.map((part) => part[window].unproven_merges))) return wrong([window, 'unproven_merges'], 'are those of its parts, each once');
  }
  if (!is_union(whole.exceptions, parts.map(({ exceptions }) => exceptions))) return wrong(['exceptions'], 'are those of its parts, each once');
  return merges_wrong(whole) ?? (whole.partial === parts.some(({ partial }) => partial) ? null : wrong(['partial'], 'is what any part of it is'));
}

/** Whether sets of these sizes can come to one of this size. What is unknown of one is unknown of all. */
function is_union(number: number | null, parts: ReadonlyArray<number | null>): boolean {
  const known = parts.filter((part) => part !== null);
  if (number === null || known.length < parts.length) return number === null && known.length < parts.length;
  return number >= Math.max(...known) && number <= known.reduce((sum, part) => sum + part, 0);
}

function touch_wrong({ touch, current, prior, first_at, last_at }: MapDirectionFeature): Wrong {
  const [now, before] = [touched(current), touched(prior)];
  if ((touch !== null) !== now || (touch === 'continuing') !== (now && before)) return wrong(['touch'], 'is what the two windows say');
  const together = first_at === null || last_at === null ? first_at === last_at : first_at <= last_at;
  return together ? null : wrong(['last_at'], 'is there with the first, and not before it');
}

function remapping_wrong({ version, features, moved }: MapRemapping, reply: MapDirectionReply): Wrong {
  const was = new Set(features.map(({ id }) => id));
  const now = new Map(reply.entries.map((entry) => [entry.id, entry.features.map(({ feature }) => feature)]));
  for (const [place, { entry, before, after }] of moved.entries()) {
    const here = now.get(entry);
    if (before.some((feature) => !was.has(feature))) return wrong(['remapping', 'moved', place, 'before'], 'names features of that version');
    if (!here || !same_set(after, here) || same_set(before, after)) return wrong(['remapping', 'moved', place, 'after'], 'is where the entry is now, and not where it was');
  }
  return version === reply.version ? wrong(['remapping', 'version'], 'is another version') : null;
}

// ── One feature ───────────────────────────────────────────────────────────────────────────────────────────────

const history_shape = z.strictObject({
  ...about,
  version: count_schema,
  feature: map_named_feature_schema.nullable(),
  total: count_schema,
  counted: count_schema,
  entries: z.array(map_entry_schema).max(MAP_PAGE_MAX),
  questions: questions_schema,
  next_after: entry_id_schema.nullable(),
  ...beside,
});
export type MapFeatureHistoryReply = z.infer<typeof history_shape>;

/** 200 for `feature_history`: everything up to the cutoff, the newest first, and after that what nobody dated. `counted` of `total` count. */
export const map_feature_history_reply_schema = history_shape.superRefine((reply, ctx) => {
  const found = both_wrong(reply) ?? history_wrong(reply);
  if (found) ctx.addIssue({ code: 'custom', ...found });
});

function history_wrong({ feature, total, counted, entries, next_after }: MapFeatureHistoryReply): Wrong {
  if (counted > total) return wrong(['counted'], 'are of them');
  if (entries.length > total) return wrong(['entries'], 'are of them');
  for (const [place, entry] of entries.entries()) {
    const here = feature ? entry.features.some((each) => each.feature === feature.id) : entry.features.length === 0;
    if (!here) return wrong(['entries', place, 'features'], 'have the one that was asked about');
    const before = entries[place - 1];
    if (before && entry.at !== null && (before.at === null || entry.at > before.at)) return wrong(['entries', place, 'at'], 'is newest first, and what has no time comes last');
  }
  return next_after !== null && entries.at(-1)?.id !== next_after ? wrong(['next_after'], 'is the last of the page') : null;
}

/** Which reply answers which op. */
export const map_direction_reply_schemas = { project_direction: map_direction_reply_schema, feature_history: map_feature_history_reply_schema } as const;
