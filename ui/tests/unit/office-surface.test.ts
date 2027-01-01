import assert from 'node:assert/strict';
import test from 'node:test';
import { OfficeLinks } from '../../src/engine/terminal/office-links.ts';
import { BoxGeometry, Group, Mesh, MeshBasicMaterial, PerspectiveCamera, PlaneGeometry, Ray, Raycaster, Vector2, Vector3 } from 'three';
import { create_scenery } from '../../src/agent-office/agent-scenery.ts';
import { OFFICE_CAMERA } from '../../src/agent-office/office-camera.ts';
import { free_look, surface_hit, surface_pan } from '../../src/agent-office/office-surface.ts';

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
    const pan = surface_pan(floor, aim());
    assert.ok(pan);
    const outside = aim(0.8, 0.5);
    assert.equal(surface_hit(floor, outside), undefined);
    floor.rotation.x = 0;
    for (const [x, y] of [
        [0.8, 0.5],
        [-0.4, 0.2],
        [0, 0],
    ]) {
        const delta = pan.slide(aim(x, y).ray);
        assert.ok(delta);
        camera.position.add(delta);
        camera.updateMatrixWorld();
        const projected = origin.clone().project(camera);
        assert.ok(Math.abs(projected.x - x) < 1e-8 && Math.abs(projected.y - y) < 1e-8);
        assert.ok(Math.abs(camera.position.y - 4) < 1e-8);
    }
    assert.ok(camera.position.distanceTo(new Vector3(0, 4, 3)) < 1e-8);
});

test('White Tiles grabs the inside face, leaving the cutaway, ceiling and far wall to free look', () => {
    const room = create_scenery('tiles');
    room.resize(10, 18);
    const eye = new Vector3(0, 3, 0);
    const wall = view_at(eye, new Vector3(1, 3, 0));
    const pan = surface_pan(room.surface, wall.aim());
    assert.ok(pan);
    assert.ok(pan.normal.distanceTo(new Vector3(-1, 0, 0)) < 1e-8);
    const delta = pan.slide(wall.aim(0.15, -0.25).ray);
    assert.ok(delta && Math.abs(delta.x) < 1e-8 && delta.y > 0 && delta.z < 0);
    const outside = view_at(new Vector3(-50, 3, 0), eye).aim();
    assert.equal(surface_hit(room.surface, outside)?.point.x, 10);
    assert.equal(surface_pan(room.surface, outside), null);
    assert.equal(surface_pan(room.surface, view_at(eye, new Vector3(0, 10, 0)).aim()), null);
    room.dispose();
});

test('a ray that no camera cast finds the floor and grabs nothing', () => {
    const floor = new Mesh(new PlaneGeometry(1, 1));
    floor.rotation.x = -Math.PI / 2;
    const raycaster = new Raycaster(new Vector3(0, 4, 0), new Vector3(0, -1, 0));
    assert.equal(surface_hit(floor, raycaster)?.object, floor);
    assert.equal(surface_pan(floor, raycaster), null);
    raycaster.camera = view_at(new Vector3(0, 4, 0.001), new Vector3()).camera;
    raycaster.camera.updateMatrixWorld();
    assert.ok(surface_pan(floor, raycaster));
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
        const pan = surface_pan(parent, aim());
        assert.ok(pan);
        const delta = pan.slide(aim(0.3, -0.4).ray);
        assert.ok(delta && delta.y > 0 && Math.abs(normal.dot(delta)) < 1e-8);
        assert.equal(pan.slide(new Ray(new Vector3(3, 3, -5), new Vector3(1, 0, 0).applyQuaternion(parent.quaternion))), null);
    }
});

test('empty space, distant and edge-on faces leave right drag to free look', () => {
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
    const pan = surface_pan(wall, aim());
    const delta = pan?.slide(aim(0.5, 0.75).ray);
    assert.ok(delta);
    assert.equal(delta.y + 0.4, OFFICE_CAMERA.floor_clearance);
    assert.ok(delta.x < 0, 'a downward diagonal can still slide sideways');
    assert.ok(Math.abs(delta.z) < 1e-8);
});

test('wall reach uses normal depth, extends square on, and only retains the same facing near a threshold', () => {
    const wall = new Mesh(new PlaneGeometry(80, 80));
    const at = (depth: number, aim = 1) => view_at(new Vector3(0, 2, depth), new Vector3(Math.sqrt(1 - aim ** 2), 2, depth - aim));
    const prior = surface_pan(wall, at(35).aim(0.9), false, 20);
    assert.ok(prior?.extended, 'the off-centre ray is longer than the 36-unit perpendicular limit');
    const edge = at(37, 0.945).aim();
    assert.equal(surface_pan(wall, edge, false, 20), null);
    assert.ok(surface_pan(wall, edge, false, 20, prior));
    assert.equal(surface_pan(wall, at(38.5).aim(), false, 20, prior), null);
    assert.equal(surface_pan(wall, at(20, 0.9).aim(), false, 20), null);
    assert.equal(surface_pan(wall, at(4, 0.58).aim()), null);
    assert.ok(surface_pan(wall, at(4, 0.58).aim(), false, 20, prior));
    wall.rotation.y = Math.PI / 2;
    const other = view_at(new Vector3(16.5, 0, 0), new Vector3()).aim();
    assert.equal(surface_pan(wall, other, false, 0, prior), null, 'a corner must earn its own reach');
});

test('floor reach follows the pointer ray, extends overhead and rejects grazing rays even in a drag', () => {
    const floor = new Mesh(new PlaneGeometry(80, 80));
    floor.rotation.x = -Math.PI / 2;
    const { aim } = view_at(new Vector3(0, 3, 6), new Vector3());
    const pan = surface_pan(floor, aim());
    assert.ok(pan && !pan.extended);
    assert.equal(surface_pan(floor, aim(0, 0.8), false, 100), null);
    assert.equal(surface_pan(floor, view_at(new Vector3(0, 1.5, 6), new Vector3()).aim()), null, 'a view near level');
    const far = view_at(new Vector3(0, 12, 16), new Vector3());
    assert.equal(surface_pan(floor, far.aim()), null);
    assert.ok(surface_pan(floor, far.aim(), false, 5));
    assert.equal(pan.slide(aim(0, 0.8).ray), null);
    const overhead = view_at(new Vector3(0, 30, 2), new Vector3()).aim();
    assert.ok(surface_pan(floor, overhead, false, 4.5)?.extended);
});

test('free look swings the pivot with edge gain, keeps its distance and reverses through the start', () => {
    const eye = new Vector3(0, 2, 4);
    const start = new Vector3(0, 2, 0);
    const target = start.clone();
    free_look(eye, target, 60, -40, 0, 0);
    assert.ok(target.x > 0 && target.y > eye.y);
    assert.ok(Math.abs(target.distanceTo(eye) - 4) < 1e-8);
    const edge = start.clone();
    free_look(eye, edge, 60, -40, 1, 1);
    assert.ok(edge.x > target.x && edge.y > target.y);
    free_look(eye, target, -60, 40, 0, 0);
    assert.ok(target.distanceTo(start) < 1e-8);
    assert.deepEqual(eye, new Vector3(0, 2, 4));
});

test('the repository water accepts a drag even when its geometry is not a plane', () => {
    const water = new Mesh(new BoxGeometry(10, 1, 10), new MeshBasicMaterial());
    const ray = view_at(new Vector3(0, 4, 1), new Vector3()).aim();
    assert.equal(surface_pan(water, ray), null);
    water.name = 'repo-water';
    assert.ok(surface_pan(water, ray));
});

test('team link animation wraps after twenty seconds', () => {
    const links = new OfficeLinks();
    links.tick(21_250);
    assert.equal(links.drawing.material.uniforms.seconds.value, 1.25);
    links.dispose();
});
