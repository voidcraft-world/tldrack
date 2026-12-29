/**
 * The REPO view in three.js: a `Group` you add to any scene, fed a `RepoLayout`
 * (`repo-scene-logic.ts` owns where every island stands and why).
 *
 * THE OFFICE'S LOOK. Unlit like the office (`agent-office-scene.ts` owns why): every
 * hull is `MeshBasicMaterial` over shading baked into vertex colours, so the group
 * needs no light from its host. The hull and its water are the office island's own
 * (`office-island.ts`), and every word is the office's nameplate (`office-text.ts`).
 *
 * BUILT FOR A HUNDRED ISLANDS. A repository with a hundred clean branches is the case
 * this view exists for, so the cost is per BAND, not per island: ONE hull geometry
 * serves every island (the base's hull is the same one scaled), one water plane lies
 * under each plot, and the hull materials are one per tone. What an island owns is its
 * mesh, its name and, with an agent on it, its lamp.
 *
 * HUE MEANS STATE. The hull takes its band's tone (`repo_island_tone`); a lamp takes
 * its session's state hue; the plot labels and the hover outline are the chrome mint.
 *
 * THE STATES MAP. A `RepoLayout` carries no session state, so `update(layout, states)`
 * takes it beside the layout: a `Map` from an island's KEY (`RepoIslandSlot.key`, the
 * payload's `RepoIsland.key`) to the `TerminalDisplayState` of the session on that
 * island. It colours an IN USE hull and every lamp; an island missing from it reads
 * 'unknown', the grey. The host that mounts the REPO view builds it from the rack's
 * live sessions and passes it on every update; nothing here reads the rack.
 *
 * MOTION. Water and confirmed PR merges animate unless reduced motion is on
 * (`should_animate`). The islands stand still: in this view their place is the news.
 */
import {
    BoxGeometry,
    BufferGeometry,
    Float32BufferAttribute,
    Group,
    LineBasicMaterial,
    LineLoop,
    Mesh,
    MeshBasicMaterial,
    Vector2,
    Vector4,
    type Raycaster,
    type ShaderMaterial,
    type Sprite,
} from 'three';
import {
    OFFICE_ISLAND_LIFT,
    OFFICE_WATER_LEVEL,
    WATER_WRAP_S,
    float_phase,
    hull_geometry,
    island_ring,
    pool_geometry,
    water_material,
    type IslandBox,
} from './office-island.ts';
import { MergeSingularity, new_merges } from './merge-singularity.ts';
import type { RepoPayload } from './repo-payload.ts';
import { OFFICE_CHROME, dispose_sprite, nameplate_sprite } from './office-text.ts';
import { STILL, next_step, type SceneMotion } from './scene-motion.ts';
import {
    REPO_GEOMETRY,
    repo_island_tone,
    type RepoIslandSlot,
    type RepoLayout,
    type RepoPlot,
    type RepoTextSlot,
} from './repo-scene-logic.ts';
import type { TerminalDisplayState } from './terminal-status-logic.ts';
import { display_state_color } from '../../config/terminal-status-flags.ts';
import { should_animate } from '../../config/fui-motion-flags.ts';

/** The REPO view's motion, in one place. */
const REPO_MOTION = {
    /** The water runs. False holds it still. */
    water: true,
    /** One held frame of the water. */
    water_step_ms: 90,
} as const;

/** One branch island's hull: its slot's footprint (`REPO_GEOMETRY`), centred on its origin. */
export const REPO_HULL: IslandBox = {
    x: REPO_GEOMETRY.island_width / 2,
    z_front: REPO_GEOMETRY.island_depth / 2,
    z_back: -REPO_GEOMETRY.island_depth / 2,
    radius: 0.2,
};
/** How far the base's pool reaches past its hull, all round. */
const BASE_POOL_MARGIN = 0.7;
/** The corner radius of a plot's water: the office pool's. */
const PLOT_POOL_RADIUS = 0.26;
/** How far the hover outline stands off the hull's edge. */
const OUTLINE_OFFSET = 0.06;
/** The lamp: a cube this size, set in from the hull's back right corner by `LAMP_INSET`. */
const LAMP_SIZE = 0.16;
const LAMP_INSET = 0.3;
/** A branch name's colour: neutral, so the hue under it stays the only one. */
const NAME_COLOR = '#e4edf2';
/** A name floats this far over the deck, under it the island it names. */
const NAME_LIFT = 0.3;
/** A name's top over the floor, near enough: what a frame of the repository leaves above its back row. */
const NAME_TOP = 1.2;

const EMPTY_STATES: ReadonlyMap<string, TerminalDisplayState> = new Map();

/**
 * A plot of hulls, as the water reads it: the distance to the nearest hull edge in a
 * grid. The grid is the plot's (`repo-scene-logic.ts` owns it: row by row from the
 * front left, rows running away from the label, the last row short): `u_origin` is the
 * first island's centre, `u_step` the move to the next column (x) and the next row (z),
 * `u_grid` the columns and the islands shown. A cell past the last island looks to the
 * row in front of it, so open water lies where the short row ends.
 */
const PLOT_SHORE = /* glsl */ `
uniform vec2 u_origin;
uniform vec2 u_step;
uniform vec2 u_grid;
uniform vec2 u_hull_half;
float shore_distance(vec2 point) {
    vec2 cell = floor((point - u_origin) / u_step + 0.5);
    float rows = ceil(u_grid.y / u_grid.x);
    cell = clamp(cell, vec2(0.0), vec2(u_grid.x - 1.0, rows - 1.0));
    if (cell.y * u_grid.x + cell.x > u_grid.y - 0.5) cell.y -= 1.0;
    return rounded_box(point - (u_origin + cell * u_step), u_hull_half, u_radius.y);
}`;

/** One island's own objects. */
interface IslandDrawing {
    hull: Mesh<BufferGeometry, MeshBasicMaterial>;
    name: Sprite;
    name_text: string;
    lamp: Mesh<BoxGeometry, MeshBasicMaterial> | null;
    slot: RepoIslandSlot;
}

/** One band's water: the base's pool, or a plot's. */
interface Water {
    mesh: Mesh<BufferGeometry, ShaderMaterial>;
    size_key: string;
}

/** A plot label or the overflow line. */
interface FloorText {
    sprite: Sprite;
    text: string;
}

export class RepoScene {
    /** Add this to a scene. Office units: scale the group to fit. */
    readonly group = new Group();
    private readonly hull = hull_geometry(REPO_HULL);
    private readonly lamp_geometry = new BoxGeometry(LAMP_SIZE, LAMP_SIZE, LAMP_SIZE);
    private readonly outline: LineLoop<BufferGeometry, LineBasicMaterial>;
    /** Hull materials by tone, and lamp materials by state hue: a handful, whatever the island count. */
    private readonly tones = new Map<string, MeshBasicMaterial>();
    private readonly lamps = new Map<number, MeshBasicMaterial>();
    private readonly islands = new Map<string, IslandDrawing>();
    private readonly waters = new Map<string, Water>();
    private readonly texts = new Map<string, FloorText>();
    private previous: RepoPayload | null = null;
    private readonly merges = new Map<string, MergeSingularity>();
    private hovered: string | null = null;

    constructor() {
        const ring = island_ring(REPO_HULL, -OUTLINE_OFFSET, 0).flat();
        const outline_geometry = new BufferGeometry();
        outline_geometry.setAttribute('position', new Float32BufferAttribute(ring, 3));
        this.outline = new LineLoop(outline_geometry, new LineBasicMaterial({ color: OFFICE_CHROME }));
        this.outline.name = 'repo-hover';
        this.outline.visible = false;
        this.outline.renderOrder = 1;
        this.group.add(this.outline);
    }

    /** Apply a layout, with the session state on each island by island key (the header's
     *  THE STATES MAP owns what the key is and who passes it). */
    update(layout: RepoLayout, states: ReadonlyMap<string, TerminalDisplayState> = EMPTY_STATES): void {
        const seen = new Set<string>();
        for (const slot of layout.islands) {
            seen.add(slot.key);
            this.place_island(slot, states.get(slot.key) ?? null);
        }
        for (const [key, drawing] of this.islands) {
            if (!seen.has(key)) this.remove_island(key, drawing);
        }
        this.prune(this.tones, new Set([...this.islands.values()].map((drawing) => drawing.hull.material)));
        this.prune(this.lamps, new Set([...this.islands.values()].flatMap((drawing) => (drawing.lamp ? [drawing.lamp.material] : []))));

        this.update_waters(layout);
        this.update_texts(layout.texts);
        if (this.hovered !== null && !this.islands.has(this.hovered)) this.hovered = null;
        this.draw_hover();
    }

    /**
     * The points a camera must hold to show the whole repository, in the group's own frame: its
     * plate's corners, and the back row's names over them. None for an empty layout. How a view
     * is framed round them: owned by agent-office/office-camera.ts — see the note there.
     */
    frame_points(layout: RepoLayout): { x: number; y: number; z: number }[] {
        if (!layout.islands.length) return [];
        const w = layout.width / 2;
        const d = layout.depth / 2;
        return [-w, w].flatMap((x) => [
            { x, y: 0, z: d },
            { x, y: 0, z: -d },
            { x, y: NAME_TOP, z: -d },
        ]);
    }

    /** The island key under a ray (its hull or its name), or null. */
    pick(raycaster: Raycaster): string | null {
        const targets = [...this.islands.values()].flatMap((drawing) => [drawing.hull, drawing.name]);
        const hit = raycaster.intersectObjects(targets, false)[0];
        return (hit?.object.userData.repo_island as string | undefined) ?? null;
    }

    /** Outline one island in the chrome mint; null clears it. */
    set_hovered(key: string | null): void {
        this.hovered = key !== null && this.islands.has(key) ? key : null;
        this.draw_hover();
    }

    /** The outline follows the hovered island, so a layout that moves it moves the outline. */
    private draw_hover(): void {
        const drawing = this.hovered === null ? undefined : this.islands.get(this.hovered);
        this.outline.visible = drawing !== undefined;
        if (!drawing) return;
        this.outline.position.set(drawing.slot.x, OFFICE_ISLAND_LIFT + 0.01, drawing.slot.z);
        this.outline.scale.copy(drawing.hull.scale);
    }

    /** Follow the current layout even if the merge changed the branch's band. */
    update_merges(view: RepoPayload | null, light: boolean): void {
        const before = this.previous;
        this.previous = view;
        const base = [...this.islands.values()].find((row) => row.slot.band === 'main');
        if (!view || view.status !== 'ready' || !base || !should_animate() || before?.repo !== view.repo || before.base !== view.base) {
            this.clear_merges();
            return;
        }
        for (const key of new_merges(before, view)) {
            if (this.merges.size >= 4 || this.merges.has(key) || !this.islands.has(key)) continue;
            const burst = new MergeSingularity(light);
            this.group.add(burst.group);
            this.merges.set(key, burst);
        }
        for (const [key, burst] of this.merges) {
            const from = this.islands.get(key);
            if (from) burst.place(from.slot, base.slot);
            else {
                burst.dispose();
                this.merges.delete(key);
            }
        }
    }

    private clear_merges(): void {
        for (const burst of this.merges.values()) burst.dispose();
        this.merges.clear();
    }

    /** What moves here says so in the answer: owned by scene-motion.ts — see the note there. `quiet` holds the water. */
    tick(now_ms: number, quiet = false): SceneMotion {
        if (!should_animate()) {
            this.clear_merges();
            return STILL;
        }
        for (const [key, burst] of this.merges) {
            if (burst.tick(now_ms)) continue;
            burst.dispose();
            this.merges.delete(key);
        }
        const next_ms = this.merges.size ? 0 : Infinity;
        if (!REPO_MOTION.water || quiet || !this.waters.size) return { settling: false, next_ms };
        const beat = Math.floor(now_ms / REPO_MOTION.water_step_ms) * REPO_MOTION.water_step_ms;
        const seconds = (beat % (WATER_WRAP_S * 1000)) / 1000;
        for (const water of this.waters.values()) water.mesh.material.uniforms.u_time.value = seconds;
        return { settling: false, next_ms: Math.min(next_ms, next_step(now_ms, REPO_MOTION.water_step_ms)) };
    }

    dispose(): void {
        this.clear_merges();
        for (const [key, drawing] of this.islands) this.remove_island(key, drawing);
        for (const [key, water] of this.waters) this.remove_water(key, water);
        for (const [key, text] of this.texts) this.remove_text(key, text);
        for (const material of this.tones.values()) material.dispose();
        for (const material of this.lamps.values()) material.dispose();
        this.tones.clear();
        this.lamps.clear();
        this.hull.dispose();
        this.lamp_geometry.dispose();
        this.outline.geometry.dispose();
        this.outline.material.dispose();
        this.group.clear();
        this.hovered = null;
    }

    // ── islands ────────────────────────────────────────────────────────────

    private place_island(slot: RepoIslandSlot, state: TerminalDisplayState | null): void {
        let drawing = this.islands.get(slot.key);
        if (!drawing) {
            const hull = new Mesh(this.hull, this.tone(repo_island_tone(slot.band, state)));
            hull.name = 'repo-island';
            hull.userData.repo_island = slot.key;
            const name = this.name_sprite(slot);
            drawing = { hull, name, name_text: slot.label, lamp: null, slot };
            this.islands.set(slot.key, drawing);
            this.group.add(hull, name);
        }
        drawing.slot = slot;
        drawing.hull.material = this.tone(repo_island_tone(slot.band, state));
        // The base is a branch island scaled: the same hull, so the same one geometry.
        const sx = slot.width / REPO_GEOMETRY.island_width;
        const sz = slot.depth / REPO_GEOMETRY.island_depth;
        drawing.hull.scale.set(sx, 1, sz);
        drawing.hull.position.set(slot.x, OFFICE_ISLAND_LIFT, slot.z);

        if (drawing.name_text !== slot.label) {
            this.group.remove(drawing.name);
            dispose_sprite(drawing.name);
            drawing.name = this.name_sprite(slot);
            drawing.name_text = slot.label;
            this.group.add(drawing.name);
        }
        drawing.name.position.set(slot.x, OFFICE_ISLAND_LIFT + NAME_LIFT + drawing.name.scale.y / 2, slot.z);

        if (slot.agents > 0) {
            const material = this.lamp(display_state_color(state ?? 'unknown'));
            if (!drawing.lamp) {
                drawing.lamp = new Mesh(this.lamp_geometry, material);
                drawing.lamp.name = 'repo-lamp';
                this.group.add(drawing.lamp);
            }
            drawing.lamp.material = material;
            drawing.lamp.position.set(
                slot.x + slot.width / 2 - LAMP_INSET * sx,
                OFFICE_ISLAND_LIFT + LAMP_SIZE / 2,
                slot.z - slot.depth / 2 + LAMP_INSET * sz
            );
        } else if (drawing.lamp) {
            this.group.remove(drawing.lamp);
            drawing.lamp = null;
        }
    }

    private name_sprite(slot: RepoIslandSlot): Sprite {
        const sprite = nameplate_sprite([{ text: slot.label, color: NAME_COLOR }]);
        sprite.name = 'repo-name';
        sprite.userData.repo_island = slot.key;
        return sprite;
    }

    private remove_island(key: string, drawing: IslandDrawing): void {
        this.group.remove(drawing.hull, drawing.name);
        if (drawing.lamp) this.group.remove(drawing.lamp);
        dispose_sprite(drawing.name);
        this.islands.delete(key);
    }

    private tone(css: string): MeshBasicMaterial {
        let material = this.tones.get(css);
        if (!material) {
            material = new MeshBasicMaterial({ vertexColors: true, color: css });
            this.tones.set(css, material);
        }
        return material;
    }

    private lamp(hex: number): MeshBasicMaterial {
        let material = this.lamps.get(hex);
        if (!material) {
            material = new MeshBasicMaterial({ color: hex });
            this.lamps.set(hex, material);
        }
        return material;
    }

    /** Free every cached material no drawing still uses. */
    private prune<K>(cache: Map<K, MeshBasicMaterial>, used: ReadonlySet<MeshBasicMaterial>): void {
        for (const [key, material] of cache) {
            if (used.has(material)) continue;
            material.dispose();
            cache.delete(key);
        }
    }

    // ── water: one plane per band ─────────────────────────────────────────

    private update_waters(layout: RepoLayout): void {
        const seen = new Set<string>();
        const base = layout.islands.find((slot) => slot.band === 'main');
        if (base) {
            seen.add('main');
            const pool: IslandBox = {
                x: base.width / 2 + BASE_POOL_MARGIN,
                z_front: base.depth / 2 + BASE_POOL_MARGIN,
                z_back: -base.depth / 2 - BASE_POOL_MARGIN,
                radius: PLOT_POOL_RADIUS,
            };
            const water = this.water('main', pool, REPO_HULL.radius * (base.width / REPO_GEOMETRY.island_width), {
                u_hull: { value: new Vector4() },
            });
            water.mesh.material.uniforms.u_hull.value.set(0, 0, base.width / 2, base.depth / 2);
            water.mesh.position.set(base.x, OFFICE_WATER_LEVEL, base.z);
        }
        for (const plot of layout.plots) {
            const first = layout.islands.find((slot) => slot.band === plot.band);
            if (plot.width === 0 || !first) continue;
            seen.add(plot.band);
            const water = this.water(
                plot.band,
                plot_pool(plot),
                REPO_HULL.radius,
                {
                    u_origin: { value: new Vector2() },
                    u_step: { value: new Vector2(REPO_GEOMETRY.pitch_x, -REPO_GEOMETRY.pitch_z) },
                    u_grid: { value: new Vector2() },
                    u_hull_half: { value: new Vector2(REPO_HULL.x, REPO_GEOMETRY.island_depth / 2) },
                },
                PLOT_SHORE
            );
            const uniforms = water.mesh.material.uniforms;
            uniforms.u_origin.value.set(first.x - plot.x, first.z - plot.z);
            uniforms.u_grid.value.set(plot.columns, plot.shown);
            water.mesh.position.set(plot.x, OFFICE_WATER_LEVEL, plot.z);
        }
        for (const [key, water] of this.waters) {
            if (!seen.has(key)) this.remove_water(key, water);
        }
    }

    /** The band's water, made on first use; a new size swaps its plane, the material stays. */
    private water(band: string, pool: IslandBox, hull_radius: number, uniforms: Record<string, { value: unknown }>, shore?: string): Water {
        const size_key = `${pool.x}|${pool.z_front}|${pool.z_back}`;
        let water = this.waters.get(band);
        if (!water) {
            const material = water_material({ pool, hull_radius, phase: float_phase(band), uniforms, shore });
            water = { mesh: new Mesh(pool_geometry(pool), material), size_key };
            water.mesh.name = 'repo-water';
            this.waters.set(band, water);
            this.group.add(water.mesh);
        } else if (water.size_key !== size_key) {
            water.mesh.geometry.dispose();
            water.mesh.geometry = pool_geometry(pool);
            water.size_key = size_key;
        }
        const u = water.mesh.material.uniforms;
        (u.u_pool.value as Vector4).set(0, (pool.z_front + pool.z_back) / 2, pool.x, (pool.z_front - pool.z_back) / 2);
        (u.u_radius.value as Vector2).set(pool.radius, hull_radius);
        return water;
    }

    private remove_water(key: string, water: Water): void {
        this.group.remove(water.mesh);
        water.mesh.geometry.dispose();
        water.mesh.material.dispose();
        this.waters.delete(key);
    }

    // ── plot labels and the overflow line ─────────────────────────────────

    private update_texts(slots: readonly RepoTextSlot[]): void {
        const seen = new Set<string>();
        for (const slot of slots) {
            const key = `${slot.kind}:${slot.band ?? ''}`;
            seen.add(key);
            let text = this.texts.get(key);
            if (text && text.text !== slot.text) {
                this.remove_text(key, text);
                text = undefined;
            }
            if (!text) {
                const sprite = nameplate_sprite([{ text: slot.text, color: chrome_css() }]);
                sprite.name = 'repo-label';
                text = { sprite, text: slot.text };
                this.texts.set(key, text);
                this.group.add(sprite);
            }
            text.sprite.position.set(slot.x, OFFICE_WATER_LEVEL + text.sprite.scale.y / 2 + 0.05, slot.z);
        }
        for (const [key, text] of this.texts) {
            if (!seen.has(key)) this.remove_text(key, text);
        }
    }

    private remove_text(key: string, text: FloorText): void {
        this.group.remove(text.sprite);
        dispose_sprite(text.sprite);
        this.texts.delete(key);
    }
}

/** A plot's water: its whole floor plate, in its own frame. */
function plot_pool(plot: RepoPlot): IslandBox {
    return { x: plot.width / 2, z_front: plot.depth / 2, z_back: -plot.depth / 2, radius: PLOT_POOL_RADIUS };
}

function chrome_css(): string {
    return `#${OFFICE_CHROME.toString(16).padStart(6, '0')}`;
}
