import {
    BoxGeometry,
    BufferAttribute,
    BufferGeometry,
    Color,
    CylinderGeometry,
    DoubleSide,
    Group,
    IcosahedronGeometry,
    Mesh,
    MeshBasicMaterial,
    PlaneGeometry,
    RingGeometry,
    CircleGeometry,
    CanvasTexture,
    SRGBColorSpace,
    Sprite,
    SpriteMaterial,
} from 'three';
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import { office_texture, text_texture } from './office-text.ts';
import { fnv1a } from '../../utils/fnv1a.ts';
import { OFFICE_GEOMETRY, type OfficeLayout, type OfficeRoom } from './agent-office-logic.ts';
import type { IslandGround } from './island-status.ts';
import { FACE_HEIGHT, TILE_RADIUS, SIGN_SPACE, drifts, type Gesture } from './floating-agents.ts';

const ivory = 0xe3edef,
    steel = 0xa1b5d0,
    ink = 0x19263b,
    mint = 0x81ffcb,
    paper = 0xc7eaff;
const tau = 2 * Math.PI;
const box = (w: number, h: number, d: number, r = 0) => (r ? new RoundedBoxGeometry(w, h, d, 1, r) : new BoxGeometry(w, h, d));
const disc = (r: number, h: number) => new CylinderGeometry(r, r, h, 10);
type Part = [BufferGeometry, number, number, number, number];
/** Bake a soft key into each face, then merge the rigid pieces. One draw per moving joint.
 * The office's material still owns thermal shading and selection. */
function shell(...parts: Part[]) {
    const pieces = parts.map(([geometry, hex, x, y, z]) => {
        const g = geometry.index ? geometry.toNonIndexed() : geometry;
        g.translate(x, y, z);
        g.computeVertexNormals();
        const normals = g.getAttribute('normal'),
            color = new Color(hex),
            colors = new Float32Array(normals.count * 3);
        for (let i = 0; i < normals.count; i++) {
            const light = 0.68 + 0.27 * normals.getY(i) - 0.15 * normals.getX(i) + 0.12 * normals.getZ(i);
            colors.set([color.r * light, color.g * light, color.b * light], i * 3);
        }
        g.setAttribute('color', new BufferAttribute(colors, 3));
        return g;
    });
    return mergeGeometries(pieces);
}

const high_bank = 0.4;
const low_bank = 0.105;
/** The top of the bare tile's inner disc (`tile`), where an agent with no island casts its shadow. */
const tile_top = 0.027;

/** The cap, the lip round it and the soil under that. What each ground means: owned by `island-status.ts` — see
 *  the note at `island_ground`. */
const GROUND: Record<IslandGround, { cap: number; lip: number; soil: number }> = {
    sand: { cap: 0xffdc87, lip: 0xffc258, soil: 0xe99340 },
    grass: { cap: 0xa6e465, lip: 0x67ad49, soil: 0x956442 },
    bloom: { cap: 0xc9a2f2, lip: 0x8f63cf, soil: 0x6d4a6b },
};
const SLATE = new Color(0x445568);

/** A blossom tree standing at x, z on a cap at height `top`: a trunk and three clumps. */
function blossom(x: number, z: number, top: number, size: number): Part[] {
    const clump = (r: number) => new IcosahedronGeometry(r * size, 1);
    return [
        [new CylinderGeometry(0.035 * size, 0.06 * size, 0.6 * size, 5), 0x6b4638, x, top + 0.28 * size, z],
        [clump(0.29), 0xff9fd6, x, top + 0.74 * size, z],
        [clump(0.2), 0xffc4e6, x + 0.2 * size, top + 0.6 * size, z + 0.1 * size],
        [clump(0.19), 0xe879c0, x - 0.2 * size, top + 0.62 * size, z - 0.04 * size],
    ];
}

// The coastline follows the same lobes from the waterline to the cap. Bake
// the whole miniature landscape once per ground and height, including its pool and plants.
// An idle island is low, small and greyed, on dark water. It keeps its ground: most open and
// merged work belongs to an agent that has stopped.
function islet(kind: IslandGround, idle: boolean) {
    const ground = GROUND[kind];
    const dull = (hex: number) => (idle ? new Color(hex).lerp(SLATE, 0.3).getHex() : hex);
    const top = idle ? low_bank : high_bank;
    const parts: Part[] = [];
    const segments = 36;
    const coast = idle ? 1.11 : 1.61;
    let bottom = coast + 0.14;
    let y = 0.036;
    function bank(upper: number, level: number, color: number) {
        const band = new CylinderGeometry(upper, bottom, level - y, segments, 1, true);
        const position = band.getAttribute('position');
        for (let i = 0; i < position.count; i++) {
            const angle = ((i % (segments + 1)) * tau) / segments;
            const wobble = 1 + 0.051 * Math.sin(3 * angle) + 0.032 * Math.cos(7 * angle) + 0.018 * Math.sin(11 * angle);
            position.setX(i, position.getX(i) * wobble);
            position.setZ(i, position.getZ(i) * wobble);
        }
        parts.push([band, color, 0, (y + level) / 2, 0]);
        bottom = upper;
        y = level;
    }

    parts.push([new CylinderGeometry(1.95, 1.95, y, 48), idle ? 0x294557 : 0x167e9b, 0, y / 2, 0]);
    bank(coast + 0.06, 0.045, idle ? 0x437080 : 0x54dcd2);
    bank(coast, 0.053, idle ? 0x638894 : 0xdffff6);
    if (idle) {
        bank(0.94, top, dull(ground.lip));
    } else {
        bank(1.38, 0.173, 0xffda8d);
        bank(1.26, 0.323, ground.soil);
        bank(1.18, top, ground.lip);
        for (const a of [0.42, 0.69, 2.07, 3.54, 5.38]) {
            const ripple = new RingGeometry(1.82, 1.847, 5, 1, a, 0.15 + 0.07 * Math.sin(5 * a));
            parts.push([ripple.rotateX(-Math.PI / 2), 0x92e8ee, 0, 0.04, 0]);
        }
    }
    bank(0, top + 0.001, dull(ground.cap));
    const reach = idle ? 0.78 : 1.04;
    const plant = idle ? 0.7 : 1;
    for (const side of [-1, 1]) {
        for (let j = 0; j < 3; j++) {
            const r = (idle ? 0.085 : 0.15) * (1 - 0.24 * j);
            const stone = new IcosahedronGeometry(r).scale(1.25, 0.88, 1);
            parts.push([stone, j === 0 ? 0x586079 : 0x9aa6b2, side * (coast - 0.15 * j), 0.036 + 0.68 * r, side * (0.3 + 0.21 * j)]);
        }
        if (kind === 'sand') continue;
        if (kind === 'bloom') {
            parts.push(
                ...blossom(side * reach, -0.42 * reach, top, 1.25 * plant),
                ...blossom(side * 0.9 * reach, 0.5 * reach, top, 0.75 * plant)
            );
            continue;
        }
        for (let j = 0; j < 4; j++) {
            const a = (side * Math.PI) / 2 + 0.57 * j - 0.85;
            const x = reach * Math.sin(a),
                z = reach * Math.cos(a);
            for (const lean of [-1, 0, 1]) {
                const blade = new CylinderGeometry(0, 0.064 * plant, (lean ? 0.24 : 0.32) * plant, 4).rotateZ(lean * 0.61);
                parts.push([blade, dull(lean ? 0x479547 : 0x228355), x - 0.08 * lean * plant, top + 0.072 * plant, z]);
            }
            if (j % 2) parts.push([new IcosahedronGeometry(0.068 * plant), j === 1 ? 0xffe075 : 0xffffef, x, top + 0.25 * plant, z]);
        }
    }
    const mesh = shell(...parts);
    mesh.name = idle ? `${kind}_low` : kind;
    return mesh;
}

function face_parts() {
    const shade = new CircleGeometry(1, 32).rotateX(-Math.PI / 2);
    const opacity = new Float32Array(shade.getAttribute('position').count * 4);
    opacity[3] = 0.77;
    shade.setAttribute('color', new BufferAttribute(opacity, 4));
    return {
        head: shell(
            [box(2.06, 1.96, 0.84, 0.25), ivory, 0, 0, 0],
            [box(1.94, 1.84, 0.29, 0.14), ink, 0, 0, 0.36],
            [box(1.77, 1.67, 0.21, 0.1), 0x071624, 0, 0, 0.44],
            [box(0.5, 0.12, 0.41, 0.05), steel, 0, 0.98, 0]
        ),
        display: new PlaneGeometry(1.75, 1.67),
        sand: islet('sand', false),
        grass: islet('grass', false),
        bloom: islet('bloom', false),
        sand_low: islet('sand', true),
        grass_low: islet('grass', true),
        bloom_low: islet('bloom', true),
        lamp: box(0.39, 0.075, 0.27, 0.03),
        shadow: shade,
        mast: box(0.09, 2.8, 0.09),
        flag: box(0.69, 0.84, 0.095, 0.04),
        divider: shell([box(1, 0.075, 0.26), 0x10293a, 0, 0, 0], [box(0.985, 0.028, 0.105), 0xc2fff0, 0, 0.043, 0]),
        tile: shell(
            [new CylinderGeometry(TILE_RADIUS - 0.085, TILE_RADIUS - 0.32, 0.32, 6), 0x111725, 0, -0.23, 0],
            [new CylinderGeometry(TILE_RADIUS - 0.04, TILE_RADIUS - 0.04, 0.1, 6), 0x303954, 0, -0.05, 0],
            [disc(1.13, 0.014), 0x1f2a43, 0, 0.007, 0],
            [disc(0.85, 0.018), 0x131e33, 0, 0.018, 0]
        ),
        rim: new RingGeometry(TILE_RADIUS - 0.085, TILE_RADIUS - 0.04, 6, 1, Math.PI / 2).rotateX(-Math.PI / 2),
        page: shell([box(0.54, 0.69, 0.027, 0.012), paper, 0, 0, 0], [box(0.215, 0.05, 0.044), 0x428eea, -0.085, 0.205, 0]),
        line: box(0.36, 0.032, 0.05),
        tick: shell(
            [box(0.14, 0.048, 0.02).rotateZ(-0.8), mint, -0.087, -0.043, 0.016],
            [box(0.26, 0.048, 0.02).rotateZ(0.84), mint, 0.048, 0.003, 0.016]
        ),
        badge: disc(0.264, 0.034).rotateX(Math.PI / 2),
        dot: new IcosahedronGeometry(0.049, 0),
        glyph: new PlaneGeometry(0.37, 0.235),
        orbit: new RingGeometry(1.843, 1.858, 64).rotateX(-Math.PI / 2),
    };
}

/** Fit the painted bounds, including status pairs, to one square of glass. Rasterize
 * once per rack mark so a change of pose never redraws an emoji or uploads a texture. */
function screen_material(emoji: string) {
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 256;
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('agent office: this browser gave no 2D canvas for a screen');
    ctx.fillStyle = '#061321';
    ctx.fillRect(0, 0, 256, 256);
    ctx.font = '128px "Apple Color Emoji", "Segoe UI Emoji", "Noto Color Emoji", sans-serif';
    const {
        actualBoundingBoxLeft: left,
        actualBoundingBoxRight: right,
        actualBoundingBoxAscent: up,
        actualBoundingBoxDescent: down,
    } = ctx.measureText(emoji);
    const scale = 218 / Math.max(left + right, up + down, 1);
    ctx.scale(scale, scale);
    ctx.fillStyle = '#ccfaff';
    ctx.shadowColor = '#51dfffaa';
    ctx.shadowBlur = 19;
    ctx.fillText(emoji, 128 / scale + (left - right) / 2, 128 / scale + (up - down) / 2);
    const map = new CanvasTexture(canvas);
    map.colorSpace = SRGBColorSpace;
    map.anisotropy = 8;
    const glass = new MeshBasicMaterial({ map });
    glass.name = 'emoji-glass';
    glass.onBeforeCompile = (shader) => {
        shader.vertexShader =
            'varying float glance;\n' +
            shader.vertexShader.replace(
                '#include <project_vertex>',
                `#include <project_vertex>
            glance = dot(normalize(modelViewMatrix[0].xyz), normalize(modelViewMatrix[3].xyz));`
            );
        // Fade the scanlines when there are fewer than two pixels per cycle.
        shader.fragmentShader =
            'varying float glance;\n' +
            shader.fragmentShader.replace(
                '#include <opaque_fragment>',
                `vec2 panel = vMapUv - 0.5;
            float row = panel.y * 40.0;
            float detail = 1.0 - smoothstep(0.15, 0.48, fwidth(row));
            float stripe = cos(PI2 * row);
            float shine = 1.0 - smoothstep(0.0, 0.24, abs(panel.x - panel.y * 0.44 + 0.42 + glance * 0.5));
            outgoingLight *= 1.08 + 0.085 * detail * stripe;
            outgoingLight += vec3(0.025, 0.04, 0.055) * shine;
            if (length(max(abs(panel) - 0.43, 0.0)) > 0.07) discard;
            #include <opaque_fragment>`
            );
    };
    return glass;
}

function glyph_material(text: string) {
    const { texture } = text_texture([{ text, color: '#99ffda' }], { px: 38 });
    return new MeshBasicMaterial({ map: texture, transparent: true, depthWrite: false, side: DoubleSide });
}
const paint = (color: number) => new MeshBasicMaterial({ color });
/** Shared by the entire view, including the few glyph textures. No command text on the GPU. */
export class BotParts {
    readonly geometry = face_parts();
    readonly materials = {
        flat: new MeshBasicMaterial({ vertexColors: true }),
        shadow: new MeshBasicMaterial({ vertexColors: true, transparent: true, depthWrite: false }),
        dark: paint(ink),
        alert: paint(0xffc36f),
        type: paint(0x4477ac),
        nib: paint(0xffbe51),
        badge: paint(0x104743),
        dots: paint(0xcfbcff),
        rail: new MeshBasicMaterial({ color: 0x8cd5ff, transparent: true, opacity: 0.42, side: DoubleSide, depthWrite: false }),
    };
    readonly bytes = ['0F', '01', 'B4', 'EC', '10', '7D'].map(glyph_material);
    private readonly displays = new Map<string, MeshBasicMaterial>();
    screen(emoji: string) {
        let material = this.displays.get(emoji);
        if (!material) {
            material = screen_material(emoji);
            this.displays.set(emoji, material);
        }
        return material;
    }
    dispose() {
        for (const geometry of Object.values(this.geometry)) geometry.dispose();
        for (const material of [...Object.values(this.materials), ...this.bytes, ...this.displays.values()]) {
            material.map?.dispose();
            material.dispose();
        }
    }
}
const clamp = (x: number) => Math.min(1, Math.max(0, x));
/** Shared tile meshes, one accent and one label per island. The frontmost row owns the plaque. */
export function island_floor(room: OfficeRoom, parts: BotParts, layout: OfficeLayout, icon?: HTMLImageElement) {
    const group = new Group();
    group.name = 'agent-island';
    const accent = new Color().setHSL((fnv1a(room.key) % 360) / 360, 0.62, 0.64);
    const rim = new MeshBasicMaterial({ color: accent });
    const { geometry: g, materials: m } = parts;
    // Each project owns the aisle on its left. The first project on a new
    // row owns the cross-aisle instead, so shared boundaries are drawn once.
    const left = room.x - room.width / 2;
    const top = room.z - room.depth / 2;
    const gap = OFFICE_GEOMETRY.room_gap;
    const across = left < -layout.width / 2 + gap / 2;
    if (room.kind === 'project' && (!across || top > -layout.depth / 2 + gap / 2)) {
        const line = new Mesh(g.divider, m.flat);
        line.name = 'directory-divider';
        if (across) {
            line.scale.x = layout.width;
            line.position.set(0, 0.04, top - gap / 2);
        } else {
            line.rotation.y = Math.PI / 2;
            line.scale.x = room.depth;
            line.position.set(left - gap / 2, 0.04, room.z);
        }
        group.add(line);
    }
    for (const desk of room.desks) {
        const tile = new Mesh(g.tile, m.flat);
        tile.name = 'agent-tile';
        tile.position.set(desk.x, 0, desk.z);
        const edge = new Mesh(g.rim, rim);
        edge.position.y = 0.006;
        tile.add(edge);
        const shade = new Mesh(g.shadow, m.shadow);
        shade.name = 'tile-shadow';
        shade.scale.set(2.55, 1, 2.54);
        shade.position.set(0.48, -0.275, 0.26);
        tile.add(shade);
        group.add(tile);
    }
    // Leave the full front of the island for its name, even if the last row has just one tile.
    const { texture, aspect } = icon
        ? { texture: office_texture(icon), aspect: 1 }
        : text_texture([{ text: room.label, color: '#ffffff' }], { px: 96, fill: '#071827' });
    const width = Math.min(1.68 * aspect, room.width + 0.55);
    const plaque = new Sprite(new SpriteMaterial({ map: texture }));
    plaque.name = 'island-name';
    plaque.scale.set(width, width / aspect, 1);
    plaque.position.set(room.x, 0.64, room.z + room.depth / 2 - SIGN_SPACE * 0.32);
    group.add(plaque);
    return {
        group,
        dispose() {
            texture.dispose();
            plaque.material.dispose();
            rim.dispose();
        },
    };
}

export function floating_bot(parts: BotParts, solid: MeshBasicMaterial, lamp: MeshBasicMaterial) {
    const root = new Group(),
        head = new Group(),
        effects = new Group();
    root.name = 'floating-bot';
    head.name = 'face';
    const platform = new Group();
    effects.scale.setScalar(0.92);
    root.add(head, effects);
    const { geometry: g, materials: m } = parts;
    function part(parent: Group, geometry: BufferGeometry, material: MeshBasicMaterial, x = 0, y = 0, z = 0) {
        const o = new Mesh(geometry, material);
        o.position.set(x, y, z);
        parent.add(o);
        return o;
    }
    part(head, g.head, solid);
    part(head, g.lamp, lamp, 0, 1.054, 0);
    const display = part(head, g.display, m.dark, 0, 0, 0.565);
    display.name = 'status-screen';
    const island = part(platform, g.sand, m.flat);
    island.name = 'bot-island';
    const shade = part(platform, g.shadow, m.shadow);
    shade.name = 'contact-shadow';
    const signal = new Group();
    signal.name = 'attention-signal';
    platform.add(signal);
    part(signal, g.mast, m.alert, 1.31, 1.4, 0);
    part(signal, g.flag, m.alert, 1.31, 2.65, 0.07);
    part(signal, g.line, m.dark, 1.31, 2.755, 0.15).scale.set(0.27, 11, 1);
    part(signal, g.dot, m.dark, 1.31, 2.43, 0.15).scale.setScalar(1.35);
    let gesture: Gesture | undefined;
    let ground: IslandGround | null = null;
    function lay_ground() {
        const parked = gesture === 'rest';
        island.visible = ground !== null;
        if (ground) island.geometry = g[parked ? (`${ground}_low` as const) : ground];
        shade.position.y = (ground ? (parked ? low_bank : high_bank) : tile_top) + 0.006;
    }
    /** Null takes the island away: the agent stands on its bare tile. */
    function show_ground(next: IslandGround | null) {
        ground = next;
        lay_ground();
    }
    function show_status(emoji: string) {
        display.material = parts.screen(emoji);
    }
    let act: (t: number) => void;
    const trail = (i: number, n: number) => (i * tau) / n;
    function page() {
        const p = new Group();
        effects.add(p);
        part(p, g.page, m.flat);
        const rows = [1, 0.81, 0.93, 0.67].map((length, i) => {
            const row = part(p, g.line, m.type, 0, 0.06 - i * 0.09);
            return (amount: number) => {
                row.scale.x = length * amount;
                row.position.x = 0.18 * (row.scale.x - 1);
            };
        });
        return { p, rows };
    }
    function pose(next: Gesture): (t: number) => void {
        effects.clear();
        effects.name = 'gesture-' + next;
        if (next === 'read') {
            const pages = Array.from({ length: 3 }, () => {
                const { p, rows } = page();
                for (const fill of rows) fill(1);
                return p;
            });
            const ring = part(effects, g.orbit, m.rail, 0, -0.17);
            ring.scale.z = 0.735;
            ring.rotation.set(0.26, 0, 0.12);
            return (t) => {
                const angle = 0.43 * t - 0.124 * Math.sin(1.29 * t);
                pages.forEach((o, i) => {
                    const u = angle + trail(i, 3);
                    o.position.set(1.82 * Math.sin(u), -0.17 - 0.43 * Math.cos(u) + 0.31 * Math.sin(u), 1.3 * Math.cos(u));
                    o.rotation.set(0.08, 0.3 * Math.sin(u), -0.22 * Math.sin(u));
                });
                const q = Math.sin(1.29 * t);
                head.rotation.y = 0.16 * q;
            };
        }
        if (next === 'write') {
            const { p, rows } = page(),
                tip = part(effects, g.dot, m.nib);
            return (t) => {
                const u = (t / 6 + 0.27) % 1,
                    send = clamp((u - 0.7) / 0.3) ** 2;
                const progress = clamp((u - 0.11) / 0.54) * 4,
                    i = Math.min(3, Math.floor(progress));
                rows.forEach((fill, j) => fill(clamp(progress - j)));
                p.position.set(1.13 + 0.62 * send, -0.34 + send * send, 0.93 - 0.56 * send);
                p.scale.setScalar(1.23 * clamp(u * 10) * clamp((1 - u) * 12));
                p.rotation.z = -send * 0.5;
                tip.visible = u >= 0.11 && u < 0.68;
                tip.position.set(0.91 + 0.41 * (progress - i), -0.27 - i * 0.11, 1.01);
                head.rotation.y = 0.22 + 0.15 * send;
                head.rotation.z = -0.075 + 0.13 * send;
            };
        }
        if (next === 'shell') {
            const bytes = Array.from({ length: 12 }, (_, i) => part(effects, g.glyph, parts.bytes[i % parts.bytes.length]));
            const prompt = part(effects, g.badge, m.badge, 0, -0.7, 0.79);
            prompt.scale.set(1.52, 0.88, 1);
            for (const side of [-1, 1]) {
                const stroke = part(effects, g.line, m.dots, -0.11, -0.7 + 0.04 * side, 0.83);
                stroke.scale.x = 0.41;
                stroke.rotation.z = -side * 0.61;
            }
            part(effects, g.line, m.dots, 0.105, -0.75, 0.83).scale.x = 0.46;
            return (t) => {
                const q = Math.sin(1.8 * t);
                bytes.forEach((o, i) => {
                    const v = (i / 6 + t * 0.122 + (i < 6 ? 0 : 0.065)) % 1;
                    o.position.set(
                        (i < 6 ? -1 : 1) * (1.35 + 0.405 * Math.sin(v * Math.PI) + 0.082 * Math.cos(t + i)),
                        1.13 - 2.13 * v,
                        0.4 + 0.63 * Math.sin(v * tau)
                    );
                    o.scale.setScalar(clamp(Math.min(v, 1 - v) * 7));
                });
                head.rotation.y = 0.08 * q;
            };
        }
        if (next === 'tests') {
            const ticks = [-1, 0, 1].map((i) => {
                const x = 1.27 * i,
                    y = 0.416 * Math.abs(i) - 0.68;
                part(effects, g.badge, m.badge, x, y, 0.91);
                return part(effects, g.tick, m.flat, x, y, 0.932);
            });
            return (t) => {
                const u = (t + 2.16) % 6;
                ticks.forEach((o, i) => o.scale.setScalar(clamp((u - i * 1.42) * 3) * clamp((6 - u) * 3)));
                const scan = Math.sin((u * tau) / 6 - 1.48);
                head.rotation.y = 0.18 * scan;
            };
        }
        if (next === 'think') {
            const dots = [0, 1, 2].map((i) => part(effects, g.dot, m.dots, 1.17 + i * 0.212, 0.82, 0.12));
            return (t) => {
                dots.forEach((o, i) => o.scale.setScalar(1.33 + 0.43 * Math.cos(t * 2 - i)));
                head.rotation.z = -0.13 + 0.03 * Math.sin(t);
            };
        }
        return () => {};
    }
    function update(next: Gesture, t: number, hop = 0) {
        const parked = next === 'rest';
        if (gesture !== next) {
            gesture = next;
            act = pose(next);
            signal.visible = next === 'alert';
            lay_ground();
            head.scale.setScalar(parked ? 0.67 : 1);
        }
        const hover = drifts(next);
        const lift = hover ? 0.06 * Math.sin(t * 1.44) : 0;
        root.position.set(0, parked ? 0.79 : FACE_HEIGHT + lift + hop, hover ? 0.062 * Math.sin(t * 0.85) : 0);
        shade.position.x = parked ? 0.04 : 0.1 + lift;
        shade.scale.set(parked ? 0.82 : 1.02 - hop, 1, parked ? 0.64 : 0.88 - hop);
        head.rotation.set(parked ? -0.58 : -0.46, 0, 0);
        act(t);
    }
    return { root, platform, show_status, show_ground, update };
}
