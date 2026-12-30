/**
 * The DEVICES head's icons: what each machine is and how it is, open (from the samples) and closed (from the last
 * slow check), what a folded row says, and a rented machine's line, START and STOP. The rest of the rows and the closed section's alarm: `rack-devices.test.ts`,
 * `rack-vitals.test.ts`.
 */
import test, { describe } from 'node:test';
import assert from 'node:assert/strict';

import {
    device_icons,
    device_rows,
    devices_signature,
    parse_devices,
    parse_vitals,
    vitals_icons,
    vitals_signature,
    type DeviceIcon,
} from '../../src/engine/terminal/device-readout.ts';
import { parse_devices_history, type DevicesHistory } from '../../src/engine/terminal/device-history.ts';
import { office_machines } from '../../src/engine/terminal/office-board.ts';
import { handle_cloud_action, press_cloud } from '../../src/agent-rack/devices-client.ts';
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

describe('a folded row, and what opening it adds', () => {
    const job = (key: string, state: string, cores: number) => ({ key, label: key.toUpperCase(), state, procs: 2, cores, rss: GB, age_s: 60, groups: [] });
    const host = (rows: object[], error?: string) => ({ name: 'box-1', ...SAMPLE, jobs: { window_s: 10, rows, ...(error ? { error } : {}) } });
    const slot = { slot: 'gpu', unit: 'gb', capacity: 22, used: 0, waiting: 0, holders: [] };
    const lease = (over: object = {}) => ({
        v: 1, window: { start: '03:00', end: '07:00', open: false }, live: [], unreadable: 0, slots: [{ ...slot, ...over }],
    });
    const row = (device: object) => device_rows(opened(device))[0];
    const said = (device: object) => {
        const { folded } = row(device);
        return folded && [folded.busiest?.text ?? null, ...folded.marks.map((mark) => mark.label)];
    };

    test('busy: the job with the most cores, whatever its place, and never the unclaimed rest or a paused one', () => {
        const busy = host([job('other', 'running', 7), job('small', 'running', 1), job('train', 'running', 5), job('bench', 'held', 0)]);
        assert.deepEqual(said(busy), ['TRAIN']);
        assert.match(row(busy).folded!.busiest!.title, /^TRAIN: running: .* 5\.0 cores/);
        assert.deepEqual(said(host([job('bench', 'held', 0)])), [null]);
    });

    test('idle: nothing is said, and it still opens to its processes', () => {
        const idle = row(host([job('sync', 'idle', 0)]));
        assert.deepEqual(idle.folded, { busiest: null, marks: [] });
        assert.equal(idle.jobs?.rows.length, 1);
        assert.match(idle.jobs!.title, /Live processes grouped by task; queued work is not shown\.$/);
    });

    test('a jobs readout that failed is marked, and one with a sample beside its error is not', () => {
        const failed = host([], 'the connection stalled');
        assert.deepEqual(said(failed), [null, 'PROCESSES']);
        assert.match(row(failed).folded!.marks[0].title, /the connection stalled/);
        assert.deepEqual(said(host([job('train', 'running', 5)], 'the connection stalled')), ['TRAIN']);
    });

    test('this machine: memory rows open, the cause that took over is named, a lease and a gate that need a look are marked', () => {
        const session_memory = { sessions: [{ session: 'a', rss: GB, procs: 3 }], more: 0, orphans: { rss: 0, procs: 0 } };
        const local = { ...LAPTOP, name: 'local', local: true, session_memory };
        assert.deepEqual(said(local), [null]);
        assert.equal(row(local).memory?.rows.length, 1);
        const cpu_causes = { window_s: 60, unseen: 0, causes: [{ cause: 'browsers', cores: 4.1, sessions: [], more: 0 }] };
        const full = lease({ used: 22, waiting: 1 });
        assert.deepEqual(said({ ...local, cpu_causes, lease: full, test_gate: { error: 'no such flag' } }), ['BROWSERS 4.1', 'LEASE', 'TESTS']);
        assert.deepEqual(said({ ...local, lease: lease(), test_gate: { files: 4, ran: 4 } }), [null]);
    });

    test('a device with nothing past its meters, or one that is down, has nothing to open', () => {
        assert.equal(said(LAPTOP), null);
        assert.equal(said({ ...host([job('train', 'running', 5)]), ...ASLEEP }), null);
    });
});

describe('a rented machine', () => {
    const NOW = Date.parse('2026-01-02T04:00:00Z');
    const before = (seconds: number) => new Date(NOW - seconds * 1000).toISOString();
    const OFF = {
        name: 'rented', provider: 'example', state: 'off', type: 'large', region: 'north', ssh: null,
        started_at: null, ends_at: null, reclaim_at: null, usd_per_h: null, usd_spent: null,
    };
    const LIVE = { ...OFF, state: 'live', ssh: 'rented', started_at: before(42 * 60), usd_per_h: 0.61, usd_spent: 0.43 };
    const list = (machines: object[], over: object = {}) => ({
        machines, usd_limit: 5, usd_total: 1.1, can_start: true, why_not: null, age_s: 4, error: null, action: null, ...over,
    });
    const body = (cloud: object, ...devices: object[]) => parse_devices({ sample_s: 2, devices: [LAPTOP, ...devices], cloud })!;
    const rented = (cloud: object, ...devices: object[]) => device_rows(body(cloud, ...devices), undefined, NOW).slice(1);
    const line = (machine: object, over: object = {}) => rented(list([machine], over))[0].cloud!;
    const pressed = (verb: string, state: string, over: object = {}) => ({ action: { verb, state, age_s: 72, error: null, ...over } });

    test('the line in every state', () => {
        const said = (machine: object, over?: object) => line(machine, over).text;
        assert.equal(said(OFF), 'OFF · $1.10 of $5');
        assert.equal(said({ ...LIVE, state: 'launching', started_at: before(72) }), 'LAUNCHING 1m 12s · $0.61/h · $1.10 of $5');
        assert.equal(said({ ...LIVE, state: 'launching', started_at: null }), 'LAUNCHING · $0.61/h · $1.10 of $5');
        assert.equal(said(LIVE), 'LIVE 42m · $0.61/h · $1.10 of $5');
        assert.equal(said({ ...LIVE, started_at: before(100 * 60) }), 'LIVE 1h 40m · $0.61/h · $1.10 of $5');
        assert.equal(said({ ...LIVE, state: 'reclaiming', reclaim_at: before(-102) }), 'RECLAIMING in 1m 42s · $0.61/h · $1.10 of $5');
        assert.equal(said({ ...LIVE, state: 'reclaiming', reclaim_at: before(1) }), 'RECLAIMING now · $0.61/h · $1.10 of $5');
        assert.equal(said({ ...LIVE, state: 'reclaiming' }), 'RECLAIMING · $0.61/h · $1.10 of $5');
        assert.equal(said({ ...LIVE, state: 'stopping' }), 'STOPPING · $0.61/h · $1.10 of $5');
        assert.equal(said({ ...LIVE, state: 'failed' }), 'FAILED · $0.61/h · $1.10 of $5');
        assert.equal(said({ ...LIVE, state: 'a newer word' }), 'FAILED · $0.61/h · $1.10 of $5');
    });

    test('a missing price, spend or limit is said, never left out', () => {
        assert.equal(line({ ...LIVE, usd_per_h: null }).text, 'LIVE 42m · $—/h · $1.10 of $5');
        assert.equal(line(LIVE, { usd_total: null }).text, 'LIVE 42m · $0.61/h · $— of $5');
        assert.equal(line(LIVE, { usd_limit: null }).text, 'LIVE 42m · $0.61/h · $1.10 spent');
        assert.equal(line({ ...LIVE, usd_per_h: 0.004 }).text, 'LIVE 42m · <$0.01/h · $1.10 of $5');
    });

    test('at the limit the line is amber, the icon wants a look, and START is off though the tool allows it', () => {
        const spent = { usd_total: 5 };
        assert.deepEqual([line(LIVE).warn, line(LIVE, spent).warn, line(LIVE, spent).text], [false, true, 'LIVE 42m · $0.61/h · $5 of $5']);
        assert.equal(device_icons(body(list([LIVE], spent)))[1].state, 'attention');
        assert.equal(line(OFF, spent).button?.blocked, 'the limit of $5 is spent');
        assert.equal(line(LIVE, spent).button?.blocked, null, 'it can always be stopped');
    });

    test('an armed START names the most it can cost: what is left of the limit', () => {
        const armed = (over: object) => line(OFF, over).button!.armed;
        assert.equal(armed({}), 'START: UP TO $3.90?');
        assert.equal(armed({ usd_total: 1.101 }), 'START: UP TO $3.90?');
        assert.equal(armed({ usd_total: 0 }), 'START: UP TO $5?');
        assert.equal(armed({ usd_total: null }), 'START: LIMIT NOT KNOWN?');
        assert.equal(armed({ usd_limit: null }), 'START: LIMIT NOT KNOWN?');
        assert.equal(line(LIVE).button!.armed, 'STOP?');
    });

    test('START that is not allowed is off, with the reason under the line', () => {
        const refused = line(OFF, { can_start: false, why_not: 'not signed in' });
        assert.equal(refused.button?.blocked, 'not signed in');
        assert.deepEqual(refused.note, { text: 'not signed in', warn: false });
        assert.equal(line(OFF, { can_start: false }).button?.blocked, 'your list command allows no start');
        assert.deepEqual([line(OFF).button?.blocked, line(OFF).note], [null, null]);
        assert.equal(line(LIVE, { can_start: false, why_not: 'one is running' }).note, null, 'said of START, not of a machine that is up');
    });

    test('a press shows before `list` says so, and nothing can be pressed while it runs', () => {
        const starting = line(OFF, pressed('start', 'running'));
        assert.deepEqual([starting.state, starting.text], ['launching', 'LAUNCHING 1m 12s · $—/h · $1.10 of $5']);
        assert.deepEqual([starting.button?.verb, starting.button?.blocked], ['stop', 'start is still running']);
        const stopping = line(LIVE, pressed('stop', 'running'));
        assert.deepEqual([stopping.state, stopping.button?.blocked], ['stopping', 'stop is still running']);
        assert.equal(line(OFF, pressed('stop', 'running')).button?.blocked, 'stop is still running');
    });

    test('a press that failed says why, until the machine is no longer where it left it', () => {
        const failed = (verb: string) => pressed(verb, 'failed', { error: 'no capacity' });
        assert.deepEqual(line(OFF, failed('start')).note, { text: 'START failed 1m ago: no capacity', warn: true });
        assert.deepEqual(line(LIVE, failed('stop')).note, { text: 'STOP failed 1m ago: no capacity', warn: true });
        assert.equal(line(LIVE, failed('start')).note, null);
        assert.equal(line(OFF, failed('stop')).note, null);
        assert.equal(line(OFF, pressed('start', 'done')).note, null);
    });

    test('after a start that failed, whatever is left up can be stopped', () => {
        for (const state of ['launching', 'live', 'failed']) {
            const { button } = line({ ...LIVE, state }, { ...pressed('start', 'failed', { error: 'no capacity' }), can_start: false });
            assert.deepEqual([button?.verb, button?.blocked], ['stop', null], state);
        }
    });

    test('a refused press is said on its row, over an older failure, until the machine moves on', () => {
        const refused = { verb: 'start' as const, text: 'START refused: stop is still running' };
        const note = (machine: object, over: object = {}) =>
            device_rows({ ...body(list([machine], over)), cloud_refused: refused }, undefined, NOW)[1].cloud?.note;
        assert.deepEqual(note(OFF, pressed('start', 'failed', { error: 'no capacity' })), { text: refused.text, warn: true });
        assert.equal(note(LIVE), null);
    });

    test('a failed read keeps the machine, and says how old it is and why', () => {
        const old = line(LIVE, { age_s: 190, error: 'no answer in 60 s', can_start: false });
        assert.deepEqual([old.text, old.warn], ['LIVE 42m · $0.61/h · $1.10 of $5 · read 3m ago', true]);
        assert.match(old.title, /the newest read failed: no answer in 60 s/);
        assert.equal(old.button?.blocked, null, 'STOP still works');
    });

    test('`list` that names no machine, or has not answered, still has its one row', () => {
        const [none] = rented(list([]));
        assert.deepEqual([none.label, none.cloud?.text, none.cloud?.button?.verb], ['CLOUD', 'OFF · $1.10 of $5', 'start']);
        const unread = { usd_limit: null, usd_total: null, can_start: false, age_s: null };
        const [waiting] = rented(list([], unread));
        assert.deepEqual([waiting.cloud?.text, waiting.cloud?.button?.blocked], ['NOT READ YET', 'not read yet']);
        const [broken] = rented(list([], { ...unread, error: 'no such file', why_not: 'no such file' }));
        assert.deepEqual([broken.cloud?.text, broken.cloud?.note?.text], ['NOT READ', 'no such file']);
    });

    test('from a fake list the row goes off, launching, live, reclaiming, off, in one place, and the icon follows', () => {
        const run: [cloud: object, state: string, icon: string, ...samples: object[]][] = [
            [list([OFF]), 'off', 'off'],
            [list([{ ...LIVE, state: 'launching', ssh: null }]), 'launching', 'connecting'],
            [list([LIVE]), 'live', 'connecting', { name: 'rented', state: 'connecting', cloud: true }],
            [list([LIVE]), 'live', 'up', CLOUD],
            [list([{ ...LIVE, state: 'reclaiming', reclaim_at: before(-90) }]), 'reclaiming', 'attention', CLOUD],
            [list([OFF]), 'off', 'off'],
        ];
        const signatures = run.map(([cloud, state, icon, ...samples]) => {
            const rows = rented(cloud, ...samples);
            assert.deepEqual(rows.map((row) => [row.key, row.cloud?.state]), [['rented', state]]);
            const icons = device_icons(body(cloud, ...samples));
            assert.deepEqual(read(icons), ['laptop up', `cloud ${icon}`]);
            assert.equal(icons[1].key, rows[0].key);
            return devices_signature(body(cloud, ...samples));
        });
        for (let i = 1; i < signatures.length; i += 1) assert.notEqual(signatures[i], signatures[i - 1], 'each step redraws');
        assert.equal(rented(list([LIVE]), CLOUD)[0].meters.length, 2, 'up, it has a device\'s meters');
        assert.equal(rented(list([OFF]))[0].meters.length, 0);
    });

    test('closed, the icon follows too, and its words hold no time', () => {
        const icon = (machine: object, over?: object, ...devices: object[]) => vitals_icons(parse_vitals({ devices, cloud: list([machine], over) })!)[0];
        assert.deepEqual(icon(OFF), { key: 'rented', kind: 'cloud', state: 'off', title: 'RENTED, cloud machine: off, $1.10 of $5' });
        assert.equal(icon({ ...LIVE, state: 'reclaiming', reclaim_at: before(-90) }).title, 'RENTED, cloud machine: reclaiming, $0.61/h, $1.10 of $5');
        const down = icon(LIVE, {}, { name: 'rented', cloud: true, disk: DISK, error: 'no route' });
        assert.deepEqual([down.state, down.title], ['down', 'RENTED, cloud machine: live, $0.61/h, $1.10 of $5, no answer at its last check']);
        assert.equal(icon(LIVE).state, 'up', 'up, and nothing samples it');
    });

    test('two that share a name are two rows with one START or STOP, and a host of that name keeps its own', () => {
        const twins = rented(list([LIVE, LIVE, OFF, OFF]), CLOUD);
        assert.deepEqual(twins.map((row) => row.key), ['rented', 'rented 2', 'rented 3', 'rented 4']);
        assert.deepEqual(twins.map((row) => row.cloud?.button?.verb ?? null), ['stop', null, 'start', null]);
        assert.deepEqual(twins.map((row) => row.unsampled ?? false), [false, true, true, true]);
        const own = rented(list([LIVE]), { ...DESKTOP, name: 'rented' });
        assert.deepEqual(own.map((row) => [row.key, row.cloud?.state ?? null]), [['rented', null], ['rented 2', 'live']]);
    });

    test('no `cloud`, or one this page cannot read, adds no row', () => {
        for (const cloud of [undefined, null, true, { machines: 'none' }]) {
            assert.equal(device_rows(parse_devices({ sample_s: 2, devices: [LAPTOP], cloud })!).length, 1);
        }
    });

    test('one that is off is no machine on the office bench', () => {
        const rows = device_rows(body(list([OFF])));
        assert.deepEqual(office_machines(rows).map((machine) => machine.label), ['BOX-1']);
        assert.equal(office_machines(device_rows(body(list([LIVE]), CLOUD))).length, 2);
    });
});

describe('START and STOP', () => {
    const SECRET = 'a'.repeat(64);
    /** A bridge of its own per test: the secret is kept per bridge. */
    function bridge(name: string, ...answers: (Response | Error)[]) {
        const sent: { path: string; method: string; body: unknown; secret: string | null }[] = [];
        const fetch_impl = (async (input: RequestInfo | URL, init?: RequestInit) => {
            const path = new URL(String(input)).pathname;
            if (path === '/decision-secret') return Response.json({ secret: SECRET });
            sent.push({ path, method: init!.method!, body: init!.body, secret: new Headers(init!.headers).get('X-VC-Decision-Secret') });
            const answer = answers.shift()!;
            if (answer instanceof Error) throw answer;
            return answer;
        }) as typeof fetch;
        return { sent, fetch_impl, base_url: (path: string) => `http://${name}.test${path}` };
    }

    test('a press is one POST with the secret and no argument', async () => {
        const { sent, fetch_impl, base_url } = bridge('ok', Response.json({ ok: true, verb: 'start' }, { status: 202 }));
        assert.equal(await press_cloud(base_url, 'start', fetch_impl), null);
        assert.deepEqual(sent, [{ path: '/plugin/devices/cloud/start', method: 'POST', body: '{}', secret: SECRET }]);
    });

    test('a refusal is said in the bridge\'s words, and no answer is never sent again', async () => {
        const busy = bridge('busy', Response.json({ ok: false, error: 'start is still running' }, { status: 409 }));
        assert.equal(await press_cloud(busy.base_url, 'stop', busy.fetch_impl), 'STOP refused: start is still running');
        const gone = bridge('gone', new Error('timeout'));
        assert.match((await press_cloud(gone.base_url, 'start', gone.fetch_impl))!, /did not answer, so it may be running/);
        assert.equal(gone.sent.length, 1);
    });

    test('the action takes a verb and nothing else, and reads the section again', async () => {
        const { sent, fetch_impl, base_url } = bridge('act', Response.json({ ok: false, error: 'no' }, { status: 409 }));
        const shown: unknown[] = [];
        const refreshed = new Promise<void>((resolve) => {
            const deps = { base_url, fetch_impl, show_refusal: (refusal: unknown) => shown.push(refusal), refresh_devices: resolve };
            assert.equal(handle_cloud_action('devices', 'start', deps), false);
            for (const value of [undefined, 'restart', '{"verb":"start"}']) assert.equal(handle_cloud_action('cloud', value, deps), true);
            assert.equal(sent.length, 0);
            assert.equal(handle_cloud_action('cloud', 'stop', deps), true);
        });
        await refreshed;
        assert.deepEqual([sent.map((one) => one.path), shown], [['/plugin/devices/cloud/stop'], [null, { verb: 'stop', text: 'STOP refused: no' }]]);
    });
});
