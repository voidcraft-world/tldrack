import assert from 'node:assert/strict';
import test from 'node:test';
import { Group, Mesh, MeshBasicMaterial, PerspectiveCamera, PlaneGeometry, Ray, Raycaster, Vector2, Vector3 } from 'three';
import { OFFICE_CAMERA } from '../../src/agent-office/office-camera.ts';
import { surface_hit, surface_pan } from '../../src/agent-office/office-surface.ts';

function view_at(eye: Vector3, target: Vector3) {
    const camera = new PerspectiveCamera(OFFICE_CAMERA.fov_deg, 1.6, 0.1, 100);
    camera.position.copy(eye);
    camera.lookAt(target);
    const aim = (x = 0, y = 0) => {
        camera.updateMatrixWorld();
        const raycaster = new Raycaster();
        raycaster.setFromCamera(new Vector2(x, y), camera);
        return raycaster;
    };
    return { camera, aim };
}

test('ground drag keeps altitude and the grabbed point under the cursor beyond the mesh edge', () => {
    const floor = new Mesh(new PlaneGeometry(1, 1));
    floor.rotation.x = -Math.PI / 2;
    const origin = new Vector3();
    const { camera, aim } = view_at(new Vector3(0, 4, 3), origin);
    const slide = surface_pan(floor, aim());
    assert.ok(slide);
    const outside = aim(0.8, 0.5);
    assert.equal(surface_hit(floor, outside), undefined);
    floor.rotation.x = 0;
    for (const [x, y] of [
        [0.8, 0.5],
        [-0.4, 0.2],
        [0, 0],
    ]) {
        const delta = slide(aim(x, y).ray);
        assert.ok(delta);
        camera.position.add(delta);
        camera.updateMatrixWorld();
        const projected = origin.clone().project(camera);
        assert.ok(Math.abs(projected.x - x) < 1e-8 && Math.abs(projected.y - y) < 1e-8);
        assert.ok(Math.abs(camera.position.y - 4) < 1e-8);
    }
    assert.ok(camera.position.distanceTo(new Vector3(0, 4, 3)) < 1e-8);
});

test('a wall or tilted lid uses its world normal even inside a transformed parent', () => {
    for (const tilt of [0, -0.25]) {
        const parent = new Group();
        parent.position.set(3, 3, -5);
        parent.rotation.y = 0.7;
        const lid = new Mesh(new PlaneGeometry(4, 3));
        lid.rotation.x = tilt;
        parent.add(lid);
        const normal = lid.getWorldDirection(new Vector3());
        const { aim } = view_at(parent.position.clone().addScaledVector(normal, 4), parent.position);
        const slide = surface_pan(parent, aim());
        assert.ok(slide);
        const delta = slide(aim(0.3, -0.4).ray);
        assert.ok(delta && delta.y > 0 && Math.abs(normal.dot(delta)) < 1e-8);
        assert.equal(slide(new Ray(new Vector3(3, 3, -5), new Vector3(1, 0, 0).applyQuaternion(parent.quaternion))), null);
    }
});

test('empty space, distant and edge-on faces leave the orbit pan alone', () => {
    const wall = new Mesh(new PlaneGeometry(10, 10), new MeshBasicMaterial());
    const target = new Vector3(0, 2, 0);
    const distant = view_at(new Vector3(0, 2, 20), target).aim();
    assert.equal(surface_pan(new Group(), distant), null);
    assert.equal(surface_pan(wall, distant), null);
    assert.ok(surface_pan(wall, distant, true), 'an explicitly focused display remains pannable in a narrow pane');
    assert.equal(surface_pan(wall, view_at(new Vector3(4, 2, 1), target).aim()), null);
    const near = view_at(new Vector3(0, 2, 4), target).aim();
    wall.material.visible = false;
    assert.equal(surface_pan(wall, near), null);
});

test('vertical panning stops at floor clearance', () => {
    const wall = new Mesh(new PlaneGeometry(4, 3));
    const { aim } = view_at(new Vector3(0, 0.4, 3), new Vector3(0, 0.4, 0));
    const slide = surface_pan(wall, aim());
    const delta = slide?.(aim(0.5, 0.75).ray);
    assert.ok(delta);
    assert.equal(delta.y + 0.4, OFFICE_CAMERA.floor_clearance);
    assert.ok(delta.x < 0, 'a downward diagonal can still slide sideways');
    assert.ok(Math.abs(delta.z) < 1e-8);
});
