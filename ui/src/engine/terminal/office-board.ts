/**
 * What the office's WALL MONITOR says: the rack in a dozen lines, for a glance from across
 * the floor. How many agents work, wait and idle; each account's usage, or that it is out;
 * each machine's CPU and memory, and its battery and temperature where it has them.
 *
 * NOTHING HERE IS NEW DATA. The counts are the layout's own bands
 * (`agent-office-logic.ts`); the accounts are the LAUNCH chips' (`ProfileInfo`); the machines
 * are the DEVICES rows (`device-readout.ts`) joined with the day's history (`device-history.ts`),
 * which also carries each machine's graphs to the device bench (`office-devices.ts`). The rack
 * relays a projection of all of it (`agent-office-link.ts`), because the office polls nothing.
 *
 * Pure: no three, no DOM, no clock. The scene draws the lines it is handed
 * (`agent-office-scene.ts` `OfficeBoard`). Tested by `tests/unit/office-board.test.ts`.
 */
import { display_state_color_css } from '../../config/terminal-status-flags.ts';
import { office_band_counts, type OfficeLayout } from './agent-office-logic.ts';
import { battery_alarm, temp_alarm, type DeviceRow, type DeviceTone, type DevicePower, type DeviceThermal } from './device-readout.ts';
import { HISTORY_FIELDS, latest, parse_series, type DeviceHistory, type DevicesHistory } from './device-history.ts';
import {
    graph_level,
    office_graphs,
    OFFICE_GRAPH_POINTS,
    type OfficeGraphs,
    type OfficeGraphSeries,
    type OfficeLevel,
} from './office-devices.ts';
import { ordered_profiles, profile_codes } from './profile-codes.ts';
import { host_label } from './local-host.ts';
import { standing_reason, type ProfileInfo } from './terminal-status-logic.ts';

/** A weekly reading and the smaller five-hour reading or reason the account is out. */
interface WeeklyReading {
    label: string;
    value: string;
    color: string;
    detail: string;
    detail_color: string;
}

/** A row of the monitor. The weekly heading carries the profiles shown below it. */
export interface BoardLine {
    text: string;
    color: string;
    metric?: { value: number; label: string };
    weekly?: WeeklyReading[];
}

/** An account, as the monitor reads it. */
export interface OfficeAccount {
    label: string;
    /** Used %, 0–100, or null where the account reported no such window. */
    five_hour: number | null;
    week: number | null;
    /** Why no turn runs there (`standing_reason`), or null on an account in good standing. */
    out: string | null;
}

/** A machine, as the monitor reads it. */
export interface OfficeMachine {
    label: string;
    tone: DeviceTone;
    /** `OFFLINE`, `CONNECTING`, `STALE`, or null while the meters speak for it. */
    status: string | null;
    cpu: number | null;
    ram: number | null;
    /** The resource lease's one line (who holds the GPU), where the machine reports one. */
    lease: string | null;
    /** Battery charge, 0–100, and which way it moves; null on a machine without one. */
    battery: number | null;
    flow: OfficeFlow | null;
    /** The CPU's °C, null where it reports none. */
    temp: number | null;
    /** Disk used, 0–100, from the day's latest reading. */
    disk: number | null;
    /** The worst of its disk, battery and temperature alarms (`device-readout.ts`); null while all are fine. */
    alarm: Exclude<OfficeLevel, 'ok'> | null;
    /** The day of its vitals, for its laptop on the bench; null before the first history read. */
    graphs: OfficeGraphs | null;
}

/** Which way a battery moves: `ac_draining` is draining with the charger connected (the charger is losing). */
type OfficeFlow = 'charging' | 'draining' | 'ac_draining' | 'full' | 'holding';
const FLOWS: readonly OfficeFlow[] = ['charging', 'draining', 'ac_draining', 'full', 'holding'];

export interface OfficeBoardData {
    accounts: OfficeAccount[];
    machines: OfficeMachine[];
}

const MAX_ROWS = 16;
const LABEL_MAX = 24;
const LEASE_MAX = 64;
const TONES: readonly DeviceTone[] = ['ok', 'wait', 'bad'];

function pct(value: unknown): number | null {
    return typeof value === 'number' && Number.isFinite(value) ? Math.min(100, Math.max(0, Math.round(value))) : null;
}

/** The accounts worth a line: every profile that reported usage or is out. A shell, and an
 *  agent CLI whose quota never reaches the bridge, have nothing to say. */
export function office_accounts(
    profiles: readonly ProfileInfo[],
    state?: { paused: readonly string[]; order?: readonly string[] } | null
): OfficeAccount[] {
    const ordered = ordered_profiles(profiles, state?.order);
    const codes = profile_codes(ordered, state?.paused);
    return ordered
        .filter((profile) => profile.usage !== null || profile.standing !== null)
        .slice(0, MAX_ROWS)
        .map((profile) => ({
            label: codes.get(profile.id) ?? profile.label,
            five_hour: pct(profile.usage?.five_hour?.used_percentage),
            week: pct(profile.usage?.seven_day?.used_percentage),
            out: profile.standing ? standing_reason(profile.standing) : null,
        }));
}

function flow_of(power: DevicePower): OfficeFlow {
    if (power.status === 'discharging') return power.ac ? 'ac_draining' : 'draining';
    if (power.status === 'charging') return 'charging';
    if (power.status === 'full') return 'full';
    return 'holding';
}

function worst(...levels: (OfficeLevel | null)[]): Exclude<OfficeLevel, 'ok'> | null {
    if (levels.includes('bad')) return 'bad';
    return levels.includes('warn') ? 'warn' : null;
}

/** A row's own slow meters say its alarm while the section is open: amber, or red past the line. */
function row_alarm(row: DeviceRow | undefined): OfficeLevel | null {
    const slow = row?.meters.filter((meter) => meter.label === 'DISK' || meter.label === 'BATT' || meter.label === 'TEMP') ?? [];
    return worst(...slow.map((meter): OfficeLevel => (meter.bad ? 'bad' : 'warn')));
}

function power_alarm(power: DevicePower | null, thermal: DeviceThermal | null): OfficeLevel | null {
    const battery = power ? battery_alarm(power) : null;
    const heat = thermal ? temp_alarm(thermal) : null;
    return worst(battery ? (battery.bad ? 'bad' : 'warn') : null, heat ? (heat.bad ? 'bad' : 'warn') : null);
}

/** What the day's history adds to a machine: its battery, temperature, disk, alarm and graphs. */
function history_part(
    history: DeviceHistory | undefined,
    span_s: number
): Pick<OfficeMachine, 'battery' | 'flow' | 'temp' | 'disk' | 'alarm' | 'graphs'> {
    const power = history?.power ?? null;
    const thermal = history?.thermal ?? null;
    const disk = history ? latest(history.series.disk) : null;
    return {
        battery: power ? pct(power.pct) : null,
        flow: power ? flow_of(power) : null,
        temp: thermal?.cpu_c === null || thermal?.cpu_c === undefined ? null : Math.round(thermal.cpu_c),
        disk: pct(disk),
        alarm: worst(power_alarm(power, thermal), graph_level('disk', disk)),
        graphs: history ? office_graphs(history.series, span_s) : null,
    };
}

/**
 * The machines: the DEVICES rows while the section has drawn some, each joined by name with its history;
 * else the history's own devices, so a section closed since the page loaded still stocks the bench. A rented machine
 * joins them while it is sampled: one that is off has nothing to draw.
 */
export function office_machines(device_rows: readonly DeviceRow[], history?: DevicesHistory): OfficeMachine[] {
    const rows = device_rows.filter((row) => !row.unsampled);
    const span_s = history?.span_s ?? 0;
    const by_label = new Map((history?.devices ?? []).map((device) => [host_label(device.name), device]));
    if (!rows.length) {
        return (history?.devices ?? []).slice(0, MAX_ROWS).map((device) => {
            const part = history_part(device, span_s);
            return {
                label: host_label(device.name),
                tone: part.alarm === 'bad' ? 'bad' : 'ok',
                status: null,
                cpu: pct(latest(device.series.cpu)),
                ram: pct(latest(device.series.ram)),
                lease: null,
                ...part,
            };
        });
    }
    return rows.slice(0, MAX_ROWS).map((row) => {
        const part = history_part(by_label.get(row.label), span_s);
        return {
            label: row.label,
            tone: row.tone,
            status: row.status,
            cpu: pct(row.meters.find((meter) => meter.label === 'CPU')?.pct),
            ram: pct(row.meters.find((meter) => meter.label === 'RAM')?.pct),
            lease: row.lease ? row.lease.summary.slice(0, LEASE_MAX) : null,
            ...part,
            alarm: worst(part.alarm, row_alarm(row)),
        };
    });
}

function text(value: unknown, max: number): string | null {
    return typeof value === 'string' && value.trim() !== '' ? value.trim().slice(0, max) : null;
}

function rows(value: unknown): Record<string, unknown>[] {
    if (!Array.isArray(value)) return [];
    return value.slice(0, MAX_ROWS).filter((row): row is Record<string, unknown> => typeof row === 'object' && row !== null);
}

/** Relayed graphs, re-validated: every series a list no longer than a lid draws. */
function parse_graphs(raw: unknown): OfficeGraphs | null {
    if (typeof raw !== 'object' || raw === null) return null;
    const data = raw as Record<string, unknown>;
    const span_h = typeof data.span_h === 'number' && Number.isFinite(data.span_h) ? Math.max(0, Math.round(data.span_h)) : 0;
    const source = (typeof data.series === 'object' && data.series !== null ? data.series : {}) as Record<string, unknown>;
    const series = Object.fromEntries(
        HISTORY_FIELDS.map((field) => {
            const values = parse_series(source[field]);
            return [field, values.length <= OFFICE_GRAPH_POINTS ? values : []];
        })
    ) as OfficeGraphSeries;
    return { span_h, series };
}

/** A relayed board, re-validated: same origin is not the same as well-formed. A row with no
 *  label is dropped; nothing left is no board. */
export function parse_office_board(raw: unknown): OfficeBoardData | undefined {
    if (typeof raw !== 'object' || raw === null) return undefined;
    const data = raw as Record<string, unknown>;
    const accounts = rows(data.accounts).flatMap((row): OfficeAccount[] => {
        const label = text(row.label, LABEL_MAX);
        return label ? [{ label, five_hour: pct(row.five_hour), week: pct(row.week), out: text(row.out, LABEL_MAX) }] : [];
    });
    const machines = rows(data.machines).flatMap((row): OfficeMachine[] => {
        const label = text(row.label, LABEL_MAX);
        return label
            ? [
                  {
                      label,
                      tone: TONES.find((tone) => tone === row.tone) ?? 'wait',
                      status: text(row.status, LABEL_MAX),
                      cpu: pct(row.cpu),
                      ram: pct(row.ram),
                      lease: text(row.lease, LEASE_MAX),
                      battery: pct(row.battery),
                      flow: FLOWS.find((flow) => flow === row.flow) ?? null,
                      temp:
                          typeof row.temp === 'number' && Number.isFinite(row.temp) && row.temp >= 0 && row.temp < 150
                              ? Math.round(row.temp)
                              : null,
                      disk: pct(row.disk),
                      alarm: row.alarm === 'bad' || row.alarm === 'warn' ? row.alarm : null,
                      graphs: parse_graphs(row.graphs),
                  },
              ]
            : [];
    });
    return accounts.length || machines.length ? { accounts, machines } : undefined;
}

/** The monitor's own palette: the rack's mint for headings, its amber and red for a level
 *  that wants a look (`.rack__chip-week--warn`, `.rack__chip-week--out`). */
export const BOARD_COLORS = { head: '#8ccdaa', text: '#c9d3d8', dim: '#7d898f', warn: '#f8c146', bad: '#ff7b72' } as const;

/** Past this a window is close to its cap: the LAUNCH chip's own threshold. */
const BOARD_WARN_PCT = 80;

function level_color(...levels: (number | null)[]): string {
    return levels.some((level) => level !== null && level >= BOARD_WARN_PCT) ? BOARD_COLORS.warn : BOARD_COLORS.text;
}

function cell(label: string, value: number | null): string {
    return value === null ? ' '.repeat(label.length + 5) : `${label} ${String(value).padStart(3)}%`;
}

const FLOW_MARK: Record<OfficeFlow, string> = { charging: '↑', draining: '↓', ac_draining: '↓', full: ' ', holding: ' ' };

/** `  BAT  25%↑  81°C`: said only where the machine has them, so a desktop's line is what it was. */
function vitals_cells(machine: OfficeMachine): string {
    const battery =
        machine.battery === null ? '' : `  BAT ${String(machine.battery).padStart(3)}%${machine.flow ? FLOW_MARK[machine.flow] : ' '}`;
    const temp = machine.temp === null ? '' : `  ${String(machine.temp).padStart(3)}°C`;
    return battery + temp;
}

function plural(count: number, one: string, many: string): string {
    return `${count} ${count === 1 ? one : many}`;
}

function counter(value: number, label: string, color: string): BoardLine {
    return { text: String(value).padStart(3) + ' ' + label, color: value ? color : BOARD_COLORS.dim, metric: { value, label } };
}

/**
 * The monitor's lines, top to bottom. The three counts always show, zeros included: a line
 * that comes and goes would move every line under it. `stale` (the rack stopped relaying)
 * greys the accounts and machines and says so; the counts are the layout's and are as fresh
 * as the floor they stand behind.
 */
export function board_lines(layout: OfficeLayout, board: OfficeBoardData | undefined, stale = false): BoardLine[] {
    const counts = office_band_counts(layout);
    const lines: BoardLine[] = [
        {
            text: `RACK · ${plural(layout.agents, 'AGENT', 'AGENTS')}${layout.services ? ` · ${plural(layout.services, 'SERVICE', 'SERVICES')}` : ''}`,
            color: BOARD_COLORS.head,
        },
        counter(counts.working, 'WORKING', display_state_color_css('busy')),
        counter(counts.waiting, counts.waiting === 1 ? 'NEEDS YOU' : 'NEED YOU', display_state_color_css('attention')),
        counter(counts.idle, 'IDLE', BOARD_COLORS.dim),
    ];
    const aged = (color: string): string => (stale ? BOARD_COLORS.dim : color);
    if (board?.accounts.length) {
        lines.push({
            text: `WEEKLY USAGE${stale ? ' · STALE' : ''}`,
            color: BOARD_COLORS.head,
            weekly: board.accounts.map(({ label, week, five_hour, out }) => ({
                label,
                value: out ? 'OUT' : week === null ? '—' : `${week}%`,
                color: aged(out ? BOARD_COLORS.bad : week === null ? BOARD_COLORS.dim : level_color(week)),
                detail: out ? out.toUpperCase() : five_hour === null ? '' : `5H ${five_hour}%`,
                detail_color: aged(out ? BOARD_COLORS.bad : level_color(five_hour)),
            })),
        });
    }
    if (board?.machines.length) {
        const wide = Math.max(...board.machines.map((machine) => machine.label.length));
        lines.push({ text: `MACHINES${stale ? ' · STALE' : ''}`, color: BOARD_COLORS.head });
        for (const machine of board.machines) {
            const name = machine.label.padEnd(wide);
            const quiet = machine.tone === 'bad' ? BOARD_COLORS.bad : BOARD_COLORS.dim;
            lines.push(
                machine.status && machine.cpu === null && machine.ram === null
                    ? { text: `${name}  ${machine.status}`, color: aged(quiet) }
                    : {
                          text: `${name}  ${cell('CPU', machine.cpu)}  ${cell('RAM', machine.ram)}${vitals_cells(machine)}${machine.status ? `  ${machine.status}` : ''}`.trimEnd(),
                          color: aged(
                              machine.status
                                  ? quiet
                                  : machine.alarm === 'bad'
                                    ? BOARD_COLORS.bad
                                    : machine.alarm === 'warn'
                                      ? BOARD_COLORS.warn
                                      : level_color(machine.cpu, machine.ram)
                          ),
                      }
            );
            if (machine.lease) lines.push({ text: `${' '.repeat(wide)}  ${machine.lease}`, color: BOARD_COLORS.dim });
        }
    }
    return lines;
}
