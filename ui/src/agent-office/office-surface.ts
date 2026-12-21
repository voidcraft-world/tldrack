import { Matrix3, Mesh, PlaneGeometry, Spherical, Vector3, type Object3D, type Ray, type Raycaster } from 'three';
import { OFFICE_CAMERA } from './office-camera.ts';

/** F and surface panning see the same solid face. Invisible selection boxes, names and
 * outline copies would intercept the ray before it reached the actual desk or monitor. */
export function surface_hit(root: Object3D, raycaster: Raycaster) {
    root.updateWorldMatrix(true, true);
    const surfaces: Mesh[] = [];
    root.traverseVisible((object) => {
        if (object instanceof Mesh && object.material.visible && object.name !== 'office-outline-glow') surfaces.push(object);
    });
    return raycaster.intersectObjects(surfaces, false)[0];
}

// Reach grows with the stage's half-span, with the original eight office units as a minimum.
const MIN_REACH = 8;
const MIN_INCIDENCE = 0.38;
const FLOOR = { facing: 0.56, reach: 0.35, square: 0.88, extended: 0.95 };
const WALL = { facing: 0.72, reach: 0.45, square: 0.98, extended: 0.9 };

export interface SurfacePan {
    normal: Vector3;
    extended: boolean;
    slide: (ray: Ray) => Vector3 | null;
}

/** Hover and press share a test. A slight retreat on the same face keeps the cue steady.
 * A wall uses perpendicular depth even at its corners, a floor uses distance along the ray. */
export function surface_pan(root: Object3D, raycaster: Raycaster, focused = false, half = 0, prior?: SurfacePan | null): SurfacePan | null {
    const hit = surface_hit(root, raycaster);
    if (!hit?.face) return null;
    const object = hit.object;
    // A robot, chair or lamp in front of the floor isn't a wall.
    if (
        !(object instanceof Mesh && object.geometry instanceof PlaneGeometry) &&
        object.parent?.name !== 'board' &&
        object.parent?.name !== 'device-hinge' &&
        object.name !== 'repo-island' &&
        object.name !== 'repo-water'
    )
        return null;
    const normal = hit.face.normal.clone().applyNormalMatrix(new Matrix3().getNormalMatrix(object.matrixWorld));
    const floor = normal.y > Math.SQRT1_2;
    const incidence = -normal.dot(raycaster.ray.direction);
    if (normal.y < -Math.SQRT1_2 || incidence < MIN_INCIDENCE) return null;
    const aim = -normal.dot(raycaster.camera.getWorldDirection(new Vector3()));
    const continuing = prior && normal.dot(prior.normal) > 0.9999;
    const face = floor ? FLOOR : WALL;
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
        if (facing < MIN_INCIDENCE) return null;
        delta.copy(previous);
        previous.copy(ray.direction).multiplyScalar(depth / facing);
        delta.sub(previous);
        const below = OFFICE_CAMERA.floor_clearance - ray.origin.y - delta.y;
        if (below > 0 && up.y > 1e-6) delta.addScaledVector(up, below / up.y);
        return delta;
    }
    return { normal, extended, slide };
}

/** Turn the orbit pivot around a stationary eye. Sample gain at the midpoint so retracing a
 * drag cancels it, including the faster turn near the canvas edge. */
export function free_look(eye: Vector3, target: Vector3, dx: number, dy: number, mid_x: number, mid_y: number): void {
    const edge = Math.min(1, Math.max(Math.abs(mid_x), Math.abs(mid_y)));
    const speed = 0.002 * (1.5 + 0.9 * edge * edge);
    const offset = new Spherical().setFromVector3(eye.clone().sub(target));
    offset.theta -= dx * speed;
    offset.phi = Math.max(0.05, Math.min(Math.PI - 0.05, offset.phi - dy * speed));
    target.setFromSpherical(offset).negate().add(eye);
}
