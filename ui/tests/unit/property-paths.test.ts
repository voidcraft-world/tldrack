import test, { describe } from 'node:test';
import assert from 'node:assert/strict';
import * as fc from 'fast-check';

import { longest_containing_root, normalize_dir, path_contains, root_index, same_dir } from '../../src/engine/terminal/path-containment.ts';
import { build_rack_payload, island_for_session, worktree_button_kind, worktree_lookup, type WorktreeRow } from '../../src/engine/terminal/rack-view.ts';
import type { WorkTree } from '../../src/engine/terminal/terminal-status-logic.ts';
import { gate_params } from '../property.ts';

// The index answers from the pieces of the path that is asked about; the rule it must keep is `path_contains`, read root by
// root. Few names and short paths, so that nested, repeated, sibling-prefix and trailing-slash roots all come up often.

const segment = fc.constantFrom('a', 'b', 'ab', 'u', 'wt', '');
const path = fc
    .tuple(fc.constantFrom('/', '~/', '/u/', ''), fc.array(segment, { maxLength: 5 }), fc.constantFrom('', '/', '//'))
    .map(([head, segments, tail]) => head + segments.join('/') + tail);
const odd = fc.constantFrom('', '/', '//', '~', '~/', '~u/a', 'a');
const any_path = fc.oneof({ arbitrary: path, weight: 6 }, { arbitrary: odd, weight: 1 });
const roots = fc.array(any_path, { maxLength: 12 });

/** The rule, a root at a time: the longest that contains it, the first of equal ones. */
function slowly(candidate: string, among: readonly string[]): number {
    let best = -1;
    among.forEach((root, index) => {
        if (path_contains(root, candidate) && (best < 0 || normalize_dir(root).length > normalize_dir(among[best]).length)) best = index;
    });
    return best;
}

/** What `worktree_for_session` was before it had an index. */
function worktree_slowly(session: { session: string; cwd: string | null; work_tree: WorkTree | null }, rows: readonly WorktreeRow[]) {
    const named = rows.find((row) => row.session === session.session);
    if (named) return named;
    const at = session.cwd ? slowly(session.cwd, rows.map((row) => row.path)) : -1;
    if (at >= 0) return rows[at];
    const tree = session.work_tree;
    if (!tree?.branch) return undefined;
    return rows.find(
        (row) => row.branch === tree.branch && same_dir(row.path, tree.path) && (worktree_button_kind(row) === 'cleanup' || row.pr_status === 'open'),
    );
}

describe('a path index answers as the rule does', () => {
    test('root_index', async () => {
        await fc.assert(
            fc.property(roots, fc.array(any_path, { minLength: 1, maxLength: 6 }), (among, asked) => {
                const at = root_index(among);
                for (const candidate of asked) {
                    assert.equal(at(candidate), slowly(candidate, among), `${candidate} in ${JSON.stringify(among)}`);
                    assert.equal(longest_containing_root(candidate, among), among[slowly(candidate, among)] ?? null);
                }
            }),
            gate_params(),
        );
    });

    const name = fc.constantFrom('s1', 's2', 's3');
    const branch = fc.constantFrom('main', 'fix', 'feat');
    const row = fc.record({ session: name, path: any_path, branch, pr_status: fc.constantFrom(null, 'open', 'merged'), dirty: fc.boolean() }).map(
        (known): WorktreeRow => ({ ahead: 0, behind: 0, pr_url: null, pr_error: null, ...known }) as WorktreeRow,
    );
    const session = fc.record({
        session: fc.constantFrom('s1', 'other'),
        cwd: fc.option(any_path),
        work_tree: fc.option(fc.record({ path: any_path, main: fc.constant('/u'), branch: fc.option(branch), by: fc.constant('git') })) as fc.Arbitrary<WorkTree | null>,
    });

    test('worktree_lookup and island_for_session', async () => {
        await fc.assert(
            fc.property(fc.array(row, { maxLength: 8 }), fc.array(session, { maxLength: 4 }), (rows, asked) => {
                const worktree_of = worktree_lookup(rows);
                for (const one of asked) {
                    assert.equal(worktree_of(one), worktree_slowly(one, rows));
                    const where = one.work_tree?.path ?? one.cwd;
                    const at = where ? slowly(where, rows.map((tree) => tree.path)) : -1;
                    const tree = one.work_tree;
                    const unlisted = where && tree ? { path: tree.path, branch: tree.branch, unlisted: true } : undefined;
                    assert.deepEqual(island_for_session(one, rows), rows[at] ?? unlisted);
                }
            }),
            gate_params(),
        );
    });
});

test('a payload of 50 rows reads each of 250 trees once, not once for each row', () => {
    let reads = 0;
    const islands = Array.from({ length: 250 }, (_, n) => ({
        get path() {
            reads += 1;
            return `~/worktrees/app/tree-${n}`;
        },
        branch: `feat/${n}`,
    }));
    const rows = Array.from({ length: 50 }, (_, n) => ({ session: `s${n}`, live: true, cwd: `/home/u/worktrees/app/tree-${n}/src`, display: 'busy' as const }));
    const payload = build_rack_payload({ rows: rows as never, focused: null, reachable: true, max_sessions: 50, islands });
    assert.deepEqual(payload.sessions.map((entry) => entry.island?.label), rows.map((_, n) => `feat/${n}`));
    // Once for the index, and what each drawn island says of its own path.
    assert.ok(reads <= 250 + 50 * 4, `${reads} reads`);
});
