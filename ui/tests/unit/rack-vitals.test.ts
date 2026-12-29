/**
 * A laptop's battery and temperature in the DEVICES section: drawn only while worth a look, red past their
 * lines, and named in a closed section's head with every low disk, worst first (`device-readout.ts`); and the
 * day's history the office draws (`device-history.ts`). Every value is invented.
 */
import test, { describe } from 'node:test';
import assert from 'node:assert/strict';

import {
    BATT_BAD_PCT,
    BATT_SHOWN_PCT,
    BATT_TEMP_SHOWN_C,
    TEMP_BAD_C,
    TEMP_SHOWN_C,
    device_rows,
    parse_devices,
    parse_power,
    parse_thermal,
    parse_vitals,
    vitals_flag,
    type DevicePower,
    type DeviceSample,
    type DeviceThermal,
    type VitalsState,
} from '../../src/engine/terminal/device-readout.ts';
import {
    HISTORY_FIELDS,
    HISTORY_MAX_POINTS,
    history_signature,
    latest,
    parse_devices_history,
} from '../../src/engine/terminal/device-history.ts';

const GIB = 1024 ** 3;

function device(overrides: Partial<DeviceSample> = {}): DeviceSample {
    return {
        name: 'box-2', local: false, state: 'up', os: 'Linux x86_64', cores: 8, cpu_busy: 2, mem_used: 8 * GIB, mem_total: 16 * GIB,
        swap_used: null, swap_total: null, swap_rate: null, gpu_pct: null, gpu_mem_used: null, gpu_mem_total: null, age_s: 0.5,
        error: null, session_memory: null, jobs: null, lease: null, test_gate: null, disk: null, power: null, thermal: null,
        ...overrides,
    };
}

function power(overrides: Partial<DevicePower> = {}): DevicePower {
    return { pct: 80, status: 'charging', ac: true, watts: 20, pct_per_h: null, age_s: 10, ...overrides };
}

function thermal(cpu_c: number | null, battery_c: number | null = null): DeviceThermal {
    return { cpu_c, battery_c, age_s: 10 };
}

const row = (sample: DeviceSample) => device_rows({ sample_s: 2, devices: [sample] })[0];
const extra = (sample: DeviceSample) => row(sample).meters.slice(2);

describe('a battery is drawn only while worth a look', () => {
    test('charged and charging, or full, or held on its charger: nothing, as on a desktop', () => {
        for (const quiet of [power(), power({ status: 'full', pct: 100, watts: 0 }), power({ status: 'not_charging', pct: 80, watts: 0 })]) {
            assert.deepEqual(extra(device({ power: quiet })), []);
        }
        assert.deepEqual(extra(device({ power: power({ pct: BATT_SHOWN_PCT }) })), [], 'exactly the line is room');
    });

    test('draining on its charger: the charger is losing to the load, at any charge', () => {
        const [meter] = extra(device({ power: power({ status: 'discharging', ac: true, pct: 62, watts: -9.5 }) }));
        assert.deepEqual(meter, { label: 'BATT', text: 'draining on AC', pct: 62, warn: true });
        const low = extra(device({ power: power({ status: 'discharging', ac: true, pct: BATT_SHOWN_PCT - 1 }) }))[0];
        assert.equal(low.bad, true, 'under the line, draining on AC is red: nobody will come to plug it in');
    });

    test('on its own battery: amber, red at the bad line', () => {
        assert.equal(extra(device({ power: power({ status: 'discharging', ac: false, pct: 70 }) }))[0].text, 'on battery');
        assert.equal(extra(device({ power: power({ status: 'discharging', ac: false, pct: 70 }) }))[0].bad, undefined);
        assert.equal(extra(device({ power: power({ status: 'discharging', ac: false, pct: BATT_BAD_PCT }) }))[0].bad, true);
    });

    test('low but charging is amber, never red: the charger is winning', () => {
        const [meter] = extra(device({ power: power({ pct: 12, status: 'charging' }) }));
        assert.equal(meter.text, 'charging');
        assert.equal(meter.bad, undefined);
    });

    test('the hour\'s slope says how long is left, or how long to full', () => {
        const draining = extra(device({ power: power({ status: 'discharging', ac: true, pct: 40, pct_per_h: -16 }) }))[0];
        assert.deepEqual(draining.side, { label: 'LEFT', text: '2h 30m', warn: true, title: 'about 2h 30m left at 16% an hour' });
        const charging = extra(device({ power: power({ pct: 20, pct_per_h: 160 }) }))[0];
        assert.deepEqual(charging.side, { label: 'FULL', text: '30m', warn: false, title: 'full in about 30m at 160% an hour' });
        const bad = extra(device({ power: power({ status: 'discharging', ac: false, pct: 10, pct_per_h: -30 }) }))[0];
        assert.equal(bad.side?.bad, true, 'a red battery\'s time left is red with it');
    });

    test('the sentence says the battery, drawn or not', () => {
        assert.match(row(device({ power: power({ pct: 81.4, watts: 20 }) })).title, /battery 81%, charging at 20\.0 W$/);
        assert.match(row(device({ power: power({ status: 'discharging', ac: true, pct: 40, watts: -9.5, pct_per_h: -16 }) })).title,
            /battery 40%, draining on AC at 9\.5 W, about 2h 30m left at 16% an hour$/);
    });

    test('offline readings are dated in the title without live meters or a battery forecast', () => {
        const down = row(device({
            state: 'down', error: 'ssh: no route to host',
            power: power({ status: 'discharging', ac: false, pct: 3, pct_per_h: -12, age_s: 3600 }),
            thermal: { ...thermal(98), age_s: 1800 },
        }));
        assert.equal(down.status, 'OFFLINE');
        assert.deepEqual(down.meters, []);
        assert.match(down.title, /last known battery 3%.*checked 1h ago/);
        assert.match(down.title, /last known CPU 98°C, checked 30m ago/);
        assert.doesNotMatch(down.title, /left/);
        assert.match(down.title, /offline · ssh: no route to host/);
    });
});

describe('a temperature is drawn only while hot', () => {
    test('cool: nothing', () => {
        assert.deepEqual(extra(device({ thermal: thermal(TEMP_SHOWN_C - 1, 30) })), []);
    });

    test('a hot CPU: amber, then red; the column reads degrees and the bar is out of 100', () => {
        const amber = extra(device({ thermal: thermal(TEMP_SHOWN_C) }))[0];
        assert.deepEqual(amber, { label: 'TEMP', text: 'CPU', pct: TEMP_SHOWN_C, pct_text: `${TEMP_SHOWN_C}°C`, warn: true });
        assert.equal(extra(device({ thermal: thermal(TEMP_BAD_C) }))[0].bad, true);
        assert.equal(extra(device({ thermal: thermal(104) }))[0].pct, 100);
    });

    test('a hot pack is named when the CPU is cool', () => {
        const pack = extra(device({ thermal: thermal(60, BATT_TEMP_SHOWN_C + 1) }))[0];
        assert.equal(pack.text, 'BATT');
        assert.equal(pack.pct_text, `${BATT_TEMP_SHOWN_C + 1}°C`);
    });

    test('battery first, then temperature: a draining hot laptop grows both rows in that order', () => {
        const labels = extra(device({ power: power({ status: 'discharging', ac: true }), thermal: thermal(97) })).map((meter) => meter.label);
        assert.deepEqual(labels, ['BATT', 'TEMP']);
    });
});

describe('parsing the readouts', () => {
    test('a battery needs a charge in range; its flow and slope keep their sign', () => {
        assert.equal(parse_power(null), null);
        assert.equal(parse_power({ pct: 140 }), null);
        assert.deepEqual(parse_power({ pct: 41, status: 'sideways', ac: 'yes', watts: -9.5, pct_per_h: -18.2, age_s: 3 }),
            { pct: 41, status: 'unknown', ac: null, watts: -9.5, pct_per_h: -18.2, age_s: 3 });
    });

    test('a temperature out of range is no reading, and no reading at all is null', () => {
        assert.equal(parse_thermal({ cpu_c: 400, battery_c: -3 }), null);
        assert.deepEqual(parse_thermal({ cpu_c: 81 }), { cpu_c: 81, battery_c: null, age_s: null });
    });

    test('a /state row carries both, and a plugin one release behind carries neither', () => {
        const [fresh] = parse_devices({ devices: [{ name: 'box-2', state: 'up', power: { pct: 25, status: 'charging' }, thermal: { cpu_c: 81 } }] })!.devices;
        assert.equal(fresh.power?.pct, 25);
        assert.equal(fresh.thermal?.cpu_c, 81);
        const [old] = parse_devices({ devices: [{ name: 'box-2', state: 'up' }] })!.devices;
        assert.equal(old.power, null);
        assert.equal(old.thermal, null);
    });
});

describe('a closed section names the worst of every device', () => {
    const vitals = (...devices: VitalsState['devices']): VitalsState => ({ devices });
    const GB = 1000 ** 3;
    const disk_of = (used: number, total: number) => ({ total: total * GB, free: (total - used) * GB, age_s: 5 });

    test('nothing worth a look: no flag', () => {
        assert.equal(vitals_flag(vitals({ name: 'box-2', disk: disk_of(10, 100), power: power(), thermal: thermal(60) })), null);
    });

    test('failed checks cannot displace live warnings or reappear when the CPU stream reconnects first', () => {
        const host = { name: 'box-2', state: 'up', cores: 8, disk: disk_of(98, 100), power: power({ pct: 8 }), thermal: thermal(98) };
        const local = { name: 'local', disk: disk_of(80, 100) };
        const failed = { ...host, disk: { ...host.disk, error: 'no route' } };
        const flag = (entry: unknown) => vitals_flag(parse_vitals({ devices: [local, entry] })!)?.text;
        assert.equal(flag({ ...host, error: 'no route' }), 'DISK 80% · LOCAL');
        assert.equal(flag(failed), 'DISK 80% · LOCAL');
        assert.equal(flag(host), 'TEMP 98°C · BOX-2 +3');
        const labels = (entry: unknown) => device_rows(parse_devices({ devices: [entry] })!)[0].meters.map((meter) => meter.label);
        assert.deepEqual(labels(failed), ['CPU']);
        assert.deepEqual(labels(host), ['CPU', 'DISK', 'BATT', 'TEMP']);
    });

    test('red outranks amber, and among reds a battery outranks a temperature and a disk', () => {
        const flag = vitals_flag(vitals(
            { name: 'local', disk: disk_of(95, 100), power: null, thermal: null },
            { name: 'box-2', disk: null, power: power({ status: 'discharging', ac: false, pct: 9 }), thermal: thermal(97) },
            { name: 'box-3', disk: null, power: power({ status: 'discharging', ac: true, pct: 70 }), thermal: null },
        ))!;
        assert.equal(flag.text, 'BATT 9% ↓ · BOX-2 +3');
        assert.equal(flag.bad, true);
        assert.deepEqual(
            flag.title.split(' · ').map((part) => part.split(',')[0]),
            ['BOX-2: battery 9%', 'BOX-2: CPU 97°C', 'LOCAL: disk 95/100 GB used (95%)', 'BOX-3: battery 70%'],
        );
    });

    test('an amber battery reads its direction', () => {
        assert.equal(vitals_flag(vitals({ name: 'box-2', disk: null, power: power({ pct: 19 }), thermal: null }))?.text, 'BATT 19% ↑ · BOX-2');
        assert.equal(vitals_flag(vitals({ name: 'box-2', disk: null, power: power({ status: 'discharging', ac: true, pct: 60 }), thermal: null }))?.bad, false);
    });

    test('a hot laptop alone', () => {
        assert.deepEqual(vitals_flag(vitals({ name: 'box-2', disk: null, power: null, thermal: thermal(88, 36) })), {
            text: 'TEMP 88°C · BOX-2', title: 'BOX-2: CPU 88°C, battery 36°C', bad: false,
        });
    });
});

describe('the day of history', () => {
    const series = (value: number | null) => Object.fromEntries(HISTORY_FIELDS.map((field) => [field, [null, value]]));

    test('a history document, its named devices, each series a list of numbers and gaps', () => {
        const parsed = parse_devices_history({
            version: 1, span_s: 86400, step_s: 600, end: 1.8e9,
            devices: [
                { name: 'box-2', local: false, series: series(25), power: { pct: 25, status: 'charging' }, thermal: { cpu_c: 81 } },
                { name: '', series: series(1) },
                'junk',
            ],
        })!;
        assert.equal(parsed.span_s, 86400);
        assert.deepEqual(parsed.devices.map((d) => d.name), ['box-2']);
        assert.deepEqual(parsed.devices[0].series.cpu, [null, 25]);
        assert.equal(parsed.devices[0].power?.pct, 25);
    });

    test('not a history document: null; a series too long, or not a list, is empty; a junk value is a gap', () => {
        assert.equal(parse_devices_history({ devices: [] }), null, 'no span is no document');
        assert.equal(parse_devices_history({ span_s: 1, step_s: 1 }), null);
        const parsed = parse_devices_history({
            span_s: 1, step_s: 1,
            devices: [{ name: 'x', series: { cpu: Array.from({ length: HISTORY_MAX_POINTS + 1 }, () => 1), ram: 'no', swap: [1, 'x', -1, Infinity] } }],
        })!;
        assert.deepEqual(parsed.devices[0].series.cpu, []);
        assert.deepEqual(parsed.devices[0].series.ram, []);
        assert.deepEqual(parsed.devices[0].series.swap, [1, null, null, null]);
        assert.deepEqual(parsed.devices[0].series.temp, []);
    });

    test('latest is the newest reading, past any trailing gap', () => {
        assert.equal(latest([1, 2, null, null]), 2);
        assert.equal(latest([null]), null);
        assert.equal(latest([]), null);
    });

    test('equal documents are one answer', () => {
        const doc = { span_s: 60, step_s: 5, devices: [] };
        assert.equal(history_signature(parse_devices_history(doc)), history_signature(parse_devices_history({ ...doc })));
        assert.equal(history_signature(null), '');
    });
});
