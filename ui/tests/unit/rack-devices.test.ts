import test, { describe } from 'node:test';
import assert from 'node:assert/strict';

import {
    DEVICE_WARN_PCT,
    CAUSE_FOLDED_PCT,
    DISK_AGED_S,
    DISK_BAD_FREE_PCT,
    DISK_SHOWN_FREE_PCT,
    SWAP_SHOWN_RATE,
    SWAP_WARN_RATE,
    device_rows,
    devices_signature,
    vitals_flag,
    vitals_signature,
    parse_devices,
    parse_vitals,
    span_text,
    type CpuCauses,
    type DeviceDisk,
    type DeviceSample,
    type DevicesState,
    type VitalsState,
    type HostJob,
} from '../../src/engine/terminal/device-readout.ts';
import { build_rack_payload } from '../../src/engine/terminal/rack-view.ts';
import {
    DEVICES_VITALS_POLL_MS,
    create_devices_vitals_poller,
    create_devices_poller,
    read_devices_open,
    write_devices_open,
} from '../../src/agent-rack/devices-client.ts';
import { host_label, LOCAL_HOST } from '../../src/engine/terminal/local-host.ts';

const GIB = 1024 ** 3;
/** A disk's unit is decimal: `device-readout.ts` says why. */
const DISK_GB = 1000 ** 3;

/** A disk `used_gb` full of `total_gb`, read `age_s` seconds ago. */
function disk(used_gb: number, total_gb: number, age_s: number | null = 1): DeviceDisk {
    return { total: total_gb * DISK_GB, free: (total_gb - used_gb) * DISK_GB, age_s };
}

function device(overrides: Partial<DeviceSample> = {}): DeviceSample {
    return {
        name: 'local',
        local: true,
        state: 'up',
        os: 'Darwin arm64',
        cores: 10,
        cpu_busy: 2.2,
        mem_used: 21.4 * GIB,
        mem_total: 32 * GIB,
        swap_used: null,
        swap_total: null,
        swap_rate: null,
        gpu_pct: null,
        gpu_mem_used: null,
        gpu_mem_total: null,
        age_s: 0.8,
        error: null,
        session_memory: null,
        jobs: null,
        lease: null,
        test_gate: null,
        disk: null,
        power: null,
        thermal: null,
        ...overrides,
    };
}

function state(...devices: DeviceSample[]): DevicesState {
    return { sample_s: 2, devices };
}

describe('parse_devices', () => {
    test('anything that is not a devices document is "no plugin"', () => {
        assert.equal(parse_devices(null), null);
        assert.equal(parse_devices({ ok: false, error: 'unknown plugin: devices' }), null);
        assert.equal(parse_devices('nope'), null);
    });

    test('keeps good rows, drops nameless ones, and reads junk numbers as unknown', () => {
        const parsed = parse_devices({
            version: 1,
            sample_s: 2,
            devices: [
                { name: 'local', local: true, state: 'up', cores: 10, cpu_busy: 2.2, mem_used: 5, mem_total: 10, age_s: 1 },
                { name: '', state: 'up' },
                { name: 'box-2', state: 'weird', cores: 'eight', cpu_busy: -1, mem_total: Number.NaN },
            ],
        });
        assert.ok(parsed);
        assert.equal(parsed.devices.length, 2);
        const [local, remote] = parsed.devices;
        assert.equal(local.local, true);
        assert.equal(local.cpu_busy, 2.2);
        assert.equal(remote.state, 'down');
        assert.equal(remote.cores, null);
        assert.equal(remote.cpu_busy, null);
        assert.equal(remote.mem_total, null);
    });
});

describe('device_rows', () => {
    test('raw numbers and their share', () => {
        const [row] = device_rows(state(device()));
        assert.equal(row.label, 'LOCAL');
        assert.equal(row.tone, 'ok');
        assert.equal(row.status, null);
        assert.deepEqual(
            row.meters.map((m) => [m.label, m.text, m.pct]),
            [
                ['CPU', '2.2/10', 22],
                ['RAM', '21.4/32 GB', 67],
            ],
        );
        assert.match(row.title, /LOCAL · Darwin arm64 · 2\.2\/10 cores busy \(22%\) · 21\.4\/32 GB memory used \(67%\)/);
    });

    test('a total keeps its decimal only when it has one', () => {
        const [row] = device_rows(state(device({ mem_used: 2.6 * GIB, mem_total: 15.5 * GIB })));
        assert.equal(row.meters[1].text, '2.6/15.5 GB');
    });

    test('a host label is the shared rule', () => {
        const [, remote] = device_rows(state(device(), device({ name: 'box-2', local: false })));
        assert.equal(remote.label, host_label('box-2'));
        assert.equal(host_label(LOCAL_HOST), 'LOCAL');
    });

    test(`a meter warns at ${DEVICE_WARN_PCT}%`, () => {
        const [row] = device_rows(state(device({ cpu_busy: 8.5, mem_used: 20 * GIB })));
        assert.equal(row.meters[0].pct, 85);
        assert.equal(row.meters[0].warn, true);
        assert.equal(row.meters[1].warn, false);
    });

    test('the first sample has no CPU yet: a dash, never a 0', () => {
        const [row] = device_rows(state(device({ cpu_busy: null })));
        assert.equal(row.meters[0].text, '—/10');
        assert.equal(row.meters[0].pct, null);
    });

    test('a host that is down says OFFLINE and shows no numbers', () => {
        const [, remote] = device_rows(
            state(device(), device({ name: 'box-2', state: 'down', error: 'ssh: connect timed out' })),
        );
        assert.equal(remote.tone, 'bad');
        assert.equal(remote.status, 'OFFLINE');
        assert.deepEqual(remote.meters, []);
        assert.match(remote.title, /offline · ssh: connect timed out/);
    });

    test('connecting with nothing yet reads CONNECTING; with old numbers it dims them', () => {
        const fresh = device_rows(state(device({ state: 'connecting', cores: null, cpu_busy: null, mem_total: null, mem_used: null })));
        assert.equal(fresh[0].status, 'CONNECTING');
        assert.equal(fresh[0].tone, 'wait');
        const reconnecting = device_rows(state(device({ state: 'connecting' })));
        assert.equal(reconnecting[0].status, null);
        assert.equal(reconnecting[0].tone, 'wait');
        assert.equal(reconnecting[0].meters.length, 2);
    });

    test('a sample three intervals old is STALE', () => {
        assert.equal(device_rows(state(device({ age_s: 6 })))[0].status, null);
        assert.equal(device_rows(state(device({ age_s: 6.1 })))[0].status, 'STALE');
    });
});

describe('the second readout on a row', () => {
    const sides = (sample: DeviceSample) => device_rows(state(sample))[0].meters.map((meter) => meter.side);

    test('a device that reports neither keeps its two plain rows', () => {
        assert.deepEqual(sides(device()), [undefined, undefined]);
    });

    test('the GPU rides the CPU row and swap the RAM row: still two rows', () => {
        const row = device_rows(state(device({ gpu_pct: 38.4, gpu_mem_used: 9.9 * GIB, swap_used: 2.5 * GIB, swap_total: 4 * GIB, swap_rate: 0 })))[0];
        assert.deepEqual(row.meters.map((meter) => [meter.label, meter.side?.label, meter.side?.text, meter.side?.warn]), [
            ['CPU', 'GPU', '38%', false],
            ['RAM', 'SWAP', '2.5 GB', false],
        ]);
        assert.match(row.title, /GPU 38% busy, 9\.9 GB of memory in use/);
        assert.match(row.title, /2\.5 GB of 4 GB swap used/);
    });

    test('a GPU with memory of its own says how full it is', () => {
        const [gpu] = sides(device({ gpu_pct: 97, gpu_mem_used: 20 * GIB, gpu_mem_total: 24 * GIB }));
        assert.equal(gpu?.warn, true);
        assert.equal(gpu?.title, 'GPU 97% busy, 20.0/24 GB of its memory in use');
    });

    test('swap that is moving says how fast, and turns amber once the machine is paging', () => {
        const swap = (swap_rate: number | null) => sides(device({ swap_used: 24.1 * GIB, swap_total: 25 * GIB, swap_rate }))[1];
        assert.equal(swap(null)?.text, '24.1 GB');
        assert.equal(swap(SWAP_SHOWN_RATE - 1)?.text, '24.1 GB');
        assert.deepEqual([swap(8 * 1024 ** 2)?.text, swap(8 * 1024 ** 2)?.warn], ['24.1 GB · 8 MB/s', false]);
        const paging = swap(SWAP_WARN_RATE + 397 * 1024 ** 2);
        assert.deepEqual([paging?.text, paging?.warn], ['24.1 GB · 429 MB/s', true]);
        assert.match(paging?.title ?? '', /short of memory and is paging/);
    });

    test('no swap configured, or none allocated yet, draws nothing', () => {
        assert.equal(sides(device({ swap_used: 0, swap_total: 0 }))[1], undefined);
        assert.equal(sides(device({ swap_used: null, swap_total: 4 * GIB }))[1], undefined);
    });

    test('a bridge one release behind sends neither: read as unknown, never as zero', () => {
        const parsed = parse_devices({ devices: [{ name: 'local', local: true, state: 'up', cores: 10, mem_used: GIB, mem_total: 2 * GIB }] });
        assert.deepEqual([parsed?.devices[0].gpu_pct, parsed?.devices[0].swap_used, parsed?.devices[0].swap_rate], [null, null, null]);
        assert.deepEqual(device_rows(parsed!)[0].meters.map((meter) => meter.side), [undefined, undefined]);
    });
});

describe('host jobs', () => {
    const train: HostJob = {
        key: 'train', label: 'TRAIN', state: 'running', procs: 7, cores: 6.04, rss: 2.1 * GIB, age_s: 2700,
        groups: [
            { name: 'train-worker', count: 6, state: 'running', cores: 6, rss: 2 * GIB },
            { name: 'train-lead', count: 1, state: 'idle', cores: 0.04, rss: 139 * 1024 ** 2 },
        ],
        groups_more: 0,
    };
    const bench: HostJob = {
        key: 'bench', label: 'BENCH', state: 'held', procs: 4, cores: 0, rss: 1.4 * GIB, age_s: 260_000,
        groups: [{ name: 'bench-lane', count: 3, state: 'held', cores: 0, rss: 1.2 * GIB }], groups_more: 2,
    };
    const sync: HostJob = { ...train, key: 'sync', label: 'DOCS SYNC', state: 'idle', cores: 0, groups: [], groups_more: 0 };
    const other: HostJob = { ...sync, key: 'other', label: 'OTHER', cores: 0.1, age_s: null };
    const host = (overrides: Partial<DeviceSample> = {}) =>
        device({ name: 'box-2', local: false, jobs: { window_s: 10, rows: [train, bench, sync, other] }, ...overrides });

    test('parsed from the plugin, junk rows and junk numbers dropped', () => {
        const parsed = parse_devices({ sample_s: 2, devices: [{ name: 'h', state: 'up', jobs: { window_s: 10, rows: [
            { key: 'train', label: 'TRAIN', state: 'running', cores: 6, rss: 5, procs: 7, age_s: 9,
              groups: [{ name: 'train-worker', count: 6, state: 'bogus', cores: 'x' }, { nope: 1 }], groups_more: 0 },
            { label: 'no key' },
        ] } }, { name: 'local', state: 'up' }] });
        const [h, local] = parsed?.devices ?? [];
        assert.equal(h.jobs?.rows.length, 1);
        assert.deepEqual(h.jobs?.rows[0].groups, [{ name: 'train-worker', count: 6, state: 'idle', cores: 0, rss: 0 }]);
        assert.equal(local.jobs, null);
    });

    test('the closed line names the busy jobs; rows spell out activity and CPU units', () => {
        const jobs = device_rows(state(host()))[0].jobs;
        assert.ok(jobs);
        assert.equal(jobs.summary, 'RUNNING TRAIN · PAUSED BENCH');
        assert.deepEqual(jobs.rows.map((row) => [row.key, row.tone, row.text]), [
            ['box-2/train', 'run', '6.0 cores · 2.1 GB'],
            ['box-2/bench', 'held', '0.0 cores · 1.4 GB'],
            ['box-2/sync', 'idle', '0.0 cores · 2.1 GB'],
            ['box-2/other', 'other', '0.1 cores · 2.1 GB'],
        ]);
        assert.deepEqual(jobs.rows.map((row) => row.status), ['RUNNING', 'PAUSED', 'IDLE', '']);
        assert.match(jobs.rows[1].title, /^BENCH: paused: its worker processes are suspended .* 4 processes, up 3d$/);
        assert.deepEqual(jobs.rows[1].groups.map((g) => [g.name, g.held]), [['3× bench-lane', true], ['+2 more', false]]);
        assert.equal(jobs.rows[0].groups[0].name, '6× train-worker');
    });

    test('idle processes and an empty sample are distinct; a down host and a device without jobs grow none', () => {
        assert.equal(device_rows(state(host({ jobs: { window_s: 10, rows: [sync, other] } })))[0].jobs?.summary, 'no active tasks');
        assert.equal(device_rows(state(host({ jobs: { window_s: 10, rows: [] } })))[0].jobs?.summary, 'no processes reported');
        assert.equal(device_rows(state(host({ state: 'down' })))[0].jobs, undefined);
        assert.equal(device_rows(state(device()))[0].jobs, undefined);
    });

    test('a failed read says so until a sample replaces it; a sample beside a stale error wins', () => {
        const error = 'no answer from `ssh box2` in 30 s: the connection stalled';
        const parsed = parse_devices({ sample_s: 2, devices: [{ name: 'h', state: 'up', jobs: { window_s: null, rows: [], error, age_s: null } }] });
        assert.equal(parsed?.devices[0].jobs?.error, error);
        const jobs = device_rows(state(host({ jobs: { window_s: null, rows: [], error } })))[0].jobs;
        assert.deepEqual(jobs && [jobs.summary, jobs.failed, jobs.rows.length], ['unreadable', true, 0]);
        assert.match(jobs?.title ?? '', /^Could not read what this host runs: no answer .* stalled\. Retrying\.$/);
        const fresh = device_rows(state(host({ jobs: { window_s: 10, rows: [sync, other], error } })))[0].jobs;
        assert.deepEqual(fresh && [fresh.summary, fresh.failed], ['no active tasks', undefined]);
    });

    test('a job ageing by a sample is not a visible change', () => {
        const later = host({ jobs: { window_s: 10, rows: [{ ...train, age_s: 2710 }, bench, sync, other] } });
        assert.equal(devices_signature(state(host())), devices_signature(state(later)));
    });

    test('span_text cuts where the tray does', () => {
        assert.deepEqual([45, 89, 2700, 5340, 7200, 126_000, 260_000].map(span_text), ['45s', '89s', '45m', '1h', '2h', '35h', '3d']);
    });
});

describe("a machine's resource lease", () => {
    const status = (slots: object[] = [], extra: object = {}) => ({
        v: 1, window: { start: '03:00', end: '07:00', open: false }, live: [], unreadable: 0, ...extra,
        slots: [
            { slot: 'gpu', unit: 'gb', capacity: 22, used: 0, waiting: 0, holders: [] },
            { slot: 'subscription_claude', unit: 'holder', capacity: 1, used: 0, waiting: 0, holders: [] },
            { slot: 'cpu', unit: 'core', capacity: 6, used: 0, waiting: 0, holders: [] },
        ].map((slot) => ({ ...slot, ...slots.find((s) => (s as { slot: string }).slot === slot.slot) })),
    });
    const holder = (name: string, units: number, extra: object = {}) => ({
        holder: name, kind: 'mps', units, models: [], scheduled: true, holds: true, legacy: false, age_s: 120, ...extra,
    });
    const lease_of = (raw: unknown) => device_rows(parse_devices({ sample_s: 2, devices: [{ name: 'local', local: true, state: 'up', cores: 10, lease: raw }] })!)[0].lease;

    test('names each held slot with its holders, and says free when nothing holds one', () => {
        assert.equal(lease_of(status())?.summary, 'free');
        const busy = lease_of(status([
            { slot: 'gpu', used: 17.2, holders: [holder('laya-lab golden', 3.2), holder('nightly-report', 14, { kind: 'ollama' })] },
            { slot: 'subscription_claude', used: 1, holders: [holder('laya-lab label-open-work', 1, { kind: 'claude' })] },
        ]));
        assert.equal(busy?.summary, 'GPU 17.2/22 · laya-lab golden 3.2 · nightly-report 14 — CLAUDE · laya-lab label-open-work');
        assert.equal(busy?.warn, false);
        assert.match(busy?.title ?? '', /GPU 17\.2 of 22 GB held by laya-lab golden \(3\.2 GB, mps, scheduled, 2m\)/);
        assert.match(busy?.title ?? '', /CPU 0 of 6 cores free · night window 03:00–07:00 closed$/);
    });

    test('warns when a slot is full or has work waiting, and names an older checkout\'s lock', () => {
        const full = lease_of(status([{ slot: 'gpu', used: 22, waiting: 1, holders: [
            holder('bench-series', 22, { kind: null, scheduled: null, legacy: true }), holder('laya-lab golden', 1.6, { holds: false }),
        ] }]));
        assert.equal(full?.summary, 'GPU 22/22 · bench-series 22 · 1 waiting');
        assert.equal(full?.warn, true);
        assert.match(full?.title ?? '', /an older checkout's Ollama lock/);
    });

    test('says live work only while it is fresh, and a shape it does not know draws nothing', () => {
        const live = lease_of(status([], { live: [{ name: 'laya-decide', age_s: 3 }, { name: 'next-step', age_s: 400 }] }));
        assert.match(live?.title ?? '', /laya-decide live now/);
        assert.doesNotMatch(live?.title ?? '', /next-step/);
        assert.equal(lease_of({ v: 2 }), undefined);
        assert.equal(lease_of(null), undefined);
        assert.equal(device_rows(state(device()))[0].lease, undefined, 'a device that does not report it grows no line');
    });
});

describe('the test gate line', () => {
    const GATE = { days: 3, runs: 12, files: 200, ran: 40, reused: 140, joined: 0, left: 20, saved_s: 1800, jobs: 9, waited: 2, waited_s: 120, reuse_off: null, error: null };
    const line = (raw: unknown) => device_rows(parse_devices({ sample_s: 2, devices: [{ name: 'local', local: true, state: 'up', cores: 10, test_gate: raw }] })!)[0].test_gate;

    test('says the shares, and the counts in the sentence', () => {
        const row = line(GATE);
        assert.equal(row?.summary, '70% reused · 20% ran · 10% left · 2 waited');
        assert.equal(row?.warn, false);
        assert.match(row?.title ?? '', /^Test gate, last 3 days: 200 test files asked for in 12 runs · 140 reused a pass \(.+ saved\) · 40 ran · 20 left/);
        assert.match(row?.title ?? '', /2 of 9 queued jobs waited for a core, .+ in all$/);
    });

    test('is amber while no pass is reused, and when the command failed', () => {
        const off = line({ ...GATE, reuse_off: 'a pass did not repeat' });
        assert.equal(off?.warn, true);
        assert.match(off?.summary ?? '', /^REUSE OFF · 70% reused/);
        assert.match(off?.title ?? '', /a pass did not repeat$/);
        assert.deepEqual(line({ error: 'no such flag' }), { summary: 'no such flag', title: 'Test gate: no such flag', warn: true });
    });

    test('a quiet gate says so, and a rack without one draws nothing', () => {
        assert.equal(line({ ...GATE, files: 0, waited: 0 })?.summary, 'none asked for');
        assert.equal(line({ files: 4, ran: 4 })?.summary, '100% ran', 'a count that is not given is not drawn');
        for (const absent of [undefined, null, {}, 'x']) assert.equal(line(absent), undefined);
    });
});

describe('the payload', () => {
    test('absent devices grows no section', () => {
        const payload = build_rack_payload({ rows: [], focused: null, reachable: true, max_sessions: 8 });
        assert.equal('devices' in payload, false);
        assert.equal('devices_open' in payload, false);
    });

    test('a mounted plugin nobody has read yet draws the head alone', () => {
        const base = { rows: [], focused: null, reachable: true, max_sessions: 8 };
        // The page loaded with the section closed, so its poll never ran: the head must still be
        // there to open it.
        const closed = build_rack_payload({ ...base, devices_mounted: true, devices_open: false });
        assert.deepEqual(closed.devices, []);
        assert.equal(closed.devices_open, false);
        assert.equal('office_resources' in closed, false, 'nothing sampled, nothing to draw in the office');
        const waiting = build_rack_payload({ ...base, devices_mounted: true });
        assert.deepEqual(waiting.devices, []);
        assert.equal(waiting.devices_open, true);
        assert.equal('devices' in build_rack_payload({ ...base, devices_mounted: false, devices_open: false }), false,
            'a bridge that says it has no such plugin grows no section, whatever this device stored');
    });

    test('an owner that cannot say what is mounted keeps the head of a section this device closed', () => {
        const base = { rows: [], focused: null, reachable: true, max_sessions: 8 };
        const closed = build_rack_payload({ ...base, devices_open: false });
        assert.deepEqual(closed.devices, []);
        assert.equal(closed.devices_open, false);
        assert.equal('devices' in build_rack_payload({ ...base, devices_open: true }), false);
    });

    test('present devices ride as rows, open unless the owner says closed', () => {
        const base = { rows: [], focused: null, reachable: true, max_sessions: 8, devices: state(device()) };
        const open = build_rack_payload(base);
        assert.equal(open.devices?.[0].label, 'LOCAL');
        assert.equal(open.devices_open, true);
        assert.equal(build_rack_payload({ ...base, devices_open: false }).devices_open, false);
    });

    test('office resources keep every sampled session beyond the five-row RAM summary', () => {
        const sessions = Array.from({ length: 8 }, (_, i) => ({ session: `agent-${i}`, rss: (8 - i) * GIB, procs: 1, cpu_pct: i }));
        const devices = state(device({ session_memory: { sessions, age_s: 1, more: 0, orphans: { rss: 0, procs: 0 } } }));
        const input = { rows: [], focused: null, reachable: true, max_sessions: 8, devices };
        assert.equal(build_rack_payload(input).office_resources?.sessions.length, 8);
        assert.equal(build_rack_payload({ ...input, devices_open: false }).office_resources?.stale, true);
        const before = devices_signature(devices);
        sessions[7].cpu_pct = 100;
        assert.notEqual(devices_signature(devices), before);
    });
});

describe('create_devices_poller', () => {
    function harness(bodies: unknown[], wanted = () => true) {
        const calls: string[] = [];
        let changes = 0;
        const poller = create_devices_poller({
            base_url: (path) => `http://bridge${path}`,
            on_change: () => {
                changes += 1;
            },
            wanted,
            fetch_impl: async (url) => {
                calls.push(String(url));
                const body = bodies.shift();
                if (body === 404) return new Response('{}', { status: 404 });
                return new Response(JSON.stringify(body), { status: 200 });
            },
            set_interval: () => 0 as unknown as ReturnType<typeof setInterval>,
            clear_interval: () => {},
        });
        return { poller, calls, changes: () => changes };
    }

    test('a closed or hidden section asks nothing', async () => {
        const h = harness([state(device())], () => false);
        await h.poller.tick();
        assert.equal(h.calls.length, 0);
    });

    test('a 404 is "no plugin": null state, no change', async () => {
        const h = harness([404]);
        await h.poller.tick();
        assert.equal(h.calls[0], 'http://bridge/plugin/devices/state');
        assert.equal(h.poller.state(), null);
        assert.equal(h.changes(), 0);
    });

    test('notifies on a visible change only: a sample that rounds the same is not one', async () => {
        const h = harness([
            state(device({ cpu_busy: 2.16, age_s: 0.5 })),
            state(device({ cpu_busy: 2.19, age_s: 1.4 })),
            state(device({ cpu_busy: 3.0 })),
        ]);
        await h.poller.tick();
        await h.poller.tick();
        assert.equal(h.changes(), 1);
        await h.poller.tick();
        assert.equal(h.changes(), 2);
        assert.equal(devices_signature(h.poller.state()), devices_signature(state(device({ cpu_busy: 3.0 }))));
    });
});

describe('a disk is drawn only while it is low', () => {
    const meters = (sample: DeviceSample) => device_rows(state(sample))[0].meters;

    test(`with ${DISK_SHOWN_FREE_PCT}% or more left nothing is drawn: the row is what it was without a disk`, () => {
        assert.deepEqual(meters(device({ disk: disk(100, 500) })), meters(device()));
        assert.deepEqual(meters(device({ disk: disk(375, 500) })), meters(device()), 'exactly a quarter left is room');
    });

    test('under that, a third meter in amber, with what is left beside it', () => {
        assert.deepEqual(meters(device({ disk: disk(400, 500) }))[2], {
            label: 'DISK',
            text: '400/500 GB',
            pct: 80,
            warn: true,
            side: { label: 'LEFT', text: '100 GB', warn: true, title: '100 GB left' },
        });
        assert.equal(meters(device({ disk: disk(375.5, 500) }))[2].pct, 75, 'the line is drawn on the unrounded share');
    });

    test(`red at ${100 - DISK_BAD_FREE_PCT}% full, and on the side readout with it`, () => {
        const amber = meters(device({ disk: disk(449.9, 500) }))[2];
        assert.deepEqual([amber.pct, amber.bad, amber.side?.bad], [89, undefined, undefined]);
        const red = meters(device({ disk: disk(450, 500) }))[2];
        assert.deepEqual([red.pct, red.warn, red.bad, red.side?.bad], [90, true, true, true]);
    });

    test('how full rounds down: 100% is a disk with nothing left', () => {
        assert.equal(meters(device({ disk: disk(499.9, 500) }))[2].pct, 99);
        const full = meters(device({ disk: disk(500, 500) }))[2];
        assert.deepEqual([full.pct, full.side?.text], [100, '0 MB']);
    });

    test('what is left keeps a decimal only where it is a tenth of the number', () => {
        const left = (used: number, total: number) => meters(device({ disk: disk(used, total) }))[2].side?.text;
        assert.equal(left(230.9, 238), '7.1 GB');
        assert.equal(left(237.36, 238), '640 MB');
        assert.equal(left(6800, 8000), '1.2 TB');
    });

    test('from a terabyte the numbers are in TB, so the column is no wider than memory', () => {
        const big = meters(device({ disk: disk(1800, 2000) }))[2];
        assert.deepEqual([big.text, big.side?.text], ['1.8/2 TB', '200 GB']);
        assert.equal(meters(device({ disk: disk(3500, 4500) }))[2].text, '3.5/4.5 TB');
    });

    test('the sentence says the disk, drawn or not, and how old the reading is once that matters', () => {
        const title = (sample: DeviceSample) => device_rows(state(sample))[0].title;
        assert.match(title(device({ disk: disk(100, 500) })), /memory used \(67%\) · disk 100\/500 GB used \(20%\), 400 GB left$/);
        assert.match(title(device({ disk: disk(400, 500, DISK_AGED_S - 1) })), /disk 400\/500 GB used \(80%\), 100 GB left$/);
        assert.match(title(device({ disk: disk(400, 500, 840) })), /100 GB left, checked 14m ago$/);
        assert.doesNotMatch(title(device()), /disk/);
    });

    test('a disconnected host keeps the last disk check in its title only', () => {
        const [row] = device_rows(state(device({ name: 'box-2', local: false, state: 'down', error: 'ssh: connect timed out', disk: disk(495, 500, 7200) })));
        assert.deepEqual([row.status, row.tone], ['OFFLINE', 'bad']);
        assert.deepEqual(row.meters, []);
        assert.match(row.title, /BOX-2 · Darwin arm64 · last known disk 495\/500 GB used \(99%\), 5\.0 GB left, checked 2h ago · offline · ssh: connect timed out$/);
        const [roomy] = device_rows(state(device({ state: 'down', disk: disk(100, 500) })));
        assert.deepEqual(roomy.meters, []);
    });

    test('a disk read before the first sample does not hide CONNECTING', () => {
        const [row] = device_rows(state(device({ state: 'connecting', cores: null, cpu_busy: null, mem_total: null, mem_used: null, disk: disk(400, 500) })));
        assert.deepEqual([row.status, row.tone, row.meters.map((meter) => meter.label)], ['CONNECTING', 'wait', ['DISK']]);
    });

    test('a reading that ages past a minute does not repaint the rack every poll', () => {
        const at = (age_s: number) => devices_signature(state(device({ disk: disk(400, 500, age_s) })));
        assert.equal(at(3), at(60));
        assert.notEqual(at(60), at(600));
    });

    test('a row is read from `disk`, and anything short of a size and a free amount is no reading', () => {
        const parsed = (raw: unknown) => parse_devices({ devices: [{ name: 'local', state: 'up', disk: raw }] })?.devices[0].disk;
        assert.deepEqual(parsed({ total: 500, free: 100, age_s: 3, error: null }), { total: 500, free: 100, age_s: 3 });
        assert.deepEqual(parsed({ total: 500, free: 100 }), { total: 500, free: 100, age_s: null });
        for (const raw of [undefined, null, 'full', { total: null, free: null, age_s: null, error: 'asleep' }, { total: 0, free: 0 }, { total: 100, free: 200 }]) {
            assert.equal(parsed(raw), null);
        }
    });
});

describe('a closed section still says a disk is low', () => {
    const disks = (...devices: VitalsState['devices']): VitalsState => ({ devices });
    const BASE = { rows: [], focused: null, reachable: true, max_sessions: 8 };

    test('parse_vitals: a vitals (or disks) document, its named rows, each with a reading or none', () => {
        assert.equal(parse_vitals(null), null);
        assert.equal(parse_vitals({ ok: false, error: 'unknown route /disk' }), null);
        assert.deepEqual(
            parse_vitals({
                version: 1,
                devices: [
                    { name: 'local', local: true, disk: { total: 500, free: 100, age_s: 2, error: null } },
                    { name: 'box-2', local: false, disk: null },
                    { name: '', disk: { total: 500, free: 100 } },
                    'junk',
                ],
            }),
            disks(
                { name: 'local', disk: { total: 500, free: 100, age_s: 2 }, power: null, thermal: null },
                { name: 'box-2', disk: null, power: null, thermal: null },
            ),
            'a `/disk` body reads as vitals with no battery and no temperature',
        );
    });

    test('no flag while every disk read so far has room', () => {
        assert.equal(vitals_flag(disks()), null);
        assert.equal(vitals_flag(disks({ name: 'local', disk: disk(100, 500) }, { name: 'box-2', disk: null })), null);
    });

    test('one low disk: its share and its device', () => {
        assert.deepEqual(vitals_flag(disks({ name: 'local', disk: disk(400, 500) }, { name: 'box-2', disk: disk(10, 500) })), {
            text: 'DISK 80% · LOCAL',
            title: 'LOCAL: disk 400/500 GB used (80%), 100 GB left',
            bad: false,
        });
    });

    test('several: the fullest is named, the rest are counted, and red is the fullest one’s', () => {
        const flag = vitals_flag(
            disks({ name: 'local', disk: disk(400, 500) }, { name: 'box-2', disk: disk(231, 238, 840) }, { name: 'box-3', disk: disk(420, 500) }),
        );
        assert.deepEqual(flag, {
            text: 'DISK 97% · BOX-2 +2',
            title:
                'BOX-2: disk 231/238 GB used (97%), 7.0 GB left, checked 14m ago'
                + ' · BOX-3: disk 420/500 GB used (84%), 80 GB left'
                + ' · LOCAL: disk 400/500 GB used (80%), 100 GB left',
            bad: true,
        });
    });

    test('the payload carries the flag only while the section is closed', () => {
        const low = disks({ name: 'local', disk: disk(400, 500) });
        const closed = build_rack_payload({ ...BASE, devices_mounted: true, devices_open: false, devices_vitals: low });
        assert.equal(closed.devices_flag?.text, 'DISK 80% · LOCAL');
        const open = build_rack_payload({ ...BASE, devices: state(device({ disk: disk(400, 500) })), devices_open: true, devices_vitals: low });
        assert.equal('devices_flag' in open, false, 'open, the row says it');
        assert.equal(open.devices?.[0].meters[2].label, 'DISK');
    });

    test('no flag with room on every disk, and none on a rack with no DEVICES section', () => {
        const roomy = disks({ name: 'local', disk: disk(100, 500) });
        assert.equal('devices_flag' in build_rack_payload({ ...BASE, devices_mounted: true, devices_open: false, devices_vitals: roomy }), false);
        const low = disks({ name: 'local', disk: disk(400, 500) });
        assert.equal('devices_flag' in build_rack_payload({ ...BASE, devices_vitals: low }), false);
    });

    test('every answer with room everywhere is one answer; a low disk is a change', () => {
        assert.equal(vitals_signature(null), '');
        assert.equal(vitals_signature(disks({ name: 'local', disk: disk(100, 500) })), vitals_signature(disks({ name: 'local', disk: disk(200, 500) })));
        assert.notEqual(vitals_signature(disks({ name: 'local', disk: disk(100, 500) })), vitals_signature(disks({ name: 'local', disk: disk(400, 500) })));
    });
});

describe('create_devices_vitals_poller', () => {
    function harness(bodies: unknown[], wanted = () => true) {
        const calls: string[] = [];
        const intervals: number[] = [];
        let changes = 0;
        const poller = create_devices_vitals_poller({
            base_url: (path) => `http://bridge${path}`,
            on_change: () => {
                changes += 1;
            },
            wanted,
            fetch_impl: async (url) => {
                calls.push(String(url));
                const body = bodies.shift();
                if (body === 404) return new Response('{}', { status: 404 });
                return new Response(JSON.stringify(body), { status: 200 });
            },
            set_interval: (_tick, ms) => {
                intervals.push(ms ?? 0);
                return 0 as unknown as ReturnType<typeof setInterval>;
            },
            clear_interval: () => {},
        });
        return { poller, calls, intervals, changes: () => changes };
    }
    const answer = (used_gb: number) => ({ version: 1, devices: [{ name: 'local', local: true, disk: disk(used_gb, 500) }] });

    test('an open or hidden section asks nothing', async () => {
        const h = harness([answer(400)], () => false);
        await h.poller.tick();
        assert.equal(h.calls.length, 0);
    });

    test('reads the disks route once a minute; a plugin without it is "no reading"', async () => {
        const h = harness([404]);
        h.poller.start();
        await h.poller.tick();
        assert.equal(h.calls[0], 'http://bridge/plugin/devices/vitals');
        assert.deepEqual(h.intervals, [DEVICES_VITALS_POLL_MS]);
        assert.equal(DEVICES_VITALS_POLL_MS, 60_000);
        assert.equal(h.poller.state(), null);
    });

    test('notifies when the flag changes, not when a roomy disk moves', async () => {
        const h = harness([answer(100), answer(200), answer(400), answer(400.2)]);
        await h.poller.tick();
        await h.poller.tick();
        assert.equal(h.changes(), 1);
        await h.poller.tick();
        assert.equal(h.changes(), 2);
        await h.poller.tick();
        assert.equal(h.changes(), 2, '400 and 400.2 of 500 GB draw the same flag');
    });
});

describe('open / closed', () => {
    test('open by default, remembered when closed, and a throwing storage never breaks it', () => {
        const store = new Map<string, string>();
        const storage = {
            getItem: (key: string) => store.get(key) ?? null,
            setItem: (key: string, value: string) => void store.set(key, value),
        };
        assert.equal(read_devices_open(storage), true);
        write_devices_open(false, storage);
        assert.equal(read_devices_open(storage), false);
        const broken = {
            getItem: () => {
                throw new Error('blocked');
            },
            setItem: () => {
                throw new Error('blocked');
            },
        };
        assert.equal(read_devices_open(broken), true);
        assert.doesNotThrow(() => write_devices_open(true, broken));
        assert.equal(read_devices_open(null), true);
    });
});

describe('what kind of work uses the CPU', () => {
    type Row = CpuCauses['causes'][number];
    const row = (cause: Row['cause'], cores: number, sessions: Row['sessions'] = [], more = 0): Row => ({ cause, cores, sessions, more });
    const causes = (...rows: Row[]): CpuCauses => ({ window_s: 60, unseen: 0.5, causes: rows });
    const read = (cpu_causes: CpuCauses | null, labels?: ReadonlyMap<string, string>) =>
        device_rows(state(device({ cpu_causes })), labels)[0].causes;
    const busy = causes(
        row('browsers', 4.12, [{ session: 'fix-login', cores: 3.9 }]),
        row('files', 1.4),
        row('builds', 1.2),
        row('other', 0.8),
        row('tests', 0.3),
        row('apps', 0.01)
    );

    test('the three largest, in cores', () => {
        assert.equal(read(busy)!.top.map((cause) => `${cause.label} ${cause.text}`).join(' · '), 'BROWSERS 4.1 · FILES 1.4 · BUILDS 1.2');
    });

    test('the bar is the whole machine in a fixed order, so a segment never changes places', () => {
        assert.deepEqual(read(busy)!.segments, [
            { key: 'tests', pct: 3 },
            { key: 'browsers', pct: 41.2 },
            { key: 'builds', pct: 12 },
            { key: 'files', pct: 14 },
            { key: 'other', pct: 8 },
        ]);
    });

    test('the tooltip has every cause, and how much of other is in no process', () => {
        assert.equal(
            read(busy)!.title,
            "CPU by cause, in cores, last 60s: agents' browsers 4.1 · file watching and indexing 1.4 · checks and builds 1.2 · " +
                'other 0.8 (0.5 in no process) · tests 0.3 · your apps 0.0'
        );
    });

    test(`folded, the largest cause is named only past ${CAUSE_FOLDED_PCT}% of the machine`, () => {
        assert.equal(read(busy)!.folded?.label, 'BROWSERS');
        assert.equal(read(causes(row('tests', 2.5)))!.folded, null);
        assert.equal(read(causes(row('other', 2.6)))!.folded?.label, 'OTHER');
        assert.equal(read(causes())!.folded, null);
    });

    test('a cause names its sessions as the rack does, and says what belongs to none', () => {
        const [browsers, files] = read(busy, new Map([['fix-login', 'Fix the login']]))!.top;
        assert.deepEqual(
            browsers.sessions.map((entry) => [entry.label, entry.text]),
            [
                ['Fix the login', '3.9'],
                ['no session', '0.2'],
            ]
        );
        assert.deepEqual(files.sessions, [{ key: 'rest', label: 'no session', text: '1.4' }]);
        assert.equal(read(causes(row('agents', 3, [{ session: 'a', cores: 2 }], 4)))!.top[0].sessions[1].label, 'no session, or 4 more');
    });

    test('an idle machine draws no segment and names nothing', () => {
        const idle = read(causes(row('agents', 0.02)))!;
        assert.deepEqual([idle.segments, idle.top, idle.folded], [[], [], null]);
    });

    test('parsed from the plugin: junk dropped, and a cause this page does not know is other', () => {
        const raw = {
            window_s: 60,
            unseen: 0.1,
            causes: [
                { cause: 'tests', cores: 1, sessions: [{ session: 'a', cores: 1 }, { session: 7 }, null], more: 0 },
                { cause: 'compiling-shaders', cores: 2, sessions: [], more: 0 },
                { cause: 'other', cores: 0.5 },
                { cause: 'apps', cores: 'many' },
                null,
            ],
        };
        const parsed = parse_devices({ devices: [{ name: 'local', state: 'up', cpu_causes: raw }] })!.devices[0].cpu_causes!;
        assert.deepEqual(
            parsed.causes.map((entry) => [entry.cause, entry.cores, entry.sessions.length]),
            [
                ['other', 2.5, 0],
                ['tests', 1, 1],
            ]
        );
    });

    test('a plugin that sends none, or has no two samples yet, draws nothing; so does a device that is down', () => {
        for (const cpu_causes of [undefined, null, {}, 'x']) {
            const parsed = parse_devices({ devices: [{ name: 'local', state: 'up', cores: 10, cpu_causes }] })!;
            assert.equal(device_rows(parsed)[0].causes, undefined);
        }
        assert.equal(device_rows(state(device({ cpu_causes: busy, state: 'down' })))[0].causes, undefined);
    });

    test('a move the readout rounds away is not a visible change', () => {
        const signature = (cores: number) => devices_signature(state(device({ cpu_causes: causes(row('tests', cores)) })));
        assert.equal(signature(1.0), signature(1.004));
        assert.notEqual(signature(1.0), signature(1.2));
    });
});
