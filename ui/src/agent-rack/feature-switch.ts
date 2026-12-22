/**
 * One bridge switch, read the way an experimental rack section needs it: `GET /features` (the rows the Settings page
 * draws, `bridge/tldrack/features.py`) read down to whether ONE key is on.
 *
 * An experimental part is off until the operator switches it on, and while it is off its section must not exist and
 * must not ask its own routes anything. So the section asks this first, and its own route only while this says on.
 * Off, absent (a bridge that does not know the key: older, or from before the switch) or no list is no. A failed
 * read keeps the last answer: a bridge that hiccups does not fold an open section.
 *
 * It reads the one row itself rather than through `settings/features-client.ts` `parse_features`, so the lazy chunk
 * of a rack section does not drag the Settings page's schema and request chain into the rack's preload list; a test
 * holds the two readings together (`tests/unit/shared-memory.test.ts`).
 *
 * Users: the MEMORY section (`shared-memory-client.ts`, key `shared_memory`), SCRIPT RUNS with the launch's
 * RUNNER choice (`script-runs-client.ts`, key `script_runner`), and the PLANS page, which reads that same key for
 * LEAD+RUNNER and `adversarial_review` for a run's reviews on its own poll (`read_feature_switches`).
 *
 * Free of the DOM, like `devices-client.ts`: it runs under bare `node --test`.
 */
import { create_plugin_poller, fetch_plugin_state, type PluginPoller } from './plugin-poller.ts';
import type { BaseUrl, FetchImpl, PollerIoDeps } from './worktree-client.ts';

const FEATURES_ROUTE = '/features';

/**
 * How soon a rack section notices its switch moved on the Settings page. Coming back to the rack rereads it at once
 * (`page-return.ts`), which is how a switch flipped in another tab usually arrives; this is the backstop.
 */
export const FEATURE_SWITCH_POLL_MS = 30_000;

/** A `/features` body whose envelope holds a row list, or null: an answer that is not one keeps the last. */
function features_body(body: unknown): { features: unknown[] } | null {
    const rows = typeof body === 'object' && body !== null ? (body as { features?: unknown }).features : undefined;
    return Array.isArray(rows) ? { features: rows } : null;
}

/** Is `key` on? Only a row that says so: off, absent (a bridge that does not know the key) or no list is no. */
export function feature_switch_on(body: unknown, key: string): boolean {
    const row = features_body(body)?.features.find(
        (candidate) => typeof candidate === 'object' && candidate !== null && (candidate as { key?: unknown }).key === key
    );
    return (row as { on?: unknown } | undefined)?.on === true;
}

/** One read of `GET /features` for several keys: which are on, or null for no answer, which the caller reads as its last
 *  one (file header). For a page with a poll of its own; a rack section takes `create_feature_switch`. */
export async function read_feature_switches<Key extends string>(
    base_url: BaseUrl,
    keys: readonly Key[],
    fetch_impl?: FetchImpl
): Promise<Record<Key, boolean> | null> {
    const view = await fetch_plugin_state(base_url, FEATURES_ROUTE, features_body, fetch_impl);
    return view === null ? null : (Object.fromEntries(keys.map((key) => [key, feature_switch_on(view, key)])) as Record<Key, boolean>);
}

/** The same for one key. */
export async function read_feature_switch(base_url: BaseUrl, key: string, fetch_impl?: FetchImpl): Promise<boolean | null> {
    return (await read_feature_switches(base_url, [key], fetch_impl))?.[key] ?? null;
}

export interface FeatureSwitchDeps extends PollerIoDeps {
    base_url: BaseUrl;
    /** The switch's key in `GET /features`. */
    key: string;
    on_change: () => void;
    /** The page is on screen; read every tick. */
    wanted: () => boolean;
    poll_interval_ms?: number;
}

export type FeatureSwitch = PluginPoller<boolean>;

/** `GET /features`, read down to the one answer a section needs. A failed read keeps the last answer (file header). */
export function create_feature_switch(deps: FeatureSwitchDeps): FeatureSwitch {
    const poller: FeatureSwitch = create_plugin_poller<boolean>({
        ...deps,
        fetch: async (do_fetch) => (await read_feature_switch(deps.base_url, deps.key, do_fetch)) ?? poller.state(),
        signature: (on) => (on === true ? 'on' : 'off'),
        poll_interval_ms: deps.poll_interval_ms ?? FEATURE_SWITCH_POLL_MS,
    });
    return poller;
}
