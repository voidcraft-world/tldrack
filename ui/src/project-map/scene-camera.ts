import { Box3, PerspectiveCamera, Vector3 } from 'three';
import { clip_planes, fit_view, OFFICE_CAMERA } from '../agent-office/office-camera.ts';
import { place_office_labels, type LabelRect } from '../agent-office/office-labels.ts';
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
    camera.position.lerp(target, places.some((p) => p.branch) ? -0.1 : -0.26);
    camera.zoom = zoom;
    camera.lookAt(target);
    Object.assign(camera, clip_planes(camera.position, camera.getWorldDirection(new Vector3()), bounds, aspect));
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    return camera;
}

export const NAMED_STACKS = 4;

export function scene_labels(camera: PerspectiveCamera, places: Place[], pitch: number, width: number, height: number, selected?: string) {
    // On a crowded plot, use the stable slot numbers in the feature key. Reserve the
    // same rectangles on every pick so a neighbouring label cannot disappear.
    const compact = places.length > NAMED_STACKS;
    const nested = places.some((place) => place.branch);
    const tops: LabelRect[] = [];
    const anchors = places.flatMap((place) => {
        const point = new Vector3(place.x, stack_top(place, pitch), place.z).project(camera);
        if (Math.max(Math.abs(point.x), Math.abs(point.y), Math.abs(point.z)) > 1) return [];
        // Keep even unlabelled children clear of a parent's badge.
        const x = (width * (point.x + 1)) / 2,
            y = (height * (1 - point.y)) / 2;
        const bottom = nested ? new Vector3(place.x, 0, place.z).project(camera) : point;
        const radius = nested ? 10 : 5;
        tops.push({ left: x - radius, top: y - radius, width: 2 * radius, height: 2 * radius + ((point.y - bottom.y) * height) / 2 });
        if (compact && place.parent && place.id !== selected) return [];
        const size = compact ? 16 + String(place.slot).length * 8 : Math.min(144, width * 0.45, 36 + place.name.length * 8);
        const focused = place.id === selected;
        return [
            {
                session: place.id,
                focused,
                depth: point.z,
                floating: compact,
                lines: 1,
                left: x - size / 2,
                top: y - 36,
                width: size,
                height: 22,
            },
        ];
    });
    const points = new Map(anchors.map((a) => [a.session, { x: a.left + a.width / 2, y: a.top + 36 }]));
    function apart(a: LabelRect, b: LabelRect) {
        return a.left + a.width <= b.left || b.left + b.width <= a.left || a.top + a.height <= b.top || b.top + b.height <= a.top;
    }
    function layout() {
        const boxes: ReturnType<typeof place_office_labels> = [];
        const visible = new Set<string>();
        // An office label may fall back over furniture. Here that would hide
        // another feature. Try below or beside the group before using the list.
        function fits(box: LabelRect) {
            return (
                box.top >= 0 &&
                box.left >= 0 &&
                box.top + box.height <= height &&
                box.left + box.width <= width &&
                (!nested || tops.every((top) => apart(box, top))) &&
                boxes.every((other) => apart(box, other))
            );
        }
        for (const dy of [0, nested ? 66 : 48]) {
            const missing = anchors.filter((a) => !visible.has(a.session)).map((a) => ({ ...a, top: a.top + dy }));
            for (const box of place_office_labels(missing, width, height, [...tops, ...boxes])) {
                if (box.opacity !== 1 || !fits(box)) continue;
                boxes.push(box);
                visible.add(box.session);
            }
        }
        if (nested) {
            for (const anchor of anchors) {
                if (visible.has(anchor.session)) continue;
                search: for (let radius = 26; radius <= (anchor.focused ? 120 : 58); radius += 8) {
                    for (let i = 0; i < 16; i++) {
                        const angle = (i * Math.PI) / 8;
                        const dx = radius * Math.sin(angle),
                            dy = 25 - radius * Math.cos(angle);
                        const box = { ...anchor, left: anchor.left + dx, top: anchor.top + dy, dx, dy, opacity: 1, scale: 1 };
                        if (!fits(box)) continue;
                        boxes.push(box);
                        break search;
                    }
                }
            }
        }
        return boxes;
    }
    let boxes = layout();
    const picked = anchors.find((a) => a.focused);
    if (picked && !boxes.some((box) => box.session === selected)) {
        picked.depth = -2;
        boxes = layout();
    }
    return boxes
        .sort((a, b) => Number(b.session === selected) - Number(a.session === selected))
        .map((box) => ({ ...box, ...points.get(box.session) }));
}
