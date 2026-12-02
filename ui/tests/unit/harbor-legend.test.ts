import test from 'node:test';
import assert from 'node:assert/strict';
import { BAND_MEANING, legend_rows } from '../../src/engine/terminal/harbor-legend.ts';
import type { HarborCounts, IslandView, RemoteBranchView } from '../../src/engine/terminal/harbor-types.ts';

function counts(over: Partial<HarborCounts> = {}): HarborCounts {
    return {
        branches: 0, worktrees: 0, needs_you: 0, in_use: 0, absorbed: 0, clean: 0, deletable: 0,
        needs_force: 0, agents: 0, prunable: 0, removable_worktrees: 0, removable_outside: 0,
        remote_only: 0, ...over,
    } as HarborCounts;
}

const island = (merged_mark: boolean) => ({ merged_mark }) as IslandView;
const remote = (landed: boolean) => ({ landed }) as RemoteBranchView;

test('legend_rows: counts come off the view, and a mark absent from the water is not drawn', () => {
    const rows = legend_rows({
        counts: counts({ needs_you: 3, clean: 12 }),
        islands: [island(true), island(true), island(false)],
        remote_branches: [],
    });
    assert.deepEqual(rows.map((row) => [row.id, row.count]), [
        ['main', null],
        ['needs_you', 3],
        ['clean', 12],
        ['tick', 2],
    ]);
});

test('legend_rows: the remote tier splits into the landed shoal and the unlanded buoys', () => {
    const rows = legend_rows({
        counts: counts(),
        islands: [],
        remote_branches: [remote(true), remote(true), remote(false)],
    });
    const by_id = new Map(rows.map((row) => [row.id, row.count]));
    assert.equal(by_id.get('shoal'), 2);
    assert.equal(by_id.get('buoy'), 1);
});

test('legend_rows: MAIN is always the first row — the reading frame, not a state', () => {
    const rows = legend_rows({ counts: counts(), islands: [], remote_branches: [] });
    assert.deepEqual(rows.map((row) => row.id), ['main']);
});

test('each band row carries the one band sentence the REPO bar prints too, behind its mark', () => {
    const rows = legend_rows({
        counts: counts({ needs_you: 1, in_use: 1, absorbed: 1, clean: 1 }),
        islands: [],
        remote_branches: [],
    });
    for (const band of ['needs_you', 'in_use', 'absorbed', 'clean'] as const) {
        const meaning = BAND_MEANING[band];
        const row = rows.find((entry) => entry.id === band);
        assert.ok(row, band);
        const unmarked = `${meaning.charAt(0).toLowerCase()}${meaning.slice(1)}`;
        assert.ok(row.meaning.includes(`: ${unmarked}`), `${band}: ${row.meaning}`);
    }
});
