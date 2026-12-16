/**
 * The office's DEVICE BENCH, as numbers: one laptop per machine standing beside the wall monitor, its lid a
 * small screen of graphs (CPU, RAM, SWAP, BATT, DISK, TEMP over the day the bridge keeps), its status lamp the
 * machine's worst alarm.
 *
 * NOTHING HERE IS NEW DATA. The graphs are `GET /plugin/devices/history` (`device-history.ts`), cut down to
 * `OFFICE_GRAPH_POINTS` per series before the rack relays them, because a lid a metre wide has no use for 288;
 * the alarms are the DEVICES section's own lines (`device-readout.ts`). Every threshold is that module's.
 *
 * Pure: no three, no DOM, no clock. `office-device-bench.ts` draws what this lays out. Tested by
 * `tests/unit/office-devices.test.ts`.
 */
import {
    BATT_BAD_PCT,
    BATT_SHOWN_PCT,
    DEVICE_WARN_PCT,
    DISK_BAD_FREE_PCT,
    DISK_SHOWN_FREE_PCT,
    TEMP_BAD_C,
    TEMP_SHOWN_C,
} from './device-readout.ts';
import { HISTORY_FIELDS, type HistoryField } from './device-history.ts';

/** Points per series on a lid: a 24 h day in 20-minute steps. */
export const OFFICE_GRAPH_POINTS = 72;

export type OfficeGraphSeries = Record<HistoryField, (number | null)[]>;

export interface OfficeGraphs {
    /** The hours the series cover, oldest first. */
    span_h: number;
    /** `cpu`, `ram`, `battery`, `disk` and `temp` as the route has them; `swap` in GB. */
    series: OfficeGraphSeries;
}

/** A level that wants a look: amber, or red past its `_BAD_` line. */
export type OfficeLevel = 'ok' | 'warn' | 'bad';

const GB = 1000 ** 3;

/** `series` cut into `points` equal slices, each the mean of what it holds, null where it holds nothing. */
export function downsample(series: readonly (number | null)[], points: number = OFFICE_GRAPH_POINTS): (number | null)[] {
    if (series.length <= points) return series.map((value) => (value === null ? null : round1(value)));
    const out: (number | null)[] = [];
    for (let slot = 0; slot < points; slot++) {
        const from = Math.floor((slot * series.length) / points);
        const to = Math.floor(((slot + 1) * series.length) / points);
        const held = series.slice(from, to).filter((value): value is number => value !== null);
        out.push(held.length ? round1(held.reduce((a, b) => a + b, 0) / held.length) : null);
    }
    return out;
}

function round1(value: number): number {
    return Math.round(value * 10) / 10;
}

/** A device's history as a lid draws it: every series downsampled, swap in GB. Null when it holds no reading. */
export function office_graphs(series: Record<HistoryField, readonly (number | null)[]>, span_s: number): OfficeGraphs | null {
    const out = Object.fromEntries(
        HISTORY_FIELDS.map((field) => {
            const values = field === 'swap' ? series.swap.map((value) => (value === null ? null : value / GB)) : series[field];
            return [field, downsample(values)];
        })
    ) as OfficeGraphSeries;
    if (!HISTORY_FIELDS.some((field) => out[field].some((value) => value !== null))) return null;
    return { span_h: Math.round(span_s / 3600), series: out };
}

/** One panel of a lid: what it shows, and how it reads its own top. */
export interface GraphPanel {
    field: HistoryField;
    label: string;
    unit: '%' | 'GB' | '°C';
}

/** The panels, in reading order: two columns, three rows. */
export const GRAPH_PANELS: readonly GraphPanel[] = [
    { field: 'cpu', label: 'CPU', unit: '%' },
    { field: 'ram', label: 'RAM', unit: '%' },
    { field: 'swap', label: 'SWAP', unit: 'GB' },
    { field: 'battery', label: 'BATT', unit: '%' },
    { field: 'disk', label: 'DISK', unit: '%' },
    { field: 'temp', label: 'TEMP', unit: '°C' },
];

/** The top of a panel's scale. Percentages are out of 100 and a CPU out of 100 °C, so a lid reads like a rack
 *  row; swap has no ceiling, so it is scaled to the day's peak (a gigabyte at least, or a sliver looks full). */
export function graph_max(panel: GraphPanel, values: readonly (number | null)[]): number {
    const peak = Math.max(0, ...values.filter((value): value is number => value !== null));
    if (panel.field === 'swap') return Math.max(1, Math.ceil(peak * 1.15));
    return Math.max(100, peak);
}

/** A value's level, by the DEVICES section's lines: a hot CPU, a full disk, a low battery, a busy core. */
export function graph_level(field: HistoryField, value: number | null): OfficeLevel {
    if (value === null) return 'ok';
    switch (field) {
        case 'cpu':
        case 'ram':
            return value >= DEVICE_WARN_PCT ? 'warn' : 'ok';
        case 'disk':
            return value >= 100 - DISK_BAD_FREE_PCT ? 'bad' : value > 100 - DISK_SHOWN_FREE_PCT ? 'warn' : 'ok';
        case 'battery':
            return value <= BATT_BAD_PCT ? 'bad' : value < BATT_SHOWN_PCT ? 'warn' : 'ok';
        case 'temp':
            return value >= TEMP_BAD_C ? 'bad' : value >= TEMP_SHOWN_C ? 'warn' : 'ok';
        case 'swap':
            return 'ok';
    }
}

/** `41%`, `2.4 GB`, `81°C`, or `—` for a series with no reading. */
export function graph_value_text(panel: GraphPanel, value: number | null): string {
    if (value === null) return '—';
    if (panel.unit === 'GB') return `${value < 10 ? value.toFixed(1) : Math.round(value)} GB`;
    return `${Math.round(value)}${panel.unit}`;
}

/**
 * A series as polylines in a `width` × `height` box, y down, oldest at x = 0: one polyline per unbroken run,
 * so a gap (no page was open) is a gap and never a slope. A run of one is one point: the drawer dots it.
 */
export function sparkline(values: readonly (number | null)[], max: number, width: number, height: number): { x: number; y: number }[][] {
    const runs: { x: number; y: number }[][] = [];
    let run: { x: number; y: number }[] | null = null;
    const step = values.length > 1 ? width / (values.length - 1) : 0;
    values.forEach((value, i) => {
        if (value === null) {
            run = null;
            return;
        }
        const share = Math.min(1, Math.max(0, value / max));
        const point = { x: values.length > 1 ? i * step : width, y: height - share * height };
        if (!run) {
            run = [];
            runs.push(run);
        }
        run.push(point);
    });
    return runs;
}

// ── the bench ───────────────────────────────────────────────────────────────

/**
 * One laptop's size and the bench's spacing, office units. The lid is as tall as the wall monitor at its
 * smallest (`BOARD.min_height`), because six graphs share it: at half this size, with three machines on the
 * bench, the overlook camera showed lines but no readable label or value. Three to a row keeps a full bench
 * about as wide as the monitor. `row_rise` is how much higher each row back stands, so its lids clear the row
 * in front.
 */
export const LAPTOP = {
    width: 4.8,
    depth: 3.2,
    base: 0.16,
    lid: 3.2,
    tilt: 0.25,
    gap: 0.8,
    bench_height: 0.8,
    per_row: 3,
    row_rise: 1.6,
} as const;

/** Where each laptop stands on the bench, laptop centres relative to its left end; rows step back and up. */
export function laptop_slots(count: number): { x: number; y: number; z: number }[] {
    return Array.from({ length: count }, (_, i) => {
        const row = Math.floor(i / LAPTOP.per_row);
        const col = i % LAPTOP.per_row;
        return {
            x: LAPTOP.width / 2 + col * (LAPTOP.width + LAPTOP.gap),
            y: LAPTOP.bench_height + row * LAPTOP.row_rise,
            z: 0 - row * (LAPTOP.depth + LAPTOP.gap),
        };
    });
}

/** The bench's footprint for `count` laptops: its width along x and its depth back from the front row. */
export function bench_size(count: number): { width: number; depth: number } {
    const cols = Math.min(count, LAPTOP.per_row);
    const rows = Math.ceil(count / LAPTOP.per_row);
    return {
        width: cols * LAPTOP.width + Math.max(0, cols - 1) * LAPTOP.gap,
        depth: rows * LAPTOP.depth + Math.max(0, rows - 1) * LAPTOP.gap,
    };
}
