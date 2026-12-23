import test, { describe } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as fc from 'fast-check';
import type { z } from 'zod';

import { session_lineage_schema } from '@tldrack/schemas/session-lineage.ts';
import { next_step_schema } from '@tldrack/schemas/next-step.ts';
import { session_lead_schema, session_worker_schema } from '@tldrack/schemas/lead.ts';
import { plan_schema } from '@tldrack/schemas/plan.ts';
import {
    as_hook_state,
    parse_launch_pick,
    parse_profiles,
    parse_session_row,
    parse_session_rows,
    parse_stop_failure,
    parse_stuck,
    parse_transition_entry,
    parse_usage_limits,
    parse_work_tree,
    type ProfileInfo,
    type SessionStatus,
    type UsageLimits,
} from '../../src/engine/terminal/terminal-status-logic.ts';
import { gate_params } from '../property.ts';

// The page parses whatever a bridge of ANY version sends: an older one that lacks a key, a newer one whose
// value changed type, a proxy that mangled the body. These properties throw that at every parser of the
// `/snapshot` and `/events` wire, two ways: anything at all (`fc.anything()`), and "nearly a row" (the real key
// names, each holding an arbitrary value or a plausible one), which gets an example past the first type check
// and into the field checks behind it. Each parser must not throw, and must return null (or an empty list) or a
// value whose fields hold the types its interface declares. `gate_params()` owns the seed and run count.

// ── what a value off the wire can be ─────────────────────────────────────────

/** A value a near-miss bridge might put under a real key: the right type with a wrong value, the wrong type,
 *  or anything. Numbers include NaN, ±Infinity, -0, fractions and negatives. */
const wire_value: fc.Arbitrary<unknown> = fc.oneof(
    fc.anything(),
    fc.string(),
    fc.string({ unit: 'binary', maxLength: 8 }),
    fc.double(),
    fc.integer({ min: -3, max: 300 }),
    fc.boolean(),
    fc.constant(null),
    fc.constant(undefined),
    fc.array(fc.anything(), { maxLength: 3 }),
);

type Shape = Record<string, fc.Arbitrary<unknown>>;

/** An object with nearly all of `keys` (each the shape's own arbitrary where it names one, else `wire_value`, and
 *  now and then `wire_value` anyway), a few keys dropped, plus an odd extra key: what a bridge one version off
 *  sends. Weighted toward the plausible, so an example gets past a parser's first checks into the ones behind. */
function nearly(keys: readonly string[], shape: Shape = {}): fc.Arbitrary<Record<string, unknown>> {
    const record = Object.fromEntries(keys.map((key) => [key, shape[key] ? fc.oneof({ arbitrary: shape[key], weight: 4 }, { arbitrary: wire_value, weight: 1 }) : wire_value]));
    return fc
        .tuple(fc.record(record), fc.subarray([...keys], { maxLength: Math.max(1, Math.ceil(keys.length / 3)) }), fc.dictionary(fc.string({ maxLength: 6 }), wire_value, { maxKeys: 2 }))
        .map(([known, dropped, extra]) => {
            const value: Record<string, unknown> = { ...extra, ...known };
            for (const key of dropped) delete value[key];
            return value;
        });
}

/** The keys a zod object schema declares: the nested blocks a row carries are validated by these schemas, so
 *  their own key names are what a near-miss looks like. */
function keys_of(schema: z.ZodType): string[] {
    return Object.keys((schema as unknown as { shape: Record<string, unknown> }).shape);
}

const STATES = ['busy', 'background', 'attention', 'free', 'unknown'] as const;
const state_word = fc.oneof(fc.constantFrom(...STATES), fc.string({ maxLength: 12 }));

const work_tree = nearly(['path', 'branch', 'main', 'by'], {
    path: fc.string().map((s) => `/${s}`),
    main: fc.string().map((s) => `/${s}`),
    by: fc.constantFrom('cwd', 'added', 'edited', 'cd', 'moved'),
    branch: fc.oneof(fc.string(), fc.constant(null)),
});
const stuck = nearly(['kind', 'count', 'seconds'], { kind: fc.constantFrom('repeat_failure', 'no_progress', 'other') });
const stop_failure = nearly(['error', 'limit', 'resets_at', 'message'], {
    error: fc.stringMatching(/^[a-z0-9_]{1,41}$/),
    limit: fc.stringMatching(/^[a-z_]{1,12}$/),
});
const activity = nearly(['zone', 'tool', 'detail'], { zone: fc.string({ maxLength: 10 }) });
const usage_window = nearly(['used_percentage', 'resets_at']);
const usage_limits = nearly(['five_hour', 'seven_day', 'age_seconds'], { five_hour: usage_window, seven_day: usage_window });
const standing = nearly(['state', 'error', 'message', 'since'], { state: fc.constantFrom('out', 'ok') });

// Legacy (step 6.8): a bridge one release behind names the worker block this; `parse_session_row` folds it in.
const LEGACY_WORKER_KEY = 'crew';

const ROW_KEYS = [
    'session', 'state', 'lineage', 'auto_name', 'created_at', 'age_seconds', 'message', 'title', 'attached', 'cwd',
    'repo', 'work_tree', 'live', 'activity', 'model', 'usage', 'context_left', 'icon', 'profile', 'tasks',
    'background_jobs', 'open_work', 'open_work_p', 'work_done', 'answer_to_read', 'answer_read', 'starred',
    'children_running', 'open_work_seen', 'open_work_repeat', 'open_work_graded', 'open_work_held', 'open_work_labelled', 'stuck',
    'stop_failure', 'fresh', 'exited', 'exit_code', 'next_step', 'lead', 'worker', LEGACY_WORKER_KEY,
] as const;

const session_row = nearly(ROW_KEYS, {
    session: fc.string({ maxLength: 4 }),
    state: state_word,
    lineage: nearly(keys_of(session_lineage_schema)),
    auto_name: fc.string({ maxLength: 60 }),
    created_at: fc.integer({ min: -1, max: 2 ** 31 }),
    work_tree,
    stuck,
    stop_failure,
    next_step: nearly(keys_of(next_step_schema)),
    lead: nearly(keys_of(session_lead_schema), { run: fc.string({ minLength: 1, maxLength: 4 }), open_decisions: fc.nat(3) }),
    worker: nearly(keys_of(session_worker_schema), { run: fc.string({ minLength: 1, maxLength: 4 }), step: fc.string({ minLength: 1, maxLength: 4 }) }),
    [LEGACY_WORKER_KEY]: nearly(keys_of(session_worker_schema), { run: fc.string({ minLength: 1, maxLength: 4 }), step: fc.string({ minLength: 1, maxLength: 4 }) }),
    exited: fc.constantFrom(true, 'true', 1),
    open_work_p: fc.double({ min: -1, max: 2 }),
});

const profile_id = fc.oneof(fc.stringMatching(/^[a-z0-9][a-z0-9-]{0,31}$/), fc.constantFrom('auto', 'Claude-A', '', '-x'));
const profile = nearly(['id', 'label', 'kind', 'default', 'hooks_ok', 'paused', 'cli_found', 'model_label', 'usage', 'standing'], {
    id: profile_id,
    kind: fc.constantFrom('claude', 'codex', 'antigravity', 'shell', 'gemini'),
    label: fc.string({ maxLength: 14 }),
    usage: usage_limits,
    standing,
});
const launch_pick = nearly(['id', 'label', 'reason', 'spent'], { id: fc.oneof(profile_id, fc.constant(null)) });
const transition = nearly(['ts', 'session', 'from_state', 'to_state', 'event', 'activity'], {
    ts: fc.double(),
    session: fc.string({ maxLength: 4 }),
    from_state: state_word,
    to_state: state_word,
    activity,
});

/** Anything, or nearly the thing: the two inputs every parser below is held to. */
const either = (near: fc.Arbitrary<unknown>): fc.Arbitrary<unknown> => fc.oneof(fc.anything(), near);

// ── what the interfaces declare ──────────────────────────────────────────────
// Each `check_*` throws (an assert) when a parsed value breaks its interface: these are the types, written once,
// that the properties hold every parse to.

const is_string = (v: unknown): v is string => typeof v === 'string';
const is_int = (v: unknown): boolean => typeof v === 'number' && Number.isInteger(v);
const is_finite = (v: unknown): boolean => typeof v === 'number' && Number.isFinite(v);

function field(ok: boolean, where: string, value: unknown): void {
    assert.ok(ok, `${where}: ${JSON.stringify(value) ?? String(value)}`);
}

function check_state(value: unknown, where: string): void {
    field((STATES as readonly unknown[]).includes(value), where, value);
}

function check_work_tree(tree: unknown, where = 'work_tree'): void {
    const t = tree as Record<string, unknown>;
    field(is_string(t.path) && t.path.startsWith('/'), `${where}.path`, t.path);
    field(is_string(t.main) && t.main.startsWith('/'), `${where}.main`, t.main);
    field(t.branch === null || (is_string(t.branch) && t.branch.length > 0), `${where}.branch`, t.branch);
    field(['cwd', 'added', 'edited', 'cd'].includes(t.by as string), `${where}.by`, t.by);
}

function check_stuck(value: unknown, where = 'stuck'): void {
    const s = value as Record<string, unknown>;
    field(s.kind === 'repeat_failure' || s.kind === 'no_progress', `${where}.kind`, s.kind);
    for (const key of ['count', 'seconds']) field(s[key] === null || (is_int(s[key]) && (s[key] as number) >= 0), `${where}.${key}`, s[key]);
}

function check_stop_failure(value: unknown, where = 'stop_failure'): void {
    const s = value as Record<string, unknown>;
    field(is_string(s.error) && /^[a-z0-9_]{1,40}$/.test(s.error), `${where}.error`, s.error);
    field(s.limit === null || is_string(s.limit), `${where}.limit`, s.limit);
    field(s.resets_at === null || (is_finite(s.resets_at) && (s.resets_at as number) > 0), `${where}.resets_at`, s.resets_at);
    field(s.message === null || is_string(s.message), `${where}.message`, s.message);
}

function check_usage_limits(value: UsageLimits, where = 'usage'): void {
    field(typeof value.age_seconds === 'number', `${where}.age_seconds`, value.age_seconds);
    assert.ok(value.five_hour || value.seven_day, `${where}: neither window`);
    for (const key of ['five_hour', 'seven_day'] as const) {
        const window = value[key];
        if (window === undefined) continue;
        field(typeof window.used_percentage === 'number', `${where}.${key}.used_percentage`, window.used_percentage);
        field(window.resets_at === null || typeof window.resets_at === 'number', `${where}.${key}.resets_at`, window.resets_at);
    }
}

function check_activity(value: unknown, where = 'activity'): void {
    const a = value as Record<string, unknown>;
    field(is_string(a.zone), `${where}.zone`, a.zone);
    field(a.tool === null || is_string(a.tool), `${where}.tool`, a.tool);
    field(a.detail === null || is_string(a.detail), `${where}.detail`, a.detail);
}

/** The fields `parse_session_row` answers for. The rest of a row passes through by design (its docstring: "its
 *  consumers validate the fields they draw"), so this holds the parser to its own promise, field by field. */
const OPTIONAL_BOOLEAN_OR_NULL = ['open_work', 'work_done', 'answer_to_read', 'answer_read'] as const;
const OPTIONAL_BOOLEAN = ['starred', 'fresh', 'open_work_seen', 'open_work_repeat', 'open_work_graded', 'open_work_held', 'open_work_labelled'] as const;
const SCHEMA_FIELDS: [keyof SessionStatus, z.ZodType][] = [
    ['lineage', session_lineage_schema],
    ['next_step', next_step_schema],
    ['lead', session_lead_schema],
    ['worker', session_worker_schema],
];

/** An optional field set to `undefined` is absent, as the interface's `?` reads it (JSON never carries one;
 *  a structured clone can). */
function check_session_row(row: SessionStatus): void {
    const r = row as unknown as Record<string, unknown>;
    field(is_string(row.session), 'session', row.session);
    check_state(row.state, 'state');
    if (r.auto_name !== undefined) field(is_string(r.auto_name) && r.auto_name.length > 0 && r.auto_name.length <= 56 && !/[\x00-\x1f\x7f]/.test(r.auto_name), 'auto_name', r.auto_name);
    if (r.created_at !== undefined) field(is_int(r.created_at) && (r.created_at as number) > 0, 'created_at', r.created_at);
    if (r.work_tree !== undefined) check_work_tree(r.work_tree);
    if (r.background_jobs !== undefined) field(r.background_jobs === null || (is_int(r.background_jobs) && (r.background_jobs as number) >= 0), 'background_jobs', r.background_jobs);
    for (const key of OPTIONAL_BOOLEAN_OR_NULL) if (r[key] !== undefined) field(r[key] === null || typeof r[key] === 'boolean', key, r[key]);
    for (const key of OPTIONAL_BOOLEAN) if (r[key] !== undefined) field(typeof r[key] === 'boolean', key, r[key]);
    if (r.open_work_p !== undefined) field(r.open_work_p === null || (is_finite(r.open_work_p) && (r.open_work_p as number) >= 0 && (r.open_work_p as number) <= 1), 'open_work_p', r.open_work_p);
    if (r.stop_failure !== undefined && r.stop_failure !== null) check_stop_failure(r.stop_failure);
    if (r.stuck !== undefined && r.stuck !== null) check_stuck(r.stuck);
    if (r.children_running !== undefined) field(is_int(r.children_running) && (r.children_running as number) > 0, 'children_running', r.children_running);
    for (const [key, schema] of SCHEMA_FIELDS) if (r[key] !== undefined) field(schema.safeParse(r[key]).success, key, r[key]);
    assert.ok(!(LEGACY_WORKER_KEY in r), `${LEGACY_WORKER_KEY}: the legacy name must be folded into worker`);
    if (r.exited !== undefined) field(r.exited === true, 'exited', r.exited);
    if (r.exit_code !== undefined) {
        field(r.exited === true, 'exit_code without exited', r.exit_code);
        field(r.exit_code === null || (is_int(r.exit_code) && (r.exit_code as number) >= 0 && (r.exit_code as number) <= 255), 'exit_code', r.exit_code);
    }
}

function check_profile(p: ProfileInfo): void {
    field(is_string(p.id) && /^[a-z0-9][a-z0-9-]{0,31}$/.test(p.id), 'id', p.id);
    field(is_string(p.label) && p.label.length > 0 && p.label.length <= 10, 'label', p.label);
    field(['claude', 'codex', 'antigravity', 'shell'].includes(p.kind), 'kind', p.kind);
    field(typeof p.default === 'boolean', 'default', p.default);
    field(p.hooks_ok === null || typeof p.hooks_ok === 'boolean', 'hooks_ok', p.hooks_ok);
    field(p.paused === undefined || typeof p.paused === 'boolean', 'paused', p.paused);
    field(typeof p.cli_found === 'boolean', 'cli_found', p.cli_found);
    field(p.model_label === null || (is_string(p.model_label) && p.model_label.length <= 40), 'model_label', p.model_label);
    if (p.usage !== null) check_usage_limits(p.usage, 'usage');
    if (p.standing !== null) {
        field(p.standing.state === 'out', 'standing.state', p.standing.state);
        field(is_string(p.standing.error), 'standing.error', p.standing.error);
        field(p.standing.message === null || is_string(p.standing.message), 'standing.message', p.standing.message);
        field(p.standing.since === null || is_finite(p.standing.since), 'standing.since', p.standing.since);
    }
}

// ── the properties ───────────────────────────────────────────────────────────

/** Hold `parse` to: never throws; null, or a value `check` accepts. */
function holds<T>(input: fc.Arbitrary<unknown>, parse: (value: unknown) => T | null, check: (value: T) => void): void {
    fc.assert(
        fc.property(input, (value) => {
            const parsed = parse(value);
            if (parsed !== null) check(parsed);
        }),
        gate_params(),
    );
}

describe('the /snapshot and /events parsers, on any input', () => {
    test('as_hook_state: always a word of the vocabulary', () => {
        holds(either(state_word), as_hook_state, (state) => check_state(state, 'state'));
    });

    test('parse_stuck', () => holds(either(stuck), parse_stuck, (value) => check_stuck(value)));

    test('parse_stop_failure', () => holds(either(stop_failure), parse_stop_failure, (value) => check_stop_failure(value)));

    test('parse_work_tree', () => holds(either(work_tree), parse_work_tree, (value) => check_work_tree(value)));

    test('parse_usage_limits', () => holds(either(usage_limits), parse_usage_limits, (value) => check_usage_limits(value)));

    test('parse_launch_pick', () => {
        holds(either(launch_pick), parse_launch_pick, (pick) => {
            field(pick.id === null || /^[a-z0-9][a-z0-9-]{0,31}$/.test(pick.id), 'id', pick.id);
            field(pick.label === null || (is_string(pick.label) && pick.label.length <= 10), 'label', pick.label);
            field(is_string(pick.reason) && pick.reason.length <= 120, 'reason', pick.reason);
            field(typeof pick.spent === 'boolean', 'spent', pick.spent);
        });
    });

    test('parse_profiles: well-formed entries, unique ids, at most one default', () => {
        holds(either(fc.array(either(profile), { maxLength: 6 })), parse_profiles, (profiles) => {
            assert.ok(Array.isArray(profiles));
            profiles.forEach(check_profile);
            assert.equal(new Set(profiles.map((p) => p.id)).size, profiles.length, 'two profiles with one id');
            assert.ok(profiles.filter((p) => p.default).length <= 1, 'two defaults');
        });
    });

    test('parse_transition_entry', () => {
        holds(either(transition), parse_transition_entry, (entry) => {
            field(typeof entry.ts === 'number', 'ts', entry.ts);
            field(is_string(entry.session), 'session', entry.session);
            field(is_string(entry.from_state), 'from_state', entry.from_state);
            check_state(entry.to_state, 'to_state');
            field(is_string(entry.event), 'event', entry.event);
            if (entry.activity !== null) check_activity(entry.activity);
        });
    });

    test('parse_session_row: every field it answers for has its declared type', () => {
        holds(either(session_row), parse_session_row, check_session_row);
    });

    test('parse_session_rows: well-formed rows, no more than it was given, no two with one name', () => {
        // Names from a pool of three, so a duplicate is common rather than a once-a-year draw.
        const crowded = fc.array(either(session_row.map((row) => ({ ...row, session: ['a', 'b', 'c'][String(row.session ?? '').length % 3] }))), { maxLength: 8 });
        fc.assert(
            fc.property(either(fc.oneof(crowded, fc.array(either(session_row), { maxLength: 6 }))), (value) => {
                const rows = parse_session_rows(value);
                assert.ok(Array.isArray(rows), 'not a list');
                assert.ok(rows.length <= (Array.isArray(value) ? value.length : 0), `${rows.length} rows from ${Array.isArray(value) ? value.length : 'a non-list'}`);
                rows.forEach(check_session_row);
                const names = rows.map((row) => row.session);
                assert.equal(new Set(names).size, names.length, `two rows with one name: ${JSON.stringify(names)}`);
            }),
            gate_params(),
        );
    });
});

// The shrunk counterexamples of the bugs these properties found, kept as plain cases.
describe('found by the properties', () => {
    test('parse_session_rows keeps the first of two rows with one name', () => {
        const rows = parse_session_rows([{ session: 'a', state: 'busy' }, { session: 'a', state: 'free' }]);
        assert.deepEqual(rows.map((row) => [row.session, row.state]), [['a', 'busy']]);
    });

    test('parse_transition_entry reads a non-text activity tool or detail as null', () => {
        const entry = parse_transition_entry({ ts: 0, session: '', from_state: '', to_state: 'busy', event: 0, activity: { zone: '', tool: 0, detail: 0 } });
        assert.deepEqual(entry?.activity, { zone: '', tool: null, detail: null });
    });
});

// ── the plan contract ────────────────────────────────────────────────────────

type Path = (string | number)[];
interface PlanCase {
    name: string;
    set?: [Path, unknown][];
    plan?: unknown;
}
const vectors = JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/plan-vectors.json', import.meta.url), 'utf8')) as { base: unknown; valid: PlanCase[] };

/** A case's plan: its own, or the base with each `set` pair applied (as `schemas/tests/plan.test.ts` reads it). */
function plan_of(item: PlanCase): unknown {
    if (item.plan !== undefined) return structuredClone(item.plan);
    const plan = structuredClone(vectors.base) as Record<string | number, unknown>;
    for (const [path, value] of item.set ?? []) {
        let at = plan;
        for (const key of path.slice(0, -1)) at = at[key] as Record<string | number, unknown>;
        at[path.at(-1)!] = value;
    }
    return plan;
}

interface ZodNode {
    _zod: { def: { type: string; innerType?: ZodNode; element?: ZodNode; shape?: Record<string, ZodNode>; checks?: { _zod: { def: { check: string; minimum?: number; maximum?: number } } }[] } };
}

/** A free-text field: a plain string whose only checks are lengths. An id, a model name or a date-shaped field
 *  carries a regex, an enum or a literal, and is not free text. Read off the schema itself, so a free-text field
 *  added to the plan format is covered here without an edit. */
function free_text_limits(node: ZodNode): { min: number; max: number } | null {
    const def = node._zod.def;
    if (def.type !== 'string') return null;
    let min = 0;
    let max = 400;
    for (const check of def.checks ?? []) {
        const c = check._zod.def;
        if (c.check === 'min_length') min = c.minimum ?? min;
        else if (c.check === 'max_length') max = c.maximum ?? max;
        else return null;
    }
    return { min, max: Math.min(max, 400) };
}

/** Every free-text field the value holds, as a path and its length limits, by walking it beside the schema. */
function free_text_paths(node: ZodNode, value: unknown, path: Path = []): { path: Path; min: number; max: number }[] {
    const def = node._zod.def;
    if (def.type === 'optional' || def.type === 'nullable') return value == null ? [] : free_text_paths(def.innerType!, value, path);
    if (def.type === 'object' && value && typeof value === 'object') {
        return Object.entries(def.shape!).flatMap(([key, child]) => (key in value ? free_text_paths(child, (value as Record<string, unknown>)[key], [...path, key]) : []));
    }
    if (def.type === 'array' && Array.isArray(value)) return value.flatMap((item, i) => free_text_paths(def.element!, item, [...path, i]));
    const limits = typeof value === 'string' ? free_text_limits(node) : null;
    return limits ? [{ path, ...limits }] : [];
}

function set_at(target: unknown, path: Path, value: unknown): void {
    let at = target as Record<string | number, unknown>;
    for (const key of path.slice(0, -1)) at = at[key] as Record<string | number, unknown>;
    at[path.at(-1)!] = value;
}

describe('the plan contract (@tldrack/schemas/plan.ts), on any input', () => {
    test('safeParse never throws', () => {
        const nearly_plan = nearly(['format', 'title', 'summary', 'models', 'rules', 'phases', 'steps', 'sections', 'imported_from'], {
            steps: fc.array(nearly(Object.keys((vectors.base as { steps: Record<string, unknown>[] }).steps[0]!)), { maxLength: 3 }),
        });
        fc.assert(
            fc.property(either(nearly_plan), (value) => {
                const parsed = plan_schema.safeParse(value);
                assert.equal(typeof parsed.success, 'boolean');
            }),
            gate_params(),
        );
    });

    for (const item of vectors.valid) {
        test(`still accepts "${item.name}" with arbitrary free text inside the limits`, () => {
            const plan = plan_of(item);
            const fields = free_text_paths(plan_schema as unknown as ZodNode, plan);
            assert.ok(fields.length > 0, 'no free-text field found: the schema walk no longer reads this zod');
            // A code point outside the BMP is two UTF-16 units, and zod counts units: half the limit always fits.
            const texts = fc.tuple(...fields.map(({ min, max }) => fc.string({ unit: 'binary', minLength: min, maxLength: Math.floor(max / 2) })));
            fc.assert(
                fc.property(texts, (values) => {
                    const changed = structuredClone(plan);
                    fields.forEach(({ path }, i) => set_at(changed, path, values[i]));
                    const parsed = plan_schema.safeParse(changed);
                    assert.ok(parsed.success, parsed.success ? '' : JSON.stringify(parsed.error.issues));
                }),
                gate_params(),
            );
        });
    }
});
