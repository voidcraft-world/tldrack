import { Matrix3, Mesh, Plane, Vector3, type Object3D, type Ray, type Raycaster } from 'three';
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

// Perpendicular clearance in office units. A focused screen can stand farther away in a tall pane.
const PAN_REACH = 8;
const MIN_FACING = Math.SQRT1_2;
const MIN_INCIDENCE = 0.25;

/** Pick once. Keep the grabbed point under the cursor by sliding the eye and pivot by
 * the same vector on the infinite plane, even after crossing the edge of the mesh.
 * Grazing rays approach infinity near the horizon, so stop short of that singularity. */
export function surface_pan(root: Object3D, raycaster: Raycaster, focused = false) {
    const hit = surface_hit(root, raycaster);
    if (!hit?.face) return null;
    const normal = hit.face.normal.clone().applyNormalMatrix(new Matrix3().getNormalMatrix(hit.object.matrixWorld));
    const plane = new Plane().setFromNormalAndCoplanarPoint(normal, hit.point);
    const forward = raycaster.camera.getWorldDirection(new Vector3());
    if (!focused && (plane.distanceToPoint(raycaster.ray.origin) > PAN_REACH || -normal.dot(forward) < MIN_FACING)) return null;
    if (-normal.dot(raycaster.ray.direction) < MIN_INCIDENCE) return null;

    const delta = new Vector3();
    const up = new Vector3(0, 1, 0).projectOnPlane(normal);
    return (ray: Ray): Vector3 | null => {
        if (-normal.dot(ray.direction) < MIN_INCIDENCE || !ray.intersectPlane(plane, delta)) return null;
        delta.subVectors(hit.point, delta);
        // At the floor, remove just the excess descent along the face. Keep sideways travel.
        const below = OFFICE_CAMERA.floor_clearance - ray.origin.y - delta.y;
        if (below > 0 && up.y > 1e-6) delta.addScaledVector(up, below / up.y);
        return delta;
    };
}
