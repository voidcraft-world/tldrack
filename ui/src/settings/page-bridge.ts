/**
 * What the whole settings page knows about its bridge: is it answering, and when to ask again.
 *
 * ONE OWNER of "the bridge is down". Every tab reads through its own client, and hands each
 * result to `note`. An unanswered call puts the page's banner up (once, above whichever tab is
 * open); any answer takes it down, a refusal included, because a bridge that says no is up.
 * RETRY bumps `asks`, and every mounted tab reloads on it.
 *
 * NO TIMER LIVES HERE. A tab reads when it mounts, when the browser tab comes back to the front,
 * and on RETRY (`use_reload`). The page has two polls. One is SETUP's Laya card's, only while an
 * install or a start is under way (owned by `LayaCard.vue` — see the note there). The other is the
 * update view's (owned by `update/update-poller.ts` — see the note there): SETUP's update card
 * reads it, and so does PLUGINS, whose RESTART BRIDGE is followed through the same view. Only the
 * open tab is mounted, so the poll runs under whichever of the two is open, and under neither on
 * the other tabs.
 */
import { inject, onBeforeUnmount, onMounted, provide, ref, watch, type InjectionKey, type Ref } from 'vue';

import { in_flight, type UpdateState } from '../update/update-status.ts';
import { down_after, type BridgeFailure, type BridgeResult } from './bridge-call.ts';

export interface PageBridge {
    /** The failure that says the bridge is not answering, or null. */
    down: Ref<BridgeFailure | null>;
    /** Counts RETRY presses: a tab watches it. */
    asks: Ref<number>;
    /** Counts the times another bridge process answered: what the last one held in memory is gone. */
    restarts: Ref<number>;
    /** Record one result, and hand it back so a call site reads `note(await fetch_…())`. */
    note<T>(result: BridgeResult<T>): BridgeResult<T>;
    retry(): void;
}

const PAGE_BRIDGE: InjectionKey<PageBridge> = Symbol('settings-page-bridge');

export function provide_page_bridge(): PageBridge {
    const down = ref<BridgeFailure | null>(null);
    const asks = ref(0);
    const bridge: PageBridge = {
        down,
        asks,
        restarts: ref(0),
        note(result) {
            down.value = down_after(result);
            return result;
        },
        retry() {
            asks.value += 1;
        },
    };
    provide(PAGE_BRIDGE, bridge);
    return bridge;
}

function use_page_bridge(): PageBridge {
    const bridge = inject(PAGE_BRIDGE);
    if (!bridge) throw new Error('use_page_bridge: no settings page above this component');
    return bridge;
}

/**
 * Run `reload` when the component mounts, on RETRY, and when the browser tab becomes visible
 * again (the operator may have run a fix in a terminal meanwhile). Returns the bridge.
 */
export function use_reload(reload: () => void): PageBridge {
    const bridge = use_page_bridge();
    const on_visible = (): void => {
        if (document.visibilityState === 'visible') reload();
    };
    watch(bridge.asks, reload);
    onMounted(() => {
        document.addEventListener('visibilitychange', on_visible);
        reload();
    });
    onBeforeUnmount(() => document.removeEventListener('visibilitychange', on_visible));
    return bridge;
}

/** Retry when reachability changes outside an update or an answering bridge changes identity. */
export function watch_bridge_changes(bridge: PageBridge, state: Readonly<Ref<UpdateState>>): void {
    watch(
        () => state.value.no_view_since !== null && !in_flight(state.value),
        () => bridge.retry()
    );
    watch(
        () => state.value.view?.boot_id ?? null,
        (now, before) => {
            if (now === null || before === null) return;
            bridge.restarts.value += 1;
            bridge.retry();
        }
    );
}
