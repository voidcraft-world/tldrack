import {
    BufferGeometry,
    Color,
    CylinderGeometry,
    DoubleSide,
    Float32BufferAttribute,
    Group,
    IcosahedronGeometry,
    InstancedMesh,
    Object3D,
    Mesh,
    MeshBasicMaterial,
    PerspectiveCamera,
    PlaneGeometry,
    Points,
    PointsMaterial,
    RingGeometry,
    Scene,
    SphereGeometry,
    Vector3,
    type WebGLRenderer,
} from 'three';

export const SCENES = {
    lattice: 'Lattice Dusk',
    rings: 'Rings',
    forest: 'Cloud Forest',
    tide: 'Low Tide',
    meadow: 'Meadow',
    island: 'Island',
    night: 'Night',
    dusk: 'Dusk',
    blue: 'Blue',
    lilac: 'Lilac',
    rose: 'Rose',
    sage: 'Sage',
};
export type Scenery = keyof typeof SCENES;
export const SCENE_KEY = 'tldrack:agent-scene-v1';
export function read_scene(value: string | null): Scenery | 'desks' {
    return value === 'desks' || (value !== null && Object.hasOwn(SCENES, value)) ? (value as Scenery | 'desks') : 'lattice';
}
const skies: Record<Scenery, number[]> = {
    rings: [0x020412, 0x101b36, 0x080e22],
    night: [0x040b17, 0x0e1930, 0x030712],
    lattice: [0x101c39, 0x716d90, 0x2e4168],
    dusk: [0x101c39, 0x716d90, 0x2e4168],
    forest: [0x244565, 0x76978d, 0x142835],
    tide: [0x1b5173, 0x89afc2, 0x142532],
    meadow: [0x223f67, 0x93aeaf, 0x243641],
    island: [0x20416e, 0x9a9090, 0x162835],
    blue: [0x344b68, 0x76899c, 0x384b60],
    lilac: [0x514260, 0x918298, 0x51465e],
    rose: [0x624751, 0xa18a8c, 0x5f4b52],
    sage: [0x3e5754, 0x81978c, 0x405650],
};

function shade(geometry: BufferGeometry, paint: (v: Vector3, i: number) => Color) {
    const attr = geometry.getAttribute('position'),
        colors = new Float32Array(attr.count * 3);
    const point = new Vector3();
    for (let i = 0; i < attr.count; i++) paint(point.fromBufferAttribute(attr, i), i).toArray(colors, i * 3);
    geometry.setAttribute('color', new Float32BufferAttribute(colors, 3));
}

function build_sky(world: Scene, key: Scenery) {
    const [high, mid, low] = skies[key].map((hex) => new Color(hex));
    const sky = new SphereGeometry(94, 40, 56);
    shade(sky, (v) =>
        mid
            .clone()
            .lerp(v.y < 0 ? low : high, Math.min(1, Math.abs(v.y / 46) ** 0.76))
            .multiplyScalar(0.54)
    );
    world.add(new Mesh(sky, new MeshBasicMaterial({ side: DoubleSide, vertexColors: true })));
}

function space(world: Scene, rings: boolean) {
    const stars = new Float32Array(3100 * 3);
    for (let i = 0; i < stars.length / 3; i++) {
        const y = 1 - (2 * i) / (stars.length / 3),
            r = 78 * Math.sqrt(1 - y * y);
        stars.set([r * Math.sin(i * 2.4), y * 78, r * Math.cos(i * 2.4)], i * 3);
    }
    const g = new BufferGeometry();
    g.setAttribute('position', new Float32BufferAttribute(stars, 3));
    world.add(new Points(g, new PointsMaterial({ color: 0x96aecf, size: 1.35, sizeAttenuation: false })));
    if (!rings) return;
    const planet = new Group();
    planet.position.set(12, -9, -31);
    planet.rotation.z = 0.39;
    const globe = new SphereGeometry(11, 64, 64);
    shade(globe, (v) => {
        const belt = 0.53 + 0.14 * Math.sin(v.y * 4) + 0.11 * Math.cos(v.y * 1.6 + v.x * 0.16);
        return new Color(0x2443ab).lerp(new Color(0xb5dfff), belt).multiplyScalar(0.037 + 0.48 * Math.max(0, (v.y - v.x + v.z * 0.4) / 15));
    });
    const face = new MeshBasicMaterial({ vertexColors: true, side: DoubleSide });
    planet.add(new Mesh(globe, face));
    for (const [radius, width, hex] of [
        [14, 0.2, 0x776c72],
        [14.5, 0.94, 0xb9987d],
        [15.6, 0.39, 0xeac19e],
        [16.26, 0.84, 0x91837c],
        [17.35, 0.13, 0x948689],
        [18, 0.47, 0x6b6476],
    ]) {
        const ring = new RingGeometry(radius, radius + width, 120);
        shade(ring, (v) => new Color(hex).multiplyScalar(v.y > 0 && v.x > 0 ? 0.085 : 0.49));
        const band = new Mesh(ring, face);
        band.rotation.x = 1.26;
        planet.add(band);
    }
    world.add(planet);
    const moon = new IcosahedronGeometry(1.4, 2);
    shade(moon, (v) => new Color(0xe3b783).multiplyScalar(0.03 + 0.45 * Math.max(0, v.x + v.y * 0.3)));
    const satellite = new Mesh(moon, face);
    satellite.position.set(-19, 6, -39);
    world.add(satellite);
}
function landscape(world: Scene, key: Scenery) {
    const sea = key === 'island' || key === 'tide',
        forest = key === 'forest';
    const ground = new PlaneGeometry(112, 112, 92, 92).rotateX(-Math.PI / 2);
    const pos = ground.getAttribute('position');
    const peak = (x: number, z: number) =>
        Math.sin(x * 0.18 + z * 0.25) + 0.65 * Math.cos(0.5 * x - z * 0.21) + 0.19 * Math.sin(z * 0.9 + x * 0.73);
    function height(x: number, z: number) {
        const r = Math.hypot(x, z),
            t = Math.min(1, r / 42);
        const ridge = peak(x, z) * (1 + t * 3);
        const h = sea ? (key === 'island' ? 5 - 0.42 * r : Math.abs(x) * 0.36 - 3) + ridge : ridge * 0.76 + t * 4;
        return h - 7;
    }
    for (let i = 0; i < pos.count; i++) pos.setY(i, height(pos.getX(i), pos.getZ(i)));
    ground.computeVertexNormals();
    shade(ground, (v, i) => {
        const green = new Color(forest ? 0x265652 : 0x597951);
        if (sea && v.y < -6.24) green.setHex(0xc19b65);
        return green
            .multiplyScalar(0.51 + 0.35 * ground.getAttribute('normal').getX(i))
            .lerp(new Color(0x536d79), Math.min(1, v.length() / 78));
    });
    world.add(new Mesh(ground, new MeshBasicMaterial({ vertexColors: true, side: DoubleSide })));
    if (sea) {
        const ocean = new Mesh(
            new PlaneGeometry(117, 117),
            new MeshBasicMaterial({ color: key === 'island' ? 0x1a4a60 : 0x20616d, side: DoubleSide })
        );
        ocean.rotation.x = -Math.PI / 2;
        ocean.position.y = -7;
        world.add(ocean);
    }
    if (forest) {
        const cone = new CylinderGeometry(0.03, 1.7, 1, 6),
            leaves = new MeshBasicMaterial({ color: 0x153c3b });
        const trees = new InstancedMesh(cone, leaves, 63);
        const tree = new Object3D();
        for (let i = 0; i < trees.count; i++) {
            const r = 15 + i * 0.51,
                x = Math.sin(i * 2.4) * r,
                z = Math.cos(i * 2.4) * r;
            tree.scale.y = 9 + 3 * Math.sin(i * 3.14 + 0.7);
            tree.position.set(x, height(x, z) + tree.scale.y / 2 - 0.6, z);
            tree.updateMatrix();
            trees.setMatrixAt(i, tree.matrix);
        }
        world.add(trees);
    }
}

/** Distant geometry has its own lens, outside the pick group and the near/far calculation.
 * Draw the background first. None of its depth may hide a nearer agent. */
export interface AgentScenery {
    draw: (renderer: WebGLRenderer, camera: PerspectiveCamera, angle: number) => void;
    dispose: () => void;
}
export function create_scenery(key: Scenery): AgentScenery {
    const world = new Scene(),
        lens = new PerspectiveCamera(60, 1, 0.1, 120);
    const up = new Vector3(0, 1, 0),
        forward = new Vector3();
    world.background = new Color(0x0b1526);
    build_sky(world, key);
    if (key === 'rings' || key === 'night') space(world, key === 'rings');
    if (key === 'lattice') {
        const grid = new PlaneGeometry(112, 112, 18, 18);
        const rails = new MeshBasicMaterial({ color: 0x938ba6, wireframe: true, transparent: true, opacity: 0.39 });
        for (const y of [-8, 8]) {
            const layer = new Mesh(grid, rails);
            layer.position.y = y;
            layer.rotation.x = -Math.PI / 2;
            world.add(layer);
        }
    }
    if (key === 'forest' || key === 'meadow' || key === 'island' || key === 'tide') landscape(world, key);
    return {
        draw(renderer, camera, angle) {
            lens.aspect = camera.aspect;
            lens.updateProjectionMatrix();
            lens.quaternion.copy(camera.quaternion);
            // Keep the dusk horizon visible when FIT looks down over the islands.
            lens.rotateX(-Math.asin(camera.getWorldDirection(forward).y) * 0.72);
            lens.rotateOnWorldAxis(up, angle);
            lens.position.copy(camera.position).multiplyScalar(0.085).clampLength(0, 3);
            renderer.render(world, lens);
        },
        dispose() {
            const geometries = new Set<BufferGeometry>(),
                materials = new Set<MeshBasicMaterial | PointsMaterial>();
            world.traverse((o) => {
                if (o instanceof Mesh || o instanceof Points) {
                    if (o instanceof InstancedMesh) o.dispose();
                    geometries.add(o.geometry);
                    materials.add(o.material);
                }
            });
            for (const g of geometries) g.dispose();
            for (const m of materials) m.dispose();
            world.clear();
        },
    };
}
