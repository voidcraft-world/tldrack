/**
 * A day of each device's vitals, from `GET /plugin/devices/history`: what the office draws as each machine's graphs.
 *
 * The bridge keeps one point per slow check and serves them bucketed: `span_s` seconds cut into equal slices,
 * oldest first, each the mean of its points and null where it holds none (a gap is time no rack page was open).
 * What a point is and when one is taken: `plugins/devices/devices_plugin/history.py`.
 *
 * Read once a minute while the rack is on screen (`agent-rack/devices-client.ts`), and checked by nothing: the
 * read costs the bridge a few kilobytes of JSON and no check. Pure (no DOM), so the rack, the office and their
 * tests share it.
 */
import { parse_power, parse_thermal, type DevicePower, type DeviceThermal } from './device-readout.ts';

/** The series a point holds, in the order a screen draws them. */
export const HISTORY_FIELDS = ['cpu', 'ram', 'swap', 'battery', 'disk', 'temp'] as const;
export type HistoryField = (typeof HISTORY_FIELDS)[number];

/** The most buckets a series may carry: the route's own cap. A longer array is malformed, not detailed. */
export const HISTORY_MAX_POINTS = 288;

export type HistorySeries = Record<HistoryField, (number | null)[]>;

export interface DeviceHistory {
    name: string;
    local: boolean;
    /** `cpu`, `ram`, `battery`, `disk` (used) in percent; `swap` in bytes; `temp` the CPU's °C. */
    series: HistorySeries;
    /** The latest slow readings, so a closed DEVICES section still feeds the office. */
    power: DevicePower | null;
    thermal: DeviceThermal | null;
}

export interface DevicesHistory {
    span_s: number;
    step_s: number;
    devices: DeviceHistory[];
}

function value_or_null(value: unknown): number | null {
    return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
}

/** One series: an array of numbers and nulls, at most `HISTORY_MAX_POINTS` long; anything else is empty. */
export function parse_series(raw: unknown): (number | null)[] {
    return Array.isArray(raw) && raw.length <= HISTORY_MAX_POINTS ? raw.map(value_or_null) : [];
}

export function parse_series_set(raw: unknown): HistorySeries {
    const doc = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>;
    return Object.fromEntries(HISTORY_FIELDS.map((field) => [field, parse_series(doc[field])])) as HistorySeries;
}

/** `/history`'s body, or null when it is not one (the plugin is not mounted, or predates the route). */
export function parse_devices_history(body: unknown): DevicesHistory | null {
    if (!body || typeof body !== 'object') return null;
    const doc = body as Record<string, unknown>;
    const span_s = value_or_null(doc.span_s);
    const step_s = value_or_null(doc.step_s);
    if (!Array.isArray(doc.devices) || !span_s || !step_s) return null;
    return {
        span_s,
        step_s,
        devices: doc.devices.flatMap((raw: unknown): DeviceHistory[] => {
            const row = (raw ?? {}) as Record<string, unknown>;
            if (typeof row.name !== 'string' || row.name === '') return [];
            return [
                {
                    name: row.name,
                    local: row.local === true,
                    series: parse_series_set(row.series),
                    power: parse_power(row.power),
                    thermal: parse_thermal(row.thermal),
                },
            ];
        }),
    };
}

/** The last reading a series holds, or null when it holds none. */
export function latest(series: readonly (number | null)[]): number | null {
    for (let i = series.length - 1; i >= 0; i--) {
        const value = series[i];
        if (value !== null) return value;
    }
    return null;
}

/** Every answer that draws the same is one answer: the whole document is the drawing. */
export function history_signature(state: DevicesHistory | null): string {
    return state ? JSON.stringify(state) : '';
}
