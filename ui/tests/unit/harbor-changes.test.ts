import test from 'node:test';
import assert from 'node:assert/strict';
import {
    build_changes_view,
    force_remove_caption,
    force_remove_is_safe,
    patch_lines,
    stat_for,
    summary_line,
} from '../../src/engine/terminal/harbor-changes.ts';
import type {
    WorktreeChangeRow,
    WorktreeChanges,
} from '../../src/agent-rack/worktree-client.ts';

// ── the fixture: `~/worktrees/my-app/testing-worktree`, 2026-09-06 ──────
//
// The worktree whose `git worktree remove` refusal is the reason this module
// exists — two modified docs and two untracked ones — plus the shapes it did
// not happen to hold: a binary, a rename, and an untracked file too big to
// count.

function row(over: Partial<WorktreeChangeRow> & { path: string }): WorktreeChangeRow {
    return {
        orig_path: null,
        index: ' ',
        worktree: 'M',
        kind: 'modified',
        staged: false,
        added: 0,
        removed: 0,
        binary: false,
        bytes: null,
        ...over,
    };
}

const FILES: WorktreeChangeRow[] = [
    row({ path: 'docs/guides/faq.html', added: 10, removed: 0 }),
    row({ path: 'docs/guides/migration-guide.html', added: 11, removed: 0 }),
    row({
        path: 'docs/guides/release-notes-2026.html',
        index: '?', worktree: '?', kind: 'untracked', added: 500, removed: 0, bytes: 34_197,
    }),
    row({
        path: 'docs/guides/release-notes-2026.md',
        index: '?', worktree: '?', kind: 'untracked', added: 175, removed: 0, bytes: 17_739,
    }),
];

function changes(over: Partial<WorktreeChanges> = {}): WorktreeChanges {
    const files = over.files ?? FILES;
    const added = files.reduce((sum, file) => sum + (file.binary ? 0 : (file.added ?? 0)), 0);
    const removed = files.reduce((sum, file) => sum + (file.binary ? 0 : (file.removed ?? 0)), 0);
    const kinds: Record<string, number> = {};
    for (const file of files) kinds[file.kind] = (kinds[file.kind] ?? 0) + 1;
    return {
        branch: 'testing-worktree',
        path_label: '~/worktrees/my-app/testing-worktree',
        managed: true,
        files,
        summary: { files: files.length, added, removed, binary: files.filter((f) => f.binary).length, kinds },
        truncated: false,
        patch: null,
        error: null,
        adopted: null,
        ...over,
    };
}

/** A `ChangesAdopted` block: adopted, with `unpreserved` as given. */
function adopted(unpreserved: string[] | null): NonNullable<WorktreeChanges['adopted']> {
    return {
        at: 1_788_000_000,
        files: FILES.map((file) => file.path),
        ref: 'refs/tldrack/adopted/testing-worktree',
        unpreserved,
        error: unpreserved === null ? 'could not compare against the anchored snapshot' : null,
    };
}

// ── stat_for: null is not zero ──────────────────────────────────────────────

test('stat_for prints only the non-zero terms', () => {
    assert.equal(stat_for(row({ path: 'a', added: 10, removed: 0 })), '+10');
    assert.equal(stat_for(row({ path: 'a', added: 0, removed: 4 })), '−4');
    assert.equal(stat_for(row({ path: 'a', added: 10, removed: 4 })), '+10 −4');
});

test('a tracked file with no line change still says something', () => {
    // A mode change. A blank cell here reads as a bug in the panel.
    assert.equal(stat_for(row({ path: 'a', added: 0, removed: 0 })), '±0');
});

test('a binary says BINARY, never +0', () => {
    const binary = row({ path: 'a.mp4', binary: true, added: null, removed: null });
    assert.equal(stat_for(binary), 'BINARY');
});

test('an uncounted untracked file falls back to its size on disk', () => {
    // 40 MB rendered as `+0` is the one reading that gets FORCE pressed by
    // mistake.
    const big = row({
        path: 'dump.sql', kind: 'untracked', index: '?', worktree: '?',
        added: null, removed: null, bytes: 41_943_040,
    });
    assert.equal(stat_for(big), '40 MB');
});

test('an unmeasurable row with no size prints nothing rather than a lie', () => {
    assert.equal(stat_for(row({ path: 'a', added: null, removed: null })), '');
});

// ── summary_line ────────────────────────────────────────────────────────────

test('the caption sizes the decision and drops every zero term', () => {
    assert.equal(summary_line(changes()), '4 FILES · +696');
});

test('one kind is named in the caption, several are not', () => {
    // With one band the bands are gone, so the caption is the only telling.
    const only_untracked = changes({ files: FILES.slice(2) });
    assert.equal(summary_line(only_untracked), '2 FILES · UNTRACKED · +675');
});

test('the caption counts binaries separately from the line totals', () => {
    const with_binary = changes({
        files: [...FILES, row({ path: 'brag.mp4', kind: 'deleted', index: 'D', binary: true, added: null, removed: null })],
    });
    assert.match(summary_line(with_binary), /1 BINARY$/);
});

test('an empty worktree says so in words', () => {
    assert.equal(summary_line(changes({ files: [] })), 'NO UNCOMMITTED CHANGES');
});

test('a single file is singular', () => {
    assert.equal(summary_line(changes({ files: [FILES[0]] })), '1 FILE · MODIFIED · +10');
});

// ── build_changes_view ──────────────────────────────────────────────────────

test('rows are banded by kind, and no row repeats its band', () => {
    const view = build_changes_view(changes());
    assert.deepEqual(view.groups.map((group) => group.kind), ['untracked', 'modified']);
    assert.deepEqual(view.groups.map((group) => group.label), ['UNTRACKED 2', 'MODIFIED 2']);
    assert.deepEqual(view.groups.map((group) => group.rows.length), [2, 2]);
});

test('what is gone or new bands ABOVE what merely moved', () => {
    const view = build_changes_view(changes({
        files: [
            row({ path: 'a.ts' }),
            row({ path: 'b.ts', kind: 'deleted', index: 'D' }),
            row({ path: 'c.ts', kind: 'conflicted', index: 'U', worktree: 'U' }),
        ],
    }));
    assert.deepEqual(view.groups.map((group) => group.kind), ['conflicted', 'deleted', 'modified']);
});

test('one band prints no head — the caption already said it', () => {
    const view = build_changes_view(changes({ files: FILES.slice(0, 2) }));
    assert.equal(view.groups.length, 1);
    assert.equal(view.groups[0].label, '');
});

test('a row splits its directory from its name', () => {
    const view = build_changes_view(changes());
    const row_view = view.groups[1].rows[0];
    assert.equal(row_view.dir, 'docs/guides/');
    assert.equal(row_view.name, 'faq.html');
    assert.equal(row_view.key, 'docs/guides/faq.html');
});

test('a file at the root has no directory half', () => {
    const view = build_changes_view(changes({ files: [row({ path: 'README.md' })] }));
    assert.equal(view.groups[0].rows[0].dir, '');
    assert.equal(view.groups[0].rows[0].name, 'README.md');
});

test('the bar scales against the biggest change and splits by sign', () => {
    const view = build_changes_view(changes({
        files: [
            row({ path: 'big.ts', added: 75, removed: 25 }),   // 100 lines — the scale
            row({ path: 'small.ts', added: 10, removed: 10 }),  // 20
        ],
    }));
    const [big, small] = view.groups[0].rows;
    assert.equal(big.bar_pct, 100);
    assert.equal(big.add_pct, 75);
    assert.equal(small.bar_pct, 20);
    assert.equal(small.add_pct, 50);
});

test('a binary draws no bar — its readout is the whole story', () => {
    const view = build_changes_view(changes({
        files: [
            row({ path: 'a.ts', added: 50, removed: 0 }),
            row({ path: 'b.mp4', kind: 'deleted', index: 'D', binary: true, added: null, removed: null }),
        ],
    }));
    const binary = view.groups.flatMap((group) => group.rows).find((r) => r.path === 'b.mp4');
    assert.equal(binary?.bar_pct, 0);
    assert.equal(binary?.add_pct, null);
});

test('a list of nothing but binaries divides by no zero', () => {
    const view = build_changes_view(changes({
        files: [row({ path: 'a.mp4', binary: true, added: null, removed: null })],
    }));
    assert.equal(view.groups[0].rows[0].bar_pct, 0);
});

test('a rename carries its source, and the title says where it came from', () => {
    const view = build_changes_view(changes({
        files: [row({ path: 'new.py', orig_path: 'old.py', kind: 'renamed', index: 'R' })],
    }));
    const renamed = view.groups[0].rows[0];
    assert.equal(renamed.from, 'old.py');
    assert.match(renamed.title, /from old\.py/);
});

test('the title carries the prose the readout does not print', () => {
    const view = build_changes_view(changes());
    const untracked = view.groups[0].rows[0];
    assert.match(untracked.title, /^Untracked — no commit anywhere holds this file/);
    assert.match(untracked.title, /docs\/guides\/release-notes-2026\.html$/);
});

test('a git failure is neither clean nor a file list', () => {
    const view = build_changes_view(changes({ files: [], error: 'fatal: not a git repository' }));
    assert.equal(view.summary, 'COULD NOT READ');
    // "nothing to lose" is the reading that must never come from a failed probe.
    assert.equal(view.clean, false);
    assert.equal(view.error, 'fatal: not a git repository');
});

test('an empty worktree is clean', () => {
    const view = build_changes_view(changes({ files: [] }));
    assert.equal(view.clean, true);
    assert.deepEqual(view.groups, []);
});

test('the count survives a capped list', () => {
    const view = build_changes_view(changes({ truncated: true }));
    assert.equal(view.truncated, true);
    assert.equal(view.files, 4);
});

test('an unknown kind is drawn last rather than dropped', () => {
    const view = build_changes_view(changes({
        files: [
            row({ path: 'weird.ts', kind: 'ignored' }),
            row({ path: 'a.ts' }),
        ],
    }));
    // `ignored` is last in KIND_ORDER; both bands survive.
    assert.deepEqual(view.groups.map((group) => group.kind), ['modified', 'ignored']);
});

// ── force_remove_caption ────────────────────────────────────────────────────

test('the armed FORCE names the number it is about to destroy', () => {
    assert.equal(force_remove_caption(build_changes_view(changes())), 'FORCE · DESTROY 4 FILES?');
    assert.equal(
        force_remove_caption(build_changes_view(changes({ files: [FILES[0]] }))),
        'FORCE · DESTROY 1 FILE?',
    );
});

test('with no count yet the button says what it always said', () => {
    assert.equal(force_remove_caption(null), 'FORCE · uncommitted?');
    assert.equal(
        force_remove_caption(build_changes_view(changes({ files: [], error: 'boom' }))),
        'FORCE · uncommitted?',
    );
});

// ── patch_lines ─────────────────────────────────────────────────────────────

test('a patch is tagged so structure never reads as content', () => {
    const patch = [
        'diff --git a/x.ts b/x.ts',
        'index 96db347..eecb9c9 100644',
        '--- a/x.ts',
        '+++ b/x.ts',
        '@@ -1,3 +1,3 @@',
        ' kept',
        '-gone',
        '+added',
    ].join('\n');
    assert.deepEqual(patch_lines(patch).map((line) => line.tone), [
        'meta', 'meta', 'meta', 'meta', 'hunk', 'context', 'remove', 'add',
    ]);
});

test('a new file header is structure too', () => {
    const tones = patch_lines('new file mode 100644\n+first line').map((line) => line.tone);
    assert.deepEqual(tones, ['meta', 'add']);
});

test('an empty patch has no lines', () => {
    assert.deepEqual(patch_lines(''), []);
});

// ── the safe-delete signal ──────────────────────────────────────────────────
//
// The distinction the whole ADOPT pairing exists to draw: a forced remove that
// destroys work, versus one that is tidying up after the work was already
// rescued. Crying wolf on the second is how a user learns to click through the
// first, so `safe` is only ever set by a positive answer.

test('an adopted tree with nothing left over reads SAFE, not DESTROY', () => {
    const view = build_changes_view(changes({ adopted: adopted([]) }));
    assert.equal(force_remove_caption(view), 'FORCE · 4 FILES ADOPTED');
    assert.equal(force_remove_is_safe(view), true);
    assert.equal(view.adopted?.at_risk, 0);
});

test('every row of a fully adopted tree carries the preserved mark', () => {
    const view = build_changes_view(changes({ adopted: adopted([]) }));
    const rows = view.groups.flatMap((group) => group.rows);
    assert.equal(rows.length, 4);
    assert.ok(rows.every((row) => row.preserved));
});

test('an edit made since the adopt counts ONLY what is at risk', () => {
    const view = build_changes_view(changes({
        adopted: adopted(['docs/guides/release-notes-2026.md']),
    }));
    assert.equal(force_remove_caption(view), 'FORCE · DESTROY 1 UNSAVED FILE?');
    assert.equal(force_remove_is_safe(view), false);
    assert.equal(view.adopted?.at_risk, 1);
});

test('only the changed row loses its preserved mark', () => {
    const view = build_changes_view(changes({
        adopted: adopted(['docs/guides/release-notes-2026.md']),
    }));
    const rows = view.groups.flatMap((group) => group.rows);
    const risky = rows.filter((row) => !row.preserved).map((row) => row.path);
    assert.deepEqual(risky, ['docs/guides/release-notes-2026.md']);
});

test('an UNKNOWN comparison keeps the red caption and marks nothing', () => {
    // A failed probe is not a clean bill of health. This is the same rule
    // `BranchWorktree.dirty` keeps, on the button where it matters most.
    const view = build_changes_view(changes({ adopted: adopted(null) }));
    assert.equal(force_remove_caption(view), 'FORCE · DESTROY 4 FILES?');
    assert.equal(force_remove_is_safe(view), false);
    assert.ok(view.groups.flatMap((group) => group.rows).every((row) => !row.preserved));
});

test('a tree that was never adopted is unchanged', () => {
    const view = build_changes_view(changes());
    assert.equal(view.adopted, null);
    assert.equal(force_remove_caption(view), 'FORCE · DESTROY 4 FILES?');
    assert.equal(force_remove_is_safe(view), false);
});

test('force_remove_is_safe never fires without a view', () => {
    assert.equal(force_remove_is_safe(null), false);
});
