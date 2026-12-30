/**
 * The state every REVIEW page view keeps while it talks to the bridge — its down state, the first load, the one
 * write in flight, the status line — and the gate watcher that reloads it. The deck and its RECENT list each call
 * this once; why the page opens the gate itself: owned by `LayaReviewDeck.vue` `onMounted` — see the note there.
 */
import { onBeforeUnmount, onMounted, ref, watch, type Ref } from 'vue';

import { on_local_access_change } from '../engine/terminal/local-network-gate.ts';
import type { DeckDown } from './review-deck-model.ts';

export function use_laya_view(reload: () => void) {
    const down = ref<DeckDown | null>(null);
    const loading = ref(true);
    const in_flight = ref(false);
    const status_line = ref<{ ok: boolean; text: string } | null>(null);

    let off_access: (() => void) | null = null;
    onMounted(() => {
        off_access = on_local_access_change((state) => {
            // Any gate change redraws a gate down state (a shut gate fails without touching the network). Once it
            // opens — CONNECT, or Chrome's prompt answered — a call that hung behind the prompt and timed out as
            // BRIDGE DOWN goes again on its own too.
            if (down.value?.kind === 'gate' || (state === 'open' && down.value?.kind === 'down')) reload();
        });
    });
    onBeforeUnmount(() => off_access?.());

    return { down, loading, in_flight, status_line };
}

/** Narrower than this, a list's grades leave the turn for the page's bottom bar (the deck's phone breakpoint). */
export const NARROW_PX = 560;

/** Whether `el` is narrower than NARROW_PX now. */
export function use_narrow(el: Ref<HTMLElement | null>): Ref<boolean> {
    const is_narrow = ref(false);
    let sizer: ResizeObserver | null = null;
    onMounted(() => {
        if (!el.value || typeof ResizeObserver === 'undefined') return;
        sizer = new ResizeObserver(([entry]) => (is_narrow.value = entry.contentRect.width < NARROW_PX));
        sizer.observe(el.value);
    });
    onBeforeUnmount(() => sizer?.disconnect());
    return is_narrow;
}

/** `el`'s rendered height into `--<name>` on `root`, for what sticks or scrolls beside it: RECENT's pager bar (the grade
 *  column, a turn scrolled to) and a pinned grade bar (a turn scrolled to; 0 while it is hidden). */
export function use_size_into(root: Ref<HTMLElement | null>, el_ref: Ref<HTMLElement | null>, name: string): void {
    let observer: ResizeObserver | null = null;
    watch(el_ref, (el) => {
        observer?.disconnect();
        if (!el || typeof ResizeObserver === 'undefined') return;
        observer = new ResizeObserver(([entry]) =>
            root.value?.style.setProperty(name, `${Math.ceil(entry.borderBoxSize?.[0]?.blockSize ?? entry.contentRect.height)}px`)
        );
        observer.observe(el);
    });
    onBeforeUnmount(() => observer?.disconnect());
}
