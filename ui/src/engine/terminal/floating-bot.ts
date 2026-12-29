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
    Vector3,
} from 'three';
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import { text_texture } from './office-text.ts';
import type { Gesture } from './floating-agents.ts';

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

function body_parts() {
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
            [disc(0.03, 0.24), ink, 0, 0.64, 0],
            ...ears
        ),
        body: shell(
            [box(0.84, 0.72, 0.63, 0.14), ivory, 0, -0.36, 0],
            [disc(0.19, 0.24), ink, 0, 0.015, 0],
            [box(0.44, 0.215, 0.04, 0.018), ink, 0, -0.3, 0.315],
            [box(0.68, 0.17, 0.51, 0.07), steel, 0, -0.69, 0]
        ),
        foot: shell(
            [disc(0.12, 0.23), ink, 0, 0.06, 0],
            [box(0.35, 0.33, 0.46, 0.086), ivory, 0, -0.13, 0.03],
            [box(0.31, 0.093, 0.39, 0.04), slate, 0, -0.27, 0.05]
        ),
        glove: shell([box(0.29, 0.28, 0.31, 0.076), ivory, 0, 0, 0], [box(0.26, 0.21, 0.27, 0.055), ink, 0, 0.115, 0]),
        arm: shell([disc(0.118, 0.52), steel, 0, 0.24, 0], [disc(0.091, 0.49), slate, 0, -0.25, 0]),
        lamp: new IcosahedronGeometry(0.11, 1),
        eyes: shell([box(0.107, 0.25, 0.032), ice, -0.238, 0, 0], [box(0.107, 0.25, 0.032), ice, 0.238, 0, 0]),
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
    readonly geometry = body_parts();
    readonly materials = {
        flat: new MeshBasicMaterial({ vertexColors: true }),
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
const up = new Vector3(0, 1, 0);
export function floating_bot(parts: BotParts, solid: MeshBasicMaterial, lamp: MeshBasicMaterial) {
    const root = new Group(),
        body = new Group(),
        head = new Group(),
        effects = new Group();
    root.name = 'floating-bot';
    root.scale.setScalar(0.78);
    root.position.y = 1;
    root.add(body, effects);
    body.add(head);
    head.position.y = 0.55;
    const { geometry: g, materials: m } = parts;
    function part(parent: Group, geometry: BufferGeometry, material: MeshBasicMaterial, x = 0, y = 0, z = 0) {
        const o = new Mesh(geometry, material);
        o.position.set(x, y, z);
        parent.add(o);
        return o;
    }
    part(body, g.body, solid);
    part(head, g.head, solid);
    const eyes = part(head, g.eyes, m.flat, 0, 0, 0.612);
    part(head, g.lamp, lamp, 0, 0.792);
    part(body, g.line, lamp, 0, -0.3, 0.344).scale.set(0.63, 1.75, 0.4);
    const arms = [-1, 1].map((side) => {
        const foot = part(body, g.foot, solid, side * 0.226, -0.849);
        const arm = part(body, g.arm, solid),
            hand = part(body, g.glove, solid);
        const shoulder = new Vector3(side * 0.418, -0.193, 0),
            dir = new Vector3();
        const palm = part(body, g.lamp, lamp);
        return (x: number, y: number, z: number, t: number, wave = false) => {
            foot.rotation.set(0.14 + side * 0.09 * Math.sin(t), 0, side * 0.14);
            hand.position.set(side * x, y, z);
            hand.rotation.set(0.28, -0.35 * side, side * (wave ? -0.25 : 0.62));
            dir.subVectors(hand.position, shoulder);
            arm.position.lerpVectors(shoulder, hand.position, 0.5);
            arm.scale.y = dir.length();
            arm.quaternion.setFromUnitVectors(up, dir.normalize());
            palm.visible = wave;
            if (wave) {
                palm.position.copy(hand.position);
                palm.position.y += 0.15;
                palm.scale.setScalar(1.62);
            }
        };
    });
    const [left, right] = arms;
    let gesture: Gesture | undefined;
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
            ring.rotation.set(0.32, 0, 0.17);
            return (t) => {
                const angle = 0.43 * t - 0.124 * Math.sin(1.29 * t);
                pages.forEach((o, i) => {
                    const u = angle + trail(i, 3);
                    o.position.set(1.82 * Math.sin(u), -0.17 - 0.43 * Math.cos(u) + 0.31 * Math.sin(u), 1.3 * Math.cos(u));
                    o.rotation.set(0.08, 0.3 * Math.sin(u), -0.22 * Math.sin(u));
                });
                const q = Math.sin(1.29 * t);
                head.rotation.set(0.18, 0.33 * q, 0.045 * q);
                left(0.96, -0.24 + 0.19 * q, 0.49, t);
                right(0.96, -0.18 - 0.21 * q, 0.46, t);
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
                p.position.set(0.89 + 1.11 * send, -0.37 + send * send, 0.81 - 0.56 * send);
                p.scale.setScalar(1.23 * clamp(u * 10) * clamp((1 - u) * 12));
                p.rotation.z = -send * 0.5;
                tip.visible = u >= 0.11 && u < 0.68;
                tip.position.set(0.67 + 0.41 * (progress - i), -0.3 - i * 0.11, 0.89);
                head.rotation.set(0.21 - 0.35 * send, 0.39 + 0.25 * send, -0.065);
                right(tip.position.x - 0.17 + 0.48 * send, tip.position.y - 0.141 + 0.74 * send, 1.04 - send * 0.55, t);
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
                        (i < 6 ? -1 : 1) * (0.97 + 0.775 * Math.sin(v * Math.PI) + 0.082 * Math.cos(t + i)),
                        1.13 - 2.13 * v,
                        0.4 + 0.63 * Math.sin(v * tau)
                    );
                    o.scale.setScalar(clamp(Math.min(v, 1 - v) * 7));
                });
                left(1.06, -0.13 + 0.23 * q, 0.45, t);
                right(1.06, -0.12 - 0.23 * q, 0.45, t);
                head.rotation.y = 0.19 * q;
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
                left(0.91, -0.3, 0.48, t);
                right(0.91, -0.3, 0.48, t);
                head.rotation.y = 0.3 * Math.sin((u * tau) / 6 - 1.48);
            };
        }
        if (next === 'think') {
            const dots = [0, 1, 2].map((i) => part(effects, g.dot, m.dots, 1 + i * 0.212, 0.88, 0.12));
            return (t) => {
                dots.forEach((o, i) => o.scale.setScalar(1.33 + 0.43 * Math.cos(t * 2 - i)));
                head.rotation.set(-0.088, 0.32, -0.14);
                right(0.36, 0.035, 0.705, t);
            };
        }
        if (next === 'wave') {
            for (let i = 0; i < 3; i++) {
                const angle = 0.2 + i * 0.53;
                const ray = part(effects, g.line, lamp, 1.25 + 0.46 * Math.cos(angle), 0.66 + 0.46 * Math.sin(angle), 0.24);
                ray.rotation.z = angle;
                ray.scale.x = 0.53;
            }
            return (t) => {
                right(1.24 + 0.094 * Math.sin(4 * t) * Math.max(0, Math.cos(t)), 0.675, 0.31, t, true);
                head.rotation.z = 0.083;
            };
        }
        return () => {
            head.rotation.x = 0.15;
            eyes.scale.y = 0.45;
        };
    }
    function update(next: Gesture, t: number) {
        if (gesture !== next) {
            gesture = next;
            act = pose(next);
        }
        root.position.set(0.052 * Math.sin(0.69 * t), 1 + 0.065 * Math.sin(1.44 * t), 0.105 * Math.sin(0.85 * t));
        body.rotation.z = 0.023 * Math.cos(t * 1.44);
        head.rotation.set(0.06, 0, 0);
        eyes.scale.y = 1 - 0.91 * Math.max(0, Math.cos(1.33 * t + 2)) ** 220;
        left(0.632, -0.61, 0.126, t);
        right(0.632, -0.61, 0.126, t);
        act(t);
    }
    return { root, update };
}
