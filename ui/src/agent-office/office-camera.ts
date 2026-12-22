/**
 * The office camera's arithmetic: what FIT frames, where a pressed rack row sends the camera,
 * and how deep the camera sees. Pure (no three, no DOM): `AgentOfficeView.vue` holds the camera
 * and applies these. Tested by `tests/unit/office-camera.test.ts`.
 *
 * FIT IS THE TIGHT FRAME. The view is a pyramid with a fixed direction (`overlook_pitch_deg`
 * down over the floor); FIT slides its apex until the pyramid's sides touch the outermost of the
 * points the stage names, on whichever axis runs out first, and centres the other. Framing a
 * circle round the office instead fits its longest side into the view's shortest, which left a
 * wide office in a wide pane with a third of the view empty.
 *
 * THE CAMERA GOES WHERE THE RACK'S PANE GOES. A row pressed in the rack sends the camera to that
 * agent's desk, so where an agent sits is learned by using the rack, with no map to study. The
 * camera keeps the side it was looking from (the operator's bearings are worth more than a
 * canonical angle) and comes in to `OFFICE_FOCUS.distance`, or keeps a closer distance down to
 * `OFFICE_FOCUS.nearest`. A camera left against one robot, or looking level or up, would
 * otherwise carry that to every agent after it, so `lowest_pitch_deg` holds it above the desks. It gets
 * there in held positions, never eased: the office's rule (`agent-office-scene.ts`
 * `OFFICE_MOTION` owns why), and the two stops on the way are what say which way it went.
 * Reduced motion lands in one.
 *
 * THE CLIP PLANES HUG THE STAGE. A depth buffer spends its precision between the near plane and
 * the far one, nearly all of it just past the near one: what is left at distance z grows with
 * z² / near. A near plane fixed at arm's length, with the camera backed off to see a whole
 * office, left surfaces centimetres apart sharing one depth value, and they tore through each
 * other in stripes. So both planes follow the stage: as far out as the nearest thing drawn,
 * as far back as the furthest.
 */
import { OFFICE_GEOMETRY, type OfficeDesk } from '../engine/terminal/agent-office-logic.ts';

export interface Point3 {
    x: number;
    y: number;
    z: number;
}
/** A camera's place: where it stands and the point it orbits. */
export interface CameraView {
    position: Point3;
    target: Point3;
}
/** An axis-aligned box, corner to corner. A three.js `Box3` is one. */
export interface StageBox {
    min: Point3;
    max: Point3;
}

export const OFFICE_CAMERA = {
    /** The vertical field of view, degrees. */
    fov_deg: 42,
    /** FIT's pitch above the floor, looking down over the office. */
    overlook_pitch_deg: 52,
    /** The share of the view FIT's points span on the axis that runs out first. 1 is edge to
     *  edge; above 1 crops, below 1 leaves a margin. */
    fit_fill: 1,
    /** Clearance for both orbiting and descending. */
    floor_clearance: 0.25,
    /** The near plane with the camera in among the desks: nothing a hand's width off is cut. */
    near_min: 0.1,
    /** The planes stand this far clear of the stage's box, as shares of its depth. */
    near_slack: 0.9,
    far_slack: 1.1,
    /** The planes with no stage to measure. */
    far_max: 2000,
} as const;

/** Translate the eye and orbit pivot together. Forward follows the heading on the floor,
 * so a steep overlook can still travel across the room. */
export function flight_delta(view: CameraView, keys: ReadonlySet<string>, elapsed_ms: number): Point3 {
    const x = view.target.x - view.position.x;
    const z = view.target.z - view.position.z;
    const heading = Math.hypot(x, z);
    const fx = heading ? x / heading : 0;
    const fz = heading ? z / heading : -1;
    const ahead = Number(keys.has('KeyW')) - Number(keys.has('KeyS'));
    const right = Number(keys.has('KeyD')) - Number(keys.has('KeyA'));
    const up = Number(keys.has('Space')) - Number(keys.has('ShiftLeft') || keys.has('ShiftRight'));
    // Cover a similar share of the view per second at the overlook and up close.
    const speed = Math.max(2, Math.hypot(heading, view.target.y - view.position.y) * 0.65);
    const step = (speed * Math.min(50, Math.max(0, elapsed_ms))) / (1000 * Math.max(1, Math.hypot(ahead, right, up)));
    return {
        x: (fx * ahead - fz * right) * step,
        y: up * step,
        z: (fz * ahead + fx * right) * step,
    };
}

/** The wheel's travel, matched to voidcraft.world's orbit at the office's scale (1 unit here is 50 there). */
export const OFFICE_WHEEL = {
    /** `deltaY` of one notch. */
    notch: 100,
    /** One notch covers this share of the way to whatever is under the cursor: the brake. */
    gap_fraction: 0.12,
    /** And never less than this, so a few more notches cross a surface instead of stalling on it. */
    min_step: 0.4,
    /** The brake settles this far off the surface. */
    standoff: 0.8,
    /** With nothing under the cursor, the share of the stage's half-span that stands in for the distance. */
    miss_share: 0.25,
    /** The orbit's pivot is never closer than this. From there the wheel carries it along. */
    pivot_min: 1,
    pivot_max: 400,
} as const;

/**
 * Where a turn of the wheel leaves the camera. ZOOM IS TRAVEL: the eye moves along `ray`, the unit
 * vector through the cursor, by a share of `gap` (the distance to what is under it, null for
 * nothing), and keeps its facing. Shrinking the distance to the pivot instead could only ever
 * approach the pivot. The travel comes off that distance until `pivot_min`; past it the pivot
 * moves ahead with the eye. `notches` is negative toward the cursor.
 */
export function wheel_view(from: CameraView, ray: Point3, gap: number | null, notches: number, half: number): CameraView {
    const x = from.target.x - from.position.x;
    const y = from.target.y - from.position.y;
    const z = from.target.z - from.position.z;
    const radius = Math.hypot(x, y, z);
    if (radius < 1e-6 || !Number.isFinite(notches)) return from;
    const { gap_fraction, min_step, standoff, miss_share, pivot_min, pivot_max } = OFFICE_WHEEL;
    const remaining = Math.max(0, (gap ?? half * miss_share) - standoff);
    const wanted = Math.max(gap_fraction * remaining, min_step) * notches;
    const next = Math.min(Math.max(radius, pivot_max), Math.max(Math.min(radius, pivot_min), radius + wanted));
    // Backing out stops with the pivot at its furthest. Going in never runs out.
    const travel = notches > 0 ? radius - next : -wanted;
    const position = { x: from.position.x + ray.x * travel, y: from.position.y + ray.y * travel, z: from.position.z + ray.z * travel };
    const ahead = next / radius;
    return { position, target: { x: position.x + x * ahead, y: position.y + y * ahead, z: position.z + z * ahead } };
}

/** Bring the orbit's pivot to `depth` along the view, so a drag turns round what it took hold of. The picture holds still. */
export function pivot_at(view: CameraView, depth: number): CameraView {
    const x = view.target.x - view.position.x;
    const y = view.target.y - view.position.y;
    const z = view.target.z - view.position.z;
    const radius = Math.hypot(x, y, z);
    if (radius < 1e-6 || !(depth > 0)) return view;
    const scale = Math.min(OFFICE_WHEEL.pivot_max, Math.max(OFFICE_WHEEL.pivot_min, depth)) / radius;
    return {
        position: view.position,
        target: { x: view.position.x + x * scale, y: view.position.y + y * scale, z: view.position.z + z * scale },
    };
}

/** A screen facing the lens fills the limiting axis with a one percent margin on each edge. */
export function screen_distance(width: number, height: number, aspect: number): number {
    return Math.max(width / aspect, height) / (2 * Math.tan(rad(OFFICE_CAMERA.fov_deg) / 2) * 0.98);
}

export const OFFICE_FOCUS = {
    /** How far the camera stands from the agent it was sent to: the agent, the desks beside it
     *  and its room's name in one view. A camera already closer keeps its distance. */
    distance: 13,
    /** The closest a pressed row leaves the camera, however far in it was zoomed. */
    nearest: 8,
    /** The shallowest it looks down from. */
    lowest_pitch_deg: 20,
    /** The orbit's pivot above the floor: a robot's chest, so the agent is the centre and not its feet. */
    height: 0.9,
    /** The move's held positions, the last one the landing, and how long each of the others holds. */
    steps: 3,
    step_ms: 60,
} as const;

const rad = (degrees: number): number => (degrees * Math.PI) / 180;

/**
 * The view FIT takes: the tight frame round `points` (the header's FIT IS THE TIGHT FRAME owns
 * why), for a view `aspect` wide per unit high. The target is where the view's centre line
 * meets the floor, so the orbit pivots on what is in the middle of the screen. Null with
 * nothing to frame.
 */
export function fit_view(points: readonly Point3[], aspect: number): CameraView | null {
    if (points.length === 0 || !(aspect > 0)) return null;
    const pitch = rad(OFFICE_CAMERA.overlook_pitch_deg);
    const sin = Math.sin(pitch);
    const cos = Math.cos(pitch);
    const tan_y = Math.tan(rad(OFFICE_CAMERA.fov_deg) / 2) * OFFICE_CAMERA.fit_fill;
    const tan_x = tan_y * aspect;
    // Each point in the camera's own axes: right is +x, up is (0, cos, −sin), forward is (0, −sin, −cos).
    // A point is in view when |x − cx| ≤ (z − cz)·tan_x, and the same for y: four half-planes
    // per point, and the apex (cx, cy, cz) sits where the outermost pair on an axis cross.
    let left = Infinity,
        right = -Infinity,
        bottom = Infinity,
        top = -Infinity;
    for (const point of points) {
        const y = point.y * cos - point.z * sin;
        const z = -point.y * sin - point.z * cos;
        left = Math.min(left, point.x + tan_x * z);
        right = Math.max(right, point.x - tan_x * z);
        bottom = Math.min(bottom, y + tan_y * z);
        top = Math.max(top, y - tan_y * z);
    }
    // The further back of the two axes' apexes holds both; the other axis is centred in its slack.
    const cz = Math.min((left - right) / (2 * tan_x), (bottom - top) / (2 * tan_y));
    const cx = (left + right) / 2;
    const cy = (bottom + top) / 2;
    const position = { x: cx, y: cy * cos - cz * sin, z: -cy * sin - cz * cos };
    // Down the centre line to the floor. A stage wholly above the camera has no such point:
    // hold the pivot one unit ahead instead of behind the lens.
    const reach = Math.max(1, position.y / sin);
    return { position, target: { x: position.x, y: position.y - reach * sin, z: position.z - reach * cos } };
}

/** Where the camera looks when sent to `desk`: between the robot and its screen, at chest
 *  height. A server cabinet has no seat: its own centre. */
export function focus_point(desk: OfficeDesk): Point3 {
    const seat = desk.agent.kind === 'service' ? 0 : OFFICE_GEOMETRY.seat_offset_z / 2;
    return { x: desk.x, y: OFFICE_FOCUS.height, z: desk.z - desk.facing * seat };
}

/** The camera's place once sent to `point`, from where it stands now: the same side, between
 *  `OFFICE_FOCUS.nearest` and `distance` away (the header's THE CAMERA GOES WHERE THE RACK'S PANE
 *  GOES owns why). A view taller than it is wide stands back in proportion, so a narrow pane
 *  still shows the desks either side. A camera standing on its own target has no side: the
 *  overlook's. */
export function focus_view(from: CameraView, point: Point3, aspect: number, distance: number = OFFICE_FOCUS.distance): CameraView {
    let dx = from.position.x - from.target.x;
    let dy = from.position.y - from.target.y;
    let dz = from.position.z - from.target.z;
    let length = Math.hypot(dx, dy, dz);
    if (length < 1e-6) {
        const pitch = rad(OFFICE_CAMERA.overlook_pitch_deg);
        dx = 0;
        dy = Math.sin(pitch);
        dz = Math.cos(pitch);
        length = 1;
    }
    const lowest = rad(OFFICE_FOCUS.lowest_pitch_deg);
    if (dy < length * Math.sin(lowest)) {
        const across = Math.hypot(dx, dz);
        // Straight up from below has no heading: the overlook's side.
        const flat = length * Math.cos(lowest);
        dx = across > 1e-6 ? (dx / across) * flat : 0;
        dz = across > 1e-6 ? (dz / across) * flat : flat;
        dy = length * Math.sin(lowest);
    }
    const narrow = Math.max(1, aspect > 0 ? 1 / aspect : 1);
    const nearest = Math.min(distance, OFFICE_FOCUS.nearest);
    const scale = (Math.max(nearest, Math.min(length, distance * narrow)) || 1) / length;
    return {
        position: { x: point.x + dx * scale, y: point.y + dy * scale, z: point.z + dz * scale },
        target: { x: point.x, y: point.y, z: point.z },
    };
}

/** How far along a move the camera is held, `elapsed_ms` after it began, 0..1: `steps` held
 *  positions, the first one at once and the last one the landing. One step lands at once. */
export function move_progress(elapsed_ms: number, steps: number = OFFICE_FOCUS.steps, step_ms: number = OFFICE_FOCUS.step_ms): number {
    const count = Math.max(1, Math.floor(steps));
    return Math.min(count, 1 + Math.max(0, Math.floor(elapsed_ms / step_ms))) / count;
}

/** `progress` of the way from one view to another, in a straight line. */
export function view_between(from: CameraView, to: CameraView, progress: number): CameraView {
    const mix = (a: Point3, b: Point3): Point3 => ({
        x: a.x + (b.x - a.x) * progress,
        y: a.y + (b.y - a.y) * progress,
        z: a.z + (b.z - a.z) * progress,
    });
    return { position: mix(from.position, to.position), target: mix(from.target, to.target) };
}

/**
 * The near and far planes for a camera at `camera` looking along the unit vector `forward`,
 * over a stage that lies wholly inside `box` (the header's THE CLIP PLANES HUG THE STAGE owns
 * why). Depth is measured along `forward`, so two things bound the nearest visible depth from
 * below: the box's nearest corner along that line, and the box's distance from the lens
 * shortened by the widest angle the view reaches (its corner). With the lens inside the box
 * both are nothing, and the near plane is `near_min`.
 */
export function clip_planes(camera: Point3, forward: Point3, box: StageBox, aspect: number): { near: number; far: number } {
    let nearest = Infinity;
    let furthest = -Infinity;
    for (const x of [box.min.x, box.max.x])
        for (const y of [box.min.y, box.max.y])
            for (const z of [box.min.z, box.max.z]) {
                const depth = (x - camera.x) * forward.x + (y - camera.y) * forward.y + (z - camera.z) * forward.z;
                nearest = Math.min(nearest, depth);
                furthest = Math.max(furthest, depth);
            }
    const outside = (value: number, low: number, high: number): number => Math.max(low - value, 0, value - high);
    const distance = Math.hypot(
        outside(camera.x, box.min.x, box.max.x),
        outside(camera.y, box.min.y, box.max.y),
        outside(camera.z, box.min.z, box.max.z)
    );
    const tan = Math.tan(rad(OFFICE_CAMERA.fov_deg) / 2);
    const corner_cos = 1 / Math.sqrt(1 + tan * tan * (1 + aspect * aspect));
    const near = Math.max(OFFICE_CAMERA.near_min, Math.max(nearest, distance * corner_cos) * OFFICE_CAMERA.near_slack);
    // A stage wholly behind the lens draws nothing: any far plane past the near one will do.
    return { near, far: Math.max(furthest * OFFICE_CAMERA.far_slack, near * 2) };
}
