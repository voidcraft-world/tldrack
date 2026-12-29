import {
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
    SphereGeometry,
    Vector3,
} from 'three';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';

export const SCENE_KEY = 'tldrack:agent-scene-v1';
export function read_scene(value: string | null): 'tide' | 'desks' {
    return value === 'desks' ? 'desks' : 'tide';
}

/** The terrain and islands share the camera and depth buffer. Keep the terrain out of
 * the pick group and frame only the islands. The shore spans the rack at every size. */
export interface AgentScenery {
    group: Group;
    resize: (width: number, depth: number) => void;
    dispose: () => void;
}

function shade(g: BufferGeometry, paint: (point: Vector3) => Color) {
    const p = g.getAttribute('position'),
        colors = new Float32Array(p.count * 3),
        point = new Vector3();
    for (let i = 0; i < p.count; i++) paint(point.fromBufferAttribute(p, i)).toArray(colors, i * 3);
    g.setAttribute('color', new BufferAttribute(colors, 3));
    return g;
}

const limit = (v: number) => Math.max(0, Math.min(1, v));
const coast = (z: number) => 3.8 + 1.45 * Math.sin(z * 0.42) + 0.52 * Math.sin(z * 1.04);
function elevation(x: number, z: number) {
    const distance = Math.hypot(x, z);
    const rise = limit((distance - 12) / 15);
    const hill = 1.6 + Math.sin(x * 0.34) + Math.cos(z * 0.49 + x * 0.18) + 0.25 * Math.sin(x * 0.94 + z);
    return -0.3 + rise * (hill + distance * 0.027) - limit((x - coast(z)) * 0.8) * (0.56 + rise * 4);
}

export function create_scenery(): AgentScenery {
    const group = new Group();
    group.name = 'low-tide';
    const material = new MeshBasicMaterial({ vertexColors: true, side: DoubleSide });
    function surface(name: string, geometry: BufferGeometry) {
        const mesh = new Mesh(geometry, material);
        mesh.name = name;
        group.add(mesh);
    }
    const sky = new SphereGeometry(160, 48, 36);
    surface(
        'sky',
        shade(sky, (v) => new Color(0xdff2f5).lerp(new Color(0x308bd0), limit(v.y / 65)))
    );
    const ground = new PlaneGeometry(116, 116, 180, 180).rotateX(-Math.PI / 2);
    const pos = ground.getAttribute('position');
    for (let i = 0; i < pos.count; i++) pos.setY(i, elevation(pos.getX(i), pos.getZ(i)));
    surface(
        'shore',
        shade(ground, ({ x, z }) => {
            const grass = 0.51 + 0.17 * Math.sin(1.2 * x + z) + 0.12 * Math.sin(3 * z - x) + 0.09 * Math.cos(x * 0.2 + z * 0.3);
            const green = new Color(0x408c5e).lerp(new Color(0xb2d87c), grass);
            const path = Math.abs(x + 4.6 + 1.4 * Math.cos(0.28 * z));
            const sand = Math.max(limit(1.3 - 1.9 * path), limit((x - coast(z) + 1.3) * 0.89));
            return green.lerp(new Color(0xf4d69c), sand).lerp(new Color(0xc1dce4), limit((Math.hypot(x, z) - 15) / 44));
        })
    );
    const water = new PlaneGeometry(125, 125, 185, 185).rotateX(-Math.PI / 2).translate(0, -0.37, 0);
    surface(
        'inlet',
        shade(water, ({ x, z }) => {
            const offshore = x - coast(z);
            const ripple = 0.027 * Math.sin(x * 2 + z * 7) + 0.032 * Math.cos(x + z * 5);
            return new Color(0x77e3cb)
                .lerp(new Color(0x199fb1), limit(offshore * 0.16))
                .lerp(new Color(0xf4fff8), limit(0.57 - offshore * 0.52))
                .multiplyScalar(1 + ripple);
        })
    );

    // Batch the headlands, tree crowns and distant ridge into one unlit landscape.
    const pieces: BufferGeometry[] = [];
    function solid(geometry: BufferGeometry, tint: number, x: number, y: number, z: number) {
        const g = geometry.index ? geometry.toNonIndexed() : geometry;
        const c = new Color(tint);
        const haze = limit((Math.hypot(x, z) - 17) / 82);
        shade(g, (v) =>
            c
                .clone()
                .multiplyScalar(0.84 + 0.19 * Math.tanh(v.y) - 0.12 * Math.tanh(v.x))
                .lerp(new Color(0xdbeef7), haze)
        );
        pieces.push(g.translate(x, y, z));
    }
    for (let i = 0; i < 30; i++) {
        const a = i * 2.4,
            r = 45 + 7 * Math.cos(i),
            h = 11 + 8 * Math.sin(i * 1.78);
        solid(new CylinderGeometry(0.6, 12, h, 7), 0x63839e, Math.sin(a) * r, h / 2 - 2, Math.cos(a) * r);
    }
    solid(new CylinderGeometry(0.4, 16, 25, 8), 0x6183a5, 0, 11, -52);
    solid(new CylinderGeometry(0.48, 4.25, 6, 8), 0xf9ffff, 0, 20.6, -52);
    for (const side of [-1, 1]) {
        for (let i = 0; i < 9; i++) {
            const x = side * (14 + i * 1.2),
                z = -27 + 2 * i,
                h = 7 + 2 * Math.sin(i * 1.61 + side);
            solid(new CylinderGeometry(2, 3.5, h, 7), i % 2 ? 0xd68354 : 0xf5ae74, x, h / 2, z);
            solid(new CylinderGeometry(1.88, 2.1, 0.52, 7), 0x83be5e, x, h, z);
        }
        for (let i = 0; i < 11; i++) {
            const x = side * (10 + 4 * Math.sin(i * 2.11) + i * 0.65),
                z = -14 - i * 1.2 + 4 * Math.cos(i * 1.23);
            const y = elevation(x, z);
            if (y < 0) continue;
            solid(new CylinderGeometry(0.085, 0.18, 2.25, 6), 0x67463c, x, y + 1, z);
            for (let j = 0; j < 4; j++)
                solid(
                    new IcosahedronGeometry(1, 1).scale(1.14, 0.98, 1.14),
                    j === 3 ? 0x69b853 : 0x237d50,
                    x + 0.83 * Math.sin(j * 2.1),
                    y + 2 + (j === 3 ? 0.84 : 0),
                    z + 0.76 * Math.cos(j * 2.1)
                );
        }
    }
    surface('headlands', mergeGeometries(pieces));
    return {
        group,
        resize(width, depth) {
            const scale = Math.max(1, Math.hypot(width, depth) / 21);
            group.scale.set(scale, 1, scale);
        },
        dispose() {
            group.removeFromParent();
            for (const child of group.children) (child as Mesh).geometry.dispose();
            material.dispose();
            group.clear();
        },
    };
}
