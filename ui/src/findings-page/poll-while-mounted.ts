/**
 * Runs a poller from mount to unmount, and reads at once when the operator comes back to the page. Resting while hidden is
 * the poller's own `wanted`; what counts as coming back: owned by `agent-rack/page-return.ts` — see the note there.
 */
import { onBeforeUnmount, onMounted } from 'vue';

import { watch_page_return } from '../agent-rack/page-return.ts';
import type { PluginPoller } from '../agent-rack/plugin-poller.ts';

export function poll_while_mounted<State>(poller: PluginPoller<State>): void {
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
}
