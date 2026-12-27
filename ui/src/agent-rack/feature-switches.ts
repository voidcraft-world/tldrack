/**
 * Several bridge switches from one read of `GET /features`: which of `keys` are on. What a switch says, and how often it is
 * reread: owned by `feature-switch.ts` — see the note there. A file of its own, so a page that reads one switch loads no more.
 *
 * Users: the findings page's tabs (`findings-page/section-switches.ts`) and the rack's panel of counts (`review-counts.ts`).
 *
 * Free of the DOM, like `devices-client.ts`: it runs under bare `node --test`.
 */
import { FEATURES_ROUTE, FEATURE_SWITCH_POLL_MS, feature_switch_on, features_body } from './feature-switch.ts';
import { create_plugin_poller, fetch_plugin_state, type PluginPoller } from './plugin-poller.ts';
import type { BaseUrl, PollerIoDeps } from './worktree-client.ts';

export interface FeatureSwitchesDeps extends PollerIoDeps {
    base_url: BaseUrl;
    /** The switches' keys in `GET /features`. */
    keys: readonly string[];
    on_change: () => void;
    /** The page is on screen; read every tick. */
    wanted: () => boolean;
}

/** `state()` is the keys that are on: null until the bridge has answered once, and a failed read keeps the last answer. */
export function create_feature_switches(deps: FeatureSwitchesDeps): PluginPoller<string[]> {
    const poller: PluginPoller<string[]> = create_plugin_poller<string[]>({
        ...deps,
        fetch: async (do_fetch) => {
            const view = await fetch_plugin_state(deps.base_url, FEATURES_ROUTE, features_body, do_fetch);
            return view === null ? poller.state() : deps.keys.filter((key) => feature_switch_on(view, key));
        },
        signature: (state) => JSON.stringify(state),
        poll_interval_ms: FEATURE_SWITCH_POLL_MS,
    });
    return poller;
}
