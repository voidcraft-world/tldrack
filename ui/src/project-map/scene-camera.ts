import { Box3, PerspectiveCamera, Vector3 } from 'three';
import { clip_planes, fit_view, OFFICE_CAMERA } from '../agent-office/office-camera.ts';
import type { LabelRect } from '../agent-office/office-labels.ts';
import type { SpacePlot } from './space-layout.ts';

type Place = SpacePlot['places'][number] & { size?: number };

const UP = new Vector3(0, 1, 0);
export const PITCH = 0.14;

// Compress older layers together on tall stacks. Reserve a full layer for the newest mark.
export function stack_pitch(places: Place[]) {
    const tallest = places.reduce((height, place) => Math.max(height, place.marks.length), 1);
    return Math.min(PITCH, 1.6 / Math.max(1, tallest - 1));
}

export function stack_top(place: Place, pitch: number) {
    return place.marks.length ? PITCH + (place.marks.length - 1) * pitch : 0;
}

export function scene_camera(places: Place[], pitch: number, aspect: number, bearing: number, focus: string | null, zoom = 1) {
    const camera = new PerspectiveCamera(OFFICE_CAMERA.fov_deg, aspect);
    const bounds = new Box3();
    const points: Vector3[] = [];
    const single = places.find((place) => place.id === focus);
    for (const place of places) {
        const radius = 0.42 * (place.size ?? 1);
        for (const x of [-radius, radius])
            for (const y of [-0.08, stack_top(place, pitch)])
                for (const z of [-radius, radius]) {
                    const corner = new Vector3(place.x + x, y, place.z + z);
                    bounds.expandByPoint(corner);
                    if (!single || single === place) points.push(corner.applyAxisAngle(UP, -bearing));
                }
    }
    const view = fit_view(points, aspect);
    if (!view) return null;
    const target = new Vector3().copy(view.target).applyAxisAngle(UP, bearing);
    camera.position.copy(view.position).applyAxisAngle(UP, bearing);
    // Leave room for a name above the highest visible layer.
    camera.position.lerp(target, -0.24);
    camera.zoom = zoom;
    camera.lookAt(target);
    Object.assign(camera, clip_planes(camera.position, camera.getWorldDirection(new Vector3()), bounds, aspect));
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    return camera;
}

interface SceneLabel extends LabelRect {
    session: string;
    x: number;
    y: number;
    name: string;
    count: string;
}

function apart(a: LabelRect, b: LabelRect) {
    return (
        a.left + a.width + 3 <= b.left || b.left + b.width + 3 <= a.left || a.top + a.height + 3 <= b.top || b.top + b.height + 3 <= a.top
    );
}

// Test the leader against the other name on both screen axes and on
// the normal to the leader. A line through a name looks like its own link.
function clear_leader(a: SceneLabel, b: LabelRect) {
    const dx = a.left + a.width / 2 - a.x,
        dy = a.top + a.height / 2 - a.y;
    const x = b.left + b.width / 2 - a.x,
        y = b.top + b.height / 2 - a.y;
    return (
        Math.abs(2 * x - dx) > Math.abs(dx) + b.width ||
        Math.abs(2 * y - dy) > Math.abs(dy) + b.height ||
        2 * Math.abs(x * dy - y * dx) > b.width * Math.abs(dy) + b.height * Math.abs(dx)
    );
}

export function scene_labels(camera: PerspectiveCamera, places: Place[], pitch: number, width: number, height: number, selected?: string) {
    const obstacles: LabelRect[] = [];
    const anchors = places.flatMap((place) => {
        const point = new Vector3(place.x, stack_top(place, pitch), place.z).project(camera);
        if (Math.max(Math.abs(point.x), Math.abs(point.y), Math.abs(point.z)) > 1) return [];
        const x = (width * (point.x + 1)) / 2,
            y = (height * (1 - point.y)) / 2;
        const bottom = new Vector3(place.x, 0, place.z).project(camera);
        const base = (height * (1 - bottom.y)) / 2;
        // At the base depth, project half a diagonal in camera space.
        const view = new Vector3(place.x, 0, place.z).applyMatrix4(camera.matrixWorldInverse);
        const edge = view.add(new Vector3(0.5 * (place.size ?? 1), 0, 0)).applyMatrix4(camera.projectionMatrix);
        const radius = Math.max(4, ((edge.x - bottom.x) * width) / 2);
        obstacles.push({ left: x - radius, top: y - radius * 0.7, width: radius * 2, height: base - y + radius * 1.4 });
        const count = place.marks.length ? String(place.marks.length) : place.gaps.length ? '?' : '';
        const size = Math.min(156, width * 0.45, 12 + place.name.length * 8 + (count ? 6 + count.length * 8 : 0));
        return [{ place, x, y, count, size }];
    });
    // Give the busiest stacks first choice. Keep labels still on selection unless
    // the selected feature was crowded out, then reserve its space first.
    anchors.sort((a, b) => b.place.marks.length - a.place.marks.length || a.place.depth - b.place.depth);
    function layout(retry = false) {
        const boxes: SceneLabel[] = [];
        for (const { place, x, y, count, size } of anchors) {
            const left = Math.max(1, Math.min(x - size / 2, width - size - 1));
            const priority = retry && place.id === selected;
            const reach = priority || anchors.length === 1 ? height : 144;
            const box = { session: place.id, name: place.name, count, x, y, left, top: y - 11, width: size, height: 22 };
            const clear = (other: LabelRect) => apart(box, other);
            const readable = (other: SceneLabel) => clear_leader(box, other) && clear_leader(other, box);
            let best: SceneLabel | undefined;
            // Omit a crowded child before drawing a leader through another label
            // or across a neighbouring family. Selection can always reclaim it.
            const child = place.parent && !priority;
            let cost = child ? 128 : Infinity;
            for (let delta = 0; delta <= reach && delta < cost; delta += 8) {
                for (const top of [y - 11 - delta, y - 11 + delta]) {
                    if (top < 0 || top + 22 > height) continue;
                    for (let step = -14; step <= 14; step++) {
                        const dx = step * 8;
                        const score = Math.abs(dx) + Math.abs(top + 11 - y);
                        if (score >= cost || left + dx < 0 || left + dx + size > width) continue;
                        box.left = left + dx;
                        box.top = top;
                        if (!obstacles.every(clear) || !boxes.every(clear)) continue;
                        const total = score + (boxes.every(readable) ? 0 : 128);
                        if (total < cost) {
                            best = { ...box };
                            cost = total;
                        }
                    }
                }
            }
            if (best) boxes.push(best);
        }
        return boxes;
    }
    let boxes = layout();
    const index = anchors.findIndex((a) => a.place.id === selected);
    if (index >= 0 && !boxes.some((b) => b.session === selected)) {
        anchors.unshift(...anchors.splice(index, 1));
        boxes = layout(true);
    }
    return boxes.sort((a, b) => Number(b.session === selected) - Number(a.session === selected));
}
