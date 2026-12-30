/**
 * The rack's DEVICES section: each machine's CPU and memory, with its GPU and swap beside them, from
 * `GET /plugin/devices/state`.
 *
 * The bridge sends raw numbers (cores busy, bytes); every percentage and every string on screen
 * is made here, once, so two rack surfaces cannot format them two ways. What the numbers
 * MEAN, and why sampling them costs nothing while nobody looks: `plugins/devices/`.
 *
 * Pure (no DOM): `rack-view.ts` builds the rows into the payload and runs under bare
 * `node --test`. This machine's row also carries the resource lease (`device_lease`): who holds
 * the GPU's GB budget, the subscription login and the CPU, beside the hosts' JOBS.
 *
 * ── A DISK IS DRAWN ONLY WHILE IT IS LOW ────────────────────────────────────
 * CPU and memory are worth a glance at any value; a disk is worth one only when it is filling. So a
 * device with `DISK_SHOWN_FREE_PCT` or more of its disk left draws nothing about it, and the section
 * is what it was before disks were read. Under that line the device grows a third meter (`disk_meter`),
 * amber, then red once `DISK_BAD_FREE_PCT` or less is left; the row losing that meter again is the all-clear.
 * A CLOSED section says the same in its head (`vitals_flag`), from `GET /plugin/devices/vitals`, because
 * closing the section is exactly how a full disk used to go unseen. What is read, and how often:
 * `plugins/devices/devices_plugin/vitals.py`.
 *
 * ── SO ARE A BATTERY AND A TEMPERATURE ──────────────────────────────────────
 * The same rule, for a laptop in the rack. A `BATT` meter is drawn while the battery is worth a look
 * (`battery_meter`): running on itself, draining on its charger (a charger that cannot keep up with the
 * load: the case this exists for), or under `BATT_SHOWN_PCT` either way. It turns red under
 * `BATT_BAD_PCT` while not charging, and under `BATT_SHOWN_PCT` while draining on its charger. A `TEMP`
 * meter is drawn while the CPU runs at `TEMP_SHOWN_C` or more, or the pack at `BATT_TEMP_SHOWN_C`, red past
 * the `_BAD_` line. Charged and cool, a laptop draws what a desktop does. The closed head names the worst of
 * every disk, battery and temperature (`vitals_flag`).
 *
 * ── WHAT THE CPU IS SPENT ON ────────────────────────────────────────────────
 * This machine's row also says which KIND of work holds its cores (`device_causes`): open, a bar and the three
 * largest causes; folded, the largest alone and only past `CAUSE_FOLDED_PCT` of the machine, because under that
 * nothing has taken over. `other` is a cause like the rest: what cannot be named is said, never dropped.
 *
 * ── A FOLDED DEVICE STILL SAYS WHAT NEEDS A LOOK ────────────────────────────
 * Folded, a device is its name and its meters, and its name line says two things more (`DeviceFolded`): the busiest
 * job that runs there, by its short name (on this machine, the cause that has taken over its CPU), and a mark for
 * each readout that needs a look: PROCESSES that could not be read, a LEASE that is full or waited for, TESTS whose
 * gate failed or reuses nothing. A paused job is not running, so only the open device names it.
 *
 * ── ONE ICON PER DEVICE, IN THE HEAD ────────────────────────────────────────
 * The section's head draws each device as what it is (`DeviceKind`) and how it is (`DeviceIconState`), open or
 * closed. Open, both come from the samples (`device_icons`). Closed, nothing samples, so they come from the last
 * slow check (`vitals_icons`), minutes old at most, and the tooltip says "last check". A machine with a battery is
 * a laptop. One asleep since the bridge started has reported none, so the day of history answers for it. A machine
 * nothing has read is `unknown`, never a guessed desktop.
 *
 * ── A RENTED MACHINE HAS A ROW WHILE IT IS OFF ──────────────────────────────
 * The body's `cloud` lists every rented machine, sampled or not, so `device_places` gives each one row and one icon in
 * one place, under one key, whatever its state: they stand after the operator's own devices, and a machine that comes
 * up gains meters where it stood. What its line, its button and its icon say: owned by `cloud-readout.ts` — see the
 * note there.
 */
import type { CloudState, CloudStatus } from '@tldrack/schemas/cloud-host.ts';
import { cloud_entries, parse_cloud_status, type CloudEntry, type CloudLine, type CloudRefusal } from './cloud-readout.ts';
import { host_label } from './local-host.ts';
import type { DevicesHistory } from './device-history.ts';
import { LIVE_QUIET_S, LeaseStatusSchema, type LeaseSlot, type LeaseStatus } from '@tldrack/schemas/resource-lease.ts';

type DeviceState = 'connecting' | 'up' | 'down';

export interface DeviceSample {
    name: string;
    local: boolean;
    state: DeviceState;
    os: string | null;
    cores: number | null;
    /** Cores busy over the last sample interval; null until there are two samples. */
    cpu_busy: number | null;
    mem_used: number | null;
    mem_total: number | null;
    /** Bytes of swap in use, and of swap there is (on macOS: allocated so far). Null where the plugin predates them. */
    swap_used: number | null;
    swap_total: number | null;
    /** Bytes a second moving in and out of swap over the last sample interval; null until there are two samples. */
    swap_rate: number | null;
    /** The busiest GPU's utilisation, 0–100; null on a device that reports no GPU. */
    gpu_pct: number | null;
    /** Bytes of GPU memory in use; the total is null on shared memory (Apple silicon). */
    gpu_mem_used: number | null;
    gpu_mem_total: number | null;
    /** Seconds since that sample. */
    age_s: number | null;
    error: string | null;
    /** This machine only, and null until its first read: `plugins/devices/devices_plugin/sessions.py`. */
    session_memory: SessionMemory | null;
    /** This machine only; null until two samples, and where the plugin predates it. */
    cpu_causes?: CpuCauses | null;
    /** A compute host only, and null until its first sample: what it runs, as named jobs. */
    jobs: HostJobs | null;
    /** This machine only, null until its first read: who holds each slot of the resource lease (`schemas/src/resource-lease.ts`). */
    lease: LeaseStatus | null;
    /** This machine only, null until its first read: what the operator's test gate did (`plugins/devices/README.md` § `test_gate`). */
    test_gate: TestGate | null;
    vitals_failed?: boolean;
    /** How full its disk is; null until its first check, and where the plugin predates it. */
    disk: DeviceDisk | null;
    /** Its battery; null on a device without one, until the first check, and where the plugin predates it. */
    power: DevicePower | null;
    /** Its CPU's and its battery's temperature; null where it reports neither. */
    thermal: DeviceThermal | null;
    /** A machine rented from a cloud provider: its row says `cloud: true`. Absent on every other device. */
    cloud?: true;
}

type PowerStatus = 'charging' | 'discharging' | 'full' | 'not_charging' | 'unknown';

/** One battery. What each field means: `plugins/devices/devices_plugin/power.py`. */
export interface DevicePower {
    /** Charge, 0–100. */
    pct: number;
    status: PowerStatus;
    /** A charger is connected; null where the device does not say. */
    ac: boolean | null;
    /** The battery's own flow, positive into it; null where the driver reports none. */
    watts: number | null;
    /** The charge's slope over the last hour of one charger state; null until there is enough of it. */
    pct_per_h: number | null;
    age_s: number | null;
}

/** °C, each null where the device has no such sensor. */
export interface DeviceThermal {
    cpu_c: number | null;
    battery_c: number | null;
    age_s: number | null;
}

/** One device's home volume, in bytes. Which volume, and what "free" is: `plugins/devices/devices_plugin/disk.py`. */
export interface DeviceDisk {
    total: number;
    free: number;
    /** Seconds since that reading. A disk is checked far less often than a sample is taken. */
    age_s: number | null;
}

type JobState = 'running' | 'held' | 'idle';

/** One job on a compute host. Its shape, and what running / held / idle mean: `plugins/devices/README.md`. */
export interface HostJob {
    key: string;
    label: string;
    state: JobState;
    procs: number;
    /** Cores used over the sample window (a delta, not a lifetime average). */
    cores: number;
    rss: number;
    age_s: number | null;
    /** Its processes, folded by a safe name (never a command line). */
    groups: { name: string; count: number; state: JobState; cores: number; rss: number }[];
    groups_more: number;
}

interface HostJobs {
    window_s: number | null;
    rows: HostJob[];
    /** Why the last read failed, while nothing newer has come (the devices plugin's `error`). */
    error?: string;
}

/** What kinds of work this machine's CPU goes to, a mean over the last minute: `plugins/devices/devices_plugin/cause_meter.py`. */
export interface CpuCauses {
    window_s: number | null;
    /** Cores of `other` that no process accounts for (the kernel, a process that came and went). */
    unseen: number | null;
    /** Largest first. */
    causes: { cause: CauseKey; cores: number; sessions: { session: string; cores: number }[]; more: number }[];
}

interface TestGate {
    days: number | null;
    runs: number | null;
    files: number | null;
    ran: number | null;
    reused: number | null;
    joined: number | null;
    left: number | null;
    saved_s: number | null;
    jobs: number | null;
    waited: number | null;
    waited_s: number | null;
    reuse_off: string | null;
    /** Why the gate's command gave no readout. */
    error: string | null;
}

/** RSS per tmux session, largest first. A ranking, not an accounting: `sessions.py` says why. */
interface SessionMemory {
    sessions: { session: string; rss: number; procs: number; cpu_pct?: number | null }[];
    age_s?: number;
    /** Sessions past the plugin's cap. */
    more: number;
    orphans: { rss: number; procs: number };
}

export interface DevicesState {
    sample_s: number;
    devices: DeviceSample[];
    /** The rented machines; absent while the operator has none configured or switched on. */
    cloud?: CloudStatus;
    /** Laid over the read by the payload owner: the press the bridge last refused. */
    cloud_refused?: CloudRefusal;
}

/** One device's slow readings: its disk, its battery and its temperature. */
interface DeviceVitals {
    name: string;
    disk: DeviceDisk | null;
    power?: DevicePower | null;
    thermal?: DeviceThermal | null;
    /** Its newest check failed, so these are its last readings: they say what it is, and raise no alarm. */
    vitals_failed?: boolean;
    /** `DeviceSample.cloud`. */
    cloud?: true;
}

/** `GET /plugin/devices/vitals`: every device's slow readings, read while the section is closed. */
export interface VitalsState {
    devices: DeviceVitals[];
    /** `DevicesState.cloud`. */
    cloud?: CloudStatus;
}

/** A meter turns amber here: a box this busy or this full is the one to stop sending work to. */
export const DEVICE_WARN_PCT = 85;

/** A disk with less than this much of itself left is drawn, in amber. At or above it, nothing is. */
export const DISK_SHOWN_FREE_PCT = 25;
/** A disk with this much left or less turns red: it is about to stop taking writes. */
export const DISK_BAD_FREE_PCT = 10;
/** A reading older than this says how old it is: a host that stopped answering keeps its last one. */
export const DISK_AGED_S = 90;

/** A battery under this charge is drawn, charging or not; draining on its charger, it is red under it. */
export const BATT_SHOWN_PCT = 30;
/** A battery at or under this charge, and not charging, is red: it is about to take the machine down. */
export const BATT_BAD_PCT = 15;
/** A CPU this hot is drawn, in amber; at `TEMP_BAD_C` it is red, at the edge of throttling. */
export const TEMP_SHOWN_C = 85;
export const TEMP_BAD_C = 95;
/** A battery pack this hot is drawn; at `BATT_TEMP_BAD_C` it is red: heat is what wears a pack out. */
export const BATT_TEMP_SHOWN_C = 45;
const BATT_TEMP_BAD_C = 50;

/** A sample older than this many intervals is not "now" any more (a host asleep before ssh notices). */
const DEVICE_STALE_INTERVALS = 3;

const DEVICE_STATES: readonly DeviceState[] = ['connecting', 'up', 'down'];
const GIB = 1024 ** 3;
const MIB = 1024 ** 2;
/** Decimal units, for disks only: a drive is sold and listed in them ("1 TB", Finder's 994.66 GB), memory is not. */
const DISK_TB = 1000 ** 4;
const DISK_GB = 1000 ** 3;
const DISK_MB = 1000 ** 2;

/** Rows the section draws; the rest are counted (`DeviceMemory.more`). */
export const MEMORY_ROWS = 5;

/** Jobs an open JOBS list draws; the rest are counted (`DeviceJobs.more`). */
const JOB_ROWS = 8;
/** Jobs the summary names: the busy ones (running or held), busiest first. */
const JOB_SUMMARY_ROWS = 3;
/** The key of the job that holds every process no named job claimed. */
const OTHER_JOB = 'other';
const JOB_STATES: readonly JobState[] = ['running', 'held', 'idle'];

function num_or_null(value: unknown): number | null {
    return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
}

function parse_session_memory(raw: unknown): SessionMemory | null {
    if (!raw || typeof raw !== 'object') return null;
    const doc = raw as Record<string, unknown>;
    if (!Array.isArray(doc.sessions)) return null;
    const age_s = num_or_null(doc.age_s);
    const orphans = (doc.orphans ?? {}) as Record<string, unknown>;
    return {
        ...(age_s !== null ? { age_s } : {}),
        sessions: doc.sessions.flatMap((row: unknown) => {
            const entry = (row ?? {}) as Record<string, unknown>;
            const rss = num_or_null(entry.rss);
            return typeof entry.session === 'string' && rss !== null
                ? [
                      {
                          session: entry.session,
                          rss,
                          procs: num_or_null(entry.procs) ?? 0,
                          ...(num_or_null(entry.cpu_pct) !== null ? { cpu_pct: num_or_null(entry.cpu_pct) } : {}),
                      },
                  ]
                : [];
        }),
        more: num_or_null(doc.more) ?? 0,
        orphans: { rss: num_or_null(orphans.rss) ?? 0, procs: num_or_null(orphans.procs) ?? 0 },
    };
}

/**
 * Every cause in the bar's fixed order, so a segment never changes places. What decides a process's cause:
 * `plugins/devices/devices_plugin/causes.py`. The colours are held to this order: `DeviceCauses.vue`.
 */
const CAUSES = {
    tests: ['TESTS', 'tests'],
    browsers: ['BROWSERS', "agents' browsers"],
    builds: ['BUILDS', 'checks and builds'],
    files: ['FILES', 'file watching and indexing'],
    agents: ['AGENTS', 'agents'],
    tldrack: ['TLDRACK', 'tldrack'],
    apps: ['APPS', 'your apps'],
    other: ['OTHER', 'other'],
} as const satisfies Record<string, readonly [label: string, words: string]>;
export type CauseKey = keyof typeof CAUSES;
const CAUSE_KEYS = Object.keys(CAUSES) as CauseKey[];

/** A cause this page does not know (a newer plugin's) is added to `other`: its cores are never dropped. */
function parse_cpu_causes(raw: unknown): CpuCauses | null {
    if (!raw || typeof raw !== 'object') return null;
    const doc = raw as Record<string, unknown>;
    if (!Array.isArray(doc.causes)) return null;
    const by_key = new Map<CauseKey, CpuCauses['causes'][number]>();
    for (const value of doc.causes as unknown[]) {
        const row = (value ?? {}) as Record<string, unknown>;
        const cores = num_or_null(row.cores);
        if (cores === null) continue;
        const cause = CAUSE_KEYS.find((key) => key === row.cause) ?? 'other';
        const sessions = (Array.isArray(row.sessions) ? row.sessions : []).flatMap((entry: unknown) => {
            const named = (entry ?? {}) as Record<string, unknown>;
            const used = num_or_null(named.cores);
            return typeof named.session === 'string' && used !== null ? [{ session: named.session, cores: used }] : [];
        });
        const known = by_key.get(cause);
        by_key.set(cause, {
            cause,
            cores: cores + (known?.cores ?? 0),
            sessions: [...(known?.sessions ?? []), ...sessions],
            more: (num_or_null(row.more) ?? 0) + (known?.more ?? 0),
        });
    }
    return {
        window_s: num_or_null(doc.window_s),
        unseen: num_or_null(doc.unseen),
        causes: [...by_key.values()].sort((a, b) => b.cores - a.cores),
    };
}

function job_state(value: unknown): JobState {
    return JOB_STATES.find((s) => s === value) ?? 'idle';
}

function parse_jobs(raw: unknown): HostJobs | null {
    if (!raw || typeof raw !== 'object') return null;
    const doc = raw as Record<string, unknown>;
    if (!Array.isArray(doc.rows)) return null;
    return {
        ...(typeof doc.error === 'string' && doc.error ? { error: doc.error } : {}),
        window_s: num_or_null(doc.window_s),
        rows: doc.rows.flatMap((value: unknown) => {
            const row = (value ?? {}) as Record<string, unknown>;
            if (typeof row.key !== 'string' || typeof row.label !== 'string') return [];
            const groups = Array.isArray(row.groups) ? row.groups : [];
            return [
                {
                    key: row.key,
                    label: row.label,
                    state: job_state(row.state),
                    procs: num_or_null(row.procs) ?? 0,
                    cores: num_or_null(row.cores) ?? 0,
                    rss: num_or_null(row.rss) ?? 0,
                    age_s: num_or_null(row.age_s),
                    groups: groups.flatMap((g: unknown) => {
                        const group = (g ?? {}) as Record<string, unknown>;
                        return typeof group.name === 'string'
                            ? [
                                  {
                                      name: group.name,
                                      count: num_or_null(group.count) ?? 0,
                                      state: job_state(group.state),
                                      cores: num_or_null(group.cores) ?? 0,
                                      rss: num_or_null(group.rss) ?? 0,
                                  },
                              ]
                            : [];
                    }),
                    groups_more: num_or_null(row.groups_more) ?? 0,
                },
            ];
        }),
    };
}

/** A reading with a size and no more free than that; anything else (not checked yet, a failed first check) is null. */
function parse_disk(raw: unknown): DeviceDisk | null {
    if (!raw || typeof raw !== 'object') return null;
    const doc = raw as Record<string, unknown>;
    const total = num_or_null(doc.total);
    const free = num_or_null(doc.free);
    if (total === null || free === null || total <= 0 || free > total) return null;
    return { total, free, age_s: num_or_null(doc.age_s) };
}

const POWER_STATUSES: readonly PowerStatus[] = ['charging', 'discharging', 'full', 'not_charging', 'unknown'];

/** A finite number, sign kept (a battery's flow and slope go both ways); anything else is null. */
function signed_or_null(value: unknown): number | null {
    return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

/** A battery with a charge in range; anything else (none, not read yet) is null. */
export function parse_power(raw: unknown): DevicePower | null {
    if (!raw || typeof raw !== 'object') return null;
    const doc = raw as Record<string, unknown>;
    const pct = num_or_null(doc.pct);
    if (pct === null || pct > 100) return null;
    return {
        pct,
        status: POWER_STATUSES.find((status) => status === doc.status) ?? 'unknown',
        ac: typeof doc.ac === 'boolean' ? doc.ac : null,
        watts: signed_or_null(doc.watts),
        pct_per_h: signed_or_null(doc.pct_per_h),
        age_s: num_or_null(doc.age_s),
    };
}

/** Temperatures in a sane range (`power.py` drops a broken sensor too); none at all is null. */
export function parse_thermal(raw: unknown): DeviceThermal | null {
    if (!raw || typeof raw !== 'object') return null;
    const doc = raw as Record<string, unknown>;
    const celsius = (value: unknown): number | null => {
        const c = num_or_null(value);
        return c !== null && c < 150 ? c : null;
    };
    const cpu_c = celsius(doc.cpu_c);
    const battery_c = celsius(doc.battery_c);
    return cpu_c === null && battery_c === null ? null : { cpu_c, battery_c, age_s: num_or_null(doc.age_s) };
}

// The same check reads all three sensors. /state carries its error on disk, separate from the CPU stream's error.
function vitals_failed(row: Record<string, unknown>): boolean {
    const disk = row.disk as Record<string, unknown> | null;
    return typeof disk?.error === 'string' && disk.error !== '';
}

/** `{ cloud: true }` for a rented machine's row, else nothing to spread. The body's own `cloud`: `parse_cloud_status`. */
function parse_cloud(row: Record<string, unknown>): { cloud?: true } {
    return row.cloud === true ? { cloud: true } : {};
}

/**
 * `/vitals`'s body (or `/disk`'s, which is its disks alone), or null when it is not one (the plugin is not
 * mounted, or predates the route).
 */
export function parse_vitals(body: unknown): VitalsState | null {
    if (!body || typeof body !== 'object') return null;
    const doc = body as Record<string, unknown>;
    if (!Array.isArray(doc.devices)) return null;
    return {
        devices: doc.devices.flatMap((raw: unknown) => {
            const row = (raw ?? {}) as Record<string, unknown>;
            if (typeof row.name !== 'string' || row.name === '') return [];
            const failed = (typeof row.error === 'string' && row.error !== '') || vitals_failed(row);
            return [
                {
                    name: row.name,
                    disk: parse_disk(row.disk),
                    power: parse_power(row.power),
                    thermal: parse_thermal(row.thermal),
                    ...(failed ? { vitals_failed: true } : {}),
                    ...parse_cloud(row),
                },
            ];
        }),
        ...parse_cloud_status(doc.cloud),
    };
}

function parse_device(raw: unknown): DeviceSample | null {
    if (!raw || typeof raw !== 'object') return null;
    const row = raw as Record<string, unknown>;
    if (typeof row.name !== 'string' || row.name === '') return null;
    const state = DEVICE_STATES.find((s) => s === row.state) ?? 'down';
    return {
        name: row.name,
        local: row.local === true,
        state,
        os: typeof row.os === 'string' ? row.os : null,
        cores: num_or_null(row.cores),
        cpu_busy: num_or_null(row.cpu_busy),
        mem_used: num_or_null(row.mem_used),
        mem_total: num_or_null(row.mem_total),
        swap_used: num_or_null(row.swap_used),
        swap_total: num_or_null(row.swap_total),
        swap_rate: num_or_null(row.swap_rate),
        gpu_pct: num_or_null(row.gpu_pct),
        gpu_mem_used: num_or_null(row.gpu_mem_used),
        gpu_mem_total: num_or_null(row.gpu_mem_total),
        age_s: num_or_null(row.age_s),
        error: typeof row.error === 'string' ? row.error : null,
        session_memory: parse_session_memory(row.session_memory),
        cpu_causes: parse_cpu_causes(row.cpu_causes),
        jobs: parse_jobs(row.jobs),
        lease: parse_lease(row.lease),
        test_gate: parse_test_gate(row.test_gate),
        ...(vitals_failed(row) ? { vitals_failed: true } : {}),
        disk: parse_disk(row.disk),
        power: parse_power(row.power),
        thermal: parse_thermal(row.thermal),
        ...parse_cloud(row),
    };
}

/** The lease's readout, or null: absent, not read yet, or not a shape this page knows (it only ever gains keys). */
function parse_lease(raw: unknown): LeaseStatus | null {
    if (raw === null || raw === undefined) return null;
    const parsed = LeaseStatusSchema.safeParse(raw);
    return parsed.success ? parsed.data : null;
}

function parse_test_gate(raw: unknown): TestGate | null {
    if (!raw || typeof raw !== 'object') return null;
    const row = raw as Record<string, unknown>;
    const error = typeof row.error === 'string' && row.error ? row.error : null;
    const files = num_or_null(row.files);
    if (files === null && error === null) return null;
    return {
        days: num_or_null(row.days),
        runs: num_or_null(row.runs),
        files,
        ran: num_or_null(row.ran),
        reused: num_or_null(row.reused),
        joined: num_or_null(row.joined),
        left: num_or_null(row.left),
        saved_s: num_or_null(row.saved_s),
        jobs: num_or_null(row.jobs),
        waited: num_or_null(row.waited),
        waited_s: num_or_null(row.waited_s),
        reuse_off: typeof row.reuse_off === 'string' && row.reuse_off ? row.reuse_off : null,
        error,
    };
}

/** `/state`'s body, or null when it is not a devices document (the plugin is not mounted). */
export function parse_devices(body: unknown): DevicesState | null {
    if (!body || typeof body !== 'object') return null;
    const doc = body as Record<string, unknown>;
    if (!Array.isArray(doc.devices)) return null;
    return {
        sample_s: num_or_null(doc.sample_s) ?? 2,
        devices: doc.devices.map(parse_device).filter((row): row is DeviceSample => row !== null),
        ...parse_cloud_status(doc.cloud),
    };
}

// ── the readout ─────────────────────────────────────────────────────────────

export type DeviceTone = 'ok' | 'wait' | 'bad';

interface DeviceMeter {
    label: 'CPU' | 'RAM' | 'DISK' | 'BATT' | 'TEMP';
    /** `2.2/10`, `21.4/32 GB`, `884/995 GB`, `draining on AC` or `CPU`; `—` stands for a value not sampled yet. */
    text: string;
    /** How full the bar is, 0–100. */
    pct: number | null;
    /** What the percentage column says instead of `<pct>%`: a temperature (`88°C`). */
    pct_text?: string;
    warn: boolean;
    /** Past amber: red. A disk, a battery and a temperature have this step (module header). */
    bad?: true;
    /** The readout that shares this meter's row: GPU beside CPU, SWAP beside RAM, what is LEFT beside DISK. Absent where the device reports none. */
    side?: DeviceSide;
}

/**
 * A second readout on a meter's row, so a device stays two rows tall: the GPU's utilisation beside the CPU, swap
 * beside the memory it spills from. Text only (the row's one bar belongs to its meter); amber is its alarm.
 */
interface DeviceSide {
    label: 'GPU' | 'SWAP' | 'LEFT' | 'FULL';
    /** `38%`, or `24.1 GB`, or `24.1 GB · 429 MB/s` while swap is moving; `111 GB` of disk left; `1h 40m` of battery left, or to full. */
    text: string;
    warn: boolean;
    /** Red with its meter (`DeviceMeter.bad`). */
    bad?: true;
    /** Its clause of the row's sentence. */
    title: string;
}

/** A closed section's one alarm, drawn in its head: the worst disk, battery or temperature, and how many more there are. */
export interface DeviceFlag {
    /** `BATT 12% ↓ · COMPUTE-0 +2`: the number first, so a narrow rack clips the name and never the number. */
    text: string;
    /** Every alarm, worst first, as a sentence. */
    title: string;
    /** The worst of them is past its red line. */
    bad: boolean;
}

/** `unknown` until a check has read the machine (module header). */
export type DeviceKind = 'laptop' | 'desktop' | 'cloud' | 'unknown';
/** `off` is a rented machine nobody pays for now: there to start, and nothing is wrong with it. */
export type DeviceIconState = 'up' | 'connecting' | 'attention' | 'down' | 'off';

/** One device in the section's head (module header). */
export interface DeviceIcon {
    key: string;
    kind: DeviceKind;
    state: DeviceIconState;
    /** `COMPUTE-0, laptop: offline`, for the icon's tooltip and the head's label. */
    title: string;
}

export interface DeviceRow {
    key: string;
    label: string;
    tone: DeviceTone;
    /** Replaces the meters' meaning when set: `OFFLINE`, `CONNECTING`, `STALE`. */
    status: string | null;
    /** Empty when the device has nothing to show (down, or never sampled). */
    meters: DeviceMeter[];
    /** The sentence version, for `title` and `aria-label`. */
    title: string;
    /** What its name line adds while it is folded (module header). Null when the device reports nothing to open. */
    folded: DeviceFolded | null;
    /** Which agent holds it. Absent on a device that does not report it. */
    memory?: DeviceMemory;
    /** What kinds of work use its CPU. Absent on a device that does not report it. */
    causes?: DeviceCauses;
    /** What a compute host runs. Absent on a device that does not report it. */
    jobs?: DeviceJobs;
    /** Who holds this machine's resource lease. Absent on a device that does not report it. */
    lease?: DeviceLine;
    /** What this machine's test gate did. Absent on a device that does not report it. */
    test_gate?: DeviceLine;
    /** A rented machine's line and its START or STOP. Absent on every other device. */
    cloud?: CloudLine;
    /** A rented machine nothing samples (it is off, or on its way): the row is `cloud` alone, and it is no machine on the office's bench. */
    unsampled?: true;
}

/** A folded device's name line, after the name (module header). */
interface DeviceFolded {
    /** The busiest job running there: `NIGHTLY BUILD`, or this machine's largest cause: `BROWSERS 4.1`. */
    busiest: { text: string; title: string } | null;
    /** The readouts that need a look, each by the name its line has in the open device. */
    marks: { label: 'PROCESSES' | 'LEASE' | 'TESTS'; title: string }[];
}

/** One readout line of an open device. */
interface DeviceLine {
    /** The one line. The lease's: `GPU 17.2/22 · laya-lab golden 3.2 · nightly-build 14 — CLAUDE · label-open-work`, or `free`. */
    summary: string;
    /** The sentence version. */
    title: string;
    /** Drawn amber: something here needs a look. */
    warn: boolean;
}

/** This machine's CPU by cause: a bar and its three largest, or folded, the one that has taken over. */
export interface DeviceCauses {
    /** The bar: in the causes' fixed order, each a share of the whole machine, so what is empty is idle. */
    segments: { key: CauseKey; pct: number }[];
    /** The largest, each opening to the sessions it belongs to. */
    top: DeviceCause[];
    /** The largest cause while it uses over a quarter of the machine; null under that. */
    folded: DeviceCause | null;
    /** Every cause, for the tooltip. */
    title: string;
}

export interface DeviceCause {
    key: CauseKey;
    label: string;
    /** Cores: `4.1`. */
    text: string;
    title: string;
    /** The sessions it belongs to, then what belongs to none. */
    sessions: { key: string; label: string; text: string }[];
}

type JobTone = 'run' | 'held' | 'idle' | 'other';

interface DeviceJobRow {
    /** `<device>/<job>`: what an open job is remembered by. */
    key: string;
    status: string;
    label: string;
    /** `7.9 cores · 2.1 GB` */
    text: string;
    title: string;
    tone: JobTone;
    groups: { key: string; name: string; text: string; title: string; held: boolean }[];
}

interface DeviceJobs {
    /** `RUNNING NIGHTLY BUILD · PAUSED BENCH`, or `no active tasks`. An open device with job rows draws those instead. */
    summary: string;
    title: string;
    rows: DeviceJobRow[];
    /** Jobs past `JOB_ROWS`. */
    more: number;
    /** The read failed and nothing newer has come: no rows, and the summary says so. */
    failed?: boolean;
}

interface DeviceMemory {
    rows: { key: string; label: string; text: string; title: string }[];
    /** Sessions past `MEMORY_ROWS`, or past the plugin's own cap. */
    more: number;
    /** Agent processes no rack row owns; null when there are none. */
    orphans: { text: string; title: string } | null;
}

function pct_of(part: number | null, whole: number | null): number | null {
    if (part === null || whole === null || whole <= 0) return null;
    return Math.min(100, Math.max(0, Math.round((part / whole) * 100)));
}

/** GB with one decimal; a total drops a `.0` (`36`, `15.5`), a used value never does. */
function gb(bytes: number, trim: boolean): string {
    const text = (bytes / GIB).toFixed(1);
    return trim && text.endsWith('.0') ? text.slice(0, -2) : text;
}

/** `640 MB` under a gigabyte, `1.2 GB` from there. */
function memory_text(bytes: number): string {
    return bytes >= GIB ? `${(bytes / GIB).toFixed(1)} GB` : `${Math.round(bytes / MIB)} MB`;
}

function device_memory(memory: SessionMemory, labels: ReadonlyMap<string, string> | undefined): DeviceMemory {
    const shown = memory.sessions.slice(0, MEMORY_ROWS);
    return {
        rows: shown.map((row) => {
            const label = labels?.get(row.session) ?? row.session;
            const text = memory_text(row.rss);
            return { key: row.session, label, text, title: `${label}: ${text} resident across ${row.procs} processes` };
        }),
        more: memory.sessions.length - shown.length + memory.more,
        orphans:
            memory.orphans.procs === 0
                ? null
                : {
                      text: memory_text(memory.orphans.rss),
                      title: `${memory.orphans.procs} agent or MCP processes that no rack session owns`,
                  },
    };
}

/** Causes the open row names. The tooltip has the rest. */
const CAUSES_NAMED = 3;
/** A folded row names its largest cause past this share of the machine. */
export const CAUSE_FOLDED_PCT = 25;
/** Less than this reads `0.0`. */
const CAUSE_SHOWN_CORES = 0.05;

function device_causes(causes: CpuCauses, cores: number | null, labels: ReadonlyMap<string, string> | undefined): DeviceCauses {
    const drawn = causes.causes.filter((row) => row.cores >= CAUSE_SHOWN_CORES);
    const span = causes.window_s === null ? '' : `, last ${span_text(causes.window_s)}`;
    const unseen_cores = causes.unseen ?? 0;
    const words = causes.causes.map((row) => {
        const unseen = row.cause === 'other' && unseen_cores >= CAUSE_SHOWN_CORES ? ` (${unseen_cores.toFixed(1)} in no process)` : '';
        return `${CAUSES[row.cause][1]} ${row.cores.toFixed(1)}${unseen}`;
    });
    const top = drawn.slice(0, CAUSES_NAMED).map((row): DeviceCause => {
        const [label, name] = CAUSES[row.cause];
        const text = row.cores.toFixed(1);
        const rest = row.cores - row.sessions.reduce((sum, entry) => sum + entry.cores, 0);
        return {
            key: row.cause,
            label,
            text,
            title: `${name}: ${text} cores${span}`,
            sessions: [
                ...row.sessions
                    .filter((entry) => entry.cores >= CAUSE_SHOWN_CORES)
                    .map((entry) => ({
                        key: `session ${entry.session}`,
                        label: labels?.get(entry.session) ?? entry.session,
                        text: entry.cores.toFixed(1),
                    })),
                ...(rest >= CAUSE_SHOWN_CORES
                    ? [{ key: 'rest', label: row.more ? `no session, or ${row.more} more` : 'no session', text: rest.toFixed(1) }]
                    : []),
            ],
        };
    });
    const largest = drawn.at(0);
    return {
        segments: CAUSE_KEYS.flatMap((key) => {
            const row = drawn.find((entry) => entry.cause === key);
            return row && cores ? [{ key, pct: Math.round((row.cores / cores) * 1000) / 10 }] : [];
        }),
        top,
        folded: largest && cores && (largest.cores / cores) * 100 > CAUSE_FOLDED_PCT ? top[0] : null,
        title: `CPU by cause, in cores${span}: ${words.join(' · ')}`,
    };
}

/** `45s`, `45m`, `3h`, `2d`: an age as a short readout. */
export function span_text(seconds: number): string {
    const s = Math.max(0, seconds);
    if (s < 90) return `${Math.floor(s)}s`;
    if (Math.round(s / 60) < 60) return `${Math.round(s / 60)}m`;
    if (Math.round(s / 3600) < 36) return `${Math.round(s / 3600)}h`;
    return `${Math.round(s / 86_400)}d`;
}

const JOB_STATUS: Readonly<Record<JobState, string>> = { running: 'RUNNING', held: 'PAUSED', idle: 'IDLE' };
const JOB_TONES: Readonly<Record<JobState, JobTone>> = { running: 'run', held: 'held', idle: 'idle' };
const STATE_WORDS: Readonly<Record<JobState, string>> = {
    running: 'running: using CPU in the latest sample',
    held: 'paused: its worker processes are suspended',
    idle: 'idle: processes are present with little or no CPU activity',
};

function usage_text(cores: number, rss: number): string {
    return `${cores.toFixed(1)} cores · ${memory_text(rss)}`;
}

/** What PROCESSES counts, for its tooltip. */
const JOBS_NOTE = 'Live processes grouped by task; queued work is not shown.';

function device_jobs(device: string, jobs: HostJobs): DeviceJobs {
    if (jobs.error && !jobs.rows.length) {
        return {
            summary: 'unreadable',
            title: `Could not read what this host runs: ${jobs.error}. Retrying.`,
            rows: [],
            more: 0,
            failed: true,
        };
    }
    const busy = jobs.rows.filter((job) => job.key !== OTHER_JOB && job.state !== 'idle');
    const named = busy.slice(0, JOB_SUMMARY_ROWS).map((job) => `${JOB_STATUS[job.state]} ${job.label}`);
    const summary = named.length
        ? named.join(' · ') + (busy.length > named.length ? ` +${busy.length - named.length}` : '')
        : jobs.rows.length
          ? 'no active tasks'
          : 'no processes reported';
    const shown = jobs.rows.slice(0, JOB_ROWS);
    const window = jobs.window_s === null ? '' : ` over the last ${Math.round(jobs.window_s)} s`;
    return {
        summary,
        title: `What this host runs${window}: ${busy.length ? busy.map((job) => `${job.label} ${job.state}`).join(', ') : 'nothing busy'}. ${JOBS_NOTE}`,
        rows: shown.map((job) => {
            const other = job.key === OTHER_JOB;
            const age = job.age_s === null || other ? '' : `, up ${span_text(job.age_s)}`;
            const text = usage_text(job.cores, job.rss);
            return {
                key: `${device}/${job.key}`,
                status: other ? '' : JOB_STATUS[job.state],
                label: job.label,
                text,
                title:
                    `${job.label}: ${other ? 'everything no job claims' : STATE_WORDS[job.state]} · ${job.cores.toFixed(1)} cores, ` +
                    `${memory_text(job.rss)} across ${job.procs} process${job.procs === 1 ? '' : 'es'}${age}`,
                tone: other ? 'other' : JOB_TONES[job.state],
                groups: [
                    ...job.groups.map((group) => ({
                        key: group.name,
                        name: `${group.count}× ${group.name}`,
                        text: usage_text(group.cores, group.rss),
                        title:
                            `${group.count} ${group.name} process${group.count === 1 ? '' : 'es'}: ${STATE_WORDS[group.state]} · ` +
                            `${group.cores.toFixed(1)} cores, ${memory_text(group.rss)}`,
                        held: group.state === 'held',
                    })),
                    ...(job.groups_more
                        ? [
                              {
                                  key: '+more',
                                  name: `+${job.groups_more} more`,
                                  text: '',
                                  title: `${job.groups_more} smaller groups`,
                                  held: false,
                              },
                          ]
                        : []),
                ],
            };
        }),
        more: Math.max(jobs.rows.length - shown.length, 0),
    };
}

/** A slot's short name on the line: the slot names are the lease's ids, never shown raw. */
const SLOT_WORDS: Readonly<Record<LeaseSlot, string>> = { gpu: 'GPU', subscription_claude: 'CLAUDE', cpu: 'CPU' };
const UNIT_WORDS: Readonly<Record<string, string>> = { gb: 'GB', core: 'cores', holder: 'holder' };

/** One decimal, a whole number without its `.0`: `3.2`, `14`. */
function units_text(units: number): string {
    const text = units.toFixed(1);
    return text.endsWith('.0') ? text.slice(0, -2) : text;
}

function device_lease(lease: LeaseStatus): DeviceLine {
    const busy = lease.slots.filter((slot) => slot.holders.length > 0);
    const counted = (slot: LeaseStatus['slots'][number]) => slot.slot !== 'subscription_claude';
    const parts = busy.map((slot) => {
        const word = SLOT_WORDS[slot.slot];
        const head = counted(slot) ? `${word} ${units_text(slot.used)}/${units_text(slot.capacity)}` : word;
        const holders = slot.holders.filter((h) => h.holds).map((h) => (counted(slot) ? `${h.holder} ${units_text(h.units)}` : h.holder));
        return [head, ...holders, ...(slot.waiting ? [`${slot.waiting} waiting`] : [])].join(' · ');
    });
    const sentences = lease.slots.map((slot) => {
        const unit = UNIT_WORDS[slot.unit] ?? slot.unit;
        const held = slot.holders.map(
            (h) =>
                `${h.holder} (${h.legacy ? "an older checkout's Ollama lock" : `${units_text(h.units)} ${unit}, ${h.kind}${h.scheduled ? ', scheduled' : ''}`}` +
                `${h.age_s === null ? '' : `, ${span_text(h.age_s)}`}${h.holds ? '' : ', waiting'})`
        );
        return (
            `${SLOT_WORDS[slot.slot]} ${units_text(slot.used)} of ${units_text(slot.capacity)} ${unit}` +
            (held.length ? ` held by ${held.join(', ')}` : ' free')
        );
    });
    // Only a fresh mark is news (scheduled work is stepping aside for it); its age would re-render every poll.
    const live = lease.live.filter((mark) => mark.age_s < LIVE_QUIET_S).map((mark) => `${mark.name} live now: scheduled work steps aside`);
    const title = [
        `Resource lease: ${sentences.join('; ')}`,
        `night window ${lease.window.start}–${lease.window.end} ${lease.window.open ? 'open' : 'closed'}`,
        ...live,
    ].join(' · ');
    // A full budget slot (`DEVICE_WARN_PCT`), or any slot with work queued behind it.
    // One holder is what the subscription slot is for, so only a budget (GB, cores) can read as full.
    const warn = lease.slots.some(
        (slot) => slot.waiting > 0 || (counted(slot) && (pct_of(slot.used, slot.capacity) ?? 0) >= DEVICE_WARN_PCT)
    );
    return { summary: parts.length ? parts.join(' — ') : 'free', title, warn };
}

function device_test_gate(gate: TestGate): DeviceLine {
    if (gate.error !== null || gate.files === null) {
        const why = gate.error ?? 'no readout';
        return { summary: why, title: `Test gate: ${why}`, warn: true };
    }
    const span = gate.days === null ? '' : `, last ${gate.days} ${gate.days === 1 ? 'day' : 'days'}`;
    const off = gate.reuse_off === null ? [] : [`no pass is reused now: ${gate.reuse_off}`];
    const waits =
        gate.waited === null || gate.jobs === null
            ? []
            : [
                  `${gate.waited} of ${gate.jobs} queued jobs waited for a core${gate.waited && gate.waited_s ? `, ${span_text(gate.waited_s)} in all` : ''}`,
              ];
    if (gate.files === 0)
        return {
            summary: gate.reuse_off === null ? 'none asked for' : 'REUSE OFF',
            title: [`Test gate${span}: no test file asked for`, ...waits, ...off].join(' · '),
            warn: off.length > 0,
        };
    const shares: ReadonlyArray<readonly [string, number | null]> = [
        ['reused', gate.reused],
        ['ran', gate.ran],
        ['joined', gate.joined],
        ['left', gate.left],
    ];
    const drawn = shares.filter((share): share is readonly [string, number] => share[1] !== null && share[1] > 0);
    const saved = gate.saved_s ? ` (${span_text(gate.saved_s)} saved)` : '';
    const sentences: Readonly<Record<string, string>> = {
        reused: `reused a pass${saved}`,
        ran: 'ran',
        joined: 'were in another run',
        left: 'left for a later full run',
    };
    return {
        summary: [
            ...(off.length ? ['REUSE OFF'] : []),
            ...drawn.map(([word, count]) => `${Math.round(pct_of(count, gate.files) ?? 0)}% ${word}`),
            ...(gate.waited ? [`${gate.waited} waited`] : []),
        ].join(' · '),
        title: [
            `Test gate${span}: ${gate.files} test files asked for${gate.runs === null ? '' : ` in ${gate.runs} runs`}`,
            ...drawn.map(([word, count]) => `${count} ${sentences[word]}`),
            ...waits,
            ...off,
        ].join(' · '),
        warn: off.length > 0,
    };
}

/**
 * Swap moving this fast is named on the row: below it, paging is the background hum of any busy machine.
 * In plus out, bytes a second (`plugins/devices/devices_plugin/probe.py` owns what the rate is).
 */
export const SWAP_SHOWN_RATE = MIB;
/** Swap moving this fast turns amber: the machine is spending its time paging, and whatever runs on it crawls. */
export const SWAP_WARN_RATE = 32 * MIB;

/** The GPU beside the CPU: how busy the busiest one is. Its memory is in the sentence, not on the row. */
function gpu_side(device: DeviceSample): DeviceSide | null {
    if (device.gpu_pct === null) return null;
    const pct = Math.min(100, Math.round(device.gpu_pct));
    const memory =
        device.gpu_mem_used === null
            ? ''
            : device.gpu_mem_total === null
              ? `, ${memory_text(device.gpu_mem_used)} of memory in use`
              : `, ${gb(device.gpu_mem_used, false)}/${gb(device.gpu_mem_total, true)} GB of its memory in use`;
    return { label: 'GPU', text: `${pct}%`, warn: pct >= DEVICE_WARN_PCT, title: `GPU ${pct}% busy${memory}` };
}

/** Swap beside the memory: how much is out, and how fast it is moving once that is worth saying. */
function swap_side(device: DeviceSample): DeviceSide | null {
    // No total is a machine with no swap configured (Linux), or none allocated yet (macOS): nothing to read.
    if (device.swap_used === null || !device.swap_total) return null;
    const used = memory_text(device.swap_used);
    const rate = device.swap_rate ?? 0;
    const moving = rate >= SWAP_SHOWN_RATE ? `${memory_text(rate)}/s` : null;
    const warn = rate >= SWAP_WARN_RATE;
    return {
        label: 'SWAP',
        text: moving ? `${used} · ${moving}` : used,
        warn,
        title:
            `${used} of ${gb(device.swap_total, true)} GB swap used` +
            (moving ? `, ${moving} moving in and out${warn ? ': the machine is short of memory and is paging' : ''}` : ''),
    };
}

function cpu_meter(device: DeviceSample): DeviceMeter | null {
    if (device.cores === null && device.cpu_busy === null) return null;
    const busy = device.cpu_busy === null ? '—' : device.cpu_busy.toFixed(1);
    const pct = pct_of(device.cpu_busy, device.cores);
    const side = gpu_side(device);
    return {
        label: 'CPU',
        text: device.cores === null ? busy : `${busy}/${device.cores}`,
        pct,
        warn: pct !== null && pct >= DEVICE_WARN_PCT,
        ...(side ? { side } : {}),
    };
}

function ram_meter(device: DeviceSample): DeviceMeter | null {
    if (device.mem_total === null) return null;
    const used = device.mem_used === null ? '—' : gb(device.mem_used, false);
    const pct = pct_of(device.mem_used, device.mem_total);
    const side = swap_side(device);
    return {
        label: 'RAM',
        text: `${used}/${gb(device.mem_total, true)} GB`,
        pct,
        warn: pct !== null && pct >= DEVICE_WARN_PCT,
        ...(side ? { side } : {}),
    };
}

/** `640 MB`, `7.1 GB`, `111 GB`, `1.2 TB`: an amount of disk, a decimal kept only where it is a tenth of the number. */
function disk_amount(bytes: number): string {
    if (bytes >= DISK_TB) return `${(bytes / DISK_TB).toFixed(1)} TB`;
    if (bytes >= 10 * DISK_GB) return `${Math.round(bytes / DISK_GB)} GB`;
    if (bytes >= DISK_GB) return `${(bytes / DISK_GB).toFixed(1)} GB`;
    return `${Math.round(bytes / DISK_MB)} MB`;
}

/** `884/995 GB`, or `1.8/2 TB` from a terabyte up, so the column is no wider than memory's. */
function disk_text(disk: DeviceDisk): string {
    const used = disk.total - disk.free;
    if (disk.total < DISK_TB) return `${Math.round(used / DISK_GB)}/${Math.round(disk.total / DISK_GB)} GB`;
    const total = (disk.total / DISK_TB).toFixed(1);
    return `${(used / DISK_TB).toFixed(1)}/${total.endsWith('.0') ? total.slice(0, -2) : total} TB`;
}

/** What is left, as a share of the disk. Unrounded: the line a disk is drawn under is held against this. */
function disk_free_pct(disk: DeviceDisk): number {
    return (disk.free * 100) / disk.total;
}

/**
 * How full, rounded DOWN where every other percentage here rounds to nearest: a disk reads `100%` only when
 * nothing is left. Red is decided on this same number (`disk_bad`), so a row never reads `90%` in amber.
 * The sliver added before the floor is for binary fractions: a disk exactly nine tenths full is 90, not 89.
 */
function disk_used_pct(disk: DeviceDisk): number {
    return Math.min(100, Math.max(0, Math.floor(((disk.total - disk.free) * 100) / disk.total + 1e-9)));
}

function disk_bad(disk: DeviceDisk): boolean {
    return disk_used_pct(disk) >= 100 - DISK_BAD_FREE_PCT;
}

/** `disk 884/995 GB used (89%), 111 GB left`, and how old the reading is once that is worth saying. */
function disk_sentence(disk: DeviceDisk, cached = false): string {
    const aged = disk.age_s !== null && (cached || disk.age_s >= DISK_AGED_S) ? checked(disk.age_s) : '';
    return `disk ${disk_text(disk)} used (${disk_used_pct(disk)}%), ${disk_amount(disk.free)} left${aged}`;
}

/** The third meter, or null while the disk has room (module header). */
function disk_meter(disk: DeviceDisk): DeviceMeter | null {
    if (disk_free_pct(disk) >= DISK_SHOWN_FREE_PCT) return null;
    const bad = disk_bad(disk) ? ({ bad: true } as const) : {};
    const left = disk_amount(disk.free);
    return {
        label: 'DISK',
        text: disk_text(disk),
        pct: disk_used_pct(disk),
        warn: true,
        ...bad,
        side: { label: 'LEFT', text: left, warn: true, ...bad, title: `${left} left` },
    };
}

// ── a battery and a temperature, drawn only while worth a look (module header) ────

/** Draining while its charger is connected: the charger is losing to the load. */
function draining_on_ac(power: DevicePower): boolean {
    return power.status === 'discharging' && power.ac === true;
}

/** Whether a battery is worth a meter, and whether it is red: null while it is charged or charging past the line. */
export function battery_alarm(power: DevicePower): { bad: boolean } | null {
    const discharging = power.status === 'discharging';
    if (!discharging && power.pct >= BATT_SHOWN_PCT) return null;
    const charging = power.status === 'charging' || power.status === 'full';
    const bad = (!charging && power.pct <= BATT_BAD_PCT) || (draining_on_ac(power) && power.pct < BATT_SHOWN_PCT);
    return { bad };
}

/** The battery's direction, in the meter's words. */
function battery_words(power: DevicePower): string {
    if (draining_on_ac(power)) return 'draining on AC';
    if (power.status === 'discharging') return 'on battery';
    if (power.status === 'charging') return 'charging';
    if (power.status === 'full') return 'full';
    return power.ac ? 'on AC, holding' : 'holding';
}

/** `1h 40m`, `25m`: a time to empty or to full, near enough to read at a glance. */
function hours_text(hours: number): string {
    const minutes = Math.max(1, Math.round(hours * 60));
    return minutes < 60 ? `${minutes}m` : `${Math.floor(minutes / 60)}h${minutes % 60 ? ` ${minutes % 60}m` : ''}`;
}

/** How long until empty (draining) or full (charging), from the hour's slope; null without one. */
function battery_eta(power: DevicePower): DeviceSide | null {
    const rate = power.pct_per_h;
    if (rate === null || rate === 0) return null;
    if (rate < 0 && power.status === 'discharging') {
        const left = hours_text(power.pct / -rate);
        return { label: 'LEFT', text: left, warn: true, title: `about ${left} left at ${Math.abs(rate).toFixed(0)}% an hour` };
    }
    if (rate > 0 && power.status === 'charging') {
        const full = hours_text((100 - power.pct) / rate);
        return { label: 'FULL', text: full, warn: false, title: `full in about ${full} at ${rate.toFixed(0)}% an hour` };
    }
    return null;
}

/** `battery 41%, draining on AC at 9.5 W, about 2h left at 18% an hour`. */
function battery_sentence(power: DevicePower, cached = false): string {
    const flow = power.watts === null || power.watts === 0 ? '' : ` at ${Math.abs(power.watts).toFixed(1)} W`;
    const eta = cached ? null : battery_eta(power);
    return `battery ${Math.round(power.pct)}%, ${battery_words(power)}${flow}${eta ? `, ${eta.title}` : ''}`;
}

/** The BATT meter, or null while the battery has nothing to say (module header). */
function battery_meter(power: DevicePower): DeviceMeter | null {
    const alarm = battery_alarm(power);
    if (!alarm) return null;
    const bad = alarm.bad ? ({ bad: true } as const) : {};
    const eta = battery_eta(power);
    return {
        label: 'BATT',
        text: battery_words(power),
        pct: Math.round(power.pct),
        warn: true,
        ...bad,
        ...(eta ? { side: { ...eta, ...(eta.warn ? bad : {}) } } : {}),
    };
}

/** Which sensor is hot, and how hot: the CPU first, the pack where only it is. Null while both are cool. */
export function temp_alarm(thermal: DeviceThermal): { which: 'CPU' | 'BATT'; c: number; bad: boolean } | null {
    if (thermal.cpu_c !== null && thermal.cpu_c >= TEMP_SHOWN_C)
        return { which: 'CPU', c: thermal.cpu_c, bad: thermal.cpu_c >= TEMP_BAD_C };
    if (thermal.battery_c !== null && thermal.battery_c >= BATT_TEMP_SHOWN_C) {
        return { which: 'BATT', c: thermal.battery_c, bad: thermal.battery_c >= BATT_TEMP_BAD_C };
    }
    return null;
}

/** `CPU 88°C, battery 36°C`. */
function thermal_sentence(thermal: DeviceThermal): string {
    const parts = [
        ...(thermal.cpu_c === null ? [] : [`CPU ${Math.round(thermal.cpu_c)}°C`]),
        ...(thermal.battery_c === null ? [] : [`battery ${Math.round(thermal.battery_c)}°C`]),
    ];
    return parts.join(', ');
}

/** The TEMP meter, or null while the machine runs cool (module header). The bar is the reading out of 100 °C. */
function temp_meter(thermal: DeviceThermal): DeviceMeter | null {
    const alarm = temp_alarm(thermal);
    if (!alarm) return null;
    return {
        label: 'TEMP',
        text: alarm.which,
        pct: Math.min(100, Math.round(alarm.c)),
        pct_text: `${Math.round(alarm.c)}°C`,
        warn: true,
        ...(alarm.bad ? { bad: true as const } : {}),
    };
}

// ── the closed section's head ──────────────────────────────────────────────

interface Alarm {
    /** Red first, then a battery (it takes the machine down soonest), a temperature, a disk. */
    rank: number;
    /** Within a rank: lower is worse. */
    worse: number;
    /** The device's. Apart from the readings, because its own icon has already said it. */
    label: string;
    text: string;
    sentence: string;
}

const KIND_RANK = { BATT: 0, TEMP: 1, DISK: 2 } as const;

/** What is wrong with a device now. A failed check's readings are old, so they alarm nobody. */
function device_alarms(device: DeviceVitals): Alarm[] {
    if (device.vitals_failed) return [];
    const label = host_label(device.name);
    const alarms: Alarm[] = [];
    if (device.power) {
        const alarm = battery_alarm(device.power);
        const arrow = device.power.status === 'discharging' ? ' ↓' : device.power.status === 'charging' ? ' ↑' : '';
        if (alarm) {
            alarms.push({
                rank: (alarm.bad ? 0 : 3) + KIND_RANK.BATT,
                worse: device.power.pct,
                label,
                text: `BATT ${Math.round(device.power.pct)}%${arrow}`,
                sentence: battery_sentence(device.power),
            });
        }
    }
    if (device.thermal) {
        const alarm = temp_alarm(device.thermal);
        if (alarm) {
            alarms.push({
                rank: (alarm.bad ? 0 : 3) + KIND_RANK.TEMP,
                worse: -alarm.c,
                label,
                text: `${alarm.which === 'CPU' ? 'TEMP' : 'BATT'} ${Math.round(alarm.c)}°C`,
                sentence: thermal_sentence(device.thermal),
            });
        }
    }
    if (device.disk && disk_free_pct(device.disk) < DISK_SHOWN_FREE_PCT) {
        alarms.push({
            rank: (disk_bad(device.disk) ? 0 : 3) + KIND_RANK.DISK,
            worse: disk_free_pct(device.disk),
            label,
            text: `DISK ${disk_used_pct(device.disk)}%`,
            sentence: disk_sentence(device.disk),
        });
    }
    return alarms;
}

/** The closed section's alarm, or null while every device read so far is fine (module header). */
export function vitals_flag(state: VitalsState): DeviceFlag | null {
    const alarms = state.devices.flatMap(device_alarms).sort((a, b) => a.rank - b.rank || a.worse - b.worse);
    if (!alarms.length) return null;
    const [worst, ...more] = alarms;
    return {
        text: `${worst.text} · ${worst.label}${more.length ? ` +${more.length}` : ''}`,
        title: alarms.map((alarm) => `${alarm.label}: ${alarm.sentence}`).join(' · '),
        bad: worst.rank < 3,
    };
}

// ── the head's icons, open or closed (module header) ────────────────────────

/** What follows the device's name; an unknown kind is not worth a word beside its state. */
const KIND_WORDS: Readonly<Record<DeviceKind, string>> = {
    laptop: ', laptop',
    desktop: ', desktop',
    cloud: ', cloud machine',
    unknown: '',
};
const TONE_STATES: Readonly<Record<DeviceTone, DeviceIconState>> = { ok: 'up', wait: 'connecting', bad: 'down' };

/** Every device whose day of history holds a battery reading. */
function known_laptops(history: DevicesHistory | undefined): ReadonlySet<string> {
    return new Set(
        (history?.devices ?? []).filter((row) => row.power || row.series.battery.some((pct) => pct !== null)).map((row) => row.name)
    );
}

function device_kind(device: DeviceVitals, laptops: ReadonlySet<string>): DeviceKind {
    if (device.cloud) return 'cloud';
    if (device.power || laptops.has(device.name)) return 'laptop';
    return device.disk || device.thermal ? 'desktop' : 'unknown';
}

/** `words` say the state; an alarm on a device that is up takes both over. */
function device_icon(device: DeviceVitals, laptops: ReadonlySet<string>, state: DeviceIconState, words: string): DeviceIcon {
    const kind = device_kind(device, laptops);
    const alarms = state === 'up' ? device_alarms(device) : [];
    const said = alarms.length ? alarms.map((alarm) => alarm.sentence).join(', ') : words;
    return {
        key: device.name,
        kind,
        state: alarms.length ? 'attention' : state,
        title: `${host_label(device.name)}${KIND_WORDS[kind]}: ${said}`,
    };
}

/** One row, one icon: a device, a rented machine, or a rented machine that is sampled as a device. */
type DevicePlace<T> = { key: string; device: T; entry: CloudEntry | null } | { key: string; device: null; entry: CloudEntry };

/** Every device and every rented machine in its place (module header). */
function device_places<T extends { name: string; cloud?: true }>(
    devices: readonly T[],
    cloud: CloudStatus | undefined,
    now: number,
    refused?: CloudRefusal
): DevicePlace<T>[] {
    if (!cloud) return devices.map((device) => ({ key: device.name, device, entry: null }));
    const rented = devices.filter((device) => device.cloud);
    const places: DevicePlace<T>[] = devices.filter((device) => !device.cloud).map((device) => ({ key: device.name, device, entry: null }));
    const keys = new Set(places.map((place) => place.key));
    for (const entry of cloud_entries(cloud, now, refused)) {
        const { name } = entry.machine;
        // Two may share a name, and a device of the operator's own may have it: `CloudListSchema`.
        let key = name;
        for (let n = 2; keys.has(key); n += 1) key = `${name} ${n}`;
        keys.add(key);
        const at = rented.findIndex((device) => device.name === name);
        const device = at < 0 ? null : rented.splice(at, 1)[0];
        places.push(device ? { key, device, entry } : { key, device: null, entry });
    }
    // Sampled, and no longer in the list: it ended between the two reads.
    return [...places, ...rented.map((device) => ({ key: device.name, device, entry: null }))];
}

/** What a rented machine's state makes of its icon. `live` is as up as its samples say. */
const CLOUD_ICON_STATES: Readonly<Record<Exclude<CloudState, 'live'>, DeviceIconState>> = {
    off: 'off',
    launching: 'connecting',
    reclaiming: 'attention',
    stopping: 'connecting',
    failed: 'attention',
};

/** `sampled` is the icon its samples alone would draw; null for a machine nothing samples. */
function cloud_icon(key: string, { machine, line }: CloudEntry, sampled: DeviceIcon | null): DeviceIcon {
    const said = line.state === 'live' ? (sampled?.state ?? 'up') : CLOUD_ICON_STATES[line.state];
    const name = `${host_label(machine.name)}${KIND_WORDS.cloud}: `;
    const words = line.state === 'live' && sampled ? `, ${sampled.title.slice(name.length)}` : '';
    return {
        key,
        kind: 'cloud',
        state: line.warn && said === 'up' ? 'attention' : said,
        title: `${name}${line.words}${words}`,
    };
}

function place_icons<T extends { name: string; cloud?: true }>(
    state: { devices: readonly T[]; cloud?: CloudStatus },
    icon: (device: T) => DeviceIcon
): DeviceIcon[] {
    // No icon's words hold a time (`CloudLine.words`), so any clock does.
    const drawn = state.devices.map((device) => ({ name: device.name, cloud: device.cloud, icon: icon(device) }));
    return device_places(drawn, state.cloud, Date.now()).map(({ key, device, entry }) => {
        if (device === null) return cloud_icon(key, entry, null);
        return entry ? cloud_icon(key, entry, device.icon) : device.icon;
    });
}

/** The open section's icons, one per row of `device_rows`, in its order. */
export function device_icons(state: DevicesState, history?: DevicesHistory): DeviceIcon[] {
    const laptops = known_laptops(history);
    return place_icons(state, (device) => {
        const { tone, status } = device_tone(device, state.sample_s);
        return device_icon(device, laptops, TONE_STATES[tone], (status ?? (tone === 'wait' ? 'CONNECTING' : 'UP')).toLowerCase());
    });
}

/** The closed section's icons: what each device's last slow check found. */
export function vitals_icons(state: VitalsState, history?: DevicesHistory): DeviceIcon[] {
    const laptops = known_laptops(history);
    return place_icons(state, (device) => {
        if (device.vitals_failed) return device_icon(device, laptops, 'down', 'no answer at its last check');
        if (!device.disk && !device.power && !device.thermal) return device_icon(device, laptops, 'connecting', 'not checked yet');
        return device_icon(device, laptops, 'up', 'up at its last check');
    });
}

/** What the rack can see of a `/vitals` answer: its flag and its icons. Every answer that draws the same is one answer. */
export function vitals_signature(state: VitalsState | null): string {
    return state ? JSON.stringify([vitals_flag(state), vitals_icons(state)]) : '';
}

function checked(age_s: number | null): string {
    return age_s === null ? '' : `, checked ${span_text(age_s)} ago`;
}

function sentence(label: string, device: DeviceSample, meters: DeviceMeter[], status: string | null, cached: boolean): string {
    const parts = [label];
    if (device.os) parts.push(device.os);
    for (const meter of meters) {
        if (meter.label === 'DISK' || meter.label === 'BATT' || meter.label === 'TEMP') continue; // said below, drawn or not
        const pct = meter.pct === null ? '' : ` (${meter.pct}%)`;
        parts.push(meter.label === 'CPU' ? `${meter.text} cores busy${pct}` : `${meter.text} memory used${pct}`);
        if (meter.side) parts.push(meter.side.title);
    }
    const reading = (text: string, age_s: number | null = null) => (cached ? `last known ${text}${checked(age_s)}` : text);
    if (device.disk) parts.push(reading(disk_sentence(device.disk, cached)));
    if (device.power) parts.push(reading(battery_sentence(device.power, cached), device.power.age_s));
    if (device.thermal) parts.push(reading(thermal_sentence(device.thermal), device.thermal.age_s));
    if (status) parts.push(status.toLowerCase());
    if (device.error) parts.push(device.error);
    return parts.join(' · ');
}

/** The two sampled meters, or none for a device that is down. */
function sampled_meters(device: DeviceSample): DeviceMeter[] {
    return device.state === 'down' ? [] : [cpu_meter(device), ram_meter(device)].filter((m): m is DeviceMeter => m !== null);
}

/** How a device is, for its row's dot and its icon alike. */
function device_tone(device: DeviceSample, sample_s: number): { tone: DeviceTone; status: string | null } {
    if (device.state === 'down') return { tone: 'bad', status: 'OFFLINE' };
    if (sampled_meters(device).length === 0) return { tone: 'wait', status: 'CONNECTING' };
    if (device.state === 'connecting') return { tone: 'wait', status: null };
    const stale = device.age_s !== null && device.age_s > sample_s * DEVICE_STALE_INTERVALS;
    return stale ? { tone: 'wait', status: 'STALE' } : { tone: 'ok', status: null };
}

/** What a device says folded (module header), or null when it reports nothing to open. */
function device_folded(device: DeviceSample, row: Omit<DeviceRow, 'folded'>): DeviceFolded | null {
    if (!row.memory && !row.causes && !row.jobs && !row.lease && !row.test_gate) return null;
    const running = row.jobs ? (device.jobs?.rows ?? []).filter((job) => job.key !== OTHER_JOB && job.state === 'running') : [];
    const busiest = running.reduce<HostJob | null>((most, job) => (most && most.cores >= job.cores ? most : job), null);
    const cause = row.causes?.folded;
    return {
        busiest: busiest
            ? { text: busiest.label, title: `${busiest.label}: ${STATE_WORDS.running} · ${usage_text(busiest.cores, busiest.rss)}` }
            : cause
              ? { text: `${cause.label} ${cause.text}`, title: cause.title }
              : null,
        marks: [
            ...(row.jobs?.failed ? [{ label: 'PROCESSES' as const, title: row.jobs.title }] : []),
            ...(row.lease?.warn ? [{ label: 'LEASE' as const, title: row.lease.title }] : []),
            ...(row.test_gate?.warn ? [{ label: 'TESTS' as const, title: row.test_gate.title }] : []),
        ],
    };
}

/** The row of a rented machine nothing samples. */
function cloud_row(key: string, { machine, line }: CloudEntry): DeviceRow {
    const label = host_label(machine.name);
    const tone: DeviceTone = line.state === 'live' ? 'ok' : line.state === 'failed' ? 'bad' : 'wait';
    return { key, label, tone, status: null, meters: [], title: `${label} · ${line.title}`, folded: null, cloud: line, unsampled: true };
}

/** One row per device, in the plugin's order (this machine first), then the rented machines. `labels` turns a session
 *  name into what its rack row calls it; `now` is what a rented machine's times are counted from. */
export function device_rows(state: DevicesState, labels?: ReadonlyMap<string, string>, now: number = Date.now()): DeviceRow[] {
    return device_places(state.devices, state.cloud, now, state.cloud_refused).map(({ key, device, entry }) => {
        if (device === null) return cloud_row(key, entry);
        const label = host_label(device.name);
        const cached = device.state === 'down' || device.vitals_failed === true;
        const meters = sampled_meters(device);
        if (!cached) {
            const disk = device.disk && disk_meter(device.disk);
            const battery = device.power && battery_meter(device.power);
            const temp = device.thermal && temp_meter(device.thermal);
            if (disk) meters.push(disk);
            if (battery) meters.push(battery);
            if (temp) meters.push(temp);
        }
        const { tone, status } = device_tone(device, state.sample_s);
        const title = [sentence(label, device, meters, status, cached), ...(entry ? [entry.line.title] : [])].join(' · ');
        const row: Omit<DeviceRow, 'folded'> = { key, label, tone, status, meters, title };
        if (device.session_memory && device.state !== 'down') row.memory = device_memory(device.session_memory, labels);
        if (device.cpu_causes && device.state !== 'down') row.causes = device_causes(device.cpu_causes, device.cores, labels);
        if (device.jobs && device.state !== 'down') row.jobs = device_jobs(device.name, device.jobs);
        if (device.lease && device.state !== 'down') row.lease = device_lease(device.lease);
        if (device.test_gate && device.state !== 'down') row.test_gate = device_test_gate(device.test_gate);
        if (entry) row.cloud = entry.line;
        return { ...row, folded: device_folded(device, row) };
    });
}

/** Everything the section draws; equal signatures re-render nothing. */
export function devices_signature(state: DevicesState | null): string {
    return state
        ? JSON.stringify([
              device_rows(state),
              device_icons(state),
              state.devices
                  .filter((row) => row.local)
                  .map((row) => ({
                      sessions: row.session_memory?.sessions,
                      stale: (row.session_memory?.age_s ?? 0) > 30,
                  })),
          ])
        : '';
}
