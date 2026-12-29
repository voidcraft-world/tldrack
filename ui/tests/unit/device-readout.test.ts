/**
 * The DEVICES head's icons: what each machine is and how it is, open (from the samples) and closed (from the last
 * slow check). The rows and the closed section's alarm: `rack-devices.test.ts`, `rack-vitals.test.ts`.
 */
import test, { describe } from 'node:test';
import assert from 'node:assert/strict';

import {
    device_icons,
    devices_signature,
    parse_devices,
    parse_vitals,
    vitals_icons,
    vitals_signature,
    type DeviceIcon,
} from '../../src/engine/terminal/device-readout.ts';
import { parse_devices_history, type DevicesHistory } from '../../src/engine/terminal/device-history.ts';
import { build_rack_payload } from '../../src/engine/terminal/rack-view.ts';

const GB = 1000 ** 3;
const DISK = { total: 500 * GB, free: 300 * GB, age_s: 5, error: null };
const LOW_DISK = { ...DISK, free: 20 * GB };
const BATTERY = { pct: 90, status: 'full', ac: true, watts: 0, pct_per_h: null, age_s: 5 };
const SAMPLE = { state: 'up', cores: 8, cpu_busy: 1, mem_used: 4 * GB, mem_total: 16 * GB, age_s: 1 };
const ASLEEP = { state: 'down', error: 'no route to host' };

const LAPTOP = { name: 'box-1', ...SAMPLE, disk: DISK, power: BATTERY };
const DESKTOP = { name: 'box-2', ...SAMPLE, disk: DISK, power: null };
const CLOUD = { name: 'rented', ...SAMPLE, disk: DISK, power: null, cloud: true };
const UNREAD = { name: 'box-3', state: 'connecting', disk: null, power: null, thermal: null };

const opened = (...devices: object[]) => parse_devices({ sample_s: 2, devices })!;
const closed = (...devices: object[]) => parse_vitals({ devices })!;
const read = (icons: DeviceIcon[]) => icons.map((icon) => `${icon.kind} ${icon.state}`);
/** A day of history in which `name` reported `battery`. */
function day_of(name: string, battery: (number | null)[]): DevicesHistory {
    return parse_devices_history({ span_s: 86400, step_s: 600, devices: [{ name, series: { battery }, power: null }] })!;
}

describe('open: kind and state from the samples', () => {
    test('a laptop, a machine with no battery, a cloud machine and one not read yet', () => {
        assert.deepEqual(read(device_icons(opened(LAPTOP, DESKTOP, CLOUD, UNREAD))), [
            'laptop up',
            'desktop up',
            'cloud up',
            'unknown connecting',
        ]);
    });

    test('three laptops are three laptops, and the one asleep is down', () => {
        const asleep = { ...LAPTOP, name: 'box-3', ...ASLEEP };
        const icons = device_icons(opened(LAPTOP, { ...LAPTOP, name: 'box-2' }, asleep));
        assert.deepEqual(read(icons), ['laptop up', 'laptop up', 'laptop down']);
        assert.equal(icons[2].title, 'BOX-3, laptop: offline');
    });

    test('asleep since the bridge started: the day of history says it is a laptop, and nothing else is guessed', () => {
        const asleep = { name: 'box-1', ...ASLEEP, disk: null, power: null };
        assert.deepEqual(read(device_icons(opened(asleep), day_of('box-1', [null, 71, null]))), ['laptop down']);
        assert.deepEqual(read(device_icons(opened(asleep), day_of('box-1', [null, null]))), ['unknown down']);
        assert.deepEqual(read(device_icons(opened(asleep), day_of('box-2', [71]))), ['unknown down']);
        assert.deepEqual(read(device_icons(opened(asleep))), ['unknown down']);
    });

    test('a low disk, a low battery or heat needs a look, and the title says which', () => {
        const [disk] = device_icons(opened({ ...DESKTOP, disk: LOW_DISK }));
        assert.equal(disk.state, 'attention');
        assert.match(disk.title, /^BOX-2, desktop: disk 480\/500 GB used \(96%\)/);
        const [battery] = device_icons(opened({ ...LAPTOP, power: { ...BATTERY, pct: 9, status: 'discharging', ac: false } }));
        assert.match(battery.title, /^BOX-1, laptop: battery 9%, on battery/);
        const [hot] = device_icons(opened({ ...LAPTOP, thermal: { cpu_c: 96, battery_c: null } }));
        assert.equal(`${hot.state} ${hot.title}`, 'attention BOX-1, laptop: CPU 96°C');
    });

    test('down outranks an old alarm, and a failed check raises none', () => {
        assert.deepEqual(read(device_icons(opened({ ...LAPTOP, ...ASLEEP, disk: LOW_DISK }))), ['laptop down']);
        assert.deepEqual(read(device_icons(opened({ ...LAPTOP, disk: { ...LOW_DISK, error: 'no route' } }))), ['laptop up']);
    });

    test('a sample gone stale is not up', () => {
        const [icon] = device_icons(opened({ ...LAPTOP, age_s: 60 }));
        assert.equal(`${icon.state} ${icon.title}`, 'connecting BOX-1, laptop: stale');
    });

    test('a kind that changes redraws', () => {
        assert.notEqual(devices_signature(opened(DESKTOP)), devices_signature(opened(CLOUD)));
    });

    test('only `cloud: true` is a cloud machine, open and closed', () => {
        const rows = [true, false, null, undefined, 'yes', 1, { state: 'live' }].map((cloud) => ({ ...DESKTOP, cloud }));
        const kinds = ['cloud', ...Array(6).fill('desktop')];
        assert.deepEqual(device_icons(opened(...rows)).map((icon) => icon.kind), kinds);
        assert.deepEqual(vitals_icons(closed(...rows)).map((icon) => icon.kind), kinds);
    });
});

describe('closed: kind and state from the last slow check', () => {
    const vitals = ({ name, disk, power, ...rest }: Record<string, unknown>) => ({ name, disk, power, cloud: rest.cloud, error: null });

    test('the same machines read the same', () => {
        assert.deepEqual(read(vitals_icons(closed(...[LAPTOP, DESKTOP, CLOUD, UNREAD].map(vitals)))), [
            'laptop up',
            'desktop up',
            'cloud up',
            'unknown connecting',
        ]);
    });

    test('a check with no answer is down, stays in its place and keeps its kind', () => {
        const asleep = { ...vitals(LAPTOP), error: 'no route' };
        const icons = vitals_icons(closed(asleep, vitals(DESKTOP)));
        assert.deepEqual(read(icons), ['laptop down', 'desktop up']);
        assert.equal(icons[0].title, 'BOX-1, laptop: no answer at its last check');
        assert.equal(vitals_icons(closed(vitals(UNREAD)))[0].title, 'BOX-3: not checked yet');
        const never = { name: 'box-1', disk: null, power: null, error: 'no route' };
        assert.deepEqual(read(vitals_icons(closed(never), day_of('box-1', [71]))), ['laptop down']);
    });

    test('a machine that stops answering is a change, with no alarm either side of it', () => {
        assert.notEqual(vitals_signature(closed(vitals(LAPTOP))), vitals_signature(closed({ ...vitals(LAPTOP), error: 'no route' })));
    });
});

describe('the payload', () => {
    const BASE = { rows: [], focused: null, reachable: true, max_sessions: 8 };
    const down = closed({ name: 'box-1', disk: DISK, power: BATTERY, error: 'no route' });

    test('open reads the samples; closed reads the slow check, or the last rows until it answers', () => {
        const devices = opened(LAPTOP);
        const icons = (input: object) => read(build_rack_payload({ ...BASE, ...input }).device_icons!);
        assert.deepEqual(icons({ devices, devices_open: true, devices_vitals: down }), ['laptop up']);
        assert.deepEqual(icons({ devices, devices_open: false, devices_vitals: down }), ['laptop down']);
        assert.deepEqual(icons({ devices, devices_open: false }), ['laptop up']);
    });

    test('a page loaded with the section closed has its icons from the slow check, and none before it', () => {
        const input = { ...BASE, devices_mounted: true, devices_open: false };
        assert.deepEqual(read(build_rack_payload({ ...input, devices_vitals: down }).device_icons!), ['laptop down']);
        assert.deepEqual(build_rack_payload(input).device_icons, []);
        assert.equal('device_icons' in build_rack_payload(BASE), false, 'no plugin, no icons');
    });
});
