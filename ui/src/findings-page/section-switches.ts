/**
 * Which of the page's switches are on, for as long as the page is mounted. One read of `GET /features` answers for all of
 * them. What a switch says, and how often it is reread: owned by `agent-rack/feature-switch.ts` — see the note there.
 * Resting while hidden, and reading at once when the operator comes back: owned by `agent-rack/page-return.ts` — see the
 * note there.
 */
import { onBeforeUnmount, onMounted, ref, type Ref } from 'vue';

import { FEATURES_ROUTE, FEATURE_SWITCH_POLL_MS, feature_switch_on, features_body } from '../agent-rack/feature-switch.ts';
import { watch_page_return } from '../agent-rack/page-return.ts';
import { create_plugin_poller, fetch_plugin_state, type PluginPoller } from '../agent-rack/plugin-poller.ts';
import type { BaseUrl } from '../agent-rack/worktree-client.ts';

export interface SectionSwitches {
    /** The keys that are on. Null until the bridge has answered once; a later failed read keeps the last answer. */
    on: Ref<readonly string[] | null>;
    /** The first read came back, with or without an answer: until then the page claims nothing. */
    asked: Ref<boolean>;
    /** Read them now: a section says that its own went off. */
    reread: () => void;
}

export function use_section_switches(base_url: BaseUrl, keys: readonly string[]): SectionSwitches {
    const on = ref<readonly string[] | null>(null);
    const asked = ref(false);
    const poller: PluginPoller<string[]> = create_plugin_poller<string[]>({
        fetch: async (do_fetch) => {
            const view = await fetch_plugin_state(base_url, FEATURES_ROUTE, features_body, do_fetch);
            return view === null ? poller.state() : keys.filter((key) => feature_switch_on(view, key));
        },
        signature: (state) => JSON.stringify(state),
        on_change: () => {
            on.value = poller.state();
            asked.value = true;
        },
        wanted: () => !document.hidden,
        poll_interval_ms: FEATURE_SWITCH_POLL_MS,
    });
    let stop_return = (): void => {};
    onMounted(() => {
        stop_return = watch_page_return((how) => {
            if (how === 'visible') void poller.tick();
        });
        poller.start();
    });
    onBeforeUnmount(() => {
        stop_return();
        poller.stop();
    });
    return { on, asked, reread: () => void poller.tick() };
}
