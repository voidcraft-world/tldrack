/**
 * A rented machine in DEVICES, as text: its one line, its START or STOP, and its icon's words. The wire, and what each
 * state means: owned by `schemas/src/cloud-host.ts` — see the note there. The rows and the icons these join, for a
 * machine that is sampled and for one that is not: `device-readout.ts`.
 *
 *     LIVE 42m · $0.61/h · $1.10 of $5
 *
 * ── WHAT IS NOT KNOWN IS SAID ───────────────────────────────────────────────
 * It costs money, so a price or a sum that is missing reads `$—` and never disappears, and a readout whose newest read
 * failed says how old it is, in amber.
 *
 * ── ONE START AND ONE STOP ──────────────────────────────────────────────────
 * The operator's commands take no argument, so they are not a machine's: the first machine that is off carries START
 * and the first that is not carries STOP. A press that runs already shows on that machine, before `list` says so.
 * Each button takes two presses (`agent-rack/DeviceCloudLine.vue`), and an armed START names the most it can cost: what
 * is left of the limit, or that the limit is not known. Holding a start to that is the operator's command's to do.
 *
 * Pure: the clock is an argument.
 */
import { CloudStatusSchema, type CloudMachine, type CloudState, type CloudStatus, type CloudVerb } from '@tldrack/schemas/cloud-host.ts';

export interface CloudButton {
    verb: CloudVerb;
    label: string;
    /** What it says after the first press. */
    armed: string;
    title: string;
    /** Why it cannot be pressed now; null when it can. */
    blocked: string | null;
}

/** What a rented machine's row adds to a device's. */
export interface CloudLine {
    /** The state it is drawn in: `list`'s, or what a running press is bringing. */
    state: CloudState;
    /** `LIVE 42m · $0.61/h · $1.10 of $5` */
    text: string;
    warn: boolean;
    title: string;
    /** Under the line: why the last press was refused or failed, or why START is off. */
    note: { text: string; warn: boolean } | null;
    /** Null on a machine whose button another one carries (module header). */
    button: CloudButton | null;
    /** The icon's words: no time in them, because a closed section is read once a minute. */
    words: string;
}

/** A press the bridge did not take, for the row it was made on. Kept by the payload owner (`devices-client.ts`), never on the wire. */
export interface CloudRefusal {
    verb: CloudVerb;
    text: string;
}

export interface CloudEntry {
    machine: CloudMachine;
    line: CloudLine;
}

/** Stands in where `list` names no machine, so there is a row to press START on. */
const NO_MACHINE: CloudMachine = {
    name: 'cloud',
    provider: null,
    state: 'off',
    type: null,
    region: null,
    ssh: null,
    started_at: null,
    ends_at: null,
    reclaim_at: null,
    usd_per_h: null,
    usd_spent: null,
};

/** The body's `cloud`, or nothing to spread: absent, or not a shape this page knows (it only ever gains keys). */
export function parse_cloud_status(raw: unknown): { cloud?: CloudStatus } {
    if (raw === null || raw === undefined) return {};
    const parsed = CloudStatusSchema.safeParse(raw);
    return parsed.success ? { cloud: parsed.data } : {};
}

/** `$5`, `$1.10`, `<$0.01`, or `$—` when it is not known. */
function usd(amount: number | null): string {
    if (amount === null) return '$—';
    if (amount > 0 && amount < 0.01) return '<$0.01';
    const text = amount.toFixed(2);
    return `$${text.endsWith('.00') ? text.slice(0, -3) : text}`;
}

/** `42m`, `1h 40m`, whole minutes gone by: a readout that changes once a minute redraws once a minute. */
function minutes_text(seconds: number): string {
    const minutes = Math.floor(Math.max(0, seconds) / 60);
    if (minutes < 1) return '<1m';
    return minutes < 60 ? `${minutes}m` : `${Math.floor(minutes / 60)}h${minutes % 60 ? ` ${minutes % 60}m` : ''}`;
}

/** `1m 42s` under ten minutes, for what is over in a few: a boot, and the countdown to a reclaim. */
function seconds_text(seconds: number): string {
    const s = Math.floor(Math.max(0, seconds));
    if (s >= 600) return minutes_text(s);
    return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}

/** Seconds from `at` to `now`, negative while it is still to come; null without a time. */
function seconds_since(at: string | null, now: number): number | null {
    return at === null ? null : (now - Date.parse(at)) / 1000;
}

function drawn_state(machine: CloudMachine, cloud: CloudStatus, first_off: boolean): CloudState {
    const running = cloud.action?.state === 'running' ? cloud.action.verb : null;
    if (running === 'start' && machine.state === 'off' && first_off) return 'launching';
    if (running === 'stop' && machine.state !== 'off') return 'stopping';
    return machine.state;
}

/** `LIVE 42m`, `LAUNCHING 1m 12s`, `RECLAIMING in 1m 42s`. */
function state_text(state: CloudState, machine: CloudMachine, cloud: CloudStatus, now: number): string {
    const up = seconds_since(machine.started_at, now);
    if (state === 'live') return up === null ? 'LIVE' : `LIVE ${minutes_text(up)}`;
    if (state === 'launching') {
        const pressed = cloud.action?.verb === 'start' && cloud.action.state === 'running' ? cloud.action.age_s : null;
        const since = up ?? pressed;
        return since === null ? 'LAUNCHING' : `LAUNCHING ${seconds_text(since)}`;
    }
    if (state === 'reclaiming') {
        const left = seconds_since(machine.reclaim_at, now);
        return left === null ? 'RECLAIMING' : left >= 0 ? 'RECLAIMING now' : `RECLAIMING in ${seconds_text(-left)}`;
    }
    return state.toUpperCase();
}

function at_limit(cloud: CloudStatus): boolean {
    return cloud.usd_limit !== null && cloud.usd_total !== null && cloud.usd_total >= cloud.usd_limit;
}

function spend_text(cloud: CloudStatus): string {
    return cloud.usd_limit === null ? `${usd(cloud.usd_total)} spent` : `${usd(cloud.usd_total)} of ${usd(cloud.usd_limit)}`;
}

/** The most a start can cost: what is left of the limit, rounded up to a cent. Null while the limit or the spend is not known. */
function most_it_can_cost(cloud: CloudStatus): number | null {
    if (cloud.usd_limit === null || cloud.usd_total === null) return null;
    // The sliver taken off is for binary fractions: 5 − 1.1 is 3.90, not 3.91.
    return Math.ceil((cloud.usd_limit - cloud.usd_total) * 100 - 1e-6) / 100;
}

function start_button(cloud: CloudStatus): CloudButton {
    const most = most_it_can_cost(cloud);
    const cost = most === null ? 'the limit on what it can cost is not known' : `it can cost up to ${usd(most)}`;
    const refused = cloud.can_start
        ? null
        : (cloud.why_not ?? (cloud.age_s === null ? 'not read yet' : 'your list command allows no start'));
    return {
        verb: 'start',
        label: 'START',
        armed: most === null ? 'START: LIMIT NOT KNOWN?' : `START: UP TO ${usd(most)}?`,
        title: `Start a rented machine: ${cost}. Press twice`,
        blocked: refused ?? (at_limit(cloud) ? `the limit of ${usd(cloud.usd_limit)} is spent` : null),
    };
}

function cloud_button(state: CloudState, cloud: CloudStatus, carries: boolean): CloudButton | null {
    if (!carries) return null;
    const running = cloud.action?.state === 'running' ? `${cloud.action.verb} is still running` : null;
    const button: CloudButton =
        state === 'off'
            ? start_button(cloud)
            : { verb: 'stop', label: 'STOP', armed: 'STOP?', title: 'Stop the rented machine. Press twice', blocked: null };
    return { ...button, blocked: running ?? button.blocked };
}

function cloud_note(state: CloudState, cloud: CloudStatus, button: CloudButton | null, refused?: CloudRefusal): CloudLine['note'] {
    if (button === null) return null;
    // Once the button is the other verb's, the machine moved on and the refusal is old news.
    if (refused?.verb === button.verb) return { text: refused.text, warn: true };
    const { action } = cloud;
    // A failed press is news while the machine is still where the press found it.
    const stuck = action?.verb === 'start' ? state === 'off' || state === 'failed' : state !== 'off';
    if (action?.state === 'failed' && stuck) {
        const why = action.error ? `: ${action.error}` : '';
        return { text: `${action.verb.toUpperCase()} failed ${minutes_text(action.age_s)} ago${why}`, warn: true };
    }
    return button.verb === 'start' && button.blocked ? { text: button.blocked, warn: false } : null;
}

function cloud_line(
    machine: CloudMachine,
    cloud: CloudStatus,
    now: number,
    first: { off: boolean; up: boolean },
    refused?: CloudRefusal
): CloudLine {
    const state = drawn_state(machine, cloud, first.off);
    const button = cloud_button(state, cloud, first.off || first.up);
    const note = cloud_note(state, cloud, button, refused);
    const unread = cloud.age_s === null;
    const price = state === 'off' ? [] : [`${usd(machine.usd_per_h)}/h`];
    const old = cloud.error === null || cloud.age_s === null ? [] : [`read ${minutes_text(cloud.age_s)} ago`];
    const money = [...price, spend_text(cloud)];
    const text = unread
        ? cloud.error === null
            ? 'NOT READ YET'
            : 'NOT READ'
        : [state_text(state, machine, cloud, now), ...money, ...old].join(' · ');
    const about = [machine.type, machine.region, machine.provider].filter((part) => part !== null);
    const failed = cloud.error === null ? [] : [`the newest read failed: ${cloud.error}`];
    const ends = state === 'live' && machine.ends_at !== null ? seconds_since(machine.ends_at, now) : null;
    return {
        state,
        text,
        warn: state === 'reclaiming' || state === 'failed' || cloud.error !== null || at_limit(cloud),
        title: [
            text,
            ...(about.length ? [about.join(', ')] : []),
            ...(machine.usd_spent === null ? [] : [`${usd(machine.usd_spent)} on this machine`]),
            ...(ends !== null && ends < 0 ? [`ends by itself in ${minutes_text(-ends)}`] : []),
            ...failed,
            ...(note ? [note.text] : []),
        ].join(' · '),
        note,
        button,
        words: unread ? 'not read yet' : [state, ...money, ...failed].join(', '),
    };
}

/** Every rented machine with its line, in `list`'s order; a stand-in that is off where it names none. */
export function cloud_entries(cloud: CloudStatus | undefined, now: number, refused?: CloudRefusal): CloudEntry[] {
    if (!cloud) return [];
    const machines = cloud.machines.length ? cloud.machines : [NO_MACHINE];
    const first_off = machines.findIndex((machine) => machine.state === 'off');
    const first_up = machines.findIndex((machine) => machine.state !== 'off');
    return machines.map((machine, i) => ({
        machine,
        line: cloud_line(machine, cloud, now, { off: i === first_off, up: i === first_up }, refused),
    }));
}
