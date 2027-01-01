/**
 * For a card that the rack draws by itself. A PRESS NEVER LANDS ON WHAT CHANGED UNDER THE FINGER: when what a press would act on
 * changes, no button and no tick of it takes a press for `SETTLE_MS`.
 *
 * `appears`: the card comes up where something else was, so it starts held too.
 *
 * `aria-disabled`, never `disabled`, on what is only held for a moment: a disabled button drops the keyboard's focus.
 */
import { onBeforeUnmount, onMounted, readonly, ref, watch, type Ref } from 'vue';

const SETTLE_MS = 700;

/** True while a press may land. `drawn`: what the operator would have to read again, as one text. */
export function use_settled(drawn: () => string, { appears }: { appears: boolean }): Readonly<Ref<boolean>> {
    const settled = ref(!appears);
    let timer: ReturnType<typeof setTimeout> | undefined;
    function settle(): void {
        settled.value = false;
        clearTimeout(timer);
        timer = setTimeout(() => (settled.value = true), SETTLE_MS);
    }
    // `sync`: held before the change is drawn, so no press falls between the two.
    watch(drawn, settle, { flush: 'sync' });
    if (appears) onMounted(settle);
    onBeforeUnmount(() => clearTimeout(timer));
    return readonly(settled);
}
