/**
 * The STATS page's arithmetic: the bridge's rows (`schemas/src/stats.ts`) into tiles, chart series and tables.
 * Pure, so it runs under bare `node --test`.
 *
 * A COLOUR BELONGS TO A THING, never to its rank: a series keeps its slot when the range or the metric changes what
 * else is drawn. The slots are `stats.css`'s `--st-1` to `--st-6`, a set checked for colour-blind separation in that
 * order.
 */
import { STATS_FEATURES, STATS_PARTS, type Stats, type StatsAccount, type StatsCall } from '@tldrack/schemas/stats.ts';

import { format_bytes } from '../utils/format-bytes.ts';

export const MB = 1024 * 1024;
const HOUR = 3600;
const DAY = 24 * HOUR;

export const FEATURE_LABELS: Record<(typeof STATS_FEATURES)[number], string> = {
    names: 'Session names',
    reviews: 'Reviews',
    lessons: 'Lessons',
    briefs: 'Branch briefs',
    ranking: 'Coordinator ranking',
    agents: 'local-llm agents',
    votes: 'Opus votes',
};
export const PART_LABELS: Record<(typeof STATS_PARTS)[number], string> = {
    bridge: 'Bridge',
    terminal: 'Terminals',
    laya: 'Laya',
    helpers: 'Helpers',
};

/** One place along a chart: a day, or the start of an hour. `at` is where a line's point stands. */
export interface Stop {
    at: number;
    label: string;
}
/** One thing drawn, with a value per stop. Null: nothing was recorded there, so a line breaks. */
export interface Series {
    key: string;
    label: string;
    color: string;
    values: (number | null)[];
}
export interface ChartData {
    stops: Stop[];
    series: Series[];
}

const slot = (index: number): string => `var(--st-${index + 1})`;
const sum = (values: readonly number[]): number => values.reduce((total, value) => total + value, 0);

// ── words ────────────────────────────────────────────────────────────────────

const COUNT = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 });
const COMPACT = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 });

export const fmt_count = (value: number): string => COUNT.format(value);
/** `1.2M`: for tokens, whose last digits say nothing. */
export const fmt_compact = (value: number): string => COMPACT.format(value);
/** Dollars; one name costs a fraction of a cent, so a small amount keeps two figures. */
export function fmt_usd(value: number | null): string {
    if (value === null) return '–';
    if (value === 0) return '$0';
    if (value < 0.01) return `$${Number(value.toPrecision(2))}`;
    return `$${value.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}
export const fmt_percent = (value: number): string => `${value !== 0 && value < 10 ? Number(value.toFixed(1)) : Math.round(value)}%`;
export const fmt_mb = (value: number): string => (value === 0 ? '0' : format_bytes(value * MB));
export function fmt_seconds(ms: number): string {
    return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
/** `2026-12-05` as `Dec 5`. The date is the bridge's own: it is read as text, never through a time zone. */
export function day_label(day: string): string {
    const [, month, date] = day.split('-').map(Number);
    return `${MONTHS[month - 1]} ${date}`;
}
const pad = (value: number): string => String(value).padStart(2, '0');
export function time_label(at: number, step: number): string {
    const date = new Date(at * 1000);
    const day = `${MONTHS[date.getMonth()]} ${date.getDate()}`;
    return step >= DAY ? day : `${day}, ${pad(date.getHours())}:00`;
}

// ── days ─────────────────────────────────────────────────────────────────────

/** Every calendar day from the range's first to today, a day with nothing in it too. */
export function days_of(stats: Pick<Stats, 'first_day' | 'days'>): string[] {
    const [year, month, date] = stats.first_day.split('-').map(Number);
    return Array.from({ length: stats.days }, (_, i) => new Date(Date.UTC(year, month - 1, date + i)).toISOString().slice(0, 10));
}

function per_day(days: string[], rows: readonly { day: string }[], value: (row: never) => number): number[] {
    const totals = new Map(days.map((day) => [day, 0]));
    for (const row of rows) if (totals.has(row.day)) totals.set(row.day, (totals.get(row.day) ?? 0) + value(row as never));
    return days.map((day) => totals.get(day) ?? 0);
}

const day_stops = (days: string[]): Stop[] => days.map((day, at) => ({ at, label: day_label(day) }));

// ── the rack's own model calls ───────────────────────────────────────────────

export const CALL_METRICS = {
    calls: { label: 'Calls', of: (row: StatsCall) => row.calls, format: fmt_count },
    list_usd: { label: 'List price', of: (row: StatsCall) => row.list_usd ?? 0, format: fmt_usd },
    tokens: { label: 'Tokens', of: (row: StatsCall) => row.input_tokens + row.output_tokens, format: fmt_compact },
} as const;
export type CallMetric = keyof typeof CALL_METRICS;

/** One series per feature that made a call in the range. */
export function call_chart(stats: Stats, metric: CallMetric): ChartData {
    const days = days_of(stats);
    const series = STATS_FEATURES.map((feature, i) => ({
        key: feature,
        label: FEATURE_LABELS[feature],
        color: slot(i),
        rows: stats.calls.filter((row) => row.feature === feature),
    }))
        .filter((entry) => entry.rows.length > 0)
        .map(({ rows, ...entry }) => ({ ...entry, values: per_day(days, rows, CALL_METRICS[metric].of) }));
    return { stops: day_stops(days), series };
}

export interface CallTotals {
    calls: number;
    failed: number;
    tokens: number;
    /** Null: no call reported a price. */
    list_usd: number | null;
    ms: number;
}

export function call_totals(rows: readonly StatsCall[]): CallTotals {
    const priced = rows.flatMap((row) => (row.list_usd === null ? [] : [row.list_usd]));
    return {
        calls: sum(rows.map((row) => row.calls)),
        failed: sum(rows.map((row) => row.failed)),
        tokens: sum(rows.map(CALL_METRICS.tokens.of)),
        list_usd: priced.length > 0 ? sum(priced) : null,
        ms: sum(rows.map((row) => row.ms)),
    };
}

function grouped<K extends string>(rows: readonly StatsCall[], key: (row: StatsCall) => K): Map<K, StatsCall[]> {
    const groups = new Map<K, StatsCall[]>();
    for (const row of rows) groups.set(key(row), [...(groups.get(key(row)) ?? []), row]);
    return groups;
}

/** One line per feature and model, the most calls first. */
export function call_lines(stats: Stats): (CallTotals & { feature: string; model: string })[] {
    return [...grouped(stats.calls, (row) => `${row.feature} ${row.model}`).values()]
        .map((rows) => ({ feature: FEATURE_LABELS[rows[0].feature], model: rows[0].model, ...call_totals(rows) }))
        .sort((a, b) => b.calls - a.calls);
}

/** Every account, with what the rack's own calls spent of it. A call on an account since removed keeps a line by its id. */
export function account_lines(stats: Stats): { account: StatsAccount; totals: CallTotals }[] {
    const spent = grouped(stats.calls, (row) => row.profile);
    const known = new Set(stats.accounts.map((account) => account.id));
    const removed = [...spent.keys()].filter((id) => !known.has(id)).map((id): StatsAccount => ({ id, label: id, kind: '', usage: null }));
    return [...stats.accounts, ...removed].map((account) => ({ account, totals: call_totals(spent.get(account.id) ?? []) }));
}

/** The sessions' own cost, over the days of the range the bridge still holds. Null: it holds none. */
export function session_cost(stats: Stats): { list_usd: number; days: number } | null {
    if (stats.sessions.length === 0) return null;
    return { list_usd: sum(stats.sessions.map((row) => row.list_usd)), days: stats.sessions.length };
}

// ── Laya ─────────────────────────────────────────────────────────────────────

/** The surfaces with a slot of their own. The rest follow by name, and past the last slot they are one "Other". */
const LAYA_SURFACES = ['agent_open_work', 'agent_turn_intent', 'untagged'];
const LAYA_LABELS: Record<string, string> = {
    agent_open_work: 'Needs you?',
    agent_turn_intent: 'Turn intent',
    untagged: 'Untagged',
};
const SLOTS = 6;

export function laya_chart(stats: Stats): ChartData {
    const days = days_of(stats);
    const rows = stats.laya ?? [];
    const others = [...new Set(rows.map((row) => row.surface))].filter((surface) => !LAYA_SURFACES.includes(surface)).sort();
    const named = [...LAYA_SURFACES, ...others];
    const own = named.length > SLOTS ? named.slice(0, SLOTS - 1) : named;
    const rest = named.slice(own.length);
    const groups = [
        ...own.map((surface) => ({ key: surface, label: LAYA_LABELS[surface] ?? surface, of: [surface] })),
        ...(rest.length > 0 ? [{ key: 'other', label: 'Other', of: rest }] : []),
    ];
    const series = groups
        .map(({ of, ...group }, i) => ({ ...group, color: slot(i), rows: rows.filter((row) => of.includes(row.surface)) }))
        .filter((group) => group.rows.length > 0)
        .map(({ rows: held, ...group }) => ({ ...group, values: per_day(days, held, (row: { calls: number }) => row.calls) }));
    return { stops: day_stops(days), series };
}

export function laya_totals(stats: Stats): { calls: number; mean_ms: number | null } | null {
    if (stats.laya === null) return null;
    const calls = sum(stats.laya.map((row) => row.calls));
    return { calls, mean_ms: calls > 0 ? sum(stats.laya.map((row) => row.ms)) / calls : null };
}

// ── CPU and memory ───────────────────────────────────────────────────────────

export function load_chart(stats: Stats, metric: 'cpu' | 'memory'): ChartData {
    const { points, step } = stats.load;
    const times = [...new Set(points.map((point) => point.at))].sort((a, b) => a - b);
    const held = new Map(points.map((point) => [`${point.part} ${point.at}`, point]));
    const series = STATS_PARTS.map((part, i) => ({
        key: part,
        label: PART_LABELS[part],
        color: slot(i),
        values: times.map((at) => {
            const point = held.get(`${part} ${at}`);
            if (!point) return null;
            return metric === 'cpu' ? point.cpu_percent : point.rss_bytes / MB;
        }),
    }));
    return { stops: times.map((at) => ({ at, label: time_label(at, step) })), series };
}

export interface LoadNow {
    cpu_percent: number;
    rss_bytes: number;
    /** Of the whole machine; null when the bridge could not read its size. */
    cpu_share: number | null;
    memory_share: number | null;
}

export function load_now(stats: Stats): LoadNow | null {
    const { now, cores, memory_bytes } = stats.load;
    if (now === null) return null;
    const cpu_percent = sum(now.parts.map((part) => part.cpu_percent ?? 0));
    const rss_bytes = sum(now.parts.map((part) => part.rss_bytes));
    return {
        cpu_percent,
        rss_bytes,
        cpu_share: cores ? cpu_percent / cores : null,
        memory_share: memory_bytes ? (100 * rss_bytes) / memory_bytes : null,
    };
}

// ── axes ─────────────────────────────────────────────────────────────────────

/** Which stops get a label, by where they stand: the last always, then each one at least `apart` pixels before the next. */
export function labelled(xs: readonly number[], apart: number): number[] {
    const picked: number[] = [];
    for (let i = xs.length - 1; i >= 0; i--) if (picked.length === 0 || xs[picked[0]] - xs[i] >= apart) picked.unshift(i);
    return picked;
}

/** A line's unbroken runs of stop indexes: it breaks at a null, and where more than one step is missing. */
export function runs_of(stops: readonly Stop[], values: readonly (number | null)[], step: number): number[][] {
    const runs: number[][] = [];
    let last: number | null = null;
    values.forEach((value, i) => {
        if (value === null) return;
        if (last === null || last !== i - 1 || stops[i].at - stops[last].at > step * 1.5) runs.push([]);
        runs[runs.length - 1].push(i);
        last = i;
    });
    return runs;
}
