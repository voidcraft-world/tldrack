import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

import { stats_schema, type Stats, type StatsCall } from '@tldrack/schemas/stats.ts';
import {
    account_lines, call_chart, call_lines, call_totals, days_of, fmt_mb, fmt_percent, fmt_seconds, fmt_usd, labelled, laya_chart, laya_totals,
    load_chart, load_now, runs_of, session_cost,
} from '../../src/stats/stats-model.ts';

const stats: Stats = stats_schema.parse(
    JSON.parse(readFileSync(new URL('../../../schemas/tests/fixtures/stats.json', import.meta.url), 'utf8'))
);
const call = (patch: Partial<StatsCall>): StatsCall => ({ ...stats.calls[0], ...patch });

test('the range is every calendar day of it, across a month end', () => {
    const days = days_of(stats);
    assert.equal(days.length, 7);
    assert.deepEqual([days[0], days[1], days[2], days[6]], ['2026-11-29', '2026-11-30', '2026-12-01', '2026-12-05']);
});

test('calls stack by feature, each in its own colour whatever else is drawn', () => {
    const alone = call_chart({ ...stats, calls: [call({ feature: 'briefs' })] }, 'calls').series;
    const both = call_chart({ ...stats, calls: [call({}), call({ feature: 'briefs' }), call({ model: 'other' })] }, 'calls');
    assert.deepEqual(both.series.map((entry) => [entry.key, entry.values.at(-1)]), [['names', 4], ['briefs', 2]]);
    assert.equal(alone[0].color, both.series[1].color);
    assert.equal(both.stops.at(-1)?.label, 'Dec 5');
    assert.equal(call_chart(stats, 'tokens').series[0].values.at(-1), 1745);
    assert.equal(call_chart(stats, 'list_usd').series[0].values.at(-1), 0.0125);
});

test('a price nobody reported is unknown, not zero', () => {
    assert.equal(call_totals([call({ list_usd: null })]).list_usd, null);
    assert.equal(call_totals([call({ list_usd: null }), call({})]).list_usd, 0.0125);
    assert.equal(call_totals([]).list_usd, null);
});

test('calls are listed by feature and model, and by account, a removed account too', () => {
    const calls = [call({}), call({ day: '2026-12-04' }), call({ model: 'claude-haiku-5-5', profile: 'gone', calls: 9 })];
    assert.deepEqual(call_lines({ ...stats, calls }).map((line) => [line.feature, line.model, line.calls]), [
        ['Session names', 'claude-haiku-5-5', 9],
        ['Session names', 'claude-opus-5-6', 4],
    ]);
    assert.deepEqual(account_lines({ ...stats, calls }).map(({ account, totals }) => [account.label, totals.calls]), [['ONE', 4], ['CODEX', 0], ['gone', 9]]);
});

test("the sessions' cost says how many days it covers", () => {
    assert.deepEqual(session_cost(stats), { list_usd: 1.25, days: 1 });
    assert.equal(session_cost({ ...stats, sessions: [] }), null);
});

test('Laya surfaces keep their slots, and past the last one they are Other', () => {
    const row = (surface: string) => ({ day: '2026-12-05', surface, calls: 1, ms: 10 });
    const few = laya_chart({ ...stats, laya: [row('untagged'), row('agent_open_work')] });
    assert.deepEqual(few.series.map((entry) => [entry.label, entry.color]), [['Needs you?', 'var(--st-1)'], ['Untagged', 'var(--st-3)']]);
    const many = laya_chart({ ...stats, laya: ['a', 'b', 'c', 'd', 'e', 'agent_open_work'].map(row) });
    assert.deepEqual(many.series.map((entry) => [entry.label, entry.values.at(-1)]), [['Needs you?', 1], ['a', 1], ['b', 1], ['Other', 3]]);
    assert.deepEqual(laya_totals(stats), { calls: 3, mean_ms: 70 });
    assert.deepEqual(laya_totals({ ...stats, laya: [] }), { calls: 0, mean_ms: null });
    assert.equal(laya_totals({ ...stats, laya: null }), null);
});

test('the load is a line per part, null where a part has no reading', () => {
    const at = stats.load.points[0].at;
    const points = [...stats.load.points, { ...stats.load.points[0], at: at + 3600, part: 'laya' as const, cpu_percent: null }];
    const cpu = load_chart({ ...stats, load: { ...stats.load, points } }, 'cpu');
    assert.equal(cpu.stops.length, 2);
    assert.deepEqual(cpu.series.map((entry) => entry.values), [[5, null], [null, null], [null, null], [null, null]]);
    assert.equal(load_chart(stats, 'memory').series[0].values[0], 200);
    assert.deepEqual(load_now(stats), { cpu_percent: 5, rss_bytes: 209715200, cpu_share: 5 / 12, memory_share: (100 * 209715200) / 38654705664 });
    assert.equal(load_now({ ...stats, load: { ...stats.load, now: null } }), null);
});

test('a line breaks at a missing reading and over a gap in time', () => {
    const stops = [0, 10, 20, 50, 60].map((at) => ({ at, label: '' }));
    assert.deepEqual(runs_of(stops, [1, 1, 1, 1, 1], 10), [[0, 1, 2], [3, 4]]);
    assert.deepEqual(runs_of(stops, [1, null, 1, 1, 1], 100), [[0], [2, 3, 4]]);
});

test('labels never run into each other, across a gap too, and always name the last stop', () => {
    assert.deepEqual(labelled([0, 100, 200], 90), [0, 1, 2]);
    assert.deepEqual(labelled([0, 10, 20, 90, 100, 110], 50), [2, 5]);
    assert.deepEqual(labelled([], 50), []);
});

test('numbers read at their own scale', () => {
    assert.deepEqual([null, 0, 0.000312, 0.0125, 1234.5].map(fmt_usd), ['–', '$0', '$0.00031', '$0.01', '$1,234.50']);
    assert.deepEqual([0, 0.42, 9.96, 37.2].map(fmt_percent), ['0%', '0.4%', '10%', '37%']);
    assert.deepEqual([70, 2100].map(fmt_seconds), ['70 ms', '2.1 s']);
    assert.deepEqual([0, 200].map(fmt_mb), ['0', '200 MB']);
});
