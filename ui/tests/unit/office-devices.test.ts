/**
 * The office's device bench: the graphs' arithmetic (`office-devices.ts`), each machine joined with its day of
 * history on the wall monitor (`office-board.ts`), the relay that carries both (`agent-office-link.ts`), and
 * the laptops the scene stands beside the monitor (`office-device-bench.ts`). Every value is invented.
 */
import test, { describe } from 'node:test';
import assert from 'node:assert/strict';

import {
    GRAPH_PANELS,
    LAPTOP,
    OFFICE_GRAPH_POINTS,
    bench_size,
    downsample,
    graph_level,
    graph_max,
    graph_value_text,
    laptop_slots,
    office_graphs,
    sparkline,
} from '../../src/engine/terminal/office-devices.ts';
import { board_lines, office_machines, parse_office_board } from '../../src/engine/terminal/office-board.ts';
import { HISTORY_FIELDS, parse_devices_history, type DevicesHistory } from '../../src/engine/terminal/device-history.ts';
import { device_rows, parse_devices } from '../../src/engine/terminal/device-readout.ts';
import { office_rack, parse_office_message } from '../../src/engine/terminal/agent-office-link.ts';
import { build_office } from '../../src/engine/terminal/agent-office-logic.ts';
import { OfficeDeviceBench, paint_lid } from '../../src/engine/terminal/office-device-bench.ts';
import { BoxGeometry, type Object3D } from 'three';

const GIB = 1024 ** 3;
const GB = 1000 ** 3;
const panel = (field: string) => GRAPH_PANELS.find((p) => p.field === field)!;

describe('the graphs', () => {
    test('downsample: equal slices, each its mean, a slice with nothing a gap; short series pass through rounded', () => {
        assert.deepEqual(downsample([1, 3, null, null, 5, 6], 3), [2, null, 5.5]);
        assert.deepEqual(downsample([1.234, null], 72), [1.2, null]);
        assert.equal(downsample(Array.from({ length: 288 }, () => 7)).length, OFFICE_GRAPH_POINTS);
    });

    test('office_graphs: swap in GB, the span in hours, and a day with no reading at all is none', () => {
        const series = Object.fromEntries(HISTORY_FIELDS.map((field) => [field, [null, 50]])) as Record<(typeof HISTORY_FIELDS)[number], (number | null)[]>;
        series.swap = [null, 2.5 * GB];
        assert.deepEqual(office_graphs(series, 86400), { span_h: 24, series: { ...series, swap: [null, 2.5] } });
        const empty = Object.fromEntries(HISTORY_FIELDS.map((field) => [field, [null]])) as typeof series;
        assert.equal(office_graphs(empty, 86400), null);
    });

    test('a scale: percentages out of 100, a CPU out of 100 °C unless hotter, swap to the day\'s peak and a GB at least', () => {
        assert.equal(graph_max(panel('cpu'), [12, 40]), 100);
        assert.equal(graph_max(panel('temp'), [104]), 104);
        assert.equal(graph_max(panel('swap'), [0.1]), 1);
        assert.equal(graph_max(panel('swap'), [6, null]), 7);
    });

    test('levels follow the DEVICES section\'s own lines', () => {
        assert.equal(graph_level('cpu', 85), 'warn');
        assert.equal(graph_level('disk', 80), 'warn');
        assert.equal(graph_level('disk', 95), 'bad');
        assert.equal(graph_level('battery', 20), 'warn');
        assert.equal(graph_level('battery', 10), 'bad');
        assert.equal(graph_level('temp', 97), 'bad');
        assert.equal(graph_level('swap', 1e9), 'ok');
        assert.equal(graph_level('battery', null), 'ok');
    });

    test('values read in their unit', () => {
        assert.equal(graph_value_text(panel('swap'), 2.44), '2.4 GB');
        assert.equal(graph_value_text(panel('swap'), 12.6), '13 GB');
        assert.equal(graph_value_text(panel('temp'), 81.4), '81°C');
        assert.equal(graph_value_text(panel('ram'), null), '—');
    });

    test('a sparkline breaks at a gap, never draws a slope across one, and clamps to its box', () => {
        const runs = sparkline([0, 50, null, 100, 200], 100, 40, 10);
        assert.deepEqual(runs, [[{ x: 0, y: 10 }, { x: 10, y: 5 }], [{ x: 30, y: 0 }, { x: 40, y: 0 }]]);
        assert.deepEqual(sparkline([null, 50, null], 100, 20, 10), [[{ x: 10, y: 5 }]], 'a lone reading is one point');
        assert.deepEqual(sparkline([], 100, 20, 10), []);
    });

    test('the bench: per_row laptops a row, each row a step back and up', () => {
        const n = LAPTOP.per_row;
        const slots = laptop_slots(n + 1);
        assert.deepEqual(slots[0], { x: LAPTOP.width / 2, y: LAPTOP.bench_height, z: 0 });
        assert.equal(slots[n].x, slots[0].x, 'the next row starts at the left again');
        assert.equal(slots[n].y, slots[0].y + LAPTOP.row_rise);
        assert.equal(slots[n].z, -(LAPTOP.depth + LAPTOP.gap));
        assert.deepEqual(bench_size(1), { width: LAPTOP.width, depth: LAPTOP.depth });
        assert.deepEqual(bench_size(2 * n), { width: n * LAPTOP.width + (n - 1) * LAPTOP.gap, depth: 2 * LAPTOP.depth + LAPTOP.gap });
    });
});

/** A day for `name`: every bucket the same, with the given latest power and temperature. */
function history(devices: { name: string; cpu?: number; disk?: number; power?: unknown; thermal?: unknown }[]): DevicesHistory {
    return parse_devices_history({
        span_s: 86400,
        step_s: 600,
        devices: devices.map((device) => ({
            name: device.name,
            series: { cpu: [null, device.cpu ?? 30], ram: [40, 41], swap: [0, 2 * GB], battery: [80, 60], disk: [device.disk ?? 50, device.disk ?? 50], temp: [60, 70] },
            power: device.power ?? null,
            thermal: device.thermal ?? null,
        })),
    })!;
}

describe('a machine, joined with its day', () => {
    const rows = () => device_rows(parse_devices({ sample_s: 2, devices: [
        { name: 'local', local: true, state: 'up', cores: 10, cpu_busy: 2.2, mem_used: 12 * GIB, mem_total: 32 * GIB, age_s: 1 },
        { name: 'box-2', local: false, state: 'up', cores: 8, cpu_busy: 1, mem_used: 4 * GIB, mem_total: 16 * GIB, age_s: 1 },
    ] })!);

    test('rows take their battery, temperature, disk and graphs from the history of the same name', () => {
        const day = history([{ name: 'box-2', power: { pct: 25, status: 'discharging', ac: true, watts: -9 }, thermal: { cpu_c: 81.4 } }]);
        const [local, box] = office_machines(rows(), day);
        assert.deepEqual([local.battery, local.temp, local.graphs], [null, null, null], 'no history, nothing joined');
        assert.deepEqual([box.battery, box.flow, box.temp, box.disk, box.alarm], [25, 'ac_draining', 81, 50, 'bad']);
        assert.deepEqual(box.graphs?.series.swap, [0, 2]);
        assert.equal(box.graphs?.span_h, 24);
    });

    test('with no rows drawn (a section closed since load), the history stocks the bench alone', () => {
        const [box] = office_machines([], history([{ name: 'box-2', cpu: 33, disk: 95 }]));
        assert.deepEqual([box.label, box.tone, box.status, box.cpu, box.ram, box.disk, box.alarm], ['BOX-2', 'bad', null, 33, 41, 95, 'bad']);
        assert.deepEqual(office_machines([]), []);
    });

    test('the board says battery and temperature where a machine has them, in its alarm colour', () => {
        const day = history([{ name: 'box-2', power: { pct: 25, status: 'charging', ac: true }, thermal: { cpu_c: 88 } }]);
        const machines = office_machines(rows(), day);
        const lines = board_lines(build_office([]), { accounts: [], machines });
        const box = lines.find((line) => line.text.startsWith('BOX-2'))!;
        assert.match(box.text, /BAT {2}25%↑ {3}88°C$/);
        assert.equal(box.color, '#f8c146');
        const local = lines.find((line) => line.text.startsWith('LOCAL'))!;
        assert.doesNotMatch(local.text, /BAT|°C/, 'a desktop\'s line is what it was');
    });

    test('machines and their graphs survive the relay; a malformed graph is dropped by the series', () => {
        const day = history([{ name: 'box-2', power: { pct: 25, status: 'charging' }, thermal: { cpu_c: 70 } }]);
        const rack = office_rack({ sessions: [], focused: null, reachable: true, devices: rows(), devices_history: day });
        const message = parse_office_message(JSON.parse(JSON.stringify({ type: 'office:rack', rack })));
        assert.ok(message?.type === 'office:rack');
        assert.deepEqual(message.rack.board, rack.board);
        const parsed = parse_office_board({ machines: [{ label: 'M', flow: 'sideways', temp: 900, alarm: 'purple',
            graphs: { span_h: 24, series: { cpu: Array.from({ length: OFFICE_GRAPH_POINTS + 1 }, () => 1), ram: [1, 'x'] } } }] })!.machines[0];
        assert.deepEqual([parsed.flow, parsed.temp, parsed.alarm], [null, null, null]);
        assert.deepEqual(parsed.graphs?.series.cpu, []);
        assert.deepEqual(parsed.graphs?.series.ram, [1, null]);
    });
});

// ── the drawn bench ─────────────────────────────────────────────────────────

/** A 2D context that records what was asked of it and paints nothing. */
function recording_context() {
    const calls: string[] = [];
    const texts: string[] = [];
    const ctx = new Proxy({} as Record<string, unknown>, {
        get(target, key: string) {
            if (key in target) return target[key];
            if (key === 'measureText') return (text: string) => ({ width: text.length * 20 });
            return (...args: unknown[]) => {
                calls.push(key);
                if (key === 'fillText') texts.push(String(args[0]));
            };
        },
        set(target, key: string, value) { target[key] = value; return true; },
    });
    return { ctx: ctx as unknown as CanvasRenderingContext2D, calls, texts };
}

function with_document<T>(run: () => T): T {
    const previous = globalThis.document;
    globalThis.document = { createElement: () => ({ width: 0, height: 0, getContext: () => recording_context().ctx }) } as unknown as Document;
    try { return run(); } finally { globalThis.document = previous; }
}

const box = (w: number, h: number, d: number) => new BoxGeometry(w, h, d);

describe('the bench as drawn', () => {
    const machines = () => office_machines([], history([
        { name: 'box-2', power: { pct: 12, status: 'discharging', ac: false }, thermal: { cpu_c: 70 } },
        { name: 'box-3' },
    ]));

    test('a lid: its name, its battery, and every panel with its latest value; a gap breaks its line', () => {
        const { ctx, calls, texts } = recording_context();
        paint_lid(ctx, machines()[0], false);
        assert.ok(texts.includes('BOX-2'));
        assert.ok(texts.includes('BAT 12% ↓ · 70°C'));
        for (const label of ['CPU', 'RAM', 'SWAP', 'BATT', 'DISK', 'TEMP']) assert.ok(texts.includes(label), label);
        assert.ok(texts.includes('2.0 GB') && texts.includes('24H'));
        assert.ok(calls.includes('arc'), 'the CPU series, a gap then one reading, is a dot');
        assert.ok(calls.filter((call) => call === 'stroke').length >= 5);
    });

    test('current readings stay visible before history arrives without inventing a trace', () => {
        const { ctx, calls, texts } = recording_context();
        paint_lid(ctx, { ...machines()[0], graphs: null, cpu: 37, ram: 64 }, true);
        assert.ok(texts.includes('37%') && texts.includes('64%'));
        assert.ok(!calls.includes('stroke'));
    });

    test('each stepped row keeps its own platform under the keyboard', () => {
        with_document(() => {
            const bench = new OfficeDeviceBench(box, { body: 0x46525d, bench: 0x8a8f94 });
            const source = machines()[0];
            bench.update(Array.from({ length: 5 }, (_, i) => ({ ...source, label: 'host-' + i })), false, 0, 0);
            const stations = bench.group.children.filter(child => child.name === 'device');
            assert.equal(stations.length, 5);
            assert.ok(stations[3].position.y > stations[0].position.y);
            for (const station of stations) assert.ok(station.getObjectByName('device-bench'));
            bench.dispose();
        });
    });

    test('one laptop per machine, repainted only on a change, gone with its machine, all of it released', () => {
        with_document(() => {
            const bench = new OfficeDeviceBench(box, { body: 0x46525d, bench: 0x8a8f94 });
            const laptops = () => {
                const found: Object3D[] = [];
                bench.group.traverse((object) => { if (object.name === 'device') found.push(object); });
                return found;
            };
            assert.equal(bench.group.visible, false);
            assert.deepEqual(bench.top_corners(), []);
            bench.update(machines(), false, 10, -5);
            assert.equal(bench.group.visible, true);
            assert.equal(laptops().length, 2);
            assert.deepEqual([bench.group.position.x, bench.group.position.z], [10, -5]);
            const screen = laptops()[0].getObjectByName('device-screen') as unknown as { material: { map: unknown } };
            const map = screen.material.map;
            bench.update(machines(), false, 10, -5);
            assert.equal(screen.material.map, map, 'the same machine is not repainted');
            bench.update(machines(), true, 10, -5);
            assert.notEqual(screen.material.map, map, 'gone stale is a repaint');
            const corners = bench.top_corners();
            assert.equal(corners.length, 4);
            assert.ok(corners.every((corner) => corner.y > LAPTOP.bench_height + LAPTOP.lid * 0.9 && corner.z < -5));
            bench.update(machines().slice(1), false, 10, -5);
            assert.equal(laptops().length, 1);
            bench.update([], false, 10, -5);
            assert.equal(bench.group.visible, false);
            bench.dispose();
        });
    });
});
