import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { parse_session_row } from '../../src/engine/terminal/terminal-status-logic.ts';

/**
 * The page's half of the `/snapshot` contract: every row key the page reads is one the bridge pins, so a key the
 * page depends on that the bridge renames fails on both sides. The list both languages read, and why it only grows,
 * is `schemas/tests/fixtures/snapshot-keys.json`; the bridge's half is `bridge/tests/test_snapshot_contract.py`.
 */

interface Pinned {
    row: Record<string, string>;
}

const PINNED = JSON.parse(
    readFileSync(new URL('../../../schemas/tests/fixtures/snapshot-keys.json', import.meta.url), 'utf8'),
) as Pinned;
const PARSER = readFileSync(new URL('../../src/engine/terminal/terminal-status-logic.ts', import.meta.url), 'utf8');

/** The body of `parse_session_row`, read as text: the function down to the first closing brace at column 0. */
function parser_body(): string {
    const start = PARSER.indexOf('export function parse_session_row(');
    assert.ok(start >= 0, 'parse_session_row is gone from terminal-status-logic.ts: update this pin');
    const end = PARSER.indexOf('\n}\n', start);
    assert.ok(end > start, 'parse_session_row has no closing brace at column 0 any more: update this pin');
    return PARSER.slice(start, end);
}

/** Every `raw.<key>` the parser reads off the wire. */
const READ = [...new Set([...parser_body().matchAll(/\braw\.([a-z_]+)\b/g)].map((m) => m[1]!))].sort();

/** The fields `SessionStatus` declares: what the rest of the page may read off a parsed row. */
function declared(): string[] {
    const start = PARSER.indexOf('export interface SessionStatus {');
    assert.ok(start >= 0, 'SessionStatus is gone from terminal-status-logic.ts: update this pin');
    const body = PARSER.slice(start, PARSER.indexOf('\n}\n', start));
    return [...body.matchAll(/^ {4}([a-z_]+)\??:/gm)].map((m) => m[1]!);
}

/** A name the page reads under one key and keeps under another (step 6.8's legacy names). */
const FOLDED: Record<string, string> = { crew: 'worker' };

/**
 * A valid value for every key the parser reads, so a key it drops is a key it lost, never one it refused. Invented.
 * A key the parser starts reading needs a line here; the failure names it.
 */
const SAMPLE: Record<string, unknown> = {
    session: 'vc-7',
    state: 'busy',
    lineage: { purpose: 'plan', id: '0b1c2d3e-4f50-4a61-8b72-9c8d7e6f5a41', parent_id: '1c2d3e4f-5061-4b72-8c83-ad9e8f7a6b52', parent_name: 'vc-6' },
    auto_name: 'tidy-shelf',
    created_at: 1_764_300_000,
    work_tree: { path: '/fixture/shelf-tree', branch: 'shelf-step', main: '/fixture/shelf', by: 'cwd' },
    pr_links: [
        { url: 'https://github.com/o/shelf/pull/5', number: 5, repo: 'o/shelf' },
        { url: 'https://github.com/o/shelf/pull/4', number: 4, repo: 'o/shelf' },
    ],
    background_jobs: 2,
    open_work: true,
    work_done: false,
    answer_to_read: false,
    answer_read: true,
    starred: true,
    paused: true,
    paused_until: 1_764_400_000,
    pause_seen: true,
    open_work_p: 0.8,
    stop_failure: { error: 'rate_limit', limit: 'five_hour', resets_at: 1_764_310_000, message: 'Limit reached' },
    fresh: true,
    quiet: true,
    next_step: {
        kind: 'suggest',
        action: 'pr',
        label: 'PR',
        reason: 'The branch is pushed and its checks passed.',
        evidence: null,
        source: 'rules',
        model_version: 'rules-1',
        hash: '0123456789abcdef',
    },
    lead: { run: 'R1130-ab12', open_decisions: 1, merge: 'manual' },
    worker: { run: 'R1130-ab12', step: 'S2' },
    // Legacy (step 6.8): `worker` was `crew` before 0.1.0; a bridge still writes both for one release.
    crew: { run: 'R1130-ab12', step: 'S2' },
    children_running: 2,
    open_work_seen: true,
    open_work_repeat: true,
    open_work_graded: true,
    open_work_held: true,
    open_work_labelled: true,
    stuck: { kind: 'repeat_failure', count: 4, seconds: null },
    inferred_job: true,
    exited: true,
    exit_code: 3,
    tasks: { done: 2, total: 5, current: 'Wire it' },
    playbook: { run: 'RUN-0a1b2c3d', playbook: 'P-0a1b2c3d', step: 'fern', title: 'Morning round', step_title: 'Water the fern' },
    playbook_group: { playbook: 'P-0a1b2c3d', title: 'Morning round', run: { id: 'RUN-0a1b2c3d', done: 1, total: 3 } },
    step_open: true,
    step_done: true,
    plan: { done: 1, total: 4, current: 'Draw the chip', title: 'Shelf progress' },
    plan_run: { done: 1, total: 4, current: '1.2 Draw the chip', title: 'Shelf progress' },
};

describe('the /snapshot row contract, from the page', () => {
    it('keeps the identity if a newer bridge sends an unknown purpose', () => {
        const id = '0b1c2d3e-4f50-4a61-8b72-9c8d7e6f5a41';
        const parse = (purpose: string) => parse_session_row({ session: 'vc-1', lineage: { id, purpose } })?.lineage;
        for (const purpose of ['plan', 'skill', 'fix', 'playbook']) assert.deepEqual(parse(purpose), { id, purpose });
        assert.equal(parse('unknown')?.id, id);
        assert.equal(parse('unknown')?.purpose, undefined);
    });

    it('drops a playbook block that is not one, and keeps its row', () => {
        const playbook = SAMPLE.playbook as Record<string, unknown>;
        const parse = (value: unknown) => parse_session_row({ session: 'vc-1', auto_name: 'fern', playbook: value });
        assert.deepEqual(parse(playbook)?.playbook, playbook);
        const no_title: Record<string, unknown> = { ...playbook };
        delete no_title.title;
        const bad = [null, 'RUN-0a1b2c3d', no_title, { ...playbook, run: '../x' }, { ...playbook, step_title: 'a\nb' }, { ...playbook, title: 'x'.repeat(241) }, { ...playbook, note: 'x' }];
        for (const value of bad) {
            const row = parse(value);
            assert.ok(row && !('playbook' in row), JSON.stringify(value));
            assert.equal(row.auto_name, 'fern');
        }
    });

    it('reads the parser as it is: the scan finds the keys it must', () => {
        // Legacy (step 6.8): the parser still reads `crew`, the worker block's name before 0.1.0.
        for (const key of ['session', 'state', 'lead', 'worker', 'crew', 'stuck']) assert.ok(READ.includes(key), `scan lost ${key}`);
    });

    it('every key the parser reads is pinned', () => {
        const unpinned = READ.filter((key) => !(key in PINNED.row));
        assert.deepEqual(unpinned, [], 'parse_session_row reads a row key snapshot-keys.json does not pin');
    });

    it('every field SessionStatus declares is pinned', () => {
        const unpinned = declared().filter((key) => !(key in PINNED.row));
        assert.deepEqual(unpinned, [], 'SessionStatus declares a row key snapshot-keys.json does not pin');
    });

    it('a row with every pinned key set loses none the parser reads', () => {
        const unsampled = READ.filter((key) => !(key in SAMPLE));
        assert.deepEqual(unsampled, [], 'the parser reads a key this test has no valid sample for: add one to SAMPLE');
        // Every pinned key on the row; the ones the parser does not read carry a placeholder it must pass through.
        const raw: Record<string, unknown> = {};
        for (const key of Object.keys(PINNED.row)) raw[key] = key in SAMPLE ? SAMPLE[key] : `fixture ${key}`;
        const row = parse_session_row(raw) as Record<string, unknown> | null;
        assert.ok(row, 'parse_session_row refused a row with every pinned key set');
        const lost = Object.keys(PINNED.row).filter((key) => {
            const kept = FOLDED[key] ?? key;
            return row[kept] === undefined || row[kept] === null;
        });
        assert.deepEqual(lost, [], 'parse_session_row dropped a pinned key it was given a valid value for');
        for (const key of READ) {
            const value = SAMPLE[key];
            if (typeof value !== 'object' || value === null) assert.equal(row[key], value, `${key} changed on the way through`);
        }
    });
});
