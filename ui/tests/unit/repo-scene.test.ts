import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
    Mesh, PerspectiveCamera, Raycaster, Vector3,
    type BufferGeometry, type MeshBasicMaterial, type Object3D, type ShaderMaterial, type Sprite,
} from 'three';
import { RepoScene, REPO_HULL } from '../../src/engine/terminal/repo-scene.ts';
import { build_repo_layout, repo_island_tone, REPO_GEOMETRY, type RepoLayout } from '../../src/engine/terminal/repo-scene-logic.ts';
import { parse_repo_payload, type RepoIsland, type RepoPayload } from '../../src/engine/terminal/repo-payload.ts';
import { display_state_color } from '../../src/config/terminal-status-flags.ts';
import { FUI_MOTION_FLAGS } from '../../src/config/fui-motion-flags.ts';

// ── fixtures: a payload as the channel delivers it, built then parsed ───────

function island(branch: string, band: RepoIsland['band'], agents = 0): RepoIsland {
    return {
        key: `local:${branch}`, branch, band, verdict: `${band} verdict`, agents,
        pr_number: null, pr_state: null, has_worktree: band === 'in_use',
    };
}

function payload(islands: RepoIsland[]): RepoPayload {
    const count = (band: RepoIsland['band']): number => islands.filter((entry) => entry.band === band).length;
    const parsed = parse_repo_payload({
        repo: null, repos: [], status: 'ready', error: null, base: 'main', base_behind_remote: 0,
        counts: { clean: count('clean'), absorbed: count('absorbed'), needs_you: count('needs_you'), in_use: count('in_use'), prunable: 0, archived: 0 },
        islands, overflow: 0, verbs: [], plan: null, progress: null, archived: [],
        fetch: { running: false, step: null, at: null, error: null }, notice: null,
    });
    assert.ok(parsed, 'the fixture is a payload the view accepts');
    return parsed;
}

/** The 106-row layout: the base, 106 clean branches and 8 that are not. */
function busy_layout(): RepoLayout {
    return build_repo_layout(payload([
        island('main', 'main'),
        island('fix/needs-a', 'needs_you'), island('fix/needs-b', 'needs_you'), island('fix/needs-c', 'needs_you'),
        island('wt/in-use-a', 'in_use', 1), island('wt/in-use-b', 'in_use', 2), island('wt/in-use-c', 'in_use', 1),
        island('old/absorbed-a', 'absorbed'), island('old/absorbed-b', 'absorbed'),
        ...Array.from({ length: 106 }, (_, i) => island(`done/clean-${String(i).padStart(3, '0')}`, 'clean')),
    ]));
}

function small_layout(): RepoLayout {
    return build_repo_layout(payload([
        island('main', 'main'), island('wt/in-use-a', 'in_use', 1),
        island('done/clean-000', 'clean'), island('done/clean-001', 'clean'),
    ]));
}

// ── probes ──────────────────────────────────────────────────────────────────

function named(scene: RepoScene, name: string): Object3D[] {
    return scene.group.children.filter((child) => child.name === name);
}

/** Every distinct geometry the group draws with. */
function geometries(scene: RepoScene): Set<BufferGeometry> {
    const found = new Set<BufferGeometry>();
    scene.group.traverse((object) => {
        const geometry = (object as { geometry?: BufferGeometry }).geometry;
        if (geometry) found.add(geometry);
    });
    return found;
}

function waters(scene: RepoScene): Mesh<BufferGeometry, ShaderMaterial>[] {
    return named(scene, 'repo-water') as Mesh<BufferGeometry, ShaderMaterial>[];
}

/** A scene over a canvas that measures text and paints nothing, torn down after `run`. */
function with_scene(run: (scene: RepoScene) => void): void {
    const previous = globalThis.document;
    globalThis.document = { documentElement: { style: { setProperty() {} }, classList: { toggle() {} } },
        createElement: () => ({ width: 0, height: 0, getContext: () => ({
            measureText: (text: string) => ({ width: text.length * 24 }), fillRect() {}, fillText() {}, strokeText() {}, scale() {},
        }) }) } as unknown as Document;
    const scene = new RepoScene();
    try { run(scene); } finally { scene.dispose(); globalThis.document = previous; }
}

/** A ray straight down onto floor point (x, z), with a camera for the name sprites. */
function ray_down(x: number, z: number): Raycaster {
    const camera = new PerspectiveCamera(42, 1, 0.1, 200);
    camera.position.set(x, 20, z);
    camera.lookAt(x, 0, z);
    camera.updateMatrixWorld();
    const raycaster = new Raycaster(new Vector3(x, 20, z), new Vector3(0, -1, 0));
    raycaster.camera = camera;
    return raycaster;
}

// ── tests ───────────────────────────────────────────────────────────────────

test('the 106-island layout draws with one hull geometry and fewer than 10 geometries in all', () => {
    with_scene((scene) => {
        const layout = busy_layout();
        scene.update(layout);
        const hulls = named(scene, 'repo-island') as Mesh[];
        assert.equal(hulls.length, layout.islands.length);
        assert.equal(new Set(hulls.map((hull) => hull.geometry)).size, 1, 'one hull geometry, the base included');
        assert.equal(waters(scene).length, 5, 'one water plane per band: the base and four plots');
        assert.ok(geometries(scene).size < 10, `${geometries(scene).size} geometries`);
        assert.equal(named(scene, 'repo-name').length, layout.islands.length, 'every island carries its branch name');
        assert.equal(named(scene, 'repo-label').length, 4, 'four plot labels');
        assert.ok(new Set(hulls.map((hull) => hull.material)).size <= 6, 'hull materials are per tone, not per island');

        const base = hulls.find((hull) => hull.userData.repo_island === 'local:main')!;
        assert.equal(base.scale.x, REPO_GEOMETRY.base_width / REPO_GEOMETRY.island_width, 'the base is the same hull, scaled');
    });
});

test('a hull takes its band tone; an island with agents carries a lamp in its session state hue', () => {
    with_scene((scene) => {
        const layout = busy_layout();
        scene.update(layout, new Map([['local:wt/in-use-a', 'attention']]));
        const hull = (key: string) => (named(scene, 'repo-island') as Mesh<BufferGeometry, MeshBasicMaterial>[])
            .find((mesh) => mesh.userData.repo_island === key)!;
        assert.equal(`#${hull('local:wt/in-use-a').material.color.getHexString()}`, repo_island_tone('in_use', 'attention'));
        assert.equal(`#${hull('local:done/clean-000').material.color.getHexString()}`, repo_island_tone('clean'));
        const lamps = named(scene, 'repo-lamp') as Mesh<BufferGeometry, MeshBasicMaterial>[];
        assert.equal(lamps.length, 3, 'the three IN USE islands have agents; no other does');
        const hexes = lamps.map((lamp) => lamp.material.color.getHex()).sort();
        assert.deepEqual(hexes, [display_state_color('attention'), display_state_color('unknown'), display_state_color('unknown')].sort());
    });
});

test('a second update with fewer islands removes what it no longer needs, and frees it', () => {
    with_scene((scene) => {
        scene.update(busy_layout());
        const freed = new Set<unknown>();
        const watch = (thing: { addEventListener(type: 'dispose', listener: () => void): void }) =>
            thing.addEventListener('dispose', () => freed.add(thing));
        const clean_water = waters(scene).find((water) => water.material.uniforms.u_grid?.value.y === 106)!;
        const clean_plane = clean_water.geometry;
        watch(clean_plane);
        const names = named(scene, 'repo-name') as Sprite[];
        const gone = names.find((sprite) => sprite.userData.repo_island === 'local:done/clean-050')!;
        watch(gone.material.map!);
        watch(gone.material);

        const small = small_layout();
        scene.update(small);
        assert.equal(named(scene, 'repo-island').length, 4);
        assert.equal(named(scene, 'repo-name').length, 4);
        assert.equal(named(scene, 'repo-lamp').length, 1);
        assert.equal(waters(scene).length, 3, 'the base, IN USE and CLEAN: empty bands have no water');
        assert.equal(named(scene, 'repo-label').length, 4, 'an empty band keeps its label');
        assert.ok(freed.has(gone.material) && freed.has(gone.material.map), 'a removed name frees its texture and material');
        assert.ok(freed.has(clean_plane) && clean_water.geometry !== clean_plane, 'a plot that shrank swaps its water plane');
        assert.equal(new Set((named(scene, 'repo-island') as Mesh[]).map((hull) => hull.geometry)).size, 1);
    });
});

test('each plot water reads the same grid the layout placed its islands on', () => {
    with_scene((scene) => {
        const layout = busy_layout();
        scene.update(layout);
        for (const plot of layout.plots.filter((entry) => entry.shown > 0)) {
            const water = waters(scene).find((mesh) => mesh.position.x === plot.x && mesh.position.z === plot.z)!;
            const { u_origin, u_step, u_grid } = water.material.uniforms;
            assert.deepEqual([u_grid.value.x, u_grid.value.y], [plot.columns, plot.shown]);
            layout.islands.filter((slot) => slot.band === plot.band).forEach((slot, at) => {
                const column = at % plot.columns;
                const row = Math.floor(at / plot.columns);
                assert.ok(Math.abs(plot.x + u_origin.value.x + column * u_step.value.x - slot.x) < 1e-9, `${slot.key} x`);
                assert.ok(Math.abs(plot.z + u_origin.value.y + row * u_step.value.y - slot.z) < 1e-9, `${slot.key} z`);
            });
        }
    });
});

test('pick returns the island under the ray, and hovering outlines it in mint', () => {
    with_scene((scene) => {
        const layout = busy_layout();
        scene.update(layout);
        scene.group.updateMatrixWorld(true); // what the frame before a pointer move does
        for (const key of ['local:main', 'local:fix/needs-b', 'local:done/clean-077']) {
            const slot = layout.islands.find((entry) => entry.key === key)!;
            // Off the centre, so the name sprite over the middle is not what answers.
            assert.equal(scene.pick(ray_down(slot.x - slot.width * 0.3, slot.z + slot.depth * 0.3)), key);
        }
        assert.equal(scene.pick(ray_down(layout.width, layout.depth)), null, 'open floor is nothing');

        const outline = named(scene, 'repo-hover')[0];
        assert.equal(outline.visible, false);
        const slot = layout.islands.find((entry) => entry.key === 'local:fix/needs-b')!;
        scene.set_hovered(slot.key);
        assert.equal(outline.visible, true);
        assert.deepEqual([outline.position.x, outline.position.z], [slot.x, slot.z]);
        scene.set_hovered('local:not-an-island');
        assert.equal(outline.visible, false);
        scene.set_hovered(slot.key);
        scene.update(small_layout());
        assert.equal(outline.visible, false, 'the hovered island left the layout');
    });
});

test('tick moves only the water, and nothing under reduced motion', () => {
    with_scene((scene) => {
        scene.update(busy_layout());
        const before = scene.group.children.map((child) => child.position.clone());
        scene.tick(4500);
        for (const water of waters(scene)) assert.equal(water.material.uniforms.u_time.value, 4.5);
        assert.deepEqual(scene.group.children.map((child) => child.position.clone()), before, 'nothing moved');
        FUI_MOTION_FLAGS.force_reduced_motion = true;
        try {
            scene.tick(9000);
            for (const water of waters(scene)) assert.equal(water.material.uniforms.u_time.value, 4.5, 'still');
        } finally { FUI_MOTION_FLAGS.force_reduced_motion = false; }
    });
});

test('tick says how soon the water steps again, and quiet, reduced motion or no water stand still', () => {
    with_scene((scene) => {
        const still = { settling: false, next_ms: Infinity };
        assert.deepEqual(scene.tick(0), still);
        scene.update(busy_layout());
        assert.deepEqual(scene.tick(4500), { settling: false, next_ms: 90 });
        assert.deepEqual(scene.tick(4530), { settling: false, next_ms: 60 });
        assert.deepEqual(scene.tick(9000, true), still);
        for (const water of waters(scene)) assert.equal(water.material.uniforms.u_time.value, 4.5, 'quiet holds it');
        FUI_MOTION_FLAGS.force_reduced_motion = true;
        try { assert.deepEqual(scene.tick(9000), still); } finally { FUI_MOTION_FLAGS.force_reduced_motion = false; }
    });
});

test('dispose frees every geometry, material and texture and leaves the group empty', () => {
    const previous = globalThis.document;
    globalThis.document = { createElement: () => ({ width: 0, height: 0, getContext: () => ({
        measureText: (text: string) => ({ width: text.length * 24 }), fillRect() {}, fillText() {}, strokeText() {}, scale() {},
    }) }) } as unknown as Document;
    try {
        const scene = new RepoScene();
        scene.update(busy_layout(), new Map([['local:wt/in-use-a', 'busy']]));
        scene.set_hovered('local:main');
        const owned = new Set<{ addEventListener(type: 'dispose', listener: () => void): void }>();
        scene.group.traverse((object) => {
            const drawn = object as Object3D & { geometry?: BufferGeometry; material?: MeshBasicMaterial };
            // Sprites share three's one quad, which no scene owns.
            if (drawn.geometry && !(object as Sprite).isSprite) owned.add(drawn.geometry);
            if (drawn.material) owned.add(drawn.material);
            if (drawn.material?.map) owned.add(drawn.material.map);
        });
        const freed = new Set<unknown>();
        for (const thing of owned) thing.addEventListener('dispose', () => freed.add(thing));
        scene.dispose();
        assert.equal(scene.group.children.length, 0);
        assert.equal(freed.size, owned.size, `${owned.size - freed.size} left undisposed`);
    } finally { globalThis.document = previous; }
});

test('a frame of the repository holds its plate’s corners with room for the back row’s names, and nothing when empty', () => {
    with_scene((scene) => {
        const empty = build_repo_layout(payload([]));
        scene.update(empty);
        assert.deepEqual(scene.frame_points(empty), []);
        const layout = small_layout();
        scene.update(layout);
        const points = scene.frame_points(layout);
        const [w, d] = [layout.width / 2, layout.depth / 2];
        for (const x of [-w, w]) {
            assert.ok(points.some((point) => point.x === x && point.y === 0 && point.z === d), 'a front corner');
            assert.ok(points.some((point) => point.x === x && point.y === 0 && point.z === -d), 'a back corner');
        }
        const names = named(scene, 'repo-name') as Sprite[];
        const tallest = Math.max(...names.map((name) => name.position.y + name.scale.y / 2));
        assert.ok(Math.max(...points.map((point) => point.y)) >= tallest, 'over the tallest name');
    });
});

test('the hull fits its slot: a branch island is the slot footprint', () => {
    assert.equal(REPO_HULL.x * 2, REPO_GEOMETRY.island_width);
    assert.equal(REPO_HULL.z_front - REPO_HULL.z_back, REPO_GEOMETRY.island_depth);
});

test('merge sparks follow a confirmed transition once and leave the branch selectable', () => {
    with_scene((scene) => {
        const show = (pr_state: RepoIsland['pr_state'], number = 12, repo: string | null = null) => {
            const view = payload([island('main', 'main'), { ...island('topic', pr_state === 'merged' ? 'absorbed' : 'in_use'), pr_state, pr_number: number }]);
            const layout = build_repo_layout(view);
            scene.update(layout);
            scene.update_merges({ ...view, repo }, true);
            scene.group.updateMatrixWorld(true);
            return layout.islands[1];
        };
        const bursts = () => named(scene, 'merge-singularity');
        show('merged');
        assert.equal(bursts().length,0);
        show('open');
        show('merged',13);
        assert.equal(bursts().length,0);
        show('open',12,'another');
        show('merged');
        assert.equal(bursts().length,0);
        show('open');
        const from = show('merged');
        assert.equal(scene.tick(0).next_ms, 0);
        show('merged');
        assert.equal(scene.tick(1200, true).next_ms, 0);
        assert.equal(bursts().length,1);
        assert.equal(scene.pick(ray_down(from.x,from.z)),from.key);
        let disposed = 0;
        for(const mesh of bursts()[0].children as Mesh[]) mesh.geometry.addEventListener('dispose',()=>disposed++);
        scene.tick(2400);
        assert.equal(disposed,2);
        show('merged');
        assert.equal(bursts().length,0);
        show('open');
        show('merged');
        scene.update_merges(null,false);
        assert.equal(bursts().length,0);
        const enabled = FUI_MOTION_FLAGS.enabled;
        try {
            FUI_MOTION_FLAGS.enabled = false;
            show('open');
            show('merged');
            assert.equal(bursts().length,0);
        } finally {
            FUI_MOTION_FLAGS.enabled = enabled;
        }
    });
});

test('a relabeled branch without a worker loses its lamp and a vanished branch loses its merge burst', () => {
    with_scene(scene => {
        const base = island('main', 'main');
        const start = payload([base, { ...island('topic', 'in_use', 1), pr_state: 'open', pr_number: 18 }]);
        const layout = build_repo_layout(start);
        scene.update(layout);
        scene.update_merges(start, true);
        const old = named(scene, 'repo-name');
        assert.equal(named(scene, 'repo-lamp').length, 1);
        const end = payload([base, { ...island('topic', 'absorbed'), pr_state: 'merged', pr_number: 18 }]);
        const landed = build_repo_layout(end);
        scene.update({ ...landed, islands: landed.islands.map(slot => slot.band === 'main' ? slot : { ...slot, label: 'Renamed' }) });
        scene.update_merges(end, true);
        assert.equal(named(scene, 'repo-lamp').length, 0);
        assert.equal(old.filter(sprite => sprite.parent === null).length, 1);
        assert.equal(named(scene, 'merge-singularity').length, 1);
        const gone = payload([base]);
        scene.update(build_repo_layout(gone));
        scene.update_merges(gone, true);
        assert.equal(named(scene, 'merge-singularity').length, 0);
    });
});
