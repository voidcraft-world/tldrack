import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { Object3D, MeshBasicMaterial, ShaderMaterial } from 'three';
const { AgentOfficeScene, FLOOR_STACK, OFFICE_MOTION, office_hop } = await import('../../src/engine/terminal/agent-office-scene.ts');
const { FUI_MOTION_FLAGS } = await import('../../src/config/fui-motion-flags.ts');
const { TERMINAL_STATUS_FLAGS } = await import('../../src/config/terminal-status-flags.ts');
const { OFFICE_ISLAND_FLOAT, OFFICE_ISLAND_LIFT } = await import('../../src/engine/terminal/office-island.ts');
const { board_lines } = await import('../../src/engine/terminal/office-board.ts');
const { build_office } = await import('../../src/engine/terminal/agent-office-logic.ts');
const { Box2, Vector2, Vector3, PerspectiveCamera, Raycaster, ShaderLib } = await import('three');
const rows = [{ session: 'agent-a', live: true, state: 'busy' as const, repo: 'app' }, { session: 'agent-b', live: true, state: 'attention' as const, repo: 'app' }];
/** What this test reads off a three.js object, whatever its class. */
interface Drawn {
    depthTest: boolean;
    sizeAttenuation?: boolean;
    opacity: number;
    map?: { addEventListener(type: 'dispose', listener: () => void): void } | null;
}
type Probe = Object3D & { geometry?: { type?: string; parameters?: { width?: number } }; material: Drawn; isSprite?: boolean };
function objects(scene: InstanceType<typeof AgentOfficeScene>, predicate: (object: Probe) => unknown): Probe[] {
    const found: Probe[] = [];
    scene.group.traverse((object) => { if (predicate(object as Probe)) found.push(object as Probe); });
    return found;
}
interface ScreenText { text: string; font: string; x: number; y: number }
/** A scene over a canvas that measures text and paints nothing, torn down after `run`.
 *  The root element is there for the motion flags, which publish themselves to it on a write. */
function with_scene(run: (scene: InstanceType<typeof AgentOfficeScene>) => void, floating = false, drawn?: ScreenText[]): void {
    const previous = globalThis.document;
    globalThis.document = { documentElement: { style: { setProperty() {} }, classList: { toggle() {} } },
        createElement: () => {
            const paint = {
                scaleBy: 1, text: '', font: '', x: 0, y: 0,
                measureText: (text: string) => ({
                    width: text.length * 24, actualBoundingBoxLeft: 2, actualBoundingBoxRight: text.length * 64 - 2,
                    actualBoundingBoxAscent: 100, actualBoundingBoxDescent: 24,
                }),
                fillRect() {}, strokeText() {},
                scale(k: number) { this.scaleBy = k; },
                fillText(text: string, x: number, y: number) {
                    Object.assign(this, { text, x, y });
                    drawn?.push({ text, font: this.font, x, y });
                },
            };
            return { width: 0, height: 0, getContext: () => paint };
        } } as unknown as Document;
    const scene = new AgentOfficeScene(true, floating);
    try { run(scene); } finally { scene.dispose(); globalThis.document = previous; }
}
test('one spotlight and floor marker follow selection across decks, ignore hover and release their GPU resources', () => {
    let disposed = 0;
    with_scene((scene) => {
        const island = { path: '/worktrees/app/export', label: 'feat/export', title: 'Export' };
        const sessions = [{ ...rows[0], island }, rows[1], { session: 'svc-test', live: true, state: 'unknown' as const }];
        const select = (session: string | null) => scene.update(build_office(sessions, session));
        const markers = () => objects(scene, object => object.name === 'selection-floor');
        select('agent-a');
        const marker = markers()[0] as unknown as import('three').Mesh;
        const beam = marker.getObjectByName('selection-spotlight') as import('three').Mesh;
        assert.equal(objects(scene, object => object.name === beam.name).length, 1);
        for (const mesh of [marker, beam]) {
            mesh.geometry.addEventListener('dispose', () => disposed++);
            const material = mesh.material as ShaderMaterial;
            material.addEventListener('dispose', () => disposed++);
            assert.equal(material.depthWrite, false);
            assert.equal(material.depthTest, true);
            assert.equal(material.transparent, true);
        }
        const origin = marker.getWorldPosition(new Vector3());
        const centre = beam.getWorldPosition(new Vector3());
        assert.ok(centre.y > origin.y && Math.hypot(centre.x - origin.x, centre.z - origin.z) < 1e-6);
        const ray = new Raycaster(centre.clone().add(new Vector3(0, 0, 3)), new Vector3(0, 0, -1));
        assert.equal(ray.intersectObject(beam).length, 0, 'the beam cannot intercept camera controls');
        scene.set_hovered('agent-b');
        assert.equal(marker.parent, scene.group.getObjectByName('worktree-island')?.parent);
        assert.ok(marker.getWorldPosition(new Vector3()).y > OFFICE_ISLAND_LIFT);
        select('agent-b');
        assert.equal(markers().length, 1);
        assert.equal(markers()[0], marker);
        assert.ok(marker.getWorldPosition(new Vector3()).y < OFFICE_ISLAND_LIFT);
        const width = marker.scale.x;
        select('svc-test');
        assert.ok(marker.scale.x < width);
        assert.equal(marker.position.z, 0);
        select(null);
        assert.equal(markers().length, 0);
        assert.equal(scene.group.getObjectByName(beam.name), undefined);
    });
    assert.equal(disposed, 4);
});

test('thermal vision shades the selected furniture independently of its overhead light', () => {
    with_scene((scene) => {
        scene.update(build_office([rows[0]], 'agent-a'));
        const desk = scene.group.getObjectByName('furniture')!.children[0] as import('three').Mesh;
        const solid = desk.material as MeshBasicMaterial;
        const shader = { ...ShaderLib.basic, uniforms: {} } as Parameters<typeof solid.onBeforeCompile>[0];
        solid.onBeforeCompile(shader, {} as import('three').WebGLRenderer);
        const light = scene.group.getObjectByName('selection-spotlight') as import('three').Mesh;
        scene.set_vision({ shades: new Map([['agent-a', 0.75]]), links: [], readings: new Map() });
        assert.equal(shader.uniforms.office_heat.value, 0.75);
        assert.match(shader.fragmentShader, /uniform float office_heat/);
        assert.equal(scene.group.getObjectByName('selection-spotlight'), light);
        assert.equal((light.material as ShaderMaterial).uniforms.office_heat, undefined);
    });
});

test('selection glows through occluders, screens grow, and floor textures are cached and released', () => {
    with_scene((scene) => {
        const layout = build_office(rows, 'agent-a');
        scene.update(layout);
        const beacons = objects(scene, object => object.geometry?.type === 'TorusGeometry');
        assert.equal(beacons.length, 0, 'no selection halos');
        const glows = objects(scene, object => object.name === 'office-outline-glow');
        const materials = rows.map(row => {
            const hitbox = objects(scene, object => object.userData.session === row.session && !object.isSprite)[0];
            const glow = hitbox.parent!.getObjectByName('office-outline-glow') as Probe;
            return glow.material as unknown as ShaderMaterial;
        });
        assert.equal(materials.length, 2, 'one glow material per agent');
        for (const material of materials) {
            assert.equal(material.depthTest, false, 'glow remains visible through occluders');
            assert.equal(material.depthWrite, false);
            assert.equal(material.transparent, true);
        }
        for (const glow of glows) {
            assert.equal(glow.geometry, (glow.parent as Probe).geometry);
            assert.ok(glow.renderOrder < 2, 'labels render above the glow');
        }
        const strengths = () => materials.map(material => material.uniforms.strength.value);
        assert.deepEqual(strengths(), [1, 0]);
        scene.set_hovered('agent-b');
        assert.deepEqual(strengths(), [1, 0.65]);
        scene.set_hovered(null);
        assert.deepEqual(strengths(), [1, 0]);
        scene.update(build_office(rows, 'agent-b'));
        assert.deepEqual(strengths(), [0, 1]);
        scene.update(layout);
        assert.deepEqual(materials.map(material => material.visible), [true, false]);
        const labels = objects(scene, object => object.isSprite);
        assert.equal(labels.length, 2);
        assert.ok(labels.every(label => label.material.sizeAttenuation && label.material.depthTest));
        const camera = new PerspectiveCamera(42, 640 / 480, 0.1, 2000);
        camera.position.set(0, 12, 16);
        camera.lookAt(0, 0, 0);
        scene.update_labels(camera, 640, 480);
        const positions = labels.map(label => label.position.clone());
        const sizes = labels.map(label => label.scale.clone());
        scene.update_labels(camera, 640, 480);
        assert.deepEqual(labels.map(label => label.position), positions);
        assert.deepEqual(labels.map(label => label.scale), sizes);
        scene.tick(0);
        scene.tick(150);
        assert.ok(labels.every(label => label.material.opacity > 0));
        const screens = objects(scene, object => object.geometry?.parameters?.width === 0.64);
        assert.ok(screens.every(screen => screen.scale.x >= 1.4 && screen.scale.y >= 1.4));
        assert.ok((scene.label_anchor('agent-a', new Vector3())?.y ?? 0) > 1);
        assert.equal(scene.label_anchor('missing', new Vector3()), null);
        const resources = { stale: false, sessions: rows.map(row => ({ session: row.session, rss: 1024 ** 3, cpu_pct: 12 })) };
        scene.update_resources(layout, resources);
        const textures = objects(scene, object => object.material?.map).map(object => object.material.map);
        scene.update_resources(layout, resources);
        assert.deepEqual(objects(scene, object => object.material?.map).map(object => object.material.map), textures);
        let disposed = 0;
        for (const texture of textures) texture?.addEventListener('dispose', () => disposed++);
        const empty = build_office([], null);
        scene.update(empty);
        scene.update_resources(empty);
        assert.ok(disposed >= textures.length);
        assert.equal(objects(scene, object => object.material?.map).length, 0);
    });
});

test('a hop is two held arcs at the head of the alarm, back on the floor between and after', () => {
    const m = OFFICE_MOTION;
    assert.equal(office_hop(0), 0);
    assert.equal(office_hop(m.hop_air_ms / 2), m.hop_height);
    assert.equal(office_hop(m.hop_air_ms), 0);
    assert.equal(office_hop(m.hop_air_ms * 1.5), m.hop_height);
    for (let t = m.hops * m.hop_air_ms; t < 1600; t += 37) assert.equal(office_hop(t), 0);
    // Held frames: nothing moves inside a step, and a period later it is the same hop.
    assert.equal(office_hop(m.hop_step_ms * 2), office_hop(m.hop_step_ms * 3 - 1));
    assert.notEqual(office_hop(m.hop_step_ms * 2), office_hop(m.hop_step_ms * 3));
    assert.equal(office_hop(130), office_hop(130 + 1600 * 7));
    for (let t = 0; t < 3200; t += 13) assert.ok(office_hop(t) >= 0 && office_hop(t) <= m.hop_height);
});

test('an agent that wants you hops with a hand up, and its nameplate is planned as if it stood still', () => {
    with_scene((scene) => {
        scene.update(build_office(rows, null));
        const named = (name: string) => objects(scene, object => object.name === name);
        const robots = named('robot');
        const waiting = robots.find(robot => robot.position.y > 0)!;
        const seated = robots.find(robot => robot.position.y < 0)!;
        const floor = waiting.position.y;
        assert.ok(waiting.scale.y > 1 && seated.scale.equals(waiting.scale));
        const seat = seated.position.y;
        assert.ok(Math.abs(seat + seated.scale.y * 0.5 - 0.5) < 1e-9, 'body meets the chair');
        const legs = waiting.children.filter(child => {
            const geometry = (child as Probe).geometry as { parameters?: { height?: number } } | undefined;
            return geometry?.parameters?.height === 0.56;
        });
        assert.equal(legs.length, 2, 'standing legs are 30% shorter');
        for (const leg of legs) assert.ok(Math.abs(leg.localToWorld(new Vector3(0, -0.56 / 2, 0)).y) < 1e-9, 'feet stay on the floor');
        const hands = named('raised-hand');
        assert.equal(hands.length, 2);
        assert.equal(hands.filter(hand => hand.visible).length, 1);
        const hand = hands.find(hand => hand.visible)!;
        assert.ok(waiting.getObjectById(hand.id), 'the raised hand is the waiting robot\'s');
        // Up past the shoulder, and it waves between two held angles.
        const pivot = hand.parent!;
        scene.tick(0);
        const first = pivot.rotation.z;
        scene.tick(OFFICE_MOTION.wave_step_ms);
        assert.notEqual(pivot.rotation.z, first);
        assert.ok(Math.cos(first) < -0.8 && Math.cos(pivot.rotation.z) < -0.8);

        scene.tick(OFFICE_MOTION.hop_air_ms / 2);
        assert.equal(waiting.position.y, floor + OFFICE_MOTION.hop_height);
        assert.equal(seated.position.y, seat);
        const camera = new PerspectiveCamera(42, 640 / 480, 0.1, 2000);
        camera.position.set(0, 12, 16);
        camera.lookAt(0, 0, 0);
        scene.update_labels(camera, 640, 480);
        const labels = objects(scene, object => object.isSprite);
        const mid_hop = labels.map(label => label.position.clone());
        const anchor = scene.label_anchor('agent-b', new Vector3())!.clone();
        scene.tick(1000);
        assert.equal(waiting.position.y, floor);
        scene.update_labels(camera, 640, 480);
        assert.deepEqual(labels.map(label => label.position), mid_hop);
        assert.deepEqual(scene.label_anchor('agent-b', new Vector3()), anchor);

        // Reduced motion: it stands, hand still up.
        FUI_MOTION_FLAGS.force_reduced_motion = true;
        try {
            scene.tick(OFFICE_MOTION.hop_air_ms / 2);
            assert.equal(waiting.position.y, floor);
            assert.equal(pivot.rotation.z, first);
            assert.equal(hand.visible, true);
        } finally { FUI_MOTION_FLAGS.force_reduced_motion = false; }

        // The question answered: it sits back down, arm at its side.
        scene.update(build_office(rows.map(row => ({ ...row, state: 'busy' as const })), null));
        scene.tick(OFFICE_MOTION.hop_air_ms / 2);
        assert.equal(waiting.position.y, seat);
        assert.equal(hands.filter(item => item.visible).length, 0);
        assert.equal(pivot.rotation.z, 0);
    });
});

test('a lead with decisions waiting hops and waves like a blocked agent, under a lamp that holds its own state', () => {
    with_scene((scene) => {
        const lead = { session: 'agent-b', live: true, state: 'free' as const, repo: 'app', waiting_decisions: 2 };
        scene.update(build_office([rows[0], lead], null));
        const named = (name: string) => objects(scene, object => object.name === name);
        const waiting = named('robot').find(robot => robot.position.y > 0)!;
        const floor = waiting.position.y;
        const hand = named('raised-hand').find(item => item.visible)!;
        assert.ok(waiting.getObjectById(hand.id), 'the raised hand is the lead\'s');
        // It hops on the alarm's own beat with no alarm running.
        scene.tick(OFFICE_MOTION.hop_air_ms / 2);
        assert.equal(waiting.position.y, floor + OFFICE_MOTION.hop_height);
        scene.tick(1000);
        assert.equal(waiting.position.y, floor);
        // The lamp is the state, the hop is the ask: `free` green, the same at the alarm's peak and its trough.
        const lamp = hand.material as unknown as { color: { getHex(): number } };
        scene.tick(0);
        const at_peak = lamp.color.getHex();
        scene.tick(800);
        assert.equal(lamp.color.getHex(), at_peak);
        assert.equal(at_peak, TERMINAL_STATUS_FLAGS.free_color);

        // Answered or deferred: the count is gone, and it stands idle, arm at its side.
        scene.update(build_office([rows[0], { ...lead, waiting_decisions: undefined }], null));
        scene.tick(OFFICE_MOTION.hop_air_ms / 2);
        assert.equal(waiting.position.y, floor);
        assert.equal(named('raised-hand').filter(item => item.visible).length, 0);
    });
});

test('an island lifts and rocks the desk on a pool that stays put, and lets go of both with the worktree', () => {
    with_scene((scene) => {
        const island = { path: '/worktrees/app/nav', label: 'fix/nav', title: 'Worktree: fix/nav' };
        const afloat = [{ ...rows[0], island }, rows[1]];
        scene.update(build_office(afloat, null));
        const waters = () => objects(scene, object => object.name === 'worktree-water');
        const hulls = () => objects(scene, object => object.name === 'worktree-island');
        assert.equal(waters().length, 1);
        assert.equal(hulls().length, 1);
        const water = waters()[0];
        const deck = hulls()[0].parent!;
        // The pool hangs off the desk's fixed place; the hull, the robot and the pick box ride the deck.
        assert.equal(water.parent, deck.parent);
        assert.ok(deck.getObjectByName('robot'));
        assert.equal(deck.position.y, OFFICE_ISLAND_LIFT);
        const pool_y = water.getWorldPosition(new Vector3()).y;
        const heights = new Set<number>();
        for (let t = 0; t <= OFFICE_ISLAND_FLOAT.period_ms; t += OFFICE_MOTION.float_step_ms) {
            scene.tick(t);
            heights.add(deck.position.y);
            assert.ok(Math.abs(deck.position.y - OFFICE_ISLAND_LIFT) <= OFFICE_ISLAND_FLOAT.rise + 1e-9);
            assert.equal(water.getWorldPosition(new Vector3()).y, pool_y);
        }
        assert.ok(heights.size > 10, 'the deck rides the swell');
        // The other desk stands on the floor, untouched.
        const grounded = objects(scene, object => object.name === 'robot').map(robot => robot.parent!).find(parent => parent !== deck)!;
        assert.equal(grounded.position.y, 0);

        FUI_MOTION_FLAGS.force_reduced_motion = true;
        try {
            const held = deck.position.y;
            scene.tick(OFFICE_ISLAND_FLOAT.period_ms * 1.25);
            assert.equal(deck.position.y, held);
        } finally { FUI_MOTION_FLAGS.force_reduced_motion = false; }

        scene.update(build_office(rows, null));
        assert.equal(waters().length, 0);
        assert.equal(hulls().length, 0);
        assert.equal(deck.position.y, 0);
        assert.deepEqual([deck.rotation.x, deck.rotation.z], [0, 0]);
    });
});


test('idle robots stand alone and restore furniture, picking bounds and poses when work resumes', () => {
    with_scene((scene) => {
        const row = { ...rows[0], state: 'free' as const };
        const update = (state: typeof rows[number]['state'] | 'free' | 'done' | 'unknown' | 'background') =>
            scene.update(build_office([{ ...row, state }], row.session));
        update('free');
        const robot = objects(scene, object => object.name === 'robot')[0];
        const furniture = objects(scene, object => object.name === 'furniture')[0];
        const hitbox = objects(scene, object => object.userData.session === row.session && !object.isSprite)[0];
        const root_position = robot.parent!.parent!.position.clone();
        for (const state of ['free', 'done', 'unknown'] as const) {
            update(state);
            assert.equal(furniture.visible, false);
            assert.ok(robot.position.y > 0, 'idle robot stands on its legs');
            assert.ok(hitbox.scale.x < 0.5, 'empty furniture cannot intercept clicks');
            assert.equal(hitbox.position.z, robot.position.z);
            assert.equal(robot.getObjectByName('raised-hand')!.visible, false);
            scene.tick(200);
            assert.deepEqual(robot.parent!.parent!.position, root_position);
        }
        for (const state of ['busy', 'background', 'attention'] as const) {
            update(state);
            assert.equal(furniture.visible, true);
            assert.equal(hitbox.scale.x, 1);
            assert.equal(hitbox.scale.z, 1);
            assert.equal(robot.position.y > 0, state === 'attention');
            assert.equal(robot.getObjectByName('raised-hand')!.visible, state === 'attention');
            assert.deepEqual(robot.parent!.parent!.position, root_position);
        }
        update('free');
        assert.equal(furniture.visible, false);
        assert.ok(robot.position.y > 0);
        assert.equal(robot.getObjectByName('raised-hand')!.visible, false);
    });
});

test('idle service cabinets stay visible and rig outline materials are released with their sessions', () => {
    with_scene((scene) => {
        scene.update(build_office([{ session: 'svc-test', live: true, state: 'unknown' }], 'svc-test'));
        const furniture = objects(scene, object => object.name === 'furniture')[0];
        assert.equal(furniture.visible, true);
        assert.equal(objects(scene, object => object.name === 'robot').length, 0);
        const camera = new PerspectiveCamera(42, 1, 0.1, 2000);
        camera.position.set(0, 5, 10);
        camera.lookAt(0, 0, 0);
        scene.update_labels(camera, 480, 480);
        const marks = objects(scene, object => object.name === 'services-floor-icon');
        assert.equal(marks.length, 1);
        assert.ok(marks[0].position.x > 0 && marks[0].position.z > 0, 'service mark sits at the front-right of its floor');
        assert.ok(marks[0].position.y < 0.02, 'service mark is on the floor');
        const material = (furniture.children[0] as unknown as { material: MeshBasicMaterial }).material;
        let disposed = 0;
        material.addEventListener('dispose', () => disposed++);
        scene.update(build_office([], null));
        assert.equal(disposed, 1);
    });
});

test('a room draws activity sections with tint and dividers, without status text on the floor', () => {
    with_scene((scene) => {
        const mixed = [...rows, { session: 'agent-c', live: true, state: 'free' as const, repo: 'app' }];
        scene.update(build_office(mixed));
        const named = (prefix: string) => objects(scene, object => object.name.startsWith(prefix)).map(object => object.name);
        // IDLE spends no hue: it is the floor the other two are read against.
        assert.deepEqual(named('band:').sort(), ['band:waiting', 'band:working']);
        assert.deepEqual(named('band-name:'), []);
        assert.equal(named('band-divider').length, 2);
        // The agent that was working finishes: its band empties and takes no floor.
        scene.update(build_office(mixed.map(row => (row.session === 'agent-a' ? { ...row, state: 'free' as const } : row))));
        assert.deepEqual(named('band:').sort(), ['band:waiting']);
        assert.deepEqual(named('band-name:'), []);
        assert.equal(named('band-divider').length, 1);
    });
});

test('the floor is a stack with a stated depth order: the ground behind a room’s floor behind a band’s tint', () => {
    with_scene((scene) => {
        scene.update(build_office(rows));
        type Sheet = { polygonOffset: boolean; polygonOffsetFactor: number; polygonOffsetUnits: number };
        const pushed = (name: string): number => {
            const sheets = objects(scene, object => object.name === name).map(object => object.material as unknown as Sheet);
            assert.ok(sheets.length > 0, `${name} is drawn`);
            for (const sheet of sheets) {
                assert.equal(sheet.polygonOffset, true, `${name} states its place`);
                // Both terms, together: resolution for a sheet seen square on, slope for one seen edge on.
                assert.equal(sheet.polygonOffsetUnits, sheet.polygonOffsetFactor);
                assert.equal(sheet.polygonOffsetFactor, sheets[0].polygonOffsetFactor, `every ${name} at one depth`);
            }
            return sheets[0].polygonOffsetFactor;
        };
        const [ground, floor, working, waiting] = ['ground', 'room-floor', 'band:working', 'band:waiting'].map(pushed);
        assert.deepEqual([ground, floor, working], [FLOOR_STACK.ground, FLOOR_STACK.floor, FLOOR_STACK.band]);
        assert.equal(waiting, working);
        assert.ok(ground > floor && floor > working && working > 0, 'the lower the sheet, the further it is pushed back');
        // Nothing that lies on the stack is pushed with it: an outline, a name or a pool that was would sink into the floor.
        const others = objects(scene, object => (object.material as unknown as Partial<Sheet> | undefined)?.polygonOffset === true)
            .filter(object => !['ground', 'room-floor'].includes(object.name) && !object.name.startsWith('band:'));
        assert.deepEqual(others.map(object => object.name), []);
    });
});

test('a frame of the office holds each room’s corners, the totals line and the wall monitor as they stand', () => {
    with_scene((scene) => {
        assert.deepEqual(scene.frame_points(build_office([])), [], 'an empty office has nothing to frame');
        const layout = build_office([...rows, { session: 'agent-z', live: true, state: 'free' as const, repo: 'tools' }]);
        assert.equal(layout.rooms.length, 2);
        scene.update(layout);
        const bare = scene.frame_points(layout);
        const has = (points: { x: number; y: number; z: number }[], x: number, y: number, z: number): boolean =>
            points.some(point => Math.abs(point.x - x) < 1e-9 && Math.abs(point.y - y) < 1e-9 && Math.abs(point.z - z) < 1e-9);
        for (const room of layout.rooms) {
            for (const side of [-1, 1]) {
                const x = room.x + side * room.width / 2;
                assert.ok(has(bare, x, 0, room.z + room.depth / 2), `${room.key}: a front corner`);
                assert.ok(has(bare, x, 0, room.z - room.depth / 2), `${room.key}: a back corner`);
            }
        }
        const top = (points: { y: number }[]): number => Math.max(...points.map(point => point.y));
        assert.ok(top(bare) > 2.1, 'room over the back row for its nameplates');

        // The monitor adds its own top corners, wherever its lines made them.
        scene.update_board(layout, [{ text: 'RACK · 3 AGENTS', color: '#8ccdaa' }, { text: '  1 WORKING', color: '#ffffff' }]);
        const board = objects(scene, object => object.name === 'board')[0];
        const screen = objects(scene, object => object.name === 'board-screen')[0];
        const framed = scene.frame_points(layout);
        assert.equal(framed.length, bare.length + 2);
        const board_top = top(framed);
        assert.ok(board_top > screen.position.y + screen.scale.y / 2, 'over the screen, at the frame’s top edge');
        for (const side of [-1, 1]) {
            const corner = framed.find(point => point.y === board_top && Math.sign(point.x) === side);
            assert.ok(corner, 'a top corner each side');
            assert.equal(corner.z, board.position.z);
            assert.ok(Math.abs(corner.x) > screen.scale.x / 2, 'outside the screen, at the frame');
        }
        scene.update_board(layout, []);
        assert.equal(scene.frame_points(layout).length, bare.length, 'a monitor taken down is not framed');

        // The totals line lies past the front edge: a frame that stopped at the rooms would cut it.
        scene.update_resources(layout, { sessions: [], stale: false });
        const front = Math.max(...scene.frame_points(layout).map(point => point.z));
        assert.ok(front > layout.depth / 2 + 0.7, 'past the front edge, to the far side of the line');
    });
});

test('floating stats stay the same size on status changes and the tile room clears every stepped laptop', () => {
    with_scene(scene => {
        const layout = floating_layout(build_office([rows[0]]));
        scene.update(layout);
        scene.update_board(layout, board_lines(layout, undefined));
        const initial = scene.stage_size(layout);
        const screen = objects(scene, object => object.name === 'board-screen')[0];
        assert.ok(Math.abs(screen.scale.y - 7.36) < 1e-9);
        assert.ok(screen.scale.x >= 16.56);
        assert.ok(initial.depth > layout.depth);
        const waiting = floating_layout(build_office([rows[1]]));
        scene.update_board(waiting, board_lines(waiting, undefined));
        assert.deepEqual(scene.stage_size(waiting), initial);
        const machines = Array.from({ length: 16 }, (_, i) => ({
            label: 'host-' + i, tone: 'ok' as const, status: null, cpu: 34, ram: 29, lease: null,
            battery: null, flow: null, temp: null, disk: null, alarm: null, graphs: null,
        }));
        const data = { machines, accounts: [] };
        scene.update_board(layout, board_lines(layout, data), machines);
        const { width, depth, height } = scene.stage_size(layout);
        const room = create_scenery('tiles');
        room.resize(width, depth, height);
        const shell = room.group.getObjectByName('porcelain')!;
        for (const point of scene.frame_points(layout)) {
            assert.ok(Math.abs(point.x) < shell.scale.x && Math.abs(point.z) < shell.scale.z);
            assert.ok(point.y < shell.position.y + shell.scale.y);
        }
        room.dispose();
        scene.update_board(layout, []);
        assert.deepEqual(scene.stage_size(layout), { width: layout.width, depth: layout.depth, height: 0 });
    }, true);
});

test('weekly values are larger than the counts, wrap by row and repaint without moving the TV', () => {
    const drawn: ScreenText[] = [];
    with_scene(scene => {
        const layout = floating_layout(build_office(rows));
        const accounts = Array.from({ length: 16 }, (_, i) => ({ label: 'P' + (i + 1), week: i + 1, five_hour: 25, out: null }));
        const update = () => scene.update_board(layout, board_lines(layout, { accounts, machines: [] }));
        scene.update(layout);
        drawn.length = 0;
        update();
        const screen = objects(scene, object => object.name === 'board-screen')[0];
        const size = screen.scale.clone();
        assert.ok(Math.abs(size.y - 16.1) < 1e-9);
        const readings = drawn.filter(call => /^\d+%$/.test(call.text));
        assert.equal(readings.length, 16);
        assert.equal(new Set(readings.map(call => call.y)).size, 4);
        assert.equal(new Set(readings.map(call => call.x)).size, 4);
        const px = (call: ScreenText) => Number(/(\d+)px/.exec(call.font)![1]);
        const count = drawn.find(call => call.text === '1')!;
        assert.ok(readings.every(call => px(call) > px(count)));
        const first = screen.material.map;
        update();
        assert.equal(screen.material.map, first);
        accounts[0].week = 100;
        update();
        assert.notEqual(screen.material.map, first);
        assert.ok(drawn.some(call => call.text === '100%'));
        assert.deepEqual(screen.scale, size);
    }, true, drawn);
});

test('the device bench stands right of the wall monitor, a step in front, and the frame holds its lids', () => {
    const previous = globalThis.document;
    // A 2D context that answers every call and paints nothing: a lid draws lines and dots, not only text.
    const ctx = new Proxy({}, { get: (_target, key) => (key === 'measureText' ? (text: string) => ({ width: text.length * 24 }) : () => {}), set: () => true });
    globalThis.document = { documentElement: { style: { setProperty() {} }, classList: { toggle() {} } },
        createElement: () => ({ width: 0, height: 0, getContext: () => ctx }) } as unknown as Document;
    const scene = new AgentOfficeScene();
    try {
        const layout = build_office(rows, 'agent-a');
        scene.update(layout);
        const lines = [{ text: 'RACK · 2 AGENTS', color: '#8ccdaa' }];
        const machine = { label: 'BOX-2', tone: 'ok' as const, status: null, cpu: 20, ram: 40, lease: null, battery: 30, flow: 'charging' as const,
            temp: 70, disk: 50, alarm: null, graphs: { span_h: 24, series: { cpu: [10, 20], ram: [40], swap: [], battery: [30], disk: [50], temp: [70] } } };
        scene.update_board(layout, lines);
        const bare = scene.frame_points(layout);
        const bench = objects(scene, object => object.name === 'devices')[0];
        assert.equal(bench.visible, false, 'no machines, no bench');

        scene.update_board(layout, lines, [machine, { ...machine, label: 'BOX-3' }]);
        const board = objects(scene, object => object.name === 'board')[0];
        const frame_half = Math.max(...bare.filter(point => point.z === board.position.z).map(point => point.x));
        assert.equal(bench.visible, true);
        assert.ok(bench.position.x > frame_half, 'clear of the monitor, to its right');
        assert.ok(bench.position.z > board.position.z, 'a step in front of it');
        assert.equal(objects(scene, object => object.name === 'device').length, 2);
        assert.equal(scene.frame_points(layout).length, bare.length + 4, 'two top corners a lid');

        const camera = new PerspectiveCamera(42, 1.5, 0.1, 2000);
        camera.position.set(0, 12, 16);
        camera.lookAt(0, 0, 0);
        scene.update_labels(camera, 720, 480);
        for (const screen of objects(scene, object => object.name.endsWith('-screen'))) {
            const target = screen.getWorldPosition(new Vector3());
            const normal = screen.getWorldDirection(new Vector3());
            const ray = new Raycaster(target.clone().addScaledVector(normal, 0.2), normal.negate());
            assert.equal(scene.pick_screen(ray)?.uuid, screen.uuid, screen.name);
        }
        assert.equal(scene.pick_screen(new Raycaster(new Vector3(0, 25, 0), new Vector3(0, 1, 0))), null);
        scene.update_board(build_office([]), lines, [machine]);
        assert.equal(bench.visible, false, 'an empty office has no bench either');
    } finally {
        scene.dispose();
        globalThis.document = previous;
    }
});

test('the wall monitor stands behind the back row, redraws only when its lines change, and comes down with none', () => {
    with_scene((scene) => {
        const layout = build_office(rows);
        const board = objects(scene, object => object.name === 'board')[0];
        const screen = objects(scene, object => object.name === 'board-screen')[0];
        assert.equal(board.visible, false);
        const lines = [{ text: 'RACK · 2 AGENTS', color: '#8ccdaa' }, { text: '  1 WORKING', color: '#ffffff' }];
        scene.update(layout);
        scene.update_board(layout, lines);
        assert.equal(board.visible, true);
        assert.ok(board.position.z < -layout.depth / 2, 'behind the back wall, on the empty ground');
        assert.ok(screen.position.y - screen.scale.y / 2 > 1, 'clear of the desks in front of it');
        const first = screen.material.map;
        scene.update_board(layout, lines.map(line => ({ ...line })));
        assert.equal(screen.material.map, first, 'the same lines keep their texture');
        let released = 0;
        first?.addEventListener('dispose', () => { released += 1; });
        scene.update_board(layout, [...lines, { text: 'ACCOUNTS', color: '#8ccdaa' }]);
        assert.notEqual(screen.material.map, first);
        assert.equal(released, 1);
        scene.update_board(layout, []);
        assert.equal(board.visible, false);
        scene.update_board(build_office([]), lines);
        assert.equal(board.visible, false, 'an empty office has no wall to hang it behind');
    });
});

test('label size eases after zoom and settles while the camera is still', () => {
    with_scene((scene) => {
        scene.update(build_office([{...rows[0], state:'free'}], null));
        const label = objects(scene, object => object.isSprite)[0];
        const centre = label.getWorldPosition(new Vector3());
        const camera = new PerspectiveCamera(42, 1, 0.1, 2000);
        const zoom = (distance: number) => {
            camera.position.copy(centre);
            camera.position.z += distance;
            scene.update_labels(camera, 640, 640);
        };
        zoom(20);
        const before = label.scale.y;
        scene.tick(0);
        zoom(4);
        assert.equal(label.scale.y, before);
        scene.tick(16);
        const first = label.scale.y;
        for (let i = 2; i < 80; i++) scene.tick(i * 16);
        assert.ok(first < before && first > label.scale.y);
        assert.ok(before - first < (before - label.scale.y) / 4);
        FUI_MOTION_FLAGS.force_reduced_motion = true;
        try {
            zoom(20);
            assert.equal(label.scale.y, before);
        } finally { FUI_MOTION_FLAGS.force_reduced_motion = false; }
    });
});

test('the overview keeps selection legible while quiet mode suppresses waiting beacons and other labels', () => {
    with_scene(scene => {
        scene.update(build_office(rows, 'agent-a'));
        const beacons = () => objects(scene, object => object.name === 'request-beacon' && object.visible);
        const labels = () => objects(scene, object => object.isSprite && object.material.opacity > 0);
        const camera = new PerspectiveCamera(42, 1, 0.1, 2000);
        camera.position.z = 100;
        scene.update_labels(camera, 400, 400);
        scene.tick(100, true);
        assert.equal(beacons().length, 1);
        const normal = labels().length;
        scene.tick(200, true, true);
        assert.equal(beacons().length, 0);
        assert.equal(labels().length, normal - 1);
        assert.ok(labels().length > 0);
        scene.tick(300, true);
        assert.equal(beacons().length, 1);
    });
});

const { floating_layout, activity_gesture, TILE_RADIUS, FACE_HEIGHT } = await import('../../src/engine/terminal/floating-agents.ts');
const { fit_view, focus_point, focus_view, OFFICE_CAMERA } = await import('../../src/agent-office/office-camera.ts');
const { read_scene, create_scenery } = await import('../../src/agent-office/agent-scenery.ts');

test('floating names clear the rear face screens at FIT in two projects of three', () => {
    const team = Array.from({ length: 6 }, (_, i) => ({
        ...rows[0], session: 'agent-demo-' + i, repo: i < 3 ? 'alpha' : 'beta', status_emoji: '💡',
    }));
    const layout = floating_layout(build_office(team, null, 'projects'));
    assert.deepEqual(layout.rooms.map(room => room.desks.length), [3, 3]);
    with_scene(scene => {
        scene.update(layout);
        const width = 1120, height = 650;
        const fit = fit_view(scene.frame_points(layout), width / height, true)!;
        const camera = new PerspectiveCamera(OFFICE_CAMERA.fov_deg, width / height, 0.1, 300);
        camera.position.copy(fit.position);
        camera.lookAt(new Vector3().copy(fit.target));
        scene.update_labels(camera, width, height);
        scene.group.updateMatrixWorld(true);
        const screens = objects(scene, o => o.name === 'status-screen').map(screen => {
            const panel = screen as unknown as import('three').Mesh<import('three').PlaneGeometry>;
            const { width: w, height: h } = panel.geometry.parameters;
            const bounds = new Box2();
            for (const x of [-w / 2, w / 2]) for (const y of [-h / 2, h / 2]) {
                const p = panel.localToWorld(new Vector3(x, y, 0)).project(camera);
                bounds.expandByPoint(new Vector2(p.x, p.y));
            }
            return bounds;
        });
        const labels = objects(scene, o => o.isSprite && !o.name);
        assert.equal(screens.length, team.length);
        assert.equal(labels.length, team.length);
        for (const label of labels) {
            const center = label.getWorldPosition(new Vector3());
            const depth = -center.clone().applyMatrix4(camera.matrixWorldInverse).z;
            center.project(camera);
            const scale = label.getWorldScale(new Vector3());
            const size = new Vector2(scale.x * camera.projectionMatrix.elements[0], scale.y * camera.projectionMatrix.elements[5]);
            const box = new Box2().setFromCenterAndSize(new Vector2(center.x, center.y), size.divideScalar(depth));
            assert.ok(screens.every(screen => !box.intersectsBox(screen)));
        }
    }, true);
});

test('faces share a level floor, hold their slots and can each be picked from an angled FIT', () => {
    const team = Array.from({ length: 16 }, (_, i) => ({ ...rows[0], session: 'a' + i }));
    const layout = floating_layout(build_office(team));
    const changed = floating_layout(build_office(team.map((row, i) => ({ ...row, state: rows[i % 2].state })).reverse(), 'a7'));
    const desks = layout.rooms.flatMap(room => room.desks);
    assert.ok(desks.every(d=>focus_point(d).y===FACE_HEIGHT));
    assert.ok(new Set(desks.map(d=>d.z)).size>2);
    for(const desk of desks)for(const other of desks)if(other!==desk){
        assert.ok(Math.hypot(desk.x-other.x,desk.z-other.z)>=TILE_RADIUS*Math.sqrt(3)-1e-6);
    }
    assert.equal(changed.geometry_key, layout.geometry_key);
    for (const desk of changed.rooms.flatMap(room => room.desks)) {
        assert.deepEqual(focus_point(desk), focus_point(desks.find(d => d.agent.session === desk.agent.session)!));
    }
    with_scene(scene => {
        scene.update(layout);
        scene.update_resources(layout);
        assert.ok(scene.label_anchor('a0',new Vector3())!.y>FACE_HEIGHT);
        scene.set_vision({shades:new Map(),links:[{parent:'a0',child:'a1',returning:false}],readings:new Map()});
        assert.ok(scene.group.getObjectByName('office-dependencies'));
        assert.equal(objects(scene, o => o.name === 'floating-bot').length, team.length);
        for (const name of ['ground', 'furniture', 'desk-screen', 'selection-floor']) assert.equal(scene.group.getObjectByName(name), undefined);
        const points = scene.frame_points(layout);
        for (const aspect of [0.55, 1.8]) {
            const fit = fit_view(points, aspect, true)!;
            const camera = new PerspectiveCamera(OFFICE_CAMERA.fov_deg, aspect, 0.1, 300);
            camera.position.copy(fit.position);
            camera.lookAt(new Vector3().copy(fit.target));
            scene.update_labels(camera, 600 * aspect, 600);
            for (const p of points) {
                const ndc = new Vector3().copy(p).project(camera);
                assert.ok(Math.max(Math.abs(ndc.x), Math.abs(ndc.y), Math.abs(ndc.z)) <= 1);
            }
            for (const desk of desks) {
                const point = focus_point(desk);
                const ndc = new Vector3().copy(point).project(camera);
                const ray = new Raycaster();
                ray.setFromCamera(new Vector2(ndc.x, ndc.y), camera);
                assert.equal(scene.pick(ray), desk.agent.session);
                const focus = focus_view(fit, point, aspect, 6, true);
                assert.ok(focus.position.y > point.y);
                assert.equal(focus.target.z, desk.z);
            }
        }
    }, true);
});

test('the head carries an opaque emoji panel with centered, undistorted single and paired rack marks', () => {
    let disposed = 0;
    with_scene(scene => {
        for (const status_emoji of ['🤔', '✅📖']) {
            scene.update(floating_layout(build_office([{ ...rows[0], status_emoji }])));
            const face = scene.group.getObjectByName('face')!;
            const panel = face.getObjectByName('status-screen') as import('three').Mesh<import('three').PlaneGeometry, MeshBasicMaterial>;
            assert.equal(panel.parent, face);
            scene.group.updateMatrixWorld(true);
            const center = panel.getWorldPosition(new Vector3());
            const normal = panel.getWorldDirection(new Vector3());
            const ray = new Raycaster(center.addScaledVector(normal, 3), normal.negate());
            assert.equal(ray.intersectObject(face)[0].object, panel);
            const glass = panel.material;
            assert.equal(glass.transparent, false);
            const texture = glass.map!;
            const canvas = texture.image as HTMLCanvasElement;
            const paint = canvas.getContext('2d') as unknown as { text: string; scaleBy: number; x: number; y: number };
            assert.equal(paint.text, status_emoji);
            assert.equal(canvas.width, canvas.height);
            const w = status_emoji.length * 64;
            assert.equal(Math.round(w * paint.scaleBy), 218);
            assert.equal(Math.round((paint.x + w / 2 - 2) * paint.scaleBy), 128);
            assert.equal(Math.round((paint.y - 38) * paint.scaleBy), 128);
            const shader = { ...ShaderLib.basic };
            glass.onBeforeCompile(shader as Parameters<typeof glass.onBeforeCompile>[0], {} as import('three').WebGLRenderer);
            assert.match(shader.vertexShader, /glance = dot/);
            assert.match(shader.fragmentShader, /fwidth\(row\)/);
            texture.addEventListener('dispose', () => disposed++);
            glass.addEventListener('dispose', () => disposed++);
        }
    }, true);
    assert.equal(disposed, 4);
});

test('a question or pending decision lifts only the face twice, landing when answered or motion stops', () => {
    with_scene(scene => {
        const lead = { ...rows[0], state: 'free' as const, waiting_decisions: 1 };
        const peak = OFFICE_MOTION.hop_air_ms / 2;
        for (const request of [rows[1], lead]) {
            scene.update(floating_layout(build_office([request])));
            const bot = scene.group.getObjectByName('floating-bot')!;
            const signal = scene.group.getObjectByName('attention-signal')!;
            const shadow = scene.group.getObjectByName('contact-shadow')!;
            const floor = signal.getWorldPosition(new Vector3());
            const width = shadow.scale.x;
            for (const t of [0, peak, peak * 2, peak * 3, peak * 4, peak * 6]) {
                scene.tick(t, true);
                const jumping = t === peak || t === peak * 3;
                assert.equal(bot.position.y, FACE_HEIGHT + (jumping ? OFFICE_MOTION.face_hop_height : 0));
                assert.equal(shadow.scale.x < width, jumping);
                assert.ok(signal.visible && signal.getWorldPosition(new Vector3()).equals(floor));
            }
            const again = TERMINAL_STATUS_FLAGS.attention_pulse_period_ms + peak;
            scene.tick(again);
            assert.ok(bot.position.y > FACE_HEIGHT);
            scene.tick(again, false, true, true);
            assert.equal(bot.position.y, FACE_HEIGHT);
            FUI_MOTION_FLAGS.force_reduced_motion = true;
            try {
                scene.tick(again, false, false, true);
                assert.equal(bot.position.y, FACE_HEIGHT);
                assert.ok(signal.visible);
            } finally { FUI_MOTION_FLAGS.force_reduced_motion = false; }
            scene.tick(again);
            scene.update(floating_layout(build_office([{ ...request, state: 'busy', waiting_decisions: 0 }])));
            scene.tick(again);
            assert.ok(!signal.visible && Math.abs(bot.position.y - FACE_HEIGHT) < 0.07);
            assert.equal(shadow.scale.x, width);
        }
    }, true);
});

test('tool changes exchange props in place and both motion overrides hold even a selected agent still', () => {
    let disposed = 0;
    with_scene(scene => {
        const load = (tool: string | null, zone = 'codebase', state: 'busy' | 'attention' | 'free' | 'background' = 'busy') => {
            const island = { path: '/worktrees/app/nav', label: 'fix/nav', title: 'Worktree: fix/nav' };
            const row = { ...rows[0], island, state, activity: { tool, zone, detail: null } };
            const layout = floating_layout(build_office([row], row.session));
            scene.update(layout);
            return layout.rooms[0].desks[0].agent;
        };
        const agent = load('Read');
        for (const [tools, name] of [
            [['Grep','Glob','WebSearch','WebFetch'], 'read'],
            [['Write','MultiEdit','NotebookEdit','apply_patch'], 'write'],
            [['exec_command','shell_command'], 'shell'],
        ] as const) for (const tool of tools) assert.equal(activity_gesture({ ...agent, tool }), name);
        const bot = scene.group.getObjectByName('floating-bot')!;
        const face = bot.getObjectByName('face')!;
        const screen=face.getObjectByName('status-screen') as import('three').Mesh;
        const busy=screen.material;
        const island = scene.group.getObjectByName('bot-island') as import('three').Mesh;
        const signal=scene.group.getObjectByName('attention-signal')!;
        assert.equal(island.geometry.name, 'sand');
        assert.equal(signal.visible,false);
        assert.ok(scene.group.getObjectByName('contact-shadow'));
        const read = bot.getObjectByName('gesture-read')!;
        assert.equal(read.children.length, 4);
        const page = read.children[0];
        const start = page.position.clone();
        const before = bot.position.clone();
        scene.tick(0);
        scene.tick(100);
        assert.notEqual(page.position.z, start.z);
        assert.equal(screen.material,busy);
        assert.notEqual(bot.position.y, before.y);
        assert.notEqual(bot.position.z, before.z);
        const hold = page.position.clone();
        const look = face.rotation.clone();
        scene.tick(200, false, true, true);
        assert.deepEqual(page.position, hold);
        FUI_MOTION_FLAGS.force_reduced_motion = true;
        try {
            scene.tick(300, false, false, true);
            assert.deepEqual(page.position, hold);
            assert.ok(face.rotation.equals(look));
        } finally { FUI_MOTION_FLAGS.force_reduced_motion = false; }
        load('Edit');
        scene.tick(400);
        assert.ok(bot.getObjectByName('gesture-write'));
        assert.equal(page.parent, null);
        load('Bash', 'computer');
        scene.tick(500);
        const bytes = objects(scene, o => o.parent?.name === 'gesture-shell' && o.material?.map);
        assert.equal(bytes.length, 12);
        bytes[0].material.map!.addEventListener('dispose', () => disposed++);
        const y = bytes[0].position.y;
        scene.tick(600);
        assert.notEqual(bytes[0].position.y, y);
        load('Bash', 'tests');
        assert.ok(bot.getObjectByName('gesture-tests'));
        load(null, 'thinking');
        assert.ok(bot.getObjectByName('gesture-think'));
        load('Read', 'codebase', 'attention');
        assert.ok(bot.getObjectByName('gesture-alert'));
        assert.equal(island.geometry.name, 'sand');
        assert.equal(signal.visible,true);
        assert.notEqual(screen.material,busy);
        const raised = bot.position.y;
        load('Read', 'codebase', 'free');
        assert.ok(bot.getObjectByName('gesture-rest'));
        assert.equal(signal.visible,false);
        assert.equal(island.geometry.name, 'sand_low');
        assert.ok(bot.position.y < raised*0.6);
        assert.ok(face.scale.x<0.8);
        const docked=bot.position.clone();
        scene.tick(850,false,false,true);
        assert.deepEqual(bot.position,docked);
        load(null,'desk','background');
        assert.equal(island.geometry.name, 'sand');
        assert.ok(bot.getObjectByName('gesture-background'));
        load('Read');
        assert.equal(screen.material,busy);
        assert.equal(scene.group.getObjectByName('floating-bot'), bot);
        scene.update(floating_layout(build_office([{ ...rows[0], inferred_job: true }])));
        assert.equal(scene.group.getObjectByName('floating-bot'), undefined);
    }, true);
    assert.equal(disposed, 1);
});

test('terrain fits above each hex and changes in place: the PR picks the ground, the state its height', () => {
    const disposed: string[] = [];
    with_scene(scene => {
        const load = (state: 'busy' | 'attention' | 'free', pr_state: 'none' | 'open' | 'merged') => {
            const island = { path: '/worktrees/app/nav', label: 'fix/nav', title: 'Worktree: fix/nav', pr_state };
            scene.update(floating_layout(build_office(rows.map(row => ({ ...row, state, island })))));
            scene.group.updateMatrixWorld();
        };
        load('busy', 'none');
        const islands = objects(scene, o => o.name === 'bot-island') as import('three').Mesh[];
        const tiles = objects(scene, o => o.name === 'agent-tile');
        assert.equal(islands.length, 2);
        const seen = new Set<string>();
        let raised = 0;
        for (const [pr_state, ground] of [['none', 'sand'], ['open', 'grass'], ['merged', 'bloom']] as const)
        for (const state of ['busy', 'attention', 'free'] as const) {
            load(state, pr_state);
            const first = islands[0];
            assert.equal(first.geometry.name, state === 'free' ? `${ground}_low` : ground);
            assert.equal(scene.group.getObjectByName('bot-island'), first);
            const geometry = first.geometry;
            assert.equal(geometry, islands[1].geometry);
            if (!seen.has(geometry.name)) geometry.addEventListener('dispose', () => disposed.push(geometry.name));
            seen.add(geometry.name);
            geometry.computeBoundingBox();
            const box = geometry.boundingBox!;
            assert.ok(box.min.y >= -1e-6);
            // Plants stand on the idle island too, so its height is read against the raised one of the same ground.
            if (state === 'free') assert.ok(box.max.y < raised * 0.7);
            else raised = box.max.y;
            assert.ok(raised > 0.3);
            const points = geometry.getAttribute('position');
            const inner_radius = (TILE_RADIUS - 0.085) * Math.sqrt(3) / 2;
            for (let i = 0; i < points.count; i++) {
                assert.ok(Math.hypot(points.getX(i), points.getZ(i)) < inner_radius);
            }
            for (const patch of islands) {
                const centre = patch.getWorldPosition(new Vector3());
                assert.ok(tiles.some(tile => tile.getWorldPosition(new Vector3()).equals(centre)));
            }
        }
        assert.equal(disposed.length, 0);
    }, true);
    assert.deepEqual(disposed.sort(), ['bloom', 'bloom_low', 'grass', 'grass_low', 'sand', 'sand_low']);
});

test('an island means a worktree: without one the agent stands on its bare tile, shadow and all', () => {
    with_scene(scene => {
        const island = { path: '/worktrees/app/nav', label: 'fix/nav', title: 'Worktree: fix/nav' };
        const load = (state: 'busy' | 'free', afloat: boolean) =>
            scene.update(floating_layout(build_office([{ ...rows[0], state, ...(afloat ? { island } : {}) }])));
        load('busy', false);
        const ground = scene.group.getObjectByName('bot-island')!;
        const shadow = scene.group.getObjectByName('contact-shadow')!;
        for (const state of ['busy', 'free'] as const) {
            load(state, false);
            assert.equal(ground.visible, false);
            const on_tile = shadow.position.y;
            assert.ok(on_tile > 0.027 && on_tile < 0.05);
            load(state, true);
            assert.equal(ground.visible, true);
            assert.ok(shadow.position.y > on_tile, 'the shadow lies on the island, not under it');
        }
        assert.ok(scene.group.getObjectByName('agent-tile'));
    }, true);
});

test('Low Tide has actual land and water in the same world as the islands', () => {
    for (const value of ['lattice', 'tide','unknown',null]) assert.equal(read_scene(value), 'tide');
    assert.equal(read_scene('desks'), 'desks');
    const scenery=create_scenery('tide');
    for (const layer of ['sky', 'groves', 'headlands', 'alpine-pass']) {
        const mesh = scenery.group.getObjectByName(layer) as import('three').Mesh;
        mesh.geometry.computeBoundingSphere();
        assert.ok(Number.isFinite(mesh.geometry.boundingSphere!.radius));
    }
    const ground=scenery.group.getObjectByName('shore') as import('three').Mesh;
    const water=scenery.group.getObjectByName('inlet') as import('three').Mesh;
    ground.geometry.computeBoundingBox();
    water.geometry.computeBoundingBox();
    const box=ground.geometry.boundingBox!;
    const tide=water.geometry.boundingBox!.max.y;
    assert.ok(box.min.y<tide && box.max.y>tide && tide<0);
    scenery.resize(60,20);
    assert.ok(scenery.group.scale.x>1);
    assert.equal(scenery.group.scale.y,1);
    let disposed=0;
    ground.geometry.addEventListener('dispose',()=>disposed++);
    scenery.dispose();
    assert.equal(disposed,1);
    assert.equal(scenery.group.children.length,0);
});

test('Low Tide layers recede and rise toward a single snowy summit as the rack grows', () => {
    const scenery = create_scenery('tide');
    const mountains = scenery.group.getObjectByName('alpine-pass') as import('three').Mesh;
    const positions = mountains.geometry.getAttribute('position');
    const pigment = mountains.geometry.getAttribute('pigment');
    const peaks = new Map<number, import('three').Vector3>();
    for (let i = 0; i < positions.count; i++) {
        const band = pigment.getX(i);
        const peak = peaks.get(band);
        if (!peak || positions.getY(i) > peak.y) peaks.set(band, new Vector3().fromBufferAttribute(positions, i));
    }
    assert.equal(peaks.size, 3);
    const [near, middle, far] = [...peaks.values()].sort((a, b) => a.length() - b.length());
    assert.ok(near.y < middle.y && middle.y < far.y);
    assert.ok(far.z < 0 && Math.abs(far.x / far.z) < 0.3, 'the highest summit faces the valley');
    for (const width of [8, 80, 8]) {
        scenery.resize(width, 12);
        const scale = mountains.getWorldScale(new Vector3());
        assert.equal(scale.x, scale.y);
        assert.equal(scale.y, scale.z);
    }
    scenery.dispose();
});

test('White Tiles keeps the floor level and cuts away near walls when the camera orbits outside', () => {
    assert.equal(read_scene('tiles'), 'tiles');
    const room = create_scenery('tiles');
    const panel = room.group.getObjectByName('porcelain') as import('three').Mesh;
    for (const [width, depth] of [[5, 9], [60, 18], [20, 42], [5, 9]]) {
        room.resize(width, depth);
        room.group.updateMatrixWorld();
        const down = new Raycaster(new Vector3(0, 30, 0), new Vector3(0, -1, 0));
        const floor = down.intersectObject(panel);
        assert.ok(floor.length && floor.every(hit => Math.abs(hit.point.y + 0.3) < 1e-5));
        for (const side of [-1, 1]) {
            const across = new Raycaster(new Vector3(100 * side, 1, 0), new Vector3(-side, 0, 0));
            assert.ok(across.intersectObject(panel)[0].point.x * side < -width / 2);
            const along = new Raycaster(new Vector3(0, 1, 100 * side), new Vector3(0, 0, -side));
            assert.ok(along.intersectObject(panel)[0].point.z * side < -depth / 2);
        }
    }
    room.dispose();
    assert.equal(room.group.children.length, 0);
});

test('directory lines sit between hexes in both directions and stay put as status changes', () => {
    with_scene(scene => {
        const agents = Array.from({ length: 8 }, (_, i) => ({ ...rows[0], session: 'a' + i, repo: 'project-' + i }));
        const layout = floating_layout(build_office(agents, null, 'projects'));
        scene.update(layout);
        const lines = () => objects(scene, o => o.name === 'directory-divider');
        const initial = lines();
        assert.equal(initial.length, agents.length - 1);
        assert.ok(initial.some(line => line.rotation.y === 0));
        assert.ok(initial.some(line => line.rotation.y !== 0));
        for (const line of initial) {
            const horizontal = line.rotation.y === 0;
            for (const { x, z, width, depth } of layout.rooms) {
                const dx = Math.abs(line.position.x - x) - width / 2;
                const dz = Math.abs(line.position.z - z) - depth / 2;
                assert.ok(horizontal ? dz > 0 : dx > 0 || dz >= line.scale.x / 2);
            }
        }
        scene.update(floating_layout(build_office(agents.map(row => ({ ...row, state: 'free' as const })), 'a3', 'projects')));
        assert.equal(lines()[0], initial[0]);
        scene.update(floating_layout(build_office([agents[0]])));
        assert.equal(lines().length, 0);
    }, true);
});

test('islands grow one tile per occupant and dispose the old floor when a project empties', () => {
    with_scene(scene => {
        const agents = Array.from({length:7},(_,i)=>({...rows[0],session:'a'+i, repo:i<5?'one':'two'}));
        const count = (name:string)=>objects(scene,o=>o.name===name).length;
        for (let n=1;n<=agents.length;n++){
            const layout=floating_layout(build_office(agents.slice(0,n)));
            scene.update(layout);
            assert.equal(count('agent-tile'),n);
            assert.equal(count('face'),n);
            assert.equal(count('agent-island'),n<=5?1:2);
            assert.equal(count('island-name'),count('agent-island'));
            const tiles=objects(scene,o=>o.name==='agent-tile');
            for(const room of layout.rooms) for(const d of room.desks){
                assert.ok(tiles.some(o=>o.position.equals(new Vector3(d.x,0,d.z))));
            }
        }
        const plaque=objects(scene,o=>o.name==='island-name')[1];
        assert.ok(plaque.scale.y>=1.5);
        assert.equal(count('tile-shadow'),7);
        let disposed=false;
        plaque.material.map!.addEventListener('dispose',()=>{disposed=true;});
        scene.update(floating_layout(build_office(agents,'a2')));
        assert.equal(disposed,false);
        scene.update(floating_layout(build_office(agents.slice(0,5))));
        assert.equal(disposed,true);
        assert.equal(count('agent-tile'),5);
        scene.update(floating_layout(build_office([])));
        assert.equal(count('agent-island'),0);
    },true);
});

test('tick says how soon the picture differs: idle and quiet figures stand, and each motion names its own pace', () => {
    const row = (state: 'busy' | 'attention' | 'free', more = {}) => ({ ...rows[0], state, activity: { tool: 'Read', zone: 'codebase', detail: null }, ...more });
    for (const floating of [false, true]) with_scene((scene) => {
        const show = (session: ReturnType<typeof row>, focused: string | null = null) => {
            const layout = build_office([session], focused);
            scene.update(floating ? floating_layout(layout) : layout);
            return scene;
        };
        const still = { settling: false, next_ms: Infinity };
        // A selected figure that is parked has nothing to act out, also where every figure is lively.
        for (const focused of [null, 'agent-a']) assert.deepEqual(show(row('free'), focused).tick(1000, false, false, true), still);
        assert.deepEqual(show(row('busy')).tick(1000), floating ? { settling: false, next_ms: 0 } : { settling: false, next_ms: OFFICE_MOTION.typing_step_ms - (1000 % OFFICE_MOTION.typing_step_ms) });
        assert.equal(show(row('attention')).tick(1000).next_ms, 0);
        for (const state of ['busy', 'attention'] as const) assert.deepEqual(show(row(state)).tick(2000, false, true, true), still, `quiet ${state}`);
        FUI_MOTION_FLAGS.force_reduced_motion = true;
        try { assert.deepEqual(show(row('attention')).tick(3000), still); } finally { FUI_MOTION_FLAGS.force_reduced_motion = false; }
        const island = { path: '/worktrees/app/export', label: 'feat/export', title: 'Export' };
        if (!floating) assert.equal(show(row('free', { island })).tick(90 * 7 + 30).next_ms, OFFICE_MOTION.float_step_ms - 30);
    }, floating);
});

test('a nameplate sent somewhere settles, then rests, and starts with one frame of easing after a rest', () => {
    with_scene((scene) => {
        scene.update(build_office([{ ...rows[0], state: 'free' }], null));
        const label = objects(scene, (object) => object.isSprite)[0];
        const camera = new PerspectiveCamera(42, 1, 0.1, 2000);
        const look = (distance: number) => {
            camera.position.copy(label.getWorldPosition(new Vector3()));
            camera.position.z += distance;
            scene.update_labels(camera, 640, 640);
        };
        const settle = (from: number): number => {
            let at = from;
            while (scene.tick(at).settling) { at += 16; assert.ok(at < from + 5000, 'a nameplate never settles'); }
            return at;
        };
        look(20);
        settle(0);
        const before = label.scale.y;
        look(4);
        scene.tick(60_000);
        const first = before - label.scale.y;
        settle(60_016);
        assert.ok(first > 0 && first < (before - label.scale.y) / 4, 'it jumped over the time it rested');
    });
});
