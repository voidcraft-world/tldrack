import { office_pinch } from '../agent-office/office-pinch.ts';
import { office_pointer_gesture } from '../agent-office/office-pointer.ts';
import type { MapScene, SceneSelection } from './scene.ts';

export function scene_input(
    canvas: HTMLCanvasElement,
    scene: Pick<MapScene, 'turn' | 'zoom' | 'pick'>,
    select: (point: SceneSelection) => void
) {
    const gesture = office_pointer_gesture(false);
    const pinch = office_pinch();
    let x = 0;
    function down(event: PointerEvent) {
        if (event.button !== 0) return;
        canvas.setPointerCapture(event.pointerId);
        gesture.down(event);
        pinch.down(event);
        x = event.clientX;
    }
    function move(event: PointerEvent) {
        if (!canvas.hasPointerCapture(event.pointerId)) return;
        gesture.move(event);
        const spread = pinch.move(event, canvas.clientWidth, canvas.clientHeight);
        if (spread) scene.zoom(spread.notches);
        else if (gesture.dragging()) {
            scene.turn((8 * (x - event.clientX)) / canvas.clientWidth);
            x = event.clientX;
        }
    }
    function up(event: PointerEvent) {
        pinch.up(event.pointerId);
        if (gesture.up(event) !== 'select') return;
        const rect = canvas.getBoundingClientRect();
        const point = scene.pick(event.clientX - rect.left, event.clientY - rect.top);
        if (point) select(point);
    }
    function cancel(event?: PointerEvent) {
        gesture.cancel(event?.pointerId);
        pinch.up(event?.pointerId);
    }
    const listeners = new AbortController();
    const { signal } = listeners;
    canvas.addEventListener('pointerdown', down, { signal });
    canvas.addEventListener('pointermove', move, { signal });
    canvas.addEventListener('pointerup', up, { signal });
    canvas.addEventListener('pointercancel', cancel, { signal });
    canvas.addEventListener('lostpointercapture', cancel, { signal });
    return { cancel: () => cancel(), dispose: () => listeners.abort() };
}
