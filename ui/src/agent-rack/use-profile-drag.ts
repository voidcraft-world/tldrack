import { ref } from 'vue';

export const PROFILE_DRAG_HINT = 'Drag to reorder or use Alt + arrow keys';

/** Capture on the pressed control so a tap keeps its normal click. Once a pointer has
 *  travelled, consume its click even on Escape or a drop outside the profile strip. */
export function use_profile_drag(ids: () => string[], save: (from: string, to: string) => void) {
    const source = ref('');
    const target = ref('');
    let press: { pointer: number; id: string; x: number; y: number } | null = null;
    let suppress = false;

    function profile(element: Element | null, root: EventTarget | null): string {
        const tile = element?.closest<HTMLElement>('[data-profile-id]');
        return tile && root instanceof HTMLElement && root.contains(tile) ? (tile.dataset.profileId ?? '') : '';
    }
    function begin(event: PointerEvent): void {
        if (!event.isPrimary || event.button !== 0 || !(event.target instanceof Element)) return;
        suppress = false;
        const id = profile(event.target, event.currentTarget);
        if (!id) return;
        press = { pointer: event.pointerId, id, x: event.clientX, y: event.clientY };
        (event.target.closest('button') ?? event.target).setPointerCapture(event.pointerId);
    }
    function move(event: PointerEvent): void {
        if (!press || event.pointerId !== press.pointer) return;
        if (!source.value && Math.hypot(event.clientX - press.x, event.clientY - press.y) < 6) return;
        suppress = true;
        source.value = press.id;
        const over = profile(document.elementFromPoint(event.clientX, event.clientY), event.currentTarget);
        target.value = over === press.id ? '' : over;
    }
    function cancel(event?: PointerEvent): void {
        if (event && event.pointerId !== press?.pointer) return;
        press = null;
        source.value = '';
        target.value = '';
    }
    function end(event: PointerEvent): void {
        if (event.pointerId !== press?.pointer) return;
        move(event);
        const from = source.value;
        const to = target.value;
        cancel();
        if (from && to) save(from, to);
    }
    function click(event: MouseEvent): void {
        if (suppress && event.detail) {
            suppress = false;
            event.stopPropagation();
            event.preventDefault();
        }
    }
    function key(event: KeyboardEvent): void {
        if (event.key === 'Escape' && press) {
            suppress = true;
            cancel();
            return;
        }
        if (!event.altKey || !(event.target instanceof Element)) return;
        const direction = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -1, ArrowDown: 1 }[event.key];
        const id = profile(event.target, event.currentTarget);
        if (!direction || !id) return;
        event.preventDefault();
        event.stopPropagation();
        const list = ids();
        const to = list[list.indexOf(id) + direction];
        if (to) save(id, to);
    }
    function marker(id: string): string {
        if (source.value === id) return 'profile-dragging';
        if (target.value !== id) return '';
        const list = ids();
        return list.indexOf(source.value) < list.indexOf(id) ? 'profile-after' : 'profile-before';
    }
    return {
        marker,
        events: {
            pointerdown: begin,
            pointermove: move,
            pointerup: end,
            pointercancel: cancel,
            lostpointercapture: cancel,
            clickCapture: click,
            keydownCapture: key,
        },
    };
}
