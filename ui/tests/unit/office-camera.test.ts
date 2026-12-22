import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
    OFFICE_CAMERA, OFFICE_FOCUS, OFFICE_WHEEL, clip_planes, fit_view, flight_delta, screen_distance, focus_point, focus_view, move_progress, pivot_at, view_between,
    wheel_view,
    type CameraView, type Point3,
} from '../../src/agent-office/office-camera.ts';
import { OFFICE_GEOMETRY, build_office } from '../../src/engine/terminal/agent-office-logic.ts';

const TAN = Math.tan((OFFICE_CAMERA.fov_deg * Math.PI) / 360);
const sub = (a: Point3, b: Point3): Point3 => ({ x: a.x - b.x, y: a.y - b.y, z: a.z - b.z });
const dot = (a: Point3, b: Point3): number => a.x * b.x + a.y * b.y + a.z * b.z;
const cross = (a: Point3, b: Point3): Point3 => ({ x: a.y * b.z - a.z * b.y, y: a.z * b.x - a.x * b.z, z: a.x * b.y - a.y * b.x });
const unit = (a: Point3): Point3 => { const n = Math.hypot(a.x, a.y, a.z); return { x: a.x / n, y: a.y / n, z: a.z / n }; };
const distance = (view: CameraView): number => Math.hypot(...Object.values(sub(view.position, view.target)));

/**
 * Where `point` lands in a view `aspect` wide: −1..1 across and up, its depth along the view,
 * and how far inside each side of the view it sits (`left`, `right`, `bottom`, `top`, in the
 * stage's own units at its depth; negative is outside).
 */
function seen(view: CameraView, point: Point3, aspect: number) {
    const forward = unit(sub(view.target, view.position));
    const right = unit(cross(forward, { x: 0, y: 1, z: 0 }));
    const up = cross(right, forward);
    const to = sub(point, view.position);
    const depth = dot(to, forward);
    const across = dot(to, right), rise = dot(to, up);
    const half_w = depth * TAN * aspect, half_h = depth * TAN;
    return { x: across / half_w, y: rise / half_h, depth,
        left: half_w + across, right: half_w - across, bottom: half_h + rise, top: half_h - rise };
}

/** An office floor with a tall board behind it: the shape FIT frames. */
function stage(width: number, depth: number): Point3[] {
    const w = width / 2, d = depth / 2;
    return [
        { x: -w, y: 0, z: d }, { x: w, y: 0, z: d }, { x: -w, y: 0, z: -d }, { x: w, y: 0, z: -d },
        { x: -6, y: 6, z: -d - 2.6 }, { x: 6, y: 6, z: -d - 2.6 },
    ];
}

test('FIT holds every point, touches the view on the axis that runs out first, and pivots on the floor', () => {
    for (const [width, depth] of [[40, 18], [12, 44], [26, 26], [4, 4]]) {
        for (const aspect of [0.5, 0.8, 1, 1.56, 2.4]) {
            const points = stage(width, depth);
            const view = fit_view(points, aspect)!;
            const marks = points.map((point) => seen(view, point, aspect));
            const label = `${width}x${depth} at ${aspect}`;
            const room = (side: 'left' | 'right' | 'bottom' | 'top'): number => Math.min(...marks.map((m) => m[side]));
            assert.ok(marks.every((m) => m.depth > 0), `${label}: all of it in front of the lens`);
            for (const side of ['left', 'right', 'bottom', 'top'] as const) assert.ok(room(side) > -1e-9, `${label}: nothing past the ${side}`);
            assert.ok(Math.min(room('left'), room('bottom')) < 1e-9, `${label}: one axis edge to edge`);
            // Each axis shares its slack: the nearest point to one side is as far in as the nearest to the other.
            assert.ok(Math.abs(room('left') - room('right')) < 1e-9, `${label}: centred across`);
            assert.ok(Math.abs(room('bottom') - room('top')) < 1e-9, `${label}: centred up and down`);
            assert.ok(Math.abs(view.target.y) < 1e-9, `${label}: the pivot is on the floor`);
            const pitch = Math.asin((view.position.y - view.target.y) / distance(view)) * 180 / Math.PI;
            assert.ok(Math.abs(pitch - OFFICE_CAMERA.overlook_pitch_deg) < 1e-9, `${label}: from the overlook`);
            assert.ok(Math.abs(view.position.x - view.target.x) < 1e-9, `${label}: square on`);
        }
    }
});

test('FIT stands closer than a circle round the office: a wide office in a wide view fits by its width', () => {
    const [width, depth, aspect] = [40, 18, 1.56];
    const view = fit_view(stage(width, depth), aspect)!;
    // The frame FIT replaced: a circle round the longest side, fitted to the view's shorter one.
    const circle = (Math.max(width, depth) / 2 + 2) / TAN * 1.05;
    assert.ok(distance(view) < circle * 0.75, `${distance(view).toFixed(1)} against the circle's ${circle.toFixed(1)}`);
});

test('FIT has nothing to frame with no points or no view', () => {
    assert.equal(fit_view([], 1.5), null);
    assert.equal(fit_view(stage(10, 10), 0), null);
});

test('a camera sent to a desk looks between the robot and its screen; a cabinet has no seat', () => {
    const layout = build_office([
        { session: 'a', live: true, state: 'busy', repo: 'app' }, { session: 'b', live: true, state: 'busy', repo: 'app' },
        { session: 'svc-vite', live: true, state: 'busy' },
    ]);
    const desks = layout.rooms.flatMap((room) => room.desks);
    const [a, b] = ['a', 'b'].map((session) => desks.find((desk) => desk.agent.session === session)!);
    assert.notEqual(a.facing, b.facing, 'the two face each other across the pod');
    for (const desk of [a, b]) {
        const point = focus_point(desk);
        assert.equal(point.x, desk.x);
        assert.equal(point.y, OFFICE_FOCUS.height);
        // The seat is on the far side of the desk from the spine: half way to it.
        assert.equal(point.z, desk.z - desk.facing * OFFICE_GEOMETRY.seat_offset_z / 2);
    }
    const cabinet = desks.find((desk) => desk.agent.kind === 'service')!;
    assert.deepEqual(focus_point(cabinet), { x: cabinet.x, y: OFFICE_FOCUS.height, z: cabinet.z });
});

test('a sent camera keeps its side, comes in to the focus distance, and never backs off', () => {
    const point = { x: 12, y: OFFICE_FOCUS.height, z: -7 };
    const far: CameraView = { position: { x: 3, y: 30, z: 40 }, target: { x: 3, y: 0, z: 10 } };
    const sent = focus_view(far, point, 1.56);
    assert.deepEqual(sent.target, point);
    assert.ok(Math.abs(distance(sent) - OFFICE_FOCUS.distance) < 1e-9);
    const side = (view: CameraView): Point3 => unit(sub(view.position, view.target));
    assert.ok(dot(side(sent), side(far)) > 1 - 1e-9, 'the direction it looked from');

    const close: CameraView = { position: { x: 0, y: 6, z: 8 }, target: { x: 0, y: 0, z: 0 } };
    assert.ok(Math.abs(distance(focus_view(close, point, 1.56)) - 10) < 1e-9, 'a closer camera keeps its distance');
    const against: CameraView = { position: { x: 0, y: 0.3, z: 0.4 }, target: { x: 0, y: 0, z: 0 } };
    assert.ok(Math.abs(distance(focus_view(against, point, 1.56)) - OFFICE_FOCUS.nearest) < 1e-9, 'not one zoomed against a robot');
    assert.ok(Math.abs(distance(focus_view(far, point, 1.56, 4.5)) - 4.5) < 1e-9, 'F asks for a closer frame and gets it');

    // A view half as wide as it is tall stands twice as far back: the same floor either side.
    assert.ok(Math.abs(distance(focus_view(far, point, 0.5)) - OFFICE_FOCUS.distance * 2) < 1e-9);

    const nowhere: CameraView = { position: { x: 1, y: 1, z: 1 }, target: { x: 1, y: 1, z: 1 } };
    const fallback = focus_view(nowhere, point, 1);
    assert.ok(Number.isFinite(fallback.position.x) && fallback.position.y > point.y, 'from the overlook, above the floor');
});

test('a camera left level or looking up still lands looking down, on the heading it had', () => {
    const point = { x: 12, y: OFFICE_FOCUS.height, z: -7 };
    const lowest = Math.sin((OFFICE_FOCUS.lowest_pitch_deg * Math.PI) / 180);
    for (const y of [0, -5]) {
        const sent = focus_view({ position: { x: 6, y, z: 8 }, target: { x: 0, y: 0, z: 0 } }, point, 1.56);
        const side = unit(sub(sent.position, sent.target));
        assert.ok(Math.abs(side.y - lowest) < 1e-9);
        assert.ok(Math.abs(side.x / side.z - 6 / 8) < 1e-9);
    }
    const under = focus_view({ position: { x: 0, y: -5, z: 0 }, target: { x: 0, y: 0, z: 0 } }, point, 1.56);
    assert.ok(under.position.y > point.y && under.position.z > point.z);
});

test('the wheel brakes on what is under the cursor, then crosses it, and never turns the view', () => {
    const { gap_fraction, min_step, standoff, pivot_min } = OFFICE_WHEEL;
    const ray = unit({ x: 0.3, y: -0.2, z: -1 });
    let view: CameraView = { position: { x: 0, y: 20, z: 30 }, target: { x: 0, y: 18, z: 10 } };
    const start = view;
    const facing = unit(sub(view.target, view.position));
    const wall = 25;
    const gone = (): number => dot(sub(view.position, start.position), ray);
    view = wheel_view(view, ray, wall, -1, 20);
    assert.ok(Math.abs(gone() - gap_fraction * (wall - standoff)) < 1e-9, 'a share of the way there');
    let last = gone();
    while (gone() < wall - standoff - min_step) {
        view = wheel_view(view, ray, wall - gone(), -1, 20);
        assert.ok(gone() - last >= min_step - 1e-9);
        last = gone();
    }
    for (let i = 0; i < 5; i++) view = wheel_view(view, ray, wall - gone(), -1, 20);
    assert.ok(gone() > wall, 'a few more notches carry it through');
    assert.ok(Math.abs(distance(view) - pivot_min) < 1e-9, 'with the pivot still ahead of the eye');
    assert.ok(Math.hypot(...Object.values(sub(view.position, start.position))) - gone() < 1e-9, 'along the ray alone');
    assert.ok(dot(unit(sub(view.target, view.position)), facing) > 1 - 1e-9);

    const out = wheel_view(view, ray, null, 1, 20);
    assert.ok(dot(sub(out.position, view.position), ray) < 0 && distance(out) > distance(view));
    const furthest: CameraView = { position: { x: 0, y: 0, z: OFFICE_WHEEL.pivot_max }, target: { x: 0, y: 0, z: 0 } };
    assert.deepEqual(wheel_view(furthest, { x: 0, y: 0, z: -1 }, null, 3, 20), furthest, 'backing out has an end');
});

test('a held pivot sits at the depth of what was grabbed, on the line of sight, ahead of the eye', () => {
    const view: CameraView = { position: { x: 0, y: 5, z: 10 }, target: { x: 0, y: 5, z: 9 } };
    assert.deepEqual(pivot_at(view, 12), { position: view.position, target: { x: 0, y: 5, z: -2 } });
    assert.equal(distance(pivot_at(view, 0.01)), OFFICE_WHEEL.pivot_min);
    assert.equal(pivot_at(view, -3), view);
});

test('a move is held positions, the first at once and the last the landing; one step lands at once', () => {
    const { steps, step_ms } = OFFICE_FOCUS;
    assert.equal(move_progress(0), 1 / steps);
    assert.equal(move_progress(step_ms - 1), 1 / steps, 'held, not eased');
    assert.equal(move_progress(step_ms), 2 / steps);
    assert.equal(move_progress((steps - 1) * step_ms), 1);
    assert.equal(move_progress(60_000), 1, 'a move left alone is where it was going');
    assert.equal(move_progress(-5), 1 / steps, 'a clock that ran back holds the first position');
    assert.equal(move_progress(0, 1), 1, 'reduced motion: one cut');
    assert.equal(move_progress(0, 0), 1);
});

test('the way between two views is a straight line', () => {
    const from: CameraView = { position: { x: 0, y: 10, z: 10 }, target: { x: 0, y: 0, z: 0 } };
    const to: CameraView = { position: { x: 6, y: 4, z: -2 }, target: { x: 6, y: 1, z: -8 } };
    assert.deepEqual(view_between(from, to, 0), from);
    assert.deepEqual(view_between(from, to, 1), to);
    assert.deepEqual(view_between(from, to, 0.5), { position: { x: 3, y: 7, z: 4 }, target: { x: 3, y: 0.5, z: -4 } });
});

const BOX = { min: { x: -30, y: -3, z: -25 }, max: { x: 30, y: 12, z: 25 } };

test('the clip planes close in on a stage seen from afar, and keep all of it', () => {
    const view = fit_view(stage(54, 44), 1.56)!;
    const forward = unit(sub(view.target, view.position));
    const planes = clip_planes(view.position, forward, BOX, 1.56);
    assert.ok(planes.near > 10, `near ${planes.near.toFixed(2)}: off the lens, where the depth buffer's precision goes`);
    assert.ok(planes.far > planes.near);
    const depths: number[] = [];
    for (const x of [BOX.min.x, BOX.max.x]) for (const y of [BOX.min.y, BOX.max.y]) for (const z of [BOX.min.z, BOX.max.z]) {
        depths.push(dot(sub({ x, y, z }, view.position), forward));
    }
    assert.ok(Math.max(...depths) < planes.far, 'the far plane is past the stage');
    assert.ok(planes.near >= Math.min(...depths) * OFFICE_CAMERA.near_slack - 1e-9, 'the near plane is out at the stage, less its slack');
});

test('the near plane never cuts what the view can show, wherever the camera stands', () => {
    // A fixed sequence, so a failure names the same camera every run.
    let seed = 7;
    const random = (): number => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed / 2147483648; };
    const between = (low: number, high: number): number => low + random() * (high - low);
    let checked = 0;
    let off_the_lens = 0;
    for (let i = 0; i < 400; i++) {
        const aspect = between(0.5, 2.5);
        const camera = { x: between(-90, 90), y: between(0.2, 70), z: between(-90, 90) };
        const target = { x: between(-30, 30), y: between(0, 2), z: between(-25, 25) };
        const forward = unit(sub(target, camera));
        const { near, far } = clip_planes(camera, forward, BOX, aspect);
        assert.ok(near >= OFFICE_CAMERA.near_min && far > near);
        if (near > OFFICE_CAMERA.near_min) off_the_lens += 1;
        const view = { position: camera, target };
        for (let j = 0; j < 40; j++) {
            const point = { x: between(BOX.min.x, BOX.max.x), y: between(BOX.min.y, BOX.max.y), z: between(BOX.min.z, BOX.max.z) };
            const mark = seen(view, point, aspect);
            // Out of the view, or nearer than arm's length (cut by design: `near_min`).
            if (mark.depth < OFFICE_CAMERA.near_min || Math.abs(mark.x) > 1 || Math.abs(mark.y) > 1) continue;
            checked += 1;
            assert.ok(mark.depth >= near && mark.depth <= far, `camera ${JSON.stringify(camera)} cut a point it could see`);
        }
    }
    // The property is only worth its name if the sample reached both regimes.
    assert.ok(checked > 1000, `${checked} visible points checked`);
    assert.ok(off_the_lens > 100 && off_the_lens < 400, `${off_the_lens} of 400 cameras stood clear of the stage`);
});

test('a camera in among the desks keeps the near plane at arm’s length', () => {
    const planes = clip_planes({ x: 2, y: 1.5, z: 3 }, unit({ x: 0.3, y: -0.2, z: -1 }), BOX, 1.4);
    assert.equal(planes.near, OFFICE_CAMERA.near_min);
    assert.ok(planes.far > 25, 'and still sees to the far wall');
});

test('WASD follows yaw, Space and either Shift stay vertical and diagonals keep the same speed', () => {
    const view = { position: { x: -4, y: 8, z: 0 }, target: { x: 0, y: 0, z: 0 } };
    const fly = (...keys: string[]) => flight_delta(view, new Set(keys), 16);
    const speed = fly('KeyW').x;
    assert.ok(speed > 0);
    assert.equal(fly('KeyS').x, -speed);
    assert.equal(fly('KeyD').z, speed);
    assert.equal(fly('KeyA').z, -speed);
    assert.equal(fly('Space').y, speed);
    assert.equal(fly('ShiftLeft').y, -speed);
    assert.equal(fly('ShiftRight').y, -speed);
    assert.equal(fly('KeyW', 'KeyS').x, 0);
    const diagonal = fly('Space', 'KeyW', 'KeyD');
    assert.ok(Math.abs(Math.hypot(diagonal.x, diagonal.y, diagonal.z) - speed) < 1e-9);
    const keys = new Set(['KeyW']);
    assert.equal(flight_delta(view, keys, 32).x, speed * 2);
    assert.deepEqual(flight_delta(view, keys, 5000), flight_delta(view, keys, 50));
    assert.equal(flight_delta({position: view.target, target: view.target}, keys, 10).z, -0.02);
});

test('a focused screen fills the limiting dimension without cropping', () => {
    for (const aspect of [0.45, 1, 1.5, 2.2]) {
        const distance = screen_distance(4.56, 2.96, aspect);
        const h = 2 * TAN * distance;
        assert.ok(Math.abs(Math.max(4.56 / (aspect * h), 2.96 / h) - 0.98) < 1e-9);
    }
});
