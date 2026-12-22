/**
 * The camera's stops: BACK and FORWARD between the views a jump left. A jump is a pressed row, F or a
 * right-click, and FIT. Flying, panning, orbiting and zooming add no stop, but going back keeps where
 * they ended, so FORWARD returns to it. One stage's worth: the other view starts empty.
 */
import type { CameraView, Point3 } from './office-camera.ts';

export type ViewDirection = 'back' | 'forward';
const LIMIT = 32;

const near = (a: Point3, b: Point3): boolean => Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z) < 0.01;
const same_view = (a: CameraView, b: CameraView): boolean => near(a.position, b.position) && near(a.target, b.target);
const copy = (view: CameraView): CameraView => ({
    position: { x: view.position.x, y: view.position.y, z: view.position.z },
    target: { x: view.target.x, y: view.target.y, z: view.target.z },
});

export function camera_history() {
    const stacks: Record<ViewDirection, CameraView[]> = { back: [], forward: [] };

    function push(stack: CameraView[], view: CameraView): void {
        const last = stack.at(-1);
        if (last && same_view(last, view)) return;
        stack.push(copy(view));
        if (stack.length > LIMIT) stack.shift();
    }
    /** A jump from one view to another. One that goes nowhere is no stop: false. */
    function depart(from: CameraView, to: CameraView): boolean {
        if (same_view(from, to)) return false;
        stacks.forward.length = 0;
        push(stacks.back, from);
        return true;
    }
    function step(direction: ViewDirection, current: CameraView): CameraView | null {
        const stack = stacks[direction];
        let next = stack.pop();
        while (next && same_view(current, next)) next = stack.pop();
        if (!next) return null;
        push(stacks[direction === 'back' ? 'forward' : 'back'], current);
        return next;
    }
    function clear(): void {
        stacks.back.length = stacks.forward.length = 0;
    }
    return { depart, step, clear, available: (direction: ViewDirection) => stacks[direction].length > 0 };
}
