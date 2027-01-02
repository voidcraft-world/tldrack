/**
 * The features of a project of the map: the parts of its work that the operator names, what belongs to each, and what belongs to none.
 * This file owns the shapes and what a page may send. `bridge/tldrack/project_map/feature_routes.py` is its Python twin, and one exchange
 * defines both: tests/fixtures/map-features.json. How a feature keeps its place, and where a path or a record belongs: owned by
 * `bridge/tldrack/project_map/features.py`, see the note there.
 *
 * - **A list is sent whole.** To rename, to split, to move a border, to put in another order and to leave out are one thing: the list as
 *   it should be. A feature that is there keeps its `id`. A new one has `new-1`, `new-2` and so on, and gets an id once it is accepted.
 *   `overrides` name either. To undo, send an older version again.
 * - **A feature may have one `parent`**, by its id or its `new-1` name, and null is the top. A feature that goes under another keeps its id
 *   and its slot. Refused, each in its own words: the feature itself, one that is not in the list, and a loop.
 * - **Every reply says the parent of each feature**, null also in a list from before there were any. A list that is sent says it for all of
 *   its features, or for none: that is a page that does not know of parents. It is taken while no feature has one, and is `bad_transition`
 *   once the accepted list is a tree, so that no such page flattens it in silence. To flatten it, send null for each.
 * - **A list may leave a parent out.** A child that is sent with the parent that it has now, and that the list no longer has, goes up to the
 *   nearest feature above that stays, or to the top. Name another parent, or null, to choose otherwise. Only the bridge knows the list that
 *   there is, so a request with such a parent passes here and the bridge decides.
 * - **`preview_features` takes what `commit_features` takes**, and says which records that would move or rename, and which parent each
 *   feature has and would have. It keeps nothing. Both name the version that the list was made from, so nobody writes over what another
 *   tab accepted.
 * - **A draft is not a feature.** What a reply proposes, and what a session previews, changes nothing until the operator accepts it.
 * - **`slot` is the place of a feature for good**, for whatever draws the project. The order of the list is the operator's and may change.
 * - **Unassigned is a group like any other**: what no glob and no override explains is counted there and can be listed.
 * - **A feature may share what it has**, so the numbers of all of them together can be more than there is.
 *
 * They are ops of `POST /map` (`project-map.ts`), with the refusals of that, and strict like all of it.
 */
import { z } from 'zod';
import { MAP_FEATURE_ID_RE } from './project-map-ids.ts';

import { finding_submission_id_schema } from './finding-parts.ts';
import {
  MAP_PAGE_DEFAULT,
  MAP_PAGE_MAX,
  MAP_PATH_RE,
  MAP_REV_MAX,
  map_error_reply_schema,
  map_project_id_schema,
  map_project_schema,
  map_record_id_schema,
  map_scope_schema,
} from './project-map.ts';

export const MAP_FEATURES_MAX = 100;
export const MAP_FEATURE_GLOBS_MAX = 20;
export const MAP_FEATURE_OVERRIDES_MAX = 300;
/** What the braces of one glob may multiply to, and of all globs of a list together. */
export const MAP_GLOB_ALTERNATIVES_MAX = 64;
export const MAP_FEATURE_PATTERNS_MAX = 1000;
/** Features that one draft proposes. */
export const MAP_DRAFT_MAX = 12;
export { MAP_FEATURE_ID_RE };
export const MAP_NEW_FEATURE_RE = /^new-[1-9][0-9]{0,2}$/;
/** What a preview says of a record. `moved`: it would belong elsewhere. `renamed`: it stays, and a feature that it is in has another name. */
export const MAP_FEATURE_CHANGES = ['moved', 'renamed'] as const;
export type MapFeatureChange = (typeof MAP_FEATURE_CHANGES)[number];

const BRACES_RE = /\{([^{}]*)\}/g;

/**
 * A glob with its braces written out, or null when that is more than MAP_GLOB_ALTERNATIVES_MAX. Braces with no comma are part of a name.
 * The dialect of each: owned by `bridge/tldrack/path_globs.py`, see the note there.
 */
export function map_glob_patterns(glob: string): string[] | null {
  const done = new Set<string>();
  const left = [glob];
  for (let one = left.shift(); one !== undefined; one = left.shift()) {
    const inner = [...one.matchAll(BRACES_RE)].find((found) => found[1]!.includes(','));
    if (!inner) done.add(one);
    else for (const choice of inner[1]!.split(',')) left.push(one.slice(0, inner.index) + choice + one.slice(inner.index + inner[0].length));
    if (done.size + left.length > MAP_GLOB_ALTERNATIVES_MAX) return null;
  }
  return [...done];
}

const count_schema = z.int().min(0).max(MAP_REV_MAX);
const rev_schema = count_schema.min(1);
const limit_schema = z.int().min(1).max(MAP_PAGE_MAX);
const path_schema = map_scope_schema.shape.paths.element;
const name_schema = map_project_schema.shape.label;
const distinct = (values: readonly unknown[]) => new Set(values).size === values.length;

/** Read from the root of the repository, and never out of it: each of its alternatives is a path like every other. */
export const map_glob_schema = path_schema.refine((glob) => map_glob_patterns(glob)?.every((each) => MAP_PATH_RE.test(each)) ?? false, 'a glob stays in the repository, and its braces are few');
const globs_schema = z.array(map_glob_schema).max(MAP_FEATURE_GLOBS_MAX).refine(distinct, 'a glob is there once');

export const map_feature_id_schema = z.string().regex(MAP_FEATURE_ID_RE);
/** A feature that there is, or one that is new in this list. */
export const map_feature_key_schema = z.union([map_feature_id_schema, z.string().regex(MAP_NEW_FEATURE_RE)]);

const overrides_of = <T extends z.ZodType<string>>(feature: T) =>
  z
    .array(
      z
        .strictObject({ path: path_schema.nullable(), record: map_record_id_schema.nullable(), features: z.array(feature).max(MAP_FEATURES_MAX).refine(distinct, 'a feature is there once') })
        .refine(({ path, record }) => (path === null) !== (record === null), 'is of a path or of a record')
    )
    .max(MAP_FEATURE_OVERRIDES_MAX)
    .refine((overrides) => distinct(overrides.map(({ path, record }) => (path !== null ? `path:${path}` : `record:${record}`))), 'one for each path and record');
/** Where one path, or one record, belongs, whatever the globs say. With no features it is unassigned on purpose. */
export const map_feature_override_schema = overrides_of(map_feature_id_schema).element;
export type MapFeatureOverride = z.infer<typeof map_feature_override_schema>;

/** A feature in a list that is sent. None of its globs: it is there, and empty. */
export const map_proposed_feature_schema = z.strictObject({ id: map_feature_key_schema, name: name_schema, globs: globs_schema, parent: map_feature_key_schema.nullable().optional() });
export type MapProposedFeature = z.infer<typeof map_proposed_feature_schema>;

export type MapBranch = { id: string; parent?: string | null | undefined };
/** What is above a feature, the nearest first. In a loop it is each once, the feature itself too when it is part of it. */
function ancestors(above: ReadonlyMap<string, string | null | undefined>, id: string): Set<string> {
  const met = new Set<string>();
  for (let one = above.get(id); one && !met.has(one); one = above.get(one)) met.add(one);
  return met;
}
/**
 * The first feature whose parent cannot be, by its place in the list, and why. Null: the list is a tree. Without `whole`, a parent that has an
 * id may be missing, because the bridge may know it as one that this list leaves out. Its twin: `tree_fault` in `features.py`.
 */
export function map_tree_fault(features: readonly MapBranch[], whole = true): { at: number; message: string } | null {
  const above = new Map(features.map(({ id, parent }) => [id, parent]));
  for (const [at, { id, parent }] of features.entries()) {
    if (parent === id) return { at, message: 'is another feature, not the feature itself' };
    if (parent && !above.has(parent) && (whole || MAP_NEW_FEATURE_RE.test(parent))) return { at, message: 'names a feature of this list' };
  }
  const at = features.findIndex(({ id }) => ancestors(above, id).has(id));
  return at < 0 ? null : { at, message: 'makes no loop: the features above this one come back to it' };
}
/** The branches that each feature of a tree is in: its own, and that of each feature above it. Its twin: `branches_of` in `features.py`. */
export function map_branches_of(features: readonly MapBranch[]): Map<string, readonly string[]> {
  const above = new Map(features.map(({ id, parent }) => [id, parent]));
  return new Map(features.map(({ id }) => [id, [id, ...ancestors(above, id)]]));
}
/** Whether a list is a tree, with the issue when it is not. */
function check_tree(at: string, features: readonly MapBranch[], ctx: z.RefinementCtx, whole = true): boolean {
  const fault = map_tree_fault(features, whole);
  if (fault) ctx.addIssue({ code: 'custom', path: [at, fault.at, 'parent'], message: fault.message });
  return fault === null;
}

interface List {
  features: Array<MapBranch & { name: string; globs: string[] }>;
  overrides: Array<{ features: string[] }>;
}
/** What the parts of a list may not say together. One that is not `kept` yet may name a parent that it leaves out. */
function check_list({ features, overrides }: List, ctx: z.RefinementCtx, kept = true): boolean {
  const issue = (path: Array<string | number>, message: string) => (ctx.addIssue({ code: 'custom', path, message }), false);
  const ids = new Set(features.map(({ id }) => id));
  if (ids.size !== features.length) return issue(['features'], 'a feature is there once');
  if (!distinct(features.map(({ name }) => name))) return issue(['features'], 'two features have two names');
  const patterns = features.flatMap(({ globs }) => globs).reduce((sum, glob) => sum + (map_glob_patterns(glob)?.length ?? 0), 0);
  if (patterns > MAP_FEATURE_PATTERNS_MAX) return issue(['features'], `all globs together have at most ${MAP_FEATURE_PATTERNS_MAX} alternatives`);
  const silent = features.findIndex(({ parent }) => parent === undefined);
  if (silent >= 0 && features.some(({ parent }) => parent !== undefined)) return issue(['features', silent, 'parent'], 'is there for every feature of a list, or for none');
  if (!check_tree('features', features, ctx, kept)) return false;
  const stray = overrides.findIndex((each) => each.features.some((id) => !ids.has(id)));
  return stray < 0 || issue(['overrides', stray, 'features'], 'names features of this list');
}

// ── Requests ──────────────────────────────────────────────────────────────────────────────────────────────────

/** The list, what belongs to each, and what to none. `version`: how it was then, over the same records. A further page of the paths names the `rev` of the first. */
export const map_features_request_schema = z
  .strictObject({
    op: z.literal('features'),
    project: map_project_id_schema,
    limit: limit_schema.default(MAP_PAGE_DEFAULT),
    version: rev_schema.optional(),
    rev: count_schema.optional(),
    after: path_schema.optional(),
  })
  .refine(({ rev, after }) => after === undefined || rev !== undefined, { path: ['after'], message: 'is of the revision of the first page' });

const list_fields = { features: z.array(map_proposed_feature_schema).max(MAP_FEATURES_MAX), overrides: overrides_of(map_feature_key_schema) };
/** What a list would change. `if_version` is the version that it was made from, and 0 before there is one. */
export const map_preview_features_request_schema = z
  .strictObject({
    op: z.literal('preview_features'),
    project: map_project_id_schema,
    if_version: count_schema,
    ...list_fields,
    limit: limit_schema.default(MAP_PAGE_DEFAULT),
    rev: count_schema.optional(),
    before: rev_schema.optional(),
  })
  .superRefine((asked, ctx) => {
    if (!check_list(asked, ctx, false)) return;
    if (asked.before !== undefined && (asked.rev === undefined || asked.before > asked.rev)) ctx.addIssue({ code: 'custom', path: ['before'], message: 'is of the revision of the first page' });
  });
/** Accept a list. `press` is made once by the client, so the same request again makes no second version. */
export const map_commit_features_request_schema = z
  .strictObject({ op: z.literal('commit_features'), press: finding_submission_id_schema, project: map_project_id_schema, if_version: count_schema, ...list_fields })
  .superRefine((asked, ctx) => void check_list(asked, ctx, false));

/** Who may ask each: see `MAP_OPS`. A session may look and try, and only the operator, from a page, accepts. */
export const MAP_FEATURE_OPS = { features: 'reader', preview_features: 'reader', commit_features: 'operator' } as const;
export type MapFeatureOp = keyof typeof MAP_FEATURE_OPS;
export const map_feature_request_schema = z.discriminatedUnion('op', [map_features_request_schema, map_preview_features_request_schema, map_commit_features_request_schema]);
export type MapFeatureRequest = z.input<typeof map_feature_request_schema>;

// ── Replies ───────────────────────────────────────────────────────────────────────────────────────────────────

/** How many paths and how many records belong somewhere. */
export const map_feature_tally_schema = z.strictObject({ paths: count_schema, records: count_schema });
export type MapFeatureTally = z.infer<typeof map_feature_tally_schema>;
const accepted_fields = { id: map_feature_id_schema, slot: rev_schema, name: name_schema, globs: globs_schema, parent: map_feature_id_schema.nullable() };
export const map_accepted_feature_schema = z.strictObject(accepted_fields);
export type MapAcceptedFeature = z.infer<typeof map_accepted_feature_schema>;
export const map_feature_schema = z.strictObject({ ...accepted_fields, holds: map_feature_tally_schema });
export type MapFeature = z.infer<typeof map_feature_schema>;

const sorted = (paths: readonly string[]) => paths.every((path, i) => i === 0 || code_points(paths[i - 1]!, path) < 0);
/** The order of two paths as the bridge has it: by code point, where `<` goes by UTF-16. */
function code_points(a: string, b: string): number {
  const [left, right] = [[...a], [...b]];
  const at = left.findIndex((char, i) => char !== right[i]);
  return at < 0 ? left.length - right.length : at >= right.length ? 1 : left[at]!.codePointAt(0)! - right[at]!.codePointAt(0)!;
}
const slots_once = (features: Array<{ slot: number | null }>) => distinct(features.map(({ slot }) => slot).filter((slot) => slot !== null));

/**
 * 200 for `features`. `rev` is the revision of the project that was looked at, `version` that of the list and `latest` its newest. Both are 0
 * before the operator accepted one, and then `accepted_at` is null. `paths` is a page of what is unassigned, in order, and `next_after`
 * asks for the next. `draft` is what the bridge would propose for all of it, and is empty for an older version.
 */
export const map_features_reply_schema = z
  .strictObject({
    project: map_project_schema,
    rev: count_schema,
    version: count_schema,
    latest: count_schema,
    accepted_at: count_schema.nullable(),
    features: z.array(map_feature_schema).max(MAP_FEATURES_MAX),
    overrides: overrides_of(map_feature_id_schema),
    unassigned: map_feature_tally_schema,
    paths: z.array(path_schema).max(MAP_PAGE_MAX),
    next_after: path_schema.nullable(),
    draft: z.array(map_proposed_feature_schema.extend({ id: z.string().regex(MAP_NEW_FEATURE_RE), parent: map_feature_key_schema.nullable() })).max(MAP_DRAFT_MAX),
  })
  .superRefine((reply, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    const { version, latest, accepted_at, features, overrides, unassigned, paths, next_after, draft } = reply;
    if (version > latest) return issue(['version'], 'is not newer than the newest');
    if ((version === 0) !== (accepted_at === null)) return issue(['accepted_at'], 'is there once a list was accepted');
    if (version === 0 && features.length + overrides.length > 0) return issue(['features'], 'are there once a list was accepted');
    if (!check_list({ features, overrides }, ctx)) return;
    if (!slots_once(features)) return issue(['features'], 'two features have two places');
    if (!sorted(paths)) return issue(['paths'], 'are in order, each once');
    if (paths.length > unassigned.paths) return issue(['paths'], 'are no more than there are');
    if (next_after !== null && next_after !== paths.at(-1)) return issue(['next_after'], 'is the last of the page');
    if (!distinct(draft.map(({ id }) => id))) return issue(['draft'], 'a feature is there once');
    check_tree('draft', draft, ctx);
  });
export type MapFeaturesReply = z.infer<typeof map_features_reply_schema>;

/**
 * A feature of a previewed list. `slot` null: it gets its place when it is accepted. `before` null: it is not in the list that there is.
 * Its parent changes when `parent` is not `before.parent`. When `before.parent` is one of the `removed`, that is where this child goes.
 */
export const map_previewed_feature_schema = z
  .strictObject({
    id: map_feature_key_schema,
    slot: rev_schema.nullable(),
    name: name_schema,
    globs: globs_schema,
    parent: map_feature_key_schema.nullable(),
    before: z.strictObject({ name: name_schema, parent: map_feature_id_schema.nullable(), holds: map_feature_tally_schema }).nullable(),
    holds: map_feature_tally_schema,
  })
  .refine(({ id, slot }) => MAP_NEW_FEATURE_RE.test(id) === (slot === null), { path: ['slot'], message: 'is there for a feature that has one' })
  .refine(({ slot, before }) => slot !== null || before === null, { path: ['before'], message: 'is of a feature that there is' });
export type MapPreviewedFeature = z.infer<typeof map_previewed_feature_schema>;

/** A record that the list would change, with the features that it is in and those that it would be in. None: unassigned. */
export const map_affected_schema = z
  .strictObject({
    record: map_record_id_schema,
    rev: rev_schema,
    title: name_schema,
    change: z.enum(MAP_FEATURE_CHANGES),
    before: z.array(map_feature_id_schema).max(MAP_FEATURES_MAX).refine(distinct),
    after: z.array(map_feature_key_schema).max(MAP_FEATURES_MAX).refine(distinct),
  })
  .refine(({ change, before, after }) => (change === 'renamed') === (before.length === after.length && before.every((id) => after.includes(id))), { path: ['change'], message: 'is what the two lists say' });
export type MapAffected = z.infer<typeof map_affected_schema>;

/** 200 for `preview_features`. `removed` is what the list leaves out. `moved` and `renamed` count all records, and `affected` is a page of them, the newest first. */
export const map_preview_features_reply_schema = z
  .strictObject({
    project: map_project_schema,
    rev: count_schema,
    version: count_schema,
    features: z.array(map_previewed_feature_schema).max(MAP_FEATURES_MAX),
    removed: z.array(map_feature_schema).max(MAP_FEATURES_MAX),
    unassigned: z.strictObject({ before: map_feature_tally_schema, after: map_feature_tally_schema }),
    moved: count_schema,
    renamed: count_schema,
    affected: z.array(map_affected_schema).max(MAP_PAGE_MAX),
    next_before: rev_schema.nullable(),
  })
  .superRefine(({ rev, features, removed, moved, renamed, affected, next_before }, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    const before = new Set([...removed.map(({ id }) => id), ...features.filter((each) => each.before !== null).map(({ id }) => id)]);
    const after = new Set(features.map(({ id }) => id));
    if (after.size !== features.length) return issue(['features'], 'a feature is there once');
    if (!slots_once([...features, ...removed])) return issue(['features'], 'two features have two places');
    if (!distinct(removed.map(({ id }) => id)) || removed.some(({ id }) => after.has(id))) return issue(['removed'], 'are not in the list');
    if (!check_tree('features', features, ctx)) return;
    const stray = (parent: string | null | undefined) => !!parent && !before.has(parent);
    for (const [i, each] of features.entries()) if (stray(each.before?.parent)) return issue(['features', i, 'before', 'parent'], 'names a feature that there is');
    for (const [i, { parent }] of removed.entries()) if (stray(parent)) return issue(['removed', i, 'parent'], 'names a feature that there is');
    for (const [i, each] of affected.entries()) {
      if (each.rev > rev) return issue(['affected', i, 'rev'], 'is not newer than the view');
      if (i > 0 && each.rev >= affected[i - 1]!.rev) return issue(['affected', i, 'rev'], 'the newest first');
      if (each.before.some((id) => !before.has(id))) return issue(['affected', i, 'before'], 'names features that there are');
      if (each.after.some((id) => !after.has(id))) return issue(['affected', i, 'after'], 'names features of the list');
    }
    for (const [name, all] of [['moved', moved], ['renamed', renamed]] as const) {
      if (affected.filter(({ change }) => change === name).length > all) return issue([name], 'counts all of them');
    }
    if (next_before !== null && next_before !== affected.at(-1)?.rev) return issue(['next_before'], 'is the last of the page');
  });
export type MapPreviewFeaturesReply = z.infer<typeof map_preview_features_reply_schema>;

/** 200 for `commit_features`: the list as it was accepted, in the order that it was sent, so a new feature finds its id at its place. `replayed`: it was there before. */
export const map_commit_features_reply_schema = z
  .strictObject({
    ok: z.literal(true),
    version: count_schema,
    accepted_at: count_schema.nullable(),
    features: z.array(map_accepted_feature_schema).max(MAP_FEATURES_MAX),
    overrides: overrides_of(map_feature_id_schema),
    replayed: z.boolean(),
  })
  .superRefine((reply, ctx) => {
    const issue = (path: Array<string | number>, message: string) => ctx.addIssue({ code: 'custom', path, message });
    if ((reply.version === 0) !== (reply.accepted_at === null)) return issue(['accepted_at'], 'is there once a list was accepted');
    if (!check_list(reply, ctx)) return;
    if (!slots_once(reply.features)) return issue(['features'], 'two features have two places');
  });
export type MapCommitFeaturesReply = z.infer<typeof map_commit_features_reply_schema>;

export const map_feature_reply_schemas = {
  features: map_features_reply_schema,
  preview_features: map_preview_features_reply_schema,
  commit_features: map_commit_features_reply_schema,
} as const satisfies Readonly<Record<MapFeatureOp, z.ZodType>>;

// ── Refusals ──────────────────────────────────────────────────────────────────────────────────────────────────

/** The list as a refusal has it: the number of its newest version. */
export const map_features_current_schema = z.strictObject({ kind: z.literal('features'), version: count_schema });
/**
 * A refusal of MAP_REFUSALS. `invalid`: also a parent that only the bridge can refuse, at its place in the list. `bad_transition`: the list
 * says no parents, and what there is is a tree. `stale_rev`: another list was accepted since `if_version`. `unknown_ref`: the project never
 * had such a feature, or has no such record. `ahead`: that version or revision is still to come. `full`: the project has all the versions it
 * may have.
 */
export const map_features_error_schema = z
  .strictObject({ ...map_error_reply_schema.shape, current: map_features_current_schema.optional() })
  .refine(({ code, current }) => (code === 'stale_rev') === (current !== undefined), { path: ['current'], message: 'a stale version, and no other refusal, comes with what it is now' })
  .refine(({ code, reason }) => (code === 'unplaced') === (reason !== undefined), { path: ['reason'], message: 'an unplaced project, and no other refusal, comes with why' });
export type MapFeaturesError = z.infer<typeof map_features_error_schema>;
