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
    TorusGeometry,
} from 'three';
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import { text_texture } from './office-text.ts';
import { fnv1a } from '../../utils/fnv1a.ts';
import type { OfficeRoom } from './agent-office-logic.ts';
import { FACE_HEIGHT, TILE_RADIUS, type Gesture } from './floating-agents.ts';

const ivory = 0xe3edef,
    steel = 0xa1b5d0,
    ink = 0x19263b,
    slate = 0x34465f,
    ice = 0x9cf6ff,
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

function face_parts() {
    const ears: Part[] = [];
    for (const side of [-1, 1])
        for (const [x, r, d, m] of [
            [0.71, 0.24, 0.1, ink],
            [0.78, 0.19, 0.08, steel],
            [0.826, 0.12, 0.03, slate],
        ])
            ears.push([disc(r, d).rotateZ(Math.PI / 2), m, x * side, 0, 0]);
    return {
        head: shell(
            [box(1.43, 0.99, 0.96, 0.226), ivory, 0, 0, 0],
            [box(1.29, 0.82, 0.35, 0.17), ink, 0, 0, 0.4],
            [box(1.18, 0.72, 0.24, 0.11), 0x091424, 0, 0, 0.48],
            [disc(0.1, 0.08), slate, 0, 0.515, 0],
            [disc(0.03, 0.125), ink, 0, 0.596, 0],
            ...ears
        ),
        lamp: new IcosahedronGeometry(0.085, 1),
        eye: box(0.115, 0.205, 0.032, 0.016),
        smile: new TorusGeometry(0.101, 0.018, 5, 16, Math.PI).rotateZ(Math.PI),
        tile: shell(
            [new CylinderGeometry(TILE_RADIUS - 0.085, TILE_RADIUS - 0.32, 0.32, 6), 0x111725, 0, -0.23, 0],
            [new CylinderGeometry(TILE_RADIUS - 0.04, TILE_RADIUS - 0.04, 0.1, 6), 0x303954, 0, -0.05, 0],
            [disc(1.13, 0.014), 0x1f2a43, 0, 0.007, 0],
            [disc(0.85, 0.018), 0x131e33, 0, 0.018, 0]
        ),
        rim: new RingGeometry(TILE_RADIUS - 0.085, TILE_RADIUS - 0.04, 6, 1, Math.PI / 2).rotateX(-Math.PI / 2),
        halo: new RingGeometry(1.095, 1.125, 48).rotateX(-Math.PI / 2),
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
        eyes: paint(ice),
        terminal: paint(mint),
        alert: paint(0xffc36f),
        type: paint(0x4477ac),
        nib: paint(0xffbe51),
        badge: paint(0x104743),
        dots: paint(0xcfbcff),
        rail: new MeshBasicMaterial({ color: 0x8cd5ff, transparent: true, opacity: 0.42, side: DoubleSide, depthWrite: false }),
    };
    readonly bytes = ['0F', '01', 'B4', 'EC', '10', '7D'].map(glyph_material);
    dispose() {
        for (const geometry of Object.values(this.geometry)) geometry.dispose();
        for (const material of [...Object.values(this.materials), ...this.bytes]) {
            material.map?.dispose();
            material.dispose();
        }
    }
}
const clamp = (x: number) => Math.min(1, Math.max(0, x));
/** Shared tile meshes, one accent and one label per island. The frontmost row owns the plaque. */
export function island_floor(room: OfficeRoom, parts: BotParts) {
    const group = new Group();
    group.name = 'agent-island';
    const accent = new Color().setHSL((fnv1a(room.key) % 360) / 360, 0.62, 0.64);
    const rim = new MeshBasicMaterial({ color: accent });
    const { geometry: g, materials: m } = parts;
    for (const desk of room.desks) {
        const tile = new Mesh(g.tile, m.flat);
        tile.name = 'agent-tile';
        tile.position.set(desk.x, 0, desk.z);
        const edge = new Mesh(g.rim, rim);
        edge.position.y = 0.006;
        tile.add(edge);
        group.add(tile);
    }
    const front = Math.max(...room.desks.map((d) => d.z));
    const row = room.desks.filter((d) => d.z === front);
    const { texture, aspect } = text_texture([{ text: '  ' + room.label + '  ', color: '#' + accent.getHexString() }], {
        px: 48,
        fill: '#0f1729',
    });
    const width = Math.min(0.5 * aspect, row.length * TILE_RADIUS * Math.sqrt(3) - 0.25);
    const plaque = new Mesh(new PlaneGeometry(width, width / aspect), new MeshBasicMaterial({ map: texture }));
    plaque.name = 'island-name';
    plaque.rotation.x = -0.78;
    plaque.position.set((row[0].x + row[row.length - 1].x) / 2, 0.195, front + TILE_RADIUS - 0.23);
    group.add(plaque);
    return {
        group,
        dispose() {
            texture.dispose();
            plaque.geometry.dispose();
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
    head.scale.setScalar(1.38);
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
    part(head, g.lamp, lamp, 0, 0.68);
    let blink = 1;
    let gesture: Gesture | undefined;
    const eyes = [-1, 1].map((side) => {
        const eye = part(head, g.eye, m.eyes, 0, 0, 0.617);
        eye.name = 'eye';
        const brow = part(head, g.line, m.eyes, side * 0.215, 0.205, 0.617);
        brow.name = 'brow';
        brow.scale.set(0.46, 0.78, 0.52);
        return { side, eye, brow };
    });
    const mouth = part(head, g.smile, m.eyes, 0, -0.11, 0.618);
    mouth.name = 'mouth';
    function expression(x: number, y: number, open: number, slant: number, smile: number, material = m.eyes) {
        for (const { side, eye, brow } of eyes) {
            eye.material = brow.material = material;
            eye.position.set(side * 0.215 + x, 0.03 + y, 0.617);
            eye.scale.set(1, gesture === 'rest' ? open : open * blink, 1);
            brow.position.y = 0.196 + 0.056 * slant * side + 0.026 * open;
            brow.rotation.z = side * slant;
        }
        mouth.material = material;
        mouth.position.x = x * 0.6;
        mouth.scale.set(1, smile, 1);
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
                expression(0.084 * q, -0.028, 1, 0.11 * q, 0.38);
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
                expression(0.054 + 0.029 * (progress - i), -0.028 - 0.011 * i + 0.12 * send, 0.82, 0.24, 0.2 + 0.6 * send);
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
                expression(0.056 * q, 0.01 * Math.sin(3 * t), 0.67, 0.26, 0.12, m.terminal);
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
                expression(0.056 * scan, 0, 0.91, 0, 0.45 + 0.47 * clamp(u - 3), m.terminal);
            };
        }
        if (next === 'think') {
            const dots = [0, 1, 2].map((i) => part(effects, g.dot, m.dots, 1.17 + i * 0.212, 0.82, 0.12));
            return (t) => {
                dots.forEach((o, i) => o.scale.setScalar(1.33 + 0.43 * Math.cos(t * 2 - i)));
                head.rotation.z = -0.13 + 0.03 * Math.sin(t);
                expression(0.062, 0.047, 0.88, 0.32 * Math.sin(t), 0.15, m.dots);
            };
        }
        if (next === 'alert') {
            for (let i = 0; i < 3; i++) {
                const angle = 0.21 + i * 0.51;
                const ray = part(effects, g.line, m.alert, 1.15 + 0.48 * Math.cos(angle), 0.45 + 0.48 * Math.sin(angle), 0.15);
                ray.rotation.z = angle;
                ray.scale.x = 0.61;
            }
            return (t) => {
                head.rotation.z = 0.09 * Math.sin(t * 2);
                expression(0, 0.01, 1.22, -0.26, -0.54, m.alert);
            };
        }
        return () => {
            head.rotation.x += 0.16;
            expression(0, -0.035, 0.16, 0, 0.53);
        };
    }
    function update(next: Gesture, t: number) {
        if (gesture !== next) {
            gesture = next;
            act = pose(next);
        }
        root.position.set(0.035 * Math.sin(0.69 * t), FACE_HEIGHT + 0.059 * Math.sin(1.44 * t), 0.062 * Math.sin(0.85 * t));
        head.rotation.set(-0.49 + 0.025 * Math.sin(t), 0, 0);
        blink = 1 - 0.91 * Math.max(0, Math.cos(1.33 * t + 2)) ** 220;
        act(t);
    }
    return { root, update };
}
