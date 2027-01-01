import { computed, shallowRef, watch } from 'vue';
import type { OfficeRack } from '../engine/terminal/agent-office-link.ts';

/** Decode only when the signs change. Keep text for unreadable images, and never let a slow
 * decode restore a choice the operator has since replaced or removed. */
export function use_office_icons(rack: () => OfficeRack | null | undefined) {
    const images = shallowRef(new Map<string, HTMLImageElement>());
    const sources = computed<NonNullable<OfficeRack['icons']>>((previous) => {
        const next = rack()?.icons ?? [];
        return previous &&
            previous.length === next.length &&
            next.every(([name, src], i) => previous[i][0] === name && previous[i][1] === src)
            ? previous
            : next;
    });
    watch(
        sources,
        async (icons, _, cleanup) => {
            let cancelled = false;
            cleanup(() => {
                cancelled = true;
            });
            const decoded = new Map<string, HTMLImageElement>();
            await Promise.all(
                icons.map(async ([name, src]) => {
                    const image = new Image();
                    image.src = src;
                    try {
                        await image.decode();
                        decoded.set(name, image);
                    } catch {
                        /* Keep the directory name. */
                    }
                })
            );
            if (!cancelled && (decoded.size || images.value.size)) images.value = decoded;
        },
        { immediate: true }
    );
    return images;
}
