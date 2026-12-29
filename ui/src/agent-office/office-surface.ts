import { BackSide, Matrix3, Mesh, PlaneGeometry, Spherical, Vector3, type Object3D, type Ray, type Raycaster } from 'three';
import { OFFICE_CAMERA } from './office-camera.ts';

type SurfaceRoot = Object3D | Object3D[];

/** F and surface panning see the same solid face. Invisible selection boxes, names and
 * outline copies would intercept the ray before it reached the actual desk or monitor. */
export function surface_hit(root: SurfaceRoot, raycaster: Raycaster) {
    const surfaces: Mesh[] = [];
    for (const group of Array.isArray(root) ? root : [root]) {
        group.updateWorldMatrix(true, true);
        group.traverseVisible((object) => {
            if (object instanceof Mesh && object.material.visible && object.name !== 'office-outline-glow') surfaces.push(object);
        });
    }
    return raycaster.intersectObjects(surfaces, false)[0];
}

// Reach grows with the stage's half-span, with a minimum for small offices. The office is mostly
// looked down on, so the floor answers from past FIT's distance and at a shallow angle, and only a
// view near level, or far out, turns in place. A wall has to be faced: it is usually in the way.
// `facing` is the camera's angle to the face, `incidence` the pointer ray's own: a grazing ray
// would throw the camera across the room for a few pixels.
const MIN_REACH = 16;
const FLOOR = { facing: 0.3, incidence: 0.2, reach: 5, square: 0.88, extended: 7 };
// FIT looks down as little as 14 degrees over a single row of floating agents.
const ISLAND_FLOOR = { ...FLOOR, facing: 0.22 };
const WALL = { facing: 0.6, incidence: 0.3, reach: 0.9, square: 0.95, extended: 1.8 };

export interface SurfacePan {
    normal: Vector3;
    extended: boolean;
    slide: (ray: Ray) => Vector3 | null;
}

/** Hover and press share a test. A slight retreat on the same face keeps the cue steady.
 * A wall uses perpendicular depth even at its corners, a floor uses distance along the ray. */
export function surface_pan(
    root: SurfaceRoot,
    raycaster: Raycaster,
    focused = false,
    half = 0,
    prior?: SurfacePan | null
): SurfacePan | null {
    const hit = surface_hit(root, raycaster);
    const { camera } = raycaster;
    // A ray that no camera cast has no view to judge: the operator is facing nothing.
    if (!hit?.face || !camera) return null;
    const object = hit.object;
    const room = object.name === 'porcelain';
    const platform = object.name === 'agent-tile' || object.parent?.name === 'agent-tile' || object.name === 'bot-island';
    // A robot, chair or lamp in front of the floor isn't a wall.
    if (
        !room &&
        !platform &&
        !(object instanceof Mesh && object.geometry instanceof PlaneGeometry) &&
        object.parent?.name !== 'board' &&
        object.parent?.name !== 'device-hinge' &&
        object.name !== 'repo-island' &&
        object.name !== 'repo-water'
    )
        return null;
    const normal = hit.face.normal.clone().applyNormalMatrix(new Matrix3().getNormalMatrix(object.matrixWorld));
    // The cutaway room draws the inside of a box. Three reports the outward triangle normal.
    if (object instanceof Mesh && object.material.side === BackSide) normal.negate();
    // Crossing a rim or a little hillside still grabs the level of the platform.
    if (platform) normal.set(0, 1, 0);
    const floor = normal.y > Math.SQRT1_2;
    const incidence = -normal.dot(raycaster.ray.direction);
    const island_floor = room || platform || object.name === 'coast-floor';
    const face = floor ? (island_floor ? ISLAND_FLOOR : FLOOR) : WALL;
    if (normal.y < -Math.SQRT1_2 || incidence < face.incidence) return null;
    const aim = -normal.dot(camera.getWorldDirection(new Vector3()));
    const continuing = prior && normal.dot(prior.normal) > 0.9999;
    const minimum = face.facing - (continuing ? 0.035 : 0);
    const extended = aim >= face.square - (continuing && prior.extended ? 0.012 : 0);
    const reach = extended ? face.extended : face.reach;
    const limit = Math.max(MIN_REACH, half * reach) * (continuing ? 1.06 : 1);
    const depth = hit.distance * incidence;
    // F may frame a display from farther away in a narrow pane.
    if (!focused && (aim < minimum || (floor ? hit.distance : depth) > limit)) return null;

    // Keep one plane through the entire drag. Subtract eye-relative intersections so reversing
    // at floor clearance responds immediately, even after a long push against the limit.
    const previous = raycaster.ray.direction.clone().multiplyScalar(hit.distance);
    const delta = new Vector3();
    const up = new Vector3(0, 1, 0).projectOnPlane(normal);
    function slide(ray: Ray): Vector3 | null {
        const facing = -normal.dot(ray.direction);
        if (facing < face.incidence) return null;
        delta.copy(previous);
        previous.copy(ray.direction).multiplyScalar(depth / facing);
        delta.sub(previous);
        const below = OFFICE_CAMERA.floor_clearance - ray.origin.y - delta.y;
        if (below > 0 && up.y > 1e-6) delta.addScaledVector(up, below / up.y);
        return delta;
    }
    return { normal, extended, slide };
}

/** Swing the orbit pivot around a stationary eye: positive yaw looks left, positive pitch up. */
export function turn_view(eye: Vector3, target: Vector3, yaw: number, pitch: number): void {
    const offset = new Spherical().setFromVector3(eye.clone().sub(target));
    offset.theta += yaw;
    offset.phi = Math.max(0.05, Math.min(Math.PI - 0.05, offset.phi + pitch));
    target.setFromSpherical(offset).negate().add(eye);
}

/** Sample gain at the midpoint so retracing a drag cancels it, including the faster turn near the canvas edge. */
export function free_look(eye: Vector3, target: Vector3, dx: number, dy: number, mid_x: number, mid_y: number): void {
    const edge = Math.min(1, Math.max(Math.abs(mid_x), Math.abs(mid_y)));
    const speed = 0.002 * (1.5 + 0.9 * edge * edge);
    turn_view(eye, target, -dx * speed, -dy * speed);
}
