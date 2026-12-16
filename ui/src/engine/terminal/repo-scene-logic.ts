/**
 * The REPO view's floor plan: where every island of a repository stands.
 *
 * ── Position is the state ──────────────────────────────────────────────────
 * The base branch is one larger island at the front centre. Behind it lie four
 * PLOTS, left to right: NEED YOU, IN USE, ABSORBED, CLEAN (`REPO_PLOT_ORDER`).
 * The order is by what wants the operator first: the eye lands on NEED YOU, and
 * the big CLEAN plot at the far end is the one the CLEANUP button empties. An
 * island says its band by the plot it stands in, so a clean island carries no
 * text beyond its branch name, and each plot carries one floor label, its
 * band's name and count (`CLEAN 106`).
 *
 * ── Inside a plot ──────────────────────────────────────────────────────────
 * Islands fill a grid in the payload's order (`repo-payload.ts` ranks it), the
 * first one at the front left, row by row away from the label. A grid is wider
 * than deep: never more rows than columns. Every plot shares one row cap, the
 * one whose whole layout sits tightest in a 3:2 frame (`REPO_GEOMETRY.aspect`),
 * so the camera fit wastes the least floor; a plot past the cap grows sideways.
 * An empty band keeps its label and takes no width: its label lies in the gap
 * its neighbours leave anyway.
 *
 * ── Nothing silent ─────────────────────────────────────────────────────────
 * Islands the payload could not carry (`overflow`) get one text slot,
 * `+N NOT SHOWN`, beside the base. A second `main` island (a payload only a
 * broken host would send) has no plot, so it joins that count rather than
 * vanishing.
 *
 * Pure: no three, no DOM, no clock. Positions are office units, on the agent
 * office's scale (`agent-office-logic.ts` `OFFICE_GEOMETRY`): +x right, +z
 * toward the camera, the whole layout centred on the origin. Tested by
 * `tests/unit/repo-scene-logic.test.ts`.
 */
import { OFFICE_GEOMETRY } from './agent-office-logic.ts';
import { BAND_LABEL } from './harbor-legend.ts';
import { ISLAND_HUES } from './island-status.ts';
import type { RepoPayload } from './repo-payload.ts';
import type { TerminalDisplayState } from './terminal-status-logic.ts';
import { display_state_color_css } from '../../config/terminal-status-flags.ts';

type RepoBand = RepoPayload['islands'][number]['band'];

/** The plots, left to right: what wants the operator first. */
export const REPO_PLOT_ORDER = ['needs_you', 'in_use', 'absorbed', 'clean'] as const;
export type RepoPlotBand = (typeof REPO_PLOT_ORDER)[number];

/** Office units, scaled from the office's desks so a REPO island reads at a desk's size. */
export const REPO_GEOMETRY = {
    /** One branch island's footprint: a desk wide, a hull deep. */
    island_width: OFFICE_GEOMETRY.desk_width,
    island_depth: 2.0,
    /** Centre-to-centre in a plot's grid: the office's desk pitch across, the hull plus its water deep. */
    pitch_x: OFFICE_GEOMETRY.desk_pitch_x,
    pitch_z: 2.4,
    /** The base branch's island: twice a branch's. */
    base_width: OFFICE_GEOMETRY.desk_width * 2,
    base_depth: 4.0,
    /** Clear floor between a plot's edge and its grid, on the sides and the back. */
    plot_padding: OFFICE_GEOMETRY.room_padding,
    /** Depth along a plot's front edge for its floor label; also the overflow slot's depth. */
    label_strip: OFFICE_GEOMETRY.label_strip,
    /** Floor between neighbouring plots; an empty band's label lies in it. */
    plot_gap: OFFICE_GEOMETRY.room_gap,
    /** Floor between the base and the plots, and between the base and the overflow slot. */
    base_gap: OFFICE_GEOMETRY.room_gap,
    /** The `+N NOT SHOWN` slot's width. */
    overflow_width: 4.0,
    /** The frame the row cap is chosen for, width over depth. */
    aspect: 3 / 2,
} as const;

/** An island's place. `band: 'main'` is the base. */
export interface RepoIslandSlot {
    key: string;
    band: RepoBand;
    /** The branch name: the only text an island carries. */
    label: string;
    agents: number;
    x: number;
    z: number;
    width: number;
    depth: number;
}

/** A plot's floor plate. An empty one has `width` 0 and is not drawn; its label still is. */
export interface RepoPlot {
    band: RepoPlotBand;
    /** The band's count in the payload, whatever was shown. */
    count: number;
    /** Islands standing in it. */
    shown: number;
    columns: number;
    rows: number;
    x: number;
    z: number;
    width: number;
    depth: number;
}

/** A floor text: a plot's label, or the one overflow line. */
export interface RepoTextSlot {
    kind: 'plot' | 'overflow';
    band: RepoPlotBand | null;
    text: string;
    x: number;
    z: number;
    width: number;
    depth: number;
}

export interface RepoLayout {
    /** The extent the camera fits: every island, plot and text lies inside ±width/2, ±depth/2. */
    width: number;
    depth: number;
    /** The base first when there is one, then each plot's islands in payload order. */
    islands: RepoIslandSlot[];
    /** All four, in `REPO_PLOT_ORDER`. */
    plots: RepoPlot[];
    /** Four plot labels, then the overflow line when there is one. */
    texts: RepoTextSlot[];
}

interface PlotShape {
    columns: number;
    rows: number;
}

/** Columns for `n` islands under a row cap: enough for the cap, never fewer than rows. */
function plot_shape(n: number, row_cap: number): PlotShape {
    if (n === 0) return { columns: 0, rows: 0 };
    const columns = Math.max(Math.ceil(n / row_cap), Math.ceil(Math.sqrt(n)));
    return { columns, rows: Math.ceil(n / columns) };
}

function plot_width(shape: PlotShape): number {
    return shape.columns === 0 ? 0 : shape.columns * REPO_GEOMETRY.pitch_x + 2 * REPO_GEOMETRY.plot_padding;
}

/** Every plot's floor is as deep as the deepest: one front line for the labels, one back wall. */
function plots_depth(shapes: readonly PlotShape[]): number {
    const rows = Math.max(0, ...shapes.map((shape) => shape.rows));
    return REPO_GEOMETRY.label_strip + (rows === 0 ? 0 : rows * REPO_GEOMETRY.pitch_z + REPO_GEOMETRY.plot_padding);
}

function plots_width(shapes: readonly PlotShape[]): number {
    return shapes.reduce((sum, shape) => sum + plot_width(shape), 0) + (shapes.length - 1) * REPO_GEOMETRY.plot_gap;
}

/** The row cap whose layout fits a 3:2 frame with the least floor around it. Ties go to fewer rows. */
function choose_row_cap(counts: readonly number[], front: { width: number; depth: number }): number {
    const g = REPO_GEOMETRY;
    const most = Math.max(1, ...counts.map((n) => Math.ceil(Math.sqrt(n))));
    let best = { cap: 1, area: Infinity };
    for (let cap = 1; cap <= most; cap++) {
        const shapes = counts.map((n) => plot_shape(n, cap));
        const width = Math.max(plots_width(shapes), front.width);
        const depth = plots_depth(shapes) + front.depth;
        const frame_width = Math.max(width, depth * g.aspect);
        const area = frame_width * (frame_width / g.aspect);
        if (area < best.area) best = { cap, area };
    }
    return best.cap;
}

/** The plot a band's islands stand in, or null for `main`, which has none. */
function plot_band(band: RepoBand): RepoPlotBand | null {
    return band === 'main' ? null : band;
}

/** Where every island of `view` goes. Pure: the same payload, the same layout. */
export function build_repo_layout(view: RepoPayload): RepoLayout {
    const g = REPO_GEOMETRY;

    // ── who stands where ──
    let base: RepoPayload['islands'][number] | null = null;
    let unplaced = 0;
    const members: Record<RepoPlotBand, RepoPayload['islands'][number][]> = {
        needs_you: [],
        in_use: [],
        absorbed: [],
        clean: [],
    };
    for (const island of view.islands) {
        const band = plot_band(island.band);
        if (band !== null) members[band].push(island);
        else if (base === null) base = island;
        else unplaced++;
    }
    const not_shown = view.overflow + unplaced;

    // ── the front row: the base, and the overflow line to its right ──
    const front_items = [
        ...(base ? [{ width: g.base_width, depth: g.base_depth }] : []),
        ...(not_shown > 0 ? [{ width: g.overflow_width, depth: g.label_strip }] : []),
    ];
    const front =
        front_items.length === 0
            ? { width: 0, depth: 0 }
            : {
                  width: front_items.reduce((sum, item) => sum + item.width, 0) + (front_items.length - 1) * g.base_gap,
                  depth: g.base_gap + Math.max(...front_items.map((item) => item.depth)),
              };

    // ── the plots, in a local frame: their front line at z = 0, the first at x = 0 ──
    const counts = REPO_PLOT_ORDER.map((band) => members[band].length);
    const cap = choose_row_cap(counts, front);
    const shapes = counts.map((n) => plot_shape(n, cap));
    const depth_of_plots = plots_depth(shapes);

    const islands: RepoIslandSlot[] = [];
    const plots: RepoPlot[] = [];
    const texts: RepoTextSlot[] = [];
    let cursor = 0;
    REPO_PLOT_ORDER.forEach((band, index) => {
        if (index > 0) cursor += g.plot_gap;
        const shape = shapes[index];
        const width = plot_width(shape);
        const x0 = cursor;
        cursor += width;
        plots.push({
            band,
            count: view.counts[band],
            shown: members[band].length,
            columns: shape.columns,
            rows: shape.rows,
            x: x0 + width / 2,
            z: -depth_of_plots / 2,
            width,
            depth: width === 0 ? 0 : depth_of_plots,
        });
        texts.push({
            kind: 'plot',
            band,
            text: `${BAND_LABEL[band]} ${view.counts[band]}`,
            x: x0 + width / 2,
            z: -g.label_strip / 2,
            // An empty band's label takes the gap it stands in, never floor of its own.
            width: width === 0 ? g.plot_gap : width,
            depth: g.label_strip,
        });
        members[band].forEach((island, at) => {
            const column = at % shape.columns;
            const row = Math.floor(at / shape.columns);
            islands.push({
                key: island.key,
                band: island.band,
                label: island.branch,
                agents: island.agents,
                x: x0 + g.plot_padding + (column + 0.5) * g.pitch_x,
                z: -g.label_strip - (row + 0.5) * g.pitch_z,
                width: g.island_width,
                depth: g.island_depth,
            });
        });
    });
    const row_width = cursor;

    // ── the front row, centred under the plots ──
    let front_x = row_width / 2 - front.width / 2;
    if (base) {
        islands.unshift({
            key: base.key,
            band: base.band,
            label: base.branch,
            agents: base.agents,
            x: front_x + g.base_width / 2,
            z: g.base_gap + g.base_depth / 2,
            width: g.base_width,
            depth: g.base_depth,
        });
        front_x += g.base_width + g.base_gap;
    }
    if (not_shown > 0) {
        texts.push({
            kind: 'overflow',
            band: null,
            text: `+${not_shown} NOT SHOWN`,
            x: front_x + g.overflow_width / 2,
            z: g.base_gap + g.label_strip / 2,
            width: g.overflow_width,
            depth: g.label_strip,
        });
    }

    // ── the extent, and every slot moved so it is centred on the origin ──
    const rects = [...islands, ...plots.filter((plot) => plot.width > 0), ...texts];
    const min_x = Math.min(...rects.map((rect) => rect.x - rect.width / 2));
    const max_x = Math.max(...rects.map((rect) => rect.x + rect.width / 2));
    const min_z = Math.min(...rects.map((rect) => rect.z - rect.depth / 2));
    const max_z = Math.max(...rects.map((rect) => rect.z + rect.depth / 2));
    const shift_x = -(min_x + max_x) / 2;
    const shift_z = -(min_z + max_z) / 2;
    for (const rect of [...islands, ...plots, ...texts]) {
        rect.x += shift_x;
        rect.z += shift_z;
    }
    return { width: max_x - min_x, depth: max_z - min_z, islands, plots, texts };
}

/**
 * An island's hue by its band. No hue of its own: the island hues (`island-status.ts`
 * `ISLAND_HUES`) and the session state hues (`config/terminal-status-flags.ts`).
 * CLEAN is the landed green, the base the same (everything lands there), NEED YOU the
 * blue that asks for the operator, ABSORBED the mint of unknown (nothing proves it
 * landed), and IN USE the state hue of the session on it, grey when that is not known.
 */
export function repo_island_tone(band: RepoBand, state: TerminalDisplayState | null = null): string {
    switch (band) {
        case 'main':
        case 'clean':
            return ISLAND_HUES.handled;
        case 'needs_you':
            return ISLAND_HUES.needed;
        case 'absorbed':
            return ISLAND_HUES.unknown;
        case 'in_use':
            return display_state_color_css(state ?? 'unknown');
        default: {
            band satisfies never;
            return ISLAND_HUES.unknown;
        }
    }
}
