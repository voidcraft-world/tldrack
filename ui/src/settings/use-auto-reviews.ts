/**
 * The automatic reviews for as long as a component is on the page: the strip on FINDINGS (`findings-page/AutoReviewsStrip.vue`) and
 * the row in Settings (`AutoReviewsSetting.vue`) each mount one, so what one says the other says by its next read. The switch in
 * Settings is of another list, which that row asks for again when it reads that the switch moved.
 *
 * WHEN IT READS. At once, then every AUTO_POLL_MS, sooner while one is under way or waits for its turn. A hidden page rests, and
 * reads when the operator comes back. Reading costs the bridge nothing: it answers from what it has.
 *
 * WHAT IS DRAWN IS WHAT THE BRIDGE SAID. A press moves nothing by itself: it is sent, and the next read is the answer. A read
 * that was out when a press went is dropped (`generation`), for it describes what was before it. A read that failed keeps the last
 * answer and says so; a 404 is a bridge from before the route (`missing`).
 */
import { onBeforeUnmount, onMounted, ref, shallowRef, type Ref, type ShallowRef } from 'vue';

import type { ReviewAuto } from '@tldrack/schemas/reviews.ts';

import { watch_page_return } from '../agent-rack/page-return.ts';
import { fetch_auto_reviews, save_auto_limit } from './auto-reviews-client.ts';
import { switch_changes } from './auto-reviews-words.ts';
import type { BridgeResult } from './bridge-call.ts';
import { set_features } from './features-client.ts';

export const AUTO_POLL_MS = 15_000;
export const AUTO_BUSY_POLL_MS = 4_000;

export interface AutoReviews {
    /** Null until the bridge has answered, and on one without the route. */
    view: Readonly<ShallowRef<ReviewAuto | null>>;
    missing: Readonly<Ref<boolean>>;
    /** Why the last read brought nothing. The view is then the one before it. */
    unread: Readonly<Ref<string | null>>;
    /** Why the last press did not take, in the bridge's words. Cleared by the next one. */
    refused: Readonly<Ref<string | null>>;
    /** A press is out. */
    saving: Readonly<Ref<boolean>>;
    /** RUN or PAUSE. True when the bridge took it. */
    press: (on: boolean) => Promise<boolean>;
    set_limit: (limit: number) => Promise<boolean>;
    reread: () => void;
}

export function use_auto_reviews(): AutoReviews {
    const view = shallowRef<ReviewAuto | null>(null);
    const missing = ref(false);
    const unread = ref<string | null>(null);
    const refused = ref<string | null>(null);
    const saving = ref(false);
    let generation = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let mounted = false;
    let stop_return = (): void => {};

    function wait(): void {
        clearTimeout(timer);
        const busy = view.value !== null && (view.value.now !== null || view.value.waiting > 0);
        if (mounted) timer = setTimeout(() => void load(), busy ? AUTO_BUSY_POLL_MS : AUTO_POLL_MS);
    }

    async function load(): Promise<void> {
        if (!mounted) return;
        if (document.hidden) return wait();
        clearTimeout(timer);
        const mine = ++generation;
        const result = await fetch_auto_reviews();
        if (mine !== generation || !mounted) return;
        missing.value = !result.ok && result.kind === 'missing';
        unread.value = result.ok ? null : result.error;
        if (result.ok) view.value = result.data;
        else if (missing.value) view.value = null;
        wait();
    }

    async function send<T>(write: () => Promise<BridgeResult<T>>): Promise<boolean> {
        if (saving.value) return false;
        saving.value = true;
        refused.value = null;
        generation += 1;
        const result = await write();
        refused.value = result.ok ? null : result.error;
        await load();
        saving.value = false;
        return result.ok;
    }

    onMounted(() => {
        mounted = true;
        stop_return = watch_page_return((how) => {
            if (how === 'visible' && !saving.value) void load();
        });
        void load();
    });
    onBeforeUnmount(() => {
        mounted = false;
        stop_return();
        clearTimeout(timer);
    });

    return {
        view,
        missing,
        unread,
        refused,
        saving,
        press: (on) => send(() => set_features(switch_changes(on, view.value?.needs ?? []))),
        set_limit: (limit) => send(() => save_auto_limit(limit)),
        reread: () => void load(),
    };
}
