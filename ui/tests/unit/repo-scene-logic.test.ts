import test from 'node:test';
import assert from 'node:assert/strict';
import {
    REPO_GEOMETRY,
    REPO_PLOT_ORDER,
    build_repo_layout,
    repo_island_tone,
    type RepoLayout,
} from '../../src/engine/terminal/repo-scene-logic.ts';
import { parse_repo_payload, type RepoIsland, type RepoPayload } from '../../src/engine/terminal/repo-payload.ts';
import { ISLAND_HUES } from '../../src/engine/terminal/island-status.ts';
import { display_state_color_css } from '../../src/config/terminal-status-flags.ts';

// ── fixtures ────────────────────────────────────────────────────────────────

function island(branch: string, band: RepoIsland['band'], agents = 0): RepoIsland {
    return {
        key: `local:${branch}`,
        branch,
        band,
        verdict: band === 'main' ? 'the base branch' : `${band} verdict`,
        agents,
        pr_number: null,
        pr_state: null,
        has_worktree: band === 'in_use',
    };
}

/** A payload as the channel delivers it: built, then parsed, so a fixture can never be one the view refuses. */
function payload(islands: RepoIsland[], overflow = 0): RepoPayload {
    const count = (band: RepoIsland['band']): number => islands.filter((entry) => entry.band === band).length;
    const raw: RepoPayload = {
        repo: null,
        repos: [],
        status: 'ready',
        error: null,
        base: 'main',
        base_behind_remote: 0,
        counts: {
            clean: count('clean'),
            absorbed: count('absorbed'),
            needs_you: count('needs_you'),
            in_use: count('in_use'),
            prunable: 0,
            archived: 0,
        },
        islands,
        overflow,
        verbs: [],
        plan: null,
        progress: null,
        archived: [],
        fetch: { running: false, step: null, at: null, error: null },
        notice: null,
    };
    const parsed = parse_repo_payload(raw);
    assert.ok(parsed, 'the fixture is a payload the view accepts');
    return parsed;
}

const MAIN = island('main', 'main');

/** The 106-row fixture: the base, 106 clean branches and 8 that are not. */
function busy_repo(overflow = 0): RepoPayload {
    return payload([
        MAIN,
        island('fix/needs-a', 'needs_you'),
        island('fix/needs-b', 'needs_you'),
        island('fix/needs-c', 'needs_you'),
        island('wt/in-use-a', 'in_use', 1),
        island('wt/in-use-b', 'in_use', 2),
        island('wt/in-use-c', 'in_use', 1),
        island('old/absorbed-a', 'absorbed'),
        island('old/absorbed-b', 'absorbed'),
        ...Array.from({ length: 106 }, (_, i) => island(`done/clean-${String(i).padStart(3, '0')}`, 'clean')),
    ], overflow);
}

// ── geometry checks ─────────────────────────────────────────────────────────

interface Rect {
    x: number;
    z: number;
    width: number;
    depth: number;
}

const EPS = 1e-9;

function overlaps(a: Rect, b: Rect): boolean {
    return Math.abs(a.x - b.x) * 2 < a.width + b.width - EPS && Math.abs(a.z - b.z) * 2 < a.depth + b.depth - EPS;
}

function inside_extent(layout: RepoLayout, rect: Rect): boolean {
    return rect.x - rect.width / 2 >= -layout.width / 2 - EPS && rect.x + rect.width / 2 <= layout.width / 2 + EPS
        && rect.z - rect.depth / 2 >= -layout.depth / 2 - EPS && rect.z + rect.depth / 2 <= layout.depth / 2 + EPS;
}

/** Every island and text slot: no two overlap, and the extent covers each, plots included. */
function assert_sound(layout: RepoLayout): void {
    const slots: Rect[] = [...layout.islands, ...layout.texts];
    for (let i = 0; i < slots.length; i++) {
        for (let j = i + 1; j < slots.length; j++) {
            assert.ok(!overlaps(slots[i], slots[j]), `slots ${i} and ${j} overlap`);
        }
    }
    for (const rect of [...slots, ...layout.plots]) assert.ok(inside_extent(layout, rect), 'a slot lies outside the extent');
    // Each island stands on its own plot's floor; the base stands in front of every plot.
    for (const placed of layout.islands) {
        const plot = layout.plots.find((entry) => entry.band === placed.band);
        if (placed.band === 'main') {
            assert.equal(plot, undefined);
            for (const floor of layout.plots) assert.ok(placed.z - placed.depth / 2 > floor.z + floor.depth / 2 - EPS);
            continue;
        }
        assert.ok(plot);
        assert.ok(Math.abs(placed.x - plot.x) * 2 <= plot.width - placed.width + EPS, `${placed.label} is off its plot across`);
        assert.ok(Math.abs(placed.z - plot.z) * 2 <= plot.depth - placed.depth + EPS, `${placed.label} is off its plot in depth`);
    }
}

// ── tests ───────────────────────────────────────────────────────────────────

test('zero branches: four labels with their zero counts, no islands, no overflow line', () => {
    const layout = build_repo_layout(payload([]));
    assert.deepEqual(layout.islands, []);
    assert.deepEqual(layout.texts.map((text) => text.text), ['NEED YOU 0', 'IN USE 0', 'ABSORBED 0', 'CLEAN 0']);
    assert.ok(layout.plots.every((plot) => plot.width === 0 && plot.shown === 0));
    assert.ok(layout.width > 0 && layout.depth > 0);
    assert_sound(layout);
});

test('one base branch only: the larger island at the front centre, every plot empty', () => {
    const layout = build_repo_layout(payload([MAIN]));
    assert.equal(layout.islands.length, 1);
    const [base] = layout.islands;
    assert.equal(base.band, 'main');
    assert.equal(base.label, 'main');
    assert.equal(base.width, REPO_GEOMETRY.base_width);
    assert.ok(base.width > REPO_GEOMETRY.island_width && base.depth > REPO_GEOMETRY.island_depth);
    assert.ok(Math.abs(base.x) < EPS, 'centred across');
    assert.ok(Math.abs(base.z + base.depth / 2 - layout.depth / 2) < EPS, 'its front edge is the layout\'s');
    assert.equal(layout.texts.filter((text) => text.kind === 'overflow').length, 0);
    assert_sound(layout);
});

test('106 clean and 8 others: plots in order, nothing overlaps, the extent holds every slot', () => {
    const view = busy_repo();
    const layout = build_repo_layout(view);
    assert.equal(layout.islands.length, view.islands.length);
    assert.deepEqual(layout.plots.map((plot) => plot.band), [...REPO_PLOT_ORDER]);
    assert.deepEqual(layout.texts.map((text) => text.text), ['NEED YOU 3', 'IN USE 3', 'ABSORBED 2', 'CLEAN 106']);
    assert_sound(layout);

    // Left to right, NEED YOU first and CLEAN last; the base in front of the middle.
    const xs = layout.plots.map((plot) => plot.x);
    assert.deepEqual(xs, [...xs].sort((a, b) => a - b));
    assert.equal(layout.islands[0].band, 'main');

    // Each grid is wider than deep, and fills in payload order from the front left.
    for (const plot of layout.plots) assert.ok(plot.columns >= plot.rows, `${plot.band} is deeper than wide`);
    const clean = layout.islands.filter((entry) => entry.band === 'clean');
    assert.deepEqual(clean.map((entry) => entry.label), view.islands.filter((entry) => entry.band === 'clean').map((entry) => entry.branch));
    assert.ok(clean[0].z > clean[clean.length - 1].z, 'the first ranked stands nearest the camera');
    assert.ok(clean[0].x < clean[1].x && Math.abs(clean[0].z - clean[1].z) < EPS, 'a row fills left to right');

    // The agents count rides through.
    assert.deepEqual(layout.islands.filter((entry) => entry.band === 'in_use').map((entry) => entry.agents), [1, 2, 1]);
});

test('the 106-row layout fits inside a 3:2 extent', () => {
    const layout = build_repo_layout(busy_repo());
    const ratio = layout.width / layout.depth;
    assert.ok(ratio <= 3 / 2 + EPS, `width:depth is ${ratio.toFixed(3)}, wider than 3:2`);
    assert.ok(ratio >= 1, `width:depth is ${ratio.toFixed(3)}, deeper than wide`);
});

test('an empty band keeps its label and takes no width', () => {
    const view = payload([MAIN, island('a', 'needs_you'), island('b', 'clean'), island('c', 'clean')]);
    const layout = build_repo_layout(view);
    const in_use = layout.plots.find((plot) => plot.band === 'in_use');
    assert.ok(in_use);
    assert.equal(in_use.width, 0);
    assert.equal(in_use.depth, 0);
    const label = layout.texts.find((text) => text.band === 'in_use');
    assert.equal(label?.text, 'IN USE 0');
    assert.equal(label?.width, REPO_GEOMETRY.plot_gap);
    // Its neighbours stand two gaps apart: one each side of the empty band's label.
    const [needs, , absorbed] = layout.plots;
    assert.equal(absorbed.width, 0);
    assert.ok(Math.abs(needs.x + needs.width / 2 + 2 * REPO_GEOMETRY.plot_gap - absorbed.x) < EPS);
    assert_sound(layout);
});

test('overflow adds exactly one text slot, and says the number', () => {
    const without = build_repo_layout(busy_repo());
    const with_overflow = build_repo_layout(busy_repo(37));
    assert.equal(with_overflow.texts.length, without.texts.length + 1);
    const lines = with_overflow.texts.filter((text) => text.kind === 'overflow');
    assert.equal(lines.length, 1);
    assert.equal(lines[0].text, '+37 NOT SHOWN');
    assert.equal(lines[0].band, null);
    assert_sound(with_overflow);
    // Overflow alone, with no base and no islands, still gets its line.
    const bare = build_repo_layout(payload([], 5));
    assert.deepEqual(bare.texts.filter((text) => text.kind === 'overflow').map((text) => text.text), ['+5 NOT SHOWN']);
    assert_sound(bare);
});

test('a second main island has no plot: it joins the overflow count, never vanishes', () => {
    const layout = build_repo_layout(payload([MAIN, island('trunk', 'main'), island('x', 'clean')], 2));
    assert.deepEqual(layout.islands.map((entry) => entry.label), ['main', 'x']);
    assert.deepEqual(layout.texts.filter((text) => text.kind === 'overflow').map((text) => text.text), ['+3 NOT SHOWN']);
    assert_sound(layout);
});

test('a plot label counts the band, not only the islands shown', () => {
    const view = payload([MAIN, island('x', 'clean')]);
    const layout = build_repo_layout({ ...view, counts: { ...view.counts, clean: 240 }, overflow: 239 });
    assert.equal(layout.texts.find((text) => text.band === 'clean')?.text, 'CLEAN 240');
    assert.equal(layout.plots.find((plot) => plot.band === 'clean')?.shown, 1);
});

test('the same payload gives the same layout twice', () => {
    assert.deepEqual(build_repo_layout(busy_repo(4)), build_repo_layout(busy_repo(4)));
});

test('every band size from 0 to 40 lays out soundly', () => {
    for (let n = 0; n <= 40; n++) {
        const layout = build_repo_layout(payload([
            MAIN,
            ...Array.from({ length: n }, (_, i) => island(`c${i}`, 'clean')),
            ...Array.from({ length: n % 7 }, (_, i) => island(`n${i}`, 'needs_you')),
        ], n % 3));
        assert_sound(layout);
        for (const plot of layout.plots) assert.ok(plot.columns >= plot.rows);
    }
});

test('repo_island_tone: no new hue, one per band', () => {
    assert.equal(repo_island_tone('clean'), ISLAND_HUES.handled);
    assert.equal(repo_island_tone('main'), ISLAND_HUES.handled);
    assert.equal(repo_island_tone('needs_you'), ISLAND_HUES.needed);
    assert.equal(repo_island_tone('absorbed'), ISLAND_HUES.unknown);
    assert.equal(repo_island_tone('in_use', 'busy'), display_state_color_css('busy'));
    assert.equal(repo_island_tone('in_use', 'attention'), display_state_color_css('attention'));
    assert.equal(repo_island_tone('in_use'), display_state_color_css('unknown'));
});
