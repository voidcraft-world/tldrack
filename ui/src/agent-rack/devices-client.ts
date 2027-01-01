/**
 * The rack's read of `GET /plugin/devices/state`: the DEVICES section's CPU and memory per machine, and this
 * machine's resource lease (`device-readout.ts` `DeviceLease`).
 *
 * Polled only while the section is OPEN and the rack is on screen (each owner's `wanted`), because
 * the plugin samples only while it is being read: a closed section is what lets this machine's sampler
 * and the compute hosts' ssh streams wind down (`plugins/devices/devices_plugin/sampler.py`).
 *
 * While the section is CLOSED, a second and far slower read takes its place: `GET /plugin/devices/vitals`, every
 * device's disk, battery and temperature, which starts no sampler. It is what lets a closed section still say a
 * disk is low, a battery is draining or a laptop is hot (`device-readout.ts` `vitals_flag`). Open, the first
 * read's rows carry the same readouts, so only one of the two is ever wanted.
 *
 * A third read, `GET /plugin/devices/history`, runs once a minute while the rack is on screen, open or closed:
 * the day of points the office draws as graphs (`device-history.ts`). It starts no check and no sampler.
 *
 * One write: START and STOP of a rented machine (`handle_cloud_action`). The operator's money, so it carries the decision
 * secret, and nothing here ever sends it twice.
 *
 * Free of the DOM, like `dev-services-client.ts`: every rack payload owner loads it.
 */
import { CLOUD_ROUTES, CLOUD_VERBS, type CloudVerb } from '@tldrack/schemas/cloud-host.ts';

import {
    devices_signature,
    parse_devices,
    parse_vitals,
    vitals_signature,
    type DevicesState,
    type VitalsState,
} from '../engine/terminal/device-readout.ts';
import type { CloudRefusal } from '../engine/terminal/cloud-readout.ts';
import { history_signature, parse_devices_history, type DevicesHistory } from '../engine/terminal/device-history.ts';
import { decision_secret_cache, with_decision_secret } from './decision-secret.ts';
import { post_with_secret } from './lead-client.ts';
import { create_plugin_poller, fetch_plugin_state, type PluginPoller } from './plugin-poller.ts';
import { press_fate } from './press-fate.ts';
import { local_fetch } from '../engine/terminal/local-network-gate.ts';
import type { BaseUrl, FetchImpl, PollerIoDeps } from './worktree-client.ts';

/** A little over the plugin's 2 s sample, so most polls carry a fresh one. */
export const DEVICES_POLL_MS = 3000;

export function fetch_devices(base_url: BaseUrl, fetch_impl?: FetchImpl): Promise<DevicesState | null> {
    return fetch_plugin_state(base_url, '/plugin/devices/state', parse_devices, fetch_impl);
}

export interface DevicesPollerDeps extends PollerIoDeps {
    base_url: BaseUrl;
    on_change: () => void;
    /** Section open AND the rack on screen (closed, for the disks' poller); read every tick. */
    wanted: () => boolean;
    poll_interval_ms?: number;
}

export type DevicesPoller = PluginPoller<DevicesState>;

export function create_devices_poller(deps: DevicesPollerDeps): DevicesPoller {
    return create_plugin_poller({
        ...deps,
        fetch: (do_fetch) => fetch_devices(deps.base_url, do_fetch),
        signature: devices_signature,
        poll_interval_ms: deps.poll_interval_ms ?? DEVICES_POLL_MS,
    });
}

// ── the slow readings, while the section is closed ──────────────────────────

/**
 * How soon the page sees a reading, not how often a device is checked: the plugin renews a closed section's
 * readings on its own, slower clock (`plugins/devices/devices_plugin/vitals.py`), and this GET only reads them.
 */
export const DEVICES_VITALS_POLL_MS = 60_000;

export function fetch_devices_vitals(base_url: BaseUrl, fetch_impl?: FetchImpl): Promise<VitalsState | null> {
    return fetch_plugin_state(base_url, '/plugin/devices/vitals', parse_vitals, fetch_impl);
}

export type DevicesVitalsPoller = PluginPoller<VitalsState>;

/** `deps.wanted` is section CLOSED and the rack on screen: the mirror of `create_devices_poller`'s. */
export function create_devices_vitals_poller(deps: DevicesPollerDeps): DevicesVitalsPoller {
    return create_plugin_poller({
        ...deps,
        fetch: (do_fetch) => fetch_devices_vitals(deps.base_url, do_fetch),
        signature: vitals_signature,
        poll_interval_ms: deps.poll_interval_ms ?? DEVICES_VITALS_POLL_MS,
    });
}

// ── the day's graphs ────────────────────────────────────────────────────────

/** A minute: the closed section's check runs every five, the open one's every minute, so a faster read sees nothing new. */
export const DEVICES_HISTORY_POLL_MS = 60_000;

export function fetch_devices_history(base_url: BaseUrl, fetch_impl?: FetchImpl): Promise<DevicesHistory | null> {
    return fetch_plugin_state(base_url, '/plugin/devices/history', parse_devices_history, fetch_impl);
}

export type DevicesHistoryPoller = PluginPoller<DevicesHistory>;

/** `deps.wanted` is the rack on screen, the section open or not: the office draws these either way. */
export function create_devices_history_poller(deps: DevicesPollerDeps): DevicesHistoryPoller {
    return create_plugin_poller({
        ...deps,
        fetch: (do_fetch) => fetch_devices_history(deps.base_url, do_fetch),
        signature: history_signature,
        poll_interval_ms: deps.poll_interval_ms ?? DEVICES_HISTORY_POLL_MS,
    });
}

// ── START and STOP of a rented machine ──────────────────────────────────────

/** How long a refused press stays on its row: time to read it, and gone before it is about another day. */
export const CLOUD_REFUSAL_MS = 120_000;

/** Press `verb` once. Null once its command runs, else what to tell the operator. */
export async function press_cloud(
    base_url: BaseUrl,
    verb: CloudVerb,
    fetch_impl: FetchImpl = (...args) => local_fetch(...args)
): Promise<string | null> {
    const sent = await with_decision_secret(
        decision_secret_cache(base_url, fetch_impl),
        (secret) => post_with_secret(base_url(CLOUD_ROUTES[verb]), {}, secret, fetch_impl),
        (result) => result.status === 403
    );
    const word = verb.toUpperCase();
    if (!sent.ok) return `${word} was not sent: ${sent.error}`;
    const { status, body } = sent.result;
    const error = (body as { error?: unknown } | null)?.error;
    const words = typeof error === 'string' && error ? error.slice(0, 240) : null;
    const fate = press_fate(status, words !== null);
    if (fate === 'landed') return null;
    if (fate === 'unknown') return `${word}: the bridge did not answer, so it may be running. DEVICES shows it once it is read again`;
    return `${word} refused: ${words ?? `bridge responded ${status}`}`;
}

/** What a rack payload owner hands `handle_cloud_action`. */
export interface CloudActionDeps {
    base_url: BaseUrl;
    /** Draw this on the pressed row (`DevicesState.cloud_refused`); null clears what an earlier press left there. */
    show_refusal: (refusal: CloudRefusal | null) => void;
    /** Re-read the section, so a press shows at once. */
    refresh_devices: () => void;
    fetch_impl?: FetchImpl;
}

/** `'cloud'`, for any rack payload owner: `value` is the verb. False for any other action, like `plan-client.ts::handle_plan_action`. */
export function handle_cloud_action(action: string, value: unknown, deps: CloudActionDeps): boolean {
    if (action !== 'cloud') return false;
    const verb = CLOUD_VERBS.find((known) => known === value);
    if (verb) {
        deps.show_refusal(null);
        void press_cloud(deps.base_url, verb, deps.fetch_impl).then((text) => {
            if (text) deps.show_refusal({ verb, text });
            deps.refresh_devices();
        });
    }
    return true;
}

// ── open / closed, per device ───────────────────────────────────────────────

const OPEN_KEY = 'tldrack:rack-devices-open';

/** Open unless this device closed it. Storage can throw (private window, blocked site data). */
export function read_devices_open(storage: Pick<Storage, 'getItem'> | null = default_storage()): boolean {
    try {
        return storage?.getItem(OPEN_KEY) !== '0';
    } catch {
        return true;
    }
}

export function write_devices_open(open: boolean, storage: Pick<Storage, 'setItem'> | null = default_storage()): void {
    try {
        storage?.setItem(OPEN_KEY, open ? '1' : '0');
    } catch {
        // The toggle still works for this page's lifetime; it just will not be remembered.
    }
}

function default_storage(): Storage | null {
    try {
        return typeof localStorage === 'undefined' ? null : localStorage;
    } catch {
        return null;
    }
}
