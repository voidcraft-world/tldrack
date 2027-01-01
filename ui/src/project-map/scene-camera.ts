import { Box3, PerspectiveCamera, Vector3 } from 'three';
import { clip_planes, fit_view, OFFICE_CAMERA } from '../agent-office/office-camera.ts';
import { place_office_labels } from '../agent-office/office-labels.ts';
import type { SpacePlot } from './space-layout.ts';

type Place = SpacePlot['places'][number];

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
        for (const x of [-0.42, 0.42])
            for (const y of [-0.08, stack_top(place, pitch)])
                for (const z of [-0.42, 0.42]) {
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
    camera.position.lerp(target, -0.26);
    camera.zoom = zoom;
    camera.lookAt(target);
    Object.assign(camera, clip_planes(camera.position, camera.getWorldDirection(new Vector3()), bounds, aspect));
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    return camera;
}

export function scene_labels(camera: PerspectiveCamera, places: Place[], pitch: number, width: number, height: number, selected?: string) {
    const anchors = places.flatMap((place) => {
        const point = new Vector3(place.x, stack_top(place, pitch), place.z).project(camera);
        if (Math.max(Math.abs(point.x), Math.abs(point.y), Math.abs(point.z)) > 1) return [];
        const size = Math.min(144, width * 0.45, 36 + place.name.length * 8);
        const focused = place.id === selected;
        return [
            {
                session: place.id,
                focused,
                depth: focused ? -2 : point.z,
                lines: 1,
                left: (width * (point.x + 1) - size) / 2,
                top: (height * (1 - point.y)) / 2 - 36,
                width: size,
                height: 22,
            },
        ];
    });
    // Keep full-size type. A crowded-out name is still present in the flat key.
    return place_office_labels(anchors, width, height).filter(
        (box) => box.opacity === 1 && box.left >= 0 && box.top >= 0 && box.left + box.width <= width && box.top + box.height <= height
    );
}
