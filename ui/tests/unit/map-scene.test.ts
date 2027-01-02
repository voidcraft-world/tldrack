import assert from 'node:assert/strict';
import { getEventListeners } from 'node:events';
import test, { type TestContext } from 'node:test';
import { Box3Helper, InstancedMesh, LineSegments, Matrix4, PerspectiveCamera, Scene, Vector3 } from 'three';
import { map_direction_reply_schema, map_feature_history_reply_schema, type MapEntry } from '@tldrack/schemas/map-direction.ts';
import fixture from '../../../schemas/tests/fixtures/map-direction.json' with { type: 'json' };
import { create_scene, dispose_scene, update_scene, type SceneLabels, type SceneState } from '../../src/project-map/scene.ts';
import { PITCH, scene_camera, scene_labels, stack_pitch, stack_top } from '../../src/project-map/scene-camera.ts';
import { scene_input } from '../../src/project-map/scene-input.ts';
import { space_legend } from '../../src/project-map/space-legend.ts';
import { plotted_history } from '../../src/project-map/space-layout.ts';

const direction = map_direction_reply_schema.parse(fixture.exchange[1].reply);
const plot = plotted_history(direction);
const empty = plotted_history({ ...direction, features: [] });
const [first] = plot.places;
const selected = { feature: first.id, entry: first.marks[0].entry };

test('only eligible undated marks count once per feature, independent of the preview date', () => {
    const page = map_feature_history_reply_schema.parse(fixture.exchange[4].reply);
    const report = direction.entries[0];
    const entry: MapEntry = {
        ...report, id: 'entry-000000000098', at: null, window: null, exception: 'undated',
        questions: report.questions.map(({ ref }) => ({ ref, place: null })),
        records: report.records.map((row) => ({ ...row, at: null })),
    };
    const entries: MapEntry[] = [
        entry,
        { ...entry, id: 'open', kind: 'decision', exception: 'unsettled', state: 'asked' },
        { ...entry, id: 'finding', kind: 'activity', exception: 'observation',
          records: [{ ...entry.records[0], kind: 'finding', state: 'open' }] },
        { ...entry, id: 'closed', exception: 'unsettled', state: 'withdrawn' },
        { ...entry, id: 'other', kind: 'activity' },
        { ...entry, id: 'stale', exception: 'stale' },
        { ...entry, id: 'planned', exception: 'planned' },
        { ...entry, id: 'unproven', exception: 'unproven' },
    ];
    const current = { ...page, entries, total: entries.length };
    const old = { ...page, rev: page.rev + 1, entries: [{ ...entry, id: 'other-read' }] };
    const history = [old, current, current];
    for (const through of [0, direction.cutoff]) {
        const shown = plotted_history(direction, { history, through });
        const flat = space_legend(shown);
        assert.deepEqual(shown.places.map((p) => p.undated), [3, 3, 0, 0]);
        assert.deepEqual(flat.rows.map((row) => row.undated), [3, 3, 0, 0]);
        assert.equal(flat.rows[0].undated_label, '3 with no known date');
        assert.equal(flat.rows[1].undated_label, 'at least 3 with no known date');
        assert.deepEqual(flat.rows[1].unknown?.gaps, through ? ['History not fully loaded'] :
            ['History not fully loaded', 'No known dated work by this date']);
        assert.equal(flat.rows[2].undated_label, '0 with no known date');
        const before = plotted_history(direction, { through });
        assert.deepEqual(shown.places.map((p) => p.marks), before.places.map((p) => p.marks));
        assert.deepEqual(shown.paths, before.paths);
    }
});

const dense = plotted_history({
    ...direction,
    features: Array.from({ length: 80 }, (_, i) => ({ ...direction.features[0], id: 'area-' + i, slot: i + 1, name: 'Long area name ' + i })),
    entries: Array.from({ length: 500 }, (_, i) => ({
        ...direction.entries[0], id: 'item-' + i, features: [{ feature: 'area-0', by: 'path' as const }],
    })),
});

test('nine adjacent stacks keep their keys when picked or turned in a narrow column', () => {
    const features = Array.from({length:9},(_,i)=>({...direction.features[2],id:'slot-'+i,slot:i+1}));
    const {places} = plotted_history({...direction,features:[...direction.features,...features.slice(4)]});
    const pitch = stack_pitch(places);
    for (let turn=0;turn<8;turn++) {
        const camera = scene_camera(places, pitch, 288/261, Math.PI/8+turn*Math.PI/4, null)!;
        const layout = (id?:string) => scene_labels(camera,places,pitch,288,261,id).sort((a,b)=>a.session.localeCompare(b.session));
        const initial=layout();
        assert.equal(initial.length,9);
        for (const place of places) assert.deepEqual(layout(place.id),initial);
    }
});

test('fit holds every stack at wide and narrow aspects, with full-size non-overlapping labels, selected first', () => {
    const pitch = stack_pitch(dense.places);
    assert.equal(scene_camera([], pitch, 1, 0, null), null);
    for (const width of [260, 390, 1200]) {
        for (const angle of [0, Math.PI / 8, Math.PI, -Math.PI / 4]) {
            const camera = scene_camera(dense.places, pitch, width / 320, angle, null)!;
            for (const place of dense.places) {
                for (const y of [0, stack_top(place, pitch)]) {
                    const point = new Vector3(place.x, y, place.z).project(camera);
                    assert.ok(point.toArray().every((n) => Math.abs(n) < 1));
                }
            }
            const labels = scene_labels(camera, dense.places, pitch, width, 320, 'area-35');
            assert.equal(labels[0].session, 'area-35');
            for (const [index, box] of labels.entries()) {
                assert.equal(box.height, 22);
                assert.ok(box.left >= 0 && box.top >= 0 && box.left + box.width <= width && box.top + box.height <= 320);
                for (const other of labels.slice(0, index)) {
                    assert.ok(box.left + box.width <= other.left || other.left + other.width <= box.left ||
                        box.top + box.height <= other.top || other.top + other.height <= box.top);
                }
            }
        }
    }
});

// Only the display clock, visibility and GL boundary are doubles. The scene, camera and frame scheduler are real.
function display(t: TestContext, deny = false) {
    const doc = Object.assign(new EventTarget(), { hidden: false });
    const canvas = new EventTarget() as HTMLCanvasElement;
    let pending: FrameRequestCallback | undefined;
    let resize: (width: number, height: number) => void;
    let show: (visible: boolean) => void;
    let observers = 0;
    class Observer {
        observe() { observers++; }
        disconnect() { observers--; }
    }
    const browser = {
        document: doc, window: { devicePixelRatio: 3 },
        ResizeObserver: class extends Observer {
            constructor(cb: (entries: unknown[]) => void) {
                super();
                resize = (width, height) => cb([{ contentRect: { width, height } }]);
            }
        },
        IntersectionObserver: class extends Observer {
            constructor(cb: (entries: unknown[]) => void) {
                super();
                show = (isIntersecting) => cb([{ isIntersecting }]);
            }
        },
        requestAnimationFrame(cb: FrameRequestCallback) { pending = cb; return 1; },
        cancelAnimationFrame(id: number) { if (id) pending = undefined; },
    };
    const saved = Object.getOwnPropertyDescriptors(globalThis);
    Object.assign(globalThis, browser);
    t.after(() => {
        for (const key of Object.keys(browser)) {
            if (saved[key]) Object.defineProperty(globalThis, key, saved[key]);
            else Reflect.deleteProperty(globalThis, key);
        }
    });
    const cameras: PerspectiveCamera[] = [];
    const states: SceneState[] = [];
    let labels: SceneLabels = [];
    const resources = new Set<object>();
    const counts = { created: 0, released: 0, lost: 0, cleared: 0, frames: 0 };
    let world: Scene;
    if (deny) {
        Object.assign(canvas, {
            getContext(kind: string, options?: WebGLContextAttributes) {
                if (kind === 'webgl2' && options) counts.created++;
                return null;
            },
        });
        t.mock.method(console, 'error', () => {});
    }
    const scene = create_scene(canvas, { labels: (next) => { labels = next; }, state: (state) => states.push(state) }, deny ? undefined : () => {
        counts.created++;
        return {
            getContext: () => ({ MAX_RENDERBUFFER_SIZE: 0x84e8, MAX_VIEWPORT_DIMS: 0x0d3a, getParameter: (n: number) => n === 0x84e8 ? 4096 : [8192, 8192] }) as WebGL2RenderingContext,
            setDrawingBufferSize: () => {},
            clear: () => counts.cleared++,
            render(root, camera) {
                world = root as Scene;
                cameras.push(camera as PerspectiveCamera);
                for (const child of world.children) {
                    if (!(child instanceof InstancedMesh || child instanceof LineSegments)) continue;
                    for (const resource of [child.geometry, child.material, ...(child instanceof InstancedMesh ? [child] : [])]) {
                        if (resources.has(resource)) continue;
                        resources.add(resource);
                        resource.addEventListener('dispose', () => resources.delete(resource));
                    }
                }
            },
            dispose: () => counts.released++,
            forceContextLoss: () => counts.lost++,
        };
    });
    function pass(frames = 1) {
        for (let i = 0; i < frames; i++) {
            const run = pending;
            pending = undefined;
            if (run) counts.frames++;
            run?.(i * 16);
        }
    }
    function close() {
        dispose_scene(scene);
        assert.equal(pending, undefined);
        assert.equal(observers, 0);
        assert.equal(resources.size, 0);
        assert.equal(getEventListeners(doc, 'visibilitychange').length, 0);
        for (const name of ['webglcontextlost', 'webglcontextrestored']) assert.equal(getEventListeners(canvas, name).length, 0);
    }
    return { scene, doc, canvas, counts, states, cameras, pass, close, show: show!, resize: resize!, world: () => world, labels: () => labels };
}

test('empty costs no context, 500 marks share a draw, switching clears the old scene and frees every buffer', (t) => {
    const d = display(t);
    d.show(true);
    d.resize(390, 400);
    update_scene(d.scene, empty);
    d.pass();
    assert.equal(d.counts.created, 0);
    update_scene(d.scene, dense);
    d.pass();
    const batches = d.world().children.filter((item) => item instanceof InstancedMesh);
    assert.equal(batches.length, 1);
    assert.equal(batches[0].count, 580);
    const top = new Matrix4();
    batches[0].getMatrixAt(500, top);
    assert.ok(top.elements[5] > PITCH * 0.8);
    update_scene(d.scene, plot, selected);
    d.pass();
    const outline = d.world().children.find((child) => child instanceof Box3Helper)!;
    assert.equal(outline.visible, true);
    const path = d.world().children.find((child) => child instanceof LineSegments && child !== outline) as LineSegments;
    assert.equal(path.geometry.attributes.position.count, plot.paths.reduce((n, p) => n + 2 * (p.stops.length - 1), 0));
    update_scene(d.scene, plot, { ...selected, entry: 'missing' });
    d.pass();
    assert.equal(outline.visible, false);
    update_scene(d.scene, empty);
    d.pass();
    assert.deepEqual(d.labels(), []);
    assert.equal(d.counts.cleared, 1);
    d.close();
});

test('hidden, zero-size and lost contexts draw nothing and resume with the latest data once', (t) => {
    const d = display(t);
    update_scene(d.scene, plot);
    d.resize(300, 300);
    d.pass();
    assert.equal(d.counts.created, 0);
    d.show(true);
    d.scene.turn(1);
    d.show(false);
    d.pass();
    assert.equal(d.cameras.length, 1);
    d.doc.hidden = true;
    d.show(true);
    d.resize(0, 0);
    d.doc.hidden = false;
    d.doc.dispatchEvent(new Event('visibilitychange'));
    assert.equal(d.cameras.length, 1);
    d.resize(800, 400);
    assert.equal(d.cameras[1].aspect, 2);
    const event = new Event('webglcontextlost', { cancelable: true });
    d.canvas.dispatchEvent(event);
    assert.ok(event.defaultPrevented);
    assert.equal(d.states.at(-1), 'lost');
    update_scene(d.scene, dense);
    d.pass();
    assert.equal(d.cameras.length, 2);
    d.canvas.dispatchEvent(new Event('webglcontextrestored'));
    assert.equal(d.states.at(-1), 'ready');
    assert.ok(d.labels().some((box) => box.session.startsWith('area-')));
    d.pass(36000);
    assert.equal(d.cameras.length, 3);
    d.close();
});

test('all motion is immediate even with reduced motion, ten minutes at rest request no frames, repeated disposal leaves nothing', (t) => {
    for (let i = 0; i < 12; i++) {
        const d = display(t);
        update_scene(d.scene, plot);
        d.resize(390, 300);
        d.show(true);
        d.scene.turn(-1);
        d.scene.fit(first.id);
        d.pass();
        assert.notDeepEqual(d.cameras[0].position, d.cameras[1].position);
        d.scene.fit(null);
        d.scene.reset();
        d.pass();
        assert.deepEqual(d.cameras[0].position, d.cameras[2].position);
        update_scene(d.scene, plot);
        d.resize(390, 300);
        d.pass(36000);
        assert.equal(d.cameras.length, 3);
        assert.equal(d.counts.frames, 2);
        d.scene.turn(1);
        d.close();
        d.close();
        assert.equal(d.counts.released, 1);
        assert.equal(d.counts.lost, 1);
    }
});

test('without WebGL, clean up once, leave the flat view available, never retry in a loop', (t) => {
    const d = display(t, true);
    update_scene(d.scene, plot);
    d.resize(320, 400);
    d.show(true);
    d.pass(36000);
    assert.deepEqual(d.states, ['unavailable']);
    assert.equal(d.counts.created, 1);
    d.close();
});

test('labels and visible blocks pick their own feature, changing dates retires the old targets and focus retains bearing', (t) => {
    const d = display(t);
    d.resize(420, 420);
    d.show(true);
    update_scene(d.scene, plot);
    d.scene.turn(2);
    d.pass();
    const label = d.labels()[0];
    assert.deepEqual(d.scene.pick(label.left + 1, label.top + 1), { feature: label.session });
    const direction = () => d.cameras.at(-1)!.getWorldDirection(new Vector3());
    const before = direction();
    const framing = d.cameras.at(-1)!.position.clone();
    update_scene(d.scene, plot, selected);
    d.pass();
    assert.ok(before.distanceTo(direction()) < 1e-8);
    assert.deepEqual(d.cameras.at(-1)!.position, framing);
    const top = first.marks.at(-1)!;
    const p = new Vector3(first.x, stack_top(first, stack_pitch(plot.places)), first.z).project(d.cameras.at(-1)!);
    const tap = () => d.scene.pick((1 + p.x) * 210, (1 - p.y) * 210);
    assert.deepEqual(tap(), { feature: first.id, entry: top.entry });
    d.scene.zoom(-3);
    d.pass();
    assert.ok(d.cameras.at(-1)!.zoom > 1);
    update_scene(d.scene, empty);
    assert.equal(tap(), undefined);
    d.pass();
    assert.equal(tap(), undefined);
    d.close();
});

test('pinching, changing the read, canceling or losing capture cannot generate a tap', () => {
    const canvas = Object.assign(new EventTarget(), {
        setPointerCapture() {},
        hasPointerCapture: () => true,
        clientWidth: 320,
        clientHeight: 320,
        getBoundingClientRect: () => ({ left: 12, top: 40 }),
    }) as unknown as HTMLCanvasElement;
    const taps: number[][] = [];
    const zoom: number[] = [];
    const turns: number[] = [];
    const input = scene_input(
        canvas,
        {
            pick(x, y) {
                taps.push([x, y]);
                return selected;
            },
            turn(delta) {
                turns.push(delta);
            },
            zoom(notches) {
                zoom.push(notches);
            },
        },
        (hit) => assert.deepEqual(hit, selected)
    );
    function send(type: string, pointer_id = 1, client_x = 90) {
        canvas.dispatchEvent(
            Object.assign(new Event(type), { pointerId: pointer_id, clientX: client_x, clientY: 120, button: 0, pointerType: 'touch' })
        );
    }
    send('pointerdown');
    send('pointerdown', 2, 170);
    send('pointermove', 2, 200);
    send('pointerup', 2, 200);
    send('pointerup');
    assert.ok(zoom[0] < 0);
    assert.deepEqual(turns, []);
    for (const event of ['pointercancel', 'lostpointercapture', 'pointermove']) {
        send('pointerdown');
        send(event, 1, 130);
        send('pointerup');
    }
    assert.equal(turns.length, 1);
    send('pointerdown');
    input.cancel();
    send('pointerup');
    assert.deepEqual(taps, []);
    send('pointerdown');
    send('pointerup');
    input.dispose();
    send('pointerdown');
    send('pointerup');
    assert.deepEqual(taps, [[78, 80]]);
});

test('only a picked shared run or its exact stop draws a line', (t) => {
    const d = display(t);
    d.show(true);
    d.resize(390, 400);
    update_scene(d.scene, plot);
    d.pass();
    const path = d.world().children.find((child) => child instanceof LineSegments && !(child instanceof Box3Helper)) as LineSegments;
    assert.equal(path.visible, false);
    update_scene(d.scene, plot, undefined, plot.paths[0].run);
    d.pass();
    assert.equal(path.visible, true);
    assert.equal(path.geometry.drawRange.count, 2 * (plot.paths[0].stops.length - 1));
    update_scene(d.scene, plot, selected);
    d.pass();
    assert.equal(path.visible, true);
    update_scene(d.scene, plot, { feature: first.id, entry: first.marks.at(-1)!.entry });
    d.pass();
    assert.equal(path.visible, false);
    d.close();
});

test('a refuted layer has two crossed bars instead of the solid held block', (t) => {
    const d = display(t);
    d.show(true);
    d.resize(390, 400);
    const check = direction.entries.find((row) => row.kind === 'verification')!;
    const read = plotted_history({ ...direction, features: [direction.features[1]], entries: [{ ...check, state: 'refuted' }] });
    update_scene(d.scene, read);
    d.pass();
    const blocks = d.world().children.find((item) => item instanceof InstancedMesh)!;
    assert.equal(blocks.count, 3);
    const a = new Matrix4(), b = new Matrix4();
    blocks.getMatrixAt(1, a);
    blocks.getMatrixAt(2, b);
    assert.ok(a.elements[2] * b.elements[2] < 0);
    d.close();
});

test('parent links stay at ground level when a run is picked and retire on folding', (t) => {
    const tree = map_direction_reply_schema.parse(fixture.exchange[9].reply);
    const open = plotted_history(tree);
    const d = display(t);
    d.resize(390, 320);
    d.show(true);
    update_scene(d.scene, open);
    d.pass();
    const lines = () => d.world().children.filter((child): child is LineSegments =>
        child instanceof LineSegments && !(child instanceof Box3Helper));
    const family = lines().find(line => line.visible)!;
    const route = lines().find(line => !line.visible)!;
    const points = family.geometry.attributes.position;
    assert.ok(points.count >= 2 * (tree.features.length - 1));
    for (let i = 0; i < points.count; i++) assert.ok(points.getY(i) < 0);
    const label = d.labels()[0];
    assert.deepEqual(d.scene.pick(label.left + 1, label.top + 1), { feature: label.session });
    update_scene(d.scene, open, undefined, open.paths[0].run);
    d.pass(36000);
    assert.ok(family.visible && route.visible);
    assert.notEqual(family.material, route.material);
    assert.equal(d.cameras.length, 2);
    const folded = plotted_history(tree, { open_branches: new Set() });
    update_scene(d.scene, folded);
    d.pass(36000);
    assert.equal(d.cameras.length, 3);
    assert.ok(!lines().some(line => line.visible));
    assert.equal(space_legend(folded).rows[0].total, 6);
    d.close();
});
